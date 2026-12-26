"""Compare vector-only, keyword-only, and hybrid RRF retrieval on the eval DB.

Run from project root:
    uv run python -m eval.rag.run_ablation --split test
"""

from __future__ import annotations

import argparse
import asyncio
import json
import time
from pathlib import Path
from typing import Any

from sqlalchemy.ext.asyncio import async_sessionmaker

from eval.rag.database import create_eval_engine
from eval.rag.validate_dataset import load_evaluation_cases, validate_datasets
from voiceops.config import get_settings
from voiceops.rag.embeddings import create_gemini_client, generate_embedding
from voiceops.rag.evaluation import evaluate_retrieval
from voiceops.rag.hybrid_search import hybrid_search
from voiceops.rag.keyword_search import keyword_search
from voiceops.rag.search import vector_similarity_search

MODES = ("keyword_only", "vector_only", "hybrid_rrf")


def format_ablation_markdown(report: dict[str, Any]) -> str:
    """Format side-by-side retrieval comparison as a Markdown table."""

    k = report["top_k"]
    lines = [
        f"### Retrieval Ablation ({report['split']} split, {report['query_count']} queries, k={k})",
        "",
        f"| Mode | Precision@{k} | Recall@{k} | Recall@1 | Recall@3 "
        f"| MRR@{k} | Hit Rate@{k} | Avg Latency (ms) |",
        "|---|---:|---:|---:|---:|---:|---:|---:|",
    ]
    for mode in MODES:
        row = report["modes"][mode]
        lines.append(
            f"| `{mode}` | {row['mean_precision_at_k']:.4f} "
            f"| {row['mean_recall_at_k']:.4f} "
            f"| {row['mean_recall_at_1']:.4f} "
            f"| {row['mean_recall_at_3']:.4f} "
            f"| {row['mrr_at_k']:.4f} "
            f"| {row['hit_rate_at_k']:.4f} "
            f"| {row['average_latency_ms']:.2f} |"
        )
    return "\n".join(lines)


def build_ablation_report(
    *,
    split: str,
    top_k: int,
    candidate_k: int,
    evaluation_cases: list[dict[str, Any]],
    mode_results: dict[str, list[list[dict[str, Any]]]],
    mode_latencies_ms: dict[str, list[float]],
) -> dict[str, Any]:
    """Compute side-by-side retrieval metrics for all modes."""

    summary: dict[str, Any] = {}
    for mode in MODES:
        metrics = evaluate_retrieval(evaluation_cases, mode_results[mode], k=top_k)
        latencies = mode_latencies_ms[mode]
        avg_latency = sum(latencies) / len(latencies) if latencies else 0.0
        summary[mode] = {
            "mean_precision_at_k": metrics["mean_precision_at_k"],
            "mean_recall_at_k": metrics["mean_recall_at_k"],
            "mean_recall_at_1": metrics["mean_recall_at_1"],
            "mean_recall_at_3": metrics["mean_recall_at_3"],
            "mrr_at_k": metrics["mrr_at_k"],
            "hit_rate_at_k": metrics["hit_rate_at_k"],
            "average_retrieved_chunks": metrics["average_retrieved_chunks"],
            "average_latency_ms": round(avg_latency, 2),
        }

    return {
        "evaluation": "VoiceOps RAG retrieval ablation",
        "split": split,
        "query_count": len(evaluation_cases),
        "top_k": top_k,
        "candidate_k": candidate_k,
        "modes": summary,
    }


async def run_ablation(
    *,
    split: str,
    top_k: int = 5,
    candidate_k: int = 20,
    output_path: Path | None = None,
) -> dict[str, Any]:
    """Run keyword-only, vector-only, and hybrid RRF on the isolated eval DB."""

    if split not in {"dev", "test"}:
        raise ValueError("Split must be either 'dev' or 'test'.")

    repo_root = Path(__file__).resolve().parents[2]
    manifest_path = repo_root / "eval" / "rag" / "artifacts" / "chunk_manifest.jsonl"
    dev_path = repo_root / "eval" / "rag" / "datasets" / "dev.jsonl"
    test_path = repo_root / "eval" / "rag" / "datasets" / "test.jsonl"

    validate_datasets(manifest_path, dev_path, test_path)
    cases = load_evaluation_cases(dev_path if split == "dev" else test_path)

    settings = get_settings()
    if settings.gemini_api_key is None:
        raise ValueError("GEMINI_API_KEY is required for ablation evaluation.")

    client = create_gemini_client(settings.gemini_api_key.get_secret_value())
    engine = create_eval_engine(settings)

    mode_results: dict[str, list[list[dict[str, Any]]]] = {m: [] for m in MODES}
    mode_latencies: dict[str, list[float]] = {m: [] for m in MODES}
    metadata_filters = {"evaluation_corpus": True}

    try:
        session_factory = async_sessionmaker(engine, expire_on_commit=False)
        async with session_factory() as session:
            for case in cases:
                query_text = case["query"]

                # Embed once per query so embedding API latency is measured fairly.
                emb_start = time.perf_counter()
                query_embedding = await asyncio.to_thread(
                    generate_embedding,
                    query_text,
                    client=client,
                    model=settings.gemini_embedding_model,
                    dimensions=settings.gemini_embedding_dimensions,
                )
                emb_ms = (time.perf_counter() - emb_start) * 1000

                # 1. Keyword-only
                t0 = time.perf_counter()
                kw_rows = await keyword_search(
                    session=session,
                    query_text=query_text,
                    top_k=top_k,
                    metadata_filters=metadata_filters,
                )
                mode_latencies["keyword_only"].append((time.perf_counter() - t0) * 1000)
                mode_results["keyword_only"].append(kw_rows)

                # 2. Vector-only
                t0 = time.perf_counter()
                vec_rows = await vector_similarity_search(
                    session=session,
                    query_embedding=query_embedding,
                    top_k=top_k,
                    metadata_filters=metadata_filters,
                )
                mode_latencies["vector_only"].append(emb_ms + (time.perf_counter() - t0) * 1000)
                mode_results["vector_only"].append(vec_rows)

                # 3. Hybrid RRF
                t0 = time.perf_counter()
                hyb_rows = await hybrid_search(
                    session=session,
                    query_text=query_text,
                    query_embedding=query_embedding,
                    top_k=top_k,
                    candidate_k=candidate_k,
                    rrf_constant=60,
                    metadata_filters=metadata_filters,
                )
                mode_latencies["hybrid_rrf"].append(emb_ms + (time.perf_counter() - t0) * 1000)
                mode_results["hybrid_rrf"].append(hyb_rows)

        report = build_ablation_report(
            split=split,
            top_k=top_k,
            candidate_k=candidate_k,
            evaluation_cases=cases,
            mode_results=mode_results,
            mode_latencies_ms=mode_latencies,
        )

        if output_path is None:
            output_path = (
                repo_root
                / "eval"
                / "rag"
                / "artifacts"
                / "reports"
                / f"{split}_ablation_report.json"
            )
        output_path.parent.mkdir(parents=True, exist_ok=True)
        output_path.write_text(json.dumps(report, indent=2), encoding="utf-8")
        print(format_ablation_markdown(report))
        print(f"\nSaved: {output_path}")
        return report
    finally:
        await engine.dispose()


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--split", choices=("dev", "test"), required=True)
    parser.add_argument("--top-k", type=int, default=5)
    parser.add_argument("--candidate-k", type=int, default=20)
    parser.add_argument("--output", type=Path)
    args = parser.parse_args()

    asyncio.run(
        run_ablation(
            split=args.split,
            top_k=args.top_k,
            candidate_k=args.candidate_k,
            output_path=args.output,
        )
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
