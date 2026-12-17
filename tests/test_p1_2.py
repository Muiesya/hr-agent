import json
import os
from pathlib import Path
from uuid import uuid4

import pytest
import psycopg
from psycopg.types.json import Jsonb

from test_evaluation import evaluation_app
from test_hr_review import hr_app, verification_api
from test_routing import routing_app


def add_file(conn, org, job, application, *, email=None, reason=None, channel=None):
    batch = conn.execute(
        """INSERT INTO recruitment.intake_batches
           (org_id,job_id,channel,actor_subject,upload_key,upload_fingerprint,contact)
           VALUES (%s,%s,%s,'test',gen_random_uuid()::text,'test',%s) RETURNING id""",
        (org, job, channel or ("form" if email else "upload"), Jsonb({"email": email})),
    ).fetchone()[0]
    conn.execute(
        """INSERT INTO recruitment.intake_files
           (org_id,job_id,batch_id,application_id,filename,media_type,size_bytes,object_key,error_code)
           VALUES (%s,%s,%s,%s,'test.pdf','application/pdf',10,gen_random_uuid(),%s)""",
        (org, job, batch, application, reason),
    )
    return batch


@pytest.mark.parametrize("decision", ["merged", "rejected"])
def test_duplicate_candidates_scope_and_cursor(hr_app, verification_api, decision):
    *_, org, job, application, hidden = hr_app
    client, _, headers = verification_api
    base = f"/api/v1/organizations/{org}/jobs/{job}"
    url = base + "/duplicate-candidates"
    with psycopg.connect(os.environ["HR_AGENT_TEST_DSN"]) as conn:
        add_file(conn, org, job, application, reason="possible_duplicate")
        name = "Same Name"
        conn.execute("UPDATE recruitment.candidates SET display_name=%s WHERE id="
                     "(SELECT candidate_id FROM recruitment.applications WHERE id=%s)", (name, application))
        for index in range(12):
            candidate = conn.execute(
                "INSERT INTO recruitment.candidates(org_id,display_name) VALUES (%s,%s) RETURNING id",
                (org, name if index == 11 else f"Person {index}"),
            ).fetchone()[0]
            other = conn.execute(
                "INSERT INTO recruitment.applications(org_id,job_id,candidate_id) VALUES (%s,%s,%s) RETURNING id",
                (org, job, candidate),
            ).fetchone()[0]
            if index == 0:
                erased = candidate
                add_file(conn, org, job, other, reason="possible_duplicate")
                conn.execute("UPDATE recruitment.candidates SET erasure_started_at=now() WHERE id=%s", (erased,))
        for reason in ("possible_duplicate", "identity_conflict"):
            add_file(conn, org, job, other, reason=reason)
    first = client.get(url + "?limit=1", headers=headers).json()
    assert first["nextCursor"] == str(application)
    second = client.get(url + f"?limit=1&cursor={application}", headers=headers).json()
    assert second["nextCursor"] is None
    items = first["items"] + second["items"]
    assert client.get(url, headers=headers).json()["items"] == items
    assert [(i["applicationId"], i["reasonCode"]) for i in items] == [
        (str(application), "possible_duplicate"), (str(other), "identity_conflict")]
    assert items[0]["suggestedTargets"][0]["candidateId"] == str(candidate)
    for item in items:
        targets = {t["candidateId"] for t in item["suggestedTargets"]}
        assert str(erased) not in targets
        assert len(targets) == 10 and item["sourceCandidateId"] not in targets
    for path in (url.replace(f"jobs/{job}", f"jobs/{hidden}"),
                 url.replace(f"organizations/{org}", f"organizations/{org + 1}")):
        response = client.get(path, headers=headers)
        assert response.status_code == 404 and response.json()["error"]["code"] == "resource_not_found"
    response = client.post(base + "/candidate-merge-reviews", headers={**headers, "Idempotency-Key": "merge"},
                           json={"sourceCandidateId": str(candidate),
                                 "targetCandidateId": items[1]["suggestedTargets"][0]["candidateId"],
                                 "decision": decision, "reason": "Confirmed by HR"})
    assert response.status_code == 201
    assert str(other) not in {i["applicationId"] for i in client.get(url, headers=headers).json()["items"]}


def test_resume_email_extraction_isolation_ambiguity_and_erasure(hr_app, verification_api, monkeypatch):
    intake, *_, org, job, application, hidden = hr_app
    client, _, headers = verification_api
    url = f"/api/v1/organizations/{org}/jobs/{job}/applications/{application}"

    def details():
        return client.get(url, headers=headers).json()

    def upload(job_id, app_id):
        add_file(conn, org, job_id, app_id, channel="upload")
        source = conn.execute(
            """INSERT INTO recruitment.candidate_sources
               (org_id,candidate_id,channel,submission_key,purpose,processing_basis)
               VALUES (%s,%s,'upload',gen_random_uuid()::text,'recruitment','authorized_hr_upload') RETURNING id""",
            (org, candidate),
        ).fetchone()[0]
        resume = conn.execute(
            """INSERT INTO recruitment.resumes(org_id,candidate_id,source_id,version,object_key,content_digest)
               VALUES (%s,%s,%s,1,gen_random_uuid()::text,'digest') RETURNING id""", (org, candidate, source),
        ).fetchone()[0]
        conn.execute("INSERT INTO recruitment.application_resumes(org_id,application_id,candidate_id,resume_id)"
                     " VALUES (%s,%s,%s,%s)", (org, app_id, candidate, resume))
        key = f"{uuid4()}.parsed.json"
        conn.execute("INSERT INTO recruitment.candidate_processing_records"
                     "(org_id,resume_id,attempt,status,parser_version,parsed_object_key)"
                     " VALUES (%s,%s,1,'complete','test',%s)", (org, resume, key))
        return intake.root / key

    def write(path, *emails):
        path.write_text(json.dumps({"fields": {"email": [{"value": v} for v in emails]}}), encoding="utf-8")

    candidate = int(details()["candidateId"])
    with psycopg.connect(os.environ["HR_AGENT_TEST_DSN"], autocommit=True) as conn:
        other = conn.execute(
            "INSERT INTO recruitment.applications(org_id,job_id,candidate_id) VALUES (%s,%s,%s) RETURNING id",
            (org, hidden, candidate),
        ).fetchone()[0]
        write(upload(hidden, other), "hidden@example.org")
        assert details()["resumeEmail"] is None
        path = upload(job, application)
        assert details()["resumeEmail"] is None
        write(path)
        assert details()["resumeEmail"] is None
        email = "person@example.org"
        write(path, email, email.upper())
        assert details()["resumeEmail"] is None
        write(path, email, f" {email} ", "invalid")
        result = details()
        assert result["resumeEmail"] == email and result["contactEmail"] is None
        monkeypatch.setattr(Path, "read_text", lambda *_a, **_kw: pytest.fail("read after erasure"))
        conn.execute("UPDATE recruitment.applications SET erasure_started_at=now() WHERE id=%s", (application,))
        assert details()["resumeEmail"] is None
        conn.execute("UPDATE recruitment.applications SET erasure_started_at=NULL WHERE id=%s", (application,))
        conn.execute("UPDATE recruitment.candidates SET erasure_started_at=now() WHERE id=%s", (candidate,))
        assert details()["resumeEmail"] is None


def test_contact_email_scope_ambiguity_and_erasure(hr_app, verification_api):
    *_, org, job, application, hidden = hr_app
    client, _, headers = verification_api
    url = f"/api/v1/organizations/{org}/jobs/{job}/applications/{application}"

    def details():
        return client.get(url, headers=headers).json()

    original = details()
    assert original["contactEmail"] is None
    candidate = int(original["candidateId"])
    with psycopg.connect(os.environ["HR_AGENT_TEST_DSN"], autocommit=True) as conn:
        other = conn.execute(
            "INSERT INTO recruitment.applications(org_id,job_id,candidate_id) VALUES (%s,%s,%s) RETURNING id",
            (org, hidden, candidate),
        ).fetchone()[0]
        add_file(conn, org, hidden, other, email="hidden@example.org")
        assert details() == original
        add_file(conn, org, job, application, email="upload@example.org", channel="upload")
        assert details() == original
        email = "person@example.org"
        batch = add_file(conn, org, job, application, email="dirty text")
        assert details() == original
        conn.execute("UPDATE recruitment.intake_batches SET contact=%s WHERE org_id=%s AND id=%s",
                     (Jsonb({"email": email}), org, batch))
        assert details() == {**original, "contactEmail": email}
        second = add_file(conn, org, job, application, email="different@example.org")
        assert details() == original
        conn.execute("UPDATE recruitment.intake_batches SET contact=%s WHERE org_id=%s AND id=%s",
                     (Jsonb({"email": email}), org, second))
        assert details()["contactEmail"] == email
        conn.execute("UPDATE recruitment.applications SET erasure_started_at=now() WHERE org_id=%s AND id=%s",
                     (org, application))
        assert details()["contactEmail"] is None
        conn.execute("UPDATE recruitment.applications SET erasure_started_at=NULL WHERE org_id=%s AND id=%s",
                     (org, application))
        assert details()["contactEmail"] == email
        conn.execute("UPDATE recruitment.candidates SET erasure_started_at=now() WHERE org_id=%s AND id=%s",
                     (org, candidate))
        assert details()["contactEmail"] is None


@pytest.mark.parametrize("query", ["limit=0", "limit=101", "cursor=bad"])
def test_duplicate_invalid_page(hr_app, verification_api, query):
    *_, org, job, _, _ = hr_app
    client, _, headers = verification_api
    response = client.get(f"/api/v1/organizations/{org}/jobs/{job}/duplicate-candidates?{query}", headers=headers)
    assert response.status_code == 400 and response.json()["error"]["code"] == "invalid_request"
