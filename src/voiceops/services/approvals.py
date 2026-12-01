
import hashlib
import json
from datetime import UTC, datetime, timedelta
from uuid import UUID

from sqlalchemy import select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from voiceops.database.models.approval import Approval
from voiceops.database.models.order_item import OrderItem
from voiceops.database.models.orders import Order
from voiceops.database.models.user_warehouse import UserWarehouse
from voiceops.services.audit import AuditService
from voiceops.services.exceptions import (
    AuthorizationError,
    BusinessRuleError,
    NotFoundError,
)

APPROVAL_EXPIRY_HOURS = 24
APPROVAL_DECISION_ROLES = ("admin", "warehouse_manager")
OPEN_APPROVAL_STATUSES = ("pending", "approved")
REQUEST_ROLES = ("admin", "warehouse_manager", "operator")


async def has_warehouse_access(
    session: AsyncSession,
    user_id: UUID,
    user_role: str,
    warehouse_id: UUID,
) -> bool:
    """Check warehouse assignment, allowing admins to bypass assignment."""

    if user_role == "admin":
        return True

    assignment = await session.scalar(
        select(UserWarehouse.user_id).where(
            UserWarehouse.user_id == user_id,
            UserWarehouse.warehouse_id == warehouse_id,
        )
    )

    return assignment is not None


async def build_order_snapshot(
    session: AsyncSession,
    order: Order,
) -> dict:
    """Build a stable snapshot using the persisted order and items."""

    result = await session.execute(
        select(OrderItem)
        .where(OrderItem.order_id == order.id)
        .order_by(OrderItem.product_id)
    )
    items = result.scalars().all()

    return {
        "order_id": str(order.id),
        "order_number": order.order_number,
        "source_warehouse_id": str(order.source_warehouse_id),
        "destination_warehouse_id": str(order.destination_warehouse_id),
        "items": [
            {
                "product_id": str(item.product_id),
                "quantity_ordered": item.quantity_ordered,
            }
            for item in items
        ],
    }


def create_payload_hash(snapshot: dict) -> str:
    """Create a deterministic SHA-256 hash for an order snapshot."""

    serialized = json.dumps(
        snapshot,
        sort_keys=True,
        separators=(",", ":"),
    )

    return hashlib.sha256(serialized.encode("utf-8")).hexdigest()


async def _record_approval_event(
    session: AsyncSession,
    *,
    actor_user_id: UUID,
    action: str,
    approval: Approval,
    details: dict | None = None,
) -> None:
    """Record an approval event in the current database transaction."""

    await AuditService(session).record_action(
        actor_user_id=actor_user_id,
        action=action,
        entity_type="approval",
        entity_id=str(approval.id),
        details={
            "order_id": str(approval.order_id),
            **(details or {}),
        },
    )


async def request_order_approval(
    session: AsyncSession,
    *,
    order_id: UUID,
    requester_id: UUID,
    requester_role: str,
) -> Approval:
    """Submit a draft transfer order for human approval."""

    try:
        async with session.begin():
            if requester_role not in REQUEST_ROLES:
                raise AuthorizationError(
                    "Only admins, warehouse managers, or operators can request approval."
                )
            order = await session.scalar(
                select(Order)
                .where(Order.id == order_id)
                .with_for_update()
            )

            if order is None:
                raise NotFoundError("Transfer order not found.")

            if order.status != "draft":
                raise BusinessRuleError(
                    "Only draft transfer orders can be submitted for approval."
                )

            allowed = await has_warehouse_access(
                session,
                requester_id,
                requester_role,
                order.source_warehouse_id,
            )

            if not allowed:
                raise AuthorizationError(
                    "You are not assigned to the source warehouse."
                )

            existing = await session.scalar(
                select(Approval).where(
                    Approval.order_id == order.id,
                    Approval.status.in_(OPEN_APPROVAL_STATUSES),
                )
            )

            if existing is not None:
                raise BusinessRuleError(
                    "This order already has an open approval request."
                )

            snapshot = await build_order_snapshot(session, order)

            approval = Approval(
                action_type="order_approval",
                status="pending",
                order_id=order.id,
                warehouse_id=order.source_warehouse_id,
                requested_by=requester_id,
                request_payload=snapshot,
                payload_hash=create_payload_hash(snapshot),
                expires_at=datetime.now(UTC)
                + timedelta(hours=APPROVAL_EXPIRY_HOURS),
            )

            session.add(approval)
            await session.flush()

            await _record_approval_event(
                session,
                actor_user_id=requester_id,
                action="order_approval_requested",
                approval=approval,
                details={
                    "order_number": order.order_number,
                    "warehouse_id": str(order.source_warehouse_id),
                },
            )

    except IntegrityError as exc:
        # The partial unique index is the final protection against races.
        raise BusinessRuleError(
            "This order already has an open approval request."
        ) from exc

    return approval


async def approve_order(
    session: AsyncSession,
    *,
    approval_id: UUID,
    approver_id: UUID,
    approver_role: str,
) -> Approval:
    """Approve a pending order and advance its status atomically."""

    async with session.begin():
        approval = await session.scalar(
            select(Approval)
            .where(Approval.id == approval_id)
            .with_for_update()
        )

        if approval is None:
            raise NotFoundError("Approval request not found.")

        if approval.status != "pending":
            raise BusinessRuleError(
                f"Approval cannot be processed because its status is "
                f"'{approval.status}'."
            )

        if approval.requested_by == approver_id:
            raise AuthorizationError(
                "You cannot approve your own approval request."
            )

        if approver_role not in APPROVAL_DECISION_ROLES:
            raise AuthorizationError(
                "Only warehouse managers or admins can approve requests."
            )

        allowed = await has_warehouse_access(
            session,
            approver_id,
            approver_role,
            approval.warehouse_id,
        )

        if not allowed:
            raise AuthorizationError(
                "You are not assigned to the approval's source warehouse."
            )

        order = await session.scalar(
            select(Order)
            .where(Order.id == approval.order_id)
            .with_for_update()
        )

        if order is None:
            raise NotFoundError(
                "The order linked to this approval was not found."
            )

        now = datetime.now(UTC)

        if order.source_warehouse_id != approval.warehouse_id:
            approval.status = "failed"
            approval.failure_reason = (
                "The order source warehouse no longer matches the approval."
            )
            approval.decided_by = approver_id
            approval.decided_at = now

            await _record_approval_event(
                session,
                actor_user_id=approver_id,
                action="order_approval_failed",
                approval=approval,
                details={"reason": approval.failure_reason},
            )

        elif now >= approval.expires_at:
            approval.status = "expired"
            approval.decided_by = approver_id
            approval.decided_at = now

            await _record_approval_event(
                session,
                actor_user_id=approver_id,
                action="order_approval_expired",
                approval=approval,
            )

        elif order.status != "draft":
            approval.status = "failed"
            approval.failure_reason = (
                "The order is no longer a draft and cannot be approved."
            )
            approval.decided_by = approver_id
            approval.decided_at = now

            await _record_approval_event(
                session,
                actor_user_id=approver_id,
                action="order_approval_failed",
                approval=approval,
                details={"reason": approval.failure_reason},
            )

        else:
            current_snapshot = await build_order_snapshot(session, order)
            current_hash = create_payload_hash(current_snapshot)
            stored_snapshot_hash = create_payload_hash(
                approval.request_payload
            )

            if (
                current_hash != approval.payload_hash
                or stored_snapshot_hash != approval.payload_hash
            ):
                approval.status = "failed"
                approval.failure_reason = (
                    "The order contents or stored approval snapshot changed "
                    "after the approval request."
                )
                approval.decided_by = approver_id
                approval.decided_at = now

                await _record_approval_event(
                    session,
                    actor_user_id=approver_id,
                    action="order_approval_failed",
                    approval=approval,
                    details={"reason": approval.failure_reason},
                )

            else:
                order.status = "approved"

                approval.status = "executed"
                approval.decided_by = approver_id
                approval.decided_at = now
                approval.executed_at = now
                approval.result_reference = str(order.id)

                await _record_approval_event(
                    session,
                    actor_user_id=approver_id,
                    action="order_approved",
                    approval=approval,
                    details={"order_number": order.order_number},
                )

        await session.flush()

    return approval


async def reject_order(
    session: AsyncSession,
    *,
    approval_id: UUID,
    approver_id: UUID,
    approver_role: str,
    reason: str,
) -> Approval:
    """Reject a pending approval without changing the draft order."""

    reason = reason.strip()

    if not reason:
        raise BusinessRuleError("A rejection reason is required.")

    if len(reason) > 500:
        raise BusinessRuleError(
            "The rejection reason cannot exceed 500 characters."
        )

    async with session.begin():
        approval = await session.scalar(
            select(Approval)
            .where(Approval.id == approval_id)
            .with_for_update()
        )

        if approval is None:
            raise NotFoundError("Approval request not found.")

        if approval.status != "pending":
            raise BusinessRuleError(
                f"Approval cannot be rejected because its status is "
                f"'{approval.status}'."
            )

        if approval.requested_by == approver_id:
            raise AuthorizationError(
                "You cannot reject your own approval request."
            )

        if approver_role not in APPROVAL_DECISION_ROLES:
            raise AuthorizationError(
                "Only warehouse managers or admins can reject requests."
            )

        allowed = await has_warehouse_access(
            session,
            approver_id,
            approver_role,
            approval.warehouse_id,
        )

        if not allowed:
            raise AuthorizationError(
                "You are not assigned to the approval's source warehouse."
            )

        now = datetime.now(UTC)
        approval.decided_by = approver_id
        approval.decided_at = now

        if now >= approval.expires_at:
            approval.status = "expired"

            await _record_approval_event(
                session,
                actor_user_id=approver_id,
                action="order_approval_expired",
                approval=approval,
            )

        else:
            approval.status = "rejected"
            approval.decision_reason = reason

            await _record_approval_event(
                session,
                actor_user_id=approver_id,
                action="order_approval_rejected",
                approval=approval,
                details={"reason": reason},
            )

        await session.flush()

    return approval


async def list_approvals(
    session: AsyncSession,
    *,
    user_id: UUID,
    user_role: str,
    limit: int = 100,
    offset: int = 0,
) -> list[Approval]:
    """List approval requests visible to the authenticated user.

    Admins can see all requests.
    Warehouse managers can see requests for assigned warehouses.
    Other users can see only requests they submitted.
    """

    statement = select(Approval)

    if user_role == "admin":
        pass

    elif user_role == "warehouse_manager":
        warehouse_result = await session.execute(
            select(UserWarehouse.warehouse_id).where(
                UserWarehouse.user_id == user_id
            )
        )
        warehouse_ids = warehouse_result.scalars().all()

        statement = statement.where(
            Approval.warehouse_id.in_(warehouse_ids)
            if warehouse_ids
            else Approval.requested_by == user_id
        )

    else:
        statement = statement.where(
            Approval.requested_by == user_id
        )

    statement = (
        statement
        .order_by(Approval.created_at.desc())
        .limit(limit)
        .offset(offset)
    )

    result = await session.execute(statement)
    return list(result.scalars().all())
