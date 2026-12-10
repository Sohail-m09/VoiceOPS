import asyncio
from uuid import uuid4

import pytest
from fastmcp import FastMCP

from voiceops.agents.escalation_tools import ESCALATION_TOOL_NAME
from voiceops.agents.inventory_tools import INVENTORY_TOOL_NAME
from voiceops.agents.order_tools import ORDER_TOOL_NAME
from voiceops.agents.shipment_tools import SHIPMENT_TOOL_NAME
from voiceops.harness.context_manager import ExecutionContext
from voiceops.harness.policy_engine import PolicyDeniedError
from voiceops.mcp.approvals_tools import register_approvals_tools
from voiceops.mcp.client import create_mcp_client
from voiceops.mcp.harness_adapter import create_mcp_tool_executor


def test_harness_adapter_calls_all_mcp_tools():
    async def run_test():
        server = FastMCP("VoiceOps Adapter Test Server")

        @server.tool
        async def get_inventory_stock(
            sku: str,
            warehouse_code: str,
        ) -> dict:
            return {
                "sku": sku,
                "warehouse_code": warehouse_code,
                "available_quantity": 25,
            }

        @server.tool
        async def get_order_details(order_number: str) -> dict:
            return {
                "order_number": order_number,
                "status": "in_transit",
            }

        @server.tool
        async def get_shipment_details(shipment_number: str) -> dict:
            return {
                "shipment_number": shipment_number,
                "status": "in_transit",
            }

        @server.tool
        async def prepare_escalation_draft(
            issue_summary: str,
            severity: str,
            related_reference: str | None = None,
            supporting_evidence: list[str] | None = None,
        ) -> dict:
            return {
                "status": "draft",
                "issue_summary": issue_summary,
                "severity": severity,
                "related_reference": related_reference,
                "supporting_evidence": supporting_evidence or [],
                "approval_required": True,
                "execution_status": "not_executed",
            }

        context = ExecutionContext(
            user_id=uuid4(),
            user_role="operator",
            request_text="Check warehouse operations.",
        )

        async with create_mcp_client(server) as client:
            executor = create_mcp_tool_executor(
                client,
                trusted_context=context,
            )

            inventory = await executor.execute(
                tool_name=INVENTORY_TOOL_NAME,
                arguments={
                    "sku": "SKU-100",
                    "warehouse_code": "PUN-01",
                },
                context=context,
            )

            order = await executor.execute(
                tool_name=ORDER_TOOL_NAME,
                arguments={"order_number": "ORD-1052"},
                context=context,
            )

            shipment = await executor.execute(
                tool_name=SHIPMENT_TOOL_NAME,
                arguments={"shipment_number": "SHP-1052"},
                context=context,
            )

            escalation = await executor.execute(
                tool_name=ESCALATION_TOOL_NAME,
                arguments={
                    "issue_summary": "Shipment is delayed beyond its expected date.",
                    "severity": "high",
                    "related_reference": "SHP-1052",
                    "supporting_evidence": ["Latest recorded status: in_transit"],
                },
                context=context,
            )

        assert inventory["available_quantity"] == 25
        assert order["order_number"] == "ORD-1052"
        assert shipment["shipment_number"] == "SHP-1052"
        assert escalation["status"] == "draft"
        assert escalation["approval_required"] is True
        assert escalation["execution_status"] == "not_executed"

    asyncio.run(run_test())


@pytest.mark.asyncio
async def test_harness_adapter_rejects_another_users_context() -> None:
    trusted_context = ExecutionContext(
        user_id=uuid4(),
        user_role="operator",
        request_text="Check inventory.",
    )

    # Simulate a different user attempting to reuse this MCP session.
    untrusted_context = trusted_context.model_copy(update={"user_id": uuid4()})

    server = FastMCP("VoiceOps MCP Security Test")

    async with create_mcp_client(server) as client:
        executor = create_mcp_tool_executor(
            client,
            trusted_context=trusted_context,
        )

        with pytest.raises(
            PolicyDeniedError,
            match="trusted MCP session context",
        ):
            await executor.execute(
                tool_name=INVENTORY_TOOL_NAME,
                arguments={
                    "sku": "SKU-100",
                    "warehouse_code": "PUN-01",
                },
                context=untrusted_context,
            )


def test_harness_adapter_forwards_read_only_approval_status_tool():
    from voiceops.agents.approvals_tools import APPROVALS_TOOL_NAME

    async def run_test():
        server = FastMCP("VoiceOps Approval Adapter Test Server")

        @server.tool
        async def get_approval_statuses() -> dict:
            return {
                "count": 1,
                "approvals": [
                    {
                        "approval_id": "approval-1",
                        "order_number": "TRF-001",
                        "status": "pending",
                    }
                ],
            }

        context = ExecutionContext(
            user_id=uuid4(),
            user_role="operator",
            request_text="Show my approval statuses.",
        )

        async with create_mcp_client(server) as client:
            executor = create_mcp_tool_executor(
                client,
                trusted_context=context,
            )
            result = await executor.execute(
                tool_name=APPROVALS_TOOL_NAME,
                arguments={},
                context=context,
            )

        assert result["count"] == 1
        assert result["approvals"][0]["status"] == "pending"

    asyncio.run(run_test())


@pytest.mark.asyncio
async def test_approval_request_produces_single_execution_log_pair(
    monkeypatch,
    caplog,
) -> None:
    import logging

    import voiceops.mcp.approvals_tools as approvals_mcp_module

    async def fake_get_approval_statuses(
        context,
        session_factory,
    ) -> dict:
        return {
            "count": 1,
            "approvals": [
                {
                    "approval_id": "approval-1",
                    "status": "pending",
                }
            ],
        }

    monkeypatch.setattr(
        approvals_mcp_module,
        "_get_approval_statuses",
        fake_get_approval_statuses,
    )

    context = ExecutionContext(
        user_id=uuid4(),
        user_role="operator",
        request_text="Show my pending approvals.",
    )

    server = FastMCP("Approval Execution Logging Test")
    register_approvals_tools(server, context)

    caplog.set_level(logging.INFO, logger="voiceops.harness")

    async with create_mcp_client(server) as client:
        executor = create_mcp_tool_executor(
            client,
            trusted_context=context,
        )

        result = await executor.execute(
            tool_name="get_approval_statuses",
            arguments={},
            context=context,
        )

    execution_events = [
        record.event
        for record in caplog.records
        if getattr(record, "tool_name", None) == "get_approval_statuses"
        and getattr(record, "event", None)
        in {
            "tool_execution_started",
            "tool_execution_succeeded",
        }
    ]

    assert result["count"] == 1
    assert execution_events.count("tool_execution_started") == 1
    assert execution_events.count("tool_execution_succeeded") == 1
    assert len(execution_events) == 2
