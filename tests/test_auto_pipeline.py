import os
import threading
import time

import psycopg
import pytest
from fastapi.testclient import TestClient

from hr_agent.api import create_app
from hr_agent.pipeline import AutoPipeline
from hr_agent.screening import ScreeningRunner
from test_agent_tasks import mail_app
from test_evaluation import evaluation_app
from test_hr_review import hr_app
from test_ingest import make_docx, upload_file
from test_routing import routing_app


def wait_for(client, url, headers, ready):
    deadline = time.monotonic() + 15
    while time.monotonic() < deadline:
        response = client.get(url, headers=headers)
        assert response.status_code == 200, response.text
        data = response.json()
        if ready(data):
            return data
        time.sleep(.1)
    pytest.fail(str(data))


@pytest.fixture
def setup_pipeline(mail_app):
    intake, evaluation, routing, hr, codec, actor, token, org, application, *_, mail = mail_app
    with psycopg.connect(os.environ["HR_AGENT_TEST_DSN"], autocommit=True) as db:
        job = db.execute("SELECT job_id FROM recruitment.applications WHERE org_id=%s AND id=%s",
                         (org, application)).fetchone()[0]
        db.execute("UPDATE recruitment.jobs SET public_job_key=%s WHERE org_id=%s AND id=%s",
                   (f"auto-{org}", org, job))
        pipeline = AutoPipeline(intake, evaluation, routing, poll_seconds=1)
        app = create_app(intake, codec, evaluation, routing, hr, mail, auto_pipeline=pipeline)
        yield app, pipeline, db, org, job, token, codec
        pipeline.stop()
        assert not pipeline._thread or not pipeline._thread.is_alive()


@pytest.mark.parametrize("public", [False, True])
def test_submit_and_reevaluate(setup_pipeline, public):
    app, pipeline, db, org, job, token, codec = setup_pipeline
    root = f"/api/v1/organizations/{org}"
    base = f"{root}/jobs/{job}"
    auth = {"Authorization": f"Bearer {token}"}
    candidate = codec.issue(kind="candidate", subject="new", org_id=org, job_id=job)
    scope = f"/api/v1/public/jobs/auto-{org}" if public else base
    bearer = candidate if public else token
    with TestClient(app) as client:
        doc = make_docx(["Name: Sam", "Email: sam@example.invalid", "Skills", "Python"])
        body = upload_file(client, scope, bearer, doc, "upload")
        if public:
            body.update(contact={"email": "sam@example.invalid"}, privacyNoticeVersion="fixture-v1")
        response = client.post(scope + ("/applications" if public else "/imports"), json=body,
                               headers={"Authorization": f"Bearer {bearer}", "Idempotency-Key": "submit"})
        assert response.status_code == 202, response.text
        batch = response.json()["id"]
        url = f"{base}/imports/{batch}/pipeline-status"
        data = wait_for(client, url, auth, lambda d: d["summary"]["tasksSucceeded"])
        assert data["summary"] == dict(totalFiles=1, parsed=1, needsReview=0, failed=0, tasksQueued=0,
                                       tasksRunning=0, tasksSucceeded=1, tasksFailed=0, tasksPaused=0)
        item, = data["items"]
        assert item["activeRoute"] and item["currentRunId"]
        application = item["applicationId"]
        key, params = db.execute("SELECT task_key,input_payload FROM recruitment.agent_tasks WHERE org_id=%s AND id=%s",
                                 (org, item["taskId"])).fetchone()
        assert key == "screen:{jobVersion}:{resumeId}:{responseId}".format(**params)
        revision = client.get(f"{base}/applications/{application}", headers=auth).json()["version"]
        result = client.post(f"{root}/applications/{application}/evaluations",
                             headers={**auth, "Idempotency-Key": "manual"},
                             json={"expectedVersion": revision, "jobVersion": 1})
        assert result.status_code == 202, result.text
        run = result.json()["runId"]
        assert run != item["currentRunId"]
        wait_for(client, url, auth, lambda d: d["items"][0]["currentRunId"] == run)
        assert not db.execute("SELECT id FROM recruitment.outbound_actions WHERE org_id=%s", (org,)).fetchall()

        def audits():
            return db.execute("SELECT count(*) FROM recruitment.audit_logs WHERE org_id=%s", (org,)).fetchone()

        other = db.execute("SELECT id FROM recruitment.jobs WHERE org_id=%s AND id<>%s", (org, job)).fetchone()[0]
        wrong_job = url.replace(base, f"{root}/jobs/{other}")
        assert client.get(wrong_job, headers=auth).status_code == 404
        db.execute("INSERT INTO recruitment.job_hr_grants SELECT org_id,%s,user_id FROM recruitment.job_hr_grants "
                   "WHERE org_id=%s AND job_id=%s", (other, org, job))
        before = audits()
        assert client.get(url, headers=auth).status_code == 200
        assert client.get(url, headers={"Authorization": f"Bearer {candidate}"}).status_code == 404
        for bad in (wrong_job, url.replace(root, root + "9"),
                    url.replace(f"/imports/{batch}", "/imports/99999999")):
            assert client.get(bad, headers=auth).status_code == 404
        assert audits() == before
    assert not pipeline._thread.is_alive()


def test_manual_pending_withdrawn(setup_pipeline, mail_app, monkeypatch):
    _, pipeline, db, org, *_ = setup_pipeline
    evaluation, actor, application = mail_app[1], mail_app[5], mail_app[8]
    run = int(evaluation.create(actor, application, 1, None, "withdraw")["runId"])
    db.execute("UPDATE recruitment.applications SET withdrawn_at=now() WHERE org_id=%s AND id=%s",
               (org, application))
    calls = []
    monkeypatch.setattr(evaluation, "process", lambda tenant, key: calls.append(key))
    for _ in range(2):
        pipeline._manual_runs(org)
    assert run not in calls


def test_manual_error_isolated(setup_pipeline, mail_app, monkeypatch, caplog):
    _, pipeline, _, org, *_ = setup_pipeline
    evaluation, actor, application = mail_app[1], mail_app[5], mail_app[8]
    first, second = [int(evaluation.create(actor, application, 1, None, key)["runId"])
                     for key in ("broken", "healthy")]
    routed = threading.Event()
    calls = []

    def process(tenant, run):
        calls.append(run)
        if run == first:
            raise RuntimeError("isolated failure")

    monkeypatch.setattr(evaluation, "process", process)
    monkeypatch.setattr(pipeline.runner.routing, "route_run",
                        lambda tenant, run: routed.set() if run == second else None)
    monkeypatch.setattr(pipeline, "_advance", pipeline._manual_runs)
    pipeline.enqueue(org)
    pipeline.start()
    assert routed.wait(5)
    assert calls[:2] == [first, second]
    assert "isolated failure" in caplog.text
    assert pipeline._thread.is_alive()


def test_disabled_then_bootstrap_digest_failure(setup_pipeline):
    app, pipeline, db, org, job, token, codec = setup_pipeline
    intake = pipeline.runner.intake
    base = f"/api/v1/organizations/{org}/jobs/{job}"
    auth = {"Authorization": f"Bearer {token}", "Idempotency-Key": "digest"}
    with TestClient(create_app(intake, codec)) as client:
        body = upload_file(client, base, token, make_docx(["Name: Tam"]), "upload")
        batch = client.post(base + "/imports", json=body, headers=auth).json()["id"]
        url = f"{base}/imports/{batch}/pipeline-status"
        assert client.get(url, headers=auth).json()["batchStatus"] == "queued"
        key = db.execute("SELECT object_key FROM recruitment.intake_files WHERE org_id=%s AND batch_id=%s",
                         (org, batch)).fetchone()[0]
        (intake.root / f"{key}.original").write_bytes(b"changed")
    recovered = AutoPipeline(intake, pipeline.runner.evaluation, pipeline.runner.routing, bootstrap_orgs=[org])
    with TestClient(create_app(intake, codec, auto_pipeline=recovered)) as client:
        data = wait_for(client, url, auth, lambda d: d["batchStatus"] == "processed")
        assert data["items"][0]["errorCode"] == "object_digest_mismatch"
        assert data["summary"]["failed"] == 1
    assert not recovered._thread.is_alive()


@pytest.mark.parametrize("command", ["pause", "cancel", None])
def test_concurrent_runner_and_controls(setup_pipeline, command, monkeypatch):
    app, pipeline, db, org, job, token, codec = setup_pipeline
    runner = ScreeningRunner(pipeline.runner.intake, pipeline.runner.evaluation, pipeline.runner.routing)
    auth = {"Authorization": f"Bearer {token}"}
    with TestClient(app) as client:
        if command:
            runner.schedule(org)
            task = db.execute("SELECT id FROM recruitment.agent_tasks WHERE org_id=%s AND kind='screen'",
                              (org,)).fetchone()[0]
            url = f"/api/v1/organizations/{org}/tasks/{task}"
            version = client.get(url, headers=auth).json()["version"]
            assert client.post(url + "/transitions", headers={**auth, "Idempotency-Key": command},
                               json={"command": command, "expectedVersion": version, "reason": "test"}).status_code == 200
        finished = threading.Event()
        advance = pipeline._advance

        def observe(tenant):
            advance(tenant)
            finished.set()

        monkeypatch.setattr(pipeline, "_advance", observe)
        pipeline.enqueue(org)
        runner.schedule(org)
        runner.sweep(org)
        runner.sweep(org)
        assert finished.wait(15)
        if not command:
            pipeline.enqueue(org)
            url = f"/api/v1/organizations/{org}/tasks/"
            task = db.execute("SELECT id FROM recruitment.agent_tasks WHERE org_id=%s AND kind='screen'",
                              (org,)).fetchone()[0]
            wait_for(client, url + str(task), auth, lambda data: data["status"] == "succeeded")
        rows = db.execute("SELECT status FROM recruitment.agent_tasks WHERE org_id=%s AND kind='screen'",
                          (org,)).fetchall()
        assert rows == [({None: "succeeded", "pause": "paused", "cancel": "cancelled"}[command],)]


def test_runtime_opt_in(monkeypatch, tmp_path):
    from hr_agent import runtime

    monkeypatch.setenv("HR_AGENT_DSN", "postgresql://localhost/unused")
    monkeypatch.setenv("HR_AGENT_OBJECT_DIR", str(tmp_path))
    monkeypatch.setenv("HR_AGENT_IDENTITY_KEY", "x" * 32)
    monkeypatch.setenv("HR_AGENT_INTAKE_SIGNING_KEY", "y" * 32)
    monkeypatch.setattr(runtime, "create_app", lambda *args, **kwargs: kwargs["auto_pipeline"])
    monkeypatch.delenv("HR_AGENT_AUTO_PIPELINE", raising=False)
    monkeypatch.delenv("HR_AGENT_AUTO_PIPELINE_POLL_SECONDS", raising=False)
    monkeypatch.setenv("HR_AGENT_AUTO_PIPELINE_ORGS", "1, 3")
    assert runtime.application() is None
    monkeypatch.setenv("HR_AGENT_AUTO_PIPELINE", "1")
    pipeline = runtime.application()
    assert pipeline.poll_seconds == 5 and pipeline._active == {1, 3}
    monkeypatch.setenv("HR_AGENT_AUTO_PIPELINE_POLL_SECONDS", "61")
    with pytest.raises(ValueError, match="POLL_SECONDS"):
        runtime.application()
    monkeypatch.setenv("HR_AGENT_AUTO_PIPELINE_ORGS", "0")
    with pytest.raises(ValueError, match="ORGS"):
        runtime.application()
