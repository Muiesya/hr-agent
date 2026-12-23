"""AIGC POST routes with preflight JSON failures and terminal SSE errors."""

import json
from typing import Annotated, Literal
from uuid import uuid4

from fastapi import APIRouter, Depends
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse, StreamingResponse
from fastapi.routing import APIRoute
from pydantic import ConfigDict, Field, model_validator

from .api import IDEMPOTENCY_KEY, RESOURCE_ID, Input
from .ingest import IntakeError

MESSAGES = {
    "invalid_request": "请检查填写内容后重试。",
    "aigc_input_blocked": "输入内容触发合规或安全校验，请修改后重试。",
    "authentication_required": "凭证已失效，请重新连接。",
    "operation_forbidden": "当前会话安全校验未通过，请刷新页面或重新登录后重试。",
    "resource_not_found": "没有找到可访问的记录。",
    "idempotency_conflict": "此操作已使用不同的参数提交。请刷新后重试。",
    "aigc_output_blocked": "生成结果未通过内容安全审核，请调整参数后重试。",
    "evidence_unavailable": "原始证据已不可用。",
    "aigc_schema_invalid": "生成结果格式异常，请稍后重试。",
    "rate_limited": "生成请求过于频繁，请稍后再试。",
    "provider_unavailable": "AI 生成服务暂不可用，请稍后重试。",
}


class GenerationRequest(Input):
    model_config = ConfigDict(strict=True)
    stream: bool = True


class JDDraftRequest(GenerationRequest):
    jobId: RESOURCE_ID | None = None
    title: str = Field(min_length=1, max_length=160)
    department: str | None = Field(None, max_length=80)
    city: str | None = Field(None, max_length=80)
    level: Literal["intern", "junior", "mid", "senior", "lead"] = "mid"
    keywords: list[Annotated[str, Field(min_length=1, max_length=60)]] = Field(min_length=1, max_length=15)
    tone: Literal["professional", "concise", "energetic"] = "professional"
    extraNotes: str | None = Field(None, max_length=1000)


class InterviewKitRequest(GenerationRequest):
    jobVersion: int | None = Field(None, gt=0, le=2147483647)
    applicationId: RESOURCE_ID | None = None
    runId: RESOURCE_ID | None = None
    focusAreas: list[Annotated[str, Field(min_length=1, max_length=160)]] = Field(default_factory=list, max_length=6)
    questionCount: int = Field(6, ge=3, le=10)
    difficulty: Literal["junior", "standard", "hard"] = "standard"

    @model_validator(mode="after")
    def check_run(self):
        if self.runId and not self.applicationId:
            raise ValueError("run requires application")
        return self


class AssessmentReportRequest(GenerationRequest):
    runId: RESOURCE_ID | None = None
    audience: Literal["hr", "hiring_manager", "executive"] = "hiring_manager"
    includeFollowUps: bool = True


def error_body(error, trace):
    return dict(code=error.code, message=MESSAGES.get(error.code, "请求失败，请稍后重试。"), requestId=trace,
                retryable=error.code in {"aigc_output_blocked", "aigc_schema_invalid", "rate_limited", "provider_unavailable"})


def headers(trace):
    return {"X-Request-Id": trace, "Cache-Control": "no-store"}


def failure(error, trace):
    extra = headers(trace)
    if error.status == 429:
        extra["Retry-After"] = "60"
    if error.status == 401:
        extra["WWW-Authenticate"] = "Bearer"
    return JSONResponse({"error": error_body(error, trace)}, status_code=error.status, headers=extra)


class GenerationRoute(APIRoute):
    def get_route_handler(self):
        handler = super().get_route_handler()

        async def wrapped(request):
            try:
                return await handler(request)
            except RequestValidationError:
                return failure(IntakeError(400, "invalid_request"), uuid4().hex)
            except IntakeError as error:
                return failure(error, uuid4().hex)
        return wrapped


def encode(name, data):
    return f"event: {name}\ndata: {json.dumps(data, ensure_ascii=False)}\n\n"


def respond(service, identity, kind, key, body, target=None):
    trace, events = service.prepare(identity, kind, key, body, target)
    if not body.stream:
        try:
            parts = dict(events)
        except IntakeError as error:
            return failure(error, trace)
        done = parts["done"]
        return JSONResponse(dict(kind=kind, data=parts["structured"]["data"], moderation=parts["moderation"],
                                 **{k: done[k] for k in ("requestId", "provider", "fallbackUsed", "latencyMs", "usage")}),
                            headers=headers(trace))

    def stream():
        try:
            for name, data in events:
                yield encode(name, data)
        except IntakeError as error:
            yield encode("error", error_body(error, trace))
    return StreamingResponse(stream(), media_type="text/event-stream",
                             headers={**headers(trace), "X-Accel-Buffering": "no"})


def install_aigc_routes(app, service, hr_actor):
    router = APIRouter(prefix="/api/v1/organizations/{org_id}", route_class=GenerationRoute)

    @router.post("/aigc/jd-drafts")
    def draft(body: JDDraftRequest, key: IDEMPOTENCY_KEY, identity=Depends(hr_actor)):
        return respond(service, identity, "jd_draft", key, body)

    @router.post("/jobs/{job_id}/aigc/interview-kits")
    def kit(job_id: RESOURCE_ID, body: InterviewKitRequest, key: IDEMPOTENCY_KEY, identity=Depends(hr_actor)):
        return respond(service, identity, "interview_kit", key, body, job_id)

    @router.post("/applications/{application_id}/aigc/assessment-reports")
    def report(application_id: RESOURCE_ID, body: AssessmentReportRequest, key: IDEMPOTENCY_KEY, identity=Depends(hr_actor)):
        return respond(service, identity, "candidate_report", key, body, application_id)

    app.include_router(router)
