import type {
  ApprovalRequest,
  CreateWorkflowRequest,
  DeadLetterItem,
  ExecutorInfo,
  OverviewMetrics,
  RunDetail,
  RunSummary,
  ValidateWorkflowRequest,
  ValidateWorkflowResponse,
  WorkflowDetail,
  WorkflowSummary,
} from "./types";

const API_BASE = "/api/v1";

export class ApiError extends Error {
  status: number;
  detail: unknown;

  constructor(message: string, status: number, detail?: unknown) {
    super(message);
    this.name = "ApiError";
    this.status = status;
    this.detail = detail;
  }
}

function extractErrorMessage(body: unknown, fallback: string): string {
  if (!body || typeof body !== "object") {
    return typeof body === "string" && body.trim() ? body : fallback;
  }
  const obj = body as Record<string, unknown>;
  if (typeof obj.detail === "string" && obj.detail.trim()) {
    return obj.detail;
  }
  if (Array.isArray(obj.detail) && obj.detail.length > 0) {
    return obj.detail
      .map((item) => {
        if (typeof item === "string") return item;
        if (item && typeof item === "object") {
          const rec = item as Record<string, unknown>;
          const loc = Array.isArray(rec.loc) ? rec.loc.join(".") : "";
          const msg = typeof rec.msg === "string" ? rec.msg : JSON.stringify(rec);
          return loc ? `${loc}: ${msg}` : msg;
        }
        return String(item);
      })
      .join("; ");
  }
  if (typeof obj.message === "string" && obj.message.trim()) {
    return obj.message;
  }
  if (typeof obj.error === "string" && obj.error.trim()) {
    return obj.error;
  }
  return fallback;
}

async function request<T>(path: string, init?: RequestInit): Promise<T> {
  const headers = new Headers(init?.headers);
  if (init?.body && !headers.has("Content-Type")) {
    headers.set("Content-Type", "application/json");
  }

  let res: Response;
  try {
    res = await fetch(`${API_BASE}${path}`, {
      ...init,
      headers,
    });
  } catch (err) {
    const msg =
      err instanceof Error
        ? `Network error contacting ChronoGraph API: ${err.message}`
        : "Network error contacting ChronoGraph API";
    throw new ApiError(msg, 0);
  }

  const contentType = res.headers.get("content-type") ?? "";
  let parsed: unknown = null;
  if (contentType.includes("application/json")) {
    try {
      parsed = await res.json();
    } catch {
      parsed = null;
    }
  } else {
    try {
      parsed = await res.text();
    } catch {
      parsed = null;
    }
  }

  if (!res.ok) {
    throw new ApiError(
      extractErrorMessage(parsed, `Request failed (${res.status} ${res.statusText})`),
      res.status,
      parsed
    );
  }

  return parsed as T;
}

export const api = {
  listWorkflows(): Promise<WorkflowSummary[]> {
    return request<WorkflowSummary[]>("/workflows");
  },

  getWorkflow(slug: string): Promise<WorkflowDetail> {
    return request<WorkflowDetail>(`/workflows/${encodeURIComponent(slug)}`);
  },

  createWorkflow(payload: CreateWorkflowRequest): Promise<WorkflowDetail> {
    return request<WorkflowDetail>("/workflows", {
      method: "POST",
      body: JSON.stringify(payload),
    });
  },

  validateWorkflow(payload: ValidateWorkflowRequest): Promise<ValidateWorkflowResponse> {
    return request<ValidateWorkflowResponse>("/workflows/validate", {
      method: "POST",
      body: JSON.stringify(payload),
    });
  },

  listRuns(params?: { workflow_slug?: string; status?: string }): Promise<RunSummary[]> {
    const query = new URLSearchParams();
    if (params?.workflow_slug) query.set("workflow_slug", params.workflow_slug);
    if (params?.status) query.set("status", params.status);
    const qs = query.toString();
    return request<RunSummary[]>(`/runs${qs ? `?${qs}` : ""}`);
  },

  createRun(payload: {
    workflow_slug: string;
    input_data: Record<string, unknown>;
  }): Promise<RunDetail> {
    return request<RunDetail>("/runs", {
      method: "POST",
      body: JSON.stringify(payload),
    });
  },

  getRun(runId: string): Promise<RunDetail> {
    return request<RunDetail>(`/runs/${encodeURIComponent(runId)}`);
  },

  forkRun(
    runId: string,
    payload: { from_node_id: string; state_patch: Record<string, unknown> }
  ): Promise<RunDetail> {
    return request<RunDetail>(`/runs/${encodeURIComponent(runId)}/fork`, {
      method: "POST",
      body: JSON.stringify(payload),
    });
  },

  approveRun(
    runId: string,
    payload: {
      reviewer: string;
      comment: string;
      node_id?: string;
      state_patch?: Record<string, unknown>;
    }
  ): Promise<RunDetail> {
    return request<RunDetail>(`/runs/${encodeURIComponent(runId)}/approve`, {
      method: "POST",
      body: JSON.stringify(payload),
    });
  },

  rejectRun(
    runId: string,
    payload: { reviewer: string; comment: string; node_id?: string }
  ): Promise<RunDetail> {
    return request<RunDetail>(`/runs/${encodeURIComponent(runId)}/reject`, {
      method: "POST",
      body: JSON.stringify(payload),
    });
  },

  listApprovals(params?: { status?: string }): Promise<ApprovalRequest[]> {
    const query = new URLSearchParams();
    if (params?.status) query.set("status", params.status);
    const qs = query.toString();
    return request<ApprovalRequest[]>(`/approvals${qs ? `?${qs}` : ""}`);
  },

  listDlq(params?: { resolved?: boolean }): Promise<DeadLetterItem[]> {
    const query = new URLSearchParams();
    if (typeof params?.resolved === "boolean") {
      query.set("resolved", String(params.resolved));
    }
    const qs = query.toString();
    return request<DeadLetterItem[]>(`/dlq${qs ? `?${qs}` : ""}`);
  },

  retryDlqItem(
    itemId: string | number,
    payload?: { state_patch?: Record<string, unknown> }
  ): Promise<RunDetail> {
    return request<RunDetail>(`/dlq/${encodeURIComponent(String(itemId))}/retry`, {
      method: "POST",
      body: JSON.stringify(payload ?? {}),
    });
  },

  listTools(): Promise<ExecutorInfo[]> {
    return request<ExecutorInfo[]>("/tools");
  },

  getOverviewMetrics(): Promise<OverviewMetrics> {
    return request<OverviewMetrics>("/analytics/overview");
  },
};

export interface RunStreamHandlers {
  onOpen?: () => void;
  onMessage?: (data: unknown) => void;
  onClose?: () => void;
}

export function subscribeToRunStream(
  runId: string,
  handlers: RunStreamHandlers
): () => void {
  if (typeof window === "undefined" || !("WebSocket" in window)) {
    return () => {};
  }

  const protocol = window.location.protocol === "https:" ? "wss:" : "ws:";
  const wsUrl = `${protocol}//${window.location.host}/ws/runs/${encodeURIComponent(runId)}`;
  let closedByCaller = false;
  let socket: WebSocket | null = null;

  try {
    socket = new WebSocket(wsUrl);
  } catch {
    handlers.onClose?.();
    return () => {};
  }

  socket.onopen = () => {
    if (!closedByCaller) handlers.onOpen?.();
  };

  socket.onmessage = (event) => {
    if (closedByCaller) return;
    try {
      const parsed: unknown = JSON.parse(String(event.data));
      handlers.onMessage?.(parsed);
    } catch {
      handlers.onMessage?.(event.data);
    }
  };

  socket.onerror = () => {
    // Handled gracefully by onclose; keep silent to avoid noisy console errors
  };

  socket.onclose = () => {
    if (!closedByCaller) handlers.onClose?.();
  };

  return () => {
    closedByCaller = true;
    if (
      socket &&
      (socket.readyState === WebSocket.OPEN ||
        socket.readyState === WebSocket.CONNECTING)
    ) {
      try {
        socket.close();
      } catch {
        // Ignore close errors during unmount
      }
    }
  };
}

export function formatDuration(ms: number | null | undefined): string {
  if (ms === null || ms === undefined || Number.isNaN(ms)) return "—";
  if (ms < 1) return `${ms.toFixed(1)}ms`;
  if (ms < 1000) return `${Math.round(ms)}ms`;
  return `${(ms / 1000).toFixed(2)}s`;
}

export function formatTimestamp(iso: string | null | undefined): string {
  if (!iso) return "—";
  const d = new Date(iso);
  if (Number.isNaN(d.getTime())) return iso;
  return d.toLocaleTimeString([], {
    hour: "2-digit",
    minute: "2-digit",
    second: "2-digit",
  });
}

export function formatDateTime(iso: string | null | undefined): string {
  if (!iso) return "—";
  const d = new Date(iso);
  if (Number.isNaN(d.getTime())) return iso;
  return `${d.toLocaleDateString([], { month: "short", day: "numeric" })} ${d.toLocaleTimeString(
    [],
    {
      hour: "2-digit",
      minute: "2-digit",
      second: "2-digit",
    }
  )}`;
}

export function shortId(id: string | null | undefined, len = 10): string {
  if (!id) return "—";
  return id.length > len ? `${id.slice(0, len)}…` : id;
}

export function safeJsonStringify(value: unknown, space = 2): string {
  try {
    return JSON.stringify(value ?? {}, null, space);
  } catch {
    return String(value);
  }
}
