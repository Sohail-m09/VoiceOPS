
"""Ingest warehouse SOPs into the isolated VoiceOps evaluation database."""

from __future__ import annotations

import argparse
import asyncio
import selectors
from pathlib import Path

from alembic.config import Config
from alembic.script import ScriptDirectory
from sqlalchemy import func, select, text
from sqlalchemy.ext.asyncio import async_sessionmaker

from eval.rag.database import create_eval_engine
from voiceops.config import get_settings
from voiceops.database.models.document_chunk import DocumentChunk
from voiceops.rag.pipeline import ingest_documents


async def ingest_evaluation_corpus(*, force: bool = False) -> dict[str, int]:
    """Ingest SOPs only into voiceops_eval after migration checks."""

    repo_root = Path(__file__).resolve().parents[2]
    sop_directory = repo_root / "data" / "evaluation" / "warehouse_sops"

    if not sop_directory.is_dir():
        raise NotADirectoryError(
            f"Evaluation SOP directory does not exist: {sop_directory}"
        )

    settings = get_settings()

    # Validates VOICEOPS_EVAL_DATABASE_URL before creating the engine.
    engine = create_eval_engine(settings)

    try:
        # Confirm the actual connected database and migration revision.
        async with engine.connect() as connection:
            database_name = await connection.scalar(
                text("SELECT current_database()")
            )

            if database_name != "voiceops_eval":
                raise RuntimeError(
                    "Safety check failed: connected database is not voiceops_eval."
                )

            version_table = await connection.scalar(
                text("SELECT to_regclass('public.alembic_version')")
            )

            if version_table is None:
                raise RuntimeError(
                    "Evaluation database has no Alembic version table. "
                    "Run its migrations before ingestion."
                )

            applied_revisions = set(
                (
                    await connection.execute(
                        text("SELECT version_num FROM alembic_version")
                    )
                ).scalars().all()
            )

        alembic_config = Config(str(repo_root / "alembic.ini"))
        migration_scripts = ScriptDirectory.from_config(alembic_config)
        expected_revisions = set(migration_scripts.get_heads())

        if applied_revisions != expected_revisions:
            raise RuntimeError(
                "Evaluation database migrations are not at the current head. "
                f"Applied: {sorted(applied_revisions)}; "
                f"Expected: {sorted(expected_revisions)}. "
                "Refusing to ingest."
            )

        session_factory = async_sessionmaker(
            engine,
            expire_on_commit=False,
        )

        async with session_factory() as session:
            summary = await ingest_documents(
                directory=sop_directory,
                session=session,
                settings=settings,
                force_reingest=force,
                evaluation_corpus=True,
            )

            marker = (
                DocumentChunk.chunk_metadata["evaluation_corpus"]
                .as_boolean()
                .is_(True)
            )

            chunk_count = await session.scalar(
                select(func.count())
                .select_from(DocumentChunk)
                .where(marker)
            )

            document_count = await session.scalar(
                select(func.count(func.distinct(DocumentChunk.file_name)))
                .select_from(DocumentChunk)
                .where(marker)
            )

        if document_count != summary["discovered"]:
            raise RuntimeError(
                "Post-ingestion verification failed: "
                f"found {document_count} evaluation documents, "
                f"but discovered {summary['discovered']}."
            )

        if not chunk_count:
            raise RuntimeError(
                "Post-ingestion verification failed: no evaluation chunks found."
            )

        summary["evaluation_documents_verified"] = document_count
        summary["evaluation_chunks_verified"] = chunk_count

        return summary

    finally:
        await engine.dispose()


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--force",
        action="store_true",
        help="Reprocess all evaluation SOP documents.",
    )
    args = parser.parse_args()

    try:
        summary = asyncio.run(
            ingest_evaluation_corpus(force=args.force),
            loop_factory=lambda: asyncio.SelectorEventLoop(
                selectors.SelectSelector()
            ),
        )
    except (OSError, ValueError, RuntimeError) as exc:
        parser.error(str(exc))

    print("\n=== VOICEOPS EVALUATION CORPUS ===")
    print(f"Documents discovered:          {summary['discovered']}")
    print(f"Documents ingested:            {summary['ingested']}")
    print(f"Documents skipped:             {summary['skipped']}")
    print(f"Chunks created this run:       {summary['chunks_created']}")
    print(f"Evaluation documents verified: {summary['evaluation_documents_verified']}")
    print(f"Evaluation chunks verified:    {summary['evaluation_chunks_verified']}")

    return 0


if __name__ == "__main__":
    raise SystemExit(main())
