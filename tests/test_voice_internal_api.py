
from types import SimpleNamespace
from unittest.mock import AsyncMock, Mock
from uuid import UUID, uuid4

import pytest
from fastapi.testclient import TestClient
from pydantic import SecretStr

from voiceops.config import Settings
from voiceops.database.connection import get_db
from voiceops.main import app
from voiceops.schemas.chat import ChatResponse

TEST_USER_ID = UUID("00000000-0000-0000-0000-000000000001")
TEST_ROOM = "voiceops-" + ("a" * 32)
TEST_IDENTITY = f"user-{TEST_USER_ID}"


@pytest.fixture
def internal_client(monkeypatch):
    from voiceops.api.v1 import router as router_module

    test_user = SimpleNamespace(
        id=TEST_USER_ID,
        role="admin",
        is_active=True,
    )

    settings = Settings(
        _env_file=None,
        livekit_url="wss://test-project.livekit.cloud",
        livekit_api_key=SecretStr("test-api-key"),
        livekit_api_secret=SecretStr("test-api-secret"),
        voice_worker_secret=SecretStr("test-worker-secret"),
    )

    session = SimpleNamespace(
        add=Mock(),
        flush=AsyncMock(),
        commit=AsyncMock(),
        rollback=AsyncMock(),
    )

    monkeypatch.setattr(
        router_module,
        "get_settings",
        lambda: settings,
    )

    async def override_get_db():
        yield session

    app.dependency_overrides[get_db] = override_get_db

    with TestClient(app) as client:
        yield client, test_user, settings, router_module, session

    app.dependency_overrides.pop(get_db, None)


def install_livekit_mock(monkeypatch, identities):
    from voiceops.api.v1 import router as router_module

    class FakeRoomService:
        async def list_participants(self, request):
            assert request.room == TEST_ROOM

            return SimpleNamespace(
                participants=[
                    SimpleNamespace(identity=identity)
                    for identity in identities
                ]
            )

    class FakeLiveKitAPI:
        def __init__(self, **kwargs):
            assert kwargs["url"] == "wss://test-project.livekit.cloud"
            self.room = FakeRoomService()

        async def __aenter__(self):
            return self

        async def __aexit__(self, exc_type, exc_value, traceback):
            return False

    monkeypatch.setattr(
        router_module.api,
        "LiveKitAPI",
        FakeLiveKitAPI,
    )


def test_voice_internal_chat_reuses_authenticated_chat(
    internal_client,
    monkeypatch,
):
    client, test_user, settings, router_module, session = internal_client

    install_livekit_mock(monkeypatch, [TEST_IDENTITY])

    async def fake_get_by_id(self, user_id):
        assert user_id == TEST_USER_ID
        return test_user

    monkeypatch.setattr(
        router_module.UserRepository,
        "get_by_id",
        fake_get_by_id,
    )

    expected_response = ChatResponse(
        request_id=uuid4(),
        conversation_id=uuid4(),
        status="success",
        answer="There are 25 units available.",
        clarification_required=False,
        agent_results=[],
        evidence=[],
        errors=[],
    )

    chat_mock = AsyncMock(return_value=expected_response)

    monkeypatch.setattr(
        router_module,
        "chat",
        chat_mock,
    )

    response = client.post(
        "/api/v1/voice/internal/chat",
        headers={
            "X-Voice-Worker-Secret": settings.voice_worker_secret.get_secret_value(),
        },
        json={
            "room_name": TEST_ROOM,
            "participant_identity": TEST_IDENTITY,
            "message": "Check stock for SKU P101.",
            "conversation_id": None,
        },
    )

    assert response.status_code == 200
    assert response.json()["answer"] == "There are 25 units available."
    assert response.json()["conversation_id"] == str(
        expected_response.conversation_id
    )

    chat_mock.assert_awaited_once()

    assert chat_mock.await_args.kwargs["current_user"] is test_user
    assert chat_mock.await_args.kwargs["session"] is not None


def test_voice_internal_chat_rejects_invalid_worker_secret(
    internal_client,
):
    client, _, _, _, session = internal_client

    response = client.post(
        "/api/v1/voice/internal/chat",
        headers={
            "X-Voice-Worker-Secret": "incorrect-secret",
        },
        json={
            "room_name": TEST_ROOM,
            "participant_identity": TEST_IDENTITY,
            "message": "Check stock for SKU P101.",
        },
    )

    assert response.status_code == 401
    session.add.assert_called_once()
    session.flush.assert_awaited_once()
    session.commit.assert_awaited_once()

    audit_record = session.add.call_args.args[0]

    assert audit_record.action == "voice_worker_authentication_denied"
    assert audit_record.entity_type == "voice_worker"
    assert audit_record.actor_user_id is None
    assert "incorrect-secret" not in str(audit_record.details)


def test_voice_internal_chat_rejects_unconnected_participant(
    internal_client,
    monkeypatch,
):
    client, _, settings, _, session = internal_client

    install_livekit_mock(monkeypatch, [])

    response = client.post(
        "/api/v1/voice/internal/chat",
        headers={
            "X-Voice-Worker-Secret": settings.voice_worker_secret.get_secret_value(),
        },
        json={
            "room_name": TEST_ROOM,
            "participant_identity": TEST_IDENTITY,
            "message": "Check stock for SKU P101.",
        },
    )

    assert response.status_code == 403
    session.add.assert_called_once()
    session.flush.assert_awaited_once()
    session.commit.assert_awaited_once()

    audit_record = session.add.call_args.args[0]

    assert audit_record.action == "voice_participant_verification_denied"
    assert audit_record.entity_type == "voice_session"
    assert audit_record.entity_id == TEST_ROOM
    assert audit_record.actor_user_id is None
