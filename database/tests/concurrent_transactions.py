"""Run against a freshly migrated, disposable PostgreSQL database using libpq environment variables."""

import time
from concurrent.futures import ThreadPoolExecutor

import psycopg

TIMEOUT = 10


def connect(**options):
    return psycopg.connect(
        "", connect_timeout=TIMEOUT, options="-c statement_timeout=15000", **options,
    )


def scalar(statement):
    with connect() as connection:
        return connection.execute(statement).fetchone()[0]


def contend(connection, statement):
    try:
        connection.execute(statement)
        connection.commit()
        return None
    except psycopg.Error as error:
        connection.rollback()
        return error.sqlstate


def assert_wait_then_finish(label, first_statement, second_statement, expected_error=None):
    with ThreadPoolExecutor(max_workers=1) as executor:
        with connect() as first, connect() as second, connect(autocommit=True) as observer:
            first.execute(first_statement)
            contender_pid = second.info.backend_pid
            result = executor.submit(contend, second, second_statement)
            deadline = time.monotonic() + TIMEOUT
            while time.monotonic() < deadline and not result.done():
                blockers, = observer.execute(
                    "SELECT pg_blocking_pids(%s)", (contender_pid,),
                ).fetchone()
                if first.info.backend_pid in blockers:
                    break
                time.sleep(0.05)
            else:
                raise AssertionError(f"{label}: contender did not wait on the first transaction")

            first.commit()
            actual_error = result.result(timeout=TIMEOUT)
            if actual_error != expected_error:
                raise AssertionError(f"{label}: expected {expected_error}, got {actual_error}")
            print(f"PASS {label}", flush=True)


def claim(action_id, approval_id):
    return (
        "UPDATE recruitment.outbound_actions "
        f"SET status = 'dispatching', approval_id = {approval_id} "
        f"WHERE org_id = 1 AND id = {action_id} AND status = 'draft';"
    )


def take_over(thread_id):
    return f"UPDATE recruitment.communication_threads SET mode = 'human' WHERE org_id = 1 AND id = {thread_id};"


def seed():
    if scalar("SELECT count(*) FROM recruitment.organizations") != 0:
        raise SystemExit("Use a newly migrated test database with no organization rows.")
    with connect() as connection:
        connection.execute("""
      INSERT INTO recruitment.organizations (id, name) VALUES (1, 'fixture');
      INSERT INTO recruitment.users (id, subject_id) VALUES (1, 'fixture-hr');
      INSERT INTO recruitment.org_memberships (org_id, user_id, role) VALUES (1, 1, 'hr');
      INSERT INTO recruitment.jobs (org_id, id, status) VALUES (1, 1, 'draft');
      INSERT INTO recruitment.job_versions (org_id, job_id, version, title, jd, openings)
        VALUES (1, 1, 1, 'Fixture role', 'Fixture JD', 1);
      INSERT INTO recruitment.candidates (org_id, id) VALUES (1, 1);
      INSERT INTO recruitment.applications (org_id, id, job_id, candidate_id) VALUES (1, 1, 1, 1);
      INSERT INTO recruitment.communication_accounts (org_id, id, provider, external_key, credential_ref)
        VALUES (1, 1, 'fixture', 'fixture-inbox-1', 'vault://fixture'),
               (1, 2, 'fixture', 'fixture-inbox-2', 'vault://fixture'),
               (1, 3, 'fixture', 'fixture-inbox-3', 'vault://fixture');
      INSERT INTO recruitment.communication_threads (org_id, id, application_id, account_id)
        VALUES (1, 1, 1, 1), (1, 2, 1, 2), (1, 3, 1, 3);
      INSERT INTO recruitment.outbound_actions (org_id, id, thread_id, intention_key, mode, recipient, body)
        VALUES (1, 1, 1, 'takeover-first', 'first_contact', 'fixture@example.invalid', 'Question one'),
               (1, 2, 2, 'dispatch-first', 'first_contact', 'fixture@example.invalid', 'Question two'),
               (1, 3, 3, 'initial', 'first_contact', 'fixture@example.invalid', 'Question three'),
               (1, 4, 3, 'competing', 'first_contact', 'fixture@example.invalid', 'Question four');
      INSERT INTO recruitment.outbound_approvals (org_id, id, action_id, approver_id, decision)
        VALUES (1, 1, 1, 1, 'approved'), (1, 2, 2, 1, 'approved'),
               (1, 3, 3, 1, 'approved'), (1, 4, 4, 1, 'approved');
        """)


if __name__ == "__main__":
    seed()
    assert_wait_then_finish("db01_takeover_first", take_over(1), claim(1, 1), "23514")
    assert_wait_then_finish("db01_dispatch_first", claim(2, 2), take_over(2))
    if scalar("""
      SELECT a.status || ':' || t.mode FROM recruitment.outbound_actions a
      JOIN recruitment.communication_threads t ON (t.org_id, t.id) = (a.org_id, a.thread_id)
      WHERE a.org_id = 1 AND a.id = 2
    """) != "dispatching:human":
        raise AssertionError("takeover must retain a claim that was already committed")
    assert_wait_then_finish("db01_duplicate_first_contact", claim(3, 3), claim(4, 4), "23505")
    assert_wait_then_finish(
        "db01_publication_beats_criteria_edit",
        "UPDATE recruitment.job_versions SET published_at = now() WHERE org_id = 1 AND job_id = 1 AND version = 1;",
        """INSERT INTO recruitment.job_requirements (org_id, job_id, job_version, kind, description)
           VALUES (1, 1, 1, 'required', 'Late rule');""",
        "23514",
    )
