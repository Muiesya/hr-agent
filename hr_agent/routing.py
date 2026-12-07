"""Deterministic routing of completed candidate evaluations."""

from dataclasses import dataclass

from psycopg.types.json import Jsonb

from .ingest import IntakeError, fingerprint

VERSION = "candidate-route-v1"


@dataclass(frozen=True)
class Route:
    route: str
    reason: str
    evidence_ids: tuple[int, ...]
    missing: tuple[tuple[int, str], ...]


def decide_route(requirements, scores):
    relevant = [item for item in requirements if item["kind"] == "required" or item.get("key_evidence")]
    missing = tuple((item["id"], item["description"]) for item in relevant if item["result"] == "unknown")
    score_exists = any(item["status"] == "scored" for item in scores)
    if not score_exists and not relevant:
        missing = ((0, "与此岗位相关的项目经历和个人贡献"),)
    evidence = tuple(sorted({citation for item in [*requirements, *scores] for citation in item["evidence_ids"]}))
    if any(item["result"] == "conflict" for item in requirements) or any(item["status"] == "conflict" for item in scores):
        return Route("manual_review", "unresolved_evidence_conflict", evidence, missing)
    if any(item["kind"] == "required" and item["result"] == "unmet" for item in requirements):
        return Route("manual_review", "required_condition_unmet", evidence, missing)
    if missing:
        return Route("needs_info", "key_evidence_missing", evidence, missing)
    if scores and not score_exists:
        return Route("needs_info", "score_evidence_missing", evidence, ((0, "与此岗位相关的项目经历和个人贡献"),))
    return Route("hr_review", "key_evidence_sufficient", evidence, ())


class RoutingService:
    def __init__(self, intake):
        self.intake = intake

    def load_signals(self, conn, run):
        requirement_scope = (run["id"], run["org_id"], run["job_id"], run["job_version"])
        requirements = conn.execute(
            """SELECT req.id,req.kind,req.key_evidence,req.description,COALESCE(a.result,'unknown') AS result,
               ARRAY(SELECT links.evidence_id FROM recruitment.requirement_evidence links
                     WHERE (links.org_id,links.run_id,links.requirement_id)=(a.org_id,a.run_id,a.requirement_id)) ||
               array_remove(ARRAY[a.primary_evidence_id],NULL) AS evidence_ids
               FROM recruitment.job_requirements req
               LEFT JOIN recruitment.application_requirement_assessments a ON
                 (a.org_id,a.job_id,a.job_version,a.requirement_id)=(req.org_id,req.job_id,req.job_version,req.id)
                 AND a.run_id=%s
               WHERE (req.org_id,req.job_id,req.job_version)=(%s,%s,%s) ORDER BY req.id""", requirement_scope,
        ).fetchall()
        scores = conn.execute(
            """SELECT COALESCE(s.status,'unknown') AS status,
                 ARRAY(SELECT links.evidence_id FROM recruitment.evaluation_dimension_evidence links
                       WHERE (links.org_id,links.score_id)=(s.org_id,s.id)) ||
                 array_remove(ARRAY[s.primary_evidence_id],NULL) AS evidence_ids
               FROM recruitment.job_evaluation_dimensions d
               LEFT JOIN recruitment.evaluation_dimension_scores s ON
                 (s.org_id,s.job_id,s.job_version,s.dimension_id)=(d.org_id,d.job_id,d.job_version,d.id)
                 AND s.run_id=%s
               WHERE (d.org_id,d.job_id,d.job_version)=(%s,%s,%s) ORDER BY d.id""", requirement_scope,
        ).fetchall()
        return decide_route(requirements, scores)

    @staticmethod
    def candidate_state(conn, org_id, application_id):
        return conn.execute(
            """SELECT job_id,revision,active_routing_id,withdrawn_at FROM recruitment.applications
               WHERE org_id=%s AND id=%s FOR UPDATE""", (org_id, application_id),
        ).fetchone()

    @staticmethod
    def latest_complete(conn, org_id, application_id):
        return conn.execute(
            """SELECT max(id) AS id FROM recruitment.evaluation_runs
               WHERE org_id=%s AND application_id=%s AND status='complete'""", (org_id, application_id),
        ).fetchone()["id"]

    def route_run(self, org_id, run_id):
        with self.intake.transaction(org_id) as conn:
            run = conn.execute(
                """SELECT org_id,id,application_id,job_id,job_version FROM recruitment.evaluation_runs
                   WHERE org_id=%s AND id=%s AND status='complete'""", (org_id, run_id),
            ).fetchone()
            if not run:
                return None
            application_id = run["application_id"]
            state = self.candidate_state(conn, org_id, application_id)
            if not state or state["withdrawn_at"]:
                return None
            key = f"agent:{run_id}"
            existing = self.record_by_key(conn, org_id, application_id, key)
            if existing:
                return self.present(conn, existing)
            if self.latest_complete(conn, org_id, application_id) != run_id:
                return None
            decision = self.load_signals(conn, run)
            return self.append(conn, run, decision, key)

    def override(self, actor, application_id, key, input_data):
        with self.intake.transaction(actor.org_id) as conn:
            state = self.candidate_state(conn, actor.org_id, application_id)
            if not state:
                raise IntakeError(404, "resource_not_found")
            job = self.intake.authorize(conn, actor, job_id=state["job_id"])
            record_key = "review:" + fingerprint({"actor": actor.subject, "key": key})
            digest = fingerprint(input_data)
            existing = self.record_by_key(conn, actor.org_id, application_id, record_key)
            if existing:
                if existing["request_fingerprint"] != digest:
                    raise IntakeError(409, "idempotency_conflict")
                return self.present(conn, existing)
            if state["withdrawn_at"]:
                raise IntakeError(409, "invalid_transition")
            before = int(input_data["previousDecisionId"])
            run_id = int(input_data["runId"])
            if (state["revision"], state["active_routing_id"]) != (input_data["expectedVersion"], before):
                raise IntakeError(409, "stale_version")
            if self.latest_complete(conn, actor.org_id, application_id) != run_id:
                raise IntakeError(409, "stale_version")
            previous = conn.execute(
                """SELECT run_id FROM recruitment.routing_decisions WHERE org_id=%s AND id=%s""",
                (actor.org_id, before),
            ).fetchone()
            if previous["run_id"] != run_id:
                raise IntakeError(409, "stale_version")
            run = conn.execute(
                "SELECT org_id,id,application_id,job_id,job_version FROM recruitment.evaluation_runs WHERE org_id=%s AND id=%s",
                (actor.org_id, run_id),
            ).fetchone()
            computed = self.load_signals(conn, run)
            requested = input_data["route"]
            if computed.route == "manual_review" and requested != "manual_review":
                raise IntakeError(409, "manual_review_required")
            if requested == "hr_review" and computed.route != "hr_review":
                raise IntakeError(409, "key_evidence_missing")
            if requested == "needs_info" and not computed.missing:
                raise IntakeError(409, "no_missing_evidence")
            decision = Route(requested, input_data["reason"], computed.evidence_ids, computed.missing)
            return self.append(conn, run, decision, record_key, reviewer=job["user_id"], previous=before, digest=digest)

    def append(self, conn, run, decision, request_key, *, reviewer=None, previous=None, digest=None):
        org_id, application_id = run["org_id"], run["application_id"]
        question_ids = self.questions(conn, run, decision.missing if decision.route == "needs_info" else ())
        details = {"missing": [{"requirementId": str(item_id) if item_id else None, "description": text}
                               for item_id, text in decision.missing],
                   "nextAction": {"hr_review": "review_recommendation", "needs_info": "prepare_questions",
                                  "manual_review": "manual_review"}[decision.route],
                   "questionIds": [str(item) for item in question_ids]}
        row = conn.execute(
            """INSERT INTO recruitment.routing_decisions
               (org_id,run_id,application_id,job_id,job_version,route,rule_version,reason,
                reviewer_id,supersedes_id,request_key,request_fingerprint,details)
               VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s) RETURNING *""",
            (org_id, run["id"], application_id, run["job_id"], run["job_version"], decision.route,
             VERSION, decision.reason, reviewer, previous, request_key, digest, Jsonb(details)),
        ).fetchone()
        for evidence_id in decision.evidence_ids:
            conn.execute(
                """INSERT INTO recruitment.routing_evidence(org_id,routing_id,application_id,evidence_id)
                   VALUES (%s,%s,%s,%s)""", (org_id, row["id"], application_id, evidence_id),
            )
        conn.execute(
            """UPDATE recruitment.applications SET active_routing_id=%s,revision=revision+1
               WHERE org_id=%s AND id=%s""", (row["id"], org_id, application_id),
        )
        return self.present(conn, row)

    @staticmethod
    def questions(conn, run, missing):
        org_id, application_id = run["org_id"], run["application_id"]
        keys = []
        for requirement_id, description in missing:
            key = f"route:{run['job_version']}:{requirement_id}"
            keys.append(key)
            conn.execute(
                """INSERT INTO recruitment.verification_requests(org_id,application_id,question_key,question)
                   VALUES (%s,%s,%s,%s) ON CONFLICT (org_id,application_id,question_key) DO NOTHING""",
                (org_id, application_id, key, f"请补充能验证这项要求的具体经历或证据：{description}"),
            )
        conn.execute(
            """UPDATE recruitment.verification_requests SET status='cancelled' WHERE org_id=%s
               AND application_id=%s AND question_key LIKE 'route:%%' AND status='pending' AND NOT(question_key=ANY(%s))""",
            (org_id, application_id, keys),
        )
        return [row["id"] for row in conn.execute(
            """SELECT id FROM recruitment.verification_requests WHERE org_id=%s AND application_id=%s
               AND question_key=ANY(%s) AND status='pending' ORDER BY id""", (org_id, application_id, keys),
        ).fetchall()]

    @staticmethod
    def record_by_key(conn, org_id, application_id, key):
        return conn.execute(
            """SELECT * FROM recruitment.routing_decisions WHERE (org_id,application_id,request_key)=(%s,%s,%s)""",
            (org_id, application_id, key),
        ).fetchone()

    @staticmethod
    def present(conn, row):
        evidence = conn.execute(
            """SELECT evidence_id FROM recruitment.routing_evidence WHERE org_id=%s AND routing_id=%s ORDER BY evidence_id""",
            (row["org_id"], row["id"]),
        ).fetchall()
        return {"id": str(row["id"]), "runId": str(row["run_id"]), "jobVersion": row["job_version"],
                "route": row["route"], "ruleVersion": row["rule_version"], "reason": row["reason"],
                "reviewerId": str(row["reviewer_id"]) if row["reviewer_id"] else None,
                "supersedesId": str(row["supersedes_id"]) if row["supersedes_id"] else None,
                "createdAt": row["created_at"].isoformat(), **row["details"],
                "evidenceIds": [str(link["evidence_id"]) for link in evidence]}

    def history(self, actor, application_id, before=None, limit=25):
        with self.intake.transaction(actor.org_id) as conn:
            state = self.candidate_state(conn, actor.org_id, application_id)
            if not state:
                raise IntakeError(404, "resource_not_found")
            self.intake.authorize(conn, actor, job_id=state["job_id"])
            rows = conn.execute(
                """SELECT * FROM recruitment.routing_decisions WHERE org_id=%s AND application_id=%s
                   AND id<COALESCE(%s,9223372036854775807) ORDER BY id DESC LIMIT %s""",
                (actor.org_id, application_id, before, limit + 1),
            ).fetchall()
            current = conn.execute(
                "SELECT * FROM recruitment.routing_decisions WHERE org_id=%s AND id=%s",
                (actor.org_id, state["active_routing_id"]),
            ).fetchone() if state["active_routing_id"] and not state["withdrawn_at"] else None
            return {"version": state["revision"], "current": self.present(conn, current) if current else None,
                    "items": [self.present(conn, row) for row in rows[:limit]],
                    "nextCursor": str(rows[limit - 1]["id"]) if len(rows) > limit else None}

    def queued(self, org_id):
        with self.intake.transaction(org_id) as conn:
            rows = conn.execute(
                """SELECT latest.id FROM recruitment.applications a
                   JOIN LATERAL (SELECT id FROM recruitment.evaluation_runs e WHERE e.org_id=a.org_id
                     AND e.application_id=a.id AND e.status='complete' ORDER BY id DESC LIMIT 1) latest ON true
                   WHERE a.org_id=%s AND a.withdrawn_at IS NULL AND NOT EXISTS (
                     SELECT 1 FROM recruitment.routing_decisions r WHERE r.org_id=a.org_id AND r.run_id=latest.id
                       AND r.reviewer_id IS NULL) ORDER BY latest.id LIMIT 25""", (org_id,),
            ).fetchall()
            return [row["id"] for row in rows]
