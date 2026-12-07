from eval.rag.run_evaluation import build_audit_report, build_report


def test_build_report_preserves_query_metadata():
    cases = [
        {
            "query_id": "DEV-001",
            "query": "Check stock for SKU P101",
            "category": "inventory",
            "difficulty": "easy",
            "relevant_chunk_ids": {"chunk-001"},
        }
    ]

    metrics = {
        "k": 5,
        "query_count": 1,
        "mean_precision_at_k": 1.0,
        "mean_recall_at_k": 1.0,
        "mrr_at_k": 1.0,
        "hit_rate_at_k": 1.0,
        "mean_recall_at_1": 1.0,
        "mean_recall_at_3": 1.0,
        "average_retrieved_chunks": 1.0,
        "per_query": [
            {
                "query": "Check stock for SKU P101",
                "retrieved_count": 1,
                "relevant_count": 1,
                "first_relevant_rank": 1,
                "precision_at_k": 1.0,
                "recall_at_k": 1.0,
                "reciprocal_rank_at_k": 1.0,
                "hit_rate_at_k": 1.0,
                "recall_at_1": 1.0,
                "recall_at_3": 1.0,
            }
        ],
    }

    report = build_report(
        split="dev",
        metrics=metrics,
        evaluation_cases=cases,
        top_k=5,
        candidate_k=20,
    )

    assert report["split"] == "dev"
    assert report["query_count"] == 1
    assert report["per_query"][0]["query_id"] == "DEV-001"
    assert report["per_query"][0]["category"] == "inventory"
    assert report["per_query"][0]["difficulty"] == "easy"
    assert report["per_query"][0]["first_relevant_rank"] == 1


def test_build_audit_report_includes_ranked_retrieval_evidence():
    cases = [
        {
            "query_id": "DEV-001",
            "query": "Check stock for SKU P101",
            "category": "inventory",
            "difficulty": "easy",
            "relevant_chunk_ids": {"chunk-001"},
        }
    ]

    retrieval_results = [
        [
            {
                "chunk_id": "chunk-002",
                "document_name": "Inventory SOP",
                "file_name": "inventory.pdf",
                "source_page": 2,
                "rrf_score": 0.03,
                "vector_rank": 1,
                "keyword_rank": 2,
                "chunk_text": "Check inventory records.",
            },
            {
                "chunk_id": "chunk-001",
                "document_name": "Stock SOP",
                "file_name": "stock.pdf",
                "source_page": 4,
                "rrf_score": 0.02,
                "vector_rank": 3,
                "keyword_rank": 1,
                "chunk_text": "Verify available stock.",
            },
        ]
    ]

    report = build_audit_report(
        split="dev",
        evaluation_cases=cases,
        retrieval_results=retrieval_results,
        top_k=5,
        candidate_k=20,
    )

    query = report["per_query"][0]

    assert query["query_id"] == "DEV-001"
    assert query["expected_relevant_chunk_ids"] == ["chunk-001"]

    assert query["retrieved_chunks"][0]["rank"] == 1
    assert query["retrieved_chunks"][0]["is_labelled_relevant"] is False

    assert query["retrieved_chunks"][1]["rank"] == 2
    assert query["retrieved_chunks"][1]["is_labelled_relevant"] is True
    assert query["retrieved_chunks"][1]["chunk_text"] == ("Verify available stock.")


def test_reports_include_retrieval_telemetry():
    cases = [
        {
            "query_id": "DEV-001",
            "query": "Check stock for SKU P101",
            "category": "inventory",
            "difficulty": "easy",
            "relevant_chunk_ids": {"chunk-001"},
        }
    ]

    metrics = {
        "query_count": 1,
        "mean_precision_at_k": 1.0,
        "mean_recall_at_k": 1.0,
        "mean_recall_at_1": 1.0,
        "mean_recall_at_3": 1.0,
        "average_retrieved_chunks": 1.0,
        "mrr_at_k": 1.0,
        "hit_rate_at_k": 1.0,
        "per_query": [
            {
                "query": "Check stock for SKU P101",
                "retrieved_count": 1,
                "relevant_count": 1,
                "first_relevant_rank": 1,
                "precision_at_k": 1.0,
                "recall_at_k": 1.0,
                "recall_at_1": 1.0,
                "recall_at_3": 1.0,
                "reciprocal_rank_at_k": 1.0,
                "hit_rate_at_k": 1.0,
            }
        ],
    }

    retrieval_stats = [
        {
            "retrieval_latency_ms": 125.5,
            "context_char_count": 800,
            "estimated_context_tokens": 200,
        }
    ]

    report = build_report(
        split="dev",
        metrics=metrics,
        evaluation_cases=cases,
        top_k=5,
        candidate_k=20,
        retrieval_stats=retrieval_stats,
    )

    assert report["average_context_char_count"] == 800
    assert report["average_estimated_context_tokens"] == 200
    assert report["average_retrieval_latency_ms"] == 125.5
    assert report["per_query"][0]["retrieval_latency_ms"] == 125.5

    audit = build_audit_report(
        split="dev",
        evaluation_cases=cases,
        retrieval_results=[
            [
                {
                    "chunk_id": "chunk-001",
                    "document_name": "Inventory SOP",
                    "chunk_text": "Check inventory records.",
                }
            ]
        ],
        top_k=5,
        candidate_k=20,
        retrieval_stats=retrieval_stats,
    )

    assert audit["per_query"][0]["context_char_count"] == 800
    assert audit["per_query"][0]["estimated_context_tokens"] == 200
    assert audit["per_query"][0]["retrieval_latency_ms"] == 125.5
