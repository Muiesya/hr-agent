"""Evidence catalog, immutable evaluation snapshots and guarded score publication."""

import json
import re
import uuid
from dataclasses import asdict
from time import monotonic

from psycopg.types.json import Jsonb

from .evaluation_rules import Evidence, EvaluationError, ModelResult, determine_hard, validate_model
from .ingest import IntakeError, fingerprint
from .model_gateway import (
    INSTRUCTIONS, MAX_RESPONSE_BYTES, MODEL_TIMEOUT_SECONDS, PROMPT_VERSION, REPAIR_HINT, hard_rule_version,
)

MODEL_FIELDS = ("education", "work", "projects", "skills")
MAX_EVIDENCE = 100
PARSED_KEY = re.compile(r"[0-9a-f-]{36}\.parsed\.json")
ORIGINAL_KEY = re.compile(r"[0-9a-f-]{36}\.original")


class EvaluationService:
    def __init__(self, intake, model):
        self.intake = intake
        self.model = model

    def application(self, conn, actor, application_id, *, lock=False):
        row = conn.execute(
            """SELECT job_id,revision,withdrawn_at,erasure_started_at FROM recruitment.applications WHERE org_id=%s AND id=%s"""
            + (" FOR UPDATE" if lock else ""), (actor.org_id, application_id),
        ).fetchone()
        if not row:
            raise IntakeError(404, "resource_not_found")
        self.intake.authorize(conn, actor, job_id=row["job_id"])
        return row

    def add_evidence(self, conn, org_id, application_id, field, excerpt, locator, *, source_id, source):
        if not excerpt.strip() or len(excerpt) > 8000:
            return None
        row = conn.execute(
            """INSERT INTO recruitment.evidence_items(org_id,application_id,resume_id,response_id,locator,excerpt)
               VALUES (%s,%s,%s,%s,%s,%s) RETURNING id""",
            (org_id, application_id, source_id if source == "resume" else None,
             source_id if source == "response" else None, Jsonb(locator), excerpt),
        ).fetchone()
        return asdict(Evidence(row["id"], field, excerpt, source))

    def snapshot_evidence(self, conn, org_id, application_id):
        result = []
        reviews = conn.execute(
            """SELECT id,excerpt FROM recruitment.evidence_items
               WHERE org_id=%s AND application_id=%s AND reviewer_id IS NOT NULL ORDER BY id DESC LIMIT %s""",
            (org_id, application_id, MAX_EVIDENCE),
        ).fetchall()
        responses = conn.execute(
            """SELECT answer.id, answer.response, answer.round, question.question_key
               FROM recruitment.verification_responses answer
               JOIN recruitment.verification_requests question
                 ON (question.org_id,question.id)=(answer.org_id,answer.request_id)
               WHERE answer.org_id=%s AND answer.application_id=%s ORDER BY answer.id DESC LIMIT %s""",
            (org_id, application_id, MAX_EVIDENCE - len(reviews)),
        ).fetchall()
        for answer in responses:
            evidence = self.add_evidence(
                conn, org_id, application_id, "response", answer["response"],
                {"questionId": answer["question_key"], "responseRound": answer["round"]},
                source_id=answer["id"], source="response",
            )
            if evidence:
                result.append(evidence)
        result.extend(asdict(Evidence(row["id"], "verified", row["excerpt"], "review")) for row in reviews)
        documents = conn.execute(
            """SELECT ar.resume_id,p.parsed_object_key,p.parser_version
               FROM recruitment.application_resumes ar
               JOIN LATERAL (
                 SELECT parsed_object_key,parser_version FROM recruitment.candidate_processing_records pr
                 WHERE (pr.org_id,pr.resume_id)=(ar.org_id,ar.resume_id) AND pr.status='complete'
                 ORDER BY pr.attempt DESC LIMIT 1
               ) p ON true
               WHERE ar.org_id=%s AND ar.application_id=%s ORDER BY ar.resume_id DESC LIMIT 10""",
            (org_id, application_id),
        ).fetchall()
        for document in documents:
            if len(result) == MAX_EVIDENCE:
                break
            object_key = document["parsed_object_key"]
            if not PARSED_KEY.fullmatch(object_key):
                raise IntakeError(409, "evidence_unavailable")
            try:
                parsed = json.loads((self.intake.root / object_key).read_bytes())
            except (OSError, ValueError) as error:
                raise IntakeError(409, "evidence_unavailable") from error
            for field in MODEL_FIELDS:
                for source in parsed["fields"][field]:
                    if len(result) == MAX_EVIDENCE:
                        break
                    item = self.add_evidence(
                        conn, org_id, application_id, field, source["value"],
                        {**source["location"], "parserVersion": document["parser_version"]},
                        source_id=document["resume_id"], source="resume",
                    )
                    if item:
                        result.append(item)
        return result

    def create(self, actor, application_id, version, expected_revision, key):
        run_key = fingerprint({"key": key, "actor": actor.subject})
        with self.intake.transaction(actor.org_id) as conn:
            application = self.application(conn, actor, application_id, lock=True)
            return {"runId": str(self.persist_run(
                conn, actor.org_id, application_id, application, version, expected_revision, run_key,
            ))}

    def create_from_task(self, org_id, application_id, version, task_id):
        with self.intake.transaction(org_id) as conn:
            application = conn.execute(
                """SELECT a.job_id,a.revision,a.withdrawn_at FROM recruitment.applications a
                   JOIN recruitment.jobs j ON (j.org_id,j.id)=(a.org_id,a.job_id)
                   WHERE a.org_id=%s AND a.id=%s AND j.status='open' FOR UPDATE OF a""", (org_id, application_id),
            ).fetchone()
            if not application:
                raise IntakeError(409, "invalid_transition")
            return self.persist_run(conn, org_id, application_id, application, version, None, f"screen:{task_id}")

    def persist_run(self, conn, org_id, application_id, application, version, expected_revision, run_key):
        existing = conn.execute(
            """SELECT id,job_version,input_snapshot FROM recruitment.evaluation_runs
               WHERE org_id=%s AND application_id=%s AND run_key=%s""", (org_id, application_id, run_key),
        ).fetchone()
        if existing:
            same_revision = expected_revision is None or existing["input_snapshot"].get("revision") == expected_revision
            if existing["job_version"] != version or not same_revision:
                raise IntakeError(409, "idempotency_conflict")
            return existing["id"]
        if application["withdrawn_at"]:
            raise IntakeError(409, "invalid_transition")
        if expected_revision is not None and application["revision"] != expected_revision:
            raise IntakeError(409, "stale_version")
        scope = (org_id, application["job_id"], version)
        published = conn.execute(
            """SELECT title,jd FROM recruitment.job_versions
               WHERE (org_id,job_id,version)=(%s,%s,%s) AND published_at IS NOT NULL""", scope,
        ).fetchone()
        if not published:
            raise IntakeError(404, "resource_not_found")
        requirements = conn.execute(
            """SELECT id,kind,description,key_evidence,rule_config FROM recruitment.job_requirements
               WHERE (org_id,job_id,job_version)=(%s,%s,%s) ORDER BY id""", scope,
        ).fetchall()
        dimensions = conn.execute(
            """SELECT id,name,rubric,weight::float8 AS weight FROM recruitment.job_evaluation_dimensions
               WHERE (org_id,job_id,job_version)=(%s,%s,%s) ORDER BY id""", scope,
        ).fetchall()
        if len(requirements) > 100 or len(dimensions) > 100:
            raise IntakeError(422, "evaluation_config_limit")
        captured = self.snapshot_evidence(conn, org_id, application_id)
        snapshot = {
            "revision": application["revision"], "job": published, "modelVersion": self.model.version,
            "promptVersion": PROMPT_VERSION,
            "ruleVersion": hard_rule_version(rule["rule_config"] for rule in requirements),
            "requirements": requirements, "dimensions": dimensions, "evidence": captured,
        }
        return conn.execute(
            """INSERT INTO recruitment.evaluation_runs
               (org_id,application_id,job_id,job_version,run_key,evaluator_version,input_snapshot)
               VALUES (%s,%s,%s,%s,%s,%s,%s) RETURNING id""",
            (org_id, application_id, application["job_id"], version, run_key, self.model.version, Jsonb(snapshot)),
        ).fetchone()["id"]

    def claim(self, org_id, run_id, lease):
        with self.intake.transaction(org_id) as conn:
            application = conn.execute(
                """SELECT a.withdrawn_at FROM recruitment.evaluation_runs r
                   JOIN recruitment.applications a ON (a.org_id,a.id)=(r.org_id,r.application_id)
                   WHERE r.org_id=%s AND r.id=%s FOR UPDATE OF a""", (org_id, run_id),
            ).fetchone()
            if not application or application["withdrawn_at"]:
                return None
            conn.execute(
                """UPDATE recruitment.evaluation_runs SET status='failed', finished_at=now(),
                   error_code='provider_unavailable', worker_lease=NULL,leased_until=NULL
                   WHERE org_id=%s AND id=%s AND status='pending' AND attempts=3
                     AND (leased_until IS NULL OR leased_until <= now())""", (org_id, run_id),
            )
            return conn.execute(
                """UPDATE recruitment.evaluation_runs SET worker_lease=%s, leased_until=now()+interval '90 seconds',
                   attempts=attempts+1 WHERE org_id=%s AND id=%s AND status='pending' AND attempts<3
                   AND (retry_after IS NULL OR retry_after <= now())
                   AND (leased_until IS NULL OR leased_until <= now()) RETURNING *""",
                (lease, org_id, run_id),
            ).fetchone()

    def model_input(self, snapshot, evidence):
        return {
            "instructions": INSTRUCTIONS, "promptVersion": snapshot["promptVersion"],
            "modelVersion": snapshot["modelVersion"], "job": snapshot["job"],
            "requirements": [row for row in snapshot["requirements"] if row["kind"] != "required"],
            "dimensions": snapshot["dimensions"], "evidence": list(evidence.values()),
            "responseSchema": ModelResult.model_json_schema(),
        }

    def process(self, org_id, run_id):
        lease = uuid.uuid4()
        run = self.claim(org_id, run_id, lease)
        if not run:
            return
        snapshot = run["input_snapshot"]
        evidence = {item["id"]: Evidence(**item) for item in snapshot["evidence"]}
        raw_key = run["output_object_key"]
        try:
            hard_results = {
                row["id"]: determine_hard(row, evidence.values())
                for row in snapshot["requirements"] if row["kind"] == "required"
            }
            payload = self.model_input(snapshot, {key: asdict(item) for key, item in evidence.items()})
            if evidence and (payload["requirements"] or payload["dimensions"]):
                if snapshot["modelVersion"] != self.model.version or snapshot["promptVersion"] != PROMPT_VERSION:
                    raise EvaluationError("evaluator_version_changed")
                deadline = monotonic() + MODEL_TIMEOUT_SECONDS
                raw = self.model.evaluate(payload)
                raw_key = self.save_model_output(run, lease, raw, f"{lease}.evaluation.json")
                validation = ([row["id"] for row in payload["requirements"]],
                              [row["id"] for row in payload["dimensions"]], evidence)
                try:
                    model = validate_model(raw, *validation)
                except EvaluationError as error:
                    if (error.code != "invalid_model_output" or run["output_object_key"] or monotonic() >= deadline
                            or not self.reserve_repair(run, lease, raw_key)):
                        raise
                    remaining = deadline - monotonic()
                    if remaining <= 0:
                        raise
                    repair = getattr(self.model, "repair", None)
                    if repair is None:
                        instructions = f"{payload['instructions']}\n{REPAIR_HINT}"
                        raw = self.model.evaluate({**payload, "instructions": instructions})
                    else:
                        raw = repair(payload, error.code, timeout=remaining)
                    raw_key = self.save_model_output(run, lease, raw, f"{lease}.repair.evaluation.json")
                    model = validate_model(raw, *validation)
            else:
                model = ModelResult(requirements=[], dimensions=[])
            self.finish(run, lease, hard_results, model, raw_key)
        except EvaluationError as error:
            self.fail(run, lease, error.code, raw_key)

    def save_model_output(self, run, lease, raw, key):
        try:
            serialized = json.dumps(raw, ensure_ascii=False, separators=(",", ":")).encode()
        except (ValueError, TypeError, RecursionError):
            raise EvaluationError("invalid_model_output") from None
        if len(serialized) > MAX_RESPONSE_BYTES:
            raise EvaluationError("invalid_model_output")
        with self.intake.transaction(run["org_id"]) as conn:
            boundary = conn.execute(
                """SELECT a.erasure_started_at,r.worker_lease FROM recruitment.applications a
                   JOIN recruitment.evaluation_runs r ON (r.org_id,r.application_id)=(a.org_id,a.id)
                   WHERE (r.org_id,r.id)=(%s,%s) FOR UPDATE OF a""", (run["org_id"], run["id"]),
            ).fetchone()
            if not boundary or boundary["erasure_started_at"] or boundary["worker_lease"] != lease:
                raise EvaluationError("data_erased" if boundary and boundary["erasure_started_at"] else "stale_version")
            self.intake.write_object(self.intake.root / key, serialized)
        return key

    def reserve_repair(self, run, lease, raw_key):
        # A pending run with an output key has already reserved its repair, even after worker recovery.
        with self.intake.transaction(run["org_id"]) as conn:
            return conn.execute(
                """UPDATE recruitment.evaluation_runs SET output_object_key=%s
                   WHERE org_id=%s AND id=%s AND worker_lease=%s AND leased_until > now()
                     AND output_object_key IS NULL AND NOT EXISTS (
                       SELECT FROM recruitment.applications a WHERE (a.org_id,a.id)=(evaluation_runs.org_id,evaluation_runs.application_id)
                         AND a.erasure_started_at IS NOT NULL) RETURNING id""",
                (raw_key, run["org_id"], run["id"], lease),
            ).fetchone() is not None

    def finish(self, run, lease, hard, model, raw_key):
        org_id = run["org_id"]
        with self.intake.transaction(org_id) as conn:
            application = conn.execute(
                "SELECT withdrawn_at FROM recruitment.applications WHERE org_id=%s AND id=%s FOR UPDATE",
                (org_id, run["application_id"]),
            ).fetchone()
            claimed = conn.execute(
                """SELECT id FROM recruitment.evaluation_runs
                   WHERE org_id=%s AND id=%s AND worker_lease=%s FOR UPDATE""",
                (org_id, run["id"], lease),
            ).fetchone()
            if not claimed:
                return
            if not application or application["withdrawn_at"]:
                self.mark_result(conn, run, "failed", "application_withdrawn", raw_key)
                return
            assessments = {item.id: item for item in model.requirements}
            scores = {item.id: item for item in model.dimensions}
            scope = (org_id, run["id"], run["application_id"], run["job_id"], run["job_version"])
            for row in run["input_snapshot"]["requirements"]:
                item = assessments.get(row["id"])
                if row["id"] in hard:
                    result = hard[row["id"]]
                elif item and item.result != "unknown":
                    result = {"result": item.result, "reason": item.rationale, "citations": [
                        {"id": link.id, "relationship": "context"} for link in item.citations
                    ]}
                else:
                    result = {"result": "unknown", "reason": "insufficient_evidence", "citations": []}
                self.save_assessment(conn, scope, row["id"], result)
            for row in run["input_snapshot"]["dimensions"]:
                self.save_score(conn, scope, row["id"], scores.get(row["id"]))
            self.mark_result(conn, run, "complete", None, raw_key)

    def save_assessment(self, conn, scope, requirement_id, result):
        primary = result["citations"][0]["id"] if result["citations"] else None
        conn.execute(
            """INSERT INTO recruitment.application_requirement_assessments(org_id,run_id,application_id,
               job_id,job_version,requirement_id,result,reason,primary_evidence_id)
               VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s)""",
            (*scope, requirement_id, result["result"], result["reason"], primary),
        )
        for citation in result["citations"]:
            conn.execute(
                """INSERT INTO recruitment.requirement_evidence
                   (org_id,run_id,requirement_id,application_id,evidence_id,relationship) VALUES (%s,%s,%s,%s,%s,%s)""",
                (scope[0], scope[1], requirement_id, scope[2], citation["id"], citation["relationship"]),
            )

    def save_score(self, conn, scope, dimension_id, item):
        if item and item.status == "unknown":
            item = None
        citations = [citation.id for citation in item.citations] if item else []
        score = conn.execute(
            """INSERT INTO recruitment.evaluation_dimension_scores(org_id,run_id,application_id,job_id,
               job_version,dimension_id,status,score,rationale,strengths,limitations,primary_evidence_id)
               VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s) RETURNING id""",
            (*scope, dimension_id, item.status if item else "unknown", item.score if item else None,
             item.rationale if item else "insufficient_evidence", item.strengths if item else None,
             item.limitations if item else None, citations[0] if citations else None),
        ).fetchone()
        for citation in citations:
            conn.execute(
                """INSERT INTO recruitment.evaluation_dimension_evidence
                   (org_id,score_id,run_id,application_id,evidence_id) VALUES (%s,%s,%s,%s,%s)""",
                (scope[0], score["id"], scope[1], scope[2], citation),
            )

    def fail(self, run, lease, code, raw_key):
        with self.intake.transaction(run["org_id"]) as conn:
            still_claimed = conn.execute(
                """SELECT id FROM recruitment.evaluation_runs WHERE org_id=%s AND id=%s AND worker_lease=%s FOR UPDATE""",
                (run["org_id"], run["id"], lease),
            ).fetchone()
            if still_claimed:
                status = "pending" if code == "provider_unavailable" and run["attempts"] < 3 else "failed"
                self.mark_result(conn, run, status, code, raw_key)

    @staticmethod
    def mark_result(conn, run, status, code, raw_key):
        conn.execute(
            """UPDATE recruitment.evaluation_runs SET status=%s,error_code=%s,output_object_key=%s,
               worker_lease=NULL, leased_until=NULL, finished_at=CASE WHEN %s='pending' THEN NULL ELSE now() END,
               retry_after=CASE WHEN %s='pending' THEN now()+make_interval(secs => 20 * attempts) ELSE NULL END
               WHERE org_id=%s AND id=%s""", (status, code, raw_key, status, status, run["org_id"], run["id"]),
        )

    def queued(self, org_id):
        with self.intake.transaction(org_id) as conn:
            return [row["id"] for row in conn.execute(
                """SELECT id FROM recruitment.evaluation_runs WHERE org_id=%s AND status='pending'
                   AND (retry_after IS NULL OR retry_after <= now())
                   AND (leased_until IS NULL OR leased_until <= now()) ORDER BY id LIMIT 25""", (org_id,),
            ).fetchall()]

    def list(self, actor, application_id, before=None, limit=25):
        with self.intake.transaction(actor.org_id) as conn:
            self.application(conn, actor, application_id)
            rows = conn.execute(
                """SELECT id,job_version,status,evaluator_version,error_code FROM recruitment.evaluation_runs
                   WHERE org_id=%s AND application_id=%s AND id < COALESCE(%s,9223372036854775807)
                   ORDER BY id DESC LIMIT %s""", (actor.org_id, application_id, before, limit + 1),
            ).fetchall()
            return {"items": [self.run_summary(row) for row in rows[:limit]],
                    "nextCursor": str(rows[limit - 1]["id"]) if len(rows) > limit else None}

    @staticmethod
    def run_summary(row):
        return {"runId": str(row["id"]), "jobVersion": row["job_version"], "status": row["status"],
                "evaluatorVersion": row["evaluator_version"], "errorCode": row["error_code"]}

    def get(self, actor, application_id, run_id):
        with self.intake.transaction(actor.org_id) as conn:
            self.application(conn, actor, application_id)
            args = (actor.org_id, run_id)
            run = conn.execute(
                "SELECT * FROM recruitment.evaluation_runs WHERE org_id=%s AND id=%s AND application_id=%s",
                (*args, application_id),
            ).fetchone()
            if not run:
                raise IntakeError(404, "resource_not_found")
            requirements = conn.execute(
                """SELECT a.requirement_id,a.result,a.reason,q.description,q.kind,
                   ARRAY(SELECT e.evidence_id FROM recruitment.requirement_evidence e
                         WHERE (e.org_id,e.run_id,e.requirement_id)=(a.org_id,a.run_id,a.requirement_id)
                         ORDER BY e.evidence_id) AS citations
                   FROM recruitment.application_requirement_assessments a JOIN recruitment.job_requirements q
                   ON (a.org_id,a.job_id,a.job_version,a.requirement_id)=(q.org_id,q.job_id,q.job_version,q.id)
                   WHERE (a.org_id,a.run_id)=(%s,%s) ORDER BY a.requirement_id""", args,
            ).fetchall()
            scores = conn.execute(
                """SELECT a.id AS score_id,a.dimension_id,d.name,d.rubric,a.status,a.score::float8 AS score,
                   a.rationale,a.strengths,a.limitations,
                   ARRAY(SELECT e.evidence_id FROM recruitment.evaluation_dimension_evidence e
                         WHERE (e.org_id,e.score_id)=(a.org_id,a.id) ORDER BY e.evidence_id) AS citations
                   FROM recruitment.evaluation_dimension_scores a JOIN recruitment.job_evaluation_dimensions d
                   ON (a.org_id,a.job_id,a.job_version,a.dimension_id)=(d.org_id,d.job_id,d.job_version,d.id)
                   WHERE (a.org_id,a.run_id)=(%s,%s) ORDER BY a.dimension_id""", args,
            ).fetchall()
            return {**self.run_summary(run),
                    "requirements": [{"id": str(row["requirement_id"]), "result": row["result"],
                                      "description": row["description"], "kind": row["kind"],
                                      "reason": row["reason"], "evidenceIds": list(map(str, row["citations"]))}
                                     for row in requirements],
                    "dimensions": [{"id": str(row["dimension_id"]), "scoreId": str(row["score_id"]),
                                    "name": row["name"], "rubric": row["rubric"], "status": row["status"],
                                    "score": row["score"], "rationale": row["rationale"], "strengths": row["strengths"],
                                    "limitations": row["limitations"], "evidenceIds": list(map(str, row["citations"]))}
                                   for row in scores]}

    def evidence(self, actor, application_id, evidence_id):
        with self.intake.transaction(actor.org_id) as conn:
            application = self.application(conn, actor, application_id)
            row = conn.execute(
                """SELECT e.excerpt,e.locator,e.resume_id,e.response_id,r.version,r.object_key,f.media_type
                   FROM recruitment.evidence_items e
                   LEFT JOIN recruitment.resumes r ON (r.org_id,r.id)=(e.org_id,e.resume_id)
                   LEFT JOIN LATERAL (
                     SELECT media_type FROM recruitment.intake_files
                     WHERE org_id=e.org_id AND resume_id=e.resume_id ORDER BY id LIMIT 1
                   ) f ON true
                   WHERE (e.org_id,e.application_id,e.id)=(%s,%s,%s)""",
                (actor.org_id, application_id, evidence_id),
            ).fetchone()
            if not row:
                raise IntakeError(404, "resource_not_found")
            if application["erasure_started_at"] or row["locator"].get("erased"):
                raise IntakeError(410, "evidence_unavailable")
            source_type, confidence = ("resume", "source_text") if row["resume_id"] else (
                ("response", "candidate_statement") if row["response_id"] else ("review", "hr_verified")
            )
            return {"id": str(evidence_id), "sourceType": source_type, "confidence": confidence,
                    "sourceVersion": row["version"] or row["locator"].get("responseRound"),
                    "locator": row["locator"], "excerpt": row["excerpt"],
                    "questionId": row["locator"].get("questionId"), "responseRound": row["locator"].get("responseRound"),
                    "objectKey": row["object_key"], "mediaType": row["media_type"]}

    def evidence_file(self, actor, application_id, evidence_id):
        evidence = self.evidence(actor, application_id, evidence_id)
        key = evidence["objectKey"]
        if not key or not ORIGINAL_KEY.fullmatch(key):
            raise IntakeError(410, "evidence_unavailable")
        path = self.intake.root / key
        if not path.is_file():
            raise IntakeError(410, "evidence_unavailable")
        return path, evidence["mediaType"]
