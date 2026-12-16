import hashlib
import hmac
import json
import os
import time
from pathlib import Path

import pytest

from db_grants import lock_runtime_grants
from hr_agent.communication import CommunicationService, MailOutcome
from test_evaluation import evaluation_app
from test_routing import routing_app
from test_hr_review import hr_app


@pytest.mark.parametrize("endpoint", ["http://localhost:8888", "http://127.0.0.1:8888"])
def test_gateway_http_requires_loopback_and_explicit_opt_in(monkeypatch, endpoint):
    from hr_agent.mail_gateway import build_mail_gateway
    from hr_agent.model_gateway import EvaluationGateway

    factories = (lambda url: build_mail_gateway(url, "fixture-token"),
                 lambda url: EvaluationGateway(url, "fixture-token", "fixture-model"))
    for factory in factories:
        monkeypatch.delenv("HR_AGENT_ALLOW_INSECURE_LOCAL_GATEWAY", raising=False)
        with pytest.raises(ValueError, match="HTTPS"):
            factory(endpoint)
        monkeypatch.setenv("HR_AGENT_ALLOW_INSECURE_LOCAL_GATEWAY", "1")
        assert factory(endpoint).endpoint == endpoint
        for remote in ("http://192.0.2.1", "http://127.0.0.2", "http://localhost.example.invalid",
                       "http://@localhost"):
            with pytest.raises(ValueError, match="HTTPS"):
                factory(remote)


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
        lock_runtime_grants(connection)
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


def test_local_sandbox_model_quotes_exact_input(monkeypatch):
    from threading import Thread

    from hr_agent.dev_gateways import LocalGateways
    from hr_agent.evaluation_rules import Evidence, validate_model
    from hr_agent.model_gateway import EvaluationGateway

    monkeypatch.setenv("HR_AGENT_ALLOW_INSECURE_LOCAL_GATEWAY", "1")
    monkeypatch.setenv("HTTP_PROXY", "http://192.0.2.10:8080")
    monkeypatch.delenv("NO_PROXY", raising=False)
    quote = "合成项目使用 Python。"
    payload = {"instructions": "Evaluate the evidence", "evidence": [{"id": 7, "excerpt": quote}],
               "requirements": [{"id": 4}], "dimensions": [{"id": 9}], "responseSchema": {}}
    with LocalGateways(0, "test-loopback-token") as sandbox:
        thread = Thread(target=sandbox.serve_forever, daemon=True)
        thread.start()
        try:
            base = f"http://localhost:{sandbox.server_port}"
            for provider, url in (("gateway", base + "/model"), ("openai_compatible", base)):
                adapter = EvaluationGateway(url, "test-loopback-token", "sandbox-v1", provider=provider)
                result = validate_model(adapter.evaluate(payload), [4], [9], {7: Evidence(
                    id=7, field="skills", excerpt=quote, source="resume",
                )})
                assert result.dimensions[0].citations[0].quote == quote
        finally:
            sandbox.shutdown()
            thread.join()


def test_local_sandbox_deadline_reconciliation_signed_reply_and_takeover(mail_app, monkeypatch):
    from threading import Thread
    from urllib.error import HTTPError

    import psycopg
    from fastapi.testclient import TestClient

    from hr_agent.api import create_app
    from hr_agent.dev_gateways import LocalGateways, send_reply
    from hr_agent.jobs import JobService
    from hr_agent.mail_gateway import build_mail_gateway
    from test_browser_workbench import serve

    monkeypatch.setenv("HR_AGENT_ALLOW_INSECURE_LOCAL_GATEWAY", "1")
    intake, _, _, _, codec, actor, token, org, application, account, question, _, secret, service = mail_app
    root = f"/api/v1/organizations/{org}"
    headers = {"Authorization": f"Bearer {token}"}
    with LocalGateways(0, "test-loopback-token", send_outcome="unknown") as sandbox:
        worker = Thread(target=sandbox.serve_forever, daemon=True)
        worker.start()
        try:
            service.provider = build_mail_gateway(f"http://127.0.0.1:{sandbox.server_port}", "test-loopback-token")
            app = create_app(intake, codec, communications=service, jobs=JobService(intake, codec))
            with serve(app) as app_url, TestClient(app) as client:
                thread, action = draft_and_approve(client, root, headers, application, account, question)
                service.tick(org)
                assert not sandbox.deliveries
                approved = approve(client, root, headers, action)
                assert approved.status_code == 201
                task = int(approved.json()["taskId"])
                service.tick(org)
                assert service.task(actor, task)["errorCode"] == "provider_outcome_unknown"
                with psycopg.connect(os.environ["HR_AGENT_TEST_DSN"]) as conn:
                    conn.execute("UPDATE recruitment.agent_tasks SET retry_after=now() WHERE (org_id,id)=(%s,%s)",
                                 (org, task))
                service.tick(org)
                recovered = service.task(actor, task)
                assert [step["operation"] for step in recovered["steps"]] == ["send", "reconcile"]
                assert recovered["status"] == "succeeded"
                receipt = recovered["steps"][-1]["outputRef"]
                reply = {"orgId": str(org), "accountKey": "inbox", "messageId": "fixture-http-reply",
                         "inReplyTo": receipt, "body": "Synthetic reply about Python."}
                with pytest.raises(HTTPError) as invalid:
                    send_reply(app_url, "fixture", reply, b"fixture-wrong-secret-" * 2)
                assert invalid.value.code == 401
                assert send_reply(app_url, "fixture", reply, secret) == 202
                assert send_reply(app_url, "fixture", reply, secret) == 202
                messages = client.get(f"{root}/threads/{thread}/messages", headers=headers).json()["items"]
                assert [item["direction"] for item in messages] == ["inbound", "outbound"]
                followup = client.post(f"{root}/threads/{thread}/outbound-actions", headers={
                    **headers, "Idempotency-Key": "followup",
                }, json={"recipient": "fixture@example.invalid", "body": "Synthetic follow-up.", "mode": "standard_follow_up"})
                assert followup.status_code == 201, followup.json()
                response = client.post(f"{root}/outbound-actions/{followup.json()['id']}/approvals", headers={
                    **headers, "Idempotency-Key": "approve-followup",
                }, json={"version": 1, "decision": "approved"})
                assert response.status_code == 201, response.json()
                assert client.post(f"{root}/threads/{thread}/takeovers", headers={
                    **headers, "Idempotency-Key": "takeover",
                }, json={"expectedVersion": 1, "reason": "Local takeover"}).status_code == 201
                service.tick(org)
                assert service.task(actor, int(response.json()["taskId"]))["status"] == "paused"
                assert len(sandbox.deliveries) == 1
        finally:
            sandbox.shutdown()
            worker.join()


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
