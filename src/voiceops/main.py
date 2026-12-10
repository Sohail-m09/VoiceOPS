import logging

from fastapi import FastAPI
from pydantic import BaseModel

from voiceops import __version__
from voiceops.api.v1.approvals import approvals_router
from voiceops.api.v1.router import (
    auth_router,
    voice_internal_router,
)
from voiceops.api.v1.router import (
    router as api_router,
)
from voiceops.config import get_settings
from voiceops.harness.logging_manager import configure_logging
from voiceops.observability.tracing import configure_tracing

configure_logging(get_settings().log_level)
configure_tracing()

logger = logging.getLogger(__name__)


app = FastAPI(
    title="VoiceOps",
    description="Voice-enabled Agentic AI for Warehouse and Supply Chain Operations",
    version=__version__,
)

app.include_router(api_router, prefix="/api/v1")
app.include_router(auth_router, prefix="/api/v1")
app.include_router(voice_internal_router, prefix="/api/v1")
app.include_router(approvals_router, prefix="/api/v1")


class HealthResponse(BaseModel):
    status: str
    version: str
    environment: str


@app.get("/health")
async def health() -> HealthResponse:
    logger.debug("Health check requested")
    settings = get_settings()
    return HealthResponse(
        status="ok",
        version=__version__,
        environment=settings.app_env,
    )
