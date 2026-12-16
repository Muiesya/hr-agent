import os
from pathlib import Path
from uuid import uuid4

import psycopg
import pytest
from fastapi.testclient import TestClient
from psycopg import sql
from psycopg.conninfo import conninfo_to_dict, make_conninfo

from db_grants import lock_runtime_grants
from hr_agent.api import create_app
from hr_agent.erasure import ErasureService
from hr_agent.jobs import JobService
from test_agent_tasks import mail_app
from test_evaluation import evaluation_app
from test_hr_review import hr_app
from test_ingest import make_docx, upload_file
from test_routing import routing_app


@pytest.fixture
def governance(mail_app):
    from hr_agent.admin import AdminService
    from hr_agent.sessions import SessionService

    intake, evaluation, routing, hr, codec, hr_actor, hr_token, org, app_id, _, _, _, _, mail = mail_app
    dsn = os.environ["HR_AGENT_TEST_DSN"]
    governance_role = "governance_" + uuid4().hex
    admin_subject = "administrator-" + uuid4().hex
    scripts = Path(__file__).resolve().parents[1] / "database" / "roles"
    hr_role = conninfo_to_dict(intake.dsn)["options"].removeprefix("-c role=")
    with psycopg.connect(dsn) as conn:
        lock_runtime_grants(conn)
        conn.execute(sql.SQL("CREATE ROLE {} NOLOGIN").format(sql.Identifier(governance_role)))
        for name, variable, role in [("session_runtime.sql", "intake_role", hr_role),
                                     ("admin_runtime.sql", "admin_role", governance_role),
                                     ("jobs_runtime.sql", "intake_role", hr_role)]:
            source = (scripts / name).read_text(encoding="utf-8")
            conn.execute(source.replace(f':"{variable}"', sql.Identifier(role).as_string(conn)))
        job, = conn.execute("SELECT job_id FROM recruitment.applications WHERE (org_id,id)=(%s,%s)",
                            (org, app_id)).fetchone()
        other_org, = conn.execute("INSERT INTO recruitment.organizations(name) VALUES ('Other tenant') RETURNING id").fetchone()
        other_user, = conn.execute("INSERT INTO recruitment.users(subject_id) VALUES (%s) RETURNING id",
                                   (admin_subject + "-other",)).fetchone()
        conn.execute("INSERT INTO recruitment.org_memberships VALUES (%s,%s,'admin',true)", (other_org, other_user))
        foreign_job, = conn.execute("INSERT INTO recruitment.jobs(org_id,status) VALUES (%s,'open') RETURNING id",
                                     (other_org,)).fetchone()
        other_job, = conn.execute("INSERT INTO recruitment.jobs(org_id,status) VALUES (%s,'open') RETURNING id",
                                   (org,)).fetchone()
        admin_id, = conn.execute("INSERT INTO recruitment.users(subject_id) VALUES (%s) RETURNING id",
                                 (admin_subject,)).fetchone()
        conn.execute("INSERT INTO recruitment.org_memberships VALUES (%s,%s,'admin',true)", (org, admin_id))
        hr_id, = conn.execute("SELECT id FROM recruitment.users WHERE subject_id=%s", (hr_actor.subject,)).fetchone()
        conn.execute("INSERT INTO recruitment.job_hr_grants(org_id,job_id,user_id) VALUES (%s,%s,%s)", (org, other_job, hr_id))
    restricted = make_conninfo(dsn, options=f"-c role={governance_role}")
    app = create_app(intake, codec, evaluation, routing, hr, mail, JobService(intake, codec),
                     sessions=SessionService(intake, codec, secure=False),
                     erasure=ErasureService(intake), admin=AdminService(restricted))
    with TestClient(app) as client:
        yield {
            "client": client, "intake": intake, "evaluation": evaluation, "codec": codec, "hr_actor": hr_actor,
            "org": org, "other_org": other_org, "job": job, "other_job": other_job, "foreign_job": foreign_job,
            "admin_id": admin_id, "admin_subject": admin_subject, "other_user": other_user, "hr_id": hr_id,
            "admin": {"Authorization": "Bearer " + codec.issue(kind="admin", subject=admin_subject, org_id=org)},
            "hr": {"Authorization": f"Bearer {hr_token}"}, "dsn": dsn, "restricted": restricted,
        }


def post(client, url, auth, key, payload=None):
    return client.post(url, headers={**auth, "Idempotency-Key": key}, json=payload)


def test_admin_cookie_governance(governance):
    s = governance
    login = {"orgId": str(s["org"]), "token": s["admin"]["Authorization"].removeprefix("Bearer ")}
    assert s["client"].post("/api/v1/auth/session", json=login).status_code == 201
    assert s["client"].get(f"/api/v1/organizations/{s['org']}/admin/members").status_code == 200


def test_admin_governs_own_members_grants_and_secret_references(governance):
    s = governance
    client, auth = s["client"], s["admin"]
    base = f"/api/v1/organizations/{s['org']}/admin"
    members_path = base + "/members"
    grants_path = base + f"/jobs/{s['job']}/grants"
    account_path = base + "/communication-accounts"
    assert client.get(members_path, headers=auth).status_code == 200
    assert client.get(members_path, headers=s["hr"]).status_code == 404
    mismatched_kind = s["codec"].issue(kind="admin", subject=s["hr_actor"].subject, org_id=s["org"])
    assert client.get(members_path, headers={"Authorization": f"Bearer {mismatched_kind}"}).status_code == 404
    mismatched_member = s["codec"].issue(kind="hr", subject=s["admin_subject"], org_id=s["org"])
    assert client.get(members_path, headers={"Authorization": f"Bearer {mismatched_member}"}).status_code == 404
    own_member_ids = {item["userId"] for item in client.get(members_path, headers=auth).json()["items"]}
    assert str(s["other_user"]) not in own_member_ids
    # Matching the path is insufficient when the token subject has no admin membership in that tenant.
    foreign_token = s["codec"].issue(kind="admin", subject=s["admin_subject"], org_id=s["other_org"])
    foreign_path = base.replace(f"/{s['org']}/admin", f"/{s['other_org']}/admin") + "/members"
    assert client.get(foreign_path, headers=auth).status_code == 404
    assert client.get(foreign_path, headers={"Authorization": f"Bearer {foreign_token}"}).status_code == 404
    assert client.get(base + f"/jobs/{s['foreign_job']}/grants", headers=auth).status_code == 404
    with psycopg.connect(s["restricted"]) as conn:
        conn.execute("SELECT set_config('hr_agent.org_id',%s,true)", (str(s["org"]),))
        assert conn.execute("SELECT 1 FROM recruitment.org_memberships WHERE org_id=%s", (s["other_org"],)).fetchone() is None
        assert conn.execute("SELECT recruitment.org_admin(%s,%s)", (s["admin_subject"], s["other_org"])).fetchone() == (None,)
        with pytest.raises(psycopg.errors.InsufficientPrivilege), conn.transaction():
            conn.execute("SELECT subject_id FROM recruitment.users")
        with pytest.raises(psycopg.errors.InsufficientPrivilege), conn.transaction():
            conn.execute("DELETE FROM recruitment.job_hr_grants")
        with pytest.raises(psycopg.errors.CheckViolation, match="mail credential reference must be a vault path"), conn.transaction():
            conn.execute("INSERT INTO recruitment.communication_accounts(org_id,provider,external_key,credential_ref) "
                         "VALUES (%s,'mail','unsafe-account','raw-password')", (s["org"],))

    member = {"subjectId": "new-member-" + uuid4().hex, "role": "hr"}
    assert client.post(members_path, headers=auth, json=member).status_code == 400
    added = post(client, members_path, auth, "member", member)
    assert added.status_code == 201 and added.json()["active"], added.json()
    assert post(client, members_path, auth, "member", member).json() == added.json()
    changed = post(client, members_path, auth, "member", {**member, "active": False})
    assert changed.status_code == 409 and changed.json()["error"]["code"] == "idempotency_conflict"
    user_id = added.json()["userId"]
    assert post(client, grants_path, auth, "grant", {"userId": user_id}).status_code == 201
    assert post(client, members_path, auth, "disable", {**member, "active": False}).json()["active"] is False
    assert post(client, grants_path, auth, "disabled-grant", {"userId": user_id}).status_code == 409
    inactive = {item["userId"]: item for item in client.get(grants_path, headers=auth).json()["items"]}
    assert inactive[user_id]["effective"] is False
    assert post(client, members_path, auth, "enable", {**member, "active": True}).json()["active"] is True

    account = {"provider": "mail", "externalKey": "tenant-inbox", "credentialRef": "vault://mail/pilot"}
    assert post(client, account_path, auth, "literal", {**account, "credentialRef": "raw-password"}).status_code == 400
    assert post(client, account_path, auth, "inline", {**account, "credentialRef": "vault://user:secret@host"}).status_code == 400
    assert post(client, account_path, auth, "token", {**account, "apiToken": "private-api-token"}).status_code == 400
    assert post(client, account_path, auth, "cross-command-key", {**account, "password": "secret"}).status_code == 400
    registered = post(client, account_path, auth, "account", account)
    assert registered.status_code == 201, registered.json()
    assert "credentialRef" not in registered.json()
    account_id = registered.json()["id"]
    assert post(client, account_path, auth, "account", account).json() == registered.json()
    assert post(client, account_path + f"/{account_id}/deactivations", auth, "deactivate").json()["active"] is False
    with psycopg.connect(s["dsn"]) as conn:
        stored = conn.execute("SELECT provider,external_key,credential_ref,active FROM recruitment.communication_accounts "
                              "WHERE (org_id,id)=(%s,%s)", (s["org"], int(account_id))).fetchone()
        assert stored == ("mail", "tenant-inbox", "vault://mail/pilot", False)
        events = conn.execute("SELECT action,actor_kind,actor_user_id,after_values FROM recruitment.audit_logs "
                               "WHERE org_id=%s ORDER BY id", (s["org"],)).fetchall()
    assert [event[0] for event in events] == ["admin_member_upserted", "admin_job_grant_assigned",
                                             "admin_member_upserted", "admin_member_upserted",
                                             "admin_communication_account_created", "admin_communication_account_deactivated"]
    assert all(event[1:3] == ("admin", s["admin_id"]) for event in events)
    assert "vault://mail/pilot" not in str(events)


def test_revocation_blocks_existing_token_and_original_download(governance):
    s = governance
    client, hr, admin = s["client"], s["hr"], s["admin"]
    org, job, actor = s["org"], s["job"], s["hr_actor"]
    root = f"/api/v1/organizations/{org}"
    job_url = f"{root}/jobs/{job}"
    manifest = upload_file(client, job_url, hr["Authorization"].removeprefix("Bearer "),
                           make_docx(["Name: Governed Candidate", "Skills", "Python"]), "governance-upload")
    submitted = post(client, job_url + "/imports", hr, "governance-import", manifest)
    assert submitted.status_code == 202, submitted.json()
    s["intake"].process_batch(org, int(submitted.json()["id"]))
    candidate = next(row for row in client.get(job_url + "/applications", headers=hr).json()["items"]
                     if row["displayName"] == "Governed Candidate")
    application = int(candidate["id"])
    scope = f"{root}/applications/{application}"
    evaluation = s["evaluation"]
    run = int(evaluation.create(actor, application, 1, candidate["version"], "governed")["runId"])
    evaluation.process(org, run)
    evidence_id = evaluation.get(actor, application, run)["dimensions"][0]["evidenceIds"][0]
    evidence_path = scope + f"/evidence/{evidence_id}"
    download = client.get(evidence_path + "/source", headers=hr).json()["url"]
    erasure = post(client, job_url + f"/candidates/{candidate['candidateId']}/erasure-requests", hr,
                   "erasure", {"reason": "Consent withdrawn"})
    assert erasure.status_code == 201, erasure.json()
    reads = [job_url, job_url + "/applications", job_url + f"/applications/{application}",
             job_url + f"/candidates/{candidate['candidateId']}", scope + f"/evaluations/{run}",
             evidence_path, evidence_path + "/source", download, erasure.headers["Location"]]
    candidate_token = s["codec"].issue(kind="candidate", subject="candidate", org_id=org, job_id=job)
    for denied in [admin, {"Authorization": f"Bearer {candidate_token}"}]:
        assert all(client.get(path, headers=denied).status_code == 404 for path in reads)
    for resource, payload in [("reviews", {"runId": str(run), "decision": "confirm", "reason": "Denied"}),
                              ("decisions", {"runId": str(run), "reviewId": "1", "expectedVersion": 1,
                                             "decision": "hold", "reason": "Denied"})]:
        assert post(client, scope + "/" + resource, admin, "denied", payload).status_code == 404
    assert all(client.get(path, headers=hr).status_code == 200 for path in reads)
    revoke_path = f"{root}/admin/jobs/{job}/grants/{s['hr_id']}/revocations"
    revoked = post(client, revoke_path, admin, "revoke")
    assert revoked.status_code == 200 and revoked.json()["revokedAt"], revoked.json()
    assert post(client, revoke_path, admin, "revoke").json() == revoked.json()
    assert all(client.get(path, headers=hr).status_code == 404 for path in reads)
    jobs = client.get(root + "/jobs", headers=hr).json()["items"]
    assert [entry["id"] for entry in jobs] == [str(s["other_job"])]
    assert client.get(f"{root}/jobs/{s['other_job']}", headers=hr).status_code == 200
    assert post(client, f"{root}/admin/jobs/{job}/grants", admin, "restore", {"userId": str(s["hr_id"])}).status_code == 201
    assert client.get(download, headers=hr).status_code == 200
    with psycopg.connect(s["dsn"]) as conn:
        logged = conn.execute("SELECT count(*) FROM recruitment.audit_logs WHERE org_id=%s "
                              "AND action='admin_job_grant_revoked' AND actor_kind='admin'", (org,)).fetchone()[0]
        assert logged == 1
