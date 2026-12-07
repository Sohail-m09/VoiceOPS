
import json
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parents[2]
ANSWER_DIR = ROOT / "eval" / "rag" / "answer_dataset"
RETRIEVAL_DIR = ROOT / "eval" / "rag" / "datasets"

REQUIRED_FIELDS = {
    "query_id",
    "query",
    "expected_source_documents",
    "reference_answer",
    "required_facts",
    "should_abstain",
    "require_synthetic_disclosure",
}


def load_jsonl(path: Path) -> list[dict[str, Any]]:
    if not path.exists():
        raise FileNotFoundError(f"Required file not found: {path}")

    records = []
    for line_number, line in enumerate(
        path.read_text(encoding="utf-8").splitlines(), start=1
    ):
        if not line.strip():
            continue

        try:
            record = json.loads(line)
        except json.JSONDecodeError as exc:
            raise ValueError(
                f"{path.name}, line {line_number}: invalid JSON: {exc}"
            ) from exc

        if not isinstance(record, dict):
            raise ValueError(
                f"{path.name}, line {line_number}: each record must be a JSON object."
            )

        records.append(record)

    return records


def validate_split(split: str) -> int:
    answer_path = ANSWER_DIR / f"{split}.jsonl"
    retrieval_path = RETRIEVAL_DIR / f"{split}.jsonl"

    answers = load_jsonl(answer_path)
    retrieval_records = load_jsonl(retrieval_path)

    if not answers:
        raise ValueError(f"{split}: answer dataset is empty.")

    retrieval_by_id = {}
    for record in retrieval_records:
        query_id = record.get("query_id")
        if not query_id or query_id in retrieval_by_id:
            raise ValueError(
                f"{split}: missing or duplicate query ID in retrieval dataset: {query_id}"
            )
        retrieval_by_id[query_id] = record

    answer_ids = set()

    for index, record in enumerate(answers, start=1):
        missing = REQUIRED_FIELDS - record.keys()
        if missing:
            raise ValueError(
                f"{split}, record {index}: missing fields: {sorted(missing)}"
            )

        query_id = record["query_id"]

        if not isinstance(query_id, str) or not query_id.strip():
            raise ValueError(f"{split}, record {index}: invalid query_id.")

        if query_id in answer_ids:
            raise ValueError(f"{split}: duplicate answer query_id: {query_id}")
        answer_ids.add(query_id)

        retrieval_record = retrieval_by_id.get(query_id)
        if retrieval_record is None:
            raise ValueError(
                f"{split}: {query_id} does not exist in the retrieval dataset."
            )

        if record["query"] != retrieval_record.get("query"):
            raise ValueError(
                f"{split}: query text mismatch for {query_id}."
            )

        if not isinstance(record["query"], str) or not record["query"].strip():
            raise ValueError(f"{split}: {query_id} has an empty query.")

        if (
            not isinstance(record["expected_source_documents"], list)
            or not record["expected_source_documents"]
            or not all(
                isinstance(item, str) and item.strip()
                for item in record["expected_source_documents"]
            )
        ):
            raise ValueError(
                f"{split}: {query_id} must have non-empty source document names."
            )

        if (
            not isinstance(record["reference_answer"], str)
            or not record["reference_answer"].strip()
        ):
            raise ValueError(f"{split}: {query_id} has an empty reference answer.")

        if (
            not isinstance(record["required_facts"], list)
            or not record["required_facts"]
            or not all(
                isinstance(item, str) and item.strip()
                for item in record["required_facts"]
            )
        ):
            raise ValueError(
                f"{split}: {query_id} must have a non-empty required_facts list."
            )

        if type(record["should_abstain"]) is not bool:
            raise ValueError(
                f"{split}: {query_id} should_abstain must be a boolean."
            )

        if type(record["require_synthetic_disclosure"]) is not bool:
            raise ValueError(
                f"{split}: {query_id} require_synthetic_disclosure must be a boolean."
            )

    if answer_ids != set(retrieval_by_id):
        missing_answers = sorted(set(retrieval_by_id) - answer_ids)
        extra_answers = sorted(answer_ids - set(retrieval_by_id))
        raise ValueError(
            f"{split}: answer/retrieval IDs do not match. "
            f"Missing answers: {missing_answers}; extra answers: {extra_answers}"
        )

    print(f"{split.upper()} answer dataset: {len(answers)} records valid.")
    return len(answers)


def main() -> None:
    total = 0

    for split in ("dev", "test"):
        answer_path = ANSWER_DIR / f"{split}.jsonl"

        # Test references will be added after the development split is verified.
        if split == "test" and not answer_path.exists():
            print("TEST answer dataset: not created yet (skipped).")
            continue

        total += validate_split(split)

    print(f"\nTotal answer records validated: {total}")
    print("Answer dataset validation passed.")


if __name__ == "__main__":
    main()
