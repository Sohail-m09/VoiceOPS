# VoiceOps RAG evaluation dataset package

Merge the contents of this archive into the root of `D:\\VOICEOPS`.

Included:
- `eval/rag/datasets/dev.jsonl` — 12 development queries
- `eval/rag/datasets/test.jsonl` — 28 held-out test queries
- `eval/rag/validate_dataset.py` — checks dataset structure and chunk IDs against the existing manifest
- `tests/test_eval_dataset_validation.py` — validator unit tests

The development set covers the first six SOP topics. The test set covers the remaining eighteen SOP topics, so the same SOP topic is not split between dev and test.

From the VoiceOps repository root, run:

```powershell
uv run python eval/rag/validate_dataset.py
uv run pytest tests/test_eval_dataset_validation.py -q
uv run ruff check eval/rag/validate_dataset.py tests/test_eval_dataset_validation.py
```

These files do not ingest documents, call Gemini, or modify any database.
