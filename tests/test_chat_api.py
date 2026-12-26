from types import SimpleNamespace
from unittest.mock import AsyncMock, Mock
from uuid import UUID

import pytest
from fastapi.testclient import TestClient
from fastmcp import FastMCP

from voiceops.api.v1.dependencies import get_current_user
from voiceops.database.connection import get_db
from voiceops.main import app
from voiceops.services.exceptions import NotFoundError

TEST_USER_ID = UUID("00000000-0000-0000-0000-000000000001")
CONVERSATION_ID = UUID("00000000-0000-0000-0000-000000000002")


class FakeGraph:
    """Small graph substitute for API tests."""

    def __init__(
        self,
        should_fail: bool = False,
        expected_request_text: str = (
            "Check stock for SKU P-101 at warehouse PUN-01."
        ),
        expected_resolved_request: str = (
            "Check stock for SKU P-101 at warehouse PUN-01."
        ),
    ):
        self.should_fail = should_fail
        self.expected_request_text = expected_request_text
        self.expected_resolved_request = expected_resolved_request

    async def ainvoke(self, state, config):
        if self.should_fail:
            raise RuntimeError("Simulated graph failure.")

        assert state["request_text"] == self.expected_request_text
        assert state["resolved_request"] == self.expected_resolved_request
        assert config["configurable"]["thread_id"] == str(CONVERSATION_ID)

        return {
            "final_result": {
                "status": "success",
                "answer": "Inventory investigation completed.",
                "agent_results": [
                    {
                        "agent": "inventory",
                        "status": "success",
                        "summary": "Stock information retrieved.",
                        "data": {"available_quantity": 80},
                    }
                ],
                "evidence": [
                    {
                        "source": "inventory",
                        "description": "Inventory record",
                        "data": {"available_quantity": 80},
                    }
                ],
                "errors": [],
            }
        }


@pytest.fixture
def authenticated_client():
    test_user = SimpleNamespace(
        id=TEST_USER_ID,
        role="admin",
        is_active=True,
    )

    session = SimpleNamespace(
        commit=AsyncMock(),
        rollback=AsyncMock(),
    )

    async def override_get_db():
        yield session

    app.dependency_overrides[get_current_user] = lambda: test_user
    app.dependency_overrides[get_db] = override_get_db

    with TestClient(app) as test_client:
        test_client.db_session = session
        test_client.test_user = test_user
        yield test_client

    app.dependency_overrides.pop(get_current_user, None)
    app.dependency_overrides.pop(get_db, None)


def configure_chat_dependencies(
    monkeypatch,
    graph=None,
    resolution=None,
    history=None,
):
    from voiceops.api.v1 import router as router_module

    server = FastMCP(name="Chat API Test")

    conversation = SimpleNamespace(id=CONVERSATION_ID)

    monkeypatch.setattr(
        router_module,
        "create_conversation",
        AsyncMock(return_value=conversation),
    )

    monkeypatch.setattr(
        router_module,
        "get_conversation_history",
        AsyncMock(return_value=history or []),
    )

    monkeypatch.setattr(
        router_module,
        "save_conversation_message",
        AsyncMock(),
    )

    monkeypatch.setattr(
        router_module,
        "resolve_conversation_request",
        AsyncMock(
            return_value=resolution
            or {
                "resolved_request": (
                    "Check stock for SKU P-101 at warehouse PUN-01."
                ),
                "needs_clarification": False,
                "clarification_question": None,
            }
        ),
    )

    monkeypatch.setattr(
        router_module,
        "create_mcp_server",
        lambda context: server,
    )

    build_graph = Mock(return_value=graph or FakeGraph())

    monkeypatch.setattr(
        router_module,
        "build_agent_graph",
        build_graph,
    )

    return router_module

def configure_operator_user(authenticated_client):
    """Configure the test client as an operator with warehouse assignments."""

    authenticated_client.test_user.role = "operator"

    authenticated_client.db_session.scalars = AsyncMock(
        return_value=SimpleNamespace(
            all=Mock(
                return_value=[
                    UUID("00000000-0000-0000-0000-000000000010")
                ]
            )
        )
    )


def create_test_warehouses():
    """Create warehouse objects for clarification tests."""

    return [
        SimpleNamespace(
            id=UUID("00000000-0000-0000-0000-000000000010"),
            code="PUN-01",
            name="Pune Warehouse",
            city="Pune",
        ),
        SimpleNamespace(
            id=UUID("00000000-0000-0000-0000-000000000011"),
            code="MUM-01",
            name="Mumbai Warehouse",
            city="Mumbai",
        ),
    ]


def test_chat_endpoint_returns_agent_response(
    authenticated_client,
    monkeypatch,
):
    router_module = configure_chat_dependencies(monkeypatch)

    response = authenticated_client.post(
        "/api/v1/chat",
        json={"message": "Check stock for SKU P-101 at warehouse PUN-01."},
    )

    assert response.status_code == 200

    body = response.json()

    assert body["status"] == "success"
    assert body["answer"] == "Inventory investigation completed."
    assert body["agent_results"][0]["agent"] == "inventory"
    assert body["evidence"][0]["source"] == "inventory"
    assert body["errors"] == []
    assert body["request_id"]
    assert body["conversation_id"] == str(CONVERSATION_ID)
    assert body["clarification_required"] is False

    router_module.create_conversation.assert_awaited_once()
    assert router_module.save_conversation_message.await_count == 2
    authenticated_client.db_session.commit.assert_awaited()


def test_chat_endpoint_rejects_empty_message(authenticated_client):
    response = authenticated_client.post(
        "/api/v1/chat",
        json={"message": "   "},
    )

    assert response.status_code == 422


def test_chat_endpoint_rejects_extra_request_fields(
    authenticated_client,
):
    response = authenticated_client.post(
        "/api/v1/chat",
        json={
            "message": "Check inventory.",
            "user_role": "admin",
            "warehouse_ids": [],
        },
    )

    assert response.status_code == 422


def test_chat_endpoint_returns_generic_error_on_graph_failure(
    authenticated_client,
    monkeypatch,
):
    configure_chat_dependencies(
        monkeypatch,
        graph=FakeGraph(should_fail=True),
    )

    response = authenticated_client.post(
        "/api/v1/chat",
        json={"message": "Check stock for SKU P-101 at warehouse PUN-01."},
    )

    assert response.status_code == 500
    assert response.json()["detail"] == (
        "The chat request could not be completed."
    )

    authenticated_client.db_session.rollback.assert_awaited()


def test_chat_endpoint_returns_clarification_without_running_graph(
    authenticated_client,
    monkeypatch,
):

    router_module = configure_chat_dependencies(
        monkeypatch,
        resolution={
            "resolved_request": None,
            "needs_clarification": True,
            "clarification_question": "Which shipment are you referring to?",
        },
    )

    response = authenticated_client.post(
        "/api/v1/chat",
        json={"message": "Where is it?"},
    )

    assert response.status_code == 200

    body = response.json()

    assert body["clarification_required"] is True
    assert body["status"] == "not_required"
    assert body["answer"] == "Which shipment are you referring to?"
    assert body["agent_results"] == []
    assert body["evidence"] == []

    router_module.build_agent_graph.assert_not_called()
    assert router_module.save_conversation_message.await_count == 2


def test_operator_with_one_warehouse_uses_it_automatically(
    authenticated_client,
    monkeypatch,
):
    router_module = configure_chat_dependencies(
        monkeypatch,
        graph=FakeGraph(
            expected_request_text="Check stock for SKU P-101.",
            expected_resolved_request=(
                "Check stock for SKU P-101. at warehouse code PUN-01"
            ),
        ),
        resolution={
            "resolved_request": "Check stock for SKU P-101.",
            "needs_clarification": False,
            "clarification_question": None,
        },
    )

    configure_operator_user(authenticated_client)

    warehouses = create_test_warehouses()[:1]

    get_warehouses = AsyncMock(return_value=warehouses)
    monkeypatch.setattr(
        router_module,
        "get_available_warehouses",
        get_warehouses,
    )

    response = authenticated_client.post(
        "/api/v1/chat",
        json={"message": "Check stock for SKU P-101."},
    )

    assert response.status_code == 200
    assert response.json()["status"] == "success"
    assert response.json()["clarification_required"] is False

    get_warehouses.assert_awaited_once()
    router_module.build_agent_graph.assert_called_once()


def test_operator_with_multiple_warehouses_is_asked_to_choose(
    authenticated_client,
    monkeypatch,
):
    router_module = configure_chat_dependencies(
        monkeypatch,
        resolution={
            "resolved_request": "Check stock for SKU P-101.",
            "needs_clarification": False,
            "clarification_question": None,
        },
    )

    configure_operator_user(authenticated_client)

    warehouses = create_test_warehouses()

    monkeypatch.setattr(
        router_module,
        "get_available_warehouses",
        AsyncMock(return_value=warehouses),
    )

    response = authenticated_client.post(
        "/api/v1/chat",
        json={"message": "Check stock for SKU P-101."},
    )

    assert response.status_code == 200

    body = response.json()

    assert body["clarification_required"] is True
    assert body["status"] == "not_required"
    assert "PUN-01" in body["answer"]
    assert "MUM-01" in body["answer"]

    router_module.build_agent_graph.assert_not_called()

    saved_assistant_message = (
        router_module.save_conversation_message.await_args_list[-1]
    )

    assert "[[VOICEOPS_PENDING_WAREHOUSE:" in (
        saved_assistant_message.kwargs["content"]
    )


def test_operator_without_warehouses_receives_error(
    authenticated_client,
    monkeypatch,
):
    router_module = configure_chat_dependencies(
        monkeypatch,
        resolution={
            "resolved_request": "Check stock for SKU P-101.",
            "needs_clarification": False,
            "clarification_question": None,
        },
    )

    configure_operator_user(authenticated_client)

    monkeypatch.setattr(
        router_module,
        "get_available_warehouses",
        AsyncMock(return_value=[]),
    )

    response = authenticated_client.post(
        "/api/v1/chat",
        json={"message": "Check stock for SKU P-101."},
    )

    assert response.status_code == 200

    body = response.json()

    assert body["status"] == "failed"
    assert body["clarification_required"] is False
    assert "no active warehouses" in body["answer"].lower()
    assert body["errors"] == ["No active warehouse is available."]

    router_module.build_agent_graph.assert_not_called()


def test_valid_warehouse_selection_resumes_original_request(
    authenticated_client,
    monkeypatch,
):
    from voiceops.api.v1 import router as router_module

    original_request = "Check stock for SKU P-101."

    pending_message = router_module.attach_pending_warehouse_metadata(
        "Which warehouse should I check?",
        original_request,
    )

    previous_history = [
        SimpleNamespace(
            role="assistant",
            content=pending_message,
        )
    ]

    router_module = configure_chat_dependencies(
        monkeypatch,
        graph=FakeGraph(
            expected_request_text="PUN-01",
            expected_resolved_request=(
                "Check stock for SKU P-101. at warehouse code PUN-01"
            ),
        ),
        history=previous_history,
    )

    configure_operator_user(authenticated_client)

    monkeypatch.setattr(
        router_module,
        "get_available_warehouses",
        AsyncMock(return_value=create_test_warehouses()),
    )

    response = authenticated_client.post(
        "/api/v1/chat",
        json={
            "message": "PUN-01",
            "conversation_id": str(CONVERSATION_ID),
        },
    )

    assert response.status_code == 200
    assert response.json()["status"] == "success"
    assert response.json()["clarification_required"] is False

    router_module.resolve_conversation_request.assert_not_called()
    router_module.build_agent_graph.assert_called_once()


def test_invalid_warehouse_selection_requests_clarification_again(
    authenticated_client,
    monkeypatch,
):
    from voiceops.api.v1 import router as router_module

    original_request = "Check stock for SKU P-101."

    pending_message = router_module.attach_pending_warehouse_metadata(
        "Which warehouse should I check?",
        original_request,
    )

    previous_history = [
        SimpleNamespace(
            role="assistant",
            content=pending_message,
        )
    ]

    router_module = configure_chat_dependencies(
        monkeypatch,
        history=previous_history,
    )

    configure_operator_user(authenticated_client)

    monkeypatch.setattr(
        router_module,
        "get_available_warehouses",
        AsyncMock(return_value=create_test_warehouses()),
    )

    response = authenticated_client.post(
        "/api/v1/chat",
        json={
            "message": "Pune please",
            "conversation_id": str(CONVERSATION_ID),
        },
    )

    assert response.status_code == 200

    body = response.json()

    assert body["clarification_required"] is True
    assert body["status"] == "not_required"
    assert "PUN-01" in body["answer"]
    assert "MUM-01" in body["answer"]

    router_module.resolve_conversation_request.assert_not_called()
    router_module.build_agent_graph.assert_not_called()

    saved_assistant_message = (
        router_module.save_conversation_message.await_args_list[-1]
    )

    saved_content = saved_assistant_message.kwargs["content"]

    assert "[[VOICEOPS_PENDING_WAREHOUSE:" in saved_content
    assert original_request in router_module.decode_pending_warehouse_request(
        saved_content
    )["original_request"]


def test_warehouse_selection_accepts_code_without_separators():
    from voiceops.api.v1.router import extract_selected_warehouse_code

    warehouses = create_test_warehouses()

    result = extract_selected_warehouse_code(
        "Find stock for SKU P101 in warehouse MUM01.",
        warehouses,
    )

    assert result == "MUM-01"


def test_warehouse_selection_accepts_warehouse_name():
    from voiceops.api.v1.router import extract_selected_warehouse_code

    warehouses = create_test_warehouses()

    result = extract_selected_warehouse_code(
        "Please check the Mumbai warehouse.",
        warehouses,
    )

    assert result == "MUM-01"


def test_warehouse_selection_accepts_city_with_warehouse():
    from voiceops.api.v1.router import extract_selected_warehouse_code

    warehouses = create_test_warehouses()

    result = extract_selected_warehouse_code(
        "I mean the warehouse in Mumbai.",
        warehouses,
    )

    assert result == "MUM-01"


def test_warehouse_selection_rejects_city_without_warehouse():
    from voiceops.api.v1.router import extract_selected_warehouse_code

    warehouses = create_test_warehouses()

    result = extract_selected_warehouse_code(
        "Pune please.",
        warehouses,
    )

    assert result is None


def test_warehouse_selection_rejects_multiple_warehouses():
    from voiceops.api.v1.router import extract_selected_warehouse_code

    warehouses = create_test_warehouses()

    result = extract_selected_warehouse_code(
        "Check both PUN-01 and MUM-01.",
        warehouses,
    )

    assert result is None



def test_chat_endpoint_checks_existing_conversation_history(
    authenticated_client,
    monkeypatch,
):
    previous_history = [
        SimpleNamespace(
            role="user",
            content="Check shipment SHP-204.",
        ),
        SimpleNamespace(
            role="assistant",
            content="Shipment is in transit.",
        ),
    ]

    expected_history = [
        {
            "role": "user",
            "content": "Check shipment SHP-204.",
        },
        {
            "role": "assistant",
            "content": "Shipment is in transit.",
        },
    ]

    router_module = configure_chat_dependencies(
        monkeypatch,
        history=previous_history,
    )

    response = authenticated_client.post(
        "/api/v1/chat",
        json={
            "message": "Check stock for SKU P-101 at warehouse PUN-01.",
            "conversation_id": str(CONVERSATION_ID),
        },
    )

    assert response.status_code == 200

    router_module.create_conversation.assert_not_called()

    router_module.get_conversation_history.assert_awaited_once()

    router_module.resolve_conversation_request.assert_awaited_once_with(
        current_message="Check stock for SKU P-101 at warehouse PUN-01.",
        conversation_history=expected_history,
    )


def test_chat_endpoint_rejects_an_unowned_conversation(
    authenticated_client,
    monkeypatch,
):

    router_module = configure_chat_dependencies(monkeypatch)

    router_module.get_conversation_history.side_effect = NotFoundError(
        "Conversation was not found."
    )

    response = authenticated_client.post(
        "/api/v1/chat",
        json={
            "message": "Where is it?",
            "conversation_id": str(CONVERSATION_ID),
        },
    )

    assert response.status_code == 404
    assert response.json()["detail"] == "Conversation was not found."

    router_module.resolve_conversation_request.assert_not_called()
    router_module.build_agent_graph.assert_not_called()


def test_chat_endpoint_requires_authentication():
    # Remove any existing authentication override.
    app.dependency_overrides.pop(get_current_user, None)

    session = SimpleNamespace(
        commit=AsyncMock(),
        rollback=AsyncMock(),
    )

    async def override_get_db():
        yield session

    app.dependency_overrides[get_db] = override_get_db

    try:
        with TestClient(app) as test_client:
            response = test_client.post(
                "/api/v1/chat",
                json={"message": "Check inventory."},
            )

        assert response.status_code == 401

    finally:
        app.dependency_overrides.pop(get_db, None)
        app.dependency_overrides.pop(get_current_user, None)


def test_transcribe_endpoint_returns_transcript(
    authenticated_client,
    monkeypatch,
):
    from voiceops.api.v1 import router as router_module

    mock_transcription = AsyncMock(
        return_value="Check stock for product P-101."
    )

    monkeypatch.setattr(
        router_module,
        "transcribe_audio",
        mock_transcription,
    )

    wav_bytes = b"RIFF\x24\x00\x00\x00WAVEfmt sample"

    response = authenticated_client.post(
        "/api/v1/transcribe",
        files={
            "audio": (
                "recording.wav",
                wav_bytes,
                "audio/wav",
            )
        },
    )

    assert response.status_code == 200
    assert response.json() == {
        "transcript": "Check stock for product P-101."
    }

    mock_transcription.assert_awaited_once_with(
        audio_bytes=wav_bytes,
        mime_type="audio/wav",
    )


def test_transcribe_endpoint_rejects_unsupported_audio(
    authenticated_client,
    monkeypatch,
):
    from voiceops.api.v1 import router as router_module

    mock_transcription = AsyncMock()

    monkeypatch.setattr(
        router_module,
        "transcribe_audio",
        mock_transcription,
    )

    response = authenticated_client.post(
        "/api/v1/transcribe",
        files={
            "audio": (
                "recording.mp3",
                b"sample-audio",
                "audio/mpeg",
            )
        },
    )

    assert response.status_code == 415
    mock_transcription.assert_not_awaited()
