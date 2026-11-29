
import asyncio
import logging

import requests
from livekit.agents import (
    Agent,
    AgentServer,
    AgentSession,
    JobContext,
    RunContext,
    cli,
    function_tool,
)
from livekit.plugins import google

from voiceops.config import Settings, get_settings

logger = logging.getLogger(__name__)

VOICE_AGENT_INSTRUCTIONS = """
You are VoiceOps, a voice assistant for warehouse and supply-chain operations.

Your responsibilities:
- Introduce yourself as the VoiceOps warehouse assistant.
- Speak clearly, naturally, and concisely.
- Help users with inventory, orders, shipments, and warehouse SOPs.
- For every operational question, call the query_voiceops_backend tool.
- Pass the user's actual request to the tool without changing SKU codes,
  warehouse codes, order numbers, shipment numbers, or other identifiers.
- Never answer operational questions using assumptions or general knowledge.
- Never invent inventory quantities, order statuses, shipment events,
  warehouse facts, or SOP instructions.
- When the backend asks for clarification, ask the user that exact question.
- When the backend returns an answer, communicate that answer faithfully.
- Do not claim that an operation was completed unless the backend confirms it.
- For greetings and general questions about your capabilities, respond naturally
  without calling the backend.
"""


def validate_worker_settings(settings: Settings) -> None:
    """Ensure all credentials required by the worker are configured."""

    missing = []

    if not settings.livekit_url:
        missing.append("LIVEKIT_URL")

    if not settings.livekit_api_key:
        missing.append("LIVEKIT_API_KEY")

    if not settings.livekit_api_secret:
        missing.append("LIVEKIT_API_SECRET")

    if not settings.gemini_api_key:
        missing.append("GEMINI_API_KEY")

    if not settings.voice_worker_secret:
        missing.append("VOICE_WORKER_SECRET")

    if not settings.voiceops_backend_url:
        missing.append("VOICEOPS_BACKEND_URL")
    elif not settings.voiceops_backend_url.startswith("https://"):
        raise RuntimeError(
            "VOICEOPS_BACKEND_URL must use HTTPS for the LiveKit Cloud worker."
        )

    if missing:
        raise RuntimeError(
            "Missing required worker configuration: " + ", ".join(missing)
        )


def create_realtime_model(settings: Settings):
    """Create the Gemini Realtime model using the configured Google API key."""

    if not settings.gemini_api_key:
        raise RuntimeError("GEMINI_API_KEY is not configured.")

    return google.realtime.RealtimeModel(
        model=settings.gemini_realtime_model,
        api_key=settings.gemini_api_key.get_secret_value(),
        api_version="v1beta",
        voice="Puck",
        instructions=VOICE_AGENT_INSTRUCTIONS,
    )


def send_voice_message_to_backend(
    *,
    backend_url: str,
    worker_secret: str,
    room_name: str,
    participant_identity: str,
    message: str,
    conversation_id: str | None,
) -> dict:
    """Send one transcribed voice message to the secured FastAPI endpoint."""

    response = requests.post(
        f"{backend_url.rstrip('/')}/api/v1/voice/internal/chat",
        headers={
            "X-Voice-Worker-Secret": worker_secret,
        },
        json={
            "room_name": room_name,
            "participant_identity": participant_identity,
            "message": message,
            "conversation_id": conversation_id,
        },
        timeout=(5, 45),
    )

    response.raise_for_status()

    result = response.json()

    if not isinstance(result, dict):
        raise RuntimeError("FastAPI returned an invalid response.")

    return result


def create_agent_server() -> AgentServer:
    """Create and configure the LiveKit AgentServer."""

    settings = get_settings()
    validate_worker_settings(settings)

    backend_url = settings.voiceops_backend_url.rstrip("/")
    worker_secret = settings.voice_worker_secret.get_secret_value()

    server = AgentServer(
        ws_url=settings.livekit_url,
        api_key=settings.livekit_api_key.get_secret_value(),
        api_secret=settings.livekit_api_secret.get_secret_value(),
    )

    @server.rtc_session()
    async def entrypoint(ctx: JobContext) -> None:
        """Handle one authenticated VoiceOps voice session."""

        logger.info(
            "VoiceOps agent session starting. Room: %s",
            ctx.room.name,
        )

        # One conversation is maintained for the lifetime of this voice session.
        conversation_state = {
            "conversation_id": None,
        }

        @function_tool()
        async def query_voiceops_backend(
            context: RunContext,
            message: str,
        ) -> str:
            """Query the secure VoiceOps backend about inventory, orders,
            shipments, or warehouse standard operating procedures.

            Send the user's actual operational request as the message.
            Preserve all identifiers exactly as spoken.
            """

            del context

            if not message or not message.strip():
                return "Please repeat your request so I can process it."

            # Find the authenticated user participant in this room.
            user_participants = [
                participant
                for participant in ctx.room.remote_participants.values()
                if participant.identity.startswith("user-")
            ]

            if len(user_participants) != 1:
                logger.warning(
                    "Expected exactly one VoiceOps user participant. "
                    "Room: %s, count: %d",
                    ctx.room.name,
                    len(user_participants),
                )
                return (
                    "I couldn't verify your voice session. "
                    "Please reconnect and try again."
                )

            participant_identity = user_participants[0].identity

            logger.info(
                "Sending voice request to backend. Room: %s, "
                "Participant: %s, Message length: %d",
                ctx.room.name,
                participant_identity,
                len(message),
            )

            try:
                result = await asyncio.to_thread(
                    send_voice_message_to_backend,
                    backend_url=backend_url,
                    worker_secret=worker_secret,
                    room_name=ctx.room.name,
                    participant_identity=participant_identity,
                    message=message.strip(),
                    conversation_id=conversation_state["conversation_id"],
                )

                answer = result.get("answer")
                returned_conversation_id = result.get("conversation_id")

                if not isinstance(answer, str) or not answer.strip():
                    logger.error(
                        "Backend returned an empty or invalid answer."
                    )
                    return (
                        "I couldn't get a usable answer from the "
                        "VoiceOps backend. Please try again."
                    )

                if not isinstance(returned_conversation_id, str):
                    logger.error(
                        "Backend response did not contain a conversation ID."
                    )
                    return (
                        "I received a response but couldn't maintain "
                        "the conversation. Please try again."
                    )

                conversation_state["conversation_id"] = (
                    returned_conversation_id
                )

                logger.info(
                    "Backend response received. Conversation: %s, "
                    "Clarification required: %s",
                    returned_conversation_id,
                    result.get("clarification_required", False),
                )

                return answer.strip()

            except requests.RequestException:
                logger.exception(
                    "VoiceOps backend request failed. Room: %s",
                    ctx.room.name,
                )
                return (
                    "I'm unable to reach the VoiceOps backend right now. "
                    "Please try again in a moment."
                )

            except (ValueError, RuntimeError):
                logger.exception(
                    "Invalid VoiceOps backend response. Room: %s",
                    ctx.room.name,
                )
                return (
                    "I couldn't process the backend response. "
                    "Please try again."
                )

        session = AgentSession(
            llm=create_realtime_model(settings),
        )

        await session.start(
            room=ctx.room,
            agent=Agent(
                instructions=VOICE_AGENT_INSTRUCTIONS,
                tools=[query_voiceops_backend],
            ),
        )

        logger.info(
            "VoiceOps agent session started. Room: %s",
            ctx.room.name,
        )

        logger.info("Sending initial VoiceOps greeting.")

        await session.generate_reply(
            instructions=(
                "Greet the user as VoiceOps. "
                "Say that the voice connection is working and ask "
                "how you can help with warehouse operations."
            )
        )

        logger.info("Initial VoiceOps greeting completed.")

    return server


if __name__ == "__main__":
    logging.basicConfig(level=logging.INFO)
    cli.run_app(create_agent_server())
