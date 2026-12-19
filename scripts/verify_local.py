"""Run local quality checks from a repository checkout."""

import argparse
import os
import shutil
import subprocess
import sys
from pathlib import Path


ROOT = Path(__file__).resolve().parents[1]


def run_process(label, command, env=None):
    print(f"Running {label}", flush=True)
    try:
        result = subprocess.run(command, cwd=ROOT, env=env)
    except OSError as error:
        print(f"Failed {label}: {error}", file=sys.stderr)
        raise SystemExit(1) from error
    if result.returncode:
        print(f"Failed {label} (exit {result.returncode})", file=sys.stderr)
        raise SystemExit(result.returncode if result.returncode > 0 else 1)


def run_step(label, *args, env=None):
    run_process(label, [sys.executable, *args], env=env)


def run_frontend_unit_tests():
    node = shutil.which("node")
    if node is None:
        print(
            "Failed frontend unit tests: Node.js is required to run frontend unit tests. "
            "Install Node.js and add it to PATH.",
            file=sys.stderr,
        )
        raise SystemExit(1)
    test_files = sorted((ROOT / "tests" / "frontend").glob("*.test.mjs"))
    if not test_files:
        print("Failed frontend unit tests: no *.test.mjs files found in tests/frontend", file=sys.stderr)
        raise SystemExit(1)
    run_process("frontend unit tests", [node, "--test", *(str(path) for path in test_files)])


def concurrency_environment(dsn):
    from psycopg import Error, pq
    from psycopg.conninfo import conninfo_to_dict

    # The existing concurrency runner connects through libpq's environment.
    envvars = {option.keyword.decode(): option.envvar.decode()
               for option in pq.Conninfo.get_defaults() if option.envvar}
    try:
        settings = conninfo_to_dict(dsn)
    except Error:
        raise ValueError("invalid HR_AGENT_CONCURRENCY_DSN") from None
    unsupported = settings.keys() - envvars.keys()
    if unsupported:
        raise ValueError(f"DSN options without libpq environment equivalents: {', '.join(sorted(unsupported))}")
    return {**os.environ, **{envvars[key]: value for key, value in settings.items()}}


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--migrate", action="store_true",
                        help="migrate the fresh database in HR_AGENT_TEST_DSN and check invariants")
    parser.add_argument("--browser", action="store_true",
                        help="run the Playwright browser suite with HR_AGENT_RUN_BROWSER=1")
    for option in ("--role", "--admin-role", "--erasure-role"):
        parser.add_argument(option, help="existing restricted login for the corresponding migration grants")
    args = parser.parse_args(argv)
    if (args.role or args.admin_role or args.erasure_role) and not args.migrate:
        parser.error("role options require --migrate")
    if args.browser and not os.getenv("HR_AGENT_TEST_DSN"):
        parser.error("--browser requires HR_AGENT_TEST_DSN")

    run_step("Python compilation", "-m", "compileall", "-q", "hr_agent", "tests")
    run_step("frontend static checks", "scripts/check_frontend_static.py")
    run_frontend_unit_tests()
    if args.migrate:
        test_dsn = os.getenv("HR_AGENT_TEST_DSN")
        if not test_dsn:
            parser.error("--migrate requires HR_AGENT_TEST_DSN")
        role_args = []
        for option, role in (("--role", args.role), ("--admin-role", args.admin_role),
                             ("--erasure-role", args.erasure_role)):
            if role is not None:
                role_args.extend((option, role))
        run_step("test database migration and invariants", "-m", "hr_agent.migrate", "--check-invariants", *role_args,
                 env={**os.environ, "HR_AGENT_ADMIN_DSN": test_dsn})
    browser_test = "tests/test_browser_workbench.py"
    pytest_args = ("-m", "pytest", "-q", "-rs", "--strict-markers")
    browser_exclusion = ("--ignore", browser_test) if args.browser else ()
    run_step("pytest", *pytest_args, *browser_exclusion)
    if args.browser:
        run_step("browser tests", *pytest_args, browser_test, env={**os.environ, "HR_AGENT_RUN_BROWSER": "1"})

    concurrency_dsn = os.getenv("HR_AGENT_CONCURRENCY_DSN")
    if concurrency_dsn or os.getenv("PGDATABASE"):
        try:
            env = concurrency_environment(concurrency_dsn) if concurrency_dsn else None
        except (ImportError, ValueError) as error:
            print(f"Failed concurrency test configuration: {error}", file=sys.stderr)
            return 1
        run_step("database concurrency tests", "database/tests/concurrent_transactions.py", env=env)
    else:
        print("Skipping database concurrency tests (set HR_AGENT_CONCURRENCY_DSN or PGDATABASE)", flush=True)

    run_step("screening benchmark", "-m", "hr_agent.benchmark", "tests/fixtures/screening-baseline.json")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
