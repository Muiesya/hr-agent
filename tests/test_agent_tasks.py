import hashlib
import hmac
import json
import os
import time
from pathlib import Path

import pytest

from hr_agent.communication import CommunicationService, MailOutcome
from test_evaluation import evaluation_app
from test_routing import routing_app
from test_hr_review import hr_app


class FixtureMail:
    def __init__(self):
        self.sent = []
        self.lookups = []

    def send(self, payload):
        self.sent.append(payload)
        return MailOutcome("sent", f"fixture-send-{len(self.sent)}")

    def reconcile(self, payload):
        self.lookups.append(payload)
        return MailOutcome("sent", "fixture-message")


@pytest.fixture
def mail_app(hr_app):
    import psycopg
    from psycopg import sql
    from psycopg.conninfo import conninfo_to_dict

    intake, evaluation, routing, review, codec, actor, token, org, job, application, _ = hr_app
    dsn = os.environ["HR_AGENT_TEST_DSN"]
    runtime_role = conninfo_to_dict(intake.dsn)["options"].removeprefix("-c role=")
    with psycopg.connect(dsn) as connection:
        grants = Path(__file__).resolve().parents[1] / "database" / "roles" / "agent_runtime.sql"
        connection.execute(grants.read_text(encoding="utf-8").replace(
            ':"intake_role"', sql.Identifier(runtime_role).as_string(connection),
        ))
        account = connection.execute(
            """INSERT INTO recruitment.communication_accounts(org_id,provider,external_key,credential_ref)
               VALUES (%s,'fixture','inbox','vault://fixture') RETURNING id""", (org,),
        ).fetchone()[0]
        question = connection.execute(
            "SELECT id FROM recruitment.verification_requests WHERE org_id=%s AND application_id=%s",
            (org, application),
        ).fetchone()[0]
    provider = FixtureMail()
    secret = b"synthetic-webhook-secret-32-bytes"
    service = CommunicationService(intake, provider, secret)
    return intake, evaluation, routing, review, codec, actor, token, org, application, account, question, provider, secret, service


def draft_and_approve(client, root, headers, application, account, question, topics=()):
    thread = client.post(
        f"{root}/applications/{application}/threads", headers={**headers, "Idempotency-Key": "thread"},
        json={"accountId": str(account), "standardTopics": list(topics)},
    )
    assert thread.status_code == 201, thread.json()
    thread_id = thread.json()["id"]
    draft = client.post(
        f"{root}/threads/{thread_id}/outbound-actions", headers={**headers, "Idempotency-Key": "draft"},
        json={"recipient": "fixture@example.invalid", "body": "Please describe the work.", "mode": "first_contact",
              "verificationRequestId": str(question)},
    )
    assert draft.status_code == 201, draft.json()
    return thread_id, draft.json()


def approve(client, root, headers, action):
    return client.post(
        f"{root}/outbound-actions/{action['id']}/approvals", headers={**headers, "Idempotency-Key": "approve"},
        json={"version": action["version"], "decision": "approved"},
    )


def test_crash_after_claim_only_reconciles_and_webhook_replays_once(mail_app):
    import psycopg
    from fastapi.testclient import TestClient

    from hr_agent.api import create_app

    intake, evaluation, routing, review, codec, actor, token, org, application, account, question, provider, secret, service = mail_app
    root = f"/api/v1/organizations/{org}"
    headers = {"Authorization": f"Bearer {token}"}
    with TestClient(create_app(intake, codec, evaluation, routing, review, communications=service)) as client:
        thread, action = draft_and_approve(client, root, headers, application, account, question, ("interest",))
        service.tick(org)
        assert not provider.sent
        approval = approve(client, root, headers, action)
        assert approval.status_code == 201, approval.json()
        task = int(approval.json()["taskId"])
        claim = service.claim(org, task)
        assert claim["operation"] == "send"
        with psycopg.connect(os.environ["HR_AGENT_TEST_DSN"]) as connection:
            connection.execute(
                "UPDATE recruitment.agent_tasks SET leased_until=now()-interval '1 second' WHERE org_id=%s AND id=%s",
                (org, task),
            )
        service.tick(org)
        assert not provider.sent and len(provider.lookups) == 1
        view = client.get(f"{root}/tasks/{task}", headers=headers).json()
        assert view["status"] == "succeeded"
        assert [step["status"] for step in view["steps"]] == ["failed", "succeeded"]
        body = json.dumps({"orgId": str(org), "accountKey": "inbox", "messageId": "reply-1",
                           "inReplyTo": "fixture-message", "body": "My second project used Python."}).encode()
        timestamp = str(int(time.time()))
        signature = hmac.new(secret, timestamp.encode() + b"." + body, hashlib.sha256).hexdigest()
        webhook = "/api/v1/webhooks/mail/fixture"
        invalid = client.post(webhook, content=body, headers={"X-HR-Timestamp": timestamp, "X-HR-Signature": "invalid"})
        assert invalid.status_code == 401
        signed = {"X-HR-Timestamp": timestamp, "X-HR-Signature": signature}
        assert client.post(webhook, content=body, headers=signed).status_code == 202
        assert client.post(webhook, content=body, headers=signed).status_code == 202
        messages = client.get(f"{root}/threads/{thread}/messages", headers=headers).json()
        assert [item["direction"] for item in messages["items"]] == ["inbound", "outbound"]
        for _ in range(2):
            service.prepare_followups(org)
            service.tick(org)
        assert len(provider.sent) == 1
        assert provider.sent[0]["body"] == "请问您现在是否愿意进一步了解这个岗位？"
    with psycopg.connect(os.environ["HR_AGENT_TEST_DSN"]) as connection:
        assert connection.execute(
            "SELECT count(*) FROM recruitment.verification_responses WHERE org_id=%s AND request_id=%s AND round=3",
            (org, question),
        ).fetchone()[0] == 1


def test_pause_resume_and_takeover_stop_unclaimed_dispatch(mail_app):
    from fastapi.testclient import TestClient

    from hr_agent.api import create_app

    intake, evaluation, routing, review, codec, actor, token, org, application, account, question, provider, _, service = mail_app
    root = f"/api/v1/organizations/{org}"
    headers = {"Authorization": f"Bearer {token}"}
    with TestClient(create_app(intake, codec, evaluation, routing, review, communications=service)) as client:
        thread, action = draft_and_approve(client, root, headers, application, account, question)
        result = approve(client, root, headers, action)
        assert result.status_code == 201, result.json()
        task = result.json()["taskId"]
        for index, command in enumerate(("pause", "resume"), 1):
            current = client.get(f"{root}/tasks/{task}", headers=headers).json()
            changed = client.post(
                f"{root}/tasks/{task}/transitions", headers={**headers, "Idempotency-Key": f"task-{index}"},
                json={"expectedVersion": current["version"], "command": command, "reason": "HR controlled test"},
            )
            assert changed.status_code == 200, changed.json()
            if command == "pause":
                service.tick(org)
                assert not provider.sent
        takeover = client.post(
            f"{root}/threads/{thread}/takeovers", headers={**headers, "Idempotency-Key": "takeover"},
            json={"expectedVersion": 1, "reason": "HR taking control"},
        )
        assert takeover.status_code == 201, takeover.json()
        service.tick(org)
        assert not provider.sent
        assert client.get(f"{root}/tasks/{task}", headers=headers).json()["status"] == "paused"


def test_screening_runs_two_durable_steps_and_reuses_checkpoints(mail_app):
    import psycopg

    from hr_agent.screening import ScreeningRunner

    intake, evaluation, routing, _, _, actor, _, org, application, _, _, _, _, mail = mail_app
    runner = ScreeningRunner(intake, evaluation, routing)
    runner.schedule(org)
    runner.schedule(org)
    with psycopg.connect(os.environ["HR_AGENT_TEST_DSN"]) as connection:
        rows = connection.execute(
            "SELECT id FROM recruitment.agent_tasks WHERE org_id=%s AND application_id=%s AND kind='screen'",
            (org, application),
        ).fetchall()
    assert len(rows) == 1
    task_id, = rows[0]
    runner.sweep(org)
    assert [step["key"] for step in mail.task(actor, task_id)["steps"]] == ["evaluate"]
    runner.sweep(org)
    runner.sweep(org)
    result = mail.task(actor, task_id)
    assert result["status"] == "succeeded"
    assert [step["key"] for step in result["steps"]] == ["evaluate", "route"]


def test_invalid_screening_tool_input_records_terminal_failure(mail_app):
    import psycopg

    from hr_agent.screening import ScreeningRunner

    intake, evaluation, routing, _, _, actor, _, org, application, _, _, _, _, mail = mail_app
    with psycopg.connect(os.environ["HR_AGENT_TEST_DSN"]) as connection:
        task = connection.execute(
            """INSERT INTO recruitment.agent_tasks(org_id,application_id,task_key,kind,status)
               VALUES (%s,%s,'invalid','screen','queued') RETURNING id""", (org, application),
        ).fetchone()[0]
    ScreeningRunner(intake, evaluation, routing).sweep(org)
    result = mail.task(actor, task)
    assert (result["status"], result["errorCode"]) == ("failed", "invalid_tool_input")
    assert result["steps"][0]["errorCode"] == "invalid_tool_input"


def test_unknown_provider_result_caps_reconciliation_without_resending(mail_app):
    import psycopg
    from fastapi.testclient import TestClient

    from hr_agent.api import create_app

    class UnknownMail(FixtureMail):
        def send(self, payload):
            self.sent.append(payload)
            return MailOutcome("unknown")

        def reconcile(self, payload):
            self.lookups.append(payload)
            return MailOutcome("unknown")

    intake, evaluation, routing, review, codec, actor, token, org, application, account, question, _, secret, _ = mail_app
    provider = UnknownMail()
    service = CommunicationService(intake, provider, secret)
    root = f"/api/v1/organizations/{org}"
    headers = {"Authorization": f"Bearer {token}"}
    with TestClient(create_app(intake, codec, evaluation, routing, review, communications=service)) as client:
        _, action = draft_and_approve(client, root, headers, application, account, question)
        task = int(approve(client, root, headers, action).json()["taskId"])
        for _ in range(4):
            service.tick(org)
            with psycopg.connect(os.environ["HR_AGENT_TEST_DSN"]) as connection:
                connection.execute(
                    """UPDATE recruitment.agent_tasks SET retry_after=now()-interval '1 second'
                       WHERE org_id=%s AND id=%s AND status='queued'""", (org, task),
                )
    result = service.task(actor, task)
    assert (result["status"], result["errorCode"]) == ("failed", "provider_outcome_unknown")
    assert len(provider.sent) == 1 and len(provider.lookups) == 2
    assert len(result["steps"]) == 3
