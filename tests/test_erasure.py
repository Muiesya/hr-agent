import os
import time
from pathlib import Path
from uuid import uuid4

import psycopg
import pytest
from fastapi.testclient import TestClient
from psycopg import sql
from psycopg.conninfo import make_conninfo

from db_grants import lock_runtime_grants
from hr_agent.api import create_app
from hr_agent.erasure import CleanupError, ErasureExecutor, ErasureService
from hr_agent.evaluation_rules import EvaluationError
from hr_agent.ingest import IntakeError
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


def test_retention_admin_queue_and_operator_cleanup(mail_app, monkeypatch):
    from hr_agent.admin import AdminService

    monkeypatch.delenv("HR_AGENT_RETENTION_DAYS", raising=False)
    intake, _, _, _, codec, actor, token, org, application, *_ = mail_app
    database = os.environ["HR_AGENT_TEST_DSN"]
    admin_subject = "retention-" + uuid4().hex
    roles = {"admin": "rt_admin_" + uuid4().hex, "erasure": "rt_erasure_" + uuid4().hex}
    directory = Path(__file__).resolve().parents[1] / "database" / "roles"
    with psycopg.connect(database) as conn:
        lock_runtime_grants(conn)
        for name, filename in (("admin", "admin_runtime.sql"), ("erasure", "erasure_operator.sql")):
            conn.execute(sql.SQL("CREATE ROLE {} NOLOGIN").format(sql.Identifier(roles[name])))
            conn.execute((directory / filename).read_text(encoding="utf-8").replace(
                f':"{name}_role"', sql.Identifier(roles[name]).as_string(conn),
            ))
        admin_id, = conn.execute("INSERT INTO recruitment.users(subject_id) VALUES (%s) RETURNING id",
                                 (admin_subject,)).fetchone()
        conn.execute("INSERT INTO recruitment.org_memberships VALUES (%s,%s,'admin',true)", (org, admin_id))
        eligible, = conn.execute("INSERT INTO recruitment.candidates(org_id,display_name,created_at) "
                                 "VALUES (%s,'Synthetic',now()-interval '31 days') RETURNING id", (org,)).fetchone()
        recent, = conn.execute("INSERT INTO recruitment.candidates(org_id,created_at) "
                               "VALUES (%s,now()-interval '29 days') RETURNING id", (org,)).fetchone()
        job, linked = conn.execute("SELECT job_id,candidate_id FROM recruitment.applications WHERE (org_id,id)=(%s,%s)",
                                   (org, application)).fetchone()
        conn.execute("UPDATE recruitment.candidates SET created_at=now()-interval '60 days' WHERE (org_id,id)=(%s,%s)",
                     (org, linked))
    erasure = ErasureService(intake)
    existing = erasure.create_request(actor, job, linked, "retention-sla", "Synthetic candidate request")
    with psycopg.connect(database) as conn:
        conn.execute("UPDATE recruitment.data_erasure_requests SET requested_at=now()-interval '31 days' "
                     "WHERE (org_id,id)=(%s,%s)", (org, int(existing["id"])))
    admin = AdminService(make_conninfo(database, options=f"-c role={roles['admin']}"))
    executor = ErasureExecutor(make_conninfo(database, options=f"-c role={roles['erasure']}"), intake.root)
    path = f"/api/v1/organizations/{org}/admin/privacy"
    identity = {"Authorization": "Bearer " + codec.issue(kind="admin", subject=admin_subject, org_id=org)}
    with TestClient(create_app(intake, codec, erasure=erasure, admin=admin)) as client:
        assert client.get(path + "/retention-candidates", headers={"Authorization": "Bearer " + token}).status_code == 404
        assert client.get(path.replace(f"/{org}/", f"/{org + 100000}/") + "/retention-candidates",
                          headers=identity).status_code == 404
        listed = client.get(path + "/retention-candidates", headers=identity).json()["items"]
        assert [item["candidateId"] for item in listed] == [str(eligible)]
        assert listed[0]["source"] == "no_application"
        monkeypatch.setenv("HR_AGENT_RETENTION_DAYS", "28")
        assert {item["candidateId"] for item in client.get(path + "/retention-candidates", headers=identity).json()["items"]
                } == {str(eligible), str(recent)}
        monkeypatch.delenv("HR_AGENT_RETENTION_DAYS")
        overdue = client.get(path + "/erasure-requests", headers=identity).json()["items"][0]
        assert overdue["deadlineOverdue"] is True and overdue["status"] == "pending" and overdue["dueAt"]
        assert overdue["processingStatus"] == "overdue_pending"
        url = path + f"/retention-candidates/{eligible}/erasure-requests"
        headers = {**identity, "Idempotency-Key": "retention-approve"}
        queued = client.post(url, headers=headers)
        assert queued.status_code == 201
        assert client.post(url, headers=headers).json() == queued.json()
        assert client.get(path + "/retention-candidates", headers=identity).json()["items"] == []
        orphan = intake.root / f"{uuid4()}.repair.evaluation.json"
        orphan.write_text('{"synthetic": true}', encoding="utf-8")
        old = time.time() - 31 * 86400
        os.utime(orphan, (old, old))
        assert executor.unlinked_models() == [orphan.name]
        assert executor.execute(org, int(queued.json()["id"]), provider_notified=True)["providerCopies"] == {
            "notice": "notified",
        }
        assert orphan.is_file()
        completed = client.get(path + "/erasure-requests", headers=identity).json()["items"][-1]
        assert completed["status"] == "completed" and completed["resultSummary"]["database"]["candidateNames"] == 1


def test_retention_requires_aged_terminal_applications_without_inflight_work(hr_app, monkeypatch):
    from hr_agent.admin import AdminService

    monkeypatch.setenv("HR_AGENT_RETENTION_DAYS", "30")
    _, evaluation, _, _, codec, hr_actor, _, org, job, application, _ = hr_app
    run_id = int(evaluation.create(hr_actor, application, 1, 1, "retention-run")["runId"])
    evaluation.process(org, run_id)
    dsn = os.environ["HR_AGENT_TEST_DSN"]
    subject = f"retention-terminal-{uuid4()}"
    with psycopg.connect(dsn) as conn:
        member, = conn.execute("INSERT INTO recruitment.users(subject_id) VALUES (%s) RETURNING id",
                               (subject,)).fetchone()
        conn.execute("INSERT INTO recruitment.org_memberships VALUES (%s,%s,'admin',true)", (org, member))
        closed, = conn.execute("SELECT candidate_id FROM recruitment.applications WHERE (org_id,id)=(%s,%s)",
                               (org, application)).fetchone()
        run, version = conn.execute(
            "SELECT id,job_version FROM recruitment.evaluation_runs WHERE (org_id,application_id)=(%s,%s)",
            (org, application),
        ).fetchone()
        review, = conn.execute(
            """INSERT INTO recruitment.evaluation_reviews(org_id,run_id,application_id,job_id,job_version,
               reviewer_id,decision,reason) VALUES (%s,%s,%s,%s,%s,%s,'confirm','Synthetic') RETURNING id""",
            (org, run, application, job, version, member),
        ).fetchone()
        conn.execute(
            """INSERT INTO recruitment.application_decisions(org_id,application_id,run_id,review_id,
               reviewer_id,request_key,decision,reason,decided_at)
               VALUES (%s,%s,%s,%s,%s,'fixture-close','close','Synthetic',now()-interval '30 days')""",
            (org, application, run, review, member),
        )

        def seed_application(days):
            candidate, = conn.execute(
                "INSERT INTO recruitment.candidates(org_id,created_at) VALUES (%s,now()-interval '60 days') RETURNING id",
                (org,),
            ).fetchone()
            app_id, = conn.execute(
                """INSERT INTO recruitment.applications(org_id,job_id,candidate_id,withdrawn_at)
                   VALUES (%s,%s,%s,now()-make_interval(days=>%s)) RETURNING id""",
                (org, job, candidate, days),
            ).fetchone()
            return candidate, app_id

        withdrawn, _ = seed_application(31)
        recent, _ = seed_application(29)
        processing, _ = seed_application(None)
        inflight, inflight_app = seed_application(31)
        conn.execute(
            "INSERT INTO recruitment.agent_tasks(org_id,application_id,task_key,status) VALUES (%s,%s,'fixture','running')",
            (org, inflight_app),
        )
        sending, sending_app = seed_application(None)
        account, = conn.execute(
            """INSERT INTO recruitment.communication_accounts(org_id,provider,external_key,credential_ref)
               VALUES (%s,'fixture','retention-outbound','vault://fixture') RETURNING id""", (org,),
        ).fetchone()
        thread, = conn.execute(
            "INSERT INTO recruitment.communication_threads(org_id,application_id,account_id) VALUES (%s,%s,%s) RETURNING id",
            (org, sending_app, account),
        ).fetchone()
        action, = conn.execute(
            """INSERT INTO recruitment.outbound_actions(org_id,thread_id,intention_key,mode,recipient,body)
               VALUES (%s,%s,'fixture','first_contact','fixture@example.invalid','Synthetic') RETURNING id""",
            (org, thread),
        ).fetchone()
        approval, = conn.execute(
            """INSERT INTO recruitment.outbound_approvals(org_id,action_id,approver_id,decision)
               SELECT %s,%s,u.id,'approved' FROM recruitment.users u WHERE u.subject_id=%s RETURNING id""",
            (org, action, hr_actor.subject),
        ).fetchone()
        conn.execute(
            "UPDATE recruitment.outbound_actions SET approval_id=%s,status='dispatching' WHERE (org_id,id)=(%s,%s)",
            (approval, org, action),
        )
        conn.execute(
            "UPDATE recruitment.applications SET withdrawn_at=now()-interval '31 days' WHERE (org_id,id)=(%s,%s)",
            (org, sending_app),
        )

    actor = codec.verify(codec.issue(kind="admin", subject=subject, org_id=org))
    service = AdminService(dsn)
    items = {item["candidateId"]: item["source"] for item in service.retention_candidates(actor, 0, 25)["items"]}
    assert items == {str(closed): "terminal_application", str(withdrawn): "terminal_application"}
    assert {str(recent), str(processing), str(inflight), str(sending)}.isdisjoint(items)
    with pytest.raises(IntakeError, match="retention_candidate_ineligible"):
        service.approve_retention(actor, sending, "no-inflight-cleanup")
    assert service.erasure_queue(actor, 0, 25)["items"] == []
    receipt = service.approve_retention(actor, withdrawn, "eligible-withdrawal")
    assert receipt["status"] == "pending"


def test_at12_erasure_applies_to_candidate_artifacts_and_preserves_history(mail_app, monkeypatch):
    intake, evaluation, routing, review, codec, actor, token, org, seed_app, account, _, provider, _, mail = mail_app
    admin_dsn = os.environ["HR_AGENT_TEST_DSN"]
    role = "erasure_test_" + uuid4().hex
    other_role = "no_erasure_grant_" + uuid4().hex
    with psycopg.connect(admin_dsn) as connection:
        lock_runtime_grants(connection)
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
    admin_auth = {"Authorization": "Bearer " + codec.issue(kind="admin", subject=other_role, org_id=org),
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
        sibling_key = uuid4()
        (intake.root / f"{sibling_key}.original").write_bytes(b"synthetic extra form file")
        with psycopg.connect(admin_dsn) as conn:
            conn.execute(
                """INSERT INTO recruitment.intake_files(org_id,batch_id,job_id,filename,media_type,size_bytes,object_key,digest,status)
                   VALUES (%s,%s,%s,'extra.docx','application/vnd.openxmlformats-officedocument.wordprocessingml.document',
                           25,%s,'synthetic-digest','uploaded')""",
                (org, int(submission.json()["id"]), job, sibling_key),
            )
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
        wrong_kind = {"Authorization": "Bearer " + codec.issue(kind="hr", subject=other_role, org_id=org),
                      "Idempotency-Key": "erasure-wrong-role"}
        assert client.post(endpoint, json=body, headers=wrong_kind).status_code == 404
        with psycopg.connect(admin_dsn) as conn:
            assert conn.execute(
                "SELECT count(*) FROM recruitment.audit_logs WHERE org_id=%s AND actor_kind='admin'",
                (org,),
            ).fetchone()[0] == 0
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
            "originals": {"inventoried": 3, "deleted": 3, "missing": 0},
            "parsed": {"inventoried": 1, "deleted": 1, "missing": 0},
            "modelOutputs": {"inventoried": 2, "deleted": 2, "missing": 0},
            "mail": {"inventoried": 1, "deleted": 1, "missing": 0},
        }
        print("Erasure result summary:", summary)
        assert summary["database"]["identityKeysDeleted"] == 1
        assert summary["database"]["unlinkedFormFiles"] == 1
        assert summary["providerCopies"]["notice"] == "not_notified"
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
