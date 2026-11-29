
from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field, field_validator


class LiveKitTokenResponse(BaseModel):
    """Credentials returned to an authenticated VoiceOps voice client."""

    model_config = ConfigDict(extra="forbid")

    server_url: str
    room_name: str
    participant_identity: str
    participant_token: str
    ttl_seconds: int


class VoiceChatRequest(BaseModel):
    """A transcribed voice message submitted by the trusted LiveKit worker."""

    model_config = ConfigDict(extra="forbid")

    room_name: str = Field(min_length=1, max_length=128)
    participant_identity: str = Field(min_length=1, max_length=128)
    message: str = Field(min_length=1, max_length=4000)
    conversation_id: UUID | None = None

    @field_validator("message")
    @classmethod
    def validate_message(cls, value: str) -> str:
        value = value.strip()

        if not value:
            raise ValueError("Message cannot be empty.")

        return value
