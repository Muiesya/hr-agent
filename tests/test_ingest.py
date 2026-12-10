import hashlib
import io
import os
import uuid
from pathlib import Path

import pytest
from docx import Document

from hr_agent.resume import parse_resume


def make_docx(lines):
    document = Document()
    for line in lines:
        document.add_paragraph(line)
    output = io.BytesIO()
    document.save(output)
    return output.getvalue()


def test_docx_retains_locations_and_marks_fields_missing():
    data = make_docx(["姓名：陈明", "邮箱：fixture@example.invalid", "技能", "Python"])
    parsed = parse_resume(data, "application/vnd.openxmlformats-officedocument.wordprocessingml.document")
    assert parsed.fields["name"][0].value == "陈明"
    assert parsed.fields["skills"][0].location == {"paragraph": 4, "start": 0, "end": 6}
    assert "education" in parsed.missing_fields
    assert "work" in parsed.missing_fields


def test_pdf_reads_literal_text_with_page_locations():
    import pypdf
    from pypdf.generic import DecodedStreamObject, DictionaryObject, NameObject

    writer = pypdf.PdfWriter()
    page = writer.add_blank_page(width=240, height=240)
    page[NameObject("/Resources")] = DictionaryObject({
        NameObject("/Font"): DictionaryObject({
            NameObject("/F1"): DictionaryObject({
                NameObject("/Type"): NameObject("/Font"),
                NameObject("/Subtype"): NameObject("/Type1"),
                NameObject("/BaseFont"): NameObject("/Helvetica"),
            }),
        }),
    })
    stream = DecodedStreamObject()
    stream.set_data(b"BT /F1 12 Tf 10 30 Td (Email: fixture@example.invalid) Tj ET")
    page[NameObject("/Contents")] = writer._add_object(stream)
    output = io.BytesIO()
    writer.write(output)
    parsed = parse_resume(output.getvalue(), "application/pdf")
    assert parsed.fields["email"][0].value == "fixture@example.invalid"
    assert parsed.fields["email"][0].location["page"] == 1


@pytest.fixture()
def live_ingest(tmp_path):
    dsn = os.environ.get("HR_AGENT_TEST_DSN")
    if not dsn:
        pytest.skip("HR_AGENT_TEST_DSN requires a freshly migrated PostgreSQL database")

    import psycopg
    from fastapi.testclient import TestClient
    from psycopg import sql
    from psycopg.conninfo import make_conninfo
    from hr_agent.api import create_app
    from hr_agent.auth import TokenCodec
    from hr_agent.ingest import IntakeService

    suffix = uuid.uuid4().hex
    role = "intake_test_" + suffix
    codec = TokenCodec(b"test-signing-key-with-32-bytes-0000")
    with psycopg.connect(dsn) as conn:
        conn.execute(sql.SQL("CREATE ROLE {} NOLOGIN").format(sql.Identifier(role)))
        grants = Path(__file__).resolve().parents[1] / "database" / "roles" / "intake_runtime.sql"
        conn.execute(grants.read_text(encoding="utf-8").replace(':"intake_role"', sql.Identifier(role).as_string(conn)))
        org = conn.execute("INSERT INTO recruitment.organizations(name) VALUES (%s) RETURNING id", (suffix,)).fetchone()[0]
        user = conn.execute("INSERT INTO recruitment.users(subject_id) VALUES (%s) RETURNING id", (suffix,)).fetchone()[0]
        conn.execute("INSERT INTO recruitment.org_memberships VALUES (%s,%s,'hr',true)", (org, user))
        job = conn.execute(
            "INSERT INTO recruitment.jobs(org_id,status,public_job_key) VALUES (%s,'open',%s) RETURNING id",
            (org, suffix),
        ).fetchone()[0]
        conn.execute("INSERT INTO recruitment.job_hr_grants(org_id,job_id,user_id) VALUES (%s,%s,%s)", (org, job, user))
    service = IntakeService(
        make_conninfo(dsn, options=f"-c role={role}"), tmp_path, b"test-identity-key-with-32-bytes-00",
    )
    with TestClient(create_app(service, codec)) as client:
        yield client, service, codec, dsn, org, job, suffix


def upload_file(client, scope, token, content, key):
    media = "application/vnd.openxmlformats-officedocument.wordprocessingml.document"
    headers = {"Authorization": f"Bearer {token}", "Idempotency-Key": key}
    session = client.post(
        f"{scope}/upload-sessions", headers=headers,
        json={"files": [{"filename": "resume.docx", "mediaType": media, "sizeBytes": len(content)}]},
    )
    assert session.status_code == 201, session.json()
    session = session.json()
    upload = session["uploads"][0]
    response = client.put(upload["uploadUrl"], content=content, headers={**headers, "Content-Type": media})
    assert response.status_code == 204
    return {
        "uploadSessionId": session["id"], "files": [
            {"fileId": upload["fileId"], "contentDigest": hashlib.sha256(content).hexdigest()}
        ],
    }


def test_two_intake_channels_replay_and_provenance(live_ingest):
    import psycopg

    client, service, codec, dsn, org, job, key = live_ingest
    hr = codec.issue(kind="hr", subject=key, org_id=org)
    candidate = codec.issue(kind="candidate", subject="candidate-fixture", org_id=org, job_id=job)
    hr_scope = f"/api/v1/organizations/{org}/jobs/{job}"
    public_scope = f"/api/v1/public/jobs/{key}"
    original = make_docx(["Name: Alice", "Email: fixture@example.invalid", "Skills", "Python"])
    hr_body = upload_file(client, hr_scope, hr, original, "hr-upload")
    hr_headers = {"Authorization": f"Bearer {hr}", "Idempotency-Key": "import-one"}
    first = client.post(f"{hr_scope}/imports", headers=hr_headers, json=hr_body)
    assert first.status_code == 202, first.json()
    first_id = first.json()["id"]
    assert client.post(f"{hr_scope}/imports", headers=hr_headers, json=hr_body).json()["id"] == first_id
    service.process_batch(org, int(first_id))

    public_body = upload_file(client, public_scope, candidate, original, "public-upload")
    public_headers = {"Authorization": f"Bearer {candidate}", "Idempotency-Key": "public-one"}
    public = client.post(
        f"{public_scope}/applications", headers=public_headers,
        json={**public_body, "contact": {"email": "fixture@example.invalid"}, "privacyNoticeVersion": "v1"},
    )
    assert public.status_code == 202, public.json()
    service.process_batch(org, int(public.json()["id"]))
    status = client.get(
        f"/api/v1/public/submissions/{public.json()['id']}",
        headers={"Authorization": f"Bearer {public.json()['statusToken']}"},
    )
    assert status.json()["status"] == "received"
    assert "files" not in status.json()

    with psycopg.connect(dsn) as conn:
        assert conn.execute(
            "SELECT count(*), count(DISTINCT candidate_id) FROM recruitment.candidate_sources WHERE org_id=%s",
            (org,),
        ).fetchone() == (2, 1)
        assert conn.execute("SELECT count(*) FROM recruitment.resumes WHERE org_id=%s", (org,)).fetchone()[0] == 2
        assert conn.execute("SELECT count(*) FROM recruitment.applications WHERE org_id=%s", (org,)).fetchone()[0] == 1


def test_format_failure_and_organization_boundary(live_ingest):
    client, service, codec, dsn, org, job, key = live_ingest
    scope = f"/api/v1/organizations/{org}/jobs/{job}"
    hr = codec.issue(kind="hr", subject=key, org_id=org)
    headers = {"Authorization": f"Bearer {hr}", "Idempotency-Key": "one"}
    rejected = client.post(
        f"{scope}/upload-sessions", headers=headers,
        json={"files": [{"filename": "run.exe", "mediaType": "application/octet-stream", "sizeBytes": 12}]},
    )
    assert rejected.status_code == 415
    wrong_scope = f"/api/v1/organizations/{org + 1}/jobs/{job}"
    assert client.post(
        f"{wrong_scope}/upload-sessions", headers=headers,
        json={"files": [{"filename": "resume.pdf", "mediaType": "application/pdf", "sizeBytes": 5}]},
    ).status_code == 404

    malformed = upload_file(client, scope, hr, b"PK\x03\x04broken zip", "bad-upload")
    accepted = client.post(f"{scope}/imports", headers=headers, json=malformed)
    assert accepted.status_code == 202
    service.process_batch(org, int(accepted.json()["id"]))
    status = client.get(f"{scope}/imports/{accepted.json()['id']}", headers=headers).json()
    assert status["files"][0]["status"] == "failed"
    assert status["files"][0]["errorCode"] == "invalid_document"


def test_weak_match_requires_explicit_idempotent_merge(live_ingest):
    import psycopg

    client, service, codec, dsn, org, job, key = live_ingest
    hr = codec.issue(kind="hr", subject=key, org_id=org)
    base = f"/api/v1/organizations/{org}/jobs/{job}"
    for index, skill in enumerate(("Python", "SQL")):
        content = make_docx(["Name: Same Name", "Skills", skill])
        headers = {"Authorization": f"Bearer {hr}", "Idempotency-Key": f"submit-{index}"}
        upload = upload_file(client, base, hr, content, f"upload-{index}")
        response = client.post(f"{base}/imports", json=upload, headers=headers)
        assert response.status_code == 202, response.json()
        batch_id = response.json()["id"]
        if index == 0:
            first_batch_id = batch_id
        service.process_batch(org, int(batch_id))
    status = client.get(f"{base}/imports/{batch_id}", headers=headers).json()
    assert status["files"][0]["errorCode"] == "possible_duplicate"
    first_batch = client.get(f"{base}/imports/{first_batch_id}", headers=headers).json()
    target = first_batch["files"][0]["candidateId"]
    source = status["files"][0]["candidateId"]
    card = client.get(f"{base}/candidates/{source}", headers=headers)
    assert card.status_code == 200
    assert len(card.json()["authorizedResumeIds"]) == 1
    with psycopg.connect(dsn) as conn:
        rows = conn.execute(
            "SELECT id FROM recruitment.candidates WHERE org_id=%s AND canonical_candidate_id IS NULL ORDER BY id",
            (org,),
        ).fetchall()
    assert {str(row[0]) for row in rows} == {target, source}
    headers["Idempotency-Key"] = "merge"
    body = {"sourceCandidateId": source, "targetCandidateId": target, "decision": "merged",
            "reason": "Confirmed duplicate using separate HR verification"}
    first = client.post(f"{base}/candidate-merge-reviews", json=body, headers=headers)
    assert first.status_code == 201, first.json()
    replay = client.post(f"{base}/candidate-merge-reviews", json=body, headers=headers)
    assert replay.json() == first.json()
    with psycopg.connect(dsn) as conn:
        assert conn.execute(
            "SELECT canonical_candidate_id FROM recruitment.candidates WHERE (org_id,id)=(%s,%s)", (org, source),
        ).fetchone()[0] == int(target)
        assert conn.execute(
            "SELECT count(DISTINCT candidate_id) FROM recruitment.resumes WHERE org_id=%s", (org,),
        ).fetchone()[0] == 2
        assert conn.execute(
            "SELECT count(*) FROM recruitment.candidate_merge_events WHERE org_id=%s", (org,),
        ).fetchone()[0] == 1
