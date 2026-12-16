"""HR endpoints for evaluation, source inspection and original-document access."""

from datetime import datetime, timezone
from typing import Annotated

from fastapi import Depends, Query, Response
from fastapi.responses import FileResponse
from pydantic import Field

from .api import IDEMPOTENCY_KEY, RESOURCE_ID, Input


class EvaluationRequest(Input):
    job_version: int = Field(alias="jobVersion", ge=1, strict=True)
    expected_version: int = Field(alias="expectedVersion", ge=1, strict=True)


def install_evaluation_routes(app, service, hr_actor, auto_pipeline=None):
    application = "/api/v1/organizations/{org_id}/applications/{application_id}"
    evaluations = application + "/evaluations"
    evidence = application + "/evidence/{evidence_id}"

    @app.post(evaluations, status_code=202)
    def create(org_id: RESOURCE_ID, application_id: RESOURCE_ID, body: EvaluationRequest,
               key: IDEMPOTENCY_KEY, response: Response, identity=Depends(hr_actor)):
        queued = service.create(identity, int(application_id), body.job_version, body.expected_version, key)
        if auto_pipeline is not None:
            auto_pipeline.enqueue(identity.org_id)
        status_url = f"/api/v1/organizations/{org_id}/applications/{application_id}/evaluations/{queued['runId']}"
        response.headers["Location"] = status_url
        return {**queued, "statusUrl": status_url}

    @app.get(evaluations)
    def list_runs(application_id: RESOURCE_ID, cursor: RESOURCE_ID | None = None,
                  limit: Annotated[int, Query(ge=1, le=100)] = 25, identity=Depends(hr_actor)):
        return service.list(identity, int(application_id), int(cursor) if cursor else None, limit)

    @app.get(evaluations + "/{run_id}")
    def get(application_id: RESOURCE_ID, run_id: RESOURCE_ID, identity=Depends(hr_actor)):
        return service.get(identity, int(application_id), int(run_id))

    @app.get(evidence)
    def evidence_details(org_id: RESOURCE_ID, application_id: RESOURCE_ID, evidence_id: RESOURCE_ID,
                         identity=Depends(hr_actor)):
        record = service.evidence(identity, int(application_id), int(evidence_id))
        available = record.pop("objectKey") is not None
        record.pop("mediaType")
        record["sourceUrl"] = (
            f"/api/v1/organizations/{org_id}/applications/{application_id}/evidence/{evidence_id}/source"
            if available else None
        )
        return record

    @app.get(evidence + "/source")
    def original_link(org_id: RESOURCE_ID, application_id: RESOURCE_ID, evidence_id: RESOURCE_ID,
                      identity=Depends(hr_actor)):
        service.evidence_file(identity, int(application_id), int(evidence_id))
        return {"url": f"/api/v1/organizations/{org_id}/applications/{application_id}/evidence/{evidence_id}/source/content",
                "expiresAt": datetime.fromtimestamp(identity.expires_at, tz=timezone.utc).isoformat()}

    @app.get(evidence + "/source/content")
    def original_file(application_id: RESOURCE_ID, evidence_id: RESOURCE_ID, identity=Depends(hr_actor)):
        path, media_type = service.evidence_file(identity, int(application_id), int(evidence_id))
        suffix = ".pdf" if media_type == "application/pdf" else ".docx"
        return FileResponse(path, media_type=media_type, filename="source" + suffix,
                            headers={"Cache-Control": "private, no-store", "X-Content-Type-Options": "nosniff"})
