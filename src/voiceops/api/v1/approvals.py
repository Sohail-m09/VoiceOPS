
from typing import Any
from uuid import UUID

from fastapi import APIRouter, Depends, HTTPException, Query, status
from sqlalchemy.ext.asyncio import AsyncSession

from voiceops.api.v1.dependencies import get_current_user, get_db, require_roles
from voiceops.schemas.approvals import ApprovalRejectRequest, ApprovalResponse
from voiceops.services.approvals import (
    approve_order,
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
    try:
        return await request_order_approval(
            session,
            order_id=order_id,
            requester_id=current_user.id,
            requester_role=current_user.role,
        )
    except (NotFoundError, AuthorizationError, BusinessRuleError) as exc:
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
    try:
        return await approve_order(
            session,
            approval_id=approval_id,
            approver_id=current_user.id,
            approver_role=current_user.role,
        )
    except (NotFoundError, AuthorizationError, BusinessRuleError) as exc:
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
    try:
        return await reject_order(
            session,
            approval_id=approval_id,
            approver_id=current_user.id,
            approver_role=current_user.role,
            reason=payload.reason,
        )
    except (NotFoundError, AuthorizationError, BusinessRuleError) as exc:
        raise_approval_http_error(exc)
