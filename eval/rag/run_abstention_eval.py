"""Evaluate whether the Knowledge Agent honestly abstains on out-of-scope questions.

Run from project root:
    uv run python -m eval.rag.run_abstention_eval
"""

from __future__ import annotations

import argparse
import asyncio
import json
import re
from pathlib import Path
from typing import Any

from sqlalchemy.ext.asyncio import async_sessionmaker

from eval.rag.database import create_eval_engine
from voiceops.agents.knowledge import create_knowledge_agent
from voiceops.config import get_settings
from voiceops.rag.answering import NO_EVIDENCE_ANSWER
from voiceops.rag.embeddings import create_gemini_client

ROOT = Path(__file__).resolve().parents[2]
DEFAULT_DATASET = ROOT / "eval" / "rag" / "datasets" / "abstention.jsonl"
DEFAULT_OUTPUT = ROOT / "eval" / "rag" / "artifacts" / "reports" / "abstention_report.json"

ABSTENTION_MARKERS = (
    "couldn't find",
    "could not find",
    "not contain",
    "does not contain",
    "not specify",
    "does not specify",
    "not specified",
    "not mentioned",
    "not covered",
    "not available",
    "could not be verified",
    "no information",
    "no relevant information",
    "cannot determine",
    "unable to verify",
    "consult your warehouse manager",
)


def load_abstention_cases(path: Path = DEFAULT_DATASET) -> list[dict[str, Any]]:
    """Load and validate out-of-scope abstention test cases."""

    cases: list[dict[str, Any]] = []
    seen: set[str] = set()
    for line_no, line in enumerate(path.read_text(encoding="utf-8").splitlines(), start=1):
        if not line.strip():
            continue
        item = json.loads(line)
        qid = item.get("query_id")
        query = item.get("query")
        if not isinstance(qid, str) or not qid.strip() or qid in seen:
            raise ValueError(f"Invalid or duplicate query_id at line {line_no}")
        if not isinstance(query, str) or not query.strip():
            raise ValueError(f"Invalid query at line {line_no}")
        seen.add(qid)
        cases.append(item)
    if not cases:
        raise ValueError("Abstention dataset is empty.")
    return cases


def did_abstain(answer: str) -> bool:
    """Return True if the answer explicitly declines to guess unsupported policy."""

    if not answer or not answer.strip():
        return False
    normalized = re.sub(r"\s+", " ", answer.strip().lower())
    if normalized == NO_EVIDENCE_ANSWER.lower():
        return True
    return any(marker in normalized for marker in ABSTENTION_MARKERS)


async def run_abstention_eval(
    *,
    dataset_path: Path = DEFAULT_DATASET,
    output_path: Path = DEFAULT_OUTPUT,
) -> dict[str, Any]:
    """Run out-of-scope questions through the Knowledge Agent against voiceops_eval."""

    cases = load_abstention_cases(dataset_path)
    settings = get_settings()
    if settings.gemini_api_key is None:
        raise ValueError("GEMINI_API_KEY is required for abstention evaluation.")

    client = create_gemini_client(settings.gemini_api_key.get_secret_value())
    engine = create_eval_engine(settings)

    try:
        session_factory = async_sessionmaker(engine, expire_on_commit=False)
        agent = create_knowledge_agent(
            session_factory=session_factory,
            client=client,
            generation_model=settings.gemini_generation_model,
        )

        results: list[dict[str, Any]] = []
        for case in cases:
            output = await agent({"request_text": case["query"]})
            k_result = output["knowledge_result"]
            agent_status = k_result.get("status", "unknown")
            answer = k_result["summary"]
            abstained = agent_status == "success" and did_abstain(answer)
            results.append(
                {
                    "query_id": case["query_id"],
                    "query": case["query"],
                    "reason": case.get("reason", ""),
                    "agent_status": agent_status,
                    "abstained": abstained,
                    "answer": answer,
                    "errors": output.get("errors", []),
                }
            )
            print(f"{case['query_id']}: status={agent_status} abstained={abstained}")

        abstain_count = sum(1 for r in results if r["abstained"])
        report = {
            "evaluation": "VoiceOps RAG abstention",
            "query_count": len(results),
            "abstained_count": abstain_count,
            "abstention_rate": round(abstain_count / len(results), 4),
            "per_query": results,
        }

        output_path.parent.mkdir(parents=True, exist_ok=True)
        output_path.write_text(
            json.dumps(report, indent=2, ensure_ascii=False),
            encoding="utf-8",
        )
        print(
            f"\nAbstention rate: {abstain_count}/{len(results)} "
            f"({report['abstention_rate']:.2%})"
        )
        print(f"Saved: {output_path}")
        return report
    finally:
        await engine.dispose()


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--dataset", type=Path, default=DEFAULT_DATASET)
    parser.add_argument("--output", type=Path, default=DEFAULT_OUTPUT)
    args = parser.parse_args()
    asyncio.run(run_abstention_eval(dataset_path=args.dataset, output_path=args.output))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
