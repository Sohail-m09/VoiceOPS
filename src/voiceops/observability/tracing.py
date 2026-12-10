import logging
import os
from contextvars import ContextVar, Token

from voiceops.config import get_settings

logger = logging.getLogger(__name__)

_trace_channel: ContextVar[str] = ContextVar(
    "voiceops_trace_channel",
    default="text",
)


def configure_tracing() -> None:
    """Configure LangSmith tracing from VoiceOps settings."""

    settings = get_settings()

    if not settings.langsmith_tracing:
        os.environ["LANGSMITH_TRACING"] = "false"
        logger.info("LangSmith tracing is disabled.")
        return

    if settings.langsmith_api_key is None:
        raise ValueError(
            "LANGSMITH_TRACING is enabled, but LANGSMITH_API_KEY is not configured."
        )

    api_key = settings.langsmith_api_key.get_secret_value().strip()
    if not api_key:
        raise ValueError(
            "LANGSMITH_TRACING is enabled, but LANGSMITH_API_KEY is empty."
        )

    os.environ["LANGSMITH_TRACING"] = "true"
    os.environ["LANGSMITH_API_KEY"] = api_key
    os.environ["LANGSMITH_PROJECT"] = settings.langsmith_project

    logger.info(
        "LangSmith tracing is enabled. Project=%s",
        settings.langsmith_project,
    )


def set_trace_channel(channel: str) -> Token[str]:
    """Set the channel for the current request and return its reset token."""

    return _trace_channel.set(channel)


def reset_trace_channel(token: Token[str]) -> None:
    """Restore the previous channel after the request finishes."""

    _trace_channel.reset(token)


def get_trace_channel() -> str:
    """Return the channel associated with the current request."""

    return _trace_channel.get()
