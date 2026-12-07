
import pytest
from pydantic import SecretStr

from eval.rag.database import get_eval_database_url
from voiceops.config import Settings


def make_settings(eval_url: str | None = None) -> Settings:
    return Settings(
        _env_file=None,
        voiceops_eval_database_url=(
            SecretStr(eval_url) if eval_url is not None else None
        ),
    )


def test_accepts_only_the_dedicated_evaluation_database():
    database_url = (
        "postgresql+asyncpg://eval_user:eval_password@localhost:5432/voiceops_eval"
    )

    result = get_eval_database_url(make_settings(database_url))

    assert result == database_url


def test_rejects_missing_evaluation_database_url():
    settings = make_settings()

    with pytest.raises(ValueError, match="VOICEOPS_EVAL_DATABASE_URL is required"):
        get_eval_database_url(settings)


def test_rejects_production_database_name():
    settings = make_settings(
        "postgresql+asyncpg://app_user:password@localhost:5432/voiceops"
    )

    with pytest.raises(ValueError, match="must be named 'voiceops_eval'"):
        get_eval_database_url(settings)


def test_rejects_any_other_database_name():
    settings = make_settings(
        "postgresql+asyncpg://eval_user:password@localhost:5432/test_db"
    )

    with pytest.raises(ValueError, match="must be named 'voiceops_eval'"):
        get_eval_database_url(settings)


def test_rejects_invalid_database_url():
    settings = make_settings("not-a-valid-database-url")

    with pytest.raises(ValueError, match="VOICEOPS_EVAL_DATABASE_URL is invalid"):
        get_eval_database_url(settings)


def test_rejects_empty_evaluation_database_url():
    settings = make_settings("   ")

    with pytest.raises(ValueError, match="cannot be empty"):
        get_eval_database_url(settings)


def test_create_eval_engine_rejects_production_database_before_engine_creation(
    monkeypatch,
):
    import eval.rag.database as database_module

    def fail_if_engine_is_created(*args, **kwargs):
        raise AssertionError("Engine must not be created for an unsafe URL.")

    monkeypatch.setattr(
        database_module,
        "create_async_engine",
        fail_if_engine_is_created,
    )

    settings = make_settings(
        "postgresql+asyncpg://app_user:password@localhost:5432/voiceops"
    )

    with pytest.raises(ValueError, match="must be named 'voiceops_eval'"):
        database_module.create_eval_engine(settings)
