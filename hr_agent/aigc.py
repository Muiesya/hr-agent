"""Read-only recruitment context, grounded generation and process-local replay."""

import json
import os
from concurrent.futures import Future
from datetime import datetime, timezone
from threading import Lock
from time import monotonic
from typing import Annotated, Literal
from uuid import uuid4

from pydantic import ConfigDict, Field, model_validator

from .aigc_provider import AIGCProvider, LocalFallbackAIGCProvider, build_aigc_provider
from .aigc_safety import ModerationReport, Preview, UnsafeOutput, blocked
from .api import RESOURCE_ID, Input
from .ingest import IntakeError, fingerprint
from .jobs import JobService
from .jobs_api import Dimension, Requirement, SalaryRange

Text = Annotated[str, Field(min_length=1, max_length=16000)]


class Result(Input):
    model_config = ConfigDict(strict=True)


class Salary(SalaryRange):
    currency: Literal["CNY"]
    unit: Literal["month"]


class JDDraftResult(Result):
    title: str = Field(min_length=1, max_length=160)
    jd: Text
    summary: Text
    responsibilities: list[Text] = Field(min_length=1)
    requirements: list[Requirement] = Field(max_length=100)
    dimensions: list[Dimension] = Field(min_length=1, max_length=6)
    salaryHint: Salary | None
    highlights: list[Text]

    @model_validator(mode="after")
    def weights(self):
        if abs(sum(d.weight for d in self.dimensions) - 1) > 1e-4:
            raise ValueError("weights")
        return self


class Rubric(Result):
    strong: Text
    acceptable: Text
    weak: Text


class Question(Result):
    id: str = Field(pattern=r"^Q[1-9]\d*$")
    category: Literal["hard_requirement", "technical_depth", "project_verification", "risk_probe", "collaboration"]
    question: Text
    intent: Text
    followUps: list[Text]
    scoringRubric: Rubric
    evidenceIds: list[RESOURCE_ID]


class InterviewKitResult(Result):
    jobTitle: Text
    jobVersion: int = Field(gt=0)
    applicationId: RESOURCE_ID | None
    durationMinutes: int = Field(gt=0)
    interviewGoal: Text
    questions: list[Question] = Field(min_length=3, max_length=10)


class Point(Result):
    point: Text
    evidenceIds: list[RESOURCE_ID]
    quotes: list[Text]


class Risk(Point):
    severity: Literal["low", "medium", "high"]


class Coverage(Result):
    citedEvidenceIds: list[RESOURCE_ID]
    availableEvidenceCount: int = Field(ge=0)
    ungroundedFilteredCount: int = Field(ge=0)


class CandidateReportResult(Result):
    applicationId: RESOURCE_ID
    runId: RESOURCE_ID
    headline: Text
    recommendation: Literal["advance", "review", "hold", "reject"]
    overallSummary: Text
    strengths: list[Point]
    risks: list[Risk]
    followUpQuestions: list[Text]
    evidenceCoverage: Coverage


SCHEMAS = {"jd_draft": JDDraftResult, "interview_kit": InterviewKitResult, "candidate_report": CandidateReportResult}


def validate(raw, payload, repair):
    schema = SCHEMAS[payload["kind"]]
    result = schema.model_validate_json(raw, strict=True)
    allowed = payload["evidence"]
    if isinstance(result, JDDraftResult):
        return result
    if result.applicationId != payload["applicationId"]:
        raise ValueError("application")
    if isinstance(result, InterviewKitResult):
        items = result.questions
        if (result.jobVersion != payload["job"]["version"] or len(items) != payload["request"]["questionCount"]
                or len({q.id for q in items}) != len(items)):
            raise ValueError("questions")
    else:
        if result.runId != payload["runId"]:
            raise ValueError("run")
        items = result.strengths + result.risks
        if not payload["request"]["includeFollowUps"]:
            result.followUpQuestions = []
    cited = {}
    filtered = 0
    for item in items:
        valid = [key for key in item.evidenceIds if key in allowed]
        filtered += len(item.evidenceIds) - len(valid)
        item.evidenceIds = valid
        cited.update(dict.fromkeys(valid))
        if isinstance(item, Point):
            item.quotes = [q for q in item.quotes if any(q in allowed[k] for k in valid)]
    if isinstance(result, CandidateReportResult):
        filtered += sum(k not in allowed for k in result.evidenceCoverage.citedEvidenceIds)
        result.evidenceCoverage = Coverage(citedEvidenceIds=list(cited), availableEvidenceCount=len(allowed),
                                           ungroundedFilteredCount=filtered)
    if filtered and not repair:
        raise ValueError("evidence")
    return result


def clean_tree(value, report, key=None):
    if isinstance(value, dict):
        return {k: clean_tree(v, report, k) for k, v in value.items()}
    if isinstance(value, list):
        return [clean_tree(v, report, key) for v in value]
    if isinstance(value, str) and key not in {"id", "runId", "applicationId", "jobId", "evidenceIds", "citedEvidenceIds"}:
        return report.clean(value)
    return value


def load_run(conn, org, application, run_id, required):
    run = conn.execute(
        """SELECT id,input_snapshot,job_version FROM recruitment.evaluation_runs
           WHERE org_id=%s AND application_id=%s AND status='complete' AND (%s::bigint IS NULL OR id=%s)
           ORDER BY id DESC LIMIT 1""", (org, application, run_id, run_id)).fetchone()
    if not run:
        if run_id or required:
            raise IntakeError(404, "resource_not_found")
        return None, {}
    ids = [row["id"] for row in run["input_snapshot"].get("evidence", [])]
    rows = conn.execute(
        """SELECT id,excerpt FROM recruitment.evidence_items WHERE org_id=%s AND application_id=%s
           AND id=ANY(%s) AND NOT (locator ? 'erased') ORDER BY id""", (org, application, ids)).fetchall()
    evidence = {str(row["id"]): row["excerpt"] for row in rows if row["excerpt"]}
    if not evidence and required:
        raise IntakeError(410, "evidence_unavailable")
    return run, evidence


def replay(completed):
    try:
        yield from completed.result(timeout=180)
    except TimeoutError:
        raise IntakeError(503, "provider_unavailable") from None


class AIGCService:
    def __init__(self, intake, *, evaluation=None, jobs=None, provider: AIGCProvider | None = None):
        self.intake, self.jobs = intake, jobs or JobService
        self.provider = provider or build_aigc_provider(getattr(evaluation, "model", None))
        self.limit = int(os.getenv("HR_AGENT_AIGC_RATE_LIMIT_PER_MIN", "20"))
        self.lock = Lock()
        self.cache = {}
        self.calls = {}

    def context(self, actor, kind, args, target):
        org = actor.org_id
        report = kind == "candidate_report"
        application = target if report else args.get("applicationId")
        job_id = target if kind == "interview_kit" else args.get("jobId")
        job, evidence, run = {}, {}, None
        with self.intake.transaction(org) as conn:
            if kind == "jd_draft":
                # Bearer-only deployments may have jobs_runtime without session_runtime.
                member = conn.execute(
                    """SELECT has_function_privilege('recruitment.active_org_member(text,bigint,text)',
                       'EXECUTE') AS enabled""").fetchone()
                if member["enabled"]:
                    if not conn.execute("SELECT recruitment.active_org_member(%s,%s,'hr') AS id",
                                        (actor.subject, org)).fetchone()["id"]:
                        raise IntakeError(404, "resource_not_found")
                else:
                    self.jobs.creator(conn, actor)
            if application:
                row = conn.execute(
                    """SELECT a.job_id, coalesce(a.erasure_started_at,c.erasure_started_at) AS erasure_started_at
                       FROM recruitment.applications a JOIN recruitment.candidates c
                         ON (a.org_id,a.candidate_id)=(c.org_id,c.id)
                       WHERE a.org_id=%s AND a.id=%s""", (org, application)).fetchone()
                if not row or job_id and int(job_id) != row["job_id"]:
                    raise IntakeError(404, "resource_not_found")
                job_id = row["job_id"]
            if job_id:
                job_id = int(job_id)
                self.intake.authorize(conn, actor, job_id=job_id)
            if application:
                if row["erasure_started_at"]:
                    raise IntakeError(410, "evidence_unavailable")
                run, evidence = load_run(conn, org, application, args.get("runId"), report)
            if job_id:
                versions = self.jobs.read_summary(conn, org, job_id)
                requested = run["job_version"] if report else args.get("jobVersion")
                version = requested or versions["currentVersion"] or versions["latestVersion"]
                job = self.jobs.version(conn, org, job_id, version)
        return dict(kind=kind, request=args, job=job, applicationId=application,
                    runId=str(run["id"]) if run else None, evidence=evidence)

    def prepare(self, actor, kind, key, body, target=None):
        args = body.model_dump()
        scope = actor.org_id, actor.subject
        slot = (*scope, kind, key)
        digest = fingerprint([target, args])
        if any(blocked(v, input_layer=True) for value in args.values()
               for v in (value if isinstance(value, list) else [value]) if isinstance(v, str)):
            raise IntakeError(400, "aigc_input_blocked")
        payload = self.context(actor, kind, args, target)
        moderation = ModerationReport()
        try:
            payload = clean_tree(payload, moderation)
        except UnsafeOutput:
            raise IntakeError(400, "aigc_input_blocked") from None
        payload["schema"] = SCHEMAS[kind].model_json_schema()
        with self.lock:
            now = monotonic()
            self.cache = {k: v for k, v in self.cache.items() if v[0] > now}
            if slot in self.cache:
                _, previous, request_id, completed = self.cache[slot]
                if digest != previous:
                    raise IntakeError(409, "idempotency_conflict")
                return request_id, replay(completed)
            self.calls = {k: times for k, times in self.calls.items() if times[-1] > now - 60}
            times = [t for t in self.calls.get(scope, []) if t > now - 60]
            if len(times) >= self.limit:
                raise IntakeError(429, "rate_limited")
            self.calls[scope] = times + [now]
            request_id = uuid4().hex
            completed = Future()
            self.cache[slot] = (now + 600, digest, request_id, completed)

        def stream():
            saved = []
            try:
                for event in self.generate(payload, moderation, request_id):
                    saved.append(event)
                    if event[0] == "done":
                        completed.set_result(saved)
                    yield event
            except IntakeError as error:
                completed.set_exception(IntakeError(error.status, error.code))
                raise
            finally:
                if not completed.done():
                    completed.set_exception(IntakeError(503, "provider_unavailable"))
                with self.lock:
                    if completed.exception() and slot in self.cache and self.cache[slot][3] is completed:
                        self.cache.pop(slot)
        return request_id, stream()

    def generate(self, payload, moderation, request_id):
        start = monotonic()
        provider = self.provider
        kind = payload["kind"]
        yield "meta", dict(requestId=request_id, kind=kind, provider=provider.name, modelVersion=provider.version,
                           fallbackUsed=provider.name == LocalFallbackAIGCProvider.name,
                           startedAt=datetime.now(timezone.utc).isoformat().replace("+00:00", "Z"))
        preview = {"jd_draft": "summary", "interview_kit": "interviewGoal", "candidate_report": "overallSummary"}[kind]
        seq = 0
        for repair in (False, True):
            payload["repair"] = repair
            for attempt in range(3):
                raw = ""
                decoder = Preview(preview) if not seq else None
                try:
                    for chunk in provider.stream(payload):
                        raw += chunk
                        if decoder and (part := decoder.feed(chunk)):
                            seq += 1
                            if seq == 1:
                                ttft = int((monotonic() - start) * 1000)
                            yield "delta", dict(seq=seq, section="summary", text=part)
                    break
                except UnsafeOutput:
                    raise IntakeError(409, "aigc_output_blocked") from None
                except Exception:
                    if attempt == 0:
                        continue
                    if attempt == 1 and getattr(provider, "fallback", False):
                        provider = LocalFallbackAIGCProvider()
                        continue
                    raise IntakeError(503, "provider_unavailable") from None
            try:
                result = validate(raw, payload, repair)
                data = clean_tree(result.model_dump(by_alias=True), moderation)
                SCHEMAS[kind].model_validate(data, strict=True)
                break
            except UnsafeOutput:
                raise IntakeError(409, "aigc_output_blocked") from None
            except ValueError:
                if repair:
                    raise IntakeError(422, "aigc_schema_invalid") from None
        if not seq:
            ttft = int((monotonic() - start) * 1000)
            yield "delta", dict(seq=1, section="summary", text=data[preview])
        yield "structured", dict(schemaVersion="aigc-v1", data=data)
        yield "moderation", moderation.dump()
        # Approximate counts for providers that omit token usage from their stream.
        prompt = len(json.dumps(payload, ensure_ascii=False)) // 3
        completion = len(raw) // 3
        yield "done", dict(requestId=request_id, status="completed", provider=provider.name,
                           fallbackUsed=provider.name == LocalFallbackAIGCProvider.name, ttftMs=ttft,
                           latencyMs=int((monotonic() - start) * 1000),
                           usage=dict(promptTokens=prompt, completionTokens=completion, totalTokens=prompt+completion))
