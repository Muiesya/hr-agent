import os
import uuid
from pathlib import Path

import pytest

from hr_agent.evaluation_rules import Evidence, EvaluationError, determine_hard, validate_model


def requirement():
    return {"id": 7, "description": "Python", "rule_config": {
        "accept": ["Python"], "reject": ["No Python experience"], "fields": ["skills", "response"]
    }}


def test_hard_conditions_distinguish_met_unmet_unknown_and_conflict():
    positive = Evidence(10, "skills", "Python", "resume")
    negative = Evidence(11, "response", "No Python experience", "response")
    assert determine_hard(requirement(), [positive])["result"] == "met"
    assert determine_hard(requirement(), [negative])["result"] == "unmet"
    assert determine_hard(requirement(), [])["result"] == "unknown"
    conflict = determine_hard(requirement(), [positive, negative])
    assert conflict["result"] == "conflict"
    assert {citation["id"] for citation in conflict["citations"]} == {10, 11}


def dimension(anchors):
    return {"id": 3, "status": "scored", "score": 80, "rationale": "Matches the rubric",
            "strengths": "Python", "limitations": "Scope unclear", "citations": anchors}


def test_model_must_quote_known_evidence_and_cannot_score_unknown():
    allowed = {10: Evidence(10, "skills", "Python", "resume")}
    accepted = validate_model({"requirements": [], "dimensions": [
        dimension([{"id": 10, "quote": "Python"}])]}, [], [3], allowed)
    assert accepted.dimensions[0].score == 80
    for invalid_citations in ([], [{"id": 11, "quote": "Python"}], [{"id": 10, "quote": "Invented"}]):
        with pytest.raises(EvaluationError):
            validate_model({"requirements": [], "dimensions": [dimension(invalid_citations)]}, [], [3], allowed)
    with pytest.raises(EvaluationError):
        validate_model({"requirements": [], "dimensions": [
            {**dimension([]), "status": "unknown", "score": 3}]}, [], [3], allowed)


class FixtureModel:
    version = "fixture-model-v1"

    def __init__(self, invalid=False):
        self.invalid = invalid

    def evaluate(self, payload):
        evidence = payload["evidence"][0]
        citation = {"id": evidence["id"], "quote": evidence["excerpt"] if not self.invalid else "Invented"}
        return {"requirements": [], "dimensions": [
            {**dimension([citation]), "id": payload["dimensions"][0]["id"]}
        ]}


@pytest.fixture
def evaluation_app(tmp_path):
    import psycopg
    from psycopg import sql
    from psycopg.conninfo import make_conninfo

    from hr_agent.auth import TokenCodec
    from hr_agent.evaluation import EvaluationService
    from hr_agent.ingest import IntakeService

    dsn = os.environ.get("HR_AGENT_TEST_DSN")
    if not dsn:
        pytest.skip("requires a freshly migrated PostgreSQL test database")
    subject = uuid.uuid4().hex
    role = "eval_test_" + subject
    codec = TokenCodec(b"test-signing-key-with-32-bytes-0000")
    with psycopg.connect(dsn) as connection:
        connection.execute(sql.SQL("CREATE ROLE {} NOLOGIN").format(sql.Identifier(role)))
        for filename in ("intake_runtime.sql", "evaluation_runtime.sql"):
            grants = Path(__file__).resolve().parents[1] / "database" / "roles" / filename
            connection.execute(grants.read_text(encoding="utf-8").replace(
                ':"intake_role"', sql.Identifier(role).as_string(connection),
            ))
        org = connection.execute(
            "INSERT INTO recruitment.organizations(name) VALUES (%s) RETURNING id", (subject,),
        ).fetchone()[0]
        user = connection.execute(
            "INSERT INTO recruitment.users(subject_id) VALUES (%s) RETURNING id", (subject,),
        ).fetchone()[0]
        job = connection.execute(
            "INSERT INTO recruitment.jobs(org_id,status) VALUES (%s,'open') RETURNING id", (org,),
        ).fetchone()[0]
        connection.execute("INSERT INTO recruitment.org_memberships VALUES (%s,%s,'hr',true)", (org, user))
        connection.execute("INSERT INTO recruitment.job_hr_grants VALUES (%s,%s,%s)", (org, job, user))
        connection.execute(
            """INSERT INTO recruitment.job_versions(org_id,job_id,version,title,jd,openings)
               VALUES (%s,%s,1,'Engineer','Published v1',1),(%s,%s,2,'Engineer','Published v2',1)""",
            (org, job, org, job),
        )
        connection.execute(
            """INSERT INTO recruitment.job_requirements(org_id,job_id,job_version,kind,description,rule_config)
               VALUES (%s,%s,1,'required','Can work with Python',
                       '{"accept":["Python"],"reject":["No Python experience"],"fields":["response"]}')""",
            (org, job),
        )
        connection.execute(
            """INSERT INTO recruitment.job_evaluation_dimensions(org_id,job_id,job_version,name,rubric,weight)
               VALUES (%s,%s,1,'Delivery','Evidence of prior Python work',1)""", (org, job),
        )
        connection.execute(
            "UPDATE recruitment.job_versions SET published_at=now() WHERE org_id=%s AND job_id=%s", (org, job),
        )
        candidate = connection.execute(
            "INSERT INTO recruitment.candidates(org_id) VALUES (%s) RETURNING id", (org,),
        ).fetchone()[0]
        application = connection.execute(
            "INSERT INTO recruitment.applications(org_id,job_id,candidate_id) VALUES (%s,%s,%s) RETURNING id",
            (org, job, candidate),
        ).fetchone()[0]
        request = connection.execute(
            """INSERT INTO recruitment.verification_requests(org_id,application_id,question_key,question)
               VALUES (%s,%s,'q-python','What did you use?') RETURNING id""", (org, application),
        ).fetchone()[0]
        connection.execute(
            """INSERT INTO recruitment.verification_responses(org_id,request_id,application_id,round,response)
               VALUES (%s,%s,%s,2,'Python')""", (org, request, application),
        )
    intake = IntakeService(make_conninfo(dsn, options=f"-c role={role}"), tmp_path,
                           b"test-identity-key-with-32-bytes-00")
    return intake, EvaluationService(intake, FixtureModel()), codec, org, application, subject


def test_api_preserves_snapshot_and_traceable_references(evaluation_app):
    from fastapi.testclient import TestClient

    from hr_agent.api import create_app

    intake, service, codec, org, application, subject = evaluation_app
    client = TestClient(create_app(intake, codec, evaluation=service))
    token = codec.issue(kind="hr", subject=subject, org_id=org)
    headers = {"Authorization": f"Bearer {token}", "Idempotency-Key": "v1"}
    path = f"/api/v1/organizations/{org}/applications/{application}/evaluations"
    request = {"jobVersion": 1, "expectedVersion": 1}
    accepted = client.post(path, headers=headers, json=request)
    assert accepted.status_code == 202, accepted.json()
    receipt = accepted.json()
    assert client.post(path, headers=headers, json=request).json() == receipt
    service.process(org, int(receipt["runId"]))
    result = client.get(receipt["statusUrl"], headers=headers).json()
    assert result["status"] == "complete"
    assert result["jobVersion"] == 1
    assert result["requirements"][0]["result"] == "met"
    assert result["dimensions"][0]["score"] == 80
    assert result["dimensions"][0]["rubric"] == "Evidence of prior Python work"
    evidence_id = result["dimensions"][0]["evidenceIds"][0]
    evidence = client.get(path.removesuffix("/evaluations") + f"/evidence/{evidence_id}", headers=headers).json()
    assert (evidence["excerpt"], evidence["questionId"], evidence["responseRound"]) == ("Python", "q-python", 2)


def test_invalid_provider_output_is_retained_without_publishing_a_score(evaluation_app):
    from hr_agent.evaluation import EvaluationService

    intake, _, codec, org, application, subject = evaluation_app
    service = EvaluationService(intake, FixtureModel(invalid=True))
    actor = codec.verify(codec.issue(kind="hr", subject=subject, org_id=org))
    run = service.create(actor, application, 1, 1, "invalid")["runId"]
    service.process(org, int(run))
    result = service.get(actor, application, int(run))
    assert result["status"] == "failed"
    assert result["errorCode"] == "invalid_model_output"
    assert not result["dimensions"]
    assert len(list(intake.root.glob("*.evaluation.json"))) == 1
