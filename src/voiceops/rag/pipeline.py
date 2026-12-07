import argparse
import asyncio
import selectors
from pathlib import Path
from typing import Any

from sqlalchemy import and_, delete, or_, select
from sqlalchemy.ext.asyncio import AsyncSession

from voiceops.config import Settings, get_settings
from voiceops.database.models.document_chunk import DocumentChunk
from voiceops.rag.chunking import (
    DEFAULT_CHUNK_OVERLAP,
    DEFAULT_CHUNK_SIZE,
    chunk_document,
)
from voiceops.rag.embeddings import (
    create_gemini_client,
    generate_chunk_embeddings,
)
from voiceops.rag.ingestion import discover_documents
from voiceops.rag.parsing import extract_document


def _get_corpus_filter(*, evaluation_corpus: bool):
    """Return a filter that isolates normal and evaluation corpus chunks."""

    marker = DocumentChunk.chunk_metadata["evaluation_corpus"].as_boolean()

    if evaluation_corpus:
        return marker.is_(True)

    return or_(marker.is_(False), marker.is_(None))

async def ingest_documents(
    directory: Path,
    session: AsyncSession,
    *,
    settings: Settings | None = None,
    client: Any = None,
    force_reingest: bool = False,
    chunk_size: int = DEFAULT_CHUNK_SIZE,
    chunk_overlap: int = DEFAULT_CHUNK_OVERLAP,
    evaluation_corpus: bool = False,
) -> dict[str, int]:
    """Parse, chunk, embed, and persist SOP documents."""

    settings = settings or get_settings()
    documents = discover_documents(directory)

    summary = {
        "discovered": len(documents),
        "ingested": 0,
        "skipped": 0,
        "chunks_created": 0,
    }

    try:
        for document_metadata in documents:
            file_path = str(document_metadata["file_path"])
            file_hash = str(document_metadata["sha256"])

            corpus_filter = _get_corpus_filter(
                evaluation_corpus=evaluation_corpus,
            )

            existing_result = await session.execute(
                select(DocumentChunk).where(
                    and_(
                        DocumentChunk.chunk_metadata["file_path"].as_string()
                        == file_path,
                        corpus_filter,
                    )
                )
            )
            existing_chunks = existing_result.scalars().all()

            if (
                not force_reingest
                and existing_chunks
                and all(chunk.file_hash == file_hash for chunk in existing_chunks)
            ):
                summary["skipped"] += 1
                continue

            extracted_document = extract_document(
                directory,
                document_metadata,
            )

            chunks = chunk_document(
                extracted_document,
                chunk_size=chunk_size,
                chunk_overlap=chunk_overlap,
            )

            if not chunks:
                raise ValueError(
                    f"No text chunks were generated for {file_path}."
                )

            if client is None:
                if settings.gemini_api_key is None:
                    raise RuntimeError(
                        "GEMINI_API_KEY is missing from configuration."
                    )

                client = create_gemini_client(
                    settings.gemini_api_key.get_secret_value()
                )

            if settings.gemini_embedding_dimensions != 768:
                raise ValueError(
                    "The document_chunks table uses Vector(768). "
                    "GEMINI_EMBEDDING_DIMENSIONS must be 768."
                )

            embedded_chunks = await asyncio.to_thread(
                generate_chunk_embeddings,
                chunks,
                client=client,
                model=settings.gemini_embedding_model,
                dimensions=settings.gemini_embedding_dimensions,
            )

            # Replace previous versions only within the selected corpus.
            await session.execute(
                delete(DocumentChunk).where(
                    and_(
                        DocumentChunk.chunk_metadata["file_path"].as_string()
                        == file_path,
                        corpus_filter,
                    )
                )
            )

            rows = []

            for chunk in embedded_chunks:
                metadata = {
                    key: value
                    for key, value in chunk.items()
                    if key not in {"text", "embedding"}
                }

                if evaluation_corpus:
                    metadata["evaluation_corpus"] = True

                rows.append(
                    DocumentChunk(
                        document_name=str(chunk["document_name"]),
                        file_name=str(chunk["file_name"]),
                        file_hash=str(chunk["sha256"]),
                        chunk_id=str(chunk["chunk_id"]),
                        chunk_index=int(chunk["chunk_index"]),
                        chunk_text=str(chunk["text"]),
                        source_segment_index=int(
                            chunk["source_segment_index"]
                        ),
                        source_segment_type=str(
                            chunk["source_segment_type"]
                        ),
                        source_page=chunk["source_page"],
                        chunk_metadata=metadata,
                        embedding=chunk["embedding"],
                    )
                )

            session.add_all(rows)

            summary["ingested"] += 1
            summary["chunks_created"] += len(rows)

        await session.commit()

    except Exception:
        await session.rollback()
        raise

    return summary


async def main() -> None:
    """Run ingestion against the project's warehouse SOP directory."""

    from voiceops.database.connection import AsyncSessionLocal

    parser = argparse.ArgumentParser(
        description="Ingest warehouse SOP documents."
    )
    parser.add_argument(
        "--force",
        action="store_true",
        help="Reprocess documents even when their file hashes are unchanged.",
    )
    args = parser.parse_args()

    project_root = Path(__file__).resolve().parents[3]
    sop_directory = project_root / "data" / "warehouse_sops"

    if not sop_directory.is_dir():
        raise NotADirectoryError(
            f"SOP directory does not exist: {sop_directory}"
        )

    async with AsyncSessionLocal() as session:
        summary = await ingest_documents(
            directory=sop_directory,
            session=session,
            force_reingest=args.force,
        )

    print("\\n=== VOICEOPS SOP INGESTION ===")
    print(f"Documents discovered: {summary['discovered']}")
    print(f"Documents ingested:   {summary['ingested']}")
    print(f"Documents skipped:    {summary['skipped']}")
    print(f"Chunks created:       {summary['chunks_created']}")


if __name__ == "__main__":
    asyncio.run(
        main(),
        loop_factory=lambda: asyncio.SelectorEventLoop(
            selectors.SelectSelector()
        ),
    )
