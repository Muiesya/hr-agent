from pathlib import Path

import pytest

from hr_agent.hr_review import HRReviewService, rank_scores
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
