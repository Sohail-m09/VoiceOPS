
"""Evaluate Gemini Supervisor routing on the existing RAG development dataset."""

import asyncio
import json
import time
from pathlib import Path
from typing import Any

from voiceops.agents.supervisor import SupervisorAgent


PROJECT_ROOT = Path(__file__).resolve().parents[2]
DATASET_PATH = PROJECT_ROOT / "eval" / "rag" / "datasets" / "test.jsonl"
REPORT_PATH = (
    PROJECT_ROOT
    / "eval"
    / "supervisor"
    / "artifacts"
    / "reports"
    / "test_report.json"
)

EXPECTED_AGENTS = ["knowledge"]


def load_queries() -> list[dict[str, Any]]:
    """Load the existing RAG development questions."""
    with DATASET_PATH.open("r", encoding="utf-8") as file:
        return [json.loads(line) for line in file if line.strip()]


async def evaluate() -> None:
    """Run real Gemini classification and measure routing performance."""
    queries = load_queries()
    supervisor = SupervisorAgent()

    results: list[dict[str, Any]] = []

    print(f"\nSupervisor Test Evaluation")
    print(f"Dataset: {DATASET_PATH}")
    print(f"Total questions: {len(queries)}")
    print("-" * 75)

    for index, item in enumerate(queries, start=1):
        query_id = item["query_id"]
        query = item["query"]

        # Stay below Gemini free-tier request-per-minute limits.
        await asyncio.sleep(5)

        start_time = time.perf_counter()

        try:
            intent, selected_agents = await supervisor.classify_request(query)

            latency_ms = round(
                (time.perf_counter() - start_time) * 1000,
                2,
            )

            predicted_agents = sorted(set(selected_agents))
            intent_value = str(intent)

            correct = (
                intent_value == "knowledge"
                and predicted_agents == EXPECTED_AGENTS
            )

            result = {
                "query_id": query_id,
                "query": query,
                "expected_agents": EXPECTED_AGENTS,
                "predicted_intent": intent_value,
                "predicted_agents": predicted_agents,
                "correct": correct,
                "latency_ms": latency_ms,
                "error": None,
            }

        except Exception as exc:
            latency_ms = round(
                (time.perf_counter() - start_time) * 1000,
                2,
            )

            result = {
                "query_id": query_id,
                "query": query,
                "expected_agents": EXPECTED_AGENTS,
                "predicted_intent": "error",
                "predicted_agents": [],
                "correct": False,
                "latency_ms": latency_ms,
                "error": f"{type(exc).__name__}: {exc}",
            }

        results.append(result)

        status = "PASS" if result["correct"] else "FAIL"

        print(
            f"[{index:02}/{len(queries)}] "
            f"{query_id} | {status} | "
            f"Intent: {result['predicted_intent']} | "
            f"Agents: {result['predicted_agents']} | "
            f"Latency: {result['latency_ms']} ms"
        )

        if result["error"]:
            print(f"    Error: {result['error']}")

    total = len(results)
    correct_count = sum(result["correct"] for result in results)
    failure_count = sum(result["error"] is not None for result in results)

    average_latency = (
        round(
            sum(result["latency_ms"] for result in results) / total,
            2,
        )
        if total
        else 0
    )

    report = {
        "evaluation": "supervisor_test",
        "dataset": str(DATASET_PATH.relative_to(PROJECT_ROOT)),
        "expected_agents": EXPECTED_AGENTS,
        "query_count": total,
        "correct_count": correct_count,
        "incorrect_count": total - correct_count,
        "accuracy": round(correct_count / total, 4) if total else 0,
        "accuracy_percent": round(correct_count / total * 100, 2)
        if total
        else 0,
        "api_failure_count": failure_count,
        "average_latency_ms": average_latency,
        "results": results,
    }

    REPORT_PATH.parent.mkdir(parents=True, exist_ok=True)
    REPORT_PATH.write_text(
        json.dumps(report, indent=2),
        encoding="utf-8",
    )

    print("\n" + "=" * 75)
    print("SUPERVISOR TEST EVALUATION SUMMARY")
    print("=" * 75)
    print(f"Total questions     : {total}")
    print(f"Correct predictions : {correct_count}")
    print(f"Incorrect           : {total - correct_count}")
    print(f"Accuracy            : {report['accuracy_percent']}%")
    print(f"API failures        : {failure_count}")
    print(f"Average latency     : {average_latency} ms")
    print(f"Report saved        : {REPORT_PATH}")


if __name__ == "__main__":
    asyncio.run(evaluate())
