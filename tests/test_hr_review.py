import os
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from uuid import uuid4

import pytest

from db_grants import lock_runtime_grants
from hr_agent.hr_review import HRReviewService, rank_scores
from hr_agent.ingest import fingerprint
from test_evaluation import evaluation_app
from test_routing import routing_app


def test_rank_reports_confidence_coverage_separately_from_score():
    full = rank_scores({1: 70, 2: 80}, {1: 0.5, 2: 0.5})
    partial = rank_scores({1: 90, 2: None}, {1: 0.5, 2: 0.5})
    assert full == {"coverage": 1.0, "score": 75.0}
    assert partial == {"coverage": 0.5, "score": 90.0}
    assert rank_scores({1: None}, {1: 1.0}) == {"coverage": 0.0, "score": None}


@pytest.fixture
def hr_app(routing_app):
    import psycopg
    from psycopg import sql
    from psycopg.conninfo import conninfo_to_dict

    intake, evaluation, routing, codec, actor, token, org, application, dsn = routing_app
    runtime_role = conninfo_to_dict(intake.dsn)["options"].removeprefix("-c role=")
    with psycopg.connect(dsn) as connection:
        lock_runtime_grants(connection)
        grants = Path(__file__).resolve().parents[1] / "database" / "roles" / "hr_runtime.sql"
        connection.execute(grants.read_text(encoding="utf-8").replace(
            ':"intake_role"', sql.Identifier(runtime_role).as_string(connection),
        ))
        job = connection.execute(
            "SELECT job_id FROM recruitment.applications WHERE (org_id,id)=(%s,%s)", (org, application),
        ).fetchone()[0]
        hidden_job = connection.execute(
            "INSERT INTO recruitment.jobs(org_id,status) VALUES (%s,'open') RETURNING id", (org,),
        ).fetchone()[0]
    return intake, evaluation, routing, HRReviewService(intake), codec, actor, token, org, job, application, hidden_job


def test_hr_reviews_report_and_idempotent_decision(hr_app):
    from fastapi.testclient import TestClient

    from hr_agent.api import create_app

    intake, evaluation, routing, review, codec, actor, token, org, job, application, hidden_job = hr_app
    run = int(evaluation.create(actor, application, 1, 1, "run")["runId"])
    evaluation.process(org, run)
    assert routing.route_run(org, run)["route"] == "hr_review"
    before = evaluation.get(actor, application, run)["dimensions"][0]
    root = f"/api/v1/organizations/{org}"
    application_url = f"{root}/applications/{application}"
    with TestClient(create_app(intake, codec, evaluation, routing, hr_review=review)) as client:
        auth = {"Authorization": f"Bearer {token}"}
        assert client.get(f"{root}/jobs/{hidden_job}/applications", headers=auth).status_code == 404
        submission = {
            "runId": str(run), "decision": "revise", "reason": "Recalibrated score with answer",
            "scoreRevisions": [{"scoreId": before["scoreId"], "revisedScore": 88,
                                "evidenceId": before["evidenceIds"][0], "reason": "Relevant past work"}],
        }
        headers = {**auth, "Idempotency-Key": "review"}
        revised = client.post(application_url + "/reviews", headers=headers, json=submission)
        assert revised.status_code == 201, revised.json()
        assert revised.json()["scoreRevisions"][0]["beforeScore"] == 80
        assert client.post(application_url + "/reviews", headers=headers, json=submission).json() == revised.json()
        assert evaluation.get(actor, application, run)["dimensions"][0]["score"] == 80
        assert client.get(application_url + f"/evidence/{before['evidenceIds'][0]}", headers=auth).status_code == 200
        candidates = client.get(f"{root}/jobs/{job}/applications", headers=auth).json()
        assert candidates["items"][0]["version"] == 3
        headers = {**auth, "Idempotency-Key": "report"}
        report = client.post(f"{root}/jobs/{job}/recommendations", headers=headers, json={"jobVersion": 1})
        assert report.status_code == 201, report.json()
        results = client.get(report.json()["statusUrl"], headers=auth).json()
        assert results["items"][0]["report"]["ranking"]["score"] == 88
        headers = {**auth, "Idempotency-Key": "decision"}
        body = {"runId": str(run), "reviewId": revised.json()["id"], "expectedVersion": 3,
                "decision": "advance", "reason": "HR confirmed current assessment"}
        decided = client.post(application_url + "/decisions", headers=headers, json=body)
        assert decided.status_code == 201, decided.json()
        assert decided.json()["jobVersion"] == 1
        with intake.transaction(org) as conn:
            stored = conn.execute(
                "SELECT request_fingerprint FROM recruitment.application_decisions WHERE id=%s",
                (int(decided.json()["id"]),),
            ).fetchone()
            assert stored["request_fingerprint"] == fingerprint(body)
        assert client.post(application_url + "/decisions", headers=headers, json=body).json() == decided.json()
        events = client.get(f"{root}/jobs/{job}/audit-events", headers=auth).json()["items"]
        assert {entry["action"] for entry in events} == {"evaluation_review", "application_decision"}
        assert not client.get(report.json()["statusUrl"], headers=auth).json()["items"][0]["eligibleNow"]
        withdrawal_path = f"{root}/jobs/{job}/applications/{application}/withdrawals"
        headers = {**auth, "Idempotency-Key": "withdrawal"}
        withdrawal = {"reason": "Candidate withdrew", "expectedVersion": 4}
        withdrawn = client.post(withdrawal_path, headers=headers, json=withdrawal)
        assert withdrawn.status_code == 201, withdrawn.json()
        assert client.post(withdrawal_path, headers=headers, json=withdrawal).json() == withdrawn.json()


@pytest.fixture
def verification_api(hr_app):
    from fastapi.testclient import TestClient

    from hr_agent.api import create_app

    intake, evaluation, routing, review, codec, _, token, org, _, application, _ = hr_app
    with TestClient(create_app(intake, codec, evaluation, routing, hr_review=review)) as client:
        yield client, f"/api/v1/organizations/{org}/applications/{application}", {"Authorization": f"Bearer {token}"}


def test_manual_evidence_replay_and_next_evaluation_use_verified_snapshot(hr_app, verification_api):
    import psycopg

    from hr_agent.evaluation import MAX_EVIDENCE
    from test_evaluation import FixtureModel

    class VerifiedModel(FixtureModel):
        def evaluate(self, payload):
            captured = [item for item in payload["evidence"] if item["field"] == "verified"]
            assert len(payload["evidence"]) == MAX_EVIDENCE
            assert len(captured) == 1 and captured[0]["source"] == "review"
            return super().evaluate({**payload, "evidence": captured})

    intake, evaluation, _, _, _, actor, _, org, job, application, _ = hr_app
    with psycopg.connect(os.environ["HR_AGENT_TEST_DSN"]) as connection:
        # Fill the response budget so the snapshot must explicitly reserve room for verified evidence.
        connection.execute(
            """INSERT INTO recruitment.verification_responses(org_id,request_id,application_id,round,response)
               SELECT q.org_id,q.id,q.application_id,round,'Prior candidate answer'
               FROM recruitment.verification_requests q CROSS JOIN generate_series(3,%s) AS round
               WHERE (q.org_id,q.application_id,q.question_key)=(%s,%s,'q-python')""", (MAX_EVIDENCE + 2, org, application),
        )
    client, url, auth = verification_api
    body = {"excerpt": "Python", "source": "phone_screen", "note": "Verified in a live call"}
    headers = {**auth, "Idempotency-Key": "manual-evidence"}
    assert client.post(url + "/evidence", headers=auth, json=body).status_code == 400
    assert client.post(url + "/evidence", headers=headers, json={**body, "note": "  "}).status_code == 400
    with ThreadPoolExecutor(max_workers=2) as pool:
        attempts = list(pool.map(lambda _: client.post(url + "/evidence", headers=headers, json=body), range(2)))
    assert all(result.status_code == 201 for result in attempts), [result.json() for result in attempts]
    recorded = attempts[0].json()
    assert attempts[1].json() == recorded and recorded["version"] == 2
    evidence_id = recorded["id"]
    conflict = client.post(url + "/evidence", headers=headers, json={**body, "note": "Different note"})
    assert conflict.status_code == 409 and conflict.json()["error"]["code"] == "idempotency_conflict"
    with intake.transaction(org) as connection:
        evidence = connection.execute(
            """SELECT reviewer_id,resume_id,response_id,locator,excerpt FROM recruitment.evidence_items
               WHERE (org_id,application_id)=(%s,%s) AND reviewer_id IS NOT NULL""", (org, application),
        ).fetchall()
    assert len(evidence) == 1 and evidence[0]["resume_id"] is None and evidence[0]["response_id"] is None
    assert evidence[0]["locator"] == {"source": "phone_screen", "verifiedBy": str(evidence[0]["reviewer_id"])}
    assert evidence[0]["excerpt"] == "Python"

    evaluation.model = VerifiedModel()
    request = client.post(url + "/evaluations", headers={**auth, "Idempotency-Key": "verified-evaluation"},
                          json={"jobVersion": 1, "expectedVersion": recorded["version"]})
    assert request.status_code == 202, request.json()
    run_id = int(request.json()["runId"])
    evaluation.process(org, run_id)
    result = evaluation.get(actor, application, run_id)
    assert result["requirements"][0]["result"] == "met"
    assert result["requirements"][0]["evidenceIds"] == [evidence_id]
    assert result["dimensions"][0]["evidenceIds"] == [evidence_id]
    events = client.get(f"/api/v1/organizations/{org}/jobs/{job}/audit-events", headers=auth).json()["items"]
    assert [(entry["action"], entry["reason"]) for entry in events] == [("manual_evidence_recorded", body["note"])]


@pytest.mark.parametrize("status", ["declined", "expired"])
def test_verification_resolution_is_audited_and_preserves_scoring(hr_app, verification_api, status):
    _, evaluation, _, _, _, actor, _, org, job, application, _ = hr_app
    run = int(evaluation.create(actor, application, 1, 1, "before-resolution")["runId"])
    evaluation.process(org, run)
    baseline = evaluation.get(actor, application, run)
    client, url, auth = verification_api
    questions = url + "/verification-requests"
    listed = client.get(questions, headers=auth)
    assert listed.status_code == 200, listed.json()
    question, = listed.json()["items"]
    assert question["questionKey"] == "q-python" and question["status"] == "pending"
    assert [item["round"] for item in question["responses"]] == [2]
    assert "response" not in question["responses"][0]
    path = f"{questions}/{question['id']}/status"
    body = {"status": status, "reason": "Candidate stated their preference" if status == "declined" else "Contact window ended"}
    headers = {**auth, "Idempotency-Key": "resolve"}
    assert client.post(path, headers=auth, json=body).status_code == 400
    assert client.post(path, headers=headers, json={"status": status}).status_code == 400
    response = client.post(path, headers=headers, json=body)
    assert response.status_code == 200, response.json()
    result = response.json()
    assert result["status"] == status and result["resolution"]["reason"] == body["reason"]
    assert client.post(path, headers=headers, json=body).json() == result
    mismatch = client.post(path, headers=headers, json={**body, "reason": "Different reason"})
    assert mismatch.status_code == 409 and mismatch.json()["error"]["code"] == "idempotency_conflict"
    finalized = client.post(path, headers={**auth, "Idempotency-Key": "again"}, json=body)
    assert finalized.status_code == 409 and finalized.json()["error"]["code"] == "invalid_transition"
    saved, = client.get(questions, headers=auth).json()["items"]
    assert saved["status"] == status and saved["resolution"] == result["resolution"]
    assert saved["responses"] == question["responses"]
    assert evaluation.get(actor, application, run) == baseline
    events = client.get(f"/api/v1/organizations/{org}/jobs/{job}/audit-events", headers=auth).json()["items"]
    assert [(entry["action"], entry["reason"]) for entry in events] == [("verification_request_resolved", body["reason"])]


def test_verification_permissions_and_withdrawn_writes(hr_app, verification_api):
    import psycopg

    _, _, _, _, codec, actor, _, org, job, application, _ = hr_app
    no_grant_subject = f"ungranted-{uuid4()}"
    with psycopg.connect(os.environ["HR_AGENT_TEST_DSN"]) as connection:
        user = connection.execute("INSERT INTO recruitment.users(subject_id) VALUES (%s) RETURNING id",
                                  (no_grant_subject,)).fetchone()[0]
        connection.execute("INSERT INTO recruitment.org_memberships VALUES (%s,%s,'hr',true)", (org, user))
    client, url, auth = verification_api
    questions = url + "/verification-requests"
    question, = client.get(questions, headers=auth).json()["items"]
    status_url = f"{questions}/{question['id']}/status"
    body = {"status": "declined", "reason": "Declined a separate test"}
    evidence = {"excerpt": "Python", "source": "reference_check", "note": "Confirmed by reference"}
    for subject, tenant in [(no_grant_subject, org), (actor.subject, org + 1)]:
        token = codec.issue(kind="hr", subject=subject, org_id=tenant)
        other = {"Authorization": f"Bearer {token}", "Idempotency-Key": "not-authorized"}
        decision = {"runId": "1", "expectedVersion": 1, "decision": "advance", "reason": "Proceed"}
        denied = client.post(url + "/decisions", headers=other, json=decision)
        assert denied.status_code == 404 and denied.json()["error"]["code"] == "resource_not_found"
        assert client.get(questions, headers=other).status_code == 404
        assert client.post(status_url, headers=other, json=body).status_code == 404
        assert client.post(url + "/evidence", headers=other, json=evidence).status_code == 404
    headers = {**auth, "Idempotency-Key": "withdrawal"}
    withdrawal = f"/api/v1/organizations/{org}/jobs/{job}/applications/{application}/withdrawals"
    paths = [(status_url, body, "reason"), (url + "/evidence", evidence, "note")]
    saved = []
    for index, (path, payload, _) in enumerate(paths):
        replay_headers = {**auth, "Idempotency-Key": f"before-withdrawal-{index}"}
        response = client.post(path, headers=replay_headers, json=payload)
        assert response.status_code in (200, 201)
        saved.append((replay_headers, response.json()))

    withdrawn = {"expectedVersion": 2, "reason": "Candidate withdrew"}
    assert client.post(withdrawal, headers=headers, json=withdrawn).status_code == 201
    conflict = client.post(withdrawal, headers=headers, json={**withdrawn, "reason": "Different reason"})
    assert conflict.status_code == 409 and conflict.json()["error"]["code"] == "idempotency_conflict"
    for (path, payload, changed), (replay_headers, result) in zip(paths, saved, strict=True):
        response = client.post(path, headers=replay_headers, json=payload)
        assert response.status_code in (200, 201) and response.json() == result
        response = client.post(path, headers=replay_headers, json={**payload, changed: "Different reason"})
        assert response.status_code == 409 and response.json()["error"]["code"] == "idempotency_conflict"
        response = client.post(path, headers=headers, json=payload)
        assert response.status_code == 409 and response.json()["error"]["code"] == "invalid_transition"
    assert client.get(questions, headers=auth).json()["items"][0]["status"] == "declined"


@pytest.mark.parametrize("history", [[], ["confirm"], ["confirm", "reject"]])
def test_implicit_decision(hr_app, verification_api, history):
    intake, evaluation, routing, _, _, actor, _, org, job, application, _ = hr_app
    client, url, auth = verification_api
    run = evaluation.create(actor, application, 1, 1, "run")["runId"]
    evaluation.process(org, int(run))
    assert routing.route_run(org, int(run))["route"] == "hr_review"
    headers = {**auth, "Idempotency-Key": "decision"}
    version = 2
    prior = history[-1] if history else None
    for action in history:
        response = client.post(url + "/reviews", headers={**auth, "Idempotency-Key": action},
                               json={"runId": str(run), "decision": action, "reason": "Checked"})
        assert response.status_code == 201
        version += 1
    body = {"runId": str(run), "expectedVersion": version, "decision": "advance", "reason": "Proceed"}

    def post(**changes):
        return client.post(url + "/decisions", headers=headers, json={**body, **changes})

    for action in ("hold", "close"):
        assert post(decision=action, reason="").status_code == 400
    assert post(confirmReviewReason="   ").status_code == 400
    stale = post(expectedVersion=version - 1)
    assert stale.status_code == 409 and stale.json()["error"]["code"] == "stale_version"
    result = post()
    if prior == "reject":
        assert result.status_code == 409 and result.json()["error"]["code"] == "manual_review_required"
        body["decision"] = "hold"
        result = post()
    assert result.status_code == 201, result.json()
    if prior:
        assert result.json()["reviewId"] == response.json()["id"]
    assert post().json() == result.json()
    conflict = post(confirmReviewReason="Changed")
    assert conflict.status_code == 409 and conflict.json()["error"]["code"] == "idempotency_conflict"
    root = f"/api/v1/organizations/{org}/jobs/{job}"
    events = client.get(root + "/audit-events", headers=auth).json()["items"]
    actions = [item["action"] for item in events]
    assert actions.count("evaluation_review") == max(1, len(history))
    assert actions.count("application_decision") == 1
    with intake.transaction(org) as conn:
        reviews = conn.execute(
            "SELECT id,decision,reason FROM recruitment.evaluation_reviews WHERE run_id=%s ORDER BY id",
            (int(run),),
        ).fetchall()
        assert [row["decision"] for row in reviews] == (history or ["confirm"])
        assert str(reviews[-1]["id"]) == result.json()["reviewId"]
        if not prior:
            assert reviews[0]["reason"] == "HR 评审后确认评估"
        assert conn.execute("SELECT revision FROM recruitment.applications WHERE id=%s",
                            (application,)).fetchone()["revision"] == version + 1


def test_implicit_decision_rolls_back_on_audit_failure(hr_app, monkeypatch):
    from hr_agent import hr_review

    intake, evaluation, routing, service, _, actor, _, org, job, application, _ = hr_app
    run = evaluation.create(actor, application, 1, 1, "run")["runId"]
    evaluation.process(org, int(run))
    routing.route_run(org, int(run))
    original = hr_review.audit

    def fail_decision_audit(*args):
        if args[5] == "application_decision":
            raise RuntimeError("audit unavailable")
        return original(*args)

    body = {"runId": str(run), "expectedVersion": 2, "decision": "advance",
            "reason": "Proceed", "confirmReviewReason": "Verified manually"}
    with monkeypatch.context() as patch:
        patch.setattr(hr_review, "audit", fail_decision_audit)
        with pytest.raises(RuntimeError, match="audit unavailable"):
            service.create_decision(actor, application, "decision", body)
    with intake.transaction(org) as conn:
        assert not conn.execute("SELECT id FROM recruitment.evaluation_reviews WHERE run_id=%s", (int(run),)).fetchall()
        assert not conn.execute("SELECT id FROM recruitment.application_decisions WHERE run_id=%s", (int(run),)).fetchall()
        assert not conn.execute("SELECT id FROM recruitment.audit_logs WHERE job_id=%s", (job,)).fetchall()
    service.create_decision(actor, application, "decision", body)
    with intake.transaction(org) as conn:
        assert conn.execute("SELECT reason FROM recruitment.evaluation_reviews WHERE run_id=%s",
                            (int(run),)).fetchone()["reason"] == "Verified manually"


def test_implicit_advance_requires_hr_queue(hr_app, verification_api):
    _, evaluation, routing, _, _, actor, _, org, _, application, _ = hr_app
    client, url, auth = verification_api
    run = evaluation.create(actor, application, 1, 1, "run")["runId"]
    evaluation.process(org, int(run))
    route = routing.route_run(org, int(run))
    response = client.post(url + "/routing-decisions", headers={**auth, "Idempotency-Key": "override"},
                           json={"runId": str(run), "previousDecisionId": route["id"], "expectedVersion": 2,
                                 "route": "manual_review", "reason": "Check materials"})
    assert response.status_code == 201
    response = client.post(url + "/decisions", headers={**auth, "Idempotency-Key": "advance"},
                           json={"runId": str(run), "expectedVersion": 3, "decision": "advance", "reason": "Proceed"})
    assert response.status_code == 409 and response.json()["error"]["code"] == "manual_review_required"
    with hr_app[0].transaction(org) as conn:
        assert conn.execute("SELECT revision FROM recruitment.applications WHERE id=%s",
                            (application,)).fetchone()["revision"] == 3
        assert not conn.execute("SELECT id FROM recruitment.evaluation_reviews WHERE run_id=%s", (int(run),)).fetchall()
