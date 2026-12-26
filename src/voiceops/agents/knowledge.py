
import logging
from typing import Any

from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from voiceops.agents.state import get_effective_request
from voiceops.config import get_settings
from voiceops.database.connection import AsyncSessionLocal
from voiceops.guards.errors import GuardBlocked
from voiceops.guards.input_guard import guard_user_input
from voiceops.guards.output_guard import check_model_output
from voiceops.rag.answer_schema import GroundedAnswer, parse_grounded_answer
from voiceops.rag.answering import (
    KNOWLEDGE_SYSTEM_INSTRUCTIONS,
    NO_EVIDENCE_ANSWER,
    build_knowledge_prompt,
)
from voiceops.rag.embeddings import create_gemini_client
from voiceops.rag.retrieval import retrieve_relevant_context

logger = logging.getLogger(__name__)


def create_knowledge_agent(
    *,
    session_factory: async_sessionmaker[AsyncSession] = AsyncSessionLocal,
    client: Any | None = None,
    generation_model: str | None = None,
):
    """Create a Knowledge Agent node for LangGraph."""

    resolved_client = client
    resolved_embedding_client = client
    resolved_generation_model = generation_model

    async def knowledge_agent_node(
        state: dict[str, Any],
    ) -> dict[str, Any]:
        """Retrieve SOP evidence and generate a grounded answer."""

        nonlocal resolved_client, resolved_generation_model, resolved_embedding_client

        request_text = get_effective_request(state)

        if not isinstance(request_text, str) or not request_text.strip():
            return _failure(
                "The SOP question is empty.",
                "Knowledge request text is missing.",
            )

        try:
            request_text = guard_user_input(request_text, kind="chat")
            settings = get_settings()

            if resolved_client is None:
                if settings.gemini_api_key is None:
                    return _failure(
                        "The SOP knowledge service is not configured.",
                        "Gemini API key is not configured.",
                    )

                api_key = settings.gemini_api_key.get_secret_value()

                # Keep LangSmith tracing for Gemini answer generation.
                resolved_client = create_gemini_client(
                    api_key,
                    trace=True,
                )

                # Use an unwrapped client for query embedding generation.
                resolved_embedding_client = create_gemini_client(
                    api_key,
                    trace=False,
                )

            if resolved_generation_model is None:
                resolved_generation_model = settings.gemini_generation_model

            if not resolved_generation_model.strip():
                return _failure(
                    "The SOP knowledge service is not configured correctly.",
                    "Gemini generation model is empty.",
                )

            async with session_factory() as session:
                retrieval = await retrieve_relevant_context(
                    session=session,
                    query_text=request_text,
                    client=resolved_embedding_client,
                    model=settings.gemini_embedding_model,
                    dimensions=settings.gemini_embedding_dimensions,
                )

            sources = retrieval["sources"]
            context = retrieval["context"]

            # Do not ask Gemini to answer when retrieval found no evidence.
            if not sources or not context.strip():
                return {
                    "knowledge_result": {
                        "status": "success",
                        "summary": NO_EVIDENCE_ANSWER,
                        "data": {
                            "answer": NO_EVIDENCE_ANSWER,
                            "sources": [],
                            "retrieved_count": 0,
                        },
                    },
                    "completed_agents": ["knowledge"],
                    "evidence": [],
                    "errors": [],
                }

            prompt = build_knowledge_prompt(
                question=request_text,
                context=context,
            )

            response = await resolved_client.aio.models.generate_content(
                model=resolved_generation_model,
                contents=prompt,
                config={
                    "temperature": 0.2,
                    "max_output_tokens": 2400,
                    "response_mime_type": "application/json",
                    "response_json_schema": GroundedAnswer.model_json_schema(),
                },
            )

            structured_answer = parse_grounded_answer(
                response=response,
                context=context,
            )

            answer = structured_answer.answer

            if not isinstance(answer, str) or not answer.strip():
                return _failure(
                    "The SOP answer could not be generated.",
                    "Gemini returned an empty knowledge response.",
                )

            answer = check_model_output(
                answer.strip(),
                KNOWLEDGE_SYSTEM_INSTRUCTIONS,
            )

            source_evidence = {
                "sources": sources,
                "retrieved_count": retrieval["retrieved_count"],
            }

            return {
                "knowledge_result": {
                    "status": "success",
                    "summary": answer,
                    "data": {
                        "answer": answer,
                        "sources": sources,
                        "retrieved_count": retrieval["retrieved_count"],
                    },
                },
                "completed_agents": ["knowledge"],
                "evidence": [
                    {
                        "source": "rag.warehouse_sops",
                        "description": (
                            "Warehouse SOP passages retrieved through "
                            "PostgreSQL hybrid search."
                        ),
                        "data": source_evidence,
                    }
                ],
                "errors": [],
            }

        except GuardBlocked as exc:
            return {
                "knowledge_result": {
                    "status": "failed",
                    "summary": exc.message,
                    "data": {},
                },
                "completed_agents": ["knowledge"],
                "evidence": [],
                "errors": [f"Blocked by guardrail: {exc.rule}"],
            }

        except Exception:
            logger.exception(
                "Knowledge Agent failed during retrieval or generation."
            )

            return _failure(
                "I couldn't complete the SOP knowledge lookup. "
                "Please try again later.",
                "Knowledge retrieval or generation failed.",
            )

    return knowledge_agent_node

def _failure(
    summary: str,
    error: str,
) -> dict[str, Any]:
    """Return a consistent failed Knowledge Agent result."""

    return {
        "knowledge_result": {
            "status": "failed",
            "summary": summary,
            "data": {},
        },
        "completed_agents": ["knowledge"],
        "evidence": [],
        "errors": [error],
    }
