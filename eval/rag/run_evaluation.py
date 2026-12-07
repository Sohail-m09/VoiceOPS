"""Run retrieval evaluation against the isolated evaluation database."""

from __future__ import annotations

import argparse
import asyncio
import json
import math
import time
from pathlib import Path
from typing import Any

from sqlalchemy.ext.asyncio import async_sessionmaker

from eval.rag.database import create_eval_engine
from eval.rag.validate_dataset import load_evaluation_cases, validate_datasets
from voiceops.config import get_settings
from voiceops.rag.embeddings import create_gemini_client
from voiceops.rag.evaluation import evaluate_retrieval
from voiceops.rag.retrieval import retrieve_relevant_context


def build_report(
    *,
    split: str,
    metrics: dict[str, Any],
    evaluation_cases: list[dict[str, Any]],
    top_k: int,
    candidate_k: int,
    retrieval_stats: list[dict[str, Any]] | None = None,
) -> dict[str, Any]:
    """Add dataset metadata and run configuration to the metric results."""

    per_query = []

    if retrieval_stats is None:
        retrieval_stats = [{} for _ in evaluation_cases]

    if len(retrieval_stats) != len(evaluation_cases):
        raise ValueError("Retrieval statistics must match evaluation cases.")

    for case, result, stats in zip(
        evaluation_cases,
        metrics["per_query"],
        retrieval_stats,
        strict=True,
    ):
        per_query.append(
            {
                "query_id": case["query_id"],
                "category": case.get("category"),
                "difficulty": case.get("difficulty"),
                **result,
                **stats,
            }
        )

    report = {
        "evaluation": "VoiceOps RAG retrieval",
        "split": split,
        "top_k": top_k,
        "candidate_k": candidate_k,
        "query_count": metrics["query_count"],
        "mean_precision_at_k": metrics["mean_precision_at_k"],
        "mean_recall_at_k": metrics["mean_recall_at_k"],
        "mean_recall_at_1": metrics["mean_recall_at_1"],
        "mean_recall_at_3": metrics["mean_recall_at_3"],
        "average_retrieved_chunks": metrics["average_retrieved_chunks"],
        "mrr_at_k": metrics["mrr_at_k"],
        "hit_rate_at_k": metrics["hit_rate_at_k"],
        "per_query": per_query,
    }

    if retrieval_stats and all(retrieval_stats):
        report.update(
            {
                "average_context_char_count": (
                    sum(item["context_char_count"] for item in retrieval_stats)
                    / len(retrieval_stats)
                ),
                "average_estimated_context_tokens": (
                    sum(item["estimated_context_tokens"] for item in retrieval_stats)
                    / len(retrieval_stats)
                ),
                "average_retrieval_latency_ms": (
                    sum(item["retrieval_latency_ms"] for item in retrieval_stats)
                    / len(retrieval_stats)
                ),
            }
        )

    return report


def build_audit_report(
    *,
    split: str,
    evaluation_cases: list[dict[str, Any]],
    retrieval_results: list[list[dict[str, Any]]],
    top_k: int,
    candidate_k: int,
    retrieval_stats: list[dict[str, Any]] | None = None,
) -> dict[str, Any]:
    """Build a detailed audit of retrieved chunks and their relevance labels."""

    if retrieval_stats is None:
        retrieval_stats = [{} for _ in evaluation_cases]

    if len(retrieval_stats) != len(evaluation_cases):
        raise ValueError("Retrieval statistics must match evaluation cases.")

    per_query = []

    for case, results, stats in zip(
        evaluation_cases,
        retrieval_results,
        retrieval_stats,
        strict=True,
    ):
        relevant_ids = case["relevant_chunk_ids"]

        retrieved_chunks = []

        for rank, source in enumerate(results[:top_k], start=1):
            retrieved_chunks.append(
                {
                    "rank": rank,
                    "chunk_id": source["chunk_id"],
                    "is_labelled_relevant": source["chunk_id"] in relevant_ids,
                    "document_name": source.get("document_name"),
                    "file_name": source.get("file_name"),
                    "source_page": source.get("source_page"),
                    "rrf_score": source.get("rrf_score"),
                    "vector_rank": source.get("vector_rank"),
                    "keyword_rank": source.get("keyword_rank"),
                    "cosine_distance": source.get("cosine_distance"),
                    "similarity_score": source.get("similarity_score"),
                    "chunk_text": source.get("chunk_text"),
                }
            )

        per_query.append(
            {
                "query_id": case["query_id"],
                "category": case.get("category"),
                "difficulty": case.get("difficulty"),
                "query": case["query"],
                "expected_relevant_chunk_ids": sorted(relevant_ids),
                "retrieved_chunks": retrieved_chunks,
                **stats,
            }
        )

    return {
        "evaluation": "VoiceOps RAG retrieval audit",
        "split": split,
        "top_k": top_k,
        "candidate_k": candidate_k,
        "query_count": len(per_query),
        "per_query": per_query,
    }


async def run_evaluation(
    *,
    split: str,
    top_k: int = 5,
    candidate_k: int = 20,
    output_path: Path | None = None,
) -> dict[str, Any]:
    """Evaluate one dataset split using only the isolated evaluation database."""

    if split not in {"dev", "test"}:
        raise ValueError("Split must be either 'dev' or 'test'.")

    if top_k <= 0:
        raise ValueError("top_k must be positive.")

    if candidate_k < top_k:
        raise ValueError("candidate_k must be greater than or equal to top_k.")

    repo_root = Path(__file__).resolve().parents[2]
    manifest_path = repo_root / "eval" / "rag" / "artifacts" / "chunk_manifest.jsonl"
    dev_path = repo_root / "eval" / "rag" / "datasets" / "dev.jsonl"
    test_path = repo_root / "eval" / "rag" / "datasets" / "test.jsonl"

    # Validate both splits and all labels before accessing the database.
    validate_datasets(manifest_path, dev_path, test_path)

    dataset_path = dev_path if split == "dev" else test_path
    evaluation_cases = load_evaluation_cases(dataset_path)

    settings = get_settings()

    if settings.gemini_api_key is None:
        raise ValueError("GEMINI_API_KEY is required for RAG evaluation.")

    client = create_gemini_client(settings.gemini_api_key.get_secret_value())

    # This validates VOICEOPS_EVAL_DATABASE_URL before creating any engine.
    # It never imports or uses voiceops.database.connection.
    engine = create_eval_engine(settings)

    retrieval_results: list[list[dict[str, Any]]] = []
    retrieval_stats: list[dict[str, Any]] = []

    try:
        session_factory = async_sessionmaker(
            engine,
            expire_on_commit=False,
        )

        async with session_factory() as session:
            for case in evaluation_cases:
                start_time = time.perf_counter()

                retrieval = await retrieve_relevant_context(
                    session=session,
                    query_text=case["query"],
                    client=client,
                    model=settings.gemini_embedding_model,
                    dimensions=settings.gemini_embedding_dimensions,
                    top_k=top_k,
                    candidate_k=candidate_k,
                    rrf_constant=60,
                    max_context_chars=12_000,
                    metadata_filters={"evaluation_corpus": True},
                    include_source_text=True,
                )

                latency_ms = (time.perf_counter() - start_time) * 1000
                context_chars = retrieval["context_char_count"]

                retrieval_results.append(retrieval["sources"])

                retrieval_stats.append(
                    {
                        "retrieval_latency_ms": round(latency_ms, 2),
                        "context_char_count": context_chars,
                        "estimated_context_tokens": math.ceil(context_chars / 4),
                    }
                )

        metrics = evaluate_retrieval(
            evaluation_cases,
            retrieval_results,
            k=top_k,
        )

        report = build_report(
            split=split,
            metrics=metrics,
            evaluation_cases=evaluation_cases,
            top_k=top_k,
            candidate_k=candidate_k,
            retrieval_stats=retrieval_stats,
        )

        if output_path is None:
            output_path = (
                repo_root / "eval" / "rag" / "artifacts" / "reports" / f"{split}_report.json"
            )

        output_path.parent.mkdir(parents=True, exist_ok=True)
        output_path.write_text(
            json.dumps(report, indent=2, ensure_ascii=False),
            encoding="utf-8",
        )
        audit_report = build_audit_report(
            split=split,
            evaluation_cases=evaluation_cases,
            retrieval_results=retrieval_results,
            top_k=top_k,
            candidate_k=candidate_k,
            retrieval_stats=retrieval_stats,
        )

        audit_path = output_path.with_name(f"{split}_retrieval_audit.json")

        audit_path.write_text(
            json.dumps(audit_report, indent=2, ensure_ascii=False),
            encoding="utf-8",
        )
        print(f"Retrieval audit saved: {audit_path}")
        return report

    finally:
        await engine.dispose()


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--split",
        choices=("dev", "test"),
        required=True,
    )
    parser.add_argument("--top-k", type=int, default=5)
    parser.add_argument("--candidate-k", type=int, default=20)
    parser.add_argument("--output", type=Path)

    args = parser.parse_args()

    try:
        report = asyncio.run(
            run_evaluation(
                split=args.split,
                top_k=args.top_k,
                candidate_k=args.candidate_k,
                output_path=args.output,
            )
        )
    except (OSError, ValueError) as exc:
        parser.error(str(exc))

    print(f"RAG {report['split']} evaluation completed.")
    print(f"Queries evaluated: {report['query_count']}")
    print(f"Precision@{report['top_k']}: {report['mean_precision_at_k']:.4f}")
    print(f"Recall@{report['top_k']}: {report['mean_recall_at_k']:.4f}")
    print(f"MRR@{report['top_k']}: {report['mrr_at_k']:.4f}")
    print(f"Hit Rate@{report['top_k']}: {report['hit_rate_at_k']:.4f}")
    print(f"Recall@1: {report['mean_recall_at_1']:.4f}")
    print(f"Recall@3: {report['mean_recall_at_3']:.4f}")
    print(f"Average retrieved chunks: {report['average_retrieved_chunks']:.2f}")
    print(f"Average context characters: {report['average_context_char_count']:.2f}")
    print(f"Average estimated context tokens: {report['average_estimated_context_tokens']:.2f}")
    print(f"Average retrieval latency: {report['average_retrieval_latency_ms']:.2f} ms")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
