"""HR routing history and explicit overrides."""

from typing import Annotated, Literal

from fastapi import Depends, Query, Response
from pydantic import Field

from .api import IDEMPOTENCY_KEY, RESOURCE_ID, Input


class RoutingOverride(Input):
    run_id: RESOURCE_ID = Field(alias="runId")
    previous_decision_id: RESOURCE_ID = Field(alias="previousDecisionId")
    expected_version: int = Field(alias="expectedVersion", ge=1, strict=True)
    route: Literal["hr_review", "needs_info", "manual_review"]
    reason: str = Field(min_length=1, max_length=2000)


def install_routing_routes(app, service, hr_actor):
    path = "/api/v1/organizations/{org_id}/applications/{application_id}/routing-decisions"

    @app.get(path)
    def history(application_id: RESOURCE_ID, cursor: RESOURCE_ID | None = None,
                limit: Annotated[int, Query(ge=1, le=100)] = 25, identity=Depends(hr_actor)):
        return service.history(identity, int(application_id), int(cursor) if cursor else None, limit)

    @app.post(path, status_code=201)
    def override(org_id: RESOURCE_ID, application_id: RESOURCE_ID, body: RoutingOverride, key: IDEMPOTENCY_KEY,
                 response: Response, identity=Depends(hr_actor)):
        result = service.override(identity, int(application_id), key, body.model_dump(by_alias=True))
        response.headers["Location"] = f"/api/v1/organizations/{org_id}/applications/{application_id}/routing-decisions"
        return result
