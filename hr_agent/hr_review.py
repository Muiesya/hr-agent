"""Human reviews, frozen shortlist reports and final decisions."""

import json

from psycopg.types.json import Jsonb

from .evaluation import PARSED_KEY
from .ingest import IntakeError, fingerprint
from .resume import EMAIL


def rank_scores(scores, weights):
    total = sum(weights.values())
    weighted = [(scores[dim], weight) for dim, weight in weights.items() if weight > 0 and scores.get(dim) is not None]
    covered = sum(weight for _, weight in weighted)
    return {"coverage": round(covered / total, 6) if total else 0.0,
            "score": round(sum(score * weight for score, weight in weighted) / covered, 4) if covered else None}


def audit(conn, org_id, job_id, user_id, object_ref, action, reason, before, after):
    conn.execute(
        """INSERT INTO recruitment.audit_logs
           (org_id,job_id,actor_kind,actor_user_id,object_type,object_ref,action,reason,before_values,after_values)
           VALUES (%s,%s,'hr',%s,%s,%s,%s,%s,%s,%s)""",
        (org_id, job_id, user_id, "application", str(object_ref), action, reason,
         Jsonb(before) if before is not None else None, Jsonb(after)),
    )


class HRReviewService:
    def __init__(self, intake):
        self.intake = intake

    def authorized_application(self, conn, actor, application_id, *, lock=False):
        application = conn.execute(
            """SELECT id,job_id,candidate_id,revision,active_routing_id,withdrawn_at,withdrawal_key,withdrawal_fingerprint
               FROM recruitment.applications WHERE org_id=%s AND id=%s"""
            + (" FOR UPDATE" if lock else ""), (actor.org_id, application_id),
        ).fetchone()
        if not application:
            raise IntakeError(404, "resource_not_found")
        job = self.intake.authorize(conn, actor, job_id=application["job_id"])
        return application, job["user_id"]

    @staticmethod
    def current_route(conn, org_id, application):
        if not application["active_routing_id"] or application["withdrawn_at"]:
            return None
        return conn.execute(
            """SELECT id,run_id,route FROM recruitment.routing_decisions WHERE org_id=%s AND id=%s""",
            (org_id, application["active_routing_id"]),
        ).fetchone()

    @staticmethod
    def current_completed_run(conn, org_id, application_id):
        return conn.execute(
            """SELECT id,job_id,job_version FROM recruitment.evaluation_runs WHERE org_id=%s
               AND application_id=%s AND status='complete' ORDER BY id DESC LIMIT 1""", (org_id, application_id),
        ).fetchone()

    @staticmethod
    def scoped_key(actor, key):
        return fingerprint({"actor": actor.subject, "key": key})

    @staticmethod
    def require_matching_replay(row, payload_hash):
        if row["request_fingerprint"] != payload_hash:
            raise IntakeError(409, "idempotency_conflict")

    def verification_receipt(self, conn, scope, digest):
        row = conn.execute(
            """SELECT request_fingerprint,result FROM recruitment.hr_command_receipts
               WHERE (org_id,job_id,user_id,operation,request_key)=(%s,%s,%s,%s,%s)""", scope,
        ).fetchone()
        if row:
            self.require_matching_replay(row, digest)
            return row["result"]
        return None

    @staticmethod
    def save_verification_receipt(conn, scope, digest, result):
        conn.execute(
            """INSERT INTO recruitment.hr_command_receipts
               (org_id,job_id,user_id,operation,request_key,request_fingerprint,result)
               VALUES (%s,%s,%s,%s,%s,%s,%s)""", (*scope, digest, Jsonb(result)),
        )

    @staticmethod
    def verification_resolution(row):
        if row["resolved_at"] is None:
            return None
        return {"reason": row["resolution_note"], "resolvedAt": row["resolved_at"].isoformat(),
                "resolvedBy": str(row["resolved_by"])}

    def verification_requests(self, actor, application_id, before=None, limit=25):
        with self.intake.transaction(actor.org_id) as conn:
            self.authorized_application(conn, actor, application_id)
            rows = conn.execute(
                """SELECT q.id,q.question_key,q.question,q.status,q.resolution_note,q.resolved_at,q.resolved_by,
                   COALESCE((SELECT jsonb_agg(jsonb_build_object('round', r.round, 'receivedAt', r.received_at)
                             ORDER BY r.round) FROM recruitment.verification_responses r
                             WHERE (r.org_id,r.application_id,r.request_id)=(q.org_id,q.application_id,q.id)),
                            '[]'::jsonb) AS responses
                   FROM recruitment.verification_requests q
                   WHERE (q.org_id,q.application_id)=(%s,%s) AND q.id < COALESCE(%s,9223372036854775807)
                   ORDER BY q.id DESC LIMIT %s""", (actor.org_id, application_id, before, limit + 1),
            ).fetchall()
        return {"items": [{"id": str(row["id"]), "questionKey": row["question_key"], "question": row["question"],
                           "status": row["status"], "responses": row["responses"],
                           "resolution": self.verification_resolution(row)} for row in rows[:limit]],
                "nextCursor": str(rows[limit - 1]["id"]) if len(rows) > limit else None}

    def resolve_verification(self, actor, application_id, request_id, key, payload):
        org_id = actor.org_id
        digest = fingerprint({**payload, "requestId": request_id})
        with self.intake.transaction(org_id) as conn:
            application, reviewer = self.authorized_application(conn, actor, application_id, lock=True)
            job_id = application["job_id"]
            scope = (org_id, job_id, reviewer, f"verification_status:{application_id}", key)
            saved = self.verification_receipt(conn, scope, digest)
            if saved is not None:
                return saved
            if application["withdrawn_at"]:
                raise IntakeError(409, "invalid_transition")
            request_scope = (org_id, application_id, request_id)
            request = conn.execute(
                """SELECT status FROM recruitment.verification_requests
                   WHERE (org_id,application_id,id)=(%s,%s,%s) FOR UPDATE""", request_scope,
            ).fetchone()
            if not request:
                raise IntakeError(404, "resource_not_found")
            if request["status"] != "pending":
                raise IntakeError(409, "invalid_transition")
            row = conn.execute(
                """UPDATE recruitment.verification_requests SET status=%s,resolution_note=%s,
                   resolved_at=now(),resolved_by=%s WHERE (org_id,application_id,id)=(%s,%s,%s)
                   RETURNING status,resolution_note,resolved_at,resolved_by""",
                (payload["status"], payload["reason"], reviewer, *request_scope),
            ).fetchone()
            result = {"id": str(request_id), "status": row["status"], "resolution": self.verification_resolution(row)}
            audit(conn, org_id, job_id, reviewer, application_id, "verification_request_resolved", payload["reason"],
                  {"status": request["status"], "requestId": str(request_id)},
                  {"status": row["status"], "requestId": str(request_id)})
            self.save_verification_receipt(conn, scope, digest, result)
            return result

    def record_manual_evidence(self, actor, application_id, key, payload):
        org_id = actor.org_id
        digest = fingerprint(payload)
        with self.intake.transaction(org_id) as conn:
            application, reviewer = self.authorized_application(conn, actor, application_id, lock=True)
            job_id = application["job_id"]
            scope = (org_id, job_id, reviewer, f"manual_evidence:{application_id}", key)
            saved = self.verification_receipt(conn, scope, digest)
            if saved is not None:
                return saved
            if application["withdrawn_at"]:
                raise IntakeError(409, "invalid_transition")
            locator = {"source": payload["source"], "verifiedBy": str(reviewer)}
            evidence_id = conn.execute(
                """INSERT INTO recruitment.evidence_items (org_id,application_id,reviewer_id,locator,excerpt)
                   VALUES (%s,%s,%s,%s,%s) RETURNING id""",
                (org_id, application_id, reviewer, Jsonb(locator), payload["excerpt"]),
            ).fetchone()["id"]
            self.advance_revision(conn, org_id, application_id)
            result = {"id": str(evidence_id), "applicationId": str(application_id), "field": "verified",
                      "locator": locator, "version": application["revision"] + 1}
            audit(conn, org_id, job_id, reviewer, application_id, "manual_evidence_recorded", payload["note"],
                  None, {"evidenceId": str(evidence_id), **locator})
            self.save_verification_receipt(conn, scope, digest, result)
            return result

    def create_review(self, actor, application_id, key, payload):
        org_id = actor.org_id
        run_id = int(payload["runId"])
        request_key = self.scoped_key(actor, key)
        digest = fingerprint(payload)
        with self.intake.transaction(org_id) as conn:
            application, reviewer = self.authorized_application(conn, actor, application_id, lock=True)
            previous = conn.execute(
                """SELECT * FROM recruitment.evaluation_reviews
                   WHERE (org_id,application_id,request_key)=(%s,%s,%s)""",
                (org_id, application_id, request_key),
            ).fetchone()
            if previous:
                self.require_matching_replay(previous, digest)
                return self.review_details(conn, previous)
            run = self.current_completed_run(conn, org_id, application_id)
            route = self.current_route(conn, org_id, application)
            if not run or not route or run["id"] != run_id or route["run_id"] != run_id:
                raise IntakeError(409, "stale_version")
            revisions = payload.get("scoreRevisions") or []
            if (payload["decision"] == "revise") != bool(revisions):
                raise IntakeError(400, "invalid_request")
            changed_ids = {item["scoreId"] for item in revisions}
            if len(changed_ids) != len(revisions):
                raise IntakeError(400, "invalid_request")
            row = conn.execute(
                """INSERT INTO recruitment.evaluation_reviews
                   (org_id,run_id,application_id,job_id,job_version,reviewer_id,decision,reason,request_key,request_fingerprint)
                   VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s,%s) RETURNING *""",
                (org_id, run_id, application_id, run["job_id"], run["job_version"], reviewer,
                 payload["decision"], payload["reason"], request_key, digest),
            ).fetchone()
            for revision in revisions:
                score_id, evidence_id = int(revision["scoreId"]), int(revision["evidenceId"])
                valid = conn.execute(
                    """SELECT s.id FROM recruitment.evaluation_dimension_scores s
                       JOIN recruitment.evidence_items e ON (s.org_id,s.application_id)=(e.org_id,e.application_id)
                       WHERE s.org_id=%s AND s.id=%s AND s.run_id=%s AND e.id=%s""",
                    (org_id, score_id, run_id, evidence_id),
                ).fetchone()
                if not valid:
                    raise IntakeError(422, "unprocessable_evidence")
                conn.execute(
                    """INSERT INTO recruitment.evaluation_review_scores
                       (org_id,review_id,score_id,run_id,application_id,revised_score,evidence_id,reason)
                       VALUES (%s,%s,%s,%s,%s,%s,%s,%s)""",
                    (org_id, row["id"], score_id, run_id, application_id, revision["revisedScore"],
                     evidence_id, revision["reason"]),
                )
            if revisions:
                conn.execute(
                    """INSERT INTO recruitment.hr_feedback_events(org_id,run_id,review_id,user_id)
                       VALUES (%s,%s,%s,%s)""", (org_id, run_id, row["id"], reviewer),
                )
            self.advance_revision(conn, org_id, application_id)
            view = self.review_details(conn, row)
            audit(conn, org_id, run["job_id"], reviewer, application_id, "evaluation_review", payload["reason"],
                  {"runId": str(run_id), "scores": [
                      {"scoreId": item["scoreId"], "score": item["beforeScore"]} for item in view["scoreRevisions"]
                  ]}, view)
            return view

    @staticmethod
    def advance_revision(conn, org_id, application_id):
        conn.execute("UPDATE recruitment.applications SET revision=revision+1 WHERE org_id=%s AND id=%s",
                     (org_id, application_id))

    @staticmethod
    def review_details(conn, row):
        revisions = conn.execute(
            """SELECT r.score_id,s.score::float8 AS before,r.revised_score::float8 AS revised,r.evidence_id,r.reason
               FROM recruitment.evaluation_review_scores r JOIN recruitment.evaluation_dimension_scores s
                 ON (r.org_id,r.score_id)=(s.org_id,s.id)
               WHERE (r.org_id,r.review_id)=(%s,%s) ORDER BY r.score_id""", (row["org_id"], row["id"]),
        ).fetchall()
        return {"id": str(row["id"]), "runId": str(row["run_id"]), "reviewerId": str(row["reviewer_id"]),
                "decision": row["decision"], "reason": row["reason"], "reviewedAt": row["reviewed_at"].isoformat(),
                "scoreRevisions": [{"scoreId": str(item["score_id"]), "beforeScore": item["before"],
                                    "revisedScore": item["revised"], "evidenceId": str(item["evidence_id"]),
                                    "reason": item["reason"]} for item in revisions]}

    def create_decision(self, actor, application_id, key, payload):
        org_id = actor.org_id
        run_id = int(payload["runId"])
        request_key, digest = self.scoped_key(actor, key), fingerprint(payload)
        with self.intake.transaction(org_id) as conn:
            application, reviewer = self.authorized_application(conn, actor, application_id, lock=True)
            existing = conn.execute(
                """SELECT d.*,e.job_version FROM recruitment.application_decisions d JOIN recruitment.evaluation_runs e
                   ON (d.org_id,d.run_id)=(e.org_id,e.id) WHERE (d.org_id,d.application_id,d.request_key)=(%s,%s,%s)""",
                (org_id, application_id, request_key),
            ).fetchone()
            if existing:
                self.require_matching_replay(existing, digest)
                return self.decision_view(existing, existing["job_version"])
            if application["revision"] != payload["expectedVersion"]:
                raise IntakeError(409, "stale_version")
            current = self.current_route(conn, org_id, application)
            run = self.current_completed_run(conn, org_id, application_id)
            if not current or not run or current["run_id"] != run_id or run["id"] != run_id:
                raise IntakeError(409, "stale_version")
            review_id = int(payload["reviewId"]) if payload.get("reviewId") is not None else None
            review = conn.execute(
                """SELECT id,decision FROM recruitment.evaluation_reviews
                   WHERE (org_id,application_id,run_id)=(%s,%s,%s) AND (%s::bigint IS NULL OR id=%s)
                   ORDER BY id DESC LIMIT 1""",
                (org_id, application_id, run_id, review_id, review_id),
            ).fetchone()
            if not review and review_id is not None:
                raise IntakeError(404, "resource_not_found")
            if payload["decision"] == "advance" and (
                current["route"] != "hr_review" or (review and review["decision"] == "reject")
            ):
                raise IntakeError(409, "manual_review_required")
            previous = self.latest_decision(conn, org_id, application_id)
            if previous and previous["decision"] in ("advance", "close"):
                raise IntakeError(409, "invalid_transition")
            if not review:
                reason = payload.get("confirmReviewReason") or "HR 评审后确认评估"
                review = conn.execute(
                    """INSERT INTO recruitment.evaluation_reviews
                       (org_id,run_id,application_id,job_id,job_version,reviewer_id,decision,reason,
                        request_key,request_fingerprint)
                       VALUES (%s,%s,%s,%s,%s,%s,'confirm',%s,%s,%s) RETURNING *""",
                    (org_id, run_id, application_id, run["job_id"], run["job_version"], reviewer,
                     reason, fingerprint({"decisionKey": request_key}), digest),
                ).fetchone()
                audit(conn, org_id, run["job_id"], reviewer, application_id, "evaluation_review",
                      reason, {"runId": str(run_id), "scores": []}, self.review_details(conn, review))
            review_id = review["id"]
            row = conn.execute(
                """INSERT INTO recruitment.application_decisions(org_id,application_id,run_id,review_id,
                   reviewer_id,request_key,decision,reason,request_fingerprint)
                   VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s) RETURNING *""",
                (org_id, application_id, run_id, review_id, reviewer, request_key, payload["decision"],
                 payload["reason"], digest),
            ).fetchone()
            self.advance_revision(conn, org_id, application_id)
            result = self.decision_view(row, run["job_version"])
            audit(conn, org_id, run["job_id"], reviewer, application_id, "application_decision", payload["reason"],
                  {"decision": previous["decision"] if previous else None}, result)
            return result

    @staticmethod
    def latest_decision(conn, org_id, application_id):
        return conn.execute(
            """SELECT decision FROM recruitment.application_decisions WHERE org_id=%s AND application_id=%s
               ORDER BY id DESC LIMIT 1""", (org_id, application_id),
        ).fetchone()

    @staticmethod
    def decision_view(row, version):
        return {"id": str(row["id"]), "runId": str(row["run_id"]), "reviewId": str(row["review_id"]),
                "reviewerId": str(row["reviewer_id"]), "jobVersion": version, "decision": row["decision"],
                "reason": row["reason"], "decidedAt": row["decided_at"].isoformat()}

    def applications(self, actor, job_id, route=None, status=None, cursor=None, limit=25):
        with self.intake.transaction(actor.org_id) as conn:
            self.intake.authorize(conn, actor, job_id=job_id)
            rows = conn.execute(
                """SELECT a.*,c.display_name,r.route,r.run_id,d.decision,
                     CASE WHEN a.withdrawn_at IS NOT NULL THEN 'withdrawn'
                          WHEN d.decision IN ('advance','close') THEN 'decided' ELSE 'active' END AS current_status
                   FROM recruitment.applications a
                   JOIN recruitment.candidates c ON (a.org_id,a.candidate_id)=(c.org_id,c.id)
                   LEFT JOIN recruitment.routing_decisions r ON (r.org_id,r.id)=(a.org_id,a.active_routing_id)
                   LEFT JOIN LATERAL (SELECT decision FROM recruitment.application_decisions
                     WHERE org_id=a.org_id AND application_id=a.id ORDER BY id DESC LIMIT 1) d ON true
                   WHERE a.org_id=%s AND a.job_id=%s AND a.id<COALESCE(%s,9223372036854775807)
                     AND (%s::text IS NULL OR r.route=%s)
                     AND (%s::text IS NULL OR
                          CASE WHEN a.withdrawn_at IS NOT NULL THEN 'withdrawn'
                               WHEN d.decision IN ('advance','close') THEN 'decided' ELSE 'active' END=%s)
                   ORDER BY a.id DESC LIMIT %s""",
                (actor.org_id, job_id, cursor, route, route, status, status, limit + 1),
            ).fetchall()
            return {"items": [self.application_view(row) for row in rows[:limit]],
                    "nextCursor": str(rows[limit - 1]["id"]) if len(rows) > limit else None}

    @staticmethod
    def application_view(row):
        return {"id": str(row["id"]), "jobId": str(row["job_id"]), "candidateId": str(row["candidate_id"]),
                "displayName": row["display_name"], "version": row["revision"], "status": row["current_status"],
                "activeRoute": row["route"], "currentRunId": str(row["run_id"]) if row["run_id"] else None,
                "decision": row["decision"]}

    def _resume_email(self, conn, row):
        if row["app_erasure"] is not None or row["cand_erasure"] is not None:
            return None
        records = conn.execute(
            """SELECT p.parsed_object_key FROM recruitment.application_resumes ar
               JOIN LATERAL (
                 SELECT parsed_object_key FROM recruitment.candidate_processing_records pr
                 WHERE (pr.org_id,pr.resume_id)=(ar.org_id,ar.resume_id) AND pr.status='complete'
                 ORDER BY pr.attempt DESC LIMIT 1
               ) p ON true
               WHERE ar.org_id=%s AND ar.application_id=%s
               ORDER BY ar.resume_id DESC LIMIT 10""", (row["org_id"], row["id"]),
        ).fetchall()
        emails = set()
        for record in records:
            key = record["parsed_object_key"]
            if not isinstance(key, str) or not PARSED_KEY.fullmatch(key):
                continue
            try:
                parsed = json.loads((self.intake.root / key).read_text(encoding="utf-8"))
                entries = parsed["fields"]["email"]
            except (OSError, ValueError, KeyError, TypeError):
                continue
            if not isinstance(entries, list):
                continue
            for entry in entries:
                value = entry.get("value") if isinstance(entry, dict) else None
                if isinstance(value, str):
                    value = value.strip()
                    if len(value) <= 254 and EMAIL.fullmatch(value):
                        emails.add(value)
        return next(iter(emails)) if len(emails) == 1 else None

    def application_details(self, actor, job_id, application_id):
        with self.intake.transaction(actor.org_id) as conn:
            self.intake.authorize(conn, actor, job_id=job_id)
            row = conn.execute(
                """SELECT a.*,c.display_name,r.route,r.run_id,d.decision,
                   a.erasure_started_at AS app_erasure,c.erasure_started_at AS cand_erasure,
                   CASE WHEN c.erasure_started_at IS NULL AND a.erasure_started_at IS NULL THEN (
                     SELECT CASE WHEN count(DISTINCT b.contact->>'email')=1 THEN min(b.contact->>'email') END
                     FROM recruitment.intake_files f
                     JOIN recruitment.intake_batches b ON (b.org_id,b.job_id,b.id)=(f.org_id,f.job_id,f.batch_id)
                     WHERE (f.org_id,f.job_id,f.application_id)=(a.org_id,a.job_id,a.id) AND b.channel='form'
                   ) END AS contact_email,
                   CASE WHEN a.withdrawn_at IS NOT NULL THEN 'withdrawn'
                        WHEN d.decision IN ('advance','close') THEN 'decided' ELSE 'active' END AS current_status
                   FROM recruitment.applications a
                   JOIN recruitment.candidates c ON (a.org_id,a.candidate_id)=(c.org_id,c.id)
                   LEFT JOIN recruitment.routing_decisions r ON (r.org_id,r.id)=(a.org_id,a.active_routing_id)
                   LEFT JOIN LATERAL (SELECT decision FROM recruitment.application_decisions
                     WHERE org_id=a.org_id AND application_id=a.id ORDER BY id DESC LIMIT 1) d ON true
                   WHERE (a.org_id,a.job_id,a.id)=(%s,%s,%s)""", (actor.org_id, job_id, application_id),
            ).fetchone()
            if not row:
                raise IntakeError(404, "resource_not_found")
            reviews = conn.execute(
                """SELECT * FROM recruitment.evaluation_reviews WHERE org_id=%s AND application_id=%s
                   ORDER BY id DESC LIMIT 25""", (actor.org_id, application_id),
            ).fetchall()
            email = row["contact_email"]
            return {**self.application_view(row),
                    "resumeEmail": self._resume_email(conn, row),
                    "contactEmail": email if email and len(email) <= 254 and EMAIL.fullmatch(email) else None,
                    "reviews": [self.review_details(conn, item) for item in reviews]}

    def withdraw(self, actor, job_id, application_id, key, payload):
        org_id = actor.org_id
        request_key, digest = self.scoped_key(actor, key), fingerprint(payload)
        with self.intake.transaction(org_id) as conn:
            application, user_id = self.authorized_application(conn, actor, application_id, lock=True)
            if application["job_id"] != job_id:
                raise IntakeError(404, "resource_not_found")
            if application["withdrawn_at"]:
                if application["withdrawal_key"] != request_key:
                    raise IntakeError(409, "invalid_transition")
                if application["withdrawal_fingerprint"] != digest:
                    raise IntakeError(409, "idempotency_conflict")
                withdrawn = application["withdrawn_at"]
            else:
                if application["revision"] != payload["expectedVersion"]:
                    raise IntakeError(409, "stale_version")
                withdrawn = conn.execute(
                    """UPDATE recruitment.applications
                       SET withdrawn_at=now(),withdrawal_key=%s,withdrawal_fingerprint=%s,revision=revision+1
                       WHERE org_id=%s AND id=%s RETURNING withdrawn_at""",
                    (request_key, digest, org_id, application_id),
                ).fetchone()["withdrawn_at"]
                audit(conn, org_id, job_id, user_id, application_id, "application_withdrawal",
                      payload["reason"], {"status": "active"},
                      {"status": "withdrawn", "withdrawnAt": withdrawn.isoformat()})
            return {"id": str(application_id), "applicationId": str(application_id), "withdrawnAt": withdrawn.isoformat()}

    def weights(self, conn, org_id, job_id, job_version, user_id, profile_version):
        rows = conn.execute(
            """SELECT id,weight::float8 FROM recruitment.job_evaluation_dimensions
               WHERE (org_id,job_id,job_version)=(%s,%s,%s) ORDER BY id""", (org_id, job_id, job_version),
        ).fetchall()
        weights = {row["id"]: row["weight"] for row in rows}
        if profile_version is None:
            return None, weights
        profile = conn.execute(
            """SELECT id FROM recruitment.hr_preference_profiles WHERE
               (org_id,job_id,job_version,user_id,version)=(%s,%s,%s,%s,%s) AND confirmed_at IS NOT NULL""",
            (org_id, job_id, job_version, user_id, profile_version),
        ).fetchone()
        if not profile:
            raise IntakeError(404, "resource_not_found")
        for row in conn.execute(
            """SELECT dimension_id,weight::float8 FROM recruitment.hr_preference_weights
               WHERE org_id=%s AND profile_id=%s""", (org_id, profile["id"]),
        ).fetchall():
            weights[row["dimension_id"]] = row["weight"]
        return profile["id"], weights

    def create_report(self, actor, job_id, key, payload):
        org_id, version = actor.org_id, payload["jobVersion"]
        request_key, digest = self.scoped_key(actor, key), fingerprint(payload)
        with self.intake.transaction(org_id) as conn:
            job = self.intake.authorize(conn, actor, job_id=job_id)
            conn.execute("SELECT pg_advisory_xact_lock(hashtextextended(%s,0))", (f"recommendation:{org_id}:{job_id}",))
            existing = conn.execute(
                """SELECT id,request_fingerprint FROM recruitment.recommendation_batches
                   WHERE (org_id,job_id,request_key)=(%s,%s,%s)""", (org_id, job_id, request_key),
            ).fetchone()
            if existing:
                self.require_matching_replay(existing, digest)
                return str(existing["id"])
            if not conn.execute(
                """SELECT 1 FROM recruitment.job_versions WHERE (org_id,job_id,version)=(%s,%s,%s)
                   AND published_at IS NOT NULL""", (org_id, job_id, version),
            ).fetchone():
                raise IntakeError(404, "resource_not_found")
            profile, weights = self.weights(conn, org_id, job_id, version, job["user_id"], payload.get("profileVersion"))
            eligible = conn.execute(
                """SELECT a.id,a.candidate_id,r.run_id,c.display_name FROM recruitment.applications a
                   JOIN recruitment.candidates c ON (c.org_id,c.id)=(a.org_id,a.candidate_id)
                   JOIN recruitment.routing_decisions r ON (r.org_id,r.id)=(a.org_id,a.active_routing_id)
                   JOIN LATERAL (SELECT id FROM recruitment.evaluation_runs WHERE org_id=a.org_id AND
                     application_id=a.id AND status='complete' ORDER BY id DESC LIMIT 1) e ON e.id=r.run_id
                   LEFT JOIN LATERAL (SELECT decision FROM recruitment.application_decisions WHERE org_id=a.org_id
                     AND application_id=a.id ORDER BY id DESC LIMIT 1) d ON true
                   WHERE a.org_id=%s AND a.job_id=%s AND r.job_version=%s AND r.route='hr_review'
                     AND (d.decision IS NULL OR d.decision='hold')
                     AND a.withdrawn_at IS NULL AND c.canonical_candidate_id IS NULL
                   ORDER BY a.id LIMIT 501 FOR SHARE OF a""", (org_id, job_id, version),
            ).fetchall()
            if len(eligible) > 500:
                raise IntakeError(422, "recommendation_batch_limit")
            reports = []
            for row in eligible:
                report = self.candidate_report(conn, org_id, row, job["user_id"], weights)
                if report is not None:
                    reports.append((row, report))
            reports.sort(key=lambda pair: (
                -pair[1]["ranking"]["coverage"],
                -(pair[1]["ranking"]["score"] if pair[1]["ranking"]["score"] is not None else -1), pair[0]["id"],
            ))
            batch = conn.execute(
                """INSERT INTO recruitment.recommendation_batches(org_id,job_id,job_version,profile_id,
                   weight_snapshot,request_key,request_fingerprint,reviewer_id)
                   VALUES (%s,%s,%s,%s,%s,%s,%s,%s) RETURNING id""",
                (org_id, job_id, version, profile, Jsonb(weights), request_key, digest, job["user_id"]),
            ).fetchone()
            for rank, (row, report) in enumerate(reports, 1):
                conn.execute(
                    """INSERT INTO recruitment.recommendation_items(org_id,batch_id,application_id,run_id,job_id,
                       job_version,rank,report) VALUES (%s,%s,%s,%s,%s,%s,%s,%s)""",
                    (org_id, batch["id"], row["id"], row["run_id"], job_id, version, rank, Jsonb(report)),
                )
            return str(batch["id"])

    @staticmethod
    def candidate_report(conn, org_id, row, reviewer, weights):
        review = conn.execute(
            """SELECT id,decision FROM recruitment.evaluation_reviews WHERE (org_id,run_id,reviewer_id)=(%s,%s,%s)
               ORDER BY id DESC LIMIT 1""", (org_id, row["run_id"], reviewer),
        ).fetchone()
        if review and review["decision"] == "reject":
            return None
        items = conn.execute(
            """SELECT s.dimension_id,d.name,s.status,s.rationale,s.strengths,s.limitations,
                      COALESCE(h.revised_score,s.score)::float8 AS score,h.reason AS hr_rationale,h.evidence_id AS hr_evidence,
                      ARRAY(SELECT l.evidence_id FROM recruitment.evaluation_dimension_evidence l
                            WHERE (l.org_id,l.score_id)=(s.org_id,s.id) ORDER BY l.evidence_id) AS evidence_ids,
                      s.primary_evidence_id
               FROM recruitment.evaluation_dimension_scores s
               JOIN recruitment.job_evaluation_dimensions d ON
                 (s.org_id,s.job_id,s.job_version,s.dimension_id)=(d.org_id,d.job_id,d.job_version,d.id)
               LEFT JOIN recruitment.evaluation_review_scores h ON
                 (s.org_id,s.id)=(h.org_id,h.score_id) AND h.review_id=%s
               WHERE (s.org_id,s.run_id)=(%s,%s) ORDER BY s.dimension_id""",
            (review["id"] if review else None, org_id, row["run_id"]),
        ).fetchall()
        report = {"candidateId": str(row["candidate_id"]), "displayName": row["display_name"],
                  "ranking": rank_scores({item["dimension_id"]: item["score"] for item in items}, weights),
                  "unknowns": [item["name"] for item in items if item["score"] is None],
                  "dimensions": [
                      {"name": item["name"], "score": item["score"], "rationale": item["hr_rationale"] or item["rationale"],
                       "strengths": item["strengths"], "limitations": item["limitations"],
                       "evidenceIds": sorted({str(value) for value in [
                           *item["evidence_ids"], item["primary_evidence_id"], item["hr_evidence"]
                       ] if value is not None}), "reviewed": item["hr_evidence"] is not None}
                      for item in items
                  ]}
        return report

    def report(self, actor, job_id, batch_id, after=0, limit=25):
        with self.intake.transaction(actor.org_id) as conn:
            self.intake.authorize(conn, actor, job_id=job_id)
            batch = conn.execute(
                """SELECT job_version,generated_at FROM recruitment.recommendation_batches
                   WHERE (org_id,job_id,id)=(%s,%s,%s)""", (actor.org_id, job_id, batch_id),
            ).fetchone()
            if not batch:
                raise IntakeError(404, "resource_not_found")
            rows = conn.execute(
                """SELECT i.*,a.withdrawn_at,r.route,r.run_id AS active_run,e.id AS latest_run,d.decision,
                          c.canonical_candidate_id
                   FROM recruitment.recommendation_items i
                   JOIN recruitment.applications a ON (i.org_id,i.application_id)=(a.org_id,a.id)
                   JOIN recruitment.candidates c ON (a.org_id,a.candidate_id)=(c.org_id,c.id)
                   LEFT JOIN recruitment.routing_decisions r ON (a.org_id,a.active_routing_id)=(r.org_id,r.id)
                   LEFT JOIN LATERAL (SELECT id FROM recruitment.evaluation_runs WHERE org_id=a.org_id
                     AND application_id=a.id AND status='complete' ORDER BY id DESC LIMIT 1) e ON true
                   LEFT JOIN LATERAL (SELECT decision FROM recruitment.application_decisions WHERE org_id=a.org_id
                     AND application_id=a.id ORDER BY id DESC LIMIT 1) d ON true
                   WHERE (i.org_id,i.job_id,i.batch_id)=(%s,%s,%s) AND i.rank>%s ORDER BY i.rank LIMIT %s""",
                (actor.org_id, job_id, batch_id, after, limit + 1),
            ).fetchall()
            return {"id": str(batch_id), "jobVersion": batch["job_version"], "generatedAt": batch["generated_at"].isoformat(),
                    "items": [{"applicationId": str(item["application_id"]), "runId": str(item["run_id"]),
                               "rank": item["rank"], "report": item["report"],
                               "eligibleNow": item["withdrawn_at"] is None and item["route"] == "hr_review"
                               and item["active_run"] == item["run_id"] == item["latest_run"]
                               and item["decision"] in (None, "hold")
                               and item["canonical_candidate_id"] is None} for item in rows[:limit]],
                    "nextCursor": str(rows[limit - 1]["rank"]) if len(rows) > limit else None}

    def audit_events(self, actor, job_id, object_id=None, before=None, limit=25):
        with self.intake.transaction(actor.org_id) as conn:
            self.intake.authorize(conn, actor, job_id=job_id)
            rows = conn.execute(
                """SELECT id,actor_user_id,object_type,object_ref,action,reason,before_values,after_values,occurred_at
                   FROM recruitment.audit_logs WHERE org_id=%s AND job_id=%s AND (%s::text IS NULL OR object_ref=%s)
                     AND id<COALESCE(%s,9223372036854775807) ORDER BY id DESC LIMIT %s""",
                (actor.org_id, job_id, object_id, object_id, before, limit + 1),
            ).fetchall()
            return {"items": [{"id": str(row["id"]), "actorId": str(row["actor_user_id"]) if row["actor_user_id"] else None,
                               "objectType": row["object_type"], "objectId": row["object_ref"], "action": row["action"],
                               "reason": row["reason"], "before": row["before_values"], "after": row["after_values"],
                               "occurredAt": row["occurred_at"].isoformat()} for row in rows[:limit]],
                    "nextCursor": str(rows[limit - 1]["id"]) if len(rows) > limit else None}
