"""Job management and public invitation endpoints."""

from typing import Annotated, Literal

from fastapi import Depends, Query, Response
from pydantic import Field, model_validator

from .api import IDEMPOTENCY_KEY, RESOURCE_ID, Input
from .evaluation_rules import normalize_context


class SalaryRange(Input):
    min: float = Field(ge=0, le=1_000_000_000, allow_inf_nan=False)
    max: float = Field(ge=0, le=1_000_000_000, allow_inf_nan=False)

    @model_validator(mode="after")
    def ordered(self):
        if self.max < self.min:
            raise ValueError("salary range must be ordered")
        return self


class Requirement(Input):
    description: str = Field(min_length=1, max_length=2000)
    kind: Literal["required", "preferred", "bonus"]
    key_evidence: bool = Field(alias="keyEvidence", default=False)
    accept: list[Annotated[str, Field(min_length=1, max_length=500)]] = Field(default_factory=list, max_length=20)
    reject: list[Annotated[str, Field(min_length=1, max_length=500)]] = Field(default_factory=list, max_length=20)
    fields: list[Literal["skills", "education", "work", "projects", "response", "verified"]] = Field(
        default_factory=list, max_length=6,
    )
    match_mode: Literal["exact", "token", "context"] = Field(alias="matchMode", default="exact")

    @model_validator(mode="after")
    def validate_rule(self):
        if (self.accept or self.reject) and (self.kind != "required" or not self.fields or not self.accept):
            raise ValueError("deterministic rules require a hard condition, positive expressions and evidence fields")
        normalize = normalize_context if self.match_mode == "context" else str.casefold
        if {normalize(value) for value in self.accept} & {normalize(value) for value in self.reject}:
            raise ValueError("accept and reject expressions must be distinct")
        return self


class Dimension(Input):
    name: str = Field(min_length=1, max_length=150)
    rubric: str = Field(min_length=1, max_length=2000)
    weight: float = Field(ge=0, le=1, allow_inf_nan=False)


class Template(Input):
    name: str = Field(min_length=1, max_length=160)
    description: str = Field(default="", max_length=2000)
    requirements: list[Requirement] = Field(max_length=100)
    dimensions: list[Dimension] = Field(min_length=1, max_length=100)


class JobDraft(Input):
    template_id: RESOURCE_ID | None = Field(alias="templateId", default=None)
    title: str = Field(min_length=1, max_length=160)
    jd: str = Field(min_length=1, max_length=16000)
    openings: int = Field(ge=1, le=1000, strict=True)
    salary_range: SalaryRange | None = Field(alias="salaryRange", default=None)
    requirements: list[Requirement] = Field(default_factory=list, max_length=100)
    dimensions: list[Dimension] = Field(default_factory=list, max_length=100)


class NewVersion(JobDraft):
    expected_version: int = Field(alias="expectedVersion", ge=1, strict=True)


def job_payload(body):
    payload = body.model_dump(by_alias=True)
    # Keep existing idempotency fingerprints for requests using the default rule.
    for requirement in payload["requirements"]:
        if requirement["matchMode"] == "exact":
            del requirement["matchMode"]
    if payload.get("templateId") is None:
        payload.pop("templateId", None)
    else:
        for field in ("requirements", "dimensions"):
            if field not in body.model_fields_set:
                del payload[field]
    return payload


class Publication(Input):
    expected_version: int = Field(alias="expectedVersion", ge=1, strict=True)


class CloseJob(Publication):
    reason: str = Field(min_length=1, max_length=2000)


class Invitation(Input):
    days: int = Field(default=7, ge=1, le=14, strict=True)


def install_job_routes(app, service, hr_actor, actor):
    jobs = "/api/v1/organizations/{org_id}/jobs"
    job = jobs + "/{job_id}"

    templates = "/api/v1/organizations/{org_id}/job-rule-templates"

    @app.post(templates, status_code=201)
    def create_template(body: Template, key: IDEMPOTENCY_KEY, identity=Depends(hr_actor)):
        return service.create_template(identity, key, job_payload(body))

    @app.get(templates)
    def list_templates(active: bool | None = None, cursor: RESOURCE_ID | None = None,
                       limit: Annotated[int, Query(ge=1, le=100)] = 25, identity=Depends(hr_actor)):
        return service.templates(identity, active, int(cursor or 0), limit)

    @app.get(templates + "/{template_id}")
    def get_template(template_id: RESOURCE_ID, identity=Depends(hr_actor)):
        return service.template(identity, int(template_id))

    @app.post(templates + "/{template_id}/deactivations")
    def deactivate_template(template_id: RESOURCE_ID, body: CloseJob, key: IDEMPOTENCY_KEY, identity=Depends(hr_actor)):
        return service.deactivate_template(identity, int(template_id), key, body.model_dump(by_alias=True))

    @app.get(jobs)
    def list_jobs(status: Literal["draft", "open", "closed"] | None = None, cursor: RESOURCE_ID | None = None,
                  limit: Annotated[int, Query(ge=1, le=100)] = 25, identity=Depends(hr_actor)):
        return service.list(identity, status, int(cursor) if cursor else None, limit)

    @app.post(jobs, status_code=201)
    def create_job(org_id: RESOURCE_ID, body: JobDraft, key: IDEMPOTENCY_KEY, response: Response, identity=Depends(hr_actor)):
        result = service.create(identity, key, job_payload(body))
        response.headers["Location"] = f"/api/v1/organizations/{org_id}/jobs/{result['id']}"
        return result

    @app.get(job)
    def details(job_id: RESOURCE_ID, identity=Depends(hr_actor)):
        return service.details(identity, int(job_id))

    @app.post(job + "/versions", status_code=201)
    def draft(job_id: RESOURCE_ID, body: NewVersion, key: IDEMPOTENCY_KEY, identity=Depends(hr_actor)):
        return service.add_draft(identity, int(job_id), key, job_payload(body))

    @app.post(job + "/versions/{version}/publish")
    def publish(job_id: RESOURCE_ID, version: int, body: Publication, key: IDEMPOTENCY_KEY, identity=Depends(hr_actor)):
        return service.publish(identity, int(job_id), version, key, body.model_dump(by_alias=True))

    @app.post(job + "/invitations", status_code=201)
    def invitation(job_id: RESOURCE_ID, body: Invitation, key: IDEMPOTENCY_KEY, identity=Depends(hr_actor)):
        return service.invitation(identity, int(job_id), key, body.days)

    @app.post(job + "/closures")
    def closing(job_id: RESOURCE_ID, body: CloseJob, key: IDEMPOTENCY_KEY, identity=Depends(hr_actor)):
        return service.closing(identity, int(job_id), key, body.model_dump(by_alias=True))

    @app.get(job + "/communication-accounts")
    def mail_accounts(job_id: RESOURCE_ID, identity=Depends(hr_actor)):
        return service.mail_accounts(identity, int(job_id))

    @app.get("/api/v1/public/jobs/{public_job_key}")
    def public(public_job_key: str, identity=Depends(actor)):
        return service.public(identity, public_job_key)
