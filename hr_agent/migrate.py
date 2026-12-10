"""Apply the repository's SQL migrations to a fresh PostgreSQL database."""

import argparse
import os
import sys
from pathlib import Path

import psycopg
from psycopg import sql


DATABASE_DIR = Path(__file__).resolve().parents[1] / "database"
ROLE_PHASES = ("intake", "evaluation", "routing", "hr", "agent", "jobs")


def run_script(connection, path, role=None):
    print(f"Running {path.relative_to(DATABASE_DIR)}", flush=True)
    source = path.read_text(encoding="utf-8")
    statement = source
    if role is not None:
        identifier = sql.SQL(sql.Identifier(role).as_string(connection))
        statement = identifier.join(map(sql.SQL, source.split(':"intake_role"')))
    # No bound parameters: send the complete script via the simple query protocol.
    connection.execute(statement, prepare=False)


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--dsn", default=os.getenv("HR_AGENT_ADMIN_DSN"),
                        help="database owner connection string (default: HR_AGENT_ADMIN_DSN)")
    parser.add_argument("--role", help="existing restricted login to grant runtime privileges to")
    parser.add_argument("--check-invariants", action="store_true", help="run the core SQL invariant checks")
    args = parser.parse_args(argv)
    if not args.dsn:
        parser.error("set HR_AGENT_ADMIN_DSN or supply --dsn")

    migrations = sorted((DATABASE_DIR / "migrations").glob("*.sql"))
    if not migrations:
        parser.error(f"no migrations found in {DATABASE_DIR / 'migrations'}")

    try:
        # The migration and invariant scripts own their BEGIN/COMMIT/ROLLBACK.
        with psycopg.connect(args.dsn, autocommit=True) as connection:
            if args.role is not None:
                restricted_login = connection.execute(
                    "SELECT 1 FROM pg_catalog.pg_roles WHERE rolname::text = %s "
                    "AND rolcanlogin AND NOT rolsuper AND NOT rolbypassrls",
                    (args.role,),
                ).fetchone()
                if args.role.lower() == "public" or restricted_login is None:
                    parser.error("--role must name an existing login without superuser or BYPASSRLS privileges")
            for path in migrations:
                run_script(connection, path)
            if args.role is not None:
                with connection.transaction():
                    for phase in ROLE_PHASES:
                        run_script(connection, DATABASE_DIR / "roles" / f"{phase}_runtime.sql", args.role)
            if args.check_invariants:
                run_script(connection, DATABASE_DIR / "tests" / "core_invariants.sql")
    except (OSError, psycopg.Error) as error:
        print(f"Migration failed: {error}", file=sys.stderr)
        return 1
    print("Database checks completed" if args.check_invariants else "Database migration completed")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
