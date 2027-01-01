# ChronoGraph

> **Durable Multi-Agent DAG Workflow Orchestrator, Event-Sourced Checkpoints & Time-Travel State Debugger**

ChronoGraph executes multi-agent AI pipelines as compiled Directed Acyclic Graphs (DAGs) with concurrent topological waves, immutable per-step state checkpoints, Human-in-the-Loop (HITL) approval gates, retry + Dead-Letter Queue (DLQ) recovery, and **0ms prefix-replay Time-Travel Forks**—all backed by an interactive **Temporal Slate-Indigo Blueprint Studio** UI and a Rich Typer CLI.

---

## Key Capabilities

- **Kahn Topological DAG Compiler & Cycle Detector**: Parses YAML or JSON blueprints, rejects directed cycles and self-loops (`DAGCycleError`), computes parallel execution layers, and generates deterministic `(x, y)` coordinates for the interactive SVG DAG canvas.
- **Concurrent Wave Orchestration & Event-Sourced Checkpoints**: Executes independent fan-out branches concurrently via `asyncio.gather`, committing per-node `StepExecution` checkpoints, structured state diffs (`added` / `removed` / `changed`), and monotonic append-only `ExecutionEvent` records.
- **Time-Travel Fork (0ms Prefix Replay)**: Rewind any historical run to any node, patch intermediate JSON state, replay all upstream ancestors at `0ms` (`replayed=True`), and re-execute only the target node and downstream DAG branches live.
- **Safe Python AST Sandbox (Zero `eval()`)**: Evaluates transform and router conditions via a pure AST interpreter (`SafeExpressionEvaluator`) that blocks dunder attribute escapes (`__class__`, `__subclasses__`), imports, lambdas, and arbitrary calls (`exec`, `eval`, `__import__`, `open`).
- **Human-in-the-Loop (HITL) Approval Gates**: Durably suspends runs in `WAITING_APPROVAL` status, snapshots state for reviewers, and resumes downstream execution upon approval—or cleanly cancels on rejection.
- **Exponential Backoff Retries & Dead-Letter Queue (DLQ)**: Retries transient tool failures with configurable backoff, captures exhausted failures in the DLQ, and recovers failed runs in one click via Time-Travel Fork.
- **Zero-Key Real Engine + Optional Live LLMs**: Works completely out-of-the-box with a deterministic state-aware local agent engine and realistic first-boot demo data (4 DAG workflows, 11 genuine runs), while seamlessly upgrading to OpenAI, Groq, or Ollama when configured in `.env`.
- **Live Streaming & Studio UI**: Streams live execution updates over WebSockets (`/ws/runs/{run_id}`) and SSE (`/api/v1/stream/events`) into a 6-view React + TypeScript Blueprint Studio with a custom interactive SVG DAG canvas.

---

## Quickstart (Zero API Keys Required)

### 1. Backend Setup & Seeded Server

```bash
python -m venv .venv
# Windows PowerShell:
.\.venv\Scripts\Activate.ps1
# macOS / Linux:
# source .venv/bin/activate

pip install -e ".[dev]"
uvicorn chronograph.main:app --reload --port 8000
```

On first boot, ChronoGraph automatically initializes SQLite (`chronograph.db`) and idempotently seeds **4 multi-agent DAG workflows** and **11 authentic runs** (including low/high-risk PR reviews, Time-Travel Forked child runs, two live `WAITING_APPROVAL` runs ready to approve, a retry-recovered incident, and an unresolved DLQ entry).

### 2. Frontend Blueprint Studio

```bash
cd frontend
npm install
npm run dev
```

Open **`http://localhost:5173`** to explore the Temporal Slate-Indigo Blueprint Studio:
1. **Workflow Studio** — inspect SVG topologies and trigger new runs with custom JSON payloads.
2. **Run Debugger** — click any node on the live DAG overlay to inspect state diffs, browse the immutable Event Ledger, and **Rewind & Time-Travel Fork** from that node!
3. **Approval Queue** — review paused HITL gates and click **Approve & Resume** or **Reject**.
4. **Dead-Letter Queue** — inspect exhausted tool failures and click **Replay & Recover via Fork**.
5. **Node Registry** — browse all 6 built-in node executors and Safe AST Sandbox helpers.
6. **Blueprint Editor** — author YAML workflows, test live cycle detection, preview the SVG DAG, and deploy.

### 3. Docker Compose (Full Stack)

```bash
docker compose up --build
```

- Frontend Studio (Nginx with `/api/` + `/ws/` WebSocket proxy): `http://localhost:3000`
- Backend FastAPI + OpenAPI Docs: `http://localhost:8000/docs`

---

## CLI Usage

```bash
# Run full in-process end-to-end demo (Fan-Out DAG -> HITL Approval -> Time-Travel Fork)
chronograph demo

# Validate a YAML workflow DAG and inspect topological waves
chronograph validate examples/pr_review_workflow.yaml

# Execute a workflow directly in-process (no server required)
chronograph run research-fanout-synthesis --in-process
chronograph run examples/pr_review_workflow.yaml --in-process

# Time-Travel Fork an existing run from any node with patched state
chronograph fork <run_id> --from-node risk_router --patch-json '{"composite_risk": 20}' --in-process

# List durable workflow runs, newest first (add --in-process to read the local database)
chronograph runs --status succeeded --limit 10
chronograph runs --workflow research-fanout-synthesis --in-process

# Inspect a run's checkpoints, errors, approvals and ordered events
chronograph inspect-run <run_id>
chronograph inspect-run <run_id> --in-process --json > run-report.json

# List registered workflows with version, active state, and node, edge, and layer counts
chronograph workflows
chronograph workflows --in-process

# List human-in-the-loop approval requests, newest first (filter with --status)
chronograph approvals --status pending
chronograph approvals --in-process

# Resolve an exact pending human gate from the queue
chronograph approve <run_id> --node security_lead_gate --reviewer reviewer --comment "Reviewed"
chronograph reject <run_id> --node security_lead_gate --reviewer reviewer --comment "Needs revision"

# List dead-letter queue items from exhausted retries (filter with --resolved or --unresolved)
chronograph dlq --unresolved
chronograph dlq --in-process

# Seed database or launch API server
chronograph seed
chronograph serve --port 8000
```

---

The `approve` and `reject` commands require an explicit gate node and reviewer
so they never select a pending review implicitly. Approval resumes the run
and can accept a JSON state patch through `--patch-json`; rejection cancels
the workflow. Add `--in-process` to decide against the local database without
a server. Decisions and reviewer comments are recorded by the existing durable
approval engine. If a resumed run fails, approval exits with code 1.

The `inspect-run` command reads a persisted run without executing it or
seeding demo runs. Pass `--json` to export the same detailed snapshot returned
by the run debugger API, including input/output snapshots, state diffs,
ordered events and fork lineage. The JSON may contain sensitive workflow data;
review it before sharing. Missing run IDs exit with code 1.

## REST, WebSocket & SSE API Reference

| Method & Path | Description |
| :--- | :--- |
| `GET /health` | Service health and version check |
| `GET /api/v1/workflows` | List registered DAG workflows |
| `POST /api/v1/workflows` | Compile and register/update a workflow from YAML or JSON |
| `GET /api/v1/workflows/{slug}` | Fetch workflow spec, YAML blueprint, and computed SVG layout |
| `POST /api/v1/workflows/validate` | Validate YAML/JSON DAG with cycle diagnostics and SVG preview |
| `GET /api/v1/runs` | List durable runs (`?workflow_slug=&status=`) |
| `POST /api/v1/runs` | Launch and execute a durable workflow run |
| `GET /api/v1/runs/{run_id}` | Full run detail: DAG layout, step checkpoints, state diffs, events, approvals |
| `POST /api/v1/runs/{run_id}/fork` | Time-Travel Fork from `from_node_id` with `state_patch` (0ms ancestor replay) |
| `POST /api/v1/runs/{run_id}/approve` | Approve pending HITL gate and resume downstream execution |
| `POST /api/v1/runs/{run_id}/reject` | Reject pending HITL gate and cancel run |
| `GET /api/v1/approvals` | List pending/resolved approval requests (`?status=pending`) |
| `GET /api/v1/dlq` | List Dead-Letter Queue items (`?resolved=false`) |
| `POST /api/v1/dlq/{item_id}/retry` | Recover DLQ failure via Time-Travel Fork from failed node |
| `GET /api/v1/tools` | Inspect all 6 registered node executors and AST sandbox helpers |
| `GET /api/v1/analytics/overview` | Orchestrator KPIs, status distribution, and replay savings percentage |
| `GET /api/v1/stream/events` | Global Server-Sent Events (SSE) execution firehose |
| `WS /ws/runs/{run_id}` | Per-run WebSocket delivering initial checkpoint snapshot + live events |

---

## Optional Live LLM Configuration

Copy `.env.example` to `.env` and configure any supported provider (leave blank for deterministic zero-key mode):

```env
OPENAI_API_KEY=sk-...
OPENAI_MODEL=gpt-4o-mini
# or
GROQ_API_KEY=gsk_...
GROQ_MODEL=llama-3.1-8b-instant
# or
OLLAMA_BASE_URL=http://localhost:11434
OLLAMA_MODEL=llama3.2
```

---

## Verification & Quality Gates

```bash
ruff check backend
mypy backend/chronograph
pytest backend/tests -v
chronograph demo
cd frontend && npm run build
```

See [ARCHITECTURE.md](ARCHITECTURE.md) for deep technical details on the DAG compiler, AST sandbox, concurrent wave checkpointing, and Time-Travel Fork mechanics.

---

## License

MIT License — see [LICENSE](LICENSE).
