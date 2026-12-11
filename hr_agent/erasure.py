"""Submit job-scoped erasure requests and run the independent cleanup worker."""

import argparse
import json
import os
import re
import stat
from datetime import datetime, timedelta, timezone
from contextlib import contextmanager
from pathlib import Path

import psycopg
from psycopg import sql
from psycopg.rows import dict_row
from psycopg.types.json import Jsonb

from .ingest import IntakeError, fingerprint
from .retention import deadline_view, retention_days

OBJECT_ID = r"[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}"
OBJECT_PATTERNS = {
    "originals": re.compile(OBJECT_ID + r"\.original"),
    "parsed": re.compile(OBJECT_ID + r"\.parsed\.json"),
    "modelOutputs": re.compile(rf"({OBJECT_ID})(?:\.repair)?\.evaluation\.json"),
    "mail": re.compile(OBJECT_ID + r"\.mail\.json"),
}
RECEIPT_COLUMNS = "id,candidate_id,status,requested_at,completed_at,result_summary"


class CleanupError(ValueError):
    pass


def present(row):
    return {"id": str(row["id"]), "candidateId": str(row["candidate_id"]) if row["candidate_id"] else None,
            "status": row["status"], "requestedAt": row["requested_at"].isoformat(),
            "completedAt": row["completed_at"].isoformat() if row["completed_at"] else None,
            **deadline_view(row["requested_at"], row["status"], retention_days()),
            "resultSummary": row["result_summary"] if row["status"] == "completed" else None}


def audit(conn, org_id, job_id, request_id, user_id, actor_kind, action, reason, result):
    conn.execute(
        """INSERT INTO recruitment.audit_logs(org_id,job_id,actor_kind,actor_user_id,object_type,object_ref,
           action,reason,after_values) VALUES (%s,%s,%s,%s,'data_erasure_request',%s,%s,%s,%s)""",
        (org_id, job_id, actor_kind, user_id, str(request_id), action, reason, Jsonb(result)),
    )


class ErasureService:
    def __init__(self, intake):
        self.intake = intake

    @staticmethod
    def authorize(conn, actor, job_id):
        if actor.kind not in ("admin", "hr"):
            raise IntakeError(404, "resource_not_found")
        row = conn.execute("SELECT user_id,role FROM recruitment.erasure_job_actor(%s,%s,%s)",
                           (actor.subject, actor.org_id, job_id)).fetchone()
        if row is None or (actor.kind == "admin" and row["role"] != "admin"):
            raise IntakeError(404, "resource_not_found")
        return row

    def create_request(self, actor, job_id, candidate_id, key, reason):
        org_id = actor.org_id
        request_key = fingerprint({"actor": actor.subject, "key": key})
        digest = fingerprint({"jobId": job_id, "reason": reason})
        with self.intake.transaction(org_id) as conn:
            member = self.authorize(conn, actor, job_id)
            conn.execute("SELECT pg_advisory_xact_lock(%s)", (org_id,))
            if not conn.execute(
                "SELECT 1 FROM recruitment.applications WHERE (org_id,job_id,candidate_id)=(%s,%s,%s)",
                (org_id, job_id, candidate_id),
            ).fetchone():
                raise IntakeError(404, "resource_not_found")
            existing = conn.execute(
                f"SELECT {RECEIPT_COLUMNS},request_fingerprint FROM recruitment.data_erasure_requests "
                "WHERE (org_id,candidate_id,request_key)=(%s,%s,%s)",
                (org_id, candidate_id, request_key),
            ).fetchone()
            if existing:
                if existing["request_fingerprint"] != digest:
                    raise IntakeError(409, "idempotency_conflict")
                return present(existing)
            row = conn.execute(
                """INSERT INTO recruitment.data_erasure_requests
                   (org_id,job_id,candidate_id,requested_by,reason,request_key,request_fingerprint)
                   VALUES (%s,%s,%s,%s,%s,%s,%s) RETURNING """ + RECEIPT_COLUMNS,
                (org_id, job_id, candidate_id, member["user_id"], reason, request_key, digest),
            ).fetchone()
            audit(conn, org_id, job_id, row["id"], member["user_id"], member["role"], "erasure_requested",
                  "Authorized erasure request", {"status": "pending"})
            return present(row)

    def get_request(self, actor, job_id, request_id):
        with self.intake.transaction(actor.org_id) as conn:
            self.authorize(conn, actor, job_id)
            row = conn.execute(
                f"SELECT {RECEIPT_COLUMNS} FROM recruitment.data_erasure_requests WHERE (org_id,job_id,id)=(%s,%s,%s)",
                (actor.org_id, job_id, request_id),
            ).fetchone()
            if not row:
                raise IntakeError(404, "resource_not_found")
            return present(row)


@contextmanager
def tenant_transaction(conn, org_id):
    with conn.transaction():
        conn.execute("SELECT set_config('hr_agent.org_id',%s,true)", (str(org_id),))
        yield


def update_rows(conn, table, assignment, predicate, args):
    # The assignments and predicates are internal SQL constants, never supplied by the caller of the CLI.
    return conn.execute(sql.SQL("UPDATE recruitment.{} SET {} WHERE {}").format(
        sql.Identifier(table), sql.SQL(assignment), sql.SQL(predicate)), args).rowcount


class ErasureExecutor:
    def __init__(self, dsn, object_dir, *, min_age_seconds=0):
        if min_age_seconds < 0:
            raise ValueError("minimum age must be nonnegative")
        self.dsn = dsn
        self.root = Path(object_dir).resolve(strict=True)
        if not self.root.is_dir():
            raise CleanupError("object_store_unavailable")
        self.min_age_seconds = min_age_seconds

    @contextmanager
    def operator(self):
        with psycopg.connect(self.dsn, autocommit=True, row_factory=dict_row) as conn:
            allowed = conn.execute(
                """SELECT NOT rolsuper AND NOT rolbypassrls
                   AND has_table_privilege(current_user,'recruitment.candidate_identity_keys','DELETE')
                   AND NOT has_table_privilege(current_user,'recruitment.candidate_identity_keys','TRUNCATE') AS allowed
                   FROM pg_catalog.pg_roles WHERE rolname=current_user""",
            ).fetchone()
            if not allowed or not allowed["allowed"]:
                raise CleanupError("erasure_operator_required")
            yield conn

    def unlinked_models(self):
        """List aged files with no database ownership for operator review only."""
        cutoff = (datetime.now(timezone.utc) - timedelta(days=retention_days())).timestamp()
        keys = []
        with self.operator() as conn:
            for path in self.root.glob("*.evaluation.json"):
                if not OBJECT_PATTERNS["modelOutputs"].fullmatch(path.name):
                    continue
                try:
                    info = path.lstat()
                except FileNotFoundError:
                    continue
                if stat.S_ISREG(info.st_mode) and info.st_mtime <= cutoff:
                    keys.append(path.name)
            result = []
            for offset in range(0, len(keys), 500):
                result.extend(row["key"] for row in conn.execute(
                    "SELECT recruitment.unlinked_model_artifacts(%s::text[]) AS key", (keys[offset:offset + 500],),
                ).fetchall())
        return sorted(result)

    def execute(self, org_id, request_id, *, provider_notified=False):
        with self.operator() as conn:
            conn.execute("SELECT pg_advisory_lock(hashtextextended(%s,0))", (f"erasure:{org_id}",))
            with tenant_transaction(conn, org_id):
                row, candidates, applications = self.freeze(conn, org_id, request_id)
                if row["status"] == "completed":
                    return row["result_summary"]
            with tenant_transaction(conn, org_id):
                work = row["result_summary"]
                manifest = row["object_manifest"]
                if manifest is None:
                    work = self.stop_work(conn, org_id, applications)
                    manifest = self.inventory(conn, org_id, candidates, applications)
                    persisted = {category: sorted(keys) for category, keys in manifest.items()}
                    conn.execute("UPDATE recruitment.data_erasure_requests SET result_summary=%s,object_manifest=%s "
                                 "WHERE (org_id,id)=(%s,%s)", (Jsonb(work), Jsonb(persisted), org_id, request_id))
            objects = self.remove_files(manifest)
            with tenant_transaction(conn, org_id):
                conn.execute("SELECT set_config('hr_agent.erasure_request_id',%s,true)", (str(request_id),))
                redacted = self.redact(conn, org_id, candidates, applications)
                summary = {"objects": objects, "stoppedWork": work, "database": redacted,
                           "providerCopies": {"notice": "notified" if provider_notified else "not_notified"}}
                conn.execute(
                    """UPDATE recruitment.data_erasure_requests SET status='completed', completed_at=now(),
                       result_summary=%s, object_manifest=NULL, reason='erased' WHERE (org_id,id)=(%s,%s)""",
                    (Jsonb(summary), org_id, request_id),
                )
                audit(conn, org_id, row["job_id"], request_id, None, "system", "erasure_completed", None, summary)
                return summary

    def freeze(self, conn, org_id, request_id):
        # Use the same organization lock as intake identity resolution and manual merges.
        conn.execute("SELECT pg_advisory_xact_lock(%s)", (org_id,))
        row = conn.execute(
            """SELECT *, requested_at <= now()-make_interval(secs=>%s) AS eligible
               FROM recruitment.data_erasure_requests WHERE (org_id,id)=(%s,%s) FOR UPDATE""",
            (self.min_age_seconds, org_id, request_id),
        ).fetchone()
        if not row or not row["requested_by"]:
            raise CleanupError("erasure_request_not_found")
        if row["status"] == "completed":
            return row, [], []
        if not row["candidate_id"] or row["status"] not in ("pending", "running"):
            raise CleanupError("invalid_erasure_transition")
        if row["status"] == "pending" and not row["eligible"]:
            raise CleanupError("erasure_retention_pending")
        if row["status"] == "pending" and row["job_id"] is None:
            eligible = conn.execute(
                """SELECT recruitment.retention_candidate_since(%s,%s) <= now()-make_interval(secs=>%s*86400.0)
                   AS due""", (org_id, row["candidate_id"], retention_days()),
            ).fetchone()["due"]
            if not eligible:
                raise CleanupError("retention_candidate_ineligible")
        candidates = [item["id"] for item in conn.execute(
            """WITH RECURSIVE family AS (
                 SELECT id,canonical_candidate_id FROM recruitment.candidates WHERE (org_id,id)=(%s,%s)
                 UNION
                 SELECT c.id,c.canonical_candidate_id FROM recruitment.candidates c JOIN family f
                   ON (c.canonical_candidate_id=f.id OR c.id=f.canonical_candidate_id) WHERE c.org_id=%s
               ) SELECT id FROM family ORDER BY id""", (org_id, row["candidate_id"], org_id),
        ).fetchall()]
        conn.execute("UPDATE recruitment.candidates SET erasure_started_at=now() "
                     "WHERE org_id=%s AND id=ANY(%s) AND erasure_started_at IS NULL", (org_id, candidates))
        applications = [item["id"] for item in conn.execute(
            "SELECT id FROM recruitment.applications WHERE org_id=%s AND candidate_id=ANY(%s) ORDER BY id FOR UPDATE",
            (org_id, candidates),
        ).fetchall()]
        conn.execute("UPDATE recruitment.applications SET erasure_started_at=now(), "
                     "withdrawn_at=COALESCE(withdrawn_at,now()), revision=revision+1 "
                     "WHERE org_id=%s AND id=ANY(%s) AND erasure_started_at IS NULL", (org_id, applications))
        conn.execute("UPDATE recruitment.data_erasure_requests SET status='running' WHERE (org_id,id)=(%s,%s)",
                     (org_id, request_id))
        return row, candidates, applications

    @staticmethod
    def stop_work(conn, org_id, applications):
        scope = "org_id=%s AND application_id=ANY(%s)"
        args = (org_id, applications)
        threads = "SELECT id FROM recruitment.communication_threads WHERE " + scope
        actions = "thread_id IN (" + threads + ") AND org_id=%s"
        update_rows(conn, "communication_threads", "mode='closed',revision=revision+1", scope + " AND mode<>'closed'", args)
        cancelled_outbound = update_rows(conn, "outbound_actions", "status='cancelled'",
                                         actions + " AND status='draft'", (*args, org_id))
        in_flight = conn.execute("SELECT count(*) AS total FROM recruitment.outbound_actions WHERE " + actions
                                 + " AND status IN ('dispatching','unknown')", (*args, org_id)).fetchone()["total"]
        cancelled_tasks = update_rows(conn, "agent_tasks", "status='cancelled',generation=generation+1,lease_id=NULL,"
                                      "leased_until=NULL,retry_after=NULL,error_code='data_erased'",
                                      scope + " AND status IN ('queued','running','paused')", args)
        update_rows(conn, "agent_task_steps", "status='cancelled',next_retry_at=NULL",
                    "org_id=%s AND status IN ('queued','running') AND task_id IN "
                    "(SELECT id FROM recruitment.agent_tasks WHERE " + scope + ")", (org_id, *args))
        cancelled_requests = update_rows(conn, "verification_requests", "status='cancelled'", scope + " AND status='pending'", args)
        failed_runs = update_rows(conn, "evaluation_runs", "status='failed',worker_lease=NULL,leased_until=NULL,"
                                  "retry_after=NULL,error_code='data_erased',finished_at=now()", scope + " AND status='pending'", args)
        return {"draftsCancelled": cancelled_outbound, "deliveryAlreadyClaimed": in_flight,
                "tasksCancelled": cancelled_tasks, "questionsCancelled": cancelled_requests, "evaluationsStopped": failed_runs}

    def inventory(self, conn, org_id, candidates, applications):
        manifest = {category: set() for category in OBJECT_PATTERNS}
        for row in conn.execute(
            """SELECT r.object_key, p.parsed_object_key FROM recruitment.resumes r
               LEFT JOIN recruitment.candidate_processing_records p ON (r.org_id,r.id)=(p.org_id,p.resume_id)
               WHERE r.org_id=%s AND r.candidate_id=ANY(%s)""", (org_id, candidates),
        ).fetchall():
            if not re.fullmatch(r"erased:[0-9]+", row["object_key"]):
                manifest["originals"].add(row["object_key"])
            if row["parsed_object_key"] not in (None, "erased"):
                manifest["parsed"].add(row["parsed_object_key"])
        # A duplicate upload can have its own stored original while pointing to the same resume row.
        manifest["originals"].update(f"{row['object_key']}.original" for row in conn.execute(
            """SELECT f.object_key FROM recruitment.intake_files f JOIN recruitment.resumes r
                 ON (r.org_id,r.id)=(f.org_id,f.resume_id)
               WHERE r.org_id=%s AND r.candidate_id=ANY(%s) AND f.digest<>'erased'""", (org_id, candidates),
        ).fetchall())
        # Exclusive form batches can also contain uploaded files with no resume link.
        manifest["originals"].update(f"{row['object_key']}.original" for row in conn.execute(
            """SELECT object_key FROM recruitment.intake_files WHERE org_id=%s AND resume_id IS NULL
                 AND digest IS NOT NULL AND digest<>'erased' AND batch_id=ANY(%s)""",
            (org_id, self.form_batches(conn, org_id, candidates, shared=False)),
        ).fetchall())
        for row in conn.execute(
            """SELECT output_object_key,artifact_leases FROM recruitment.evaluation_runs
               WHERE org_id=%s AND application_id=ANY(%s)""", (org_id, applications),
        ).fetchall():
            leases = {str(lease) for lease in row["artifact_leases"]}
            key = row["output_object_key"]
            if key is not None:
                manifest["modelOutputs"].add(key)
                match = OBJECT_PATTERNS["modelOutputs"].fullmatch(key)
                if match:
                    leases.add(match[1])
            for lease in leases:
                for suffix in (".evaluation.json", ".repair.evaluation.json"):
                    sibling = lease + suffix
                    if (self.root / sibling).exists() or (self.root / sibling).is_symlink():
                        manifest["modelOutputs"].add(sibling)
        manifest["mail"].update(row["body_object_key"] for row in conn.execute(
            """SELECT m.body_object_key FROM recruitment.communication_messages m JOIN recruitment.communication_threads t
                 ON (m.org_id,m.thread_id)=(t.org_id,t.id) WHERE t.org_id=%s AND t.application_id=ANY(%s)
                   AND m.body_object_key<>'erased'""", (org_id, applications),
        ).fetchall())
        return manifest

    @staticmethod
    def form_batches(conn, org_id, candidates, *, shared):
        rows = conn.execute(
            """SELECT b.id FROM recruitment.intake_batches b
               JOIN recruitment.intake_files f ON (b.org_id,b.id)=(f.org_id,f.batch_id)
               LEFT JOIN recruitment.resumes r ON (f.org_id,f.resume_id)=(r.org_id,r.id)
               WHERE b.org_id=%s AND b.channel='form'
               GROUP BY b.id HAVING bool_or(r.candidate_id=ANY(%s))
                 AND coalesce(bool_or(r.candidate_id<>ALL(%s)),false)=%s""",
            (org_id, candidates, candidates, shared),
        ).fetchall()
        return [row["id"] for row in rows]

    def remove_files(self, manifest):
        if any(not OBJECT_PATTERNS[category].fullmatch(key) for category, keys in manifest.items() for key in keys):
            raise CleanupError("invalid_erasure_object_key")
        summary = {}
        for category, keys in manifest.items():
            deleted = missing = 0
            for key in sorted(keys):
                path = self.root / key
                try:
                    if not stat.S_ISREG(path.lstat().st_mode):
                        raise CleanupError("invalid_erasure_object_type")
                    path.unlink()
                    deleted += 1
                except FileNotFoundError:
                    missing += 1
                except OSError:
                    raise CleanupError("object_store_unavailable") from None
            summary[category] = {"inventoried": len(keys), "deleted": deleted, "missing": missing}
        return summary

    @staticmethod
    def redact(conn, org_id, candidates, applications):
        by_app = "org_id=%s AND application_id=ANY(%s)"
        by_candidate = "org_id=%s AND candidate_id=ANY(%s)"
        app_args = (org_id, applications)
        candidate_args = (org_id, candidates)
        identity_keys = conn.execute("DELETE FROM recruitment.candidate_identity_keys WHERE " + by_candidate,
                                     candidate_args).rowcount
        counts = {"identityKeysDeleted": identity_keys, "candidates": len(candidates), "applications": len(applications)}
        counts["candidateNames"] = update_rows(conn, "candidates", "display_name=NULL", "org_id=%s AND id=ANY(%s)", candidate_args)
        counts["candidateSources"] = update_rows(conn, "candidate_sources", "submission_key='erased:' || id", by_candidate, candidate_args)
        counts["mergeNotes"] = update_rows(conn, "candidate_merge_events", "reason='erased'", "org_id=%s AND "
                                          "(source_candidate_id=ANY(%s) OR target_candidate_id=ANY(%s))", (*candidate_args, candidates))
        resumes = "SELECT id FROM recruitment.resumes WHERE " + by_candidate
        linked_files = "org_id=%s AND resume_id IN (" + resumes + ")"
        file_args = (org_id, *candidate_args)
        exclusive_forms = ErasureExecutor.form_batches(conn, org_id, candidates, shared=False)
        counts["sharedFormBatchesRetained"] = len(ErasureExecutor.form_batches(conn, org_id, candidates, shared=True))
        counts["formBatchesRedacted"] = update_rows(conn, "intake_batches", "actor_subject='erased:' || id,contact=NULL",
                                                    "org_id=%s AND id=ANY(%s)", (org_id, exclusive_forms))
        counts["unlinkedFormFiles"] = update_rows(conn, "intake_files", "filename='erased',digest='erased'",
                                                 "org_id=%s AND resume_id IS NULL AND digest IS NOT NULL AND batch_id=ANY(%s)",
                                                 (org_id, exclusive_forms))
        counts["intakeFiles"] = update_rows(conn, "intake_files", "filename='erased',digest='erased'", linked_files, file_args)
        counts["processingRecords"] = update_rows(conn, "candidate_processing_records", "parsed_object_key='erased'",
                                                linked_files + " AND parsed_object_key IS NOT NULL", file_args)
        counts["resumes"] = update_rows(conn, "resumes", "object_key='erased:' || id,content_digest='erased'", by_candidate, candidate_args)
        for table, assignment in {
            "evaluation_runs": "input_snapshot=input_snapshot || '{\"evidence\":[]}',output_object_key=NULL,artifact_leases='{}'",
            "evidence_items": "excerpt='erased',locator='{\"erased\":true}'",
            "application_requirement_assessments": "reason='erased'",
            "evaluation_dimension_scores": "rationale='erased',strengths=NULL,limitations=NULL",
            "evaluation_reviews": "reason='erased'",
            "evaluation_review_scores": "reason='erased'",
            "routing_decisions": "reason='erased'",
            "application_decisions": "reason='erased'",
            "recommendation_items": "report=jsonb_build_object('candidateId',report->'candidateId','ranking',report->'ranking','erased',true)",
            "verification_requests": "question='erased',resolution_note=CASE WHEN resolved_at IS NOT NULL THEN 'erased' END",
            "verification_responses": "response='erased'",
            "agent_tasks": "input_payload='{}'",
        }.items():
            counts[table] = update_rows(conn, table, assignment, by_app, app_args)
        threads = "thread_id IN (SELECT id FROM recruitment.communication_threads WHERE " + by_app + ") AND org_id=%s"
        counts["outboundActions"] = update_rows(conn, "outbound_actions", "recipient='erased@example.invalid',body='erased'",
                                                threads, (*app_args, org_id))
        counts["mailMessages"] = update_rows(conn, "communication_messages", "body_object_key='erased',payload_fingerprint=NULL",
                                             threads, (*app_args, org_id))
        counts["taskSteps"] = update_rows(conn, "agent_task_steps", "output_ref=NULL", "org_id=%s AND task_id IN "
                                        "(SELECT id FROM recruitment.agent_tasks WHERE " + by_app + ")", (org_id, *app_args))
        counts["auditPayloads"] = update_rows(conn, "audit_logs", "reason='erased',before_values=NULL,after_values=NULL",
                                             "org_id=%s AND object_type='application' AND object_ref=ANY(%s)",
                                             (org_id, list(map(str, applications))))
        counts["verificationReceipts"] = update_rows(
            conn, "hr_command_receipts", "result=result #- '{resolution,reason}'",
            "org_id=%s AND operation=ANY(%s)", (org_id, [f"verification_status:{app}" for app in applications]),
        )
        return counts


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--org", type=int)
    mode = parser.add_mutually_exclusive_group(required=True)
    mode.add_argument("--request", type=int)
    mode.add_argument("--inventory-unlinked-models", action="store_true")
    parser.add_argument("--provider-notified", action="store_true", help="record an independently sent provider notice")
    parser.add_argument("--min-age-seconds", type=int, default=os.getenv("HR_AGENT_ERASURE_MIN_AGE_SECONDS", "0"))
    args = parser.parse_args(argv)
    if args.request is not None and (not args.org or args.org < 1 or args.request < 1):
        parser.error("organization and request IDs must be positive")
    if args.min_age_seconds < 0:
        parser.error("minimum request age must be nonnegative")
    if args.inventory_unlinked_models and (args.org is not None or args.provider_notified):
        parser.error("orphan inventory operates on the private object directory, without an organization or notice")
    dsn, root = os.getenv("HR_AGENT_ERASURE_DSN"), os.getenv("HR_AGENT_OBJECT_DIR")
    if not dsn or not root:
        parser.error("set HR_AGENT_ERASURE_DSN and HR_AGENT_OBJECT_DIR")
    try:
        executor = ErasureExecutor(dsn, root, min_age_seconds=args.min_age_seconds)
        if args.inventory_unlinked_models:
            result = {"unlinkedModelArtifacts": executor.unlinked_models(), "disposition": "manual_review"}
        else:
            # Inspect old, unattributed files as part of operator inventory without sharing names in a tenant receipt.
            unlinked = executor.unlinked_models()
            result = executor.execute(args.org, args.request, provider_notified=args.provider_notified)
            result = {**result, "unlinkedModelArtifacts": unlinked}
    except CleanupError as error:
        parser.exit(1, f"Erasure stopped: {error}\n")
    except (OSError, psycopg.Error):
        parser.exit(1, "Erasure stopped: storage or database operation failed\n")
    print(json.dumps(result, ensure_ascii=False))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
