
import json
from types import SimpleNamespace
from uuid import uuid4

import pytest

from voiceops.agents.state import create_initial_state
from voiceops.agents.supervisor import SupervisorAgent
from voiceops.harness.context_manager import ExecutionContext


class FakeGeminiModels:
    """Simulates Gemini's asynchronous generate_content response."""

    def __init__(self, response=None, error=None):
        self.response = response
        self.error = error
        self.last_request = None

    async def generate_content(self, **kwargs):
        self.last_request = kwargs

        if self.error is not None:
            raise self.error

        return SimpleNamespace(
            text=json.dumps(self.response)
        )


@pytest.fixture
def make_supervisor():
    """Create a Supervisor with a mocked Gemini client."""

    def _make_supervisor(
        selected_agents=None,
        confidence=0.95,
        needs_clarification=False,
        error=None,
    ):
        response = {
            "selected_agents": selected_agents or [],
            "confidence": confidence,
            "needs_clarification": needs_clarification,
        }

        models = FakeGeminiModels(
            response=response,
            error=error,
        )

        client = SimpleNamespace(
            aio=SimpleNamespace(models=models)
        )

        supervisor = SupervisorAgent(
            client=client,
            model="gemini-test-model",
        )

        return supervisor, models

    return _make_supervisor


def create_state(request_text: str):
    context = ExecutionContext(
        user_id=uuid4(),
        user_role="operator",
        request_text=request_text,
    )

    return create_initial_state(context)


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("request_text", "expected_agents"),
    [
        (
            "Check inventory availability for product P-101",
            ["inventory"],
        ),
        (
            "Find order ORD-1052",
            ["order"],
        ),
        (
            "Track shipment SHP-1052",
            ["shipment"],
        ),
        (
            "Why is order ORD-1052 delayed?",
            ["order", "shipment"],
        ),
        (
            "Check inventory stock and pending deliveries",
            ["inventory", "shipment"],
        ),
        (
            "Explain the procedure for reporting damaged inventory.",
            ["knowledge"],
        ),
        (
            "What is the warehouse policy for stock adjustments?",
            ["knowledge"],
        ),
        (
            "What should staff do when goods arrive damaged?",
            ["knowledge"],
        ),
        (
            "How should warehouse employees handle quarantined stock?",
            ["knowledge"],
        ),
        (
            "Who approves stock adjustments?",
            ["knowledge"],
        ),
        (
            "Show my pending approvals",
            ["approvals"],
        ),
        (
            "What is the status of my approval requests?",
            ["approvals"],
        ),
        (
            "Explain dispatch procedures and track SHP-1052",
            ["knowledge", "shipment"],
        ),
        (
            "Check stock and explain the stock adjustment procedure.",
            ["inventory", "knowledge"],
        ),
    ],
)
async def test_semantic_classification(
    make_supervisor,
    request_text,
    expected_agents,
):
    supervisor, _ = make_supervisor(
        selected_agents=expected_agents,
    )

    intent, agents = await supervisor.classify_request(request_text)

    assert agents == expected_agents

    if not expected_agents:
        assert intent == "unknown"
    elif len(expected_agents) > 1:
        assert intent == "mixed"
    else:
        assert intent == expected_agents[0]


@pytest.mark.asyncio
async def test_unknown_request_selects_no_agents(make_supervisor):
    supervisor, _ = make_supervisor(selected_agents=[])

    intent, agents = await supervisor.classify_request(
        "Hello, how are you?"
    )

    assert intent == "unknown"
    assert agents == []


@pytest.mark.asyncio
@pytest.mark.parametrize("request_text", ["", "   "])
async def test_empty_request_is_unknown(make_supervisor, request_text):
    supervisor, models = make_supervisor(
        selected_agents=["knowledge"],
    )

    intent, agents = await supervisor.classify_request(request_text)

    assert intent == "unknown"
    assert agents == []
    assert models.last_request is None


@pytest.mark.asyncio
async def test_low_confidence_returns_unknown(make_supervisor):
    supervisor, _ = make_supervisor(
        selected_agents=["inventory"],
        confidence=0.40,
    )

    intent, agents = await supervisor.classify_request(
        "Check stock for P-101"
    )

    assert intent == "unknown"
    assert agents == []


@pytest.mark.asyncio
async def test_clarification_request_returns_unknown(make_supervisor):
    supervisor, _ = make_supervisor(
        selected_agents=[],
        needs_clarification=True,
    )

    intent, agents = await supervisor.classify_request(
        "Check that for me"
    )

    assert intent == "unknown"
    assert agents == []


@pytest.mark.asyncio
async def test_duplicate_agents_are_removed(make_supervisor):
    supervisor, _ = make_supervisor(
        selected_agents=["inventory", "knowledge", "inventory"],
    )

    intent, agents = await supervisor.classify_request(
        "Check stock and explain inventory procedures"
    )

    assert intent == "mixed"
    assert agents == ["inventory", "knowledge"]


@pytest.mark.asyncio
async def test_invalid_agent_is_rejected(make_supervisor):
    supervisor, _ = make_supervisor(
        selected_agents=["inventory", "unknown_agent"],
    )

    with pytest.raises(Exception):
        await supervisor.classify_request("Check stock")


@pytest.mark.asyncio
async def test_malformed_json_is_rejected(make_supervisor):
    supervisor, models = make_supervisor(
        selected_agents=["inventory"],
    )

    models.response = None

    async def malformed_response(**kwargs):
        return SimpleNamespace(text="This is not JSON")

    models.generate_content = malformed_response

    with pytest.raises(json.JSONDecodeError):
        await supervisor.classify_request("Check stock")


@pytest.mark.asyncio
async def test_gemini_failure_returns_safe_fallback(make_supervisor):
    supervisor, _ = make_supervisor(
        error=RuntimeError("Gemini unavailable"),
    )

    state = create_state("Check stock for P-101")

    result = await supervisor.run(state)

    assert result["intent"] == "unknown"
    assert result["selected_agents"] == []
    assert result["errors"]


@pytest.mark.asyncio
async def test_supervisor_run_returns_state_updates(make_supervisor):
    supervisor, _ = make_supervisor(
        selected_agents=["order"],
    )

    state = create_state("Find order ORD-1052")

    result = await supervisor.run(state)

    assert result == {
        "intent": "order",
        "selected_agents": ["order"],
    }


@pytest.mark.asyncio
async def test_supervisor_does_not_modify_original_state(make_supervisor):
    supervisor, _ = make_supervisor(
        selected_agents=["inventory"],
    )

    state = create_state("Check inventory")

    original_intent = state["intent"]
    original_agents = state["selected_agents"].copy()

    await supervisor.run(state)

    assert state["intent"] == original_intent
    assert state["selected_agents"] == original_agents


@pytest.mark.asyncio
async def test_supervisor_uses_configured_model(make_supervisor):
    supervisor, models = make_supervisor(
        selected_agents=["shipment"],
    )

    await supervisor.classify_request("Track shipment SHP-1052")

    assert models.last_request["model"] == "gemini-test-model"
    assert models.last_request["config"]["temperature"] == 0.0
    assert (
        models.last_request["config"]["response_mime_type"]
        == "application/json"
    )
