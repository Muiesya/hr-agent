import uuid

import pytest

from hr_agent.jobs_api import JobDraft, NewVersion, job_payload
from hr_agent.runtime import build_sessions
from hr_agent.sessions import COOKIE, SessionService
from test_ingest import live_ingest
from db_grants import lock_runtime_grants

SESSION = "/api/v1/auth/session"
LOGOUT = "/api/v1/auth/logout"
RULE = {"name": "Python", "requirements": [{"kind": "required", "description": "Python"}],
        "dimensions": [{"name": "Design", "rubric": "API design", "weight": 1}]}
DRAFT = {"title": "Engineer", "jd": "Build APIs", "openings": 1}


@pytest.fixture
def staff(live_ingest):
    import psycopg
    from fastapi.testclient import TestClient
    from psycopg.conninfo import conninfo_to_dict
    from hr_agent.api import create_app
    from hr_agent.communication import CommunicationService
    from hr_agent.jobs import JobService
    from hr_agent.migrate import DATABASE_DIR, ROLE_PHASES, run_script

    _, intake, codec, dsn, org, job, subject = live_ingest
    role = conninfo_to_dict(intake.dsn)["options"].removeprefix("-c role=")
    with psycopg.connect(dsn) as db:
        lock_runtime_grants(db)
        for phase in ROLE_PHASES:
            run_script(db, DATABASE_DIR / "roles" / f"{phase}_runtime.sql", role)
    app = create_app(intake, codec, jobs=JobService(intake, codec), communications=CommunicationService(intake, None),
                     sessions=SessionService(intake, codec, secure=False))
    with TestClient(app) as client, psycopg.connect(dsn, autocommit=True) as db:
        login = {"orgId": str(org), "token": codec.issue(kind="hr", subject=subject, org_id=org)}
        yield client, db, login, f"/api/v1/organizations/{org}"


def test_session_rotation_csrf_logout(staff):
    client, db, login, base = staff
    first = client.post(SESSION, json=login)
    assert first.status_code == 201
    assert "HttpOnly" in first.headers["set-cookie"] and "SameSite=lax" in first.headers["set-cookie"]
    assert client.get(SESSION).json() == first.json()
    old = client.cookies[COOKIE]
    second = client.post(SESSION, json=login)
    assert client.cookies[COOKIE] != old
    assert client.get(SESSION, headers={"Cookie": f"{COOKIE}={old}"}).status_code == 401
    csrf = {"X-CSRF-Token": second.json()["csrfToken"]}
    for headers in ({}, {"X-CSRF-Token": "wrong"}, {**csrf, "Origin": "https://evil.test"},
                    {**csrf, "Referer": "http://testserver:81/"}):
        assert client.post(LOGOUT, headers=headers).status_code == 403
    assert client.post(base + "/jobs", headers={"Idempotency-Key": "job"}, json=DRAFT).status_code == 403
    assert client.get(base + "/jobs", headers={"Authorization": "Bearer invalid"}).status_code == 401
    assert client.get("/api/v1/public/jobs/foo").status_code == 401
    assert client.get("/api/v1/public/submissions/1").status_code == 401
    assert client.post("/api/v1/public/jobs/foo/applications", json={}).status_code == 401
    assert client.post("/api/v1/webhooks/mail/fixture", json={}).status_code == 401
    current = client.cookies[COOKIE]
    assert client.post(LOGOUT, headers={**csrf, "Origin": "http://testserver"}).status_code == 204
    assert COOKIE not in client.cookies
    assert client.get(SESSION, headers={"Cookie": f"{COOKIE}={current}"}).status_code == 401
    assert db.execute("SELECT count(*) FROM recruitment.audit_logs WHERE org_id=%s AND action='session_revoked'",
                      (login["orgId"],)).fetchone()[0] == 2


def test_session_authorization_and_default_off(staff, live_ingest, monkeypatch):
    client, db, login, base = staff
    original, intake, codec, _, org, job, subject = live_ingest
    monkeypatch.delenv("HR_AGENT_SESSION_AUTH", raising=False)
    assert build_sessions(intake, codec) is None
    monkeypatch.setenv("HR_AGENT_SESSION_AUTH", "1")
    assert build_sessions(intake, codec).secure
    monkeypatch.setenv("HR_AGENT_SESSION_TTL_SECONDS", "86401")
    with pytest.raises(ValueError):
        build_sessions(intake, codec)
    assert client.post(SESSION, json={**login, "token": codec.issue(
        kind="candidate", subject=subject, org_id=org, job_id=job)}).status_code == 401
    assert client.post(SESSION, json=login).status_code == 201
    url = base + f"/jobs/{job}"
    original.cookies.set(COOKIE, client.cookies[COOKIE])
    assert original.get(url + "/imports/999999999").status_code == 401
    assert original.get(url + "/imports/999999999", headers={"Authorization": "Bearer " + login["token"]}).status_code == 404
    assert client.get(url).status_code == 200
    db.execute("DELETE FROM recruitment.job_hr_grants WHERE org_id=%s", (org,))
    assert client.get(url).status_code == 404
    db.execute("UPDATE recruitment.org_memberships SET active=false WHERE org_id=%s", (org,))
    assert client.get(base + "/job-rule-templates").status_code == 404
    assert client.get(SESSION).status_code == 401


def test_inactive_member_logout(staff):
    client, db, login, base = staff
    csrf = client.post(SESSION, json=login).json()["csrfToken"]
    cookie = client.cookies[COOKIE]
    org = (login["orgId"],)
    db.execute("UPDATE recruitment.org_memberships SET active=false WHERE org_id=%s", org)
    assert client.get(SESSION).status_code == 401
    assert client.post(LOGOUT).status_code == 403
    headers = {"X-CSRF-Token": csrf}
    assert client.post(LOGOUT, headers={**headers, "Origin": "https://evil.test"}).status_code == 403
    assert client.post(LOGOUT, headers=headers).status_code == 204
    assert COOKIE not in client.cookies
    assert db.execute("SELECT revoked_at FROM recruitment.auth_sessions WHERE org_id=%s", org).fetchone()[0]
    assert db.execute("SELECT action FROM recruitment.audit_logs WHERE org_id=%s AND action LIKE 'session_%%' "
                      "ORDER BY id", org).fetchall() == [("session_created",), ("session_revoked",)]
    db.execute("UPDATE recruitment.org_memberships SET active=true WHERE org_id=%s", org)
    assert client.get(base + "/jobs", headers={"Cookie": f"{COOKIE}={cookie}"}).status_code == 401


def test_templates_snapshot_and_deactivation(staff, live_ingest):
    client, db, login, base = staff
    _, _, codec, _, org, _, _ = live_ingest
    csrf = client.post(SESSION, json=login).json()["csrfToken"]
    templates = base + "/job-rule-templates"

    def post(url, body, key="create", **headers):
        return client.post(url, json=body, headers={"Idempotency-Key": key, "X-CSRF-Token": csrf, **headers})

    first = post(templates, RULE)
    assert first.status_code == 201
    tid = first.json()["id"]
    assert post(templates, RULE).json() == first.json()
    assert post(templates, {**RULE, "name": "other"}).json()["error"]["code"] == "idempotency_conflict"
    other = post(templates, RULE, "second").json()
    page = client.get(templates + "?limit=1").json()
    assert page["items"] == [first.json()]
    assert client.get(templates + "?cursor=" + page["nextCursor"]).json()["items"] == [other]
    detail = templates + "/" + tid
    assert client.get(detail).json() == first.json()
    draft = {**DRAFT, "templateId": tid}
    jobs = base + "/jobs"
    job = jobs + "/" + post(jobs, draft).json()["id"]
    assert client.get(job).json()["details"]["requirements"][0]["description"] == "Python"
    version = {**draft, "expectedVersion": 1}
    snapshot = post(job + "/versions", version, "version").json()
    assert snapshot["dimensions"][0]["name"] == "Design"
    assert post(job + "/versions", {**version, "dimensions": []}, "version").status_code == 409
    events = db.execute("""SELECT action, after_values->>'templateId' FROM recruitment.audit_logs
                           WHERE org_id=%s AND job_id=%s ORDER BY id""", (org, job.split("/")[-1])).fetchall()
    assert events == [("job_created", tid), ("job_draft_created", tid)]
    explicit = post(jobs, {**draft, "requirements": [{"kind": "required", "description": "SQL"}],
                           "dimensions": [{"name": "Data", "rubric": "Queries", "weight": 1}]}, "explicit")
    assert explicit.status_code == 201
    details = client.get(jobs + "/" + explicit.json()["id"]).json()["details"]
    assert details["requirements"][0]["description"] == "SQL"
    assert details["dimensions"][0]["name"] == "Data"
    user = uuid.uuid4().hex
    uid = db.execute("INSERT INTO recruitment.users(subject_id) VALUES (%s) RETURNING id", (user,)).fetchone()[0]
    foreign = db.execute("INSERT INTO recruitment.organizations(name) VALUES (%s) RETURNING id", (user,)).fetchone()[0]
    for tenant in (org, foreign):
        db.execute("INSERT INTO recruitment.org_memberships VALUES (%s,%s,'hr',true)", (tenant, uid))
    outsider = "Bearer " + codec.issue(kind="hr", subject=user, org_id=foreign)
    foreign_base = f"/api/v1/organizations/{foreign}"
    assert client.get(detail.replace(base, foreign_base), headers={"Authorization": outsider}).status_code == 404
    assert post(foreign_base + "/jobs", draft, Authorization=outsider).status_code == 404
    colleague = "Bearer " + codec.issue(kind="hr", subject=user, org_id=org)
    stop = detail + "/deactivations"
    reason = {"reason": "retire", "expectedVersion": 1}
    result = post(stop, reason, Authorization=colleague).json()
    assert not result["active"] and result["version"] == 2
    assert post(stop, reason, Authorization=colleague).json() == result
    assert post(stop, {**reason, "reason": "changed"}, Authorization=colleague).status_code == 409
    assert post(stop, reason, "different").json()["error"]["code"] == "stale_version"
    inactive = post(stop, {**reason, "expectedVersion": 2}, "inactive-again")
    assert inactive.status_code == 409 and inactive.json()["error"]["code"] == "invalid_transition"
    assert client.get(templates + "?active=true").json()["items"] == [other]
    assert post(jobs, draft, "inactive").status_code == 404
    db.execute("UPDATE recruitment.job_rule_templates SET dimensions='[]' WHERE org_id=%s", (org,))
    assert client.get(job).json()["details"] == snapshot
    assert post(job + "/versions", version, "version").json() == snapshot


def test_legacy_payload():
    for model, extra in ((JobDraft, {}), (NewVersion, {"expectedVersion": 1})):
        expected = {**DRAFT, **extra, "salaryRange": None, "requirements": [], "dimensions": []}
        assert job_payload(model(**DRAFT, **extra)) == expected
        assert job_payload(model(**DRAFT, **extra, templateId=None)) == expected


def test_no_delete(staff, live_ingest):
    import psycopg

    _, intake, _, _, org, _, _ = live_ingest
    for table in ("auth_sessions", "job_rule_templates"):
        with pytest.raises(psycopg.errors.InsufficientPrivilege), intake.transaction(org) as conn:
            conn.execute(f"DELETE FROM recruitment.{table}")
