# StoreOps AI — Multi-Tenant Agentic AI Copilot for Retail Operations

**StoreOps AI** is a production-oriented, multi-tenant B2B SaaS AI agent built for retail store operations. Designed to run 100% locally on zero-cost open-source infrastructure while maintaining a clean provider abstraction for commercial cloud LLMs, it combines **LangGraph**, **Model Context Protocol (MCP)**, **PostgreSQL + `pgvector`**, **Zero-Trust RBAC**, **Human-in-the-Loop (HITL) approvals**, **Input/Output Guardrails**, and **Automated Evals**.

---

## Core Architecture & Engineering Highlights

* **Multi-Tenant Isolation (`store_id`):** Every database query, `pgvector` similarity search, MCP tool call, long-term memory namespace, and conversation thread is strictly scoped to the authenticated user's `store_id` (`store_alpha`, `store_beta`).
* **Dual-Transport Model Context Protocol (MCP):**
  * **Inventory Microservice (`Streamable HTTP` on `/mcp`):** Independent MCP server enforcing `Origin` validation, Bearer JWT authentication, and server-side RBAC on inventory lookups, margin queries, product CRUD, and supplier reorders.
  * **Compliance Audit Server (`stdio`):** Isolated local child process that logs approvals, rejections, and compliance events to append-only tenant audit trails with path-traversal protection.
* **Defense-in-Depth Security (JWT + RBAC + Guardrails):**
  * Signed JWT authentication with bcrypt password hashing and self-service registration (instant activation for `staff`; mandatory manager approval queue for `manager` signups).
  * Prompt-level tool filtering *plus* MCP server-level RBAC enforcement.
  * Input/output guardrails blocking prompt-injection attempts, cross-tenant spoofing, secret/hash leaks, and plain-text password logging.
* **Human-in-the-Loop (HITL) Checkpoints:** High-risk write operations (`create_reorder_request`, `remove_product`, `remove_store_user`) pause execution via LangGraph `interrupt()`, checkpoint state to PostgreSQL, and require explicit manager confirmation in the Web UI before execution.
* **Dual Persistent Memory & Multi-Tenant RAG:**
  * **Short-Term Memory:** `AsyncPostgresSaver` thread checkpointing per user and session.
  * **Long-Term Memory:** `AsyncPostgresStore` namespaced by `(store_id, user_id)` for durable operational preferences.
  * **Tenant-Isolated RAG:** Store return and warranty policies embedded via `nomic-embed-text` and queried in `pgvector` with strict metadata filtering.
* **Observability & Automated Evals:** Built-in PostgreSQL telemetry (`agent_traces`) tracking end-to-end latency, tool invocations, HITL pauses, and guardrail blocks—paired with a 6-scenario golden evaluation suite (`scripts/run_evals.py`).

---

## Tech Stack

* **Orchestration & Agents:** LangGraph, LangChain, `langchain-mcp-adapters`, FastMCP (`mcp`)
* **Backend & Web UI:** FastAPI, Uvicorn, Vanilla HTML/CSS/JS ChatGPT-style Interface
* **Database & Vector Store:** PostgreSQL 16 + `pgvector` (`psycopg` async)
* **Local Models (Ollama):** `qwen3:4b` (Chat & Tool Calling), `nomic-embed-text` (Embeddings)

---

## Project Structure

```text
├── app/
│   ├── agent/
│   │   └── graph.py              # LangGraph state machine, HITL interrupts, dual memory & MCP client
│   ├── api/
│   │   └── main.py               # FastAPI gateway, auth/admin routes, rate limiter & lifespan manager
│   ├── mcp_servers/
│   │   ├── audit_stdio.py        # Sandboxed stdio MCP server for compliance audit logging
│   │   └── inventory_http.py     # Streamable HTTP MCP server for tenant-scoped inventory & CRUD
│   ├── observability/
│   │   └── tracer.py             # PostgreSQL turn telemetry & latency/tool tracking
│   ├── rag/
│   │   └── store.py              # Multi-tenant policy ingestion & pgvector retrieval
│   ├── security/
│   │   ├── auth.py               # JWT issuance/verification, bcrypt, registration & user management
│   │   ├── guardrails.py         # Input injection checks, output secret redaction & log masking
│   │   └── rbac.py               # Central role-to-tool permission matrix
│   ├── static/
│   │   └── index.html            # Multi-user Web UI (Chat, HITL cards, Team Admin & Traces modal)
│   ├── config.py                 # Centralized settings & model loader (Ollama / Cloud swap)
│   └── db.py                     # PostgreSQL + pgvector schema initialization
├── data/
│   ├── audit_logs/               # Tenant-isolated JSONL compliance audit logs
│   └── policies/                 # Store-specific return & warranty policy documents
└── scripts/
    ├── seed_data.py              # Seeds stores, 10 test accounts, and initial SKU inventory
    └── run_evals.py              # Automated 6-case benchmark for RAG, RBAC, isolation & HITL
```

---

## Role-Based Access Control (RBAC) Matrix

| Capability / Tool | `staff` | `manager` | HITL Confirmation Required |
| :--- | :---: | :---: | :---: |
| Check Stock (`check_stock`) | Yes | Yes | No |
| Search Store Policies (`search_policies`) | Yes | Yes | No |
| Log Audit Event (`log_audit_event`) | Yes | Yes | No |
| Change Own Password (`change_my_password`) | Yes | Yes | No |
| View Wholesale Margins (`get_wholesale_margins`) | No | Yes | No |
| Place Supplier Reorder (`create_reorder_request`) | No | Yes | **Yes** |
| Add / Remove Products (`add_product`, `remove_product`) | No | Yes | **Yes (on delete)** |
| Manage Store Team & Approve Managers | No | Yes | **Yes (on delete)** |
| View Observability Traces (`/admin/traces`) | No | Yes | No |

---

## Quickstart (Local Setup)

### 1. Prerequisites
* Python 3.11+
* PostgreSQL 16 with `pgvector` extension enabled (e.g., via Docker)
* [Ollama](https://ollama.com/) installed locally

### 2. Pull Required Local Models
```bash
ollama pull qwen3:4b
ollama pull nomic-embed-text
```

### 3. Install Dependencies & Configure Environment
```bash
python -m venv .venv
source .venv/bin/activate        # On Windows: .venv\Scripts\activate
pip install -r requirements.txt
```

Create a `.env` file in the root directory:
```env
DATABASE_URL=postgresql://postgres:postgres@localhost:5432/storeops
OLLAMA_BASE_URL=http://localhost:11434
OLLAMA_CHAT_MODEL=qwen3:4b
OLLAMA_EMBED_MODEL=nomic-embed-text
LLM_PROVIDER=ollama
JWT_SECRET_KEY=replace-with-a-strong-64-char-random-secret
JWT_ALGORITHM=HS256
```

### 4. Initialize Database, Seed Tenants & Ingest RAG Policies
```bash
python -m scripts.seed_data
python -m scripts.verify_step5
```

### 5. Launch the Application
```bash
python -m app.api.main
```
Open **`http://localhost:8000`** in your browser. *(The FastAPI lifespan manager automatically boots and health-checks the Streamable HTTP Inventory MCP server on port `8001`.)*

### 6. Run Automated Evaluations
```bash
python -m scripts.run_evals
```

---

## Commercial Cloud Upgrade Path
All LLM and embedding initialization is isolated inside `app/config.py`. Switching from local Ollama models to a commercial cloud provider (e.g., Gemini, OpenAI, Anthropic) requires updating only `get_llm()` and `get_embeddings()` without modifying the LangGraph state machine, MCP servers, RAG pipeline, or RBAC security layer.
