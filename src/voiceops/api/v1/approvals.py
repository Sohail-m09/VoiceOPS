
from typing import Any
from uuid import UUID

from fastapi import APIRouter, Depends, HTTPException, Query, status
from sqlalchemy.ext.asyncio import AsyncSession

from voiceops.api.v1.dependencies import (
    get_current_user,
    get_db,
    record_access_denial,
    require_roles,
)
from voiceops.schemas.approvals import ApprovalRejectRequest, ApprovalResponse
from voiceops.services.approvals import (
    approve_order,
    cancel_approval,
    get_approval,
    list_approvals,
    reject_order,
    request_order_approval,
)
from voiceops.services.exceptions import (
    AuthorizationError,
    BusinessRuleError,
    NotFoundError,
)

approvals_router = APIRouter(
    prefix="/approvals",
    tags=["Approvals"],
    dependencies=[Depends(get_current_user)],
)


def raise_approval_http_error(exc: Exception) -> None:
    """Translate approval business exceptions into HTTP responses."""

    if isinstance(exc, NotFoundError):
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail=str(exc),
        ) from exc

    if isinstance(exc, AuthorizationError):
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail=str(exc),
        ) from exc

    if isinstance(exc, BusinessRuleError):
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail=str(exc),
        ) from exc

    raise exc


async def audit_approval_service_denial(
    session: AsyncSession,
    *,
    actor_user_id: UUID,
    actor_role: str,
    action: str,
    entity_id: UUID,
    error: Exception,
    entity_type: str = "approval",
    approval_id: UUID | None = None,
) -> None:
    """Persist a safe, allowlisted audit event after the service transaction rolls back."""

    if isinstance(error, NotFoundError):
        audit_action = "approval_reference_invalid"
        reason_code = "approval_not_found"
    elif isinstance(error, AuthorizationError):
        audit_action = "approval_authorization_denied"
        reason_code = error.code or "authorization_denied"
    elif isinstance(error, BusinessRuleError):
        if error.code not in {
            "status_not_pending",
            "already_executed",
            "approval_already_open",
        }:
            return
        audit_action = "approval_duplicate_decision_denied"
        reason_code = error.code
    else:
        return

    await record_access_denial(
        session,
        actor_user_id=actor_user_id,
        action=audit_action,
        entity_type=entity_type,
        entity_id=str(entity_id),
        details={
            "approval_id": (
                str(approval_id)
                if approval_id is not None
                else str(entity_id) if entity_type == "approval" else None
            ),
            "action": action,
            "actor_role": actor_role,
            "reason_code": reason_code,
        },
    )


@approvals_router.post(
    "/orders/{order_id}/request",
    response_model=ApprovalResponse,
    status_code=status.HTTP_201_CREATED,
    dependencies=[
        Depends(require_roles("admin", "warehouse_manager", "operator"))
    ],
)
async def submit_order_for_approval(
    order_id: UUID,
    current_user=Depends(get_current_user),
    session: AsyncSession = Depends(get_db),
) -> Any:
    # Capture user attributes before the transaction so rollback cannot trigger lazy IO.
    actor_user_id = current_user.id
    actor_role = current_user.role

    try:
        return await request_order_approval(
            session,
            order_id=order_id,
            requester_id=actor_user_id,
            requester_role=actor_role,
        )
    except (NotFoundError, AuthorizationError, BusinessRuleError) as exc:
        await audit_approval_service_denial(
            session,
            actor_user_id=actor_user_id,
            actor_role=actor_role,
            action="request_approval",
            entity_id=order_id,
            error=exc,
            entity_type="order",
        )
        raise_approval_http_error(exc)


@approvals_router.get(
    "",
    response_model=list[ApprovalResponse],
)
async def get_approvals(
    limit: int = Query(default=100, ge=1, le=100),
    offset: int = Query(default=0, ge=0),
    current_user=Depends(get_current_user),
    session: AsyncSession = Depends(get_db),
):
    return await list_approvals(
        session,
        user_id=current_user.id,
        user_role=current_user.role,
        limit=limit,
        offset=offset,
    )


@approvals_router.get(
    "/{approval_id}",
    response_model=ApprovalResponse,
)
async def get_approval_request(
    approval_id: UUID,
    current_user=Depends(get_current_user),
    session: AsyncSession = Depends(get_db),
):
    actor_user_id = current_user.id
    actor_role = current_user.role

    try:
        return await get_approval(
            session,
            approval_id=approval_id,
            user_id=actor_user_id,
            user_role=actor_role,
        )
    except AuthorizationError as exc:
        await audit_approval_service_denial(
            session,
            actor_user_id=actor_user_id,
            actor_role=actor_role,
            action="view",
            entity_id=approval_id,
            error=exc,
        )
        raise_approval_http_error(exc)
    except NotFoundError as exc:
        await audit_approval_service_denial(
            session,
            actor_user_id=actor_user_id,
            actor_role=actor_role,
            action="view",
            entity_id=approval_id,
            error=exc,
        )
        raise_approval_http_error(exc)
    except BusinessRuleError as exc:
        raise_approval_http_error(exc)


@approvals_router.post(
    "/{approval_id}/cancel",
    response_model=ApprovalResponse,
)
async def cancel_approval_request(
    approval_id: UUID,
    current_user=Depends(get_current_user),
    session: AsyncSession = Depends(get_db),
):
    actor_user_id = current_user.id
    actor_role = current_user.role

    try:
        return await cancel_approval(
            session,
            approval_id=approval_id,
            requester_id=actor_user_id,
        )
    except AuthorizationError as exc:
        await audit_approval_service_denial(
            session,
            actor_user_id=actor_user_id,
            actor_role=actor_role,
            action="cancel",
            entity_id=approval_id,
            error=exc,
        )
        raise_approval_http_error(exc)
    except NotFoundError as exc:
        await audit_approval_service_denial(
            session,
            actor_user_id=actor_user_id,
            actor_role=actor_role,
            action="cancel",
            entity_id=approval_id,
            error=exc,
        )
        raise_approval_http_error(exc)
    except BusinessRuleError as exc:
        raise_approval_http_error(exc)



@approvals_router.post(
    "/{approval_id}/approve",
    response_model=ApprovalResponse,
    dependencies=[Depends(require_roles("admin", "warehouse_manager"))],
)
async def approve_approval_request(
    approval_id: UUID,
    current_user=Depends(get_current_user),
    session: AsyncSession = Depends(get_db),
):
    # Capture authenticated user attributes before the service transaction.
    # A rollback may expire ORM attributes and make later access trigger IO.
    actor_user_id = current_user.id
    actor_role = current_user.role

    try:
        return await approve_order(
            session,
            approval_id=approval_id,
            approver_id=actor_user_id,
            approver_role=actor_role,
        )
    except (NotFoundError, AuthorizationError, BusinessRuleError) as exc:
        await audit_approval_service_denial(
            session,
            actor_user_id=actor_user_id,
            actor_role=actor_role,
            action="approve",
            entity_id=approval_id,
            error=exc,
        )
        raise_approval_http_error(exc)



@approvals_router.post(
    "/{approval_id}/reject",
    response_model=ApprovalResponse,
    dependencies=[Depends(require_roles("admin", "warehouse_manager"))],
)
async def reject_approval_request(
    approval_id: UUID,
    payload: ApprovalRejectRequest,
    current_user=Depends(get_current_user),
    session: AsyncSession = Depends(get_db),
):
    actor_user_id = current_user.id
    actor_role = current_user.role

    try:
        return await reject_order(
            session,
            approval_id=approval_id,
            approver_id=actor_user_id,
            approver_role=actor_role,
            reason=payload.reason,
        )
    except (NotFoundError, AuthorizationError, BusinessRuleError) as exc:
        await audit_approval_service_denial(
            session,
            actor_user_id=actor_user_id,
            actor_role=actor_role,
            action="reject",
            entity_id=approval_id,
            error=exc,
        )
        raise_approval_http_error(exc)
