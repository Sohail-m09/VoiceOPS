
# 🎙️ VoiceOps
### AI-Powered Voice & Text Assistant for Warehouse Operations

<p align="center">
  <strong>Bringing conversational AI, agentic workflows, and grounded operational knowledge into one warehouse assistant.</strong>
</p>

<p align="center">
  <img src="https://img.shields.io/badge/Python-3.12+-3776AB?logo=python&logoColor=white" alt="Python">
  <img src="https://img.shields.io/badge/FastAPI-Backend-009688?logo=fastapi&logoColor=white" alt="FastAPI">
  <img src="https://img.shields.io/badge/LangGraph-Agentic%20AI-1C3C3C" alt="LangGraph">
  <img src="https://img.shields.io/badge/PostgreSQL-Database-4169E1?logo=postgresql&logoColor=white" alt="PostgreSQL">
  <img src="https://img.shields.io/badge/LiveKit-Voice%20AI-000000" alt="LiveKit">
  <img src="https://img.shields.io/badge/License-MIT-blue.svg" alt="License">
</p>

---

## 📌 Overview

VoiceOps is a voice- and text-enabled AI assistant designed for warehouse and supply-chain operations. It allows warehouse personnel to ask operational questions in natural language, retrieve guidance from warehouse SOPs, and interact with inventory, order, shipment, and approval workflows.

Built using LangGraph, FastAPI, Gemini, FastMCP, and PostgreSQL, VoiceOps combines multi-agent orchestration with hybrid Retrieval-Augmented Generation (RAG). Its voice interface uses LiveKit and Gemini Realtime while reusing the same backend agent workflow as text interactions.

## ⚠️ Problem Statement

Warehouse teams often depend on multiple operational systems and lengthy Standard Operating Procedures (SOPs) to complete daily tasks.

This creates several challenges:

- **Fragmented Information:** Inventory, order, and shipment information is spread across different operational workflows.
- **Time-Consuming SOP Search:** Employees must manually search documentation to find the correct procedure.
- **Repetitive Manual Queries:** Routine operational checks require repeated system interactions.
- **Inconsistent Exception Handling:** Damaged goods, shipment delays, and approval requirements need clear, consistent handling.

## 💡 Solution

VoiceOps brings these workflows into a unified conversational AI assistant.

- **Natural-Language Interaction:** Ask questions through voice or text without reproducing exact SOP wording.
- **Intelligent Agent Routing:** A semantic Supervisor identifies the user's intent and delegates requests to specialized agents.
- **Grounded Knowledge Retrieval:** Hybrid RAG retrieves relevant SOP evidence and generates source-cited answers.
- **Operational Tool Integration:** Specialized agents interact with inventory, order, shipment, and escalation tools.
- **Controlled Execution:** JWT authentication, warehouse-level access restrictions, and approval workflows help protect operational actions.
- **Shared Voice and Text Backend:** LiveKit forwards operational requests to the existing FastAPI chat workflow, reusing the same Supervisor, Knowledge Agent, and RAG implementation.

## 🚀 Key Features

- Voice interaction using LiveKit and Gemini Realtime.
- Text-based conversational interface using Streamlit.
- LangGraph Supervisor with specialized inventory, order, shipment, knowledge, and approvals agents.
- Hybrid semantic and keyword retrieval over warehouse SOP documents.
- Grounded answer generation with source citations and structured response validation.
- MCP-based operational tools through FastMCP.
- JWT authentication, role-based authorization, and warehouse-level access control.
- Conversation context, audit logging, and LangSmith tracing support.

## 🏗️ System Architecture

```mermaid
flowchart TD
    U[Warehouse User] --> UI[Streamlit Interface]
    UI -->|Text| API[FastAPI Backend]
    UI -->|Voice Session| LK[LiveKit + Gemini Realtime]
    LK -->|Backend Tool Request| API

    API --> CTX[Conversation Context]
    CTX --> SUP[LangGraph Supervisor]

    SUP --> INV[Inventory Agent]
    SUP --> ORD[Order Agent]
    SUP --> SHP[Shipment Agent]
    SUP --> KNOW[Knowledge Agent]
    SUP --> APP[Approvals Agent]

    KNOW --> RAG[Hybrid RAG Retrieval]
    RAG --> SOP[Warehouse SOP Documents]
    RAG --> DB[(PostgreSQL + pgvector)]

    INV --> MCP[FastMCP Tools]
    ORD --> MCP
    SHP --> MCP
    APP --> MCP

    MCP --> DB

    SUP --> RESP[Response]
    RESP --> UI
    RESP --> LK
```

**Voice and text share the backend workflow:** LiveKit sends operational requests to the FastAPI voice endpoint, which delegates to the existing chat workflow and LangGraph graph. Knowledge questions therefore use the same Knowledge Agent and RAG implementation. Full end-to-end voice-session execution still requires runtime validation.

## 🛠️ Technology Stack

| Category | Technologies |
|---|---|
| Backend | Python, FastAPI, Pydantic |
| Agentic AI | LangGraph, Google Gemini |
| RAG | Gemini Embeddings, Hybrid Search, pgvector |
| Database | PostgreSQL, SQLAlchemy, Alembic |
| Voice | LiveKit Agents, Gemini Realtime |
| Frontend | Streamlit, JavaScript, Vite |
| Tool Integration | FastMCP |
| Observability | LangSmith |
| Testing & Quality | Pytest, Ruff |

## 📊 Evaluation & Performance

Evaluations cover three distinct stages: RAG retrieval, answer generation, and Supervisor routing.

The RAG evaluation uses a separate synthetic evaluation corpus containing 24 documents and 48 chunks. It is distinct from the four production SOP files in `data/warehouse_sops/`.

### 1. Hybrid RAG Retrieval

**Dataset:** 40 queries — 12 development and 28 held-out test queries.

| Metric | Development (12) | Test (28) |
|---|---:|---:|
| Precision@5 | 0.2833 | 0.2929 |
| Recall@5 | **1.0000** | **1.0000** |
| Recall@3 | 0.9167 | 0.9583 |
| Recall@1 | 0.7917 | 0.7113 |
| MRR@5 | 1.0000 | 0.9464 |
| Hit Rate@5 | **1.0000** | **1.0000** |
| Average Retrieval Latency | 728.46 ms | 606.34 ms |

**Key Findings**
- Relevant evidence was present in the top five retrieved chunks for all evaluated queries.
- Both development and held-out test achieved 100% Recall@5 and Hit Rate@5.
- Average retrieval latency remained below one second.
- Precision@5 indicates opportunities to improve ranking quality and reduce irrelevant retrieved chunks.

**Retrieval Configuration**
- Gemini Embedding 2 — 768 dimensions.
- Hybrid vector and keyword search.
- Reciprocal Rank Fusion (RRF), k = 60.
- Candidate retrieval: 20 chunks.
- Final retrieval: top 5 chunks.
- Chunk size: 1,000 characters; overlap: 150 characters.

### 2. Knowledge Answer Generation

**Latest recorded evaluation: Prompt V3 — Development split (12 queries).**

Answers were evaluated using an LLM-as-judge approach across factual correctness, completeness, groundedness, citation quality, and synthetic-data disclosure.

| Metric | Result |
|---|---:|
| Mean Overall Judge Score (Normalized) | 0.9500 |
| Required-Fact Coverage | 0.8299 |
| Expected-Document Recall | 1.0000 |
| Pass Rate | 58.33% (7/12) |
| Factual Correctness | 0.9583 |
| Completeness | 0.7917 |
| Groundedness | 1.0000 |
| Citation Quality | 1.0000 |
| Synthetic-Data Disclosure | 1.0000 |

**Key Findings**
- Expected supporting documents were retrieved for all development queries.
- Groundedness, citation quality, and synthetic-data disclosure scored 1.0.
- Answer completeness remained the primary improvement area, with some supported details omitted from generated answers.

**Evaluation Note:** The normalized judge score is not model accuracy. The generator and judge used the same Gemini model, so this is an LLM-based evaluation rather than independent human validation. These are development results; no held-out answer-generation result is claimed.

### 3. Supervisor Agent Routing

The Supervisor uses semantic classification to route requests to inventory, order, shipment, knowledge, and approvals agents.

**Knowledge-Intent Routing**

| Metric | Development | Held-out Test |
|---|---:|---:|
| Queries | 12 | 28 |
| Correctly Routed | 12/12 | 28/28 |
| Routing Accuracy | **100%** | **100%** |
| API Failures | 0 | 0 |
| Average Latency | 881.65 ms | 895.44 ms |

**Operational Routing — Development**

| Metric | Result |
|---|---:|
| Total Queries | 16 |
| Correct Predictions | 16/16 |
| Incorrect Predictions | 0 |
| API/Runtime Failures | 0 |
| Successful Routing Accuracy | 100% |
| End-to-End Routing Accuracy | 100% |
| No-Dispatch Accuracy | 100% |
| Average Routing Latency | 838.55 ms |

**Per-Agent Metrics — Operational Development**

| Agent | Precision | Recall | F1-score | Support |
|---|---:|---:|---:|---:|
| Inventory | 1.00 | 1.00 | 1.00 | 5 |
| Order | 1.00 | 1.00 | 1.00 | 4 |
| Shipment | 1.00 | 1.00 | 1.00 | 6 |
| Knowledge | 1.00 | 1.00 | 1.00 | 2 |
| Approvals | 1.00 | 1.00 | 1.00 | 2 |

*Per-agent support values can overlap because a single request may require multiple agents.*

**Evaluation Note:** A 20-query operational held-out dataset exists, but its evaluation has not been run. No held-out operational accuracy is claimed.

> **Metric Interpretation:** Retrieval metrics measure evidence retrieval, answer-generation metrics measure response quality, and Supervisor metrics measure agent selection. They do not establish successful completion of every downstream warehouse operation or total voice-response latency.

## 🖥️ Application Preview

Add actual application screenshots here:

| Text Interface | Voice Interface |
|---|---|
| ![Streamlit Interface](assets/streamlit-preview.png) | ![LiveKit Voice Interface](assets/livekit-preview.png) |

## ⚙️ Getting Started

### Prerequisites

- Python 3.12+
- [uv](https://docs.astral.sh/uv/)
- PostgreSQL with pgvector extension
- Google Gemini API key
- LiveKit project credentials for voice functionality

### 1. Clone the Repository

```powershell
git clone https://github.com/Sohail-m09/VoiceOPS.git
cd VoiceOPS
```

### 2. Install Dependencies

```powershell
uv sync --locked
Copy-Item .env.example .env
```

### 3. Configure Environment Variables

Update `.env` with your database connection, Gemini API key, and a strong JWT secret.

For LiveKit voice functionality, configure:

```env
LIVEKIT_URL=
LIVEKIT_API_KEY=
LIVEKIT_API_SECRET=
VOICE_WORKER_SECRET=
VOICEOPS_BACKEND_URL=
```

`VOICEOPS_BACKEND_URL` must point to a publicly reachable HTTPS FastAPI backend URL accessible to the LiveKit worker.

Never commit `.env` or real credentials.

### 4. Apply Database Migrations

```powershell
uv run alembic upgrade head
```

Ensure PostgreSQL has the pgvector extension available before applying migrations.

### 5. Run the Application

Open separate terminals from the project root.

**FastAPI Backend**

```powershell
uv run uvicorn voiceops.main:app --reload
```

API documentation: `http://127.0.0.1:8000/docs`

**Streamlit Frontend**

```powershell
uv run streamlit run src/voiceops/ui/app.py
```

**LiveKit Worker**

```powershell
uv run python -m voiceops.voice.worker dev
```

The LiveKit worker requires configured credentials and a publicly reachable HTTPS backend URL.

## 📁 Project Structure

```text
VoiceOPS/
├── alembic/                  # Database migrations
├── data/
│   ├── warehouse_sops/       # Production SOP documents
│   └── evaluation/           # Synthetic evaluation corpus
├── eval/
│   ├── rag/                  # RAG retrieval and answer evaluation
│   └── supervisor/           # Supervisor routing evaluation
├── src/voiceops/
│   ├── agents/               # Supervisor and specialist agents
│   ├── api/                  # FastAPI routes
│   ├── database/             # Database models and setup
│   ├── harness/              # Tool execution and policy controls
│   ├── mcp/                  # MCP server and tools
│   ├── rag/                  # Ingestion, retrieval, and answering
│   ├── services/             # Business services
│   ├── ui/                   # Streamlit and LiveKit frontend
│   └── voice/                # LiveKit worker
├── tests/                    # Automated test suite
├── .env.example
├── alembic.ini
├── pyproject.toml
└── README.md
```

## 🔭 Limitations & Future Improvements

- Improve answer completeness when multiple SOP procedures, controls, and exceptions are relevant.
- Improve retrieval precision and ranking while maintaining high recall.
- Run and report the operational Supervisor held-out test evaluation.
- Validate complete LiveKit voice sessions, including backend tool invocation and spoken responses.
- Expand evaluation datasets with additional real-world and independently reviewed test cases.

## 👨‍💻 Author

**Sohail Momin**

[GitHub](https://github.com/Sohail-m09) · [LinkedIn](https://linkedin.com/in/mominsohail)

---

<p align="center">
  <sub>Built with a focus on Agentic AI, Retrieval-Augmented Generation, and warehouse workflow automation.</sub>
</p>
