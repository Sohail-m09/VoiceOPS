
from uuid import uuid4

import pytest

from voiceops.agents.state import create_initial_state
from voiceops.agents.supervisor import SupervisorAgent
from voiceops.harness.context_manager import ExecutionContext


@pytest.fixture
def supervisor():
    return SupervisorAgent()


def create_state(request_text: str):
    context = ExecutionContext(
        user_id=uuid4(),
        user_role="operator",
        request_text=request_text,
    )

    return create_initial_state(context)


def test_inventory_request(supervisor):
    intent, agents = supervisor.classify_request(
        "Check inventory availability for product P-101"
    )

    assert intent == "inventory"
    assert agents == ["inventory"]


def test_order_request(supervisor):
    intent, agents = supervisor.classify_request(
        "Find order ORD-1052"
    )

    assert intent == "order"
    assert agents == ["order"]


def test_shipment_request(supervisor):
    intent, agents = supervisor.classify_request(
        "Track shipment SHP-1052"
    )

    assert intent == "shipment"
    assert agents == ["shipment"]


def test_delayed_order_selects_order_and_shipment(supervisor):
    intent, agents = supervisor.classify_request(
        "Why is order ORD-1052 delayed?"
    )

    assert intent == "mixed"
    assert agents == ["order", "shipment"]


def test_multiple_domains_select_multiple_agents(supervisor):
    intent, agents = supervisor.classify_request(
        "Check inventory stock and pending deliveries"
    )

    assert intent == "mixed"
    assert agents == ["inventory", "shipment"]


def test_unknown_request_selects_no_agents(supervisor):
    intent, agents = supervisor.classify_request(
        "Hello, how are you?"
    )

    assert intent == "unknown"
    assert agents == []


@pytest.mark.parametrize(
    "request_text",
    ["", "   "],
)
def test_empty_request_is_unknown(supervisor, request_text):
    intent, agents = supervisor.classify_request(request_text)

    assert intent == "unknown"
    assert agents == []


def test_supervisor_run_returns_state_updates(supervisor):
    state = create_state("Find order ORD-1052")

    result = supervisor.run(state)

    assert result == {
        "intent": "order",
        "selected_agents": ["order"],
    }


def test_supervisor_does_not_modify_original_state(supervisor):
    state = create_state("Check inventory")

    original_intent = state["intent"]
    original_agents = state["selected_agents"].copy()

    supervisor.run(state)

    assert state["intent"] == original_intent
    assert state["selected_agents"] == original_agents


def test_sop_request_routes_to_knowledge(supervisor):
    intent, agents = supervisor.classify_request(
        "Explain the procedure for reporting damaged inventory."
    )

    assert intent == "knowledge"
    assert agents == ["knowledge"]


def test_policy_request_routes_to_knowledge(supervisor):
    intent, agents = supervisor.classify_request(
        "What is the warehouse policy for stock adjustments?"
    )

    assert intent == "knowledge"
    assert agents == ["knowledge"]


def test_inventory_and_sop_request_routes_to_both(supervisor):
    intent, agents = supervisor.classify_request(
        "Check inventory and explain the stock adjustment procedure."
    )

    assert intent == "mixed"
    assert agents == ["inventory", "knowledge"]


@pytest.mark.parametrize(
    "request_text",
    [
        "What should an operator do after discovering damaged goods?",
        "What should happen if the ordered product is unavailable in inventory?",
        "Can an operator directly adjust inventory quantities after finding a mismatch?",
    ],
)
def test_natural_language_procedural_questions_route_to_knowledge(
    supervisor,
    request_text,
):
    intent, agents = supervisor.classify_request(request_text)

    assert intent == "knowledge"
    assert agents == ["knowledge"]


@pytest.mark.parametrize(
    "request_text",
    [
        "What is the status of my approval requests?",
        "Are there any pending approvals?",
        "Has my transfer order approval been executed?",
    ],
)
def test_approval_status_requests_route_to_approvals_agent(
    supervisor,
    request_text,
):
    intent, agents = supervisor.classify_request(request_text)

    assert intent == "approvals"
    assert agents == ["approvals"]

@pytest.mark.parametrize(
    "request_text",
    [
        "Who gives approval for stock adjustments?",
        "Who approves stock adjustments?",
        "Who approves purchase orders?",
        "Who approves shipments?",
        "Who approves transfer orders?",
        "Who approves order cancellations?",
        "Who is responsible for approving shipments?",
        "Who can approve inventory adjustments?",
        "Who signs off on shipment dispatch?",
        "What approval is needed to adjust stock?",
    ],
)
def test_approval_authority_questions_route_to_knowledge(
    supervisor,
    request_text,
):
    intent, agents = supervisor.classify_request(request_text)

    assert intent == "knowledge"
    assert agents == ["knowledge"]


def test_authority_question_with_operational_action_keeps_both(supervisor):
    intent, agents = supervisor.classify_request(
        "Check stock for SKU SKU-0001 at warehouse code WH-PUN-01 "
        "and who approves stock adjustments?"
    )

    assert intent == "mixed"
    assert agents == ["inventory", "knowledge"]

def test_order_status_and_approval_authority_request_routes_to_both(
    supervisor,
):
    intent, agents = supervisor.classify_request(
        "What is the status of order ORD-1001? "
        "Who approves purchase orders?"
    )

    assert intent == "mixed"
    assert agents == ["order", "knowledge"]


@pytest.mark.parametrize(
    ("request_text", "expected_agents"),
    [
        (
            "Check stock for SKU SKU-0001 at warehouse WH-PUN-01 "
            "and who approves purchase orders?",
            ["inventory", "knowledge"],
        ),
        (
            "Track shipment SHP-1001 and who approves purchase orders?",
            ["shipment", "knowledge"],
        ),
        (
            "Who approves purchase orders and check stock for SKU SKU-0001?",
            ["inventory", "knowledge"],
        ),
        (
            "Check stock for SKU SKU-0001 and who approves purchase orders and shipments?",
            ["inventory", "knowledge"],
        ),
    ],
)
def test_authority_nouns_do_not_trigger_unrequested_specialists(
    supervisor,
    request_text,
    expected_agents,
):
    intent, agents = supervisor.classify_request(request_text)

    assert intent == "mixed"
    assert agents == expected_agents


@pytest.mark.parametrize(
    "request_text",
    [
        "Show my pending approvals.",
        "Show my approvals",
        "What is the status of my approval requests?",
    ],
)
def test_approval_status_requests_still_route_to_approvals_only(
    supervisor,
    request_text,
):
    intent, agents = supervisor.classify_request(request_text)

    assert intent == "approvals"
    assert agents == ["approvals"]


def test_inventory_and_approval_status_request_routes_to_both(
    supervisor,
):
    intent, agents = supervisor.classify_request(
        "Check stock for SKU SKU-0001 at warehouse code WH-PUN-01 "
        "and show my approvals."
    )

    assert intent == "mixed"
    assert agents == ["inventory", "approvals"]


def test_transfer_order_approval_status_does_not_select_order_agent(
    supervisor,
):
    intent, agents = supervisor.classify_request(
        "Has my transfer order approval been executed?"
    )

    assert intent == "approvals"
    assert agents == ["approvals"]


@pytest.mark.parametrize(
    ("user_request", "expected"),
    [
        (
            "Explain the complete workflow from goods receiving to putaway in a warehouse.",
            ["knowledge"],
        ),
        (
            "Explain how warehouse employees should manage quarantined inventory"
            "and prevent its accidental dispatch.",
            ["knowledge"],
        ),
        (
            "Explain responsibilities of warehouse staff during order fulfillment and dispatch.",
            ["knowledge"],
        ),
        (
            "Describe the safety procedures for operating material handling equipment.",
            ["knowledge"],
        ),
        (
            "Explain the process for receiving damaged goods.",
            ["knowledge"],
        ),
        (
            "Check inventory stock and explain the stock adjustment procedure.",
            ["inventory", "knowledge"],
        ),
        (
            "What is the status of order ORD-1001? Who approves purchase orders?",
            ["order", "knowledge"],
        ),
        (
            "Why is order ORD-1052 delayed?",
            ["order", "shipment"],
        ),
        (
            "Track shipment SHP-1052",
            ["shipment"],
        ),
        (
            "Check inventory availability for product P-101",
            ["inventory"],
        ),
    ],
)
def test_supervisor_routes_knowledge_and_operational_requests(
    user_request,
    expected,
):
    supervisor = SupervisorAgent()

    _, selected_agents = supervisor.classify_request(user_request)

    assert selected_agents == expected
