
import logging
from time import perf_counter
from typing import Any

from langsmith import traceable
from sqlalchemy.ext.asyncio import AsyncSession

from voiceops.rag.embeddings import generate_embedding
from voiceops.rag.hybrid_search import hybrid_search

DEFAULT_MAX_CONTEXT_CHARS = 12_000
logger = logging.getLogger(__name__)


def validate_retrieval_query(query_text: str) -> str:
    """Validate and normalize a user's retrieval query."""

    if not isinstance(query_text, str):
        raise ValueError("Retrieval query must be a string.")

    normalized_query = query_text.strip()

    if not normalized_query:
        raise ValueError("Retrieval query cannot be empty.")

    return normalized_query


def validate_max_context_chars(max_context_chars: int) -> None:
    """Validate the maximum context length."""

    if (
        isinstance(max_context_chars, bool)
        or not isinstance(max_context_chars, int)
        or max_context_chars <= 0
    ):
        raise ValueError("Maximum context characters must be positive.")


def build_retrieval_context(
    search_results: list[dict[str, Any]],
    max_context_chars: int = DEFAULT_MAX_CONTEXT_CHARS,
    include_source_text: bool = False,
) -> dict[str, Any]:
    """Prepare retrieved chunks and source references for an AI agent."""

    validate_max_context_chars(max_context_chars)

    if not isinstance(search_results, list):
        raise ValueError("Search results must be a list.")

    context_sections: list[str] = []
    sources: list[dict[str, Any]] = []
    used_chars = 0
    separator = "\n\n"

    for result in search_results:
        if not isinstance(result, dict):
            raise ValueError("Each search result must be a dictionary.")

        chunk_text = result.get("chunk_text")
        chunk_id = result.get("chunk_id")
        document_name = result.get("document_name")

        if not isinstance(chunk_text, str) or not chunk_text.strip():
            raise ValueError("Each search result must contain chunk text.")

        if not isinstance(chunk_id, str) or not chunk_id.strip():
            raise ValueError("Each search result must contain a chunk ID.")

        if not isinstance(document_name, str) or not document_name.strip():
            raise ValueError("Each search result must contain a document name.")

        source_number = len(sources) + 1
        source_page = result.get("source_page")

        source_label = (
            f"[Source {source_number}]\n"
            f"Document: {document_name}\n"
            f"Chunk ID: {chunk_id}\n"
        )

        if source_page is not None:
            source_label += f"Page: {source_page}\n"

        source_label += f"Content:\n{chunk_text.strip()}"

        required_chars = len(source_label) + (
            len(separator) if context_sections else 0
        )

        remaining_chars = max_context_chars - used_chars

        if required_chars > remaining_chars:
            # Skip this chunk, but allow smaller later chunks to fit.
            # Never split or partially include an evidence chunk.
            continue

        context_sections.append(source_label)
        used_chars += required_chars

        source = {
            "source_number": source_number,
            "chunk_id": chunk_id,
            "document_name": document_name,
            "file_name": result.get("file_name"),
            "source_page": source_page,
            "rrf_score": result.get("rrf_score"),
            "vector_rank": result.get("vector_rank"),
            "keyword_rank": result.get("keyword_rank"),
            "cosine_distance": result.get("cosine_distance"),
            "similarity_score": result.get("similarity_score"),
        }

        if include_source_text:
            source["chunk_text"] = chunk_text.strip()

        sources.append(source)

    context = separator.join(context_sections)

    return {
        "context": context,
        "sources": sources,
        "retrieved_count": len(sources),
        "context_char_count": len(context),
    }


def _retrieval_trace_inputs(
    inputs: dict[str, Any],
) -> dict[str, Any]:
    """Keep retrieval parameters while excluding live client objects."""

    allowed_keys = {
        "query_text",
        "model",
        "dimensions",
        "top_k",
        "candidate_k",
        "rrf_constant",
        "max_context_chars",
        "document_name",
        "file_hash",
        "source_segment_type",
        "source_page",
        "metadata_filters",
        "include_source_text",
    }

    return {
        key: value
        for key, value in inputs.items()
        if key in allowed_keys
    }

@traceable(
    name="VoiceOps SOP Hybrid Retrieval",
    run_type="retriever",
    process_inputs=_retrieval_trace_inputs,
)


async def retrieve_relevant_context(
    *,
    session: AsyncSession,
    query_text: str,
    client: Any,
    model: str,
    dimensions: int = 768,
    top_k: int = 5,
    candidate_k: int = 20,
    rrf_constant: int = 60,
    max_context_chars: int = DEFAULT_MAX_CONTEXT_CHARS,
    document_name: str | None = None,
    file_hash: str | None = None,
    source_segment_type: str | None = None,
    source_page: int | None = None,
    metadata_filters: dict[str, Any] | None = None,
    include_source_text: bool = False,
) -> dict[str, Any]:
    """Run query embedding, hybrid retrieval, and context preparation."""

    validated_query = validate_retrieval_query(query_text)
    validate_max_context_chars(max_context_chars)

    if not isinstance(model, str) or not model.strip():
        raise ValueError("Embedding model must be a non-empty string.")

    if (
        isinstance(dimensions, bool)
        or not isinstance(dimensions, int)
        or dimensions <= 0
    ):
        raise ValueError("Embedding dimensions must be a positive integer.")

    # Convert the user's question into an embedding.
    # Measure query embedding generation.
    logger.warning("RAG DEBUG | retrieve_relevant_context reached")
    embedding_started = perf_counter()

    query_embedding = generate_embedding(
        validated_query,
        client=client,
        model=model,
        dimensions=dimensions,
    )

    embedding_duration = perf_counter() - embedding_started

    logger.info(
        "RAG timing | query_embedding=%.3fs",
        embedding_duration,
    )

    # Retrieve relevant SOP chunks using both search methods.
    # Measure hybrid database retrieval and ranking.
    retrieval_started = perf_counter()

    search_results = await hybrid_search(
        session=session,
        query_text=validated_query,
        query_embedding=query_embedding,
        top_k=top_k,
        candidate_k=candidate_k,
        rrf_constant=rrf_constant,
        document_name=document_name,
        file_hash=file_hash,
        source_segment_type=source_segment_type,
        source_page=source_page,
        metadata_filters=metadata_filters,
    )

    retrieval_duration = perf_counter() - retrieval_started

    logger.info(
        "RAG timing | hybrid_search=%.3fs | results=%d",
        retrieval_duration,
        len(search_results),
    )

    # Prepare evidence and source references for the next stage.
    retrieval_output = build_retrieval_context(
        search_results=search_results,
        max_context_chars=max_context_chars,
        include_source_text=include_source_text,
    )

    return {
        "query": validated_query,
        **retrieval_output,
    }
