# ChronoGraph Architecture

ChronoGraph is a **durable, event-sourced multi-agent DAG workflow orchestrator and time-travel state debugger**. It models agent pipelines as compiled directed acyclic graphs (DAGs), persists immutable per-node state checkpoints and append-only lifecycle events, pauses cleanly for Human-in-the-Loop (HITL) governance gates, captures exhausted failures in a Dead-Letter Queue (DLQ), and supports **0ms prefix-replay Time-Travel Forks** from any historical checkpoint.

---

## 1. High-Level System Architecture

```mermaid
flowchart TB
    subgraph ClientLayer["Client & Studio Interfaces"]
        UI["Temporal Slate-Indigo Blueprint Studio\n(React 18 + TypeScript + Custom SVG DAG)"]
        CLI["ChronoGraph Rich Typer CLI\n(validate / run / fork / demo)"]
    end

    subgraph APILayer["FastAPI + Async WebSocket Layer"]
        REST["REST API (/api/v1/*)\nWorkflows · Runs · Approvals · DLQ · Analytics"]
        WS["WebSocket Stream\n(/ws/runs/{run_id})"]
        SSE["SSE Event Firehose\n(/api/v1/stream/events)"]
    end

    subgraph EngineLayer["ChronoGraph Core Execution Engine"]
        Compiler["DAG Compiler\n(YAML/JSON -> Kahn Topo Sort + SVG Layout)"]
        Sandbox["AST Sandbox\n(SafeExpressionEvaluator, zero eval())"]
        Orchestrator["DurableOrchestrator\n(Concurrent Waves · Retries · HITL · Time-Travel Fork)"]
        Registry["NodeExecutorRegistry\n(LLM · Transform · HTTP · Router · Gate · Aggregator)"]
        LLM["LLMAdapter\n(OpenAI / Groq / Ollama + Deterministic Zero-Key Engine)"]
        Bus["ExecutionEventBus\n(Async Pub/Sub)"]
    end

    subgraph StorageLayer["Durable Persistence (SQLAlchemy 2.0 Async + SQLite/aiosqlite)"]
        WFTable[("workflow_definitions")]
        RunTable[("workflow_runs")]
        StepTable[("step_executions")]
        EventTable[("execution_events")]
        GateTable[("approval_requests")]
        DLQTable[("dead_letter_items")]
    end

    UI --> REST
    UI --> WS
    CLI --> REST
    CLI --> Orchestrator
    REST --> Compiler
    REST --> Orchestrator
    WS --> Bus
    SSE --> Bus
    Orchestrator --> Compiler
    Orchestrator --> Registry
    Orchestrator --> Bus
    Registry --> Sandbox
    Registry --> LLM
    Orchestrator --> WFTable
    Orchestrator --> RunTable
    Orchestrator --> StepTable
    Orchestrator --> EventTable
    Orchestrator --> GateTable
    Orchestrator --> DLQTable
```

---

## 2. DAG Compiler & Deterministic SVG Layout (`engine/dag_compiler.py`)

Workflows are authored in YAML or JSON and compiled into an immutable `CompiledDAG` before persistence or execution:

1. **Structural Validation**: Enforces non-empty node lists, unique node IDs, valid `NodeType` enum members, valid edge endpoints, no self-loops, and no duplicate `(source, target)` edges.
2. **Kahn's Topological Sort & Cycle Detection**: Tracks in-degrees across all nodes. If the emitted topological order visits fewer nodes than exist in the graph, every node with remaining in-degree `> 0` is reported inside `DAGCycleError(cycle_nodes=...)`.
3. **Longest-Path Layer Assignment**: Assigns each node `rank(v) = max(rank(u) + 1)` over all predecessors `u -> v`, partitioning nodes into parallel execution waves (`layers: list[list[str]]`).
4. **Graph Lineage Helpers**: Exposes `ancestors(node_id)` (all strict transitive upstream dependencies used for Time-Travel prefix replay) and `descendants(node_id)`.
5. **Deterministic SVG Layout**: Computes reproducible `(x, y)` coordinates per layer and vertically centers each wave within `canvas_width x canvas_height`, allowing the React Blueprint Canvas to render clean layered cubic Bezier graphs without external layout engines.

---

## 3. Safe AST Expression Sandbox (`engine/sandbox.py`)

Conditional router edges (`router_branch`), data transforms (`transform`), and custom aggregator formulas (`aggregator`) evaluate expressions strictly over `state` via `SafeExpressionEvaluator`:

- Parses expressions with `ast.parse(expr, mode="eval")` and validates every AST node against a strict allowlist (`Compare`, `BoolOp`, `BinOp`, `UnaryOp`, `Subscript`, `Slice`, `Constant`, `List`, `Tuple`, `Dict`, `Name`, `IfExp`, and direct calls to pure helpers `len`, `min`, `max`, `sum`, `round`, `abs`, `bool`, `int`, `float`, `str`, `lower`, `upper`, `contains`, `startswith`, `endswith`, `any`, `all`, `get`).
- **Never calls Python `eval()` or `exec()`**: walks and interprets the validated AST recursively in Python.
- Strictly raises `SandboxViolationError` on `Attribute` access (blocking `__class__`, `__subclasses__`, `__mro__`, `__globals__`), `Import`/`ImportFrom`, `Lambda`, comprehensions, dunder names, or disallowed calls (`eval`, `exec`, `__import__`, `open`, `getattr`).

---

## 4. Durable Wave Execution, Retries, HITL & Time-Travel Fork (`engine/orchestrator.py`)

### Concurrent Waves with Serialized Checkpoint Commits

```mermaid
sequenceDiagram
    participant O as DurableOrchestrator
    participant W as Async Wave (asyncio.gather)
    participant DB as SQLite Event & Checkpoint Store
    participant B as ExecutionEventBus

    O->>DB: Append STEP_STARTED events (monotonic seq)
    O->>B: Publish STEP_STARTED
    O->>W: Run all ready wave nodes concurrently (isolated state copies)
    Note over W: Per-node exponential backoff retry loop
    W-->>O: Return deterministic wave outcomes
    loop For each node in wave (deterministic order)
        alt Failed after max_retries
            O->>DB: Persist FAILED StepExecution + DeadLetterItem + RUN_FAILED
        else HUMAN_GATE pause
            O->>DB: Persist WAITING_APPROVAL StepExecution + ApprovalRequest
        else Succeeded
            O->>DB: Merge state_updates, persist SUCCEEDED StepExecution + STEP_SUCCEEDED
        end
        O->>B: Broadcast live event to WebSocket & SSE subscribers
    end
```

### Time-Travel Fork Algorithm (`fork_run`)

Given a historical `source_run_id`, target `from_node_id`, and optional `state_patch`:

1. Compile the workflow DAG and compute `ancestors = compiled.ancestors(from_node_id)`.
2. Reconstruct the exact pre-node checkpoint state by deep-merging `source_run.input_json` with each completed ancestor's `state_after_json` in topological order.
3. Deep-merge `state_patch` into the reconstructed checkpoint state.
4. Create a child `WorkflowRun` linked via `parent_run_id = source_run_id` and `forked_from_node = from_node_id`.
5. Copy every completed ancestor checkpoint as `StepExecution(status=REPLAYED, replayed=True, duration_ms=0)` and emit `RUN_FORKED` + `STEP_REPLAYED` events.
6. Resume `_drive_execution()` live starting at `from_node_id` and continuing through all reachable downstream waves—allowing mutated state to flip router branches, alter LLM reasoning, or recover Dead-Letter Queue items without paying upstream compute/API latency!

---

## 5. Persistence Schema (`db/models/`)

| Table | Purpose |
| :--- | :--- |
| `workflow_definitions` | Versioned DAG definitions storing compiled canonical `graph_json` and raw `yaml_source`. |
| `workflow_runs` | Durable run state, input/output JSON, `parent_run_id` / `forked_from_node` lineage, and `replayed_steps` vs `executed_steps` counters. |
| `step_executions` | Per-node checkpoints storing `input_snapshot_json`, `output_snapshot_json`, `state_after_json`, attempt count, latency, and `replayed` flag. |
| `execution_events` | Immutable append-only ledger ordered by monotonic `seq` per `run_id`. |
| `approval_requests` | Pending and resolved Human-in-the-Loop gates with state previews, reviewer, and audit comments. |
| `dead_letter_items` | Exhausted step failures capturing input payloads and attempt counts, recoverable via one-click Time-Travel Fork. |

---

## 6. Pluggable Zero-Key + Live LLM Engine (`engine/llm_adapter.py`)

`LLMAdapter` automatically routes `llm_agent` nodes in priority order:

1. **OpenAI** (`OPENAI_API_KEY`)
2. **Groq** (`GROQ_API_KEY`)
3. **Ollama** (`OLLAMA_BASE_URL`)
4. **Deterministic Zero-Key Synthesizer** (`DeterministicAgentEngine`): analyzes node role, rendered prompt templates, and live workflow state (changed files, diff risk tokens, error rates, research focus, canary telemetry) to produce consistent, structured JSON findings that react authentically to Time-Travel state patches without requiring external API keys.
