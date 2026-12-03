from datetime import UTC, datetime
from typing import Any

from pydantic import BaseModel, ConfigDict
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from voiceops.database.connection import AsyncSessionLocal
from voiceops.harness.context_manager import ExecutionContext
from voiceops.harness.executor import ToolExecutor
from voiceops.harness.policy_engine import PolicyEngine, ToolPolicy
from voiceops.harness.tool_registry import ToolDefinition, ToolRegistry
from voiceops.services.approvals import list_approvals

APPROVALS_TOOL_NAME = "get_approval_statuses"


class ApprovalStatusToolArguments(BaseModel):
    """The approval-status tool accepts no caller-supplied identity or scope."""

    model_config = ConfigDict(extra="forbid")


async def _get_approval_statuses(
    *,
    context: ExecutionContext,
    session_factory: async_sessionmaker[AsyncSession],
) -> dict[str, Any]:
    """Return only approval records visible to the trusted execution context."""

    async with session_factory() as session:
        approvals = await list_approvals(
            session,
            user_id=context.user_id,
            user_role=context.user_role,
            limit=100,
            offset=0,
            expire_overdue=False,
        )

        # Calculate effective display status without modifying the database.
        # Chat and voice must remain read-only.
        now = datetime.now(UTC)
        effective_statuses = {}

        for approval in approvals:
            effective_status = approval.status

            if (
                approval.status == "pending"
                and approval.expires_at is not None
                and approval.expires_at <= now
            ):
                effective_status = "expired"

            effective_statuses[approval.id] = effective_status

        # When the user explicitly asks for pending requests, exclude
        # overdue requests because their effective status is expired.
        if "pending" in context.request_text.lower():
            approvals = [
                approval
                for approval in approvals
                if effective_statuses[approval.id] == "pending"
            ]

        records = []
        for approval in approvals:
            snapshot = approval.request_payload or {}
            records.append(
                {
                    "approval_id": str(approval.id),
                    "order_id": str(approval.order_id) if approval.order_id else None,
                    "order_number": snapshot.get("order_number"),
                    "status": effective_statuses[approval.id],
                    "created_at": (
                        approval.created_at.isoformat()
                        if approval.created_at is not None
                        else None
                    ),
                    "expires_at": (
                        approval.expires_at.isoformat()
                        if approval.expires_at is not None
                        else None
                    ),
                    "decided_at": (
                        approval.decided_at.isoformat()
                        if approval.decided_at is not None
                        else None
                    ),
                    "executed_at": (
                        approval.executed_at.isoformat()
                        if approval.executed_at is not None
                        else None
                    ),
                    "decision_reason": approval.decision_reason,
                    "failure_reason": approval.failure_reason,
                }
            )

        return {
            "count": len(records),
            "approvals": records,
        }


def create_approvals_executor(
    context: ExecutionContext,
    session_factory: async_sessionmaker[AsyncSession] = AsyncSessionLocal,
) -> ToolExecutor:
    """Create a read-only executor for approval status queries."""

    registry = ToolRegistry()

    async def approval_status_handler() -> dict[str, Any]:
        return await _get_approval_statuses(
            context=context,
            session_factory=session_factory,
        )

    registry.register(
        ToolDefinition(
            name=APPROVALS_TOOL_NAME,
            description=(
                "Read approval statuses visible to the authenticated user. "
                "This tool cannot request, approve, reject, cancel, or execute approvals."
            ),
            args_schema=ApprovalStatusToolArguments,
            handler=approval_status_handler,
            requires_idempotency=False,
        )
    )

    policy_engine = PolicyEngine()
    policy_engine.register_policy(
        APPROVALS_TOOL_NAME,
        ToolPolicy(
            allowed_roles=frozenset(
                {"admin", "warehouse_manager", "operator", "analyst"}
            ),
            requires_warehouse_access=False,
        ),
    )

    return ToolExecutor(
        registry=registry,
        policy_engine=policy_engine,
    )
