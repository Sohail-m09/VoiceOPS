"""Validate the RAG evaluation datasets against the generated chunk manifest."""

from __future__ import annotations

import argparse
import json
from pathlib import Path
from typing import Any


def _read_jsonl(path: Path) -> list[dict[str, Any]]:
    records: list[dict[str, Any]] = []
    with path.open("r", encoding="utf-8") as file:
        for line_number, raw_line in enumerate(file, start=1):
            if not raw_line.strip():
                raise ValueError(f"{path}:{line_number}: blank lines are not allowed")
            try:
                record = json.loads(raw_line)
            except json.JSONDecodeError as exc:
                raise ValueError(f"{path}:{line_number}: invalid JSON: {exc}") from exc
            if not isinstance(record, dict):
                raise ValueError(f"{path}:{line_number}: each JSONL row must be an object")
            records.append(record)
    return records


def load_evaluation_cases(dataset_path: Path) -> list[dict[str, Any]]:
    """Load JSONL evaluation cases in the format expected by evaluate_retrieval."""

    records = _read_jsonl(dataset_path)

    if not records:
        raise ValueError(f"{dataset_path}: evaluation dataset cannot be empty")

    cases: list[dict[str, Any]] = []
    seen_query_ids: set[str] = set()

    for index, record in enumerate(records, start=1):
        location = f"{dataset_path}:{index}"

        query_id = record.get("query_id")
        query = record.get("query")
        relevant = record.get("relevant_chunk_ids")

        if not isinstance(query_id, str) or not query_id.strip():
            raise ValueError(f"{location}: query_id must be a non-empty string")

        if query_id in seen_query_ids:
            raise ValueError(f"{location}: duplicate query_id {query_id}")

        seen_query_ids.add(query_id)

        if not isinstance(query, str) or not query.strip():
            raise ValueError(f"{location}: query must be a non-empty string")

        if not isinstance(relevant, list) or not relevant:
            raise ValueError(
                f"{location}: relevant_chunk_ids must be a non-empty array"
            )

        if any(not isinstance(item, str) or not item.strip() for item in relevant):
            raise ValueError(
                f"{location}: every relevant chunk ID must be a non-empty string"
            )

        if len(relevant) != len(set(relevant)):
            raise ValueError(f"{location}: duplicate relevant chunk IDs")

        cases.append({
            **record,
            "relevant_chunk_ids": set(relevant),
        })

    return cases


def validate_datasets(
    manifest_path: Path,
    dev_path: Path,
    test_path: Path,
    *,
    expected_dev: int = 12,
    expected_test: int = 28,
) -> dict[str, int]:
    manifest = _read_jsonl(manifest_path)
    known_chunk_ids: set[str] = set()
    for index, chunk in enumerate(manifest, start=1):
        chunk_id = chunk.get("chunk_id")
        if not isinstance(chunk_id, str) or not chunk_id.strip():
            raise ValueError(f"{manifest_path}:{index}: missing or invalid chunk_id")
        if chunk_id in known_chunk_ids:
            raise ValueError(f"{manifest_path}:{index}: duplicate manifest chunk_id {chunk_id}")
        known_chunk_ids.add(chunk_id)

    dev_records = _read_jsonl(dev_path)
    test_records = _read_jsonl(test_path)
    if len(dev_records) != expected_dev:
        raise ValueError(f"Expected {expected_dev} dev queries, found {len(dev_records)}")
    if len(test_records) != expected_test:
        raise ValueError(f"Expected {expected_test} test queries, found {len(test_records)}")

    seen_query_ids: set[str] = set()
    for split_name, records in (("dev", dev_records), ("test", test_records)):
        for index, record in enumerate(records, start=1):
            location = f"{split_name}.jsonl:{index}"
            query_id = record.get("query_id")
            query = record.get("query")
            relevant = record.get("relevant_chunk_ids")

            if not isinstance(query_id, str) or not query_id.strip():
                raise ValueError(f"{location}: query_id must be a non-empty string")
            if query_id in seen_query_ids:
                raise ValueError(f"{location}: duplicate query_id {query_id}")
            seen_query_ids.add(query_id)

            if not isinstance(query, str) or not query.strip():
                raise ValueError(f"{location}: query must be a non-empty string")
            if not isinstance(relevant, list) or not relevant:
                raise ValueError(f"{location}: relevant_chunk_ids must be a non-empty array")
            if any(not isinstance(item, str) or not item.strip() for item in relevant):
                raise ValueError(f"{location}: every relevant chunk ID must be a non-empty string")
            if len(relevant) != len(set(relevant)):
                raise ValueError(f"{location}: duplicate relevant chunk IDs")
            unknown = sorted(set(relevant) - known_chunk_ids)
            if unknown:
                raise ValueError(f"{location}: unknown chunk IDs: {', '.join(unknown)}")

    return {
        "manifest_chunks": len(known_chunk_ids),
        "dev_queries": len(dev_records),
        "test_queries": len(test_records),
        "total_queries": len(dev_records) + len(test_records),
    }


def main() -> int:
    repo_root = Path(__file__).resolve().parents[2]
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--manifest",
        type=Path,
        default=repo_root / "eval" / "rag" / "artifacts" / "chunk_manifest.jsonl",
    )
    parser.add_argument(
        "--dev",
        type=Path,
        default=repo_root / "eval" / "rag" / "datasets" / "dev.jsonl",
    )
    parser.add_argument(
        "--test",
        type=Path,
        default=repo_root / "eval" / "rag" / "datasets" / "test.jsonl",
    )
    args = parser.parse_args()

    try:
        counts = validate_datasets(args.manifest, args.dev, args.test)
    except (OSError, ValueError) as exc:
        parser.error(str(exc))

    print("RAG evaluation datasets are valid.")
    for key, value in counts.items():
        print(f"{key.replace('_', ' ').title():16}: {value}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
