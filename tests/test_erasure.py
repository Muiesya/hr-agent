import os
from pathlib import Path
from uuid import uuid4

import psycopg
import pytest
from fastapi.testclient import TestClient
from psycopg import sql
from psycopg.conninfo import make_conninfo

from hr_agent.api import create_app
from hr_agent.erasure import CleanupError, ErasureExecutor, ErasureService
from hr_agent.evaluation_rules import EvaluationError
from hr_agent.screening import ScreeningRunner
from test_agent_tasks import approve, mail_app
from test_evaluation import evaluation_app
from test_hr_review import hr_app
from test_ingest import make_docx, upload_file
from test_routing import routing_app


def test_object_inventory_validation_refuses_unsafe_paths(tmp_path):
    executor = ErasureExecutor("unused", tmp_path, min_age_seconds=0)
    original = tmp_path / f"{uuid4()}.original"
    original.write_bytes(b"test")
    with pytest.raises(CleanupError, match="invalid_erasure_object_key"):
        executor.remove_files({"originals": {original.name}, "parsed": {"../outside.parsed.json"}})
    assert original.read_bytes() == b"test"


def test_at12_erasure_applies_to_candidate_artifacts_and_preserves_history(mail_app, monkeypatch):
    intake, evaluation, routing, review, codec, actor, token, org, seed_app, account, _, provider, _, mail = mail_app
    admin_dsn = os.environ["HR_AGENT_TEST_DSN"]
    role = "erasure_test_" + uuid4().hex
    other_role = "no_erasure_grant_" + uuid4().hex
    with psycopg.connect(admin_dsn) as connection:
        job = connection.execute("SELECT job_id FROM recruitment.applications WHERE (org_id,id)=(%s,%s)",
                                 (org, seed_app)).fetchone()[0]
        other_job = connection.execute("INSERT INTO recruitment.jobs(org_id,status) VALUES (%s,'open') RETURNING id",
                                       (org,)).fetchone()[0]
        admin_user = connection.execute("INSERT INTO recruitment.users(subject_id) VALUES (%s) RETURNING id",
                                        (other_role,)).fetchone()[0]
        connection.execute("INSERT INTO recruitment.org_memberships VALUES (%s,%s,'admin',true)", (org, admin_user))
        connection.execute("INSERT INTO recruitment.job_hr_grants VALUES (%s,%s,%s)", (org, job, admin_user))
        connection.execute("UPDATE recruitment.jobs SET public_job_key=%s WHERE (org_id,id)=(%s,%s)",
                           (f"qa-erasure-{org}", org, job))
        connection.execute(sql.SQL("CREATE ROLE {} NOLOGIN").format(sql.Identifier(role)))
        script = (Path(__file__).resolve().parents[1] / "database" / "roles" / "erasure_operator.sql").read_text("utf-8")
        connection.execute(script.replace(':"erasure_role"', sql.Identifier(role).as_string(connection)))
    operator_dsn = make_conninfo(admin_dsn, options=f"-c role={role}")
    root = f"/api/v1/organizations/{org}"
    auth = {"Authorization": f"Bearer {token}"}
    admin_auth = {"Authorization": "Bearer " + codec.issue(kind="hr", subject=other_role, org_id=org),
                  "Idempotency-Key": "erase"}
    public = codec.issue(kind="candidate", subject="erasure-candidate", org_id=org, job_id=job)
    public_path = f"/api/v1/public/jobs/qa-erasure-{org}"
    email = "private-erasure@example.invalid"
    executor = ErasureExecutor(operator_dsn, intake.root, min_age_seconds=0)
    with TestClient(create_app(intake, codec, evaluation, routing, review, mail, erasure=ErasureService(intake))) as client:
        document = make_docx(["Name: Private Candidate", f"Email: {email}", "Skills", "Python"])
        manifest = upload_file(client, public_path, public, document, "erase-upload")
        submission = client.post(public_path + "/applications", json={**manifest, "contact": {"email": email},
                                 "privacyNoticeVersion": "fixture-v1"}, headers={
                                     "Authorization": f"Bearer {public}", "Idempotency-Key": "erase-upload-submit"})
        assert submission.status_code == 202, submission.json()
        intake.process_batch(org, int(submission.json()["id"]))
        duplicate_manifest = upload_file(client, public_path, public, document, "erase-duplicate-upload")
        duplicate = client.post(public_path + "/applications", json={**duplicate_manifest, "contact": {"email": email},
                                "privacyNoticeVersion": "fixture-v1"}, headers={
                                    "Authorization": f"Bearer {public}", "Idempotency-Key": "erase-duplicate-submit"})
        assert duplicate.status_code == 202, duplicate.json()
        intake.process_batch(org, int(duplicate.json()["id"]))
        candidate = next(item for item in review.applications(actor, job)["items"] if item["displayName"] == "Private Candidate")
        application, candidate_id = int(candidate["id"]), int(candidate["candidateId"])
        run_id = int(evaluation.create(actor, application, 1, candidate["version"], "before-erasure")["runId"])
        evaluation.process(org, run_id)
        before = evaluation.get(actor, application, run_id)
        evidence_id = before["dimensions"][0]["evidenceIds"][0]
        app_url = f"{root}/applications/{application}"
        location = app_url + f"/evidence/{evidence_id}/source"
        assert client.get(location, headers=auth).status_code == 200

        thread = mail.open_thread(actor, application, "erase-thread", account)["id"]
        drafted = client.post(f"{root}/threads/{thread}/outbound-actions", headers={**auth, "Idempotency-Key": "erase-draft"},
                              json={"recipient": email, "body": "Synthetic personal message", "mode": "first_contact"})
        assert drafted.status_code == 201, drafted.json()
        approval = approve(client, root, auth, drafted.json())
        assert approval.status_code == 201, approval.json()
        with intake.transaction(org) as connection:
            mail.archive(connection, org, account, int(thread), "erase-inbound", "inbound", email)
            artifact = connection.execute("SELECT output_object_key,artifact_leases FROM recruitment.evaluation_runs "
                                          "WHERE (org_id,id)=(%s,%s)", (org, run_id)).fetchone()
        model_key = artifact["output_object_key"]
        assert artifact["artifact_leases"]
        repair = Path(model_key).name.replace(".evaluation.json", ".repair.evaluation.json")
        (intake.root / repair).write_text("synthetic repair-private content", encoding="utf-8")
        unrelated = intake.root / f"{uuid4()}.original"
        unrelated.write_bytes(b"unrelated")
        target_files = set(intake.root.iterdir()) - {unrelated}

        endpoint = f"{root}/jobs/{job}/candidates/{candidate_id}/erasure-requests"
        body = {"reason": "Candidate requests deletion"}
        assert client.post(endpoint, json=body, headers=auth).status_code == 400
        pending = client.post(endpoint, json=body, headers=admin_auth)
        assert pending.status_code == 201 and pending.json()["status"] == "pending", pending.json()
        receipt_path = pending.headers["Location"]
        request_id = int(pending.json()["id"])
        assert client.post(endpoint, json=body, headers=admin_auth).json() == pending.json()
        mismatched = client.post(endpoint, json={"reason": "Different reason"}, headers=admin_auth)
        assert mismatched.status_code == 409 and mismatched.json()["error"]["code"] == "idempotency_conflict"
        assert client.get(receipt_path.replace(f"/jobs/{job}/", f"/jobs/{other_job}/"), headers=auth).status_code == 404
        with pytest.raises(psycopg.errors.InsufficientPrivilege) as denied:
            with intake.transaction(org) as connection:
                connection.execute("DELETE FROM recruitment.candidate_identity_keys WHERE org_id=%s", (org,))
        print("Ordinary DELETE rejected:", denied.value.diag.message_primary)
        assert denied.value.diag.message_primary == "permission denied for table candidate_identity_keys"
        with pytest.raises(CleanupError, match="erasure_operator_required"):
            ErasureExecutor(intake.dsn, intake.root, min_age_seconds=0).execute(org, request_id)
        with pytest.raises(CleanupError, match="erasure_retention_pending"):
            ErasureExecutor(operator_dsn, intake.root, min_age_seconds=600).execute(org, request_id)
        assert client.get(receipt_path, headers=auth).json()["status"] == "pending"

        # A temporary filesystem failure leaves a frozen, retryable request, without a completed receipt.
        remove = executor.remove_files
        calls = []

        def fail_once(objects):
            if not calls:
                calls.append(True)
                raise CleanupError("object_store_unavailable")
            return remove(objects)

        monkeypatch.setattr(executor, "remove_files", fail_once)
        with pytest.raises(CleanupError, match="object_store_unavailable"):
            executor.execute(org, request_id)
        assert client.get(receipt_path, headers=auth).json()["status"] == "running"
        assert client.get(location, headers=auth).status_code == 410
        assert all(path.is_file() for path in target_files)
        summary = executor.execute(org, request_id)
        assert summary["objects"] == {
            "originals": {"inventoried": 2, "deleted": 2, "missing": 0},
            "parsed": {"inventoried": 1, "deleted": 1, "missing": 0},
            "modelOutputs": {"inventoried": 2, "deleted": 2, "missing": 0},
            "mail": {"inventoried": 1, "deleted": 1, "missing": 0},
        }
        print("Erasure result summary:", summary)
        assert summary["database"]["identityKeysDeleted"] == 1
        assert summary["stoppedWork"]["draftsCancelled"] == summary["stoppedWork"]["tasksCancelled"] == 1
        assert executor.execute(org, request_id) == summary
        receipt = client.get(receipt_path, headers=auth).json()
        assert receipt["status"] == "completed" and receipt["completedAt"] and receipt["resultSummary"] == summary
        assert set(intake.root.iterdir()) == {unrelated}
        assert client.get(location, headers=auth).json()["error"]["code"] == "evidence_unavailable"
        history = evaluation.get(actor, application, run_id)
        assert history["status"] == "complete" and history["dimensions"][0]["score"] == 80
        assert history["dimensions"][0]["rationale"] == "erased"
        assert history["dimensions"][0]["evidenceIds"] == [evidence_id]
        names = {event["action"] for event in review.audit_events(actor, job)["items"]}
        assert {"erasure_requested", "erasure_completed"} <= names
        with pytest.raises(EvaluationError, match="data_erased"):
            evaluation.save_model_output({"id": run_id, "org_id": org}, artifact["artifact_leases"][0], {}, model_key)
        new_eval = client.post(app_url + "/evaluations", json={"jobVersion": 1, "expectedVersion": 3},
                               headers={**auth, "Idempotency-Key": "new-eval"})
        assert new_eval.status_code == 409
        ScreeningRunner(intake, evaluation, routing).schedule(org)
        mail.prepare_first_drafts(org)
        mail.tick(org)
        assert not provider.sent
        with intake.transaction(org) as connection:
            row = connection.execute("SELECT input_snapshot,output_object_key FROM recruitment.evaluation_runs "
                                     "WHERE (org_id,id)=(%s,%s)", (org, run_id)).fetchone()
            assert row["input_snapshot"]["evidence"] == [] and row["output_object_key"] is None
            assert connection.execute("SELECT contact FROM recruitment.intake_batches WHERE (org_id,id)=(%s,%s)",
                                      (org, int(submission.json()["id"]))).fetchone()["contact"] is None
            assert connection.execute("SELECT count(*) AS total FROM recruitment.agent_tasks "
                                      "WHERE (org_id,application_id)=(%s,%s) AND status<>'cancelled'",
                                      (org, application)).fetchone()["total"] == 0
