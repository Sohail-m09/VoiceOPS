
import re
from typing import Any

from sqlalchemy import func, or_, select
from sqlalchemy.ext.asyncio import AsyncSession

from voiceops.database.models.document_chunk import DocumentChunk
from voiceops.rag.filters import build_chunk_filters
from voiceops.rag.search import DEFAULT_TOP_K, validate_top_k

# Remove conversational and generic question words from the relaxed query.
# Keep domain-specific terms such as inventory, stock, shipment, and counting.
_KEYWORD_STOP_WORDS = frozenset({
    "a",
    "an",
    "and",
    "are",
    "as",
    "at",
    "be",
    "by",
    "describe",
    "do",
    "does",
    "explain",
    "for",
    "from",
    "how",
    "i",
    "in",
    "is",
    "it",
    "me",
    "of",
    "on",
    "operating",
    "or",
    "please",
    "standard",
    "tell",
    "the",
    "to",
    "what",
    "when",
    "where",
    "which",
    "who",
    "why",
    "with",
})


def validate_keyword_query(query_text: str) -> str:
    """Validate and normalize a full-text search query."""

    if not isinstance(query_text, str):
        raise ValueError("Keyword search query must be a string.")

    normalized_query = query_text.strip()

    if not normalized_query:
        raise ValueError("Keyword search query cannot be empty.")

    return normalized_query


def build_relaxed_keyword_query(query_text: str) -> str:
    """Build an OR-based fallback from meaningful query terms."""

    tokens = re.findall(r"[A-Za-z0-9]+", query_text.lower())

    meaningful_tokens = [
        token
        for token in dict.fromkeys(tokens)
        if token not in _KEYWORD_STOP_WORDS
    ]

    if not meaningful_tokens:
        meaningful_tokens = list(dict.fromkeys(tokens))

    if not meaningful_tokens:
        return query_text

    return " OR ".join(meaningful_tokens)


async def keyword_search(
    session: AsyncSession,
    query_text: str,
    top_k: int = DEFAULT_TOP_K,
    *,
    document_name: str | None = None,
    file_hash: str | None = None,
    source_segment_type: str | None = None,
    source_page: int | None = None,
    metadata_filters: dict[str, Any] | None = None,
) -> list[dict[str, Any]]:
    """Retrieve document chunks using PostgreSQL Full-Text Search.

    Strict matches receive a higher ranking contribution.
    Relaxed OR matches provide additional candidates when the complete
    question does not appear in a document.
    """

    validated_query = validate_keyword_query(query_text)
    validate_top_k(top_k)

    relaxed_query_text = build_relaxed_keyword_query(validated_query)

    filters = build_chunk_filters(
        document_name=document_name,
        file_hash=file_hash,
        source_segment_type=source_segment_type,
        source_page=source_page,
        metadata_filters=metadata_filters,
    )

    search_vector = func.to_tsvector(
        "english",
        DocumentChunk.chunk_text,
    )

    strict_query = func.plainto_tsquery(
        "english",
        validated_query,
    )

    relaxed_query = func.websearch_to_tsquery(
        "english",
        relaxed_query_text,
    )

    strict_score = func.ts_rank_cd(
        search_vector,
        strict_query,
    )

    relaxed_score = func.ts_rank_cd(
        search_vector,
        relaxed_query,
    )

    # Strict matches receive twice the ranking contribution.
    keyword_score = (strict_score * 2.0) + relaxed_score

    statement = (
        select(DocumentChunk, keyword_score.label("keyword_score"))
        .where(
            or_(
                search_vector.op("@@")(strict_query),
                search_vector.op("@@")(relaxed_query),
            ),
            *filters,
        )
        .order_by(keyword_score.desc(), DocumentChunk.id)
        .limit(top_k)
    )

    result = await session.execute(statement)
    rows = result.all()

    search_results: list[dict[str, Any]] = []

    for chunk, score in rows:
        search_results.append({
            "id": str(chunk.id),
            "chunk_id": chunk.chunk_id,
            "document_name": chunk.document_name,
            "file_name": chunk.file_name,
            "chunk_text": chunk.chunk_text,
            "chunk_index": chunk.chunk_index,
            "source_segment_index": chunk.source_segment_index,
            "source_segment_type": chunk.source_segment_type,
            "source_page": chunk.source_page,
            "metadata": chunk.chunk_metadata,
            "keyword_score": float(score),
        })

    return search_results
