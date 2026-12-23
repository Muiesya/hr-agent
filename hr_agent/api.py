"""FastAPI entry points for the intake slice."""

from contextlib import asynccontextmanager
from typing import Annotated, Literal
from uuid import uuid4

from fastapi import Depends, FastAPI, Header, Query, Request, Response
from fastapi.concurrency import run_in_threadpool
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse
from pydantic import BaseModel, ConfigDict, Field
from starlette.datastructures import Headers, MutableHeaders
from starlette.middleware.gzip import GZipMiddleware

from .ingest import IntakeError
from .resume import MAX_BYTES
from .sessions import COOKIE

RESOURCE_ID = Annotated[str, Field(pattern=r"^[1-9][0-9]{0,17}$")]
IDEMPOTENCY_KEY = Annotated[str, Header(alias="Idempotency-Key", min_length=1, max_length=128, pattern=r"^[!-~]+$")]


class Input(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)


class Login(Input):
    org_id: RESOURCE_ID = Field(alias="orgId")
    token: str = Field(min_length=1, max_length=4096)


class FileDeclaration(Input):
    filename: str = Field(min_length=1, max_length=255, pattern=r"^[^/\\\x00-\x1f]+$")
    media_type: str = Field(alias="mediaType", min_length=1, max_length=100)
    size_bytes: int = Field(alias="sizeBytes", ge=1, le=MAX_BYTES, strict=True)


class UploadDeclaration(Input):
    files: list[FileDeclaration] = Field(min_length=1, max_length=25)


class UploadedFile(Input):
    file_id: RESOURCE_ID = Field(alias="fileId")
    content_digest: str = Field(alias="contentDigest", pattern=r"^[0-9a-f]{64}$")


class ImportManifest(Input):
    upload_session_id: RESOURCE_ID = Field(alias="uploadSessionId")
    files: list[UploadedFile] = Field(min_length=1, max_length=25)


class CandidateContact(Input):
    email: str = Field(min_length=3, max_length=254, pattern=r"^[^\s<>@]+@[^\s<>@]+\.[^\s<>@]+$")


class PublicSubmission(ImportManifest):
    contact: CandidateContact
    privacy_notice_version: str = Field(alias="privacyNoticeVersion", min_length=1, max_length=80)


class MergeReview(Input):
    source_candidate_id: RESOURCE_ID = Field(alias="sourceCandidateId")
    target_candidate_id: RESOURCE_ID = Field(alias="targetCandidateId")
    decision: Literal["merged", "rejected"]
    reason: str = Field(min_length=1, max_length=2000)


def request_error(code, http_status):
    headers = {"WWW-Authenticate": "Bearer"} if http_status == 401 else None
    return JSONResponse(
        {"error": {"code": code, "message": code.replace("_", " "),
                   "requestId": uuid4().hex, "retryable": False}},
        status_code=http_status, headers=headers,
    )


class RangeAwareGZipMiddleware(GZipMiddleware):
    async def __call__(self, scope, receive, send):
        # FileResponse calculates byte ranges for the original representation.
        if scope["type"] != "http" or "range" in Headers(scope=scope):
            await self.app(scope, receive, send)
            return

        async def select_compression(scope, receive, send_compressed):
            send_response = send_compressed

            async def send_message(message):
                nonlocal send_response
                if message["type"] == "http.response.start":
                    headers = Headers(raw=message["headers"])
                    media_type = headers.get("content-type", "").partition(";")[0].strip().lower()
                    disposition = headers.get("content-disposition", "").partition(";")[0].strip().lower()
                    if (
                        message["status"] == 206
                        or disposition == "attachment"
                        or media_type in {"application/pdf", "application/zip", "text/event-stream"}
                        or media_type.startswith(("application/vnd.openxmlformats-officedocument.", "image/"))
                    ):
                        send_response = send
                await send_response(message)

            await self.app(scope, receive, send_message)

        async def send_deduplicated_vary(message):
            if message["type"] == "http.response.start":
                headers = MutableHeaders(scope=message)
                vary = headers.get("vary")
                if vary:
                    # Static files may already vary on Accept-Encoding before Starlette adds it.
                    headers["Vary"] = ", ".join(dict.fromkeys(token.strip() for token in vary.split(",")))
            await send(message)

        gzip = GZipMiddleware(select_compression, self.minimum_size, self.compresslevel)
        await gzip(scope, receive, send_deduplicated_vary)


def create_app(service, tokens, evaluation=None, routing=None, hr_review=None, communications=None, jobs=None, *, erasure=None, admin=None,
               auto_pipeline=None, sessions=None, aigc=None):
    @asynccontextmanager
    async def lifespan(app):
        auto_pipeline.start()
        try:
            yield
        finally:
            auto_pipeline.stop()

    app = FastAPI(title="HR Agent Intake", lifespan=lifespan if auto_pipeline is not None else None)
    app.add_middleware(RangeAwareGZipMiddleware, minimum_size=1024, compresslevel=5)
    hr_scope = "/api/v1/organizations/{org_id}/jobs/{job_id}"
    public_scope = "/api/v1/public/jobs/{public_job_key}"

    @app.exception_handler(IntakeError)
    async def intake_error(_request, error):
        return request_error(error.code, error.status)

    @app.exception_handler(RequestValidationError)
    async def validation_error(_request, _error):
        return request_error("invalid_request", 400)

    if sessions is not None:
        @app.post("/api/v1/auth/session", status_code=201)
        def login(body: Login, request: Request, response: Response):
            response.headers["Cache-Control"] = "no-store"
            return sessions.login(request, response, int(body.org_id), body.token)

        @app.get("/api/v1/auth/session")
        def current_session(request: Request, response: Response):
            response.headers["Cache-Control"] = "no-store"
            return sessions.read(request)

        @app.post("/api/v1/auth/logout", status_code=204)
        def logout(request: Request, response: Response):
            sessions.read(request, logout=True)
            response.delete_cookie(COOKIE, path="/", secure=sessions.secure, httponly=True, samesite="lax")

    def bearer(request: Request):
        authorization = request.headers.get("authorization")
        prefix, _, token = (authorization or "").partition(" ")
        if prefix.lower() == "bearer":
            try:
                return tokens.verify(token)
            except ValueError:
                pass
        raise IntakeError(401, "authentication_required")

    def actor(request: Request):
        if "authorization" in request.headers or sessions is None:
            return bearer(request)
        return sessions.read(request, business=True)

    def hr_actor(org_id: RESOURCE_ID, identity=Depends(actor)):
        if identity.kind != "hr" or identity.org_id != int(org_id):
            raise IntakeError(404, "resource_not_found")
        return identity

    def admin_actor(org_id: RESOURCE_ID, identity=Depends(actor)):
        if identity.kind != "admin" or identity.org_id != int(org_id):
            raise IntakeError(404, "resource_not_found")
        return identity

    def erasure_actor(org_id: RESOURCE_ID, identity=Depends(actor)):
        if identity.kind not in ("admin", "hr") or identity.org_id != int(org_id):
            raise IntakeError(404, "resource_not_found")
        return identity

    @app.post(hr_scope + "/upload-sessions", status_code=201)
    def declare_hr(job_id: RESOURCE_ID, body: UploadDeclaration, key: IDEMPOTENCY_KEY, response: Response,
                   identity=Depends(hr_actor)):
        result = service.declare(identity, key, body.model_dump(by_alias=True)["files"], job_id=int(job_id))
        response.headers["Location"] = result["uploads"][0]["uploadUrl"]
        return result

    @app.post(public_scope + "/upload-sessions", status_code=201)
    def declare_public(public_job_key: str, body: UploadDeclaration, key: IDEMPOTENCY_KEY,
                       response: Response, identity=Depends(bearer)):
        result = service.declare(identity, key, body.model_dump(by_alias=True)["files"], public_key=public_job_key)
        response.headers["Location"] = result["uploads"][0]["uploadUrl"]
        return result

    @app.put("/api/v1/intake/uploads/{file_id}", status_code=204)
    async def accept_bytes(file_id: RESOURCE_ID, request: Request, identity=Depends(actor)):
        payload = bytearray()
        async for chunk in request.stream():
            if len(payload) + len(chunk) > MAX_BYTES:
                raise IntakeError(413, "file_too_large")
            payload.extend(chunk)
        await run_in_threadpool(service.upload, identity, int(file_id), request.headers.get("content-type"), payload)
        return Response(status_code=204)

    @app.post(hr_scope + "/imports", status_code=202)
    def submit_hr(org_id: RESOURCE_ID, job_id: RESOURCE_ID, body: ImportManifest,
                  key: IDEMPOTENCY_KEY, response: Response, identity=Depends(hr_actor)):
        batch_id = service.submit(identity, key, body.model_dump(by_alias=True), job_id=int(job_id))
        if auto_pipeline is not None:
            auto_pipeline.enqueue(identity.org_id, batch_id)
        status_url = f"/api/v1/organizations/{org_id}/jobs/{job_id}/imports/{batch_id}"
        response.headers["Location"] = status_url
        return {"id": str(batch_id), "status": "processing", "statusUrl": status_url}

    @app.get(hr_scope + "/imports/{batch_id}")
    def status_hr(job_id: RESOURCE_ID, batch_id: RESOURCE_ID, identity=Depends(hr_actor)):
        return service.status(identity, int(batch_id), int(job_id))

    @app.get(hr_scope + "/imports/{batch_id}/pipeline-status")
    def pipeline_status(job_id: RESOURCE_ID, batch_id: RESOURCE_ID, identity=Depends(hr_actor)):
        return service.pipeline_status(identity, int(job_id), int(batch_id))

    @app.get(hr_scope + "/candidates/{candidate_id}")
    def candidate_card(job_id: RESOURCE_ID, candidate_id: RESOURCE_ID, identity=Depends(hr_actor)):
        return service.candidate_card(identity, int(job_id), int(candidate_id))

    @app.post(public_scope + "/applications", status_code=202)
    def submit_public(public_job_key: str, body: PublicSubmission, key: IDEMPOTENCY_KEY, response: Response,
                      identity=Depends(bearer)):
        if jobs is not None and body.privacy_notice_version != jobs.privacy_version:
            raise IntakeError(409, "stale_privacy_notice")
        batch_id = service.submit(identity, key, body.model_dump(by_alias=True), public_key=public_job_key)
        if auto_pipeline is not None:
            auto_pipeline.enqueue(identity.org_id, batch_id)
        status_url = f"/api/v1/public/submissions/{batch_id}"
        response.headers["Location"] = status_url
        status_token = tokens.issue(
            kind="receipt", subject=identity.subject, org_id=identity.org_id, job_id=identity.job_id,
            receipt_id=batch_id, ttl=24 * 60 * 60,
        )
        return {"id": str(batch_id), "status": "processing", "statusUrl": status_url, "statusToken": status_token}

    @app.get("/api/v1/public/submissions/{receipt_id}")
    def status_public(receipt_id: RESOURCE_ID, identity=Depends(bearer)):
        if identity.kind != "receipt":
            raise IntakeError(404, "resource_not_found")
        return service.status(identity, int(receipt_id))

    @app.get(hr_scope + "/duplicate-candidates")
    def duplicate_candidates(job_id: RESOURCE_ID, cursor: RESOURCE_ID | None = None,
                             limit: Annotated[int, Query(ge=1, le=100)] = 25, identity=Depends(hr_actor)):
        return service.duplicate_candidates(identity, int(job_id), int(cursor or 0), limit)

    @app.post(hr_scope + "/candidate-merge-reviews", status_code=201)
    def review_merge(org_id: RESOURCE_ID, job_id: RESOURCE_ID, body: MergeReview, key: IDEMPOTENCY_KEY,
                     response: Response, identity=Depends(hr_actor)):
        result = service.review_merge(identity, int(job_id), key, body.model_dump(by_alias=True))
        response.headers["Location"] = (
            f"/api/v1/organizations/{org_id}/jobs/{job_id}/candidate-merge-reviews/{result['id']}"
        )
        return result

    if aigc is None and service is not None and jobs is not None:
        from .aigc import AIGCService

        aigc = AIGCService(service, evaluation=evaluation, jobs=jobs)
    if aigc is not None:
        from .aigc_api import install_aigc_routes

        install_aigc_routes(app, aigc, hr_actor)
    if evaluation is not None:
        from .evaluation_api import install_evaluation_routes

        install_evaluation_routes(app, evaluation, hr_actor, auto_pipeline)
    if routing is not None:
        from .routing_api import install_routing_routes

        install_routing_routes(app, routing, hr_actor)
    if hr_review is not None:
        from .hr_api import install_hr_routes

        install_hr_routes(app, hr_review, hr_actor)

    if erasure is not None:
        from .hr_api import install_erasure_routes

        install_erasure_routes(app, erasure, erasure_actor)
    if admin is not None:
        from .admin_api import install_admin_routes

        install_admin_routes(app, admin, admin_actor)
    if communications is not None:
        from .communication_api import install_communication_routes

        install_communication_routes(app, communications, hr_actor)
    if jobs is not None:
        from .jobs_api import install_job_routes
        from .web_views import install_web

        install_job_routes(app, jobs, hr_actor, bearer)
        install_web(app)
    return app
