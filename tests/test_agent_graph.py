import asyncio
from typing import Any

import pytest

from voiceops.agents.graph import (
    build_agent_graph,
    dispatch_selected_agents,
)
from voiceops.agents.response import consolidate_agent_outputs
from voiceops.agents.state import create_initial_state
from voiceops.harness.context_manager import ExecutionContext


def create_test_context(request_text: str) -> ExecutionContext:
    return ExecutionContext(
        user_id="00000000-0000-0000-0000-000000000001",
        user_role="admin",
        warehouse_ids=(),
        request_text=request_text,
    )


async def run_graph(
    graph: Any,
    state: dict,
    thread_id: str = "test-thread",
):
    return await graph.ainvoke(
        state,
        config={
            "configurable": {
                "thread_id": thread_id,
            }
        },
    )


class ConcurrencyTracker:
    def __init__(self) -> None:
        self.active = 0
        self.max_active = 0

    async def run(self) -> None:
        self.active += 1
        self.max_active = max(self.max_active, self.active)

        try:
            await asyncio.sleep(0.05)
        finally:
            self.active -= 1


class FakeAgent:
    def __init__(
        self,
        agent_name: str,
        tracker: ConcurrencyTracker | None = None,
    ) -> None:
        self.agent_name = agent_name
        self.tracker = tracker

    async def run(self, state: dict) -> dict:
        if self.tracker is not None:
            await self.tracker.run()

        result_key = f"{self.agent_name}_result"

        return {
            result_key: {
                "status": "success",
                "summary": f"{self.agent_name.capitalize()} investigation completed.",
                "data": {
                    "agent": self.agent_name,
                },
            },
            "completed_agents": [self.agent_name],
            "evidence": [
                {
                    "source": f"test.{self.agent_name}",
                    "description": f"Test evidence from {self.agent_name}.",
                    "data": {
                        "agent": self.agent_name,
                    },
                }
            ],
            "errors": [],
        }


class FakeSupervisor:
    """Returns a controlled routing decision for graph tests."""

    def __init__(self, intent: str, selected_agents: list[str]) -> None:
        self.intent = intent
        self.selected_agents = selected_agents

    async def run(self, state: dict) -> dict:
        return {
            "intent": self.intent,
            "selected_agents": self.selected_agents,
        }



def create_test_graph(
    tracker: ConcurrencyTracker | None = None,
    supervisor: FakeSupervisor | None = None,
):
    return build_agent_graph(
        supervisor=supervisor or FakeSupervisor("unknown", []),
        inventory_agent=FakeAgent("inventory", tracker),
        order_agent=FakeAgent("order", tracker),
        shipment_agent=FakeAgent("shipment", tracker),
        knowledge_agent=FakeAgent("knowledge", tracker),
        approvals_agent=FakeAgent("approvals", tracker),
    )



@pytest.mark.asyncio
async def test_inventory_request_routes_to_inventory_only():
    graph = create_test_graph(supervisor=FakeSupervisor("inventory", ["inventory"]))

    state = create_initial_state(
        create_test_context("Check stock for SKU P-101 at warehouse PUN-01.")
    )

    result = await run_graph(graph, state)

    assert result["intent"] == "inventory"
    assert result["selected_agents"] == ["inventory"]
    assert result["inventory_result"]["status"] == "success"
    assert result["final_result"]["status"] == "success"
    assert result["final_result"]["agent_results"][0]["agent"] == "inventory"
    assert len(result["final_result"]["evidence"]) == 1


@pytest.mark.asyncio
async def test_order_request_routes_to_order_only():
    graph = create_test_graph(supervisor=FakeSupervisor("order", ["order"]))

    state = create_initial_state(create_test_context("Get details for order ORD-ABC123."))

    result = await run_graph(graph, state)

    assert result["intent"] == "order"
    assert result["selected_agents"] == ["order"]
    assert result["order_result"]["status"] == "success"
    assert result["final_result"]["status"] == "success"
    assert result["final_result"]["agent_results"][0]["agent"] == "order"


@pytest.mark.asyncio
async def test_shipment_request_routes_to_shipment_only():
    graph = create_test_graph(supervisor=FakeSupervisor("shipment", ["shipment"]))

    state = create_initial_state(create_test_context("Track shipment SHP-123."))

    result = await run_graph(graph, state)

    assert result["intent"] == "shipment"
    assert result["selected_agents"] == ["shipment"]
    assert result["shipment_result"]["status"] == "success"
    assert result["final_result"]["status"] == "success"
    assert result["final_result"]["agent_results"][0]["agent"] == "shipment"


@pytest.mark.asyncio
async def test_mixed_request_runs_selected_agents():
    graph = create_test_graph(
        supervisor=FakeSupervisor("mixed", ["inventory", "order"])
    )

    state = create_initial_state(
        create_test_context(
            "Check stock for SKU P-101 at warehouse PUN-01 and get details for order ORD-ABC123."
        )
    )

    result = await run_graph(graph, state)

    assert result["intent"] == "mixed"
    assert set(result["selected_agents"]) == {"inventory", "order"}
    assert result["inventory_result"]["status"] == "success"
    assert result["order_result"]["status"] == "success"
    assert result["final_result"]["status"] == "success"
    assert len(result["final_result"]["agent_results"]) == 2
    assert len(result["final_result"]["evidence"]) == 2


@pytest.mark.asyncio
async def test_unknown_request_skips_specialist_agents():
    graph = create_test_graph()

    state = create_initial_state(create_test_context("Hello, how are you?"))

    result = await run_graph(graph, state)

    assert result["intent"] == "unknown"
    assert result["selected_agents"] == []
    assert result["final_result"]["status"] == "not_required"
    assert result["final_result"]["agent_results"] == []
    assert result["final_result"]["evidence"] == []


@pytest.mark.asyncio
async def test_selected_agents_execute_in_parallel():
    tracker = ConcurrencyTracker()
    graph = create_test_graph(
        tracker,
        supervisor=FakeSupervisor(
            "mixed",
            ["inventory", "order", "shipment"],
        ),
    )

    state = create_initial_state(
        create_test_context(
            "Check stock for SKU P-101 at warehouse PUN-01, order ORD-ABC123, and shipment SHP-123."
        )
    )

    result = await run_graph(
        graph,
        state,
        thread_id="parallel-test-thread",
    )

    assert set(result["selected_agents"]) == {
        "inventory",
        "order",
        "shipment",
    }
    assert tracker.max_active == 3
    assert len(result["completed_agents"]) == 3
    assert result["final_result"]["status"] == "success"


@pytest.mark.asyncio
async def test_graph_saves_checkpoint_after_execution():
    graph = create_test_graph(
        supervisor=FakeSupervisor("inventory", ["inventory"])
    )

    state = create_initial_state(
        create_test_context("Check stock for SKU P-101 at warehouse PUN-01.")
    )

    config = {
        "configurable": {
            "thread_id": "checkpoint-test-thread",
        }
    }

    result = await graph.ainvoke(state, config=config)

    assert result["final_result"]["status"] == "success"

    snapshot = await graph.aget_state(config)

    assert snapshot.values["final_result"]["status"] == "success"
    assert snapshot.values["final_response"] == result["final_response"]
    assert snapshot.config["configurable"]["thread_id"] == ("checkpoint-test-thread")


@pytest.mark.asyncio
async def test_knowledge_request_routes_to_knowledge_only():
    graph = create_test_graph(
        supervisor=FakeSupervisor("knowledge", ["knowledge"])
    )

    state = create_initial_state(
        create_test_context(
            "Explain the procedure for reporting damaged inventory."
        )
    )

    result = await run_graph(graph, state)

    assert result["intent"] == "knowledge"
    assert result["selected_agents"] == ["knowledge"]
    assert result["knowledge_result"]["status"] == "success"
    assert result["final_result"]["status"] == "success"
    assert result["final_result"]["agent_results"][0]["agent"] == "knowledge"


@pytest.mark.asyncio
async def test_inventory_and_knowledge_agents_run_together():
    graph = create_test_graph(
        supervisor=FakeSupervisor("mixed", ["inventory", "knowledge"])
    )

    state = create_initial_state(
        create_test_context(
            "Check inventory and explain the stock adjustment procedure."
        )
    )

    result = await run_graph(graph, state)

    assert result["intent"] == "mixed"
    assert set(result["selected_agents"]) == {
        "inventory",
        "knowledge",
    }
    assert result["inventory_result"]["status"] == "success"
    assert result["knowledge_result"]["status"] == "success"
    assert len(result["final_result"]["agent_results"]) == 2
    assert len(result["final_result"]["evidence"]) == 2


@pytest.mark.asyncio
async def test_approval_status_request_routes_to_read_only_approvals_agent():
    graph = create_test_graph(supervisor=FakeSupervisor("approvals", ["approvals"]))
    state = create_initial_state(
        create_test_context("What is the status of my approval requests?")
    )

    result = await run_graph(graph, state)

    assert result["intent"] == "approvals"
    assert result["selected_agents"] == ["approvals"]
    assert result["approvals_result"]["status"] == "success"
    assert result["final_result"]["agent_results"][0]["agent"] == "approvals"

@pytest.mark.asyncio
async def test_inventory_and_approvals_agents_run_together():
    graph = create_test_graph(
        supervisor=FakeSupervisor("mixed", ["inventory", "approvals"])
    )

    state = create_initial_state(
        create_test_context(
            "Check stock for SKU SKU-0001 at warehouse code WH-PUN-01 "
            "and show my approvals."
        )
    )

    result = await run_graph(graph, state)

    assert result["intent"] == "mixed"
    assert set(result["selected_agents"]) == {
        "inventory",
        "approvals",
    }

    assert result["inventory_result"]["status"] == "success"
    assert result["approvals_result"]["status"] == "success"

    assert result["final_result"]["status"] == "success"
    assert len(result["final_result"]["agent_results"]) == 2
    assert len(result["final_result"]["evidence"]) == 2


def test_graph_dispatch_deduplicates_selected_agents():
    state = {
        "selected_agents": [
            "inventory",
            "inventory",
            "knowledge",
            "inventory",
            "order",
        ]
    }

    sends = dispatch_selected_agents(state)

    assert [send.node for send in sends] == [
        "inventory",
        "knowledge",
        "order",
    ]


def test_response_consolidation_deduplicates_results_evidence_and_errors():
    evidence_item = {
        "source": "test.inventory",
        "description": "Inventory test evidence.",
        "data": {"sku": "SKU-0001"},
    }

    state = {
        "selected_agents": ["inventory", "inventory"],
        "inventory_result": {
            "status": "success",
            "summary": "Inventory investigation completed.",
            "data": {"sku": "SKU-0001"},
        },
        "evidence": [
            evidence_item,
            evidence_item.copy(),
        ],
        "errors": [
            "Inventory lookup warning.",
            "Inventory lookup warning.",
        ],
    }

    result = consolidate_agent_outputs(state)

    assert result["status"] == "success"
    assert len(result["agent_results"]) == 1
    assert result["answer"].count("Inventory (success)") == 1
    assert len(result["evidence"]) == 1
    assert result["errors"] == ["Inventory lookup warning."]
