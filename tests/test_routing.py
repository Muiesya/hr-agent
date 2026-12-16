import os
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

import pytest

from db_grants import lock_runtime_grants
from hr_agent.routing import RoutingService, decide_route
from test_evaluation import evaluation_app


@pytest.mark.parametrize(("result", "expected"), [
    ("met", "hr_review"), ("unmet", "manual_review"),
    ("unknown", "needs_info"), ("conflict", "manual_review"),
])
def test_requirement_outcome_maps_to_three_routes(result, expected):
    decision = decide_route(
        [{"id": 1, "kind": "required", "description": "Python", "result": result, "evidence_ids": [7]}],
        [{"status": "scored", "evidence_ids": [8]}],
    )
    assert decision.route == expected
    assert bool(decision.missing) == (result == "unknown")


def test_conflict_takes_priority_over_missing_and_score():
    decision = decide_route([
        {"id": 1, "kind": "required", "description": "Python", "result": "unknown", "evidence_ids": []},
        {"id": 2, "kind": "preferred", "description": "Projects", "result": "conflict", "evidence_ids": [9, 10]},
    ], [{"status": "scored", "evidence_ids": [8]}])
    assert decision.route == "manual_review"
    assert decision.evidence_ids == (8, 9, 10)


@pytest.fixture
def routing_app(evaluation_app):
    import psycopg
    from psycopg import sql
    from psycopg.conninfo import conninfo_to_dict

    intake, evaluation, codec, org, application, subject = evaluation_app
    dsn = os.environ["HR_AGENT_TEST_DSN"]
    runtime_role = conninfo_to_dict(intake.dsn)["options"].removeprefix("-c role=")
    with psycopg.connect(dsn) as connection:
        lock_runtime_grants(connection)
        grants = Path(__file__).resolve().parents[1] / "database" / "roles" / "routing_runtime.sql"
        connection.execute(grants.read_text(encoding="utf-8").replace(
            ':"intake_role"', sql.Identifier(runtime_role).as_string(connection),
        ))
    token = codec.issue(kind="hr", subject=subject, org_id=org)
    return intake, evaluation, RoutingService(intake), codec, codec.verify(token), token, org, application, dsn


def test_concurrent_routing_and_idempotent_human_override(routing_app):
    from fastapi.testclient import TestClient

    from hr_agent.api import create_app

    intake, evaluation, routing, codec, actor, token, org, application, _ = routing_app
    run = int(evaluation.create(actor, application, 1, 1, "run")["runId"])
    evaluation.process(org, run)
    with ThreadPoolExecutor(2) as pool:
        decisions = list(pool.map(lambda _: routing.route_run(org, run), range(2)))
    assert decisions[0]["id"] == decisions[1]["id"]
    assert decisions[0]["route"] == "hr_review"
    assert decisions[0]["evidenceIds"]
    path = f"/api/v1/organizations/{org}/applications/{application}/routing-decisions"
    with TestClient(create_app(intake, codec, evaluation=evaluation, routing=routing)) as client:
        headers = {"Authorization": f"Bearer {token}", "Idempotency-Key": "override"}
        body = {"runId": str(run), "previousDecisionId": decisions[0]["id"],
                "route": "manual_review", "expectedVersion": 2, "reason": "HR needs a manual cross-check"}
        response = client.post(path, headers=headers, json=body)
        assert response.status_code == 201, response.json()
        assert client.post(path, headers=headers, json=body).json() == response.json()
        projection = client.get(path, headers=headers).json()
    assert projection["current"]["route"] == "manual_review"
    assert projection["items"][1]["route"] == "hr_review"
    assert projection["current"]["reviewerId"]


def test_latest_run_wins_and_does_not_repeat_confirmed_questions(routing_app):
    import psycopg

    _, evaluation, routing, _, actor, _, org, application, dsn = routing_app
    with psycopg.connect(dsn) as connection:
        job = connection.execute(
            "SELECT job_id FROM recruitment.applications WHERE (org_id,id)=(%s,%s)", (org, application),
        ).fetchone()[0]
        connection.execute(
            """INSERT INTO recruitment.job_versions(org_id,job_id,version,title,jd,openings)
               VALUES (%s,%s,3,'Engineer','Need Java as well',1)""", (org, job),
        )
        connection.execute(
            """INSERT INTO recruitment.job_requirements(org_id,job_id,job_version,kind,description,rule_config)
               VALUES (%s,%s,3,'required','Java proof','{"accept":["Java"],"reject":[],"fields":["response"]}')""",
            (org, job),
        )
        connection.execute(
            "UPDATE recruitment.job_versions SET published_at=now() WHERE (org_id,job_id,version)=(%s,%s,3)",
            (org, job),
        )
    old = int(evaluation.create(actor, application, 1, 1, "old")["runId"])
    newest = int(evaluation.create(actor, application, 3, 1, "new")["runId"])
    evaluation.process(org, old)
    evaluation.process(org, newest)
    first = routing.route_run(org, newest)
    assert first["route"] == "needs_info"
    assert routing.route_run(org, old) is None
    next_run = int(evaluation.create(actor, application, 3, 2, "new-again")["runId"])
    evaluation.process(org, next_run)
    assert routing.route_run(org, next_run)["route"] == "needs_info"
    with psycopg.connect(dsn) as connection:
        questions = connection.execute(
            """SELECT question FROM recruitment.verification_requests
               WHERE org_id=%s AND application_id=%s AND status='pending' ORDER BY id""", (org, application),
        ).fetchall()
    assert [question for question, in questions if "Java proof" in question] == [
        "请补充能验证这项要求的具体经历或证据：Java proof"
    ]
