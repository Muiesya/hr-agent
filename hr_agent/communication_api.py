"""Approval, task control and signed incoming-mail endpoints."""

from typing import Annotated, Literal

from fastapi import Depends, FastAPI, Header, Request, Response
from fastapi.concurrency import run_in_threadpool
from pydantic import Field, ValidationError

from .api import IDEMPOTENCY_KEY, RESOURCE_ID, Input
from .ingest import IntakeError


class ThreadRequest(Input):
    account_id: RESOURCE_ID = Field(alias="accountId")
    standard_topics: list[Literal["interest", "salary_expectation", "start_date"]] = Field(
        alias="standardTopics", default_factory=list, max_length=3,
    )


class DraftRequest(Input):
    recipient: str = Field(min_length=3, max_length=254, pattern=r"^[^\s<>@]+@[^\s<>@]+\.[^\s<>@]+$")
    body: str = Field(min_length=1, max_length=16000)
    mode: Literal["first_contact", "standard_follow_up"]
    previous_action_id: RESOURCE_ID | None = Field(alias="previousActionId", default=None)
    verification_request_id: RESOURCE_ID | None = Field(alias="verificationRequestId", default=None)


class ApprovalRequest(Input):
    version: int = Field(ge=1, strict=True)
    decision: Literal["approved", "denied"]
    reason: str | None = Field(default=None, min_length=1, max_length=2000)


class TakeoverRequest(Input):
    expected_version: int = Field(alias="expectedVersion", ge=1, strict=True)
    reason: str = Field(min_length=1, max_length=2000)


class TransitionRequest(Input):
    expected_version: int = Field(alias="expectedVersion", ge=0, strict=True)
    command: Literal["pause", "resume", "cancel"]
    reason: str = Field(min_length=1, max_length=2000)


class IncomingMail(Input):
    org_id: RESOURCE_ID = Field(alias="orgId")
    account_key: str = Field(alias="accountKey", min_length=1, max_length=255)
    message_id: str = Field(alias="messageId", min_length=1, max_length=255)
    in_reply_to: str = Field(alias="inReplyTo", min_length=1, max_length=255)
    body: str = Field(min_length=1, max_length=32000)


def install_communication_routes(app: FastAPI, service, hr_actor):
    root = "/api/v1/organizations/{org_id}"
    threads = root + "/applications/{application_id}/threads"
    thread = root + "/threads/{thread_id}"
    task = root + "/tasks/{task_id}"

    @app.post(threads, status_code=201)
    def new_thread(org_id: RESOURCE_ID, application_id: RESOURCE_ID, body: ThreadRequest, key: IDEMPOTENCY_KEY,
                   response: Response, identity=Depends(hr_actor)):
        result = service.open_thread(identity, int(application_id), key, int(body.account_id), body.standard_topics)
        response.headers["Location"] = f"/api/v1/organizations/{org_id}/threads/{result['id']}/messages"
        return result

    @app.get(threads)
    def list_threads(application_id: RESOURCE_ID, identity=Depends(hr_actor)):
        return service.threads(identity, int(application_id))

    @app.get(thread + "/messages")
    def messages(thread_id: RESOURCE_ID, identity=Depends(hr_actor)):
        return service.messages(identity, int(thread_id))

    @app.get(thread + "/outbound-actions")
    def list_drafts(thread_id: RESOURCE_ID, identity=Depends(hr_actor)):
        return service.drafts(identity, int(thread_id))

    @app.post(thread + "/outbound-actions", status_code=201)
    def draft(org_id: RESOURCE_ID, thread_id: RESOURCE_ID, body: DraftRequest, key: IDEMPOTENCY_KEY,
              response: Response, identity=Depends(hr_actor)):
        result = service.draft(identity, int(thread_id), key, body.model_dump(by_alias=True))
        response.headers["Location"] = f"/api/v1/organizations/{org_id}/threads/{thread_id}/outbound-actions"
        return result

    @app.post(root + "/outbound-actions/{action_id}/approvals", status_code=201)
    def approve(org_id: RESOURCE_ID, action_id: RESOURCE_ID, body: ApprovalRequest, key: IDEMPOTENCY_KEY,
                response: Response, identity=Depends(hr_actor)):
        result = service.approve(identity, int(action_id), key, body.model_dump(by_alias=True))
        if result["taskId"]:
            response.headers["Location"] = f"/api/v1/organizations/{org_id}/tasks/{result['taskId']}"
        return result

    @app.post(thread + "/takeovers", status_code=201)
    def takeover(org_id: RESOURCE_ID, thread_id: RESOURCE_ID, body: TakeoverRequest, key: IDEMPOTENCY_KEY,
                 response: Response, identity=Depends(hr_actor)):
        result = service.takeover(identity, int(thread_id), key, body.model_dump(by_alias=True))
        response.headers["Location"] = f"/api/v1/organizations/{org_id}/threads/{thread_id}/messages"
        return result

    @app.get(task)
    def task_status(task_id: RESOURCE_ID, identity=Depends(hr_actor)):
        return service.task(identity, int(task_id))

    @app.post(task + "/transitions")
    def task_transition(task_id: RESOURCE_ID, body: TransitionRequest, key: IDEMPOTENCY_KEY,
                        identity=Depends(hr_actor)):
        return service.transition(identity, int(task_id), key, body.model_dump(by_alias=True))

    @app.post("/api/v1/webhooks/mail/{provider}", status_code=202)
    async def webhook(provider: str, request: Request,
                      timestamp: Annotated[str | None, Header(alias="X-HR-Timestamp")] = None,
                      signature: Annotated[str | None, Header(alias="X-HR-Signature")] = None):
        data = bytearray()
        async for chunk in request.stream():
            if len(data) + len(chunk) > 262144:
                raise IntakeError(413, "file_too_large")
            data.extend(chunk)
        service.validate_webhook(timestamp, signature, bytes(data))
        try:
            incoming = IncomingMail.model_validate_json(data)
        except ValidationError as error:
            raise IntakeError(400, "invalid_request") from error
        await run_in_threadpool(service.receive, provider, incoming.model_dump(by_alias=True))
        return {"accepted": True}
