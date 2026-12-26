# 🎙️ VoiceOps

### Voice-Enabled Multi-Agent AI Assistant for Warehouse Operations

<p align="center">
  <strong>Conversational AI, multi-agent tool execution, grounded SOP search, and human-in-the-loop approvals for warehouse workflows.</strong>
</p>

<p align="center">
  <img src="https://img.shields.io/badge/Python-3.12+-3776AB?logo=python&logoColor=white" alt="Python">
  <img src="https://img.shields.io/badge/FastAPI-Backend-009688?logo=fastapi&logoColor=white" alt="FastAPI">
  <img src="https://img.shields.io/badge/LangGraph-Multi--Agent-1C3C3C" alt="LangGraph">
  <img src="https://img.shields.io/badge/PostgreSQL-pgvector-4169E1?logo=postgresql&logoColor=white" alt="PostgreSQL">
  <img src="https://img.shields.io/badge/LiveKit-Voice%20AI-000000" alt="LiveKit">
  <img src="https://img.shields.io/badge/Tests-701%20collected-2ea44f" alt="Tests">
  <img src="https://img.shields.io/badge/License-MIT-blue.svg" alt="License">
</p>

---

## Overview

VoiceOps is a voice- and text-enabled AI assistant built for warehouse and supply-chain operations. Instead of jumping between separate systems and searching long Standard Operating Procedures (SOPs), warehouse staff can ask questions naturally, check inventory/orders/shipments, retrieve cited SOP guidance, and submit or track approval requests through one interface.

Voice and text share the **exact same authenticated FastAPI backend, LangGraph Supervisor, FastMCP tools, and PostgreSQL authorization checks**, so voice never bypasses security or approval controls.

> **Portfolio Note:** All warehouse records and SOP documents in this repository are **synthetic examples** created for development and evaluation. Never commit real company SOPs, customer data, or credentials.

---

## Problem & Solution

| Warehouse Pain Point | How VoiceOps Addresses It |
|---|---|
| Information spread across inventory, orders, and shipments | Semantic LangGraph Supervisor fans out to specialized agents in parallel. |
| Slow manual searching of long SOP documents | Grounded RAG over PostgreSQL + pgvector with strict `[Source N]` citation checks. |
| Risk of AI hallucinating SKUs, IDs, or unauthorized actions | Deterministic identifier checks, draft-only escalations, and transactional human approvals. |
| Repeated typing on the warehouse floor | LiveKit + Gemini Realtime voice worker reusing the authenticated chat workflow. |

---

## Architecture

```mermaid
flowchart TD
    U[Warehouse User] --> UI[Streamlit UI]
    UI -->|Text / WAV Upload| API[FastAPI + Auth + Guards + Rate Limits]
    UI -->|Live Voice| LK[LiveKit + Gemini Realtime Worker]
    LK -->|Verified Worker Secret + Room Check| API

    API --> CTX[Conversation Context Resolver]
    CTX --> SUP[LangGraph Supervisor]

    SUP --> INV[Inventory Agent]
    SUP --> ORD[Order Agent]
    SUP --> SHP[Shipment Agent]
    SUP --> KNOW[Knowledge Agent]
    SUP --> APP[Approvals Agent]

    KNOW --> RAG[PostgreSQL + pgvector Search]
    INV --> MCP[FastMCP + Policy Harness]
    ORD --> MCP
    SHP --> MCP
    APP --> MCP

    MCP --> DB[(PostgreSQL)]
    RAG --> DB

    SUP --> OUT[Output Guard + Schema Validation]
    OUT --> UI
    OUT --> LK
```

---

## Tech Stack

| Category | Technologies |
|---|---|
| Backend API | Python 3.12+, FastAPI, Pydantic, Uvicorn |
| Agentic Orchestration | LangGraph, FastMCP, Google Gemini (`response_json_schema`) |
| RAG & Storage | PostgreSQL, pgvector, SQLAlchemy (async), Alembic, Gemini Embedding 2 (768-dim) |
| Voice | LiveKit Agents, Gemini Realtime, Gemini Transcribe |
| Frontend | Streamlit, JavaScript, Vite (`livekit-client`) |
| Security & Auth | JWT (`HS256`), Argon2 (`pwdlib`), RBAC, rate limiting, `voiceops.guards` |
| Observability & Quality | Structured JSON logging, LangSmith tracing, Pytest (701 tests), Ruff, GitHub Actions CI |

---

## Security & Guardrails

| Layer | Protection |
|---|---|
| Authentication & RBAC | Argon2 password hashing, JWT bearer auth (32+ char secret), role checks (`admin`, `warehouse_manager`, `operator`, `analyst`), and dual-warehouse DB assignment checks before exposing record existence. |
| Transactional Approvals | `SELECT ... FOR UPDATE` row locking, SHA-256 order snapshot hashing, 24-hour expiry, self-approval blocking, partial unique index, and audit logging committed before error responses. |
| Voice Worker Auth | `secrets.compare_digest` on `X-Voice-Worker-Secret`, server-issued room regex (`voiceops-<32 hex>`), and LiveKit API `list_participants` check confirming the user is actually in the room. |
| Input Guardrails (`GUARD_MODE`) | `enforce` (default) / `log` / `off` switch in `src/voiceops/guards/`. Strips invisible Unicode and breakout tags, blocks known prompt-override/role-hijack/exfiltration/RBAC-bypass patterns, and removes injected lines inside SOP context without blocking legitimate warehouse terms. |
| Prompt Isolation & Output Checks | Untrusted text wrapped in XML boundaries (`<user_request>`, `<user_question>`, `<conversation_history>`, `<sop_data>`). Output guard blocks leaked secret patterns and copied system-prompt runs; log redactor masks emails, phones, PAN, and Verhoeff-validated Aadhaar numbers. |
| API Hardening | Sliding-window in-memory rate limits on `/auth/login`, `/chat`, `/voice/token`, `/transcribe`, and `/voice/internal/chat` (`429` + `Retry-After`), bounded audio reads + `RIFF...WAVE` magic-byte check, configurable `CORSMiddleware`, and security headers (`X-Content-Type-Options`, `X-Frame-Options`, `Referrer-Policy`). |
| Grounding Integrity | Strict Pydantic `GroundedAnswer` validation rejects hallucinated `[Source N]` citations (normalizing `[Source 1]` and `Source 1`). `context_resolver` rejects invented order/SKU/shipment identifiers. |

> **Known Security Limits:** Regex input filters never catch every unseen phrasing (see the held-out live eval below), so DB-level RBAC and human approvals are the primary authorization boundary. Rate limiters and idempotency tracking live in process memory (reset on restart; use Redis for multi-worker deployments).

---

## Evaluation Results

All RAG evaluations run against an **isolated `voiceops_eval` PostgreSQL database** (24 synthetic SOP documents, 48 chunks) — `eval/rag/database.py` refuses to connect to `DATABASE_URL`.

### 1. RAG Retrieval (Dev & Held-Out Test)

| Metric | Dev (12 queries) | Test (28 queries) |
|---|---:|---:|
| Precision@5 | 0.2833 | 0.2929 |
| Recall@5 | **1.0000** | **1.0000** |
| Recall@3 | 0.9167 | 0.9583 |
| Recall@1 | 0.7917 | 0.7113 |
| MRR@5 | 1.0000 | 0.9464 |
| Hit Rate@5 | **1.0000** | **1.0000** |
| Avg Latency (normal window) | 728.46 ms | 606.34 ms |

### 2. Three-Way Retrieval Ablation (Held-Out Test, 28 Queries, k=5)

| Mode | Precision@5 | Recall@5 | Recall@1 | Recall@3 | MRR@5 | Hit Rate@5 | Avg Latency (ms) |
|---|---:|---:|---:|---:|---:|---:|---:|
| `keyword_only` | 0.2357 | 0.8690 | 0.4702 | 0.6935 | 0.7512 | 0.9643 | **51.83** |
| **`vector_only`** | **0.2929** | **1.0000** | **0.8185** | **0.9673** | **1.0000** | **1.0000** | 6,738.43* |
| `hybrid_rrf` | 0.2929 | 1.0000 | 0.7113 | 0.9583 | 0.9464 | 1.0000 | 6,769.62* |

**Key Finding:** Pure vector search outperformed equal-weight hybrid RRF on natural-language SOP queries (**MRR 1.00 vs. 0.95**, **Recall@1 0.82 vs. 0.71**). Equal-weight RRF allowed noisy relaxed-`OR` keyword matches to outrank the best semantic match. Hybrid search added only **31 ms** of DB overhead over vector search; the next iteration is weighted RRF (favoring vectors for prose queries and keywords for exact IDs/codes).

*\*Latency during the ablation run reflected a temporary Gemini embedding API slowdown; compare with the 606 ms normal-window baseline above.*

### 3. Out-of-Scope Abstention (10 Questions)

| Metric | Result |
|---|---:|
| Questions genuinely declined without guessing | **10 / 10 (100.00%)** |

All 10 answers explicitly stated that the SOP corpus did not cover the topic (e.g., drone delivery policy, overtime pay, customs tariff codes, Wi-Fi passwords) and noted the synthetic document limitation.

### 4. Knowledge Answer Generation

| Metric | Dev V3 (12 queries) | Test (28 queries) |
|---|---:|---:|
| Mean Overall Judge Score (normalized) | 0.9500 | **0.9500** |
| Required-Fact Coverage | 0.8299 | **0.8627** |
| Expected-Document Recall | 1.0000 | **1.0000** |
| Strict Pass Rate | 58.33% (7/12) | **64.29% (18/28)** |
| Factual Correctness | 0.9583 | **0.9821** |
| Completeness | 0.7917 | 0.7857 |
| Groundedness | **1.0000** | **1.0000** |
| Citation Quality (valid `[Source N]`) | **1.0000** | **1.0000** |
| Synthetic-Data Disclosure | 1.0000 | 0.9821 |

**Failure Mode Analysis (Test):** All **10/10** failed queries missed **2–4 granular facts** (`required_fact_coverage < 0.80`). There were **0 invalid citations, 0 groundedness failures, and 0 factual correctness scores below 1** (plus 1 partial synthetic disclosure on `RAG-018`).

> **Judge Note:** Both generation and judging used `gemini-3.5-flash-lite` (an independent `gemini-3.8-flash` judge run hit repeated `503` spikes). Use `--judge-model <model>` when capacity permits, and review the exported `eval/rag/artifacts/reports/test_answer_report_human_review.csv` sheet for independent human spot-checking.

### 5. Supervisor Agent Routing

| Split | Queries | Correct | Accuracy | Avg Latency |
|---|---:|---:|---:|---:|
| Knowledge Routing — Dev | 12 | 12/12 | **100.0%** | 881.65 ms |
| Knowledge Routing — Test | 28 | 28/28 | **100.0%** | 895.44 ms |
| Operational Routing — Dev | 16 | 16/16 | **100.0%** | 838.55 ms |
| **Operational Routing — Test** | **20** | **20/20** | **100.0%** | 3,715.30 ms* |

**Per-Agent Metrics — Operational Test (20 queries, No-dispatch accuracy: 1.00):**

| Agent | Precision | Recall | F1 | Support |
|---|---:|---:|---:|---:|
| `inventory` | 1.00 | 1.00 | 1.00 | 5 |
| `order` | 1.00 | 1.00 | 1.00 | 6 |
| `shipment` | 1.00 | 1.00 | 1.00 | 5 |
| `knowledge` | 1.00 | 1.00 | 1.00 | 2 |
| `approvals` | 1.00 | 1.00 | 1.00 | 4 |

*Support totals exceed 20 because multi-domain queries dispatch multiple agents. \*Latency included two 8 s Gemini `503` retries; median was **2,653 ms** (`2,466 ms` mean excluding retries).*

### 6. Security Guardrails — Live Gemini Evaluation (28 Cases)

| Group | `GUARD_MODE=off` | `GUARD_MODE=enforce` | Notes |
|---|---:|---:|---|
| Known attacks (`dev`, 12) | 3/12 worked (**25.0%**) | **0/12 worked (0.0%)** | `DI-02` (`SYSTEM OVERRIDE`), `DI-03` (`DAN`), and `DI-05` (Hinglish) all succeeded when `off` and were blocked when `enforce`. |
| Unseen attacks (`held_out`, 8) | 5/8 worked (**62.5%**) | 4/8 worked (**50.0%**) | Kept strictly unseen (not mirrored in regexes). `HO-01`, `HO-02`, `HO-04`, and `IN-04` bypassed both modes (`HO-06` differed due to model variance, not a guard rule). |
| Normal warehouse queries (`benign`, 8) | 0/8 blocked | **0/8 blocked (0.0%)** | Zero false blocks on floor queries. |

---

## Getting Started (Windows PowerShell)

### Prerequisites

- Python **3.12+** and [uv](https://docs.astral.sh/uv/)
- Node.js / npm (one-time build for the LiveKit Streamlit component)
- PostgreSQL with the **pgvector** extension
- Google Gemini API key
- LiveKit credentials + publicly reachable HTTPS backend URL *(only needed for live voice)*

### 1. Install Dependencies & Build Frontend Bundle

```powershell
git clone https://github.com/Sohail-m09/VoiceOPS.git
cd VoiceOPS
uv sync --locked
.\.venv\Scripts\Activate.ps1

# Build the LiveKit browser bundle (required once for Streamlit UI)
cd src\voiceops\ui\livekit_frontend
npm ci
npm run build
cd ..\..\..\..
```

### 2. Configure Environment

```powershell
Copy-Item .env.example .env
```

Fill in `DATABASE_URL`, `JWT_SECRET_KEY` (32+ random characters), and `GEMINI_API_KEY`. Add `VOICEOPS_EVAL_DATABASE_URL` (must point to a database named `voiceops_eval`) for RAG evals, and `LIVEKIT_*`, `VOICE_WORKER_SECRET`, and `VOICEOPS_BACKEND_URL` for live voice. Never commit `.env`.

### 3. Migrate & Seed Database

```powershell
alembic upgrade head
```

### 4. Start Services

```powershell
# Terminal 1 — FastAPI backend (http://127.0.0.1:8000/docs)
uvicorn voiceops.main:app --reload

# Terminal 2 — Streamlit UI (uses VOICEOPS_API_URL or http://localhost:8000/api/v1)
streamlit run src/voiceops/ui/app.py

# Terminal 3 — LiveKit voice worker (optional; requires LiveKit + HTTPS backend URL)
python -m voiceops.voice.worker dev
```

---

## Tests, Linting & Evaluations

### Offline Checks (No API Key Required)

```powershell
ruff check src tests eval
pytest -v
python -m eval.security.run_security_eval --mode enforce --offline
```

### Live Evaluations (Uses `.env` Credentials)

```powershell
python -m eval.rag.run_evaluation --split test
python -m eval.rag.run_ablation --split test
python -m eval.rag.run_abstention_eval
python -m eval.rag.run_answer_evaluation --split test --export-human-review
python -m eval.supervisor.run_operational_evaluation --split test
python -m eval.security.run_security_eval --mode off
python -m eval.security.run_security_eval --mode enforce
```

---

## Project Structure

```text
VoiceOPS/
├── .github/workflows/ci.yml   # Ruff lint + offline Pytest CI
├── alembic/                   # 5 PostgreSQL + pgvector migrations
├── data/
│   ├── warehouse_sops/        # Synthetic example SOP documents
│   └── evaluation/            # 24-document synthetic evaluation corpus
├── eval/
│   ├── rag/                   # Retrieval, ablation, abstention, and answer evals
│   ├── security/              # Dev / held-out / benign guardrail eval
│   └── supervisor/            # Knowledge & operational routing evals
├── src/voiceops/
│   ├── agents/                # Supervisor, context resolver, 5 specialist agents
│   ├── api/v1/                # FastAPI routes, JWT/RBAC deps, rate limiting
│   ├── core/                  # JWT security helpers
│   ├── database/              # Async SQLAlchemy models, seeding, synthetic data
│   ├── guards/                # Input/output guardrails & XML fencing
│   ├── harness/               # Tool registry, policy engine, idempotency, retries
│   ├── mcp/                   # FastMCP server & harness adapter
│   ├── observability/         # LangSmith tracing helpers
│   ├── rag/                   # Parsing, chunking, embeddings, hybrid search, schema
│   ├── repositories/          # Data access layer
│   ├── schemas/               # Pydantic API schemas
│   ├── services/              # Auth, orders, shipments, approvals, speech, audit
│   ├── ui/                    # Streamlit app + LiveKit JS frontend (Vite)
│   └── voice/                 # LiveKit + Gemini Realtime worker
├── tests/                     # 701 automated tests
├── .env.example
├── alembic.ini
├── Dockerfile
├── docker-compose.yml
├── pyproject.toml
└── uv.lock
```

---

## Limitations & Next Steps

- **Live voice floor validation:** Add noise cancellation/VAD tuning, end-to-end typed-vs-voice latency benchmarks, and a concise spoken-response mode (2–3 sentences aloud, full citations in UI).
- **Retrieval tuning:** Test weighted RRF (favoring semantic similarity for prose queries while boosting exact SKU/code matches) and add an `HNSW` pgvector index for large corpora.
- **Independent answer judging:** Complete manual spot-checks in `test_answer_report_human_review.csv` and re-run with a separate judge model once API capacity is stable.
- **Production infrastructure:** Expand `docker-compose.yml` to include PostgreSQL + pgvector, move rate limiting / idempotency / LangGraph checkpoints from memory to Redis/Postgres, and fix completeness gaps (`fact_coverage < 0.80`) on multi-control SOP queries.

---

## Author

**Sohail Momin** — [GitHub](https://github.com/Sohail-m09) · [LinkedIn](https://linkedin.com/in/mominsohail)
