"""Candidate intake, original-document retention and transactional de-duplication."""

import hashlib
import hmac
import json
import os
import re
import uuid
from collections import Counter
from contextlib import contextmanager
from dataclasses import asdict
from pathlib import Path

import psycopg
from psycopg.rows import dict_row
from psycopg.types.json import Jsonb

from .resume import DOCX, PDF, PARSER_VERSION, ResumeError, parse_resume


class IntakeError(ValueError):
    def __init__(self, status, code):
        super().__init__(code)
        self.status = status
        self.code = code


def fingerprint(value):
    return hashlib.sha256(json.dumps(value, sort_keys=True, separators=(",", ":")).encode()).hexdigest()


class IntakeService:
    def __init__(self, dsn, object_root, identity_secret, identity_kinds=("email", "phone")):
        if len(identity_secret) < 32 or not set(identity_kinds) <= {"email", "phone"}:
            raise ValueError("invalid identity settings")
        self.dsn = dsn
        self.root = Path(object_root).resolve()
        self.root.mkdir(parents=True, exist_ok=True)
        self.identity_secret = identity_secret
        self.identity_kinds = frozenset(identity_kinds)

    @contextmanager
    def transaction(self, org_id):
        with psycopg.connect(self.dsn, row_factory=dict_row) as conn:
            conn.execute("SELECT set_config('hr_agent.org_id', %s, true)", (str(org_id),))
            yield conn

    def authorize(self, conn, actor, *, job_id=None, public_key=None):
        if public_key is not None and actor.kind == "candidate":
            row = conn.execute(
                """SELECT id FROM recruitment.jobs WHERE org_id=%s AND id=%s
                   AND public_job_key=%s AND status='open'""",
                (actor.org_id, actor.job_id, public_key),
            ).fetchone()
        elif job_id is not None and actor.kind == "hr":
            row = conn.execute(
                "SELECT id,status,user_id FROM recruitment.intake_job_hr(%s,%s,%s)",
                (actor.subject, actor.org_id, job_id),
            ).fetchone()
        else:
            row = None
        if row is None:
            raise IntakeError(404, "resource_not_found")
        return row

    def declare(self, actor, key, files, *, job_id=None, public_key=None):
        for file in files:
            suffix = Path(file["filename"]).suffix.lower()
            if (suffix, file["mediaType"]) not in ((".pdf", PDF), (".docx", DOCX)):
                raise IntakeError(415, "unsupported_format")
        digest = fingerprint(files)
        channel = "upload" if actor.kind == "hr" else "form"
        with self.transaction(actor.org_id) as conn:
            job = self.authorize(conn, actor, job_id=job_id, public_key=public_key)
            if job.get("status") == "closed":
                raise IntakeError(409, "invalid_transition")
            conn.execute("SELECT pg_advisory_xact_lock(%s)", (actor.org_id,))
            row = conn.execute(
                """SELECT id, upload_fingerprint, expires_at, expires_at <= now() AS expired
                   FROM recruitment.intake_batches WHERE
                   (org_id,job_id,channel,actor_subject,upload_key)=(%s,%s,%s,%s,%s)""",
                (actor.org_id, job["id"], channel, actor.subject, key),
            ).fetchone()
            if row:
                if row["upload_fingerprint"] != digest:
                    raise IntakeError(409, "idempotency_conflict")
                if row["expired"]:
                    raise IntakeError(409, "upload_expired")
            else:
                row = conn.execute(
                    """INSERT INTO recruitment.intake_batches
                       (org_id,job_id,channel,actor_subject,upload_key,upload_fingerprint)
                       VALUES (%s,%s,%s,%s,%s,%s) RETURNING id,expires_at""",
                    (actor.org_id, job["id"], channel, actor.subject, key, digest),
                ).fetchone()
                for file in files:
                    conn.execute(
                        """INSERT INTO recruitment.intake_files
                           (org_id,batch_id,job_id,filename,media_type,size_bytes,object_key)
                           VALUES (%s,%s,%s,%s,%s,%s,%s)""",
                        (actor.org_id, row["id"], job["id"], file["filename"],
                         file["mediaType"], file["sizeBytes"], uuid.uuid4()),
                    )
            uploads = conn.execute(
                "SELECT id,media_type FROM recruitment.intake_files WHERE org_id=%s AND batch_id=%s ORDER BY id",
                (actor.org_id, row["id"]),
            ).fetchall()
            return {"id": str(row["id"]), "expiresAt": row["expires_at"].isoformat(), "uploads": [
                {"fileId": str(upload["id"]), "uploadUrl": f"/api/v1/intake/uploads/{upload['id']}",
                 "requiredHeaders": {"Content-Type": upload["media_type"]}} for upload in uploads
            ]}

    def upload(self, actor, file_id, media_type, data):
        with self.transaction(actor.org_id) as conn:
            row = conn.execute(
                """SELECT f.*, b.actor_subject, b.channel, b.expires_at <= now() AS expired, b.status AS batch_status,
                          j.public_job_key FROM recruitment.intake_files f
                   JOIN recruitment.intake_batches b ON (b.org_id,b.id)=(f.org_id,f.batch_id)
                   JOIN recruitment.jobs j ON (j.org_id,j.id)=(f.org_id,f.job_id)
                   WHERE f.org_id=%s AND f.id=%s FOR UPDATE OF b,f""", (actor.org_id, file_id),
            ).fetchone()
            if not row or row["actor_subject"] != actor.subject:
                raise IntakeError(404, "resource_not_found")
            if actor.kind == "hr" and row["channel"] == "upload":
                self.authorize(conn, actor, job_id=row["job_id"])
            elif actor.kind == "candidate" and row["channel"] == "form":
                self.authorize(conn, actor, public_key=row["public_job_key"])
            else:
                raise IntakeError(404, "resource_not_found")
            if row["expired"] or row["batch_status"] != "uploading":
                raise IntakeError(409, "invalid_transition")
            if media_type != row["media_type"]:
                raise IntakeError(415, "unsupported_format")
            if len(data) != row["size_bytes"]:
                raise IntakeError(400, "upload_size_mismatch")
            digest = hashlib.sha256(data).hexdigest()
            if row["digest"]:
                if row["digest"] != digest:
                    raise IntakeError(409, "idempotency_conflict")
                return
            path = self.root / (str(row["object_key"]) + ".original")
            self.write_object(path, data)
            conn.execute(
                "UPDATE recruitment.intake_files SET digest=%s,status='uploaded' WHERE org_id=%s AND id=%s",
                (digest, actor.org_id, file_id),
            )

    def write_object(self, path, data):
        staged = self.root / (uuid.uuid4().hex + ".tmp")
        try:
            with staged.open("xb") as destination:
                destination.write(data)
                destination.flush()
                os.fsync(destination.fileno())
            staged.replace(path)
        finally:
            staged.unlink(missing_ok=True)

    def submit(self, actor, key, payload, *, job_id=None, public_key=None):
        request_hash = fingerprint(payload)
        channel = "upload" if actor.kind == "hr" else "form"
        with self.transaction(actor.org_id) as conn:
            job = self.authorize(conn, actor, job_id=job_id, public_key=public_key)
            conn.execute("SELECT pg_advisory_xact_lock(%s)", (actor.org_id,))
            existing = conn.execute(
                """SELECT id,import_fingerprint FROM recruitment.intake_batches
                   WHERE (org_id,job_id,channel,actor_subject,import_key)=(%s,%s,%s,%s,%s)""",
                (actor.org_id, job["id"], channel, actor.subject, key),
            ).fetchone()
            if existing:
                if existing["import_fingerprint"] != request_hash:
                    raise IntakeError(409, "idempotency_conflict")
                return existing["id"]
            row = conn.execute(
                """SELECT status,expires_at <= now() AS expired FROM recruitment.intake_batches WHERE
                   (org_id,id,job_id,actor_subject,channel)=(%s,%s,%s,%s,%s) FOR UPDATE""",
                (actor.org_id, payload["uploadSessionId"], job["id"], actor.subject, channel),
            ).fetchone()
            if not row:
                raise IntakeError(404, "resource_not_found")
            if row["status"] != "uploading" or row["expired"] or job.get("status") == "closed":
                raise IntakeError(409, "invalid_transition")
            uploaded = conn.execute(
                "SELECT id,digest FROM recruitment.intake_files WHERE org_id=%s AND batch_id=%s",
                (actor.org_id, payload["uploadSessionId"]),
            ).fetchall()
            expected = {str(item["id"]): item["digest"] for item in uploaded}
            supplied = {item["fileId"]: item["contentDigest"] for item in payload["files"]}
            if len(supplied) != len(payload["files"]) or expected != supplied:
                raise IntakeError(400, "upload_manifest_mismatch")
            conn.execute(
                """UPDATE recruitment.intake_batches SET status='queued', import_key=%s, import_fingerprint=%s,
                   contact=%s, privacy_notice_version=%s WHERE org_id=%s AND id=%s""",
                (key, request_hash, Jsonb(payload["contact"]) if payload.get("contact") else None,
                 payload.get("privacyNoticeVersion"), actor.org_id, payload["uploadSessionId"]),
            )
            return int(payload["uploadSessionId"])

    def status(self, actor, batch_id, job_id=None):
        with self.transaction(actor.org_id) as conn:
            if actor.kind == "receipt" and actor.receipt_id == batch_id:
                row = conn.execute(
                    """SELECT status FROM recruitment.intake_batches WHERE
                       (org_id,id,job_id,actor_subject,channel)=(%s,%s,%s,%s,'form')""",
                    (actor.org_id, batch_id, actor.job_id, actor.subject),
                ).fetchone()
                if not row or row["status"] == "uploading":
                    raise IntakeError(404, "resource_not_found")
                if row["status"] == "queued":
                    return {"id": str(batch_id), "status": "processing"}
                summary = conn.execute(
                    """SELECT bool_and(status='failed') AS failed FROM recruitment.intake_files
                       WHERE org_id=%s AND batch_id=%s""", (actor.org_id, batch_id),
                ).fetchone()
                return {"id": str(batch_id), "status": "unable_to_process" if summary["failed"] else "received"}
            self.authorize(conn, actor, job_id=job_id)
            row = conn.execute(
                "SELECT status FROM recruitment.intake_batches WHERE (org_id,id,job_id)=(%s,%s,%s)",
                (actor.org_id, batch_id, job_id),
            ).fetchone()
            if not row:
                raise IntakeError(404, "resource_not_found")
            files = conn.execute(
                """SELECT f.id,f.status,f.error_code,f.application_id,a.candidate_id
                   FROM recruitment.intake_files f
                   LEFT JOIN recruitment.applications a
                     ON (a.org_id,a.id,a.job_id)=(f.org_id,f.application_id,f.job_id)
                   WHERE f.org_id=%s AND f.batch_id=%s ORDER BY f.id""", (actor.org_id, batch_id),
            ).fetchall()
            return {"id": str(batch_id), "status": row["status"], "files": [
                {"fileId": str(file["id"]), "status": file["status"], "errorCode": file["error_code"],
                 "applicationId": str(file["application_id"]) if file["application_id"] else None,
                 "candidateId": str(file["candidate_id"]) if file["candidate_id"] else None} for file in files
            ]}

    def pipeline_status(self, actor, job_id, batch_id):
        with self.transaction(actor.org_id) as conn:
            self.authorize(conn, actor, job_id=job_id)
            rows = conn.execute(
                """SELECT b.status AS batch_status,f.id::text AS "fileId",f.status,f.error_code AS "errorCode",
                          a.id::text AS "applicationId",t.id::text AS "taskId",t.status AS "taskStatus",
                          t.error_code AS "taskErrorCode",r.route AS "activeRoute",r.run_id::text AS "currentRunId"
                   FROM recruitment.intake_batches b
                   JOIN recruitment.intake_files f ON (f.org_id,f.batch_id,f.job_id)=(b.org_id,b.id,b.job_id)
                   LEFT JOIN recruitment.applications a ON (a.org_id,a.id,a.job_id)=(f.org_id,f.application_id,f.job_id)
                   LEFT JOIN LATERAL (
                     SELECT id,status,error_code FROM recruitment.agent_tasks
                     WHERE org_id=a.org_id AND application_id=a.id AND kind='screen' ORDER BY id DESC LIMIT 1
                   ) t ON true
                   LEFT JOIN recruitment.routing_decisions r ON (r.org_id,r.id)=(a.org_id,a.active_routing_id)
                   WHERE (b.org_id,b.job_id,b.id)=(%s,%s,%s) ORDER BY f.id""",
                (actor.org_id, job_id, batch_id),
            ).fetchall()
        if not rows:
            raise IntakeError(404, "resource_not_found")
        status = rows[0]["batch_status"]
        files, tasks = Counter(), {}
        for row in rows:
            del row["batch_status"]
            files[row["status"]] += 1
            if row["taskId"]:
                tasks[row["taskId"]] = row["taskStatus"]
        counts = Counter(tasks.values())
        summary = {"totalFiles": len(rows), "parsed": files["parsed"], "needsReview": files["needs_review"],
                   "failed": files["failed"]}
        for key in ("queued", "running", "succeeded", "failed", "paused"):
            summary["tasks" + key.title()] = counts[key]
        return {"batchId": str(batch_id), "batchStatus": status, "summary": summary, "items": rows}

    def candidate_card(self, actor, job_id, candidate_id):
        with self.transaction(actor.org_id) as conn:
            self.authorize(conn, actor, job_id=job_id)
            row = conn.execute(
                """SELECT c.id,c.display_name,a.id AS application_id
                   FROM recruitment.applications a
                   JOIN recruitment.candidates c ON (c.org_id,c.id)=(a.org_id,a.candidate_id)
                   WHERE (a.org_id,a.job_id,a.candidate_id)=(%s,%s,%s)""",
                (actor.org_id, job_id, candidate_id),
            ).fetchone()
            if not row:
                raise IntakeError(404, "resource_not_found")
            resumes = conn.execute(
                "SELECT resume_id FROM recruitment.application_resumes WHERE org_id=%s AND application_id=%s ORDER BY resume_id",
                (actor.org_id, row["application_id"]),
            ).fetchall()
            return {"candidateId": str(row["id"]), "displayName": row["display_name"],
                    "authorizedResumeIds": [str(resume["resume_id"]) for resume in resumes]}

    def identity_matches(self, conn, org_id, parsed):
        keys = set()
        values = {"email": set(), "phone": set()}
        for kind in self.identity_kinds:
            for field in parsed.fields[kind]:
                value = field.value.casefold() if kind == "email" else re.sub(r"[^+0-9]", "", field.value)
                values[kind].add(value)
                digest = hmac.new(self.identity_secret, f"{org_id}:{kind}:{value}".encode(), hashlib.sha256)
                keys.add((kind, digest.hexdigest()))
        candidates = set()
        for kind, value in sorted(keys):
            row = conn.execute(
                """SELECT candidate_id FROM recruitment.candidate_identity_keys
                   WHERE (org_id,kind,match_key)=(%s,%s,%s)""", (org_id, kind, value),
            ).fetchone()
            if row:
                candidates.add(self.canonical_candidate(conn, org_id, row["candidate_id"]))
        ambiguous = len(candidates) > 1 or any(len(items) > 1 for items in values.values())
        return next(iter(candidates), None), keys, ambiguous

    def canonical_candidate(self, conn, org_id, candidate_id):
        row = conn.execute(
            """WITH RECURSIVE aliases AS (
                 SELECT id,canonical_candidate_id FROM recruitment.candidates WHERE org_id=%s AND id=%s
                 UNION
                 SELECT c.id,c.canonical_candidate_id FROM aliases a
                 JOIN recruitment.candidates c ON c.org_id=%s AND c.id=a.canonical_candidate_id
               ) SELECT id FROM aliases WHERE canonical_candidate_id IS NULL""", (org_id, candidate_id, org_id),
        ).fetchone()
        if not row:
            raise IntakeError(409, "invalid_candidate_alias")
        return row["id"]

    def persist_file(self, conn, file, parsed, error):
        org_id, job_id = file["org_id"], file["job_id"]
        source_key = f"{job_id}:{file['digest']}"
        duplicate = conn.execute(
            """SELECT r.id AS resume_id, f.application_id, f.status, f.error_code
               FROM recruitment.candidate_sources s
               JOIN recruitment.resumes r ON (r.org_id,r.source_id)=(s.org_id,s.id)
               JOIN recruitment.intake_files f ON (f.org_id,f.resume_id)=(r.org_id,r.id)
               WHERE (s.org_id,s.channel,s.submission_key)=(%s,%s,%s) ORDER BY f.id LIMIT 1""",
            (org_id, file["channel"], source_key),
        ).fetchone()
        if duplicate:
            return duplicate

        candidate_id, keys, conflict = self.identity_matches(conn, org_id, parsed) if parsed else (None, set(), False)
        names = parsed.fields["name"] if parsed else []
        name = names[0].value if len(names) == 1 else None
        weak_match = not candidate_id and name is not None and conn.execute(
            """SELECT 1 FROM recruitment.candidates
               WHERE org_id=%s AND lower(display_name)=lower(%s) AND canonical_candidate_id IS NULL LIMIT 1""",
            (org_id, name),
        ).fetchone() is not None
        if not candidate_id or conflict:
            candidate_id = conn.execute(
                "INSERT INTO recruitment.candidates(org_id,display_name) VALUES (%s,%s) RETURNING id",
                (org_id, name),
            ).fetchone()["id"]
        if not conflict:
            for kind, value in sorted(keys):
                conn.execute(
                    """INSERT INTO recruitment.candidate_identity_keys(org_id,kind,match_key,candidate_id)
                       VALUES (%s,%s,%s,%s) ON CONFLICT DO NOTHING""", (org_id, kind, value, candidate_id),
                )
        basis = (
            f"candidate_submission:{file['privacy_notice_version']}"
            if file["channel"] == "form" else "authorized_hr_upload"
        )
        source_id = conn.execute(
            """INSERT INTO recruitment.candidate_sources
               (org_id,candidate_id,channel,submission_key,purpose,processing_basis)
               VALUES (%s,%s,%s,%s,'recruitment',%s) RETURNING id""",
            (org_id, candidate_id, file["channel"], source_key, basis),
        ).fetchone()["id"]
        original_key = str(file["object_key"]) + ".original"
        resume_id = conn.execute(
            """INSERT INTO recruitment.resumes
               (org_id,candidate_id,source_id,version,object_key,content_digest)
               VALUES (%s,%s,%s,1,%s,%s) RETURNING id""",
            (org_id, candidate_id, source_id, original_key, file["digest"]),
        ).fetchone()["id"]
        parsed_key = None
        application_id = None
        status = "failed"
        if parsed:
            parsed_key = str(file["object_key"]) + ".parsed.json"
            self.write_object(
                self.root / parsed_key,
                json.dumps(asdict(parsed), ensure_ascii=False, separators=(",", ":")).encode(),
            )
            existing = conn.execute(
                """SELECT id FROM recruitment.applications WHERE (org_id,job_id,candidate_id)=(%s,%s,%s)""",
                (org_id, job_id, candidate_id),
            ).fetchone()
            application_id = existing["id"] if existing else conn.execute(
                """INSERT INTO recruitment.applications(org_id,job_id,candidate_id)
                   VALUES (%s,%s,%s) RETURNING id""", (org_id, job_id, candidate_id),
            ).fetchone()["id"]
            conn.execute(
                """INSERT INTO recruitment.application_resumes(org_id,application_id,candidate_id,resume_id)
                   VALUES (%s,%s,%s,%s)""", (org_id, application_id, candidate_id, resume_id),
            )
            error = "identity_conflict" if conflict else (
                "possible_duplicate" if weak_match else ("insufficient_extractable_data" if parsed.warnings else None)
            )
            status = "needs_review" if error else "parsed"
        conn.execute(
            """INSERT INTO recruitment.candidate_processing_records
               (org_id,resume_id,attempt,status,parser_version,parsed_object_key,error_code)
               VALUES (%s,%s,1,%s,%s,%s,%s)""",
            (org_id, resume_id, "complete" if parsed else "failed", PARSER_VERSION, parsed_key, error),
        )
        return {"resume_id": resume_id, "application_id": application_id, "status": status, "error_code": error}

    def process_batch(self, org_id, batch_id):
        while True:
            with self.transaction(org_id) as conn:
                # Serialize writes that resolve tenant-scoped identity ownership.
                conn.execute("SELECT pg_advisory_xact_lock(%s)", (org_id,))
                batch = conn.execute(
                    "SELECT * FROM recruitment.intake_batches WHERE org_id=%s AND id=%s FOR UPDATE",
                    (org_id, batch_id),
                ).fetchone()
                if not batch or batch["status"] != "queued":
                    return
                file = conn.execute(
                    """SELECT * FROM recruitment.intake_files WHERE org_id=%s AND batch_id=%s
                       AND status='uploaded' ORDER BY id LIMIT 1 FOR UPDATE""", (org_id, batch_id),
                ).fetchone()
                if not file:
                    conn.execute(
                        "UPDATE recruitment.intake_batches SET status='processed' WHERE org_id=%s AND id=%s",
                        (org_id, batch_id),
                    )
                    return
                data = (self.root / (str(file["object_key"]) + ".original")).read_bytes()
                if hashlib.sha256(data).hexdigest() != file["digest"]:
                    parsed, error = None, "object_digest_mismatch"
                else:
                    try:
                        parsed, error = parse_resume(data, file["media_type"]), None
                    except ResumeError as exception:
                        parsed, error = None, exception.code
                result = self.persist_file(conn, {**file, "channel": batch["channel"],
                                                  "privacy_notice_version": batch["privacy_notice_version"]},
                                           parsed, error)
                conn.execute(
                    """UPDATE recruitment.intake_files SET status=%s,error_code=%s,resume_id=%s,application_id=%s
                       WHERE org_id=%s AND id=%s""",
                    (result["status"], result["error_code"], result["resume_id"],
                     result["application_id"], org_id, file["id"]),
                )

    def queued_batches(self, org_id):
        with self.transaction(org_id) as conn:
            rows = conn.execute(
                """SELECT id FROM recruitment.intake_batches
                   WHERE org_id=%s AND status='queued' ORDER BY id LIMIT 25""", (org_id,),
            ).fetchall()
            return [row["id"] for row in rows]

    def duplicate_candidates(self, actor, job_id, cursor, limit):
        with self.transaction(actor.org_id) as conn:
            self.authorize(conn, actor, job_id=job_id)
            rows = conn.execute(
                """WITH page AS (
                     SELECT a.org_id,a.job_id,a.id,a.candidate_id,c.display_name,
                            CASE WHEN bool_or(f.error_code='identity_conflict') THEN 'identity_conflict'
                                 ELSE 'possible_duplicate' END AS reason
                     FROM recruitment.applications a
                     JOIN recruitment.candidates c ON (c.org_id,c.id)=(a.org_id,a.candidate_id)
                     JOIN recruitment.intake_files f ON (f.org_id,f.job_id,f.application_id)=(a.org_id,a.job_id,a.id)
                     WHERE (a.org_id,a.job_id)=(%s,%s) AND a.id>%s
                       AND f.error_code IN ('possible_duplicate','identity_conflict')
                       AND c.canonical_candidate_id IS NULL AND c.erasure_started_at IS NULL
                       AND a.erasure_started_at IS NULL AND NOT EXISTS (
                         SELECT 1 FROM recruitment.candidate_merge_events m
                         WHERE (m.org_id,m.job_id)=(a.org_id,a.job_id)
                           AND a.candidate_id IN (m.source_candidate_id,m.target_candidate_id))
                     GROUP BY a.org_id,a.job_id,a.id,a.candidate_id,c.display_name
                     ORDER BY a.id LIMIT %s
                   )
                   SELECT p.*,ARRAY(
                     SELECT jsonb_build_object('candidateId',t.id::text,'displayName',t.display_name)
                     FROM recruitment.applications b
                     JOIN recruitment.candidates t ON (t.org_id,t.id)=(b.org_id,b.candidate_id)
                     WHERE (b.org_id,b.job_id)=(p.org_id,p.job_id) AND t.id<>p.candidate_id
                       AND t.canonical_candidate_id IS NULL AND t.erasure_started_at IS NULL
                       AND b.erasure_started_at IS NULL
                     ORDER BY (lower(t.display_name)=lower(p.display_name)) DESC NULLS LAST,t.id LIMIT 10
                   ) AS targets FROM page p ORDER BY p.id""",
                (actor.org_id, job_id, cursor, limit + 1),
            ).fetchall()
            return {"items": [
                {"applicationId": str(row["id"]), "sourceCandidateId": str(row["candidate_id"]),
                 "sourceName": row["display_name"], "reasonCode": row["reason"], "suggestedTargets": row["targets"]}
                for row in rows[:limit]
            ], "nextCursor": str(rows[limit - 1]["id"]) if len(rows) > limit else None}

    def review_merge(self, actor, job_id, key, payload):
        source_id, target_id = int(payload["sourceCandidateId"]), int(payload["targetCandidateId"])
        if source_id == target_id:
            raise IntakeError(400, "invalid_request")
        with self.transaction(actor.org_id) as conn:
            job = self.authorize(conn, actor, job_id=job_id)
            conn.execute("SELECT pg_advisory_xact_lock(%s)", (actor.org_id,))
            request_hash = fingerprint(payload)
            existing = conn.execute(
                """SELECT id,decision,reviewer_id,request_fingerprint FROM recruitment.candidate_merge_events
                   WHERE (org_id,job_id,reviewer_id,request_key)=(%s,%s,%s,%s)""",
                (actor.org_id, job_id, job["user_id"], key),
            ).fetchone()
            if existing:
                if existing["request_fingerprint"] != request_hash:
                    raise IntakeError(409, "idempotency_conflict")
                return self.merge_result(existing)
            accessible = conn.execute(
                """SELECT count(*) AS matches FROM recruitment.applications
                   WHERE org_id=%s AND job_id=%s AND candidate_id=ANY(%s)""",
                (actor.org_id, job_id, [source_id, target_id]),
            ).fetchone()
            if accessible["matches"] != 2:
                raise IntakeError(404, "resource_not_found")
            if conn.execute("SELECT 1 FROM recruitment.candidates WHERE org_id=%s AND id=ANY(%s) "
                            "AND erasure_started_at IS NOT NULL", (actor.org_id, [source_id, target_id])).fetchone():
                raise IntakeError(409, "invalid_transition")
            if self.canonical_candidate(conn, actor.org_id, source_id) != source_id or (
                self.canonical_candidate(conn, actor.org_id, target_id) != target_id
            ):
                raise IntakeError(409, "invalid_transition")
            if payload["decision"] == "merged":
                conn.execute(
                    "UPDATE recruitment.candidates SET canonical_candidate_id=%s WHERE org_id=%s AND id=%s",
                    (target_id, actor.org_id, source_id),
                )
            row = conn.execute(
                """INSERT INTO recruitment.candidate_merge_events
                   (org_id,source_candidate_id,target_candidate_id,reviewer_id,decision,reason,job_id,
                    request_key,request_fingerprint) VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s)
                   RETURNING id,decision,reviewer_id""",
                (actor.org_id, source_id, target_id, job["user_id"], payload["decision"],
                 payload["reason"], job_id, key, request_hash),
            ).fetchone()
            return self.merge_result(row)

    @staticmethod
    def merge_result(row):
        return {"id": str(row["id"]), "decision": row["decision"], "reviewerId": str(row["reviewer_id"])}
