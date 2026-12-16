"""Authorized HR workbench routes."""

from typing import Annotated, Literal

from fastapi import Depends, Query, Response
from pydantic import Field

from .api import IDEMPOTENCY_KEY, RESOURCE_ID, Input

Route = Literal["hr_review", "needs_info", "manual_review"]
ApplicationStatus = Literal["active", "withdrawn", "decided"]


class ScoreRevision(Input):
    score_id: RESOURCE_ID = Field(alias="scoreId")
    revised_score: float = Field(alias="revisedScore", ge=0, le=100, strict=True, allow_inf_nan=False)
    evidence_id: RESOURCE_ID = Field(alias="evidenceId")
    reason: str = Field(min_length=1, max_length=2000)


class ReviewRequest(Input):
    run_id: RESOURCE_ID = Field(alias="runId")
    decision: Literal["confirm", "revise", "reject"]
    reason: str = Field(min_length=1, max_length=2000)
    score_revisions: list[ScoreRevision] = Field(alias="scoreRevisions", default_factory=list, max_length=100)


class DecisionRequest(Input):
    run_id: RESOURCE_ID = Field(alias="runId")
    review_id: RESOURCE_ID | None = Field(alias="reviewId", default=None)
    confirm_review_reason: str | None = Field(alias="confirmReviewReason", default=None, min_length=1, max_length=2000)
    expected_version: int = Field(alias="expectedVersion", ge=1, strict=True)
    decision: Literal["advance", "hold", "close"]
    reason: str = Field(min_length=1, max_length=2000)


class RecommendationRequest(Input):
    job_version: int = Field(alias="jobVersion", ge=1, strict=True)
    profile_version: int | None = Field(alias="profileVersion", default=None, ge=1, strict=True)


class WithdrawalRequest(Input):
    expected_version: int = Field(alias="expectedVersion", ge=1, strict=True)
    reason: str = Field(min_length=1, max_length=2000)


class VerificationResolution(Input):
    status: Literal["declined", "expired"]
    reason: str = Field(min_length=1, max_length=2000)


class ManualEvidence(Input):
    excerpt: str = Field(min_length=1, max_length=8000)
    source: Literal["phone_screen", "reference_check", "manual_verification"]
    note: str = Field(min_length=1, max_length=2000)


class ErasureRequest(Input):
    reason: str = Field(min_length=1, max_length=2000)


def install_erasure_routes(app, service, erasure_actor):
    job = "/api/v1/organizations/{org_id}/jobs/{job_id}"

    @app.post(job + "/candidates/{candidate_id}/erasure-requests", status_code=201)
    def create_erasure(org_id: RESOURCE_ID, job_id: RESOURCE_ID, candidate_id: RESOURCE_ID,
                       body: ErasureRequest, key: IDEMPOTENCY_KEY, response: Response, identity=Depends(erasure_actor)):
        result = service.create_request(identity, int(job_id), int(candidate_id), key, body.reason)
        response.headers["Location"] = f"/api/v1/organizations/{org_id}/jobs/{job_id}/erasure-requests/{result['id']}"
        return result

    @app.get(job + "/erasure-requests/{request_id}")
    def get_erasure(job_id: RESOURCE_ID, request_id: RESOURCE_ID, identity=Depends(erasure_actor)):
        return service.get_request(identity, int(job_id), int(request_id))


def install_hr_routes(app, service, hr_actor):
    scope = "/api/v1/organizations/{org_id}"
    job = scope + "/jobs/{job_id}"
    application = scope + "/applications/{application_id}"
    verification = application + "/verification-requests"

    @app.get(job + "/applications")
    def application_list(job_id: RESOURCE_ID, route: Route | None = None, status: ApplicationStatus | None = None,
                         cursor: RESOURCE_ID | None = None, limit: Annotated[int, Query(ge=1, le=100)] = 25,
                         identity=Depends(hr_actor)):
        return service.applications(identity, int(job_id), route, status, int(cursor) if cursor else None, limit)

    @app.get(job + "/applications/{application_id}")
    def application_details(job_id: RESOURCE_ID, application_id: RESOURCE_ID, identity=Depends(hr_actor)):
        return service.application_details(identity, int(job_id), int(application_id))

    @app.post(job + "/applications/{application_id}/withdrawals", status_code=201)
    def withdrawal(org_id: RESOURCE_ID, job_id: RESOURCE_ID, application_id: RESOURCE_ID,
                   body: WithdrawalRequest, key: IDEMPOTENCY_KEY, response: Response, identity=Depends(hr_actor)):
        result = service.withdraw(identity, int(job_id), int(application_id), key, body.model_dump(by_alias=True))
        response.headers["Location"] = f"/api/v1/organizations/{org_id}/jobs/{job_id}/applications/{application_id}"
        return result

    @app.get(verification)
    def verification_requests(application_id: RESOURCE_ID, cursor: RESOURCE_ID | None = None,
                              limit: Annotated[int, Query(ge=1, le=100)] = 25, identity=Depends(hr_actor)):
        return service.verification_requests(identity, int(application_id), int(cursor) if cursor else None, limit)

    @app.post(verification + "/{request_id}/status")
    def verification_status(application_id: RESOURCE_ID, request_id: RESOURCE_ID, body: VerificationResolution,
                            key: IDEMPOTENCY_KEY, identity=Depends(hr_actor)):
        return service.resolve_verification(identity, int(application_id), int(request_id), key, body.model_dump())

    @app.post(application + "/evidence", status_code=201)
    def manual_evidence(org_id: RESOURCE_ID, application_id: RESOURCE_ID, body: ManualEvidence,
                        key: IDEMPOTENCY_KEY, response: Response, identity=Depends(hr_actor)):
        result = service.record_manual_evidence(identity, int(application_id), key, body.model_dump())
        response.headers["Location"] = f"/api/v1/organizations/{org_id}/applications/{application_id}/evidence/{result['id']}"
        return result

    @app.post(application + "/reviews", status_code=201)
    def review(org_id: RESOURCE_ID, application_id: RESOURCE_ID, body: ReviewRequest,
               key: IDEMPOTENCY_KEY, response: Response, identity=Depends(hr_actor)):
        result = service.create_review(identity, int(application_id), key, body.model_dump(by_alias=True))
        response.headers["Location"] = f"/api/v1/organizations/{org_id}/applications/{application_id}/reviews"
        return result

    @app.post(application + "/decisions", status_code=201)
    def decision(org_id: RESOURCE_ID, application_id: RESOURCE_ID, body: DecisionRequest,
                 key: IDEMPOTENCY_KEY, response: Response, identity=Depends(hr_actor)):
        result = service.create_decision(
            identity, int(application_id), key, body.model_dump(by_alias=True, exclude_none=True),
        )
        response.headers["Location"] = f"/api/v1/organizations/{org_id}/applications/{application_id}/decisions"
        return result

    @app.post(job + "/recommendations", status_code=201)
    def recommendations(org_id: RESOURCE_ID, job_id: RESOURCE_ID, body: RecommendationRequest,
                        key: IDEMPOTENCY_KEY, response: Response, identity=Depends(hr_actor)):
        batch_id = service.create_report(identity, int(job_id), key, body.model_dump(by_alias=True))
        status_url = f"/api/v1/organizations/{org_id}/jobs/{job_id}/recommendations/{batch_id}"
        response.headers["Location"] = status_url
        return {"id": batch_id, "statusUrl": status_url}

    @app.get(job + "/recommendations/{batch_id}")
    def report(job_id: RESOURCE_ID, batch_id: RESOURCE_ID, cursor: RESOURCE_ID | None = None,
               limit: Annotated[int, Query(ge=1, le=100)] = 25, identity=Depends(hr_actor)):
        return service.report(identity, int(job_id), int(batch_id), int(cursor) if cursor else 0, limit)

    @app.get(job + "/audit-events")
    def audit(job_id: RESOURCE_ID, objectId: RESOURCE_ID | None = None, cursor: RESOURCE_ID | None = None,
              limit: Annotated[int, Query(ge=1, le=100)] = 25, identity=Depends(hr_actor)):
        return service.audit_events(identity, int(job_id), objectId, int(cursor) if cursor else None, limit)
