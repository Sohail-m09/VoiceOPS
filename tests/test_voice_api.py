from types import SimpleNamespace
from uuid import UUID

import jwt
import pytest
from fastapi.testclient import TestClient
from pydantic import SecretStr

from voiceops.api.v1.dependencies import get_current_user
from voiceops.config import Settings
from voiceops.main import app

TEST_USER_ID = UUID("00000000-0000-0000-0000-000000000001")


@pytest.fixture
def voice_client():
    test_user = SimpleNamespace(
        id=TEST_USER_ID,
        role="admin",
        is_active=True,
    )

    app.dependency_overrides[get_current_user] = lambda: test_user

    with TestClient(app) as test_client:
        yield test_client

    app.dependency_overrides.pop(get_current_user, None)


def test_create_voice_token_returns_scoped_token(voice_client, monkeypatch):
    from voiceops.api.v1 import router as router_module

    settings = Settings(
        _env_file=None,
        livekit_url="wss://test-project.livekit.cloud",
        livekit_api_key=SecretStr("test-api-key"),
        livekit_api_secret=SecretStr("test-api-secret"),
    )

    monkeypatch.setattr(
        router_module,
        "get_settings",
        lambda: settings,
    )

    response = voice_client.post("/api/v1/voice/token")

    assert response.status_code == 201

    data = response.json()

    assert data["server_url"] == "wss://test-project.livekit.cloud"
    assert data["participant_identity"] == f"user-{TEST_USER_ID}"
    assert data["room_name"].startswith("voiceops-")
    assert data["ttl_seconds"] == 600
    assert data["participant_token"]

    claims = jwt.decode(
        data["participant_token"],
        options={"verify_signature": False},
    )

    assert claims["iss"] == "test-api-key"
    assert claims["sub"] == f"user-{TEST_USER_ID}"
    assert claims["video"]["room"] == data["room_name"]
    assert claims["video"]["roomJoin"] is True
    assert claims["video"]["canPublish"] is True
    assert claims["video"]["canSubscribe"] is True
    assert claims["video"]["canPublishData"] is False
    assert claims["exp"] - claims["nbf"] == 600

    assert "test-api-secret" not in response.text


def test_create_voice_token_fails_when_livekit_is_not_configured(
    voice_client,
    monkeypatch,
):
    from voiceops.api.v1 import router as router_module

    settings = Settings(_env_file=None)

    monkeypatch.setattr(
        router_module,
        "get_settings",
        lambda: settings,
    )

    response = voice_client.post("/api/v1/voice/token")

    assert response.status_code == 503
    assert response.json()["detail"] == "LiveKit is not configured."
