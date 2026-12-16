"""Job drafts, explicit publication and restricted application invitations."""

import re
import time
import uuid
from datetime import datetime, timezone

from psycopg.types.json import Jsonb

from .ingest import IntakeError, fingerprint


class JobService:
    def __init__(self, intake, tokens, privacy_version="pilot-v1", privacy_notice=None):
        self.intake = intake
        self.tokens = tokens
        self.privacy_version = privacy_version
        self.privacy_notice = privacy_notice

    @staticmethod
    def creator(conn, actor):
        if actor.kind != "hr":
            raise IntakeError(404, "resource_not_found")
        row = conn.execute(
            "SELECT recruitment.job_creator(%s,%s) AS user_id", (actor.subject, actor.org_id),
        ).fetchone()
        if row["user_id"] is None:
            raise IntakeError(404, "resource_not_found")
        return row["user_id"]

    @staticmethod
    def lock(conn, org_id, job_id):
        conn.execute("SELECT pg_advisory_xact_lock(hashtextextended(%s,0))", (f"job:{org_id}:{job_id}",))

    @staticmethod
    def read_summary(conn, org_id, job_id):
        row = conn.execute(
            """SELECT j.id,j.status,max(v.version) AS latest,
                    max(v.version) FILTER (WHERE v.published_at IS NOT NULL) AS published
               FROM recruitment.jobs j LEFT JOIN recruitment.job_versions v ON (j.org_id,j.id)=(v.org_id,v.job_id)
               WHERE (j.org_id,j.id)=(%s,%s) GROUP BY j.org_id,j.id,j.status""", (org_id, job_id),
        ).fetchone()
        return {"id": str(row["id"]), "status": row["status"], "latestVersion": row["latest"],
                "currentVersion": row["published"], "draftVersion": row["latest"] if row["latest"] != row["published"] else None}

    @staticmethod
    def template_view(row):
        return {"id": str(row["id"]), **{k: row[k] for k in (
            "name", "description", "requirements", "dimensions", "version", "active"
        )}, "createdAt": row["created_at"], "updatedAt": row["updated_at"]}

    @staticmethod
    def template_audit(conn, row, user, action, reason):
        conn.execute(
            """INSERT INTO recruitment.audit_logs(org_id,actor_kind,actor_user_id,object_type,object_ref,
               action,reason,after_values) VALUES (%s,'hr',%s,'job_rule_template',%s,%s,%s,%s)""",
            (row["org_id"], user, str(row["id"]), action, reason,
             Jsonb({"version": row["version"], "active": row["active"]})),
        )

    def create_template(self, actor, key, payload):
        org, digest = actor.org_id, fingerprint(payload)
        with self.intake.transaction(org) as conn:
            user = self.creator(conn, actor)
            row = conn.execute(
                """INSERT INTO recruitment.job_rule_templates
                   (org_id,author_id,request_key,request_fingerprint,name,description,requirements,dimensions)
                   VALUES (%s,%s,%s,%s,%s,%s,%s,%s)
                   ON CONFLICT (org_id,author_id,request_key) DO NOTHING RETURNING *""",
                (org, user, key, digest, payload["name"], payload["description"],
                 Jsonb(payload["requirements"]), Jsonb(payload["dimensions"])),
            ).fetchone()
            if row:
                self.template_audit(conn, row, user, "job_rule_template_created", "HR created a template")
            else:
                row = conn.execute(
                    """SELECT * FROM recruitment.job_rule_templates
                       WHERE (org_id,author_id,request_key)=(%s,%s,%s)""", (org, user, key),
                ).fetchone()
                self.match(row, digest)
            return self.template_view(row)

    def templates(self, actor, active, cursor, limit):
        with self.intake.transaction(actor.org_id) as conn:
            self.creator(conn, actor)
            rows = conn.execute(
                """SELECT * FROM recruitment.job_rule_templates WHERE org_id=%s AND id>%s
                   AND active=coalesce(%s::boolean,active) ORDER BY id LIMIT %s""",
                (actor.org_id, cursor, active, limit + 1),
            ).fetchall()
            return {"items": [self.template_view(row) for row in rows[:limit]],
                    "nextCursor": str(rows[limit-1]["id"]) if len(rows)>limit else None}

    def template(self, actor, template_id):
        with self.intake.transaction(actor.org_id) as conn:
            self.creator(conn, actor)
            row = conn.execute(
                "SELECT * FROM recruitment.job_rule_templates WHERE (org_id,id)=(%s,%s)",
                (actor.org_id, template_id),
            ).fetchone()
            if not row:
                raise IntakeError(404, "resource_not_found")
            return self.template_view(row)

    def deactivate_template(self, actor, template_id, key, payload):
        with self.intake.transaction(actor.org_id) as conn:
            user = self.creator(conn, actor)
            scope = (actor.org_id, template_id)
            row = conn.execute(
                "SELECT * FROM recruitment.job_rule_templates WHERE (org_id,id)=(%s,%s) FOR UPDATE", scope,
            ).fetchone()
            if not row:
                raise IntakeError(404, "resource_not_found")
            digest = fingerprint({"user": user, **payload})
            if row["deactivation_key"] == key:
                if row["deactivation_fingerprint"] != digest:
                    raise IntakeError(409, "idempotency_conflict")
                return self.template_view(row)
            if row["version"] != payload["expectedVersion"]:
                raise IntakeError(409, "stale_version")
            if not row["active"]:
                raise IntakeError(409, "invalid_transition")
            row = conn.execute(
                """UPDATE recruitment.job_rule_templates SET active=false,version=version+1,updated_at=now(),
                   deactivation_key=%s,deactivation_fingerprint=%s WHERE (org_id,id)=(%s,%s) RETURNING *""",
                (key, digest, *scope),
            ).fetchone()
            self.template_audit(conn, row, user, "job_rule_template_deactivated", payload["reason"])
            return self.template_view(row)

    def create(self, actor, key, payload):
        org_id, digest = actor.org_id, fingerprint(payload)
        with self.intake.transaction(org_id) as conn:
            user = self.creator(conn, actor)
            self.lock(conn, org_id, 0)
            prior = conn.execute(
                "SELECT id,request_fingerprint FROM recruitment.jobs WHERE (org_id,creator_id,request_key)=(%s,%s,%s)",
                (org_id, user, key),
            ).fetchone()
            if prior:
                self.intake.authorize(conn, actor, job_id=prior["id"])
                self.match(prior, digest)
                return self.read_summary(conn, org_id, prior["id"])
            job_id = conn.execute(
                """INSERT INTO recruitment.jobs(org_id,status,public_job_key,creator_id,request_key,request_fingerprint)
                   VALUES (%s,'draft',%s,%s,%s,%s) RETURNING id""", (org_id, uuid.uuid4().hex, user, key, digest),
            ).fetchone()["id"]
            conn.execute(
                "INSERT INTO recruitment.job_hr_grants(org_id,job_id,user_id) VALUES (%s,%s,%s)",
                (org_id, job_id, user),
            )
            state = self.save_version(conn, org_id, job_id, 1, user, key, payload)
            self.audit(conn, org_id, job_id, user, "job_created", "HR created a draft", state)
            return self.read_summary(conn, org_id, job_id)

    def add_draft(self, actor, job_id, key, payload):
        org_id = actor.org_id
        with self.intake.transaction(org_id) as conn:
            job = self.intake.authorize(conn, actor, job_id=job_id)
            self.lock(conn, org_id, job_id)
            prior = conn.execute(
                """SELECT version,request_fingerprint FROM recruitment.job_versions WHERE
                   (org_id,job_id,author_id,request_key)=(%s,%s,%s,%s)""", (org_id, job_id, job["user_id"], key),
            ).fetchone()
            if prior:
                self.match(prior, fingerprint(payload))
                return self.version(conn, org_id, job_id, prior["version"])
            summary = self.read_summary(conn, org_id, job_id)
            self.require_latest(summary, payload["expectedVersion"])
            version = summary["latestVersion"] + 1
            state = self.save_version(conn, org_id, job_id, version, job["user_id"], key, payload)
            self.audit(conn, org_id, job_id, job["user_id"], "job_draft_created",
                       "HR created a new draft version", state)
            return self.version(conn, org_id, job_id, version)

    @staticmethod
    def require_latest(summary, expected_version):
        if summary["latestVersion"] != expected_version:
            raise IntakeError(409, "stale_version")
        if summary["status"] == "closed":
            raise IntakeError(409, "invalid_transition")

    @staticmethod
    def match(row, digest):
        if row["request_fingerprint"] != digest:
            raise IntakeError(409, "idempotency_conflict")

    def save_version(self, conn, org_id, job_id, version, user, key, payload):
        digest = fingerprint(payload)
        if "templateId" in payload:
            # JSONB decoding gives independent lists. Lock through the version insert.
            template = conn.execute(
                """SELECT requirements,dimensions FROM recruitment.job_rule_templates
                   WHERE (org_id,id)=(%s,%s) AND active FOR SHARE""", (org_id, int(payload["templateId"])),
            ).fetchone()
            if not template:
                raise IntakeError(404, "resource_not_found")
            payload = {**template, **payload}
        salary = payload.get("salaryRange") or {}
        conn.execute(
            """INSERT INTO recruitment.job_versions(org_id,job_id,version,title,jd,openings,salary_min,salary_max,
               author_id,request_key,request_fingerprint) VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s)""",
            (org_id, job_id, version, payload["title"], payload["jd"], payload["openings"], salary.get("min"),
             salary.get("max"), user, key, digest),
        )
        suggestions = [
            {"description": text, "kind": "preferred"}
            for text in [re.sub(r"^[-•*0-9.) ]+", "", line.strip())[:300] for line in payload["jd"].splitlines()]
            if len(text) > 5
        ][:20]
        requirements = payload.get("requirements")
        if not requirements and "templateId" not in payload:
            requirements = suggestions
        for requirement in requirements:
            rule = {field: requirement[field] for field in ("accept", "reject", "fields")} if requirement.get("accept") else None
            if rule and "matchMode" in requirement:
                rule["matchMode"] = requirement["matchMode"]
            conn.execute(
                """INSERT INTO recruitment.job_requirements(org_id,job_id,job_version,kind,description,key_evidence,rule_config)
                   VALUES (%s,%s,%s,%s,%s,%s,%s)""",
                (org_id, job_id, version, requirement["kind"], requirement["description"], requirement.get("keyEvidence", False),
                 Jsonb(rule) if rule else None),
            )
        for dimension in payload.get("dimensions", []):
            conn.execute(
                """INSERT INTO recruitment.job_evaluation_dimensions(org_id,job_id,job_version,name,rubric,weight)
                   VALUES (%s,%s,%s,%s,%s,%s)""",
                (org_id, job_id, version, dimension["name"], dimension["rubric"], dimension["weight"]),
            )

        state = {"version": version}
        if "templateId" in payload:
            state["templateId"] = payload["templateId"]
        return state

    def operation_receipt(self, conn, scope, payload):
        row = conn.execute(
            """SELECT request_fingerprint,result FROM recruitment.hr_command_receipts WHERE
               (org_id,job_id,user_id,operation,request_key)=(%s,%s,%s,%s,%s)""", scope,
        ).fetchone()
        if row:
            self.match(row, fingerprint(payload))
            return row["result"]
        return None

    @staticmethod
    def save_receipt(conn, scope, payload, result):
        conn.execute(
            """INSERT INTO recruitment.hr_command_receipts
               (org_id,job_id,user_id,operation,request_key,request_fingerprint,result)
               VALUES (%s,%s,%s,%s,%s,%s,%s)""", (*scope, fingerprint(payload), Jsonb(result)),
        )

    def publish(self, actor, job_id, version, key, payload):
        org_id = actor.org_id
        with self.intake.transaction(org_id) as conn:
            job = self.intake.authorize(conn, actor, job_id=job_id)
            self.lock(conn, org_id, job_id)
            scope = (org_id, job_id, job["user_id"], f"publish:{version}", key)
            saved = self.operation_receipt(conn, scope, payload)
            if saved:
                return saved
            summary = self.read_summary(conn, org_id, job_id)
            self.require_latest(summary, payload["expectedVersion"])
            if version != summary["latestVersion"] or summary["currentVersion"] == version:
                raise IntakeError(409, "invalid_transition")
            draft = self.version(conn, org_id, job_id, version)
            if not draft["dimensions"] or sum(item["weight"] for item in draft["dimensions"]) <= 0:
                raise IntakeError(422, "evaluation_config_required")
            conn.execute(
                """UPDATE recruitment.job_versions SET published_at=now()
                   WHERE (org_id,job_id,version)=(%s,%s,%s)""", (org_id, job_id, version),
            )
            conn.execute("UPDATE recruitment.jobs SET status='open' WHERE (org_id,id)=(%s,%s)", (org_id, job_id))
            self.audit(conn, org_id, job_id, job["user_id"], "job_published", "HR confirmed the job requirements",
                       {"version": version, "status": "open"})
            result = self.version(conn, org_id, job_id, version)
            self.save_receipt(conn, scope, payload, result)
            return result

    @staticmethod
    def version(conn, org_id, job_id, version):
        scope = (org_id, job_id, version)
        row = conn.execute(
            """SELECT title,jd,openings,salary_min::float8,salary_max::float8,published_at
               FROM recruitment.job_versions WHERE (org_id,job_id,version)=(%s,%s,%s)""", scope,
        ).fetchone()
        if not row:
            raise IntakeError(404, "resource_not_found")
        requirements = conn.execute(
            """SELECT id,kind,description,key_evidence,rule_config FROM recruitment.job_requirements
               WHERE (org_id,job_id,job_version)=(%s,%s,%s) ORDER BY id""", scope,
        ).fetchall()
        dimensions = conn.execute(
            """SELECT id,name,rubric,weight::float8 FROM recruitment.job_evaluation_dimensions
               WHERE (org_id,job_id,job_version)=(%s,%s,%s) ORDER BY id""", scope,
        ).fetchall()
        return {"version": version, "title": row["title"], "jd": row["jd"], "openings": row["openings"],
                "publicationStatus": "published" if row["published_at"] else "draft",
                "salaryRange": {"min": row["salary_min"], "max": row["salary_max"]} if row["salary_min"] is not None else None,
                "requirements": [{"id": str(item["id"]), "kind": item["kind"], "description": item["description"],
                                  "keyEvidence": item["key_evidence"], **(item["rule_config"] or {})}
                                 for item in requirements],
                "dimensions": [{**item, "id": str(item["id"])} for item in dimensions]}

    def list(self, actor, status=None, before=None, limit=25):
        with self.intake.transaction(actor.org_id) as conn:
            reviewer = self.creator(conn, actor)
            rows = conn.execute(
                """SELECT j.id,j.status,v.title,v.version FROM recruitment.jobs j
                   JOIN recruitment.job_hr_grants g ON (j.org_id,j.id)=(g.org_id,g.job_id)
                   LEFT JOIN LATERAL (SELECT title,version FROM recruitment.job_versions WHERE org_id=j.org_id
                     AND job_id=j.id ORDER BY version DESC LIMIT 1) v ON true
                   WHERE j.org_id=%s AND g.user_id=%s AND g.revoked_at IS NULL AND j.id<COALESCE(%s,9223372036854775807)
                     AND (%s::text IS NULL OR j.status=%s) ORDER BY j.id DESC LIMIT %s""",
                (actor.org_id, reviewer, before, status, status, limit + 1),
            ).fetchall()
            return {"items": [{**row, "id": str(row["id"])} for row in rows[:limit]],
                    "nextCursor": str(rows[limit - 1]["id"]) if len(rows) > limit else None}

    def details(self, actor, job_id):
        with self.intake.transaction(actor.org_id) as conn:
            self.intake.authorize(conn, actor, job_id=job_id)
            summary = self.read_summary(conn, actor.org_id, job_id)
            return {**summary, "details": self.version(conn, actor.org_id, job_id, summary["latestVersion"])
                    if summary["latestVersion"] else None}

    def invitation(self, actor, job_id, key, days):
        org_id = actor.org_id
        with self.intake.transaction(org_id) as conn:
            job = self.intake.authorize(conn, actor, job_id=job_id)
            self.lock(conn, org_id, job_id)
            row = conn.execute(
                "SELECT public_job_key,status FROM recruitment.jobs WHERE org_id=%s AND id=%s", (org_id, job_id),
            ).fetchone()
            summary = self.read_summary(conn, org_id, job_id)
            if row["status"] != "open" or summary["currentVersion"] is None:
                raise IntakeError(409, "invalid_transition")
            scope = (org_id, job_id, job["user_id"], "job_invitation", key)
            payload = {"days": days}
            grant = self.operation_receipt(conn, scope, payload)
            if not grant:
                grant = {"subject": uuid.uuid4().hex, "expiresAt": int(time.time()) + days * 86400}
                self.save_receipt(conn, scope, payload, grant)
                self.audit(conn, org_id, job_id, job["user_id"], "job_invitation", "HR issued a scoped invitation",
                           {"expiresAt": grant["expiresAt"]})
            public_key = row["public_job_key"]
            token = self.tokens.issue(kind="candidate", subject=grant["subject"], org_id=org_id,
                                      job_id=job_id, expires_at=grant["expiresAt"])
            return {"url": f"/apply/{public_key}#invite={token}",
                    "expiresAt": datetime.fromtimestamp(grant["expiresAt"], tz=timezone.utc).isoformat()}

    def closing(self, actor, job_id, key, payload):
        org_id = actor.org_id
        with self.intake.transaction(org_id) as conn:
            job = self.intake.authorize(conn, actor, job_id=job_id)
            self.lock(conn, org_id, job_id)
            scope = (org_id, job_id, job["user_id"], "job_close", key)
            saved = self.operation_receipt(conn, scope, payload)
            if saved:
                return saved
            summary = self.read_summary(conn, org_id, job_id)
            self.require_latest(summary, payload["expectedVersion"])
            conn.execute("UPDATE recruitment.jobs SET status='closed' WHERE (org_id,id)=(%s,%s)", (org_id, job_id))
            self.audit(conn, org_id, job_id, job["user_id"], "job_closed", payload["reason"], {"status": "closed"})
            result = {**summary, "status": "closed"}
            self.save_receipt(conn, scope, payload, result)
            return result

    def public(self, actor, public_key):
        with self.intake.transaction(actor.org_id) as conn:
            job = self.intake.authorize(conn, actor, public_key=public_key)
            summary = self.read_summary(conn, actor.org_id, job["id"])
            if not summary["currentVersion"]:
                raise IntakeError(404, "resource_not_found")
            version = self.version(conn, actor.org_id, job["id"], summary["currentVersion"])
            return {key: version[key] for key in ("title", "jd", "openings", "salaryRange")} | {
                "privacyNoticeVersion": self.privacy_version, "privacyNotice": self.privacy_notice,
            }

    def mail_accounts(self, actor, job_id):
        with self.intake.transaction(actor.org_id) as conn:
            self.intake.authorize(conn, actor, job_id=job_id)
            accounts = conn.execute(
                """SELECT id,provider,external_key FROM recruitment.communication_accounts WHERE org_id=%s AND active
                   ORDER BY id LIMIT 100""", (actor.org_id,),
            ).fetchall()
            return {"items": [{"id": str(row["id"]), "name": row["external_key"], "provider": row["provider"]}
                              for row in accounts]}

    @staticmethod
    def audit(conn, org_id, job_id, user_id, action, reason, state):
        conn.execute(
            """INSERT INTO recruitment.audit_logs(org_id,job_id,actor_kind,actor_user_id,object_type,object_ref,
               action,reason,after_values) VALUES (%s,%s,'hr',%s,'job',%s,%s,%s,%s)""",
            (org_id, job_id, user_id, str(job_id), action, reason, Jsonb(state)),
        )
