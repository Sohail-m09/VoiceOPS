import logging

from fastapi import FastAPI, Request
from fastapi.middleware.cors import CORSMiddleware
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


settings = get_settings()

app = FastAPI(
    title="VoiceOps",
    description="Voice-enabled Agentic AI for Warehouse and Supply Chain Operations",
    version=__version__,
)

allowed_origins = [
    origin.strip()
    for origin in settings.cors_allowed_origins.split(",")
    if origin.strip()
]

if allowed_origins:
    app.add_middleware(
        CORSMiddleware,
        allow_origins=allowed_origins,
        allow_credentials=True,
        allow_methods=["GET", "POST", "OPTIONS"],
        allow_headers=["Authorization", "Content-Type", "X-Voice-Worker-Secret"],
    )


@app.middleware("http")
async def add_security_headers(request: Request, call_next):
    response = await call_next(request)
    response.headers.setdefault("X-Content-Type-Options", "nosniff")
    response.headers.setdefault("X-Frame-Options", "DENY")
    response.headers.setdefault("Referrer-Policy", "no-referrer")
    return response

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
