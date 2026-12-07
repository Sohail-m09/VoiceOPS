import json
from pathlib import Path

import pytest

from eval.rag.validate_dataset import load_evaluation_cases, validate_datasets
from voiceops.rag.evaluation import evaluate_retrieval


def write_jsonl(path: Path, rows: list[dict]) -> None:
    path.write_text(
        "".join(json.dumps(row) + "\n" for row in rows),
        encoding="utf-8",
    )


def valid_row(query_id: str, chunk_id: str) -> dict:
    return {
        "query_id": query_id,
        "query": f"Question {query_id}?",
        "category": "test",
        "difficulty": "easy",
        "relevant_chunk_ids": [chunk_id],
    }


def make_files(tmp_path: Path):
    manifest = tmp_path / "manifest.jsonl"
    dev = tmp_path / "dev.jsonl"
    test = tmp_path / "test.jsonl"
    write_jsonl(manifest, [{"chunk_id": "chunk-a"}, {"chunk_id": "chunk-b"}])
    write_jsonl(dev, [valid_row("DEV-1", "chunk-a")])
    write_jsonl(test, [valid_row("TEST-1", "chunk-b")])
    return manifest, dev, test


def test_validates_dev_and_test_datasets(tmp_path):
    manifest, dev, test = make_files(tmp_path)
    counts = validate_datasets(manifest, dev, test, expected_dev=1, expected_test=1)
    assert counts == {
        "manifest_chunks": 2,
        "dev_queries": 1,
        "test_queries": 1,
        "total_queries": 2,
    }


def test_rejects_unknown_chunk_id(tmp_path):
    manifest, dev, test = make_files(tmp_path)
    write_jsonl(dev, [valid_row("DEV-1", "missing-chunk")])
    with pytest.raises(ValueError, match="unknown chunk IDs"):
        validate_datasets(manifest, dev, test, expected_dev=1, expected_test=1)


def test_rejects_duplicate_query_id_across_splits(tmp_path):
    manifest, dev, test = make_files(tmp_path)
    write_jsonl(test, [valid_row("DEV-1", "chunk-b")])
    with pytest.raises(ValueError, match="duplicate query_id"):
        validate_datasets(manifest, dev, test, expected_dev=1, expected_test=1)


def test_rejects_duplicate_relevant_chunk_ids(tmp_path):
    manifest, dev, test = make_files(tmp_path)
    row = valid_row("DEV-1", "chunk-a")
    row["relevant_chunk_ids"] = ["chunk-a", "chunk-a"]
    write_jsonl(dev, [row])
    with pytest.raises(ValueError, match="duplicate relevant chunk IDs"):
        validate_datasets(manifest, dev, test, expected_dev=1, expected_test=1)


def test_rejects_empty_relevance_labels(tmp_path):
    manifest, dev, test = make_files(tmp_path)
    row = valid_row("DEV-1", "chunk-a")
    row["relevant_chunk_ids"] = []
    write_jsonl(dev, [row])
    with pytest.raises(ValueError, match="non-empty array"):
        validate_datasets(manifest, dev, test, expected_dev=1, expected_test=1)


def test_rejects_incorrect_split_size(tmp_path):
    manifest, dev, test = make_files(tmp_path)
    with pytest.raises(ValueError, match="Expected 12 dev queries"):
        validate_datasets(manifest, dev, test)


def test_load_evaluation_cases_converts_relevant_ids_to_set(tmp_path):
    dataset_path = tmp_path / "dev.jsonl"

    record = {
        "query_id": "RAG-001",
        "query": "How do I process a backorder?",
        "relevant_chunk_ids": ["chunk-1", "chunk-2"],
        "category": "order_management",
        "difficulty": "easy",
    }

    dataset_path.write_text(
        json.dumps(record) + "\n",
        encoding="utf-8",
    )

    cases = load_evaluation_cases(dataset_path)

    assert len(cases) == 1
    assert cases[0]["query_id"] == "RAG-001"
    assert cases[0]["query"] == "How do I process a backorder?"
    assert cases[0]["relevant_chunk_ids"] == {"chunk-1", "chunk-2"}
    assert isinstance(cases[0]["relevant_chunk_ids"], set)
    assert cases[0]["category"] == "order_management"
    assert cases[0]["difficulty"] == "easy"


def test_load_evaluation_cases_rejects_empty_dataset(tmp_path):
    dataset_path = tmp_path / "empty.jsonl"
    dataset_path.write_text("", encoding="utf-8")

    with pytest.raises(ValueError, match="cannot be empty"):
        load_evaluation_cases(dataset_path)


def test_load_evaluation_cases_rejects_duplicate_query_ids(tmp_path):
    dataset_path = tmp_path / "dev.jsonl"

    record = {
        "query_id": "RAG-001",
        "query": "How do I process a backorder?",
        "relevant_chunk_ids": ["chunk-1"],
    }

    dataset_path.write_text(
        json.dumps(record) + "\n" + json.dumps(record) + "\n",
        encoding="utf-8",
    )

    with pytest.raises(ValueError, match="duplicate query_id"):
        load_evaluation_cases(dataset_path)


def test_load_evaluation_cases_rejects_duplicate_relevant_ids(tmp_path):
    dataset_path = tmp_path / "dev.jsonl"

    record = {
        "query_id": "RAG-001",
        "query": "How do I process a backorder?",
        "relevant_chunk_ids": ["chunk-1", "chunk-1"],
    }

    dataset_path.write_text(
        json.dumps(record) + "\n",
        encoding="utf-8",
    )

    with pytest.raises(ValueError, match="duplicate relevant chunk IDs"):
        load_evaluation_cases(dataset_path)

def test_loaded_dataset_works_with_retrieval_evaluation(tmp_path):
    dataset_path = tmp_path / "dev.jsonl"

    records = [
        {
            "query_id": "RAG-001",
            "query": "How do I process a backorder?",
            "relevant_chunk_ids": ["chunk-1", "chunk-2"],
            "category": "order_management",
            "difficulty": "easy",
        },
        {
            "query_id": "RAG-002",
            "query": "How do I handle damaged inventory?",
            "relevant_chunk_ids": ["chunk-3"],
            "category": "inventory",
            "difficulty": "medium",
        },
    ]

    write_jsonl(dataset_path, records)

    cases = load_evaluation_cases(dataset_path)

    retrieval_results = [
        [
            {"chunk_id": "chunk-1"},
            {"chunk_id": "chunk-4"},
            {"chunk_id": "chunk-2"},
        ],
        [
            {"chunk_id": "chunk-5"},
            {"chunk_id": "chunk-3"},
        ],
    ]

    report = evaluate_retrieval(cases, retrieval_results, k=3)

    assert report["query_count"] == 2
    assert report["mean_recall_at_k"] == pytest.approx(1.0)
    assert report["mrr_at_k"] == pytest.approx(0.75)
    assert report["hit_rate_at_k"] == pytest.approx(1.0)
    assert report["mean_precision_at_k"] == pytest.approx((2 / 3 + 1 / 2) / 2)
