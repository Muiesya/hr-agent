"""Opaque staff sessions backed by tenant-scoped PostgreSQL rows."""

import hashlib
import hmac
import re
import secrets
from typing import Protocol
from urllib.parse import urlsplit

from .auth import Actor
from .ingest import IntakeError

COOKIE = "hr_agent_session"


class SSOProvider(Protocol):
    def verify(self, token: str) -> Actor: ...


def check_origin(request):
    def origin(url):
        parts = urlsplit(url)
        if parts.scheme not in ("http", "https") or not parts.hostname or parts.username is not None:
            raise ValueError
        return parts.scheme, parts.hostname, parts.port if parts.port is not None else (
            443 if parts.scheme == "https" else 80
        )

    try:
        for header in ("origin", "referer"):
            for value in request.headers.getlist(header):
                if origin(value) != origin(str(request.url)):
                    raise ValueError
    except ValueError:
        raise IntakeError(403, "operation_forbidden") from None


def digest(secret):
    return hashlib.sha256(secret.encode()).hexdigest()


def cookie_key(request):
    match = re.fullmatch(r"([1-9][0-9]{0,17})\.([A-Za-z0-9_-]{43})", request.cookies.get(COOKIE, ""))
    if match:
        return int(match[1]), digest(match[2])


def public_session(row):
    return {"orgId": str(row["org_id"]), "role": row["actor_kind"],
            "expiresAt": row["expires_at"], "csrfToken": row["csrf_token"]}


def audit(conn, row, action):
    conn.execute(
        """INSERT INTO recruitment.audit_logs(org_id,actor_kind,actor_user_id,object_type,object_ref,action,reason)
           VALUES (%s,%s,%s,'auth_session',%s,%s,%s)""",
        (row["org_id"], row["actor_kind"], row["user_id"], str(row["id"]), action, action),
    )


class SessionService:
    def __init__(self, intake, provider: SSOProvider, ttl=28800, secure=True):
        if not 1 <= ttl <= 86400:
            raise ValueError("HR_AGENT_SESSION_TTL_SECONDS must be 1..86400")
        self.intake, self.provider = intake, provider
        self.ttl, self.secure = ttl, secure

    @staticmethod
    def revoke(conn, key):
        row = conn.execute(
            """UPDATE recruitment.auth_sessions SET revoked_at=now()
               WHERE (org_id,token_hash)=(%s,%s) AND revoked_at IS NULL RETURNING *""", key,
        ).fetchone()
        if row:
            audit(conn, row, "session_revoked")

    def login(self, request, response, org, token):
        check_origin(request)
        try:
            actor = self.provider.verify(token)
        except ValueError:
            raise IntakeError(401, "authentication_required") from None
        if actor.kind not in ("hr", "admin") or actor.org_id != org:
            raise IntakeError(401, "authentication_required")
        old = cookie_key(request)
        secret = secrets.token_urlsafe(32)
        with self.intake.transaction(org) as conn:
            user = conn.execute("SELECT recruitment.active_org_member(%s,%s,%s) AS id",
                                (actor.subject, org, actor.kind)).fetchone()["id"]
            if user is None:
                raise IntakeError(401, "authentication_required")
            if old:
                conn.execute("SELECT set_config('hr_agent.org_id',%s,true)", (str(old[0]),))
                self.revoke(conn, old)
                conn.execute("SELECT set_config('hr_agent.org_id',%s,true)", (str(org),))
            row = conn.execute(
                """INSERT INTO recruitment.auth_sessions
                   (org_id,user_id,actor_kind,subject_id,token_hash,csrf_token,expires_at)
                   VALUES (%s,%s,%s,%s,%s,%s,now()+make_interval(secs=>%s)) RETURNING *""",
                (org, user, actor.kind, actor.subject, digest(secret), secrets.token_urlsafe(32), self.ttl),
            ).fetchone()
            audit(conn, row, "session_created")
        response.set_cookie(COOKIE, f"{org}.{secret}", max_age=self.ttl, httponly=True,
                            secure=self.secure, samesite="lax", path="/")
        return public_session(row)

    def read(self, request, *, business=False, logout=False):
        key = cookie_key(request)
        if not key:
            raise IntakeError(401, "authentication_required")
        with self.intake.transaction(key[0]) as conn:
            row = conn.execute(
                """SELECT *, recruitment.active_org_member(subject_id,org_id,actor_kind) AS member
                   FROM recruitment.auth_sessions WHERE (org_id,token_hash)=(%s,%s)
                   AND revoked_at IS NULL AND expires_at>now()""", key,
            ).fetchone()
            if not row:
                raise IntakeError(401, "authentication_required")
            if not logout and row["member"] != row["user_id"]:
                if business:
                    raise IntakeError(404, "resource_not_found")
                raise IntakeError(401, "authentication_required")
            if request.method in ("POST", "PUT", "PATCH", "DELETE"):
                check_origin(request)
                supplied = request.headers.get("X-CSRF-Token", "")
                if not hmac.compare_digest(supplied.encode(), row["csrf_token"].encode()):
                    raise IntakeError(403, "operation_forbidden")
            if logout:
                self.revoke(conn, key)
            if business:
                return Actor(row["actor_kind"], row["subject_id"], row["org_id"], None, None,
                             int(row["expires_at"].timestamp()))
            return public_session(row)
