from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock

import pytest
from pydantic import SecretStr

from voiceops.rag import pipeline


def make_settings():
    return SimpleNamespace(
        gemini_api_key=SecretStr("test-api-key"),
        gemini_embedding_model="gemini-embedding-2",
        gemini_embedding_dimensions=768,
    )


def make_document():
    return {
        "document_name": "inventory_sop",
        "file_name": "inventory_sop.txt",
        "file_path": "inventory_sop.txt",
        "file_type": "txt",
        "size_bytes": 100,
        "sha256": "abc123",
    }


def make_chunk():
    return {
        "document_name": "inventory_sop",
        "file_name": "inventory_sop.txt",
        "file_path": "inventory_sop.txt",
        "file_type": "txt",
        "size_bytes": 100,
        "sha256": "abc123",
        "chunk_id": "abc123:1:1",
        "chunk_index": 1,
        "source_segment_index": 1,
        "source_segment_type": "text",
        "source_page": None,
        "text": "Check physical stock before dispatch.",
        "char_count": 38,
    }


@pytest.mark.parametrize("evaluation_corpus", [False, True])
@pytest.mark.asyncio
async def test_ingests_new_document(tmp_path, monkeypatch, evaluation_corpus):
    session = MagicMock()
    session.execute = AsyncMock(
        return_value=SimpleNamespace(
            scalars=lambda: SimpleNamespace(all=lambda: [])
        )
    )
    session.commit = AsyncMock()
    session.rollback = AsyncMock()

    client = MagicMock()

    monkeypatch.setattr(
        pipeline,
        "discover_documents",
        lambda directory: [make_document()],
    )
    monkeypatch.setattr(
        pipeline,
        "extract_document",
        lambda directory, metadata: {
            **metadata,
            "text": "Check physical stock before dispatch.",
            "segments": [
                {
                    "segment_index": 1,
                    "segment_type": "text",
                    "text": "Check physical stock before dispatch.",
                }
            ],
        },
    )
    monkeypatch.setattr(
        pipeline,
        "chunk_document",
        lambda document, **kwargs: [make_chunk()],
    )
    monkeypatch.setattr(
        pipeline,
        "generate_chunk_embeddings",
        lambda chunks, **kwargs: [
            {**chunks[0], "embedding": [0.1] * 768}
        ],
    )

    result = await pipeline.ingest_documents(
        directory=tmp_path,
        session=session,
        settings=make_settings(),
        client=client,
        evaluation_corpus=evaluation_corpus,
    )

    assert result == {
        "discovered": 1,
        "ingested": 1,
        "skipped": 0,
        "chunks_created": 1,
    }

    session.add_all.assert_called_once()
    assert len(session.add_all.call_args.args[0]) == 1
    created_row = session.add_all.call_args.args[0][0]

    if evaluation_corpus:
        assert created_row.chunk_metadata["evaluation_corpus"] is True
    else:
        assert "evaluation_corpus" not in created_row.chunk_metadata
    session.commit.assert_awaited_once()
    session.rollback.assert_not_awaited()


@pytest.mark.asyncio
async def test_skips_unchanged_document(tmp_path, monkeypatch):
    existing_chunk = SimpleNamespace(file_hash="abc123")

    session = MagicMock()
    session.execute = AsyncMock(
        return_value=SimpleNamespace(
            scalars=lambda: SimpleNamespace(
                all=lambda: [existing_chunk]
            )
        )
    )
    session.commit = AsyncMock()
    session.rollback = AsyncMock()

    monkeypatch.setattr(
        pipeline,
        "discover_documents",
        lambda directory: [make_document()],
    )

    result = await pipeline.ingest_documents(
        directory=tmp_path,
        session=session,
        settings=make_settings(),
    )

    assert result == {
        "discovered": 1,
        "ingested": 0,
        "skipped": 1,
        "chunks_created": 0,
    }

    session.add_all.assert_not_called()
    session.commit.assert_awaited_once()


@pytest.mark.asyncio
async def test_rolls_back_when_embedding_fails(tmp_path, monkeypatch):
    session = MagicMock()
    session.execute = AsyncMock(
        return_value=SimpleNamespace(
            scalars=lambda: SimpleNamespace(all=lambda: [])
        )
    )
    session.commit = AsyncMock()
    session.rollback = AsyncMock()

    monkeypatch.setattr(
        pipeline,
        "discover_documents",
        lambda directory: [make_document()],
    )
    monkeypatch.setattr(
        pipeline,
        "extract_document",
        lambda directory, metadata: {
            **metadata,
            "text": "Check physical stock.",
            "segments": [
                {
                    "segment_index": 1,
                    "segment_type": "text",
                    "text": "Check physical stock.",
                }
            ],
        },
    )
    monkeypatch.setattr(
        pipeline,
        "chunk_document",
        lambda document, **kwargs: [make_chunk()],
    )

    def fail_embedding(*args, **kwargs):
        raise RuntimeError("Embedding service failed.")

    monkeypatch.setattr(
        pipeline,
        "generate_chunk_embeddings",
        fail_embedding,
    )

    with pytest.raises(RuntimeError, match="Embedding service failed"):
        await pipeline.ingest_documents(
            directory=tmp_path,
            session=session,
            settings=make_settings(),
            client=MagicMock(),
        )

    session.rollback.assert_awaited_once()
    session.commit.assert_not_awaited()
    session.add_all.assert_not_called()

@pytest.mark.asyncio
async def test_force_reingests_unchanged_document(tmp_path, monkeypatch):
    existing_chunk = SimpleNamespace(file_hash="abc123")

    existing_result = SimpleNamespace(
        scalars=lambda: SimpleNamespace(all=lambda: [existing_chunk])
    )

    session = MagicMock()
    session.execute = AsyncMock(
        side_effect=[existing_result, MagicMock()]
    )
    session.commit = AsyncMock()
    session.rollback = AsyncMock()

    monkeypatch.setattr(
        pipeline,
        "discover_documents",
        lambda directory: [make_document()],
    )
    monkeypatch.setattr(
        pipeline,
        "extract_document",
        lambda directory, metadata: {
            **metadata,
            "text": "Check physical stock before dispatch.",
            "segments": [
                {
                    "segment_index": 1,
                    "segment_type": "text",
                    "text": "Check physical stock before dispatch.",
                }
            ],
        },
    )
    monkeypatch.setattr(
        pipeline,
        "chunk_document",
        lambda document, **kwargs: [make_chunk()],
    )
    monkeypatch.setattr(
        pipeline,
        "generate_chunk_embeddings",
        lambda chunks, **kwargs: [
            {**chunks[0], "embedding": [0.1] * 768}
        ],
    )

    result = await pipeline.ingest_documents(
        directory=tmp_path,
        session=session,
        settings=make_settings(),
        client=MagicMock(),
        force_reingest=True,
    )

    assert result == {
        "discovered": 1,
        "ingested": 1,
        "skipped": 0,
        "chunks_created": 1,
    }

    assert session.execute.await_count == 2
    session.add_all.assert_called_once()
    session.commit.assert_awaited_once()
    session.rollback.assert_not_awaited()

@pytest.mark.asyncio
async def test_passes_custom_chunk_configuration(tmp_path, monkeypatch):
    session = MagicMock()
    session.execute = AsyncMock(
        return_value=SimpleNamespace(
            scalars=lambda: SimpleNamespace(all=lambda: [])
        )
    )
    session.commit = AsyncMock()
    session.rollback = AsyncMock()

    captured = {}

    monkeypatch.setattr(
        pipeline,
        "discover_documents",
        lambda directory: [make_document()],
    )
    monkeypatch.setattr(
        pipeline,
        "extract_document",
        lambda directory, metadata: {
            **metadata,
            "text": "Check physical stock.",
            "segments": [
                {
                    "segment_index": 1,
                    "segment_type": "text",
                    "text": "Check physical stock.",
                }
            ],
        },
    )

    def capture_chunk_configuration(document, **kwargs):
        captured.update(kwargs)
        return [make_chunk()]

    monkeypatch.setattr(
        pipeline,
        "chunk_document",
        capture_chunk_configuration,
    )
    monkeypatch.setattr(
        pipeline,
        "generate_chunk_embeddings",
        lambda chunks, **kwargs: [
            {**chunks[0], "embedding": [0.1] * 768}
        ],
    )

    await pipeline.ingest_documents(
        directory=tmp_path,
        session=session,
        settings=make_settings(),
        client=MagicMock(),
        chunk_size=500,
        chunk_overlap=75,
    )

    assert captured == {
        "chunk_size": 500,
        "chunk_overlap": 75,
    }
    session.commit.assert_awaited_once()
