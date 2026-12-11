"""Organization governance routes, separate from the recruitment workbench."""

from typing import Annotated, Literal

from fastapi import Depends, Query
from pydantic import Field

from .api import IDEMPOTENCY_KEY, RESOURCE_ID, Input

PAGE_LIMIT = Annotated[int, Query(ge=1, le=100)]


class MemberRequest(Input):
    subject_id: str = Field(alias="subjectId", min_length=1, max_length=255, pattern=r"^[^\x00-\x1f\x7f]+$")
    role: Literal["hr", "admin"]
    active: bool | None = Field(default=None, strict=True)


class GrantRequest(Input):
    user_id: RESOURCE_ID = Field(alias="userId")


class AccountRequest(Input):
    provider: str = Field(pattern=r"^[a-z][a-z0-9_-]{0,63}$")
    external_key: str = Field(alias="externalKey", pattern=r"^[A-Za-z0-9@.+_-]{1,255}$")
    credential_ref: str = Field(alias="credentialRef", max_length=255,
                                pattern=r"^vault://[A-Za-z0-9][A-Za-z0-9_.-]*(?:/[A-Za-z0-9][A-Za-z0-9_.-]*)*$")


def install_admin_routes(app, service, admin_actor):
    base = "/api/v1/organizations/{org_id}/admin"
    members = base + "/members"
    grants = base + "/jobs/{job_id}/grants"
    accounts = base + "/communication-accounts"
    privacy = base + "/privacy"

    @app.get(privacy + "/retention-candidates")
    def retention_candidates(cursor: RESOURCE_ID | None = None, limit: PAGE_LIMIT = 25, identity=Depends(admin_actor)):
        return service.retention_candidates(identity, int(cursor or 0), limit)

    @app.post(privacy + "/retention-candidates/{candidate_id}/erasure-requests", status_code=201)
    def approve_retention(candidate_id: RESOURCE_ID, key: IDEMPOTENCY_KEY, identity=Depends(admin_actor)):
        return service.approve_retention(identity, int(candidate_id), key)

    @app.get(privacy + "/erasure-requests")
    def erasure_queue(cursor: RESOURCE_ID | None = None, limit: PAGE_LIMIT = 25, identity=Depends(admin_actor)):
        return service.erasure_queue(identity, int(cursor or 0), limit)

    @app.get(members)
    def list_members(cursor: RESOURCE_ID | None = None, limit: PAGE_LIMIT = 25, identity=Depends(admin_actor)):
        return service.members(identity, int(cursor or 0), limit)

    @app.post(members, status_code=201)
    def upsert_member(body: MemberRequest, key: IDEMPOTENCY_KEY, identity=Depends(admin_actor)):
        return service.upsert_member(identity, key, body.model_dump(by_alias=True))

    @app.get(grants)
    def list_grants(job_id: RESOURCE_ID, cursor: RESOURCE_ID | None = None, limit: PAGE_LIMIT = 25,
                    identity=Depends(admin_actor)):
        return service.grants(identity, int(job_id), int(cursor or 0), limit)

    @app.post(grants, status_code=201)
    def assign_grant(job_id: RESOURCE_ID, body: GrantRequest, key: IDEMPOTENCY_KEY, identity=Depends(admin_actor)):
        return service.change_grant(identity, int(job_id), int(body.user_id), key, revoke=False)

    @app.post(grants + "/{user_id}/revocations")
    def revoke_grant(job_id: RESOURCE_ID, user_id: RESOURCE_ID, key: IDEMPOTENCY_KEY, identity=Depends(admin_actor)):
        return service.change_grant(identity, int(job_id), int(user_id), key, revoke=True)

    @app.get(accounts)
    def list_accounts(cursor: RESOURCE_ID | None = None, limit: PAGE_LIMIT = 25, identity=Depends(admin_actor)):
        return service.accounts(identity, int(cursor or 0), limit)

    @app.post(accounts, status_code=201)
    def create_account(body: AccountRequest, key: IDEMPOTENCY_KEY, identity=Depends(admin_actor)):
        return service.create_account(identity, key, body.model_dump(by_alias=True))

    @app.post(accounts + "/{account_id}/deactivations")
    def deactivate_account(account_id: RESOURCE_ID, key: IDEMPOTENCY_KEY, identity=Depends(admin_actor)):
        return service.deactivate_account(identity, int(account_id), key)
