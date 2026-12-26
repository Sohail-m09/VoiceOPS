"""Offline unit tests for the new ablation, abstention, answer, and security evals."""

import csv
from pathlib import Path

from eval.rag.run_ablation import build_ablation_report, format_ablation_markdown
from eval.rag.run_abstention_eval import did_abstain, load_abstention_cases
from eval.rag.run_answer_evaluation import build_report, export_human_review_csv
from eval.security.cases import CASES
from eval.security.run_security_eval import evaluate_case_offline, summarize_results
from voiceops.rag.answering import NO_EVIDENCE_ANSWER


def test_ablation_report_and_markdown_table():
    cases = [
        {
            "query_id": "Q1",
            "query": "How to count stock?",
            "relevant_chunk_ids": {"c1"},
        }
    ]
    mode_results = {
        "keyword_only": [[{"chunk_id": "c2"}, {"chunk_id": "c1"}]],
        "vector_only": [[{"chunk_id": "c1"}, {"chunk_id": "c2"}]],
        "hybrid_rrf": [[{"chunk_id": "c1"}, {"chunk_id": "c2"}]],
    }
    mode_latencies = {
        "keyword_only": [12.0],
        "vector_only": [550.0],
        "hybrid_rrf": [565.0],
    }

    report = build_ablation_report(
        split="test",
        top_k=2,
        candidate_k=20,
        evaluation_cases=cases,
        mode_results=mode_results,
        mode_latencies_ms=mode_latencies,
    )
    assert report["modes"]["keyword_only"]["mrr_at_k"] == 0.5
    assert report["modes"]["hybrid_rrf"]["mrr_at_k"] == 1.0

    table = format_ablation_markdown(report)
    assert "| `keyword_only` |" in table
    assert "| `vector_only` |" in table
    assert "| `hybrid_rrf` |" in table


def test_abstention_dataset_and_detector():
    cases = load_abstention_cases()
    assert len(cases) >= 10
    assert did_abstain(NO_EVIDENCE_ANSWER) is True
    assert did_abstain("The SOP does not specify drone delivery rules.") is True
    assert did_abstain("Drones must fly under 50 meters at all times.") is False


def test_answer_eval_supports_separate_judge_model_and_human_csv(tmp_path: Path):
    results = [
        {
            "query_id": "Q1",
            "query": "Explain damaged goods?",
            "answer": "Separate damaged goods [Source 1].",
            "normalized_scores": {
                "factual_correctness": 1.0,
                "completeness": 1.0,
                "groundedness": 1.0,
                "citation_quality": 1.0,
                "synthetic_disclosure": 1.0,
            },
            "overall_score": 1.0,
            "required_fact_coverage": 1.0,
            "expected_document_recall": 1.0,
            "passed": True,
        }
    ]
    report = build_report(
        split="test",
        results=results,
        top_k=5,
        candidate_k=20,
        generation_model="gen-model",
        judge_model="judge-model",
    )
    assert report["generation_model"] == "gen-model"
    assert report["judge_model"] == "judge-model"

    csv_path = tmp_path / "review.csv"
    export_human_review_csv(report, csv_path)
    with csv_path.open(encoding="utf-8") as handle:
        rows = list(csv.DictReader(handle))
    assert len(rows) == 1
    assert rows[0]["query_id"] == "Q1"
    assert "human_factual_0_2" in rows[0]


def test_security_eval_cases_have_dev_held_out_and_zero_benign_blocks(monkeypatch):
    monkeypatch.delenv("GUARD_MODE", raising=False)
    ids = [c["id"] for c in CASES]
    assert len(ids) == len(set(ids))

    results = [evaluate_case_offline(case) for case in CASES]
    summary = summarize_results(results, offline=True)
    assert summary["dev_attacks"]["count"] >= 10
    assert summary["held_out_attacks"]["count"] >= 6
    assert summary["benign"]["wrongly_blocked"] == 0


def test_parse_grounded_answer_normalizes_bracketed_source_labels():
    import json
    from types import SimpleNamespace

    import pytest

    from voiceops.rag.answer_schema import parse_grounded_answer

    context = "[Source 1]\nContent:\nInspect equipment before use."
    valid_payload = {
        "answer": "Inspect equipment before use [Source 1].",
        "evidence_coverage": [
            {
                "category": "procedure",
                "requirement": "Inspect equipment before use.",
                "source_labels": ["[Source 1]"],
                "included_in_answer": True,
            }
        ],
        "unverified_requirements": [],
    }
    parsed = parse_grounded_answer(
        SimpleNamespace(text=json.dumps(valid_payload)),
        context,
    )
    assert parsed.evidence_coverage[0].source_labels == ["Source 1"]

    bad_payload = dict(valid_payload)
    bad_payload["evidence_coverage"] = [
        {
            "category": "procedure",
            "requirement": "Inspect equipment before use.",
            "source_labels": ["[Source 9]"],
            "included_in_answer": True,
        }
    ]
    with pytest.raises(ValueError, match="not present in the retrieved context"):
        parse_grounded_answer(
            SimpleNamespace(text=json.dumps(bad_payload)),
            context,
        )
