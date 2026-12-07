
from sqlalchemy.engine import make_url
from sqlalchemy.exc import ArgumentError
from sqlalchemy.ext.asyncio import AsyncEngine, create_async_engine

from voiceops.config import Settings

EXPECTED_DATABASE_NAME = "voiceops_eval"


def get_eval_database_url(settings: Settings) -> str:
    """Return the evaluation DB URL only when it targets the isolated eval DB."""
    secret_url = settings.voiceops_eval_database_url

    if secret_url is None:
        raise ValueError(
            "VOICEOPS_EVAL_DATABASE_URL is required. "
            "The evaluation runner will not use DATABASE_URL."
        )

    raw_url = secret_url.get_secret_value().strip()

    if not raw_url:
        raise ValueError("VOICEOPS_EVAL_DATABASE_URL cannot be empty.")

    try:
        parsed_url = make_url(raw_url)
    except ArgumentError as exc:
        raise ValueError("VOICEOPS_EVAL_DATABASE_URL is invalid.") from exc

    if parsed_url.database != EXPECTED_DATABASE_NAME:
        raise ValueError(
            f"Evaluation database must be named '{EXPECTED_DATABASE_NAME}'. "
            "Refusing to connect to any other database."
        )

    return raw_url


def create_eval_engine(settings: Settings) -> AsyncEngine:
    """Create an engine only after validating the dedicated evaluation URL."""
    database_url = get_eval_database_url(settings)

    return create_async_engine(
        database_url,
        pool_pre_ping=True,
    )
