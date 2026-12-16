import os
from pathlib import Path

import pytest

from db_grants import lock_runtime_grants
from hr_agent.jobs import JobService

from test_agent_tasks import mail_app
from test_evaluation import evaluation_app
from test_hr_review import hr_app
from test_ingest import make_docx, upload_file
from test_routing import routing_app


@pytest.fixture
def prepared_app(mail_app):
    import psycopg
    from psycopg import sql
    from psycopg.conninfo import conninfo_to_dict

    from hr_agent.api import create_app

    intake, evaluation, routing, review, codec, _, token, org, _, _, _, _, _, communications = mail_app
    runtime_role = conninfo_to_dict(intake.dsn)["options"].removeprefix("-c role=")
    with psycopg.connect(os.environ["HR_AGENT_TEST_DSN"]) as connection:
        lock_runtime_grants(connection)
        grants = Path(__file__).resolve().parents[1] / "database" / "roles" / "jobs_runtime.sql"
        connection.execute(grants.read_text(encoding="utf-8").replace(
            ':"intake_role"', sql.Identifier(runtime_role).as_string(connection),
        ))
    app = create_app(intake, codec, evaluation, routing, review, communications, jobs=JobService(intake, codec))
    return app, intake, org, token


def test_create_publish_and_invite_candidate_through_supported_entry_points(prepared_app):
    from fastapi.testclient import TestClient

    app, _, org, token = prepared_app
    with TestClient(app) as client:
        org_url = f"/api/v1/organizations/{org}"
        auth = {"Authorization": f"Bearer {token}"}
        assert client.get("/").status_code == 200
        assert client.get("/assets/workbench.js").status_code == 200
        job = {"title": "Platform engineer", "jd": "Build a reliable delivery pipeline\nDocument reliable tests",
               "openings": 1, "requirements": [
                   {"description": "Python", "kind": "required", "accept": ["Python"], "reject": [], "fields": ["skills"]}
               ], "dimensions": [{"name": "Delivery", "rubric": "Score verified delivery", "weight": 1}]}
        created = client.post(org_url + "/jobs", json=job, headers={**auth, "Idempotency-Key": "create"})
        assert created.status_code == 201, created.json()
        explicit_exact = {**job, "requirements": [{**job["requirements"][0], "matchMode": "exact"}]}
        replay = client.post(org_url + "/jobs", json=explicit_exact, headers={**auth, "Idempotency-Key": "create"})
        assert replay.status_code == 201
        assert replay.json() == created.json()
        job_id = created.json()["id"]
        job_url = org_url + f"/jobs/{job_id}"
        invite = client.post(job_url + "/invitations", json={}, headers={**auth, "Idempotency-Key": "invite"})
        assert invite.status_code == 409
        published = client.post(job_url + "/versions/1/publish", json={"expectedVersion": 1},
                                headers={**auth, "Idempotency-Key": "publish"})
        assert published.status_code == 200, published.json()
        assert published.json()["publicationStatus"] == "published"
        invitation = client.post(job_url + "/invitations", json={}, headers={**auth, "Idempotency-Key": "invite"})
        assert invitation.status_code == 201, invitation.json()
        url, invite_token = invitation.json()["url"].split("#invite=", 1)
        assert client.get(url).status_code == 200
        public = "/api/v1/public/jobs/" + url.rsplit("/", 1)[-1]
        applicant = {"Authorization": f"Bearer {invite_token}", "Idempotency-Key": "submit"}
        assert client.get(public).status_code == 401
        assert client.get(public, headers=applicant).json()["title"] == job["title"]
        manifest = upload_file(client, public, invite_token, make_docx(["Skills", "Python"]), "upload")
        submitted = client.post(public + "/applications", headers=applicant,
                                json={**manifest, "contact": {"email": "candidate@example.invalid"},
                                      "privacyNoticeVersion": "pilot-v1"})
        assert submitted.status_code == 202, submitted.json()
        assert "statusToken" in submitted.json()
        token_rule = {**job["requirements"][0], "matchMode": "token"}
        updated = client.post(job_url + "/versions", headers={**auth, "Idempotency-Key": "new-draft"},
                              json={**job, "expectedVersion": 1, "title": "Platform engineer 2",
                                    "requirements": [token_rule]})
        assert updated.status_code == 201, updated.json()
        assert updated.json()["requirements"][0]["matchMode"] == "token"
        context_rule = {**token_rule, "matchMode": "context"}
        contextual = client.post(job_url + "/versions", headers={**auth, "Idempotency-Key": "context-draft"},
                                 json={**job, "expectedVersion": 2, "requirements": [context_rule]})
        assert contextual.status_code == 201, contextual.json()
        assert contextual.json()["requirements"][0]["matchMode"] == "context"
        same_key = client.post(job_url + "/versions", headers={**auth, "Idempotency-Key": "context-draft"},
                               json={**job, "expectedVersion": 2, "requirements": [token_rule]})
        assert same_key.status_code == 409 and same_key.json()["error"]["code"] == "idempotency_conflict"
        assert client.get(public, headers=applicant).json()["title"] == job["title"]
