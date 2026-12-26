
"""Evaluate Supervisor routing on operational development or test datasets."""

import argparse
import asyncio
import json
import time
from pathlib import Path
from typing import Any

from voiceops.agents.supervisor import SupervisorAgent

PROJECT_ROOT = Path(__file__).resolve().parents[2]
DATASET_DIR = PROJECT_ROOT / "eval" / "supervisor" / "datasets"
REPORT_DIR = PROJECT_ROOT / "eval" / "supervisor" / "artifacts" / "reports"

AGENTS = [
    "inventory",
    "order",
    "shipment",
    "knowledge",
    "approvals",
]

REQUEST_DELAY_SECONDS = 5


def expected_intent(expected_agents: list[str]) -> str:
    """Derive expected intent from the expected specialist agents."""

    if not expected_agents:
        return "unknown"

    if len(expected_agents) > 1:
        return "mixed"

    return expected_agents[0]


def load_dataset(split: str) -> tuple[Path, list[dict[str, Any]]]:
    """Load the selected operational dataset."""

    dataset_path = DATASET_DIR / f"operational_{split}.jsonl"

    with dataset_path.open("r", encoding="utf-8") as file:
        queries = [
            json.loads(line)
            for line in file
            if line.strip()
        ]

    return dataset_path, queries


def calculate_agent_metrics(
    results: list[dict[str, Any]],
) -> dict[str, dict[str, Any]]:
    """Calculate one-vs-rest metrics for each agent."""

    successful_results = [
        result
        for result in results
        if result["error"] is None
    ]

    metrics: dict[str, dict[str, Any]] = {}

    for agent in AGENTS:
        true_positive = 0
        false_positive = 0
        false_negative = 0

        for result in successful_results:
            expected = set(result["expected_agents"])
            predicted = set(result["predicted_agents"])

            if agent in expected and agent in predicted:
                true_positive += 1
            elif agent not in expected and agent in predicted:
                false_positive += 1
            elif agent in expected and agent not in predicted:
                false_negative += 1

        precision = (
            true_positive / (true_positive + false_positive)
            if true_positive + false_positive
            else 0.0
        )

        recall = (
            true_positive / (true_positive + false_negative)
            if true_positive + false_negative
            else 0.0
        )

        f1 = (
            2 * precision * recall / (precision + recall)
            if precision + recall
            else 0.0
        )

        metrics[agent] = {
            "true_positive": true_positive,
            "false_positive": false_positive,
            "false_negative": false_negative,
            "support": true_positive + false_negative,
            "precision": round(precision, 4),
            "recall": round(recall, 4),
            "f1_score": round(f1, 4),
        }

    return metrics


async def evaluate(split: str) -> None:
    """Evaluate operational routing using the configured Gemini model."""

    dataset_path, queries = load_dataset(split)
    supervisor = SupervisorAgent()

    results: list[dict[str, Any]] = []

    print(f"\nSupervisor Operational {split.title()} Evaluation")
    print(f"Dataset: {dataset_path}")
    print(f"Total questions: {len(queries)}")
    print("-" * 85)

    for index, item in enumerate(queries, start=1):
        query_id = item["query_id"]
        query = item["query"]
        expected_agents = sorted(set(item["expected_agents"]))
        expected_request_intent = expected_intent(expected_agents)

        # Stay below Gemini free-tier request-per-minute limits.
        await asyncio.sleep(REQUEST_DELAY_SECONDS)

        start_time = time.perf_counter()

        try:
            for attempt in range(1, 5):
                try:
                    intent, selected_agents = await supervisor.classify_request(query)
                    break
                except Exception as retry_exc:
                    code = (
                        getattr(retry_exc, "status_code", None)
                        or getattr(retry_exc, "code", None)
                    )
                    if code in {429, 500, 502, 503, 504} and attempt < 4:
                        wait = min(8 * attempt, 30)
                        print(
                            f"    Temporary API error {code}; retrying in {wait}s "
                            f"({attempt}/4)..."
                        )
                        await asyncio.sleep(wait)
                        continue
                    raise

            latency_ms = round(
                (time.perf_counter() - start_time) * 1000,
                2,
            )

            predicted_agents = sorted(set(selected_agents))
            predicted_request_intent = str(intent)

            correct = (
                predicted_agents == expected_agents
                and predicted_request_intent == expected_request_intent
            )

            result = {
                "query_id": query_id,
                "query": query,
                "expected_agents": expected_agents,
                "expected_intent": expected_request_intent,
                "predicted_agents": predicted_agents,
                "predicted_intent": predicted_request_intent,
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
                "expected_agents": expected_agents,
                "expected_intent": expected_request_intent,
                "predicted_agents": [],
                "predicted_intent": "error",
                "correct": False,
                "latency_ms": latency_ms,
                "error": f"{type(exc).__name__}: {exc}",
            }

        results.append(result)

        status = "PASS" if result["correct"] else "FAIL"

        print(
            f"[{index:02}/{len(queries)}] "
            f"{query_id} | {status} | "
            f"Expected: {expected_agents} | "
            f"Predicted: {result['predicted_agents']} | "
            f"Latency: {latency_ms} ms"
        )

        if result["error"]:
            print(f"    API/Runtime Error: {result['error']}")

    total = len(results)
    successful_results = [
        result for result in results if result["error"] is None
    ]

    correct_count = sum(result["correct"] for result in results)
    api_failure_count = total - len(successful_results)

    successful_correct = sum(
        result["correct"] for result in successful_results
    )

    successful_accuracy = (
        successful_correct / len(successful_results)
        if successful_results
        else 0.0
    )

    end_to_end_accuracy = correct_count / total if total else 0.0

    average_latency = (
        round(
            sum(result["latency_ms"] for result in results) / total,
            2,
        )
        if total
        else 0.0
    )

    no_dispatch_results = [
        result
        for result in successful_results
        if not result["expected_agents"]
    ]

    no_dispatch_correct = sum(
        result["correct"] for result in no_dispatch_results
    )

    no_dispatch_accuracy = (
        no_dispatch_correct / len(no_dispatch_results)
        if no_dispatch_results
        else None
    )

    agent_metrics = calculate_agent_metrics(results)

    report = {
        "evaluation": f"supervisor_operational_{split}",
        "dataset": str(dataset_path.relative_to(PROJECT_ROOT)),
        "query_count": total,
        "successful_predictions": len(successful_results),
        "correct_count": correct_count,
        "incorrect_count": total - correct_count,
        "api_failure_count": api_failure_count,
        "successful_routing_accuracy": round(successful_accuracy, 4),
        "successful_routing_accuracy_percent": round(
            successful_accuracy * 100, 2
        ),
        "end_to_end_accuracy": round(end_to_end_accuracy, 4),
        "end_to_end_accuracy_percent": round(
            end_to_end_accuracy * 100, 2
        ),
        "no_dispatch_accuracy": (
            round(no_dispatch_accuracy, 4)
            if no_dispatch_accuracy is not None
            else None
        ),
        "no_dispatch_query_count": len(no_dispatch_results),
        "average_latency_ms": average_latency,
        "per_agent_metrics": agent_metrics,
        "results": results,
    }

    REPORT_DIR.mkdir(parents=True, exist_ok=True)

    report_path = REPORT_DIR / f"operational_{split}_report.json"

    report_path.write_text(
        json.dumps(report, indent=2),
        encoding="utf-8",
    )

    print("\n" + "=" * 85)
    print(f"SUPERVISOR OPERATIONAL {split.upper()} SUMMARY")
    print("=" * 85)
    print(f"Total questions              : {total}")
    print(f"Correct predictions          : {correct_count}")
    print(f"Incorrect predictions        : {total - correct_count}")
    print(f"API failures                 : {api_failure_count}")
    print(
        f"Successful routing accuracy : "
        f"{report['successful_routing_accuracy_percent']}%"
    )
    print(
        f"End-to-end accuracy         : "
        f"{report['end_to_end_accuracy_percent']}%"
    )
    print(f"Average latency              : {average_latency} ms")

    print("\nPER-AGENT METRICS")

    for agent, metric in agent_metrics.items():
        print(
            f"{agent:12} | "
            f"Precision: {metric['precision']:.2f} | "
            f"Recall: {metric['recall']:.2f} | "
            f"F1: {metric['f1_score']:.2f} | "
            f"Support: {metric['support']}"
        )

    print(f"\nNo-dispatch accuracy         : {report['no_dispatch_accuracy']}")
    print(f"Report saved                 : {report_path}")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(
        description="Evaluate VoiceOps operational Supervisor routing."
    )

    parser.add_argument(
        "--split",
        choices=["dev", "test"],
        required=True,
        help="Dataset split to evaluate.",
    )

    arguments = parser.parse_args()

    asyncio.run(evaluate(arguments.split))
