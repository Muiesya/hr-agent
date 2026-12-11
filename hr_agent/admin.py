"""Tenant-scoped administration of members, job grants and mail accounts."""

from contextlib import contextmanager

import psycopg
from psycopg.rows import dict_row
from psycopg.types.json import Jsonb

from .ingest import IntakeError, fingerprint
from .retention import deadline_view, retention_days


def member_view(row):
    return {"userId": str(row["user_id"]), "role": row["role"], "active": row["active"]}


def grant_view(row):
    revoked = row["revoked_at"]
    return {"userId": str(row["user_id"]), "revokedAt": revoked.isoformat() if revoked else None,
            "effective": revoked is None and row["active"] and row["role"] == "hr"}


def account_view(row):
    return {"id": str(row["id"]), "provider": row["provider"], "externalKey": row["external_key"], "active": row["active"]}


def page(rows, limit, view, key):
    return {"items": [view(row) for row in rows[:limit]],
            "nextCursor": str(rows[limit - 1][key]) if len(rows) > limit else None}


class AdminService:
    def __init__(self, dsn):
        self.dsn = dsn

    @contextmanager
    def transaction(self, actor, *, write=False):
        if actor.kind != "admin":
            raise IntakeError(404, "resource_not_found")
        with psycopg.connect(self.dsn, row_factory=dict_row) as conn:
            conn.execute("SELECT set_config('hr_agent.org_id',%s,true)", (str(actor.org_id),))
            if write:
                # Serialize governance writes and recheck authority after taking the lock.
                conn.execute("SELECT pg_advisory_xact_lock(hashtextextended(%s,0))", (f"admin:{actor.org_id}",))
            try:
                admin = conn.execute("SELECT recruitment.org_admin(%s,%s) AS id", (actor.subject, actor.org_id)).fetchone()
            except psycopg.errors.InsufficientPrivilege:
                raise IntakeError(404, "resource_not_found") from None
            if admin["id"] is None:
                raise IntakeError(404, "resource_not_found")
            yield conn, admin["id"]

    @staticmethod
    def require_job(conn, org_id, job_id):
        if conn.execute("SELECT 1 FROM recruitment.jobs WHERE (org_id,id)=(%s,%s)", (org_id, job_id)).fetchone() is None:
            raise IntakeError(404, "resource_not_found")

    def command(self, actor, key, action, payload, object_type, mutate, *, job_id=None):
        org_id = actor.org_id
        digest = fingerprint({"action": action, "jobId": job_id, "payload": payload})
        with self.transaction(actor, write=True) as (conn, admin_id):
            if job_id is not None:
                self.require_job(conn, org_id, job_id)
            scope = (org_id, admin_id, key)
            existing = conn.execute(
                """SELECT request_fingerprint,result FROM recruitment.admin_command_receipts
                   WHERE (org_id,user_id,request_key)=(%s,%s,%s)""", scope,
            ).fetchone()
            if existing:
                if existing["request_fingerprint"] != digest:
                    raise IntakeError(409, "idempotency_conflict")
                return existing["result"]
            object_id, before, result = mutate(conn)
            conn.execute(
                """INSERT INTO recruitment.audit_logs(org_id,job_id,actor_kind,actor_user_id,object_type,object_ref,
                   action,reason,before_values,after_values) VALUES (%s,%s,'admin',%s,%s,%s,%s,%s,%s,%s)""",
                (org_id, job_id, admin_id, object_type, object_id, action, "Organization governance",
                 Jsonb(before) if before is not None else None, Jsonb(result)),
            )
            conn.execute(
                """INSERT INTO recruitment.admin_command_receipts(org_id,user_id,request_key,request_fingerprint,result)
                   VALUES (%s,%s,%s,%s,%s)""", (*scope, digest, Jsonb(result)),
            )
            return result

    def members(self, actor, cursor, limit):
        with self.transaction(actor) as (conn, _):
            rows = conn.execute(
                """SELECT user_id,role,active FROM recruitment.org_memberships WHERE org_id=%s AND user_id>%s
                   ORDER BY user_id LIMIT %s""", (actor.org_id, cursor, limit + 1),
            ).fetchall()
            return page(rows, limit, member_view, "user_id")

    def retention_candidates(self, actor, cursor, limit):
        days = retention_days()
        with self.transaction(actor) as (conn, _):
            rows = conn.execute(
                "SELECT * FROM recruitment.admin_retention_candidates_with_source(%s,%s,%s,%s,%s)",
                (actor.subject, actor.org_id, days, cursor, limit + 1),
            ).fetchall()
            return page(rows, limit, lambda row: {"candidateId": str(row["id"]),
                                                  "eligibleAt": row["eligible_at"].isoformat(),
                                                  "source": row["source"]}, "id")

    def approve_retention(self, actor, candidate_id, key):
        def queue(conn):
            request_key = fingerprint({"actor": actor.subject, "retentionKey": key})
            digest = fingerprint({"candidateId": candidate_id, "source": "retention"})
            request_id = conn.execute(
                "SELECT recruitment.admin_retention_request(%s,%s,%s,%s,%s,%s) AS id",
                (actor.subject, actor.org_id, candidate_id, retention_days(), request_key, digest),
            ).fetchone()["id"]
            if request_id is None:
                raise IntakeError(409, "retention_candidate_ineligible")
            return str(request_id), None, {"id": str(request_id), "candidateId": str(candidate_id), "status": "pending"}

        return self.command(actor, key, "retention_cleanup_approved", {"candidateId": candidate_id},
                            "data_erasure_request", queue)

    def erasure_queue(self, actor, cursor, limit):
        days = retention_days()
        with self.transaction(actor) as (conn, _):
            rows = conn.execute(
                """SELECT id,candidate_id,job_id,status,requested_at,completed_at,result_summary
                   FROM recruitment.data_erasure_requests WHERE org_id=%s AND id>%s
                     AND requested_by IS NOT NULL ORDER BY id LIMIT %s""",
                (actor.org_id, cursor, limit + 1),
            ).fetchall()
            return page(rows, limit, lambda row: {
                "id": str(row["id"]), "candidateId": str(row["candidate_id"]) if row["candidate_id"] else None,
                "jobId": str(row["job_id"]) if row["job_id"] else None, "status": row["status"],
                "requestedAt": row["requested_at"].isoformat(),
                "completedAt": row["completed_at"].isoformat() if row["completed_at"] else None,
                "resultSummary": row["result_summary"] if row["status"] == "completed" else None,
                **deadline_view(row["requested_at"], row["status"], days),
            }, "id")

    def upsert_member(self, actor, key, payload):
        org_id = actor.org_id

        def mutate(conn):
            user_id = conn.execute("SELECT recruitment.admin_member_user(%s,%s,%s) AS id",
                                   (actor.subject, org_id, payload["subjectId"])).fetchone()["id"]
            if user_id is None:
                raise IntakeError(404, "resource_not_found")
            before = conn.execute("SELECT user_id,role,active FROM recruitment.org_memberships WHERE (org_id,user_id)=(%s,%s)",
                                  (org_id, user_id)).fetchone()
            active = payload["active"]
            if active is None:
                active = before["active"] if before else True
            row = conn.execute(
                """INSERT INTO recruitment.org_memberships (org_id,user_id,role,active) VALUES (%s,%s,%s,%s)
                   ON CONFLICT (org_id,user_id) DO UPDATE SET role=excluded.role,active=excluded.active
                   RETURNING user_id,role,active""", (org_id, user_id, payload["role"], active),
            ).fetchone()
            result = member_view(row)
            return result["userId"], member_view(before) if before else None, result

        return self.command(actor, key, "admin_member_upserted", payload, "org_membership", mutate)

    def grants(self, actor, job_id, cursor, limit):
        with self.transaction(actor) as (conn, _):
            self.require_job(conn, actor.org_id, job_id)
            rows = conn.execute(
                """SELECT g.user_id,g.revoked_at,m.role,m.active FROM recruitment.job_hr_grants g
                   JOIN recruitment.org_memberships m ON (g.org_id,g.user_id)=(m.org_id,m.user_id)
                   WHERE (g.org_id,g.job_id)=(%s,%s) AND g.user_id>%s ORDER BY g.user_id LIMIT %s""",
                (actor.org_id, job_id, cursor, limit + 1),
            ).fetchall()
            return page(rows, limit, grant_view, "user_id")

    def change_grant(self, actor, job_id, user_id, key, *, revoke):
        scope = (actor.org_id, job_id, user_id)

        def mutate(conn):
            member = conn.execute(
                """SELECT m.user_id,m.role,m.active,g.revoked_at,g.job_id FROM recruitment.org_memberships m
                   LEFT JOIN recruitment.job_hr_grants g ON (m.org_id,m.user_id)=(g.org_id,g.user_id) AND g.job_id=%s
                   WHERE (m.org_id,m.user_id)=(%s,%s)""", (job_id, actor.org_id, user_id),
            ).fetchone()
            if not member or (revoke and member["job_id"] is None):
                raise IntakeError(404, "resource_not_found")
            before = grant_view(member) if member["job_id"] is not None else None
            if revoke:
                row = conn.execute(
                    """UPDATE recruitment.job_hr_grants SET revoked_at=COALESCE(revoked_at,now())
                       WHERE (org_id,job_id,user_id)=(%s,%s,%s) RETURNING revoked_at""", scope,
                ).fetchone()
            else:
                if member["role"] != "hr" or not member["active"]:
                    raise IntakeError(409, "invalid_transition")
                row = conn.execute(
                    """INSERT INTO recruitment.job_hr_grants (org_id,job_id,user_id) VALUES (%s,%s,%s)
                       ON CONFLICT (org_id,job_id,user_id) DO UPDATE SET revoked_at=NULL RETURNING revoked_at""", scope,
                ).fetchone()
            result = {"jobId": str(job_id), **grant_view({**member, **row})}
            return str(user_id), before, result

        action = "admin_job_grant_revoked" if revoke else "admin_job_grant_assigned"
        return self.command(actor, key, action, {"userId": user_id}, "job_hr_grant", mutate, job_id=job_id)

    def accounts(self, actor, cursor, limit):
        with self.transaction(actor) as (conn, _):
            rows = conn.execute(
                """SELECT id,provider,external_key,active FROM recruitment.communication_accounts WHERE org_id=%s AND id>%s
                   ORDER BY id LIMIT %s""", (actor.org_id, cursor, limit + 1),
            ).fetchall()
            return page(rows, limit, account_view, "id")

    def create_account(self, actor, key, payload):
        def mutate(conn):
            row = conn.execute(
                """INSERT INTO recruitment.communication_accounts (org_id,provider,external_key,credential_ref)
                   VALUES (%s,%s,%s,%s) ON CONFLICT (org_id,provider,external_key) DO NOTHING
                   RETURNING id,provider,external_key,active""",
                (actor.org_id, payload["provider"], payload["externalKey"], payload["credentialRef"]),
            ).fetchone()
            if not row:
                raise IntakeError(409, "communication_account_exists")
            result = account_view(row)
            return result["id"], None, result

        return self.command(actor, key, "admin_communication_account_created", payload, "communication_account", mutate)

    def deactivate_account(self, actor, account_id, key):
        def mutate(conn):
            scope = (actor.org_id, account_id)
            before = conn.execute(
                "SELECT id,provider,external_key,active FROM recruitment.communication_accounts WHERE (org_id,id)=(%s,%s)",
                scope,
            ).fetchone()
            if not before:
                raise IntakeError(404, "resource_not_found")
            conn.execute("UPDATE recruitment.communication_accounts SET active=false WHERE (org_id,id)=(%s,%s)", scope)
            return str(account_id), account_view(before), account_view({**before, "active": False})

        return self.command(actor, key, "admin_communication_account_deactivated", {"accountId": account_id},
                            "communication_account", mutate)
