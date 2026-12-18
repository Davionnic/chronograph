export type NodeType =
  | "llm_agent"
  | "transform"
  | "http_tool"
  | "router_branch"
  | "human_gate"
  | "aggregator"
  | (string & {});

export type RunStatus =
  | "pending"
  | "running"
  | "waiting_approval"
  | "succeeded"
  | "failed"
  | "cancelled"
  | (string & {});

export type StepStatus =
  | "pending"
  | "running"
  | "retrying"
  | "waiting_approval"
  | "succeeded"
  | "failed"
  | "skipped"
  | "replayed"
  | (string & {});

export type EventType =
  | "run_started"
  | "step_started"
  | "step_retrying"
  | "step_succeeded"
  | "step_failed"
  | "step_replayed"
  | "approval_requested"
  | "approval_granted"
  | "approval_rejected"
  | "run_forked"
  | "run_completed"
  | "run_failed"
  | (string & {});

export interface RetryPolicy {
  max_retries?: number;
  base_backoff_ms?: number;
  [key: string]: unknown;
}

export interface LayoutNode {
  id: string;
  label: string;
  node_type: NodeType;
  layer: number;
  row: number;
  x: number;
  y: number;
  config: Record<string, unknown>;
  retry_policy: RetryPolicy | null;
}

export interface LayoutEdge {
  source: string;
  target: string;
  condition: string | null;
  label: string;
}

export interface DAGLayout {
  width: number;
  height: number;
  layer_count: number;
  nodes: LayoutNode[];
  edges: LayoutEdge[];
}

export interface WorkflowSummary {
  slug: string;
  name: string;
  description: string;
  version: number;
  is_active: boolean;
  node_count: number;
  edge_count: number;
  layer_count: number;
  created_at: string;
  updated_at: string;
}

export interface WorkflowDetail {
  slug: string;
  name: string;
  description: string;
  version: number;
  is_active: boolean;
  yaml_source: string;
  graph: {
    nodes: Record<string, unknown>[];
    edges: Record<string, unknown>[];
    [key: string]: unknown;
  };
  layout: DAGLayout;
  default_input: Record<string, unknown>;
  created_at: string;
  updated_at: string;
}

export interface CreateWorkflowRequest {
  slug?: string;
  name?: string;
  description?: string;
  yaml_source?: string;
  graph?: Record<string, unknown>;
}

export interface ValidateWorkflowRequest {
  yaml_source?: string;
  graph?: Record<string, unknown>;
}

export interface ValidateWorkflowResponse {
  valid: boolean;
  errors: string[];
  node_count: number;
  edge_count: number;
  layers: string[][];
  layout: DAGLayout | null;
}

export interface StateDiffChange {
  before: unknown;
  after: unknown;
}

export interface StateDiff {
  added: Record<string, unknown>;
  removed: Record<string, unknown>;
  changed: Record<string, StateDiffChange>;
}

export interface StepExecution {
  id: string | number;
  run_id: string;
  node_id: string;
  node_type: NodeType;
  status: StepStatus;
  attempt: number;
  input_snapshot: Record<string, unknown>;
  output_snapshot: Record<string, unknown>;
  state_after: Record<string, unknown>;
  state_diff: StateDiff;
  duration_ms: number;
  replayed: boolean;
  error_message: string | null;
  started_at: string | null;
  finished_at: string | null;
}

export interface ExecutionEvent {
  id: string | number;
  run_id: string;
  seq: number;
  event_type: EventType;
  node_id: string | null;
  payload: Record<string, unknown>;
  created_at: string;
}

export interface ApprovalRequest {
  id: string | number;
  run_id: string;
  workflow_slug: string;
  node_id: string;
  prompt: string;
  state_preview: Record<string, unknown>;
  status: "pending" | "approved" | "rejected" | (string & {});
  reviewer: string | null;
  comment: string | null;
  created_at: string;
  resolved_at: string | null;
}

export interface RunSummary {
  run_id: string;
  workflow_slug: string;
  status: RunStatus;
  parent_run_id: string | null;
  forked_from_node: string | null;
  total_duration_ms: number;
  replayed_steps: number;
  executed_steps: number;
  error_message: string | null;
  created_at: string;
  updated_at: string;
}

export interface RunDetail {
  run_id: string;
  workflow_slug: string;
  status: RunStatus;
  input_data: Record<string, unknown>;
  state: Record<string, unknown>;
  output: Record<string, unknown>;
  parent_run_id: string | null;
  forked_from_node: string | null;
  total_duration_ms: number;
  replayed_steps: number;
  executed_steps: number;
  error_message: string | null;
  created_at: string;
  updated_at: string;
  layout: DAGLayout;
  steps: StepExecution[];
  events: ExecutionEvent[];
  approvals: ApprovalRequest[];
  state_diff_from_parent: StateDiff | null;
}

export interface DeadLetterItem {
  id: string | number;
  run_id: string;
  workflow_slug: string;
  node_id: string;
  attempts: number;
  error_message: string;
  payload: Record<string, unknown>;
  resolved: boolean;
  created_at: string;
  resolved_at: string | null;
}

export interface ExecutorInfo {
  node_type: NodeType;
  display_name: string;
  category: string;
  description: string;
  config_schema: Record<string, unknown>;
  sandbox_helpers: string[];
  example_yaml: string;
}

export interface WorkflowRunCount {
  workflow_slug: string;
  total: number;
  succeeded: number;
  failed: number;
  forked: number;
}

export interface OverviewMetrics {
  total_workflows: number;
  total_runs: number;
  succeeded_runs: number;
  failed_runs: number;
  waiting_approval_runs: number;
  forked_runs: number;
  pending_approvals: number;
  unresolved_dlq: number;
  total_steps_executed: number;
  total_steps_replayed: number;
  replay_savings_pct: number;
  avg_run_duration_ms: number;
  llm_provider: string;
  status_breakdown: Record<string, number>;
  workflow_run_counts: WorkflowRunCount[];
}

export type AppTab =
  | "studio"
  | "debugger"
  | "approvals"
  | "dlq"
  | "registry"
  | "editor";
