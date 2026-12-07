import os

from test_agent_tasks import mail_app
from test_evaluation import evaluation_app
from test_hr_review import hr_app
from test_ingest import make_docx, upload_file
from test_routing import routing_app


def test_public_submission_to_evidence_review_and_hr_decision(mail_app):
    import psycopg
    from fastapi.testclient import TestClient

    from hr_agent.api import create_app
    from hr_agent.screening import ScreeningRunner

    intake, evaluation, routing, hr, codec, _, token, org, fixture_app, _, _, _, _, mail = mail_app
    with psycopg.connect(os.environ["HR_AGENT_TEST_DSN"]) as connection:
        job_id = connection.execute(
            "SELECT job_id FROM recruitment.applications WHERE (org_id,id)=(%s,%s)", (org, fixture_app),
        ).fetchone()[0]
        key = f"qa-public-{org}"
        connection.execute(
            "UPDATE recruitment.jobs SET public_job_key=%s WHERE (org_id,id)=(%s,%s)", (key, org, job_id),
        )
        connection.execute(
            """INSERT INTO recruitment.job_versions(org_id,job_id,version,title,jd,openings)
               VALUES (%s,%s,3,'Engineer','Evidence-based screening fixture',1)""", (org, job_id),
        )
        connection.execute(
            """INSERT INTO recruitment.job_requirements(org_id,job_id,job_version,kind,description,rule_config)
               VALUES (%s,%s,3,'required','Python','{"accept":["Python"],"reject":[],"fields":["skills"]}')""",
            (org, job_id),
        )
        connection.execute(
            """INSERT INTO recruitment.job_evaluation_dimensions(org_id,job_id,job_version,name,rubric,weight)
               VALUES (%s,%s,3,'Python','Score documented use of Python',1)""", (org, job_id),
        )
        connection.execute(
            "UPDATE recruitment.job_versions SET published_at=now() WHERE (org_id,job_id,version)=(%s,%s,3)",
            (org, job_id),
        )
    public = codec.issue(kind="candidate", subject="fixture-casey", org_id=org, job_id=job_id)
    private_email = "fixture-casey@example.invalid"
    job_url = f"/api/v1/organizations/{org}/jobs/{job_id}"
    public_path = f"/api/v1/public/jobs/{key}"
    with TestClient(create_app(intake, codec, evaluation, routing, hr, mail)) as client:
        document = make_docx(["Name: Casey", f"Email: {private_email}", "Skills", "Python"])
        manifest = upload_file(client, public_path, public, document, "mvp-upload")
        submission = client.post(public_path + "/applications", json={
            **manifest, "contact": {"email": private_email}, "privacyNoticeVersion": "fixture-v1"
        }, headers={"Authorization": f"Bearer {public}", "Idempotency-Key": "mvp-submission"})
        assert submission.status_code == 202, submission.json()
        intake.process_batch(org, int(submission.json()["id"]))
        runner = ScreeningRunner(intake, evaluation, routing)
        runner.schedule(org)
        runner.sweep(org)
        runner.sweep(org)
        auth = {"Authorization": f"Bearer {token}"}
        items = client.get(job_url + "/applications", headers=auth).json()["items"]
        casey = next(item for item in items if item["displayName"] == "Casey")
        assert casey["activeRoute"] == "hr_review"
        application_id, run_id = casey["id"], casey["currentRunId"]
        scope = f"/api/v1/organizations/{org}/applications/{application_id}"
        scored = client.get(f"{scope}/evaluations/{run_id}", headers=auth).json()
        assert scored["dimensions"][0]["score"] == 80
        evidence_id = scored["dimensions"][0]["evidenceIds"][0]
        source = client.get(f"{scope}/evidence/{evidence_id}", headers=auth).json()
        assert source["excerpt"] == "Python" and source["locator"]["paragraph"] == 4
        grant = client.get(source["sourceUrl"], headers=auth).json()
        assert client.get(grant["url"], headers=auth).content == document
        assert client.get(grant["url"], headers={"Authorization": f"Bearer {public}"}).status_code == 404
        review = client.post(scope + "/reviews", json={
            "runId": run_id, "decision": "confirm", "reason": "Verified original evidence"
        }, headers={**auth, "Idempotency-Key": "mvp-review"})
        assert review.status_code == 201, review.json()
        record = client.get(f"{job_url}/applications/{application_id}", headers=auth).json()
        decision = client.post(scope + "/decisions", json={
            "runId": run_id, "reviewId": review.json()["id"], "expectedVersion": record["version"],
            "decision": "advance", "reason": "Approve for human interview"
        }, headers={**auth, "Idempotency-Key": "mvp-decision"})
        assert decision.status_code == 201, decision.json()
        assert decision.json()["decision"] == "advance"
