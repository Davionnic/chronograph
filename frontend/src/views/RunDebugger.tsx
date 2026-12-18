import React, { useCallback, useEffect, useMemo, useRef, useState } from "react";
import {
  Activity,
  AlertCircle,
  CheckCircle2,
  Clock,
  FastForward,
  GitBranch,
  History,
  Loader2,
  Radio,
  RefreshCw,
  ShieldAlert,
  XCircle,
} from "lucide-react";
import {
  api,
  formatDateTime,
  formatDuration,
  formatTimestamp,
  safeJsonStringify,
  shortId,
  subscribeToRunStream,
} from "../api";
import { CheckpointDrawer, StateDiffView } from "../components/CheckpointDrawer";
import { DagCanvas } from "../components/DagCanvas";
import type { RunDetail, RunSummary } from "../types";

interface RunDebuggerProps {
  activeRunId: string | null;
  onSelectRunId: (runId: string | null) => void;
  onMetricsChanged: () => void;
}

const STATUS_FILTERS = [
  { id: "", label: "All" },
  { id: "succeeded", label: "Succeeded" },
  { id: "waiting_approval", label: "Approval" },
  { id: "failed", label: "Failed" },
  { id: "running", label: "Running" },
];

function statusBadgeTone(status: string): string {
  switch (status) {
    case "succeeded":
      return "emerald";
    case "waiting_approval":
      return "amber";
    case "failed":
      return "rose";
    case "running":
    case "retrying":
      return "indigo";
    case "replayed":
      return "cyan";
    default:
      return "slate";
  }
}

function eventBadgeTone(eventType: string): string {
  if (eventType.includes("replayed") || eventType.includes("forked")) return "cyan";
  if (eventType.includes("succeeded") || eventType.includes("completed") || eventType.includes("granted")) {
    return "emerald";
  }
  if (eventType.includes("failed") || eventType.includes("rejected")) return "rose";
  if (eventType.includes("approval")) return "amber";
  if (eventType.includes("retrying") || eventType.includes("started")) return "indigo";
  return "slate";
}

function pickInitialNodeId(run: RunDetail): string | null {
  const waiting = run.steps.find((s) => s.status === "waiting_approval");
  if (waiting) return waiting.node_id;
  const failed = run.steps.find((s) => s.status === "failed");
  if (failed) return failed.node_id;
  if (run.forked_from_node) return run.forked_from_node;
  if (run.steps.length > 0) return run.steps[run.steps.length - 1].node_id;
  return run.layout?.nodes?.[0]?.id ?? null;
}

export const RunDebugger: React.FC<RunDebuggerProps> = ({
  activeRunId,
  onSelectRunId,
  onMetricsChanged,
}) => {
  const [runs, setRuns] = useState<RunSummary[]>([]);
  const [loadingRuns, setLoadingRuns] = useState(true);
  const [runsError, setRunsError] = useState<string | null>(null);
  const [statusFilter, setStatusFilter] = useState("");
  const [workflowFilter, setWorkflowFilter] = useState("");

  const [runDetail, setRunDetail] = useState<RunDetail | null>(null);
  const [loadingDetail, setLoadingDetail] = useState(false);
  const [detailError, setDetailError] = useState<string | null>(null);

  const [selectedNodeId, setSelectedNodeId] = useState<string | null>(null);
  const [bottomTab, setBottomTab] = useState<"events" | "state">("events");
  const [showParentDiff, setShowParentDiff] = useState(false);
  const [wsConnected, setWsConnected] = useState(false);

  // Inline HITL approval controls
  const [reviewer, setReviewer] = useState("ops-lead");
  const [comment, setComment] = useState("");
  const [approvalPatch, setApprovalPatch] = useState("{}");
  const [approving, setApproving] = useState(false);
  const [approvalError, setApprovalError] = useState<string | null>(null);

  const wsRefreshTimerRef = useRef<number | null>(null);

  const fetchRuns = useCallback(async () => {
    setLoadingRuns(true);
    setRunsError(null);
    try {
      const list = await api.listRuns({
        workflow_slug: workflowFilter || undefined,
        status: statusFilter || undefined,
      });
      setRuns(list);
      if (!activeRunId && list.length > 0) {
        onSelectRunId(list[0].run_id);
      }
    } catch (err) {
      setRunsError(err instanceof Error ? err.message : "Failed to load runs.");
    } finally {
      setLoadingRuns(false);
    }
  }, [workflowFilter, statusFilter, activeRunId, onSelectRunId]);

  useEffect(() => {
    void fetchRuns();
  }, [fetchRuns]);

  const fetchRunDetail = useCallback(
    async (runId: string, preserveSelection = false) => {
      setLoadingDetail(true);
      setDetailError(null);
      try {
        const detail = await api.getRun(runId);
        setRunDetail(detail);
        if (!preserveSelection) {
          setSelectedNodeId(pickInitialNodeId(detail));
          setShowParentDiff(false);
          setApprovalError(null);
          setComment("");
          setApprovalPatch("{}");
        }
      } catch (err) {
        setDetailError(
          err instanceof Error ? err.message : "Failed to load run details."
        );
      } finally {
        setLoadingDetail(false);
      }
    },
    []
  );

  useEffect(() => {
    if (!activeRunId) {
      setRunDetail(null);
      setSelectedNodeId(null);
      return;
    }
    void fetchRunDetail(activeRunId, false);
  }, [activeRunId, fetchRunDetail]);

  // Live WebSocket stream subscription for active run
  useEffect(() => {
    if (!activeRunId) {
      setWsConnected(false);
      return;
    }
    setWsConnected(false);
    const unsubscribe = subscribeToRunStream(activeRunId, {
      onOpen: () => setWsConnected(true),
      onClose: () => setWsConnected(false),
      onMessage: () => {
        if (wsRefreshTimerRef.current !== null) {
          window.clearTimeout(wsRefreshTimerRef.current);
        }
        wsRefreshTimerRef.current = window.setTimeout(() => {
          void fetchRunDetail(activeRunId, true);
          void fetchRuns();
          onMetricsChanged();
        }, 250);
      },
    });

    return () => {
      unsubscribe();
      if (wsRefreshTimerRef.current !== null) {
        window.clearTimeout(wsRefreshTimerRef.current);
        wsRefreshTimerRef.current = null;
      }
    };
  }, [activeRunId, fetchRunDetail, fetchRuns, onMetricsChanged]);

  const workflowOptions = useMemo(() => {
    const set = new Set<string>();
    for (const r of runs) set.add(r.workflow_slug);
    if (runDetail) set.add(runDetail.workflow_slug);
    return Array.from(set).sort();
  }, [runs, runDetail]);

  const selectedLayoutNode = useMemo(() => {
    if (!runDetail || !selectedNodeId) return null;
    return runDetail.layout?.nodes?.find((n) => n.id === selectedNodeId) ?? null;
  }, [runDetail, selectedNodeId]);

  const selectedStep = useMemo(() => {
    if (!runDetail || !selectedNodeId) return null;
    const matching = runDetail.steps.filter((s) => s.node_id === selectedNodeId);
    if (matching.length === 0) return null;
    return matching.reduce((latest, cur) =>
      cur.attempt >= latest.attempt ? cur : latest
    );
  }, [runDetail, selectedNodeId]);

  const pendingApproval = useMemo(() => {
    if (!runDetail) return null;
    return runDetail.approvals?.find((a) => a.status === "pending") ?? null;
  }, [runDetail]);

  const parsedApprovalPatch = useMemo(() => {
    const trimmed = approvalPatch.trim();
    if (!trimmed) return { ok: true as const, value: {} as Record<string, unknown> };
    try {
      const parsed: unknown = JSON.parse(trimmed);
      if (parsed === null || typeof parsed !== "object" || Array.isArray(parsed)) {
        return { ok: false as const, error: "State patch must be a JSON object." };
      }
      return { ok: true as const, value: parsed as Record<string, unknown> };
    } catch (err) {
      return {
        ok: false as const,
        error: err instanceof Error ? err.message : "Invalid JSON",
      };
    }
  }, [approvalPatch]);

  const handleInlineDecision = async (action: "approve" | "reject") => {
    if (!runDetail) return;
    if (action === "approve" && !parsedApprovalPatch.ok) return;

    setApproving(true);
    setApprovalError(null);
    try {
      const updated =
        action === "approve"
          ? await api.approveRun(runDetail.run_id, {
              reviewer: reviewer.trim() || "ops-lead",
              comment: comment.trim() || "Approved from Run Debugger",
              state_patch: parsedApprovalPatch.value,
            })
          : await api.rejectRun(runDetail.run_id, {
              reviewer: reviewer.trim() || "ops-lead",
              comment: comment.trim() || "Rejected from Run Debugger",
            });
      setRunDetail(updated);
      setSelectedNodeId(pickInitialNodeId(updated));
      void fetchRuns();
      onMetricsChanged();
    } catch (err) {
      setApprovalError(
        err instanceof Error ? err.message : `Failed to ${action} run.`
      );
    } finally {
      setApproving(false);
    }
  };

  const handleForkCreated = (childRun: RunDetail) => {
    setRunDetail(childRun);
    onSelectRunId(childRun.run_id);
    setSelectedNodeId(pickInitialNodeId(childRun));
    void fetchRuns();
    onMetricsChanged();
  };

  const showDrawer = Boolean(runDetail && selectedLayoutNode);

  return (
    <div className={`cg-debugger-layout ${showDrawer ? "with-drawer" : ""}`}>
      {/* Left Run History Rail */}
      <section className="cg-panel">
        <div className="cg-panel-header">
          <div className="cg-panel-title">
            <Activity size={15} color="#818cf8" />
            Durable Runs
          </div>
          <button
            type="button"
            className="cg-btn cg-btn-sm"
            onClick={() => void fetchRuns()}
            disabled={loadingRuns}
            title="Refresh runs"
          >
            <RefreshCw size={13} className={loadingRuns ? "cg-spinner" : ""} />
          </button>
        </div>

        <div className="cg-panel-body cg-col" style={{ gap: 10 }}>
          <select
            className="cg-select"
            value={workflowFilter}
            onChange={(e) => setWorkflowFilter(e.target.value)}
            aria-label="Filter by workflow"
          >
            <option value="">All workflows</option>
            {workflowOptions.map((slug) => (
              <option key={slug} value={slug}>
                {slug}
              </option>
            ))}
          </select>

          <div className="cg-row" style={{ flexWrap: "wrap", gap: 4 }}>
            {STATUS_FILTERS.map((f) => (
              <button
                key={f.id || "all"}
                type="button"
                className={`cg-subtab ${statusFilter === f.id ? "active" : ""}`}
                style={{
                  border: "1px solid var(--border-hairline)",
                  padding: "4px 8px",
                  fontSize: 11.2,
                }}
                onClick={() => setStatusFilter(f.id)}
              >
                {f.label}
              </button>
            ))}
          </div>

          {runsError && (
            <div className="cg-alert rose">
              <AlertCircle size={14} />
              <span>{runsError}</span>
            </div>
          )}

          {loadingRuns && runs.length === 0 ? (
            <div className="cg-empty">
              <Loader2 size={20} className="cg-spinner" color="#818cf8" />
              <span>Loading run ledger…</span>
            </div>
          ) : runs.length === 0 ? (
            <div className="cg-empty">
              <span>No runs match the current filters.</span>
            </div>
          ) : (
            <div className="cg-list">
              {runs.map((r) => (
                <button
                  key={r.run_id}
                  type="button"
                  className={`cg-list-item ${activeRunId === r.run_id ? "active" : ""}`}
                  onClick={() => onSelectRunId(r.run_id)}
                >
                  <div className="cg-row-between">
                    <span
                      style={{
                        fontWeight: 600,
                        fontSize: 12.6,
                        overflow: "hidden",
                        textOverflow: "ellipsis",
                        whiteSpace: "nowrap",
                      }}
                    >
                      {r.workflow_slug}
                    </span>
                    <span className={`cg-badge ${statusBadgeTone(r.status)} mono`}>
                      {r.status}
                    </span>
                  </div>

                  <div className="cg-row-between mono cg-muted" style={{ fontSize: 10.8 }}>
                    <span>{shortId(r.run_id, 14)}</span>
                    <span>{formatDuration(r.total_duration_ms)}</span>
                  </div>

                  <div className="cg-row" style={{ flexWrap: "wrap", gap: 5 }}>
                    <span className="cg-badge slate mono">
                      {r.executed_steps} exec
                    </span>
                    {r.replayed_steps > 0 && (
                      <span className="cg-badge cyan mono">
                        <FastForward size={10} />
                        {r.replayed_steps} replayed
                      </span>
                    )}
                    {r.forked_from_node && (
                      <span className="cg-badge cyan mono">
                        <GitBranch size={10} />
                        forked from {r.forked_from_node}
                      </span>
                    )}
                  </div>

                  <div className="cg-muted" style={{ fontSize: 10.5 }}>
                    {formatDateTime(r.created_at)}
                  </div>
                </button>
              ))}
            </div>
          )}
        </div>
      </section>

      {/* Center Interactive Canvas + Lineage + Event Ledger */}
      <section className="cg-panel">
        {loadingDetail && !runDetail ? (
          <div className="cg-empty" style={{ minHeight: 480 }}>
            <Loader2 size={24} className="cg-spinner" color="#818cf8" />
            <span>Hydrating checkpoint DAG &amp; event ledger…</span>
          </div>
        ) : detailError ? (
          <div className="cg-panel-body">
            <div className="cg-alert rose">
              <AlertCircle size={16} />
              <span>{detailError}</span>
            </div>
          </div>
        ) : !runDetail ? (
          <div className="cg-empty" style={{ minHeight: 480 }}>
            <History size={24} color="#6366f1" />
            <span>Select a run from the left panel or launch one in Workflow Studio.</span>
          </div>
        ) : (
          <>
            <div className="cg-panel-header">
              <div className="cg-col" style={{ gap: 4 }}>
                <div className="cg-row" style={{ flexWrap: "wrap" }}>
                  <strong style={{ fontSize: 15 }}>{runDetail.workflow_slug}</strong>
                  <span className={`cg-badge ${statusBadgeTone(runDetail.status)} mono`}>
                    {runDetail.status.toUpperCase()}
                  </span>
                  <span
                    className={`cg-badge ${wsConnected ? "emerald" : "slate"} mono`}
                    title="WebSocket live event stream status"
                  >
                    <Radio size={10} />
                    {wsConnected ? "Live WS" : "Synced"}
                  </span>
                </div>
                <div
                  className="cg-row mono cg-muted"
                  style={{ fontSize: 11.2, flexWrap: "wrap", gap: 10 }}
                >
                  <span>run_id: {runDetail.run_id}</span>
                  <span>
                    <Clock size={11} style={{ verticalAlign: "-1px" }} />{" "}
                    {formatDuration(runDetail.total_duration_ms)}
                  </span>
                  <span>
                    {runDetail.executed_steps} executed ·{" "}
                    <span style={{ color: "#22d3ee" }}>
                      {runDetail.replayed_steps} replayed
                    </span>
                  </span>
                </div>
              </div>

              <button
                type="button"
                className="cg-btn cg-btn-sm"
                onClick={() => void fetchRunDetail(runDetail.run_id, true)}
                disabled={loadingDetail}
              >
                <RefreshCw size={13} className={loadingDetail ? "cg-spinner" : ""} />
                Reload
              </button>
            </div>

            <div className="cg-panel-body cg-col" style={{ gap: 14 }}>
              {/* Parent Fork Lineage Strip */}
              {runDetail.parent_run_id && (
                <div className="cg-alert cyan cg-col" style={{ gap: 8 }}>
                  <div
                    className="cg-row-between"
                    style={{ width: "100%", flexWrap: "wrap" }}
                  >
                    <div className="cg-row" style={{ flexWrap: "wrap" }}>
                      <GitBranch size={15} />
                      <span>
                        <strong>Time-Travel Fork</strong> from node{" "}
                        <code style={{ color: "#ffffff" }}>
                          {runDetail.forked_from_node}
                        </code>{" "}
                        of parent{" "}
                        <button
                          type="button"
                          className="cg-link-btn"
                          onClick={() => onSelectRunId(runDetail.parent_run_id)}
                        >
                          {shortId(runDetail.parent_run_id, 14)}
                        </button>
                      </span>
                    </div>
                    {runDetail.state_diff_from_parent && (
                      <button
                        type="button"
                        className="cg-btn cg-btn-sm cg-btn-cyan"
                        onClick={() => setShowParentDiff((v) => !v)}
                      >
                        {showParentDiff ? "Hide Parent Diff" : "View State Diff vs Parent"}
                      </button>
                    )}
                  </div>
                  {showParentDiff && runDetail.state_diff_from_parent && (
                    <div style={{ width: "100%" }}>
                      <StateDiffView diff={runDetail.state_diff_from_parent} />
                    </div>
                  )}
                </div>
              )}

              {/* Inline HITL Approval Banner */}
              {runDetail.status === "waiting_approval" && (
                <div
                  className="cg-alert amber cg-col"
                  style={{ gap: 10, padding: "14px 16px" }}
                >
                  <div className="cg-row-between" style={{ width: "100%", flexWrap: "wrap" }}>
                    <div className="cg-row">
                      <ShieldAlert size={17} color="#fbbf24" />
                      <strong style={{ fontSize: 13.8, color: "#fef3c7" }}>
                        Human-in-the-Loop Gate Paused Execution
                      </strong>
                      {pendingApproval && (
                        <span className="cg-badge amber mono">
                          node: {pendingApproval.node_id}
                        </span>
                      )}
                    </div>
                    <span className="cg-badge amber mono">AWAITING DECISION</span>
                  </div>

                  {pendingApproval?.prompt && (
                    <div
                      style={{
                        fontSize: 13,
                        color: "#fffbeb",
                        background: "rgba(11, 14, 23, 0.35)",
                        padding: "8px 11px",
                        borderRadius: 6,
                        width: "100%",
                      }}
                    >
                      {pendingApproval.prompt}
                    </div>
                  )}

                  <div
                    style={{
                      display: "grid",
                      gridTemplateColumns: "1fr 1.6fr",
                      gap: 10,
                      width: "100%",
                    }}
                  >
                    <div>
                      <label className="cg-label" style={{ color: "#fde68a" }}>
                        Reviewer
                      </label>
                      <input
                        className="cg-input"
                        value={reviewer}
                        onChange={(e) => setReviewer(e.target.value)}
                        placeholder="ops-lead"
                      />
                    </div>
                    <div>
                      <label className="cg-label" style={{ color: "#fde68a" }}>
                        Decision Comment
                      </label>
                      <input
                        className="cg-input"
                        value={comment}
                        onChange={(e) => setComment(e.target.value)}
                        placeholder="Verified compliance checks — approve resume"
                      />
                    </div>
                  </div>

                  <div style={{ width: "100%" }}>
                    <label className="cg-label" style={{ color: "#fde68a" }}>
                      Optional Approval State Patch (JSON)
                    </label>
                    <textarea
                      className="cg-textarea cg-code-editor"
                      rows={2}
                      value={approvalPatch}
                      onChange={(e) => setApprovalPatch(e.target.value)}
                      spellCheck={false}
                    />
                    {!parsedApprovalPatch.ok && (
                      <div className="mono" style={{ color: "#fb7185", fontSize: 11 }}>
                        {parsedApprovalPatch.error}
                      </div>
                    )}
                  </div>

                  {approvalError && (
                    <div className="cg-alert rose" style={{ width: "100%" }}>
                      <AlertCircle size={14} />
                      <span>{approvalError}</span>
                    </div>
                  )}

                  <div className="cg-row" style={{ flexWrap: "wrap" }}>
                    <button
                      type="button"
                      className="cg-btn cg-btn-emerald"
                      disabled={approving || !parsedApprovalPatch.ok}
                      onClick={() => void handleInlineDecision("approve")}
                    >
                      {approving ? (
                        <Loader2 size={14} className="cg-spinner" />
                      ) : (
                        <CheckCircle2 size={14} />
                      )}
                      Approve &amp; Resume Run
                    </button>
                    <button
                      type="button"
                      className="cg-btn cg-btn-rose"
                      disabled={approving}
                      onClick={() => void handleInlineDecision("reject")}
                    >
                      <XCircle size={14} />
                      Reject Run
                    </button>
                  </div>
                </div>
              )}

              {/* Run Error Banner */}
              {runDetail.error_message && (
                <div className="cg-alert rose">
                  <AlertCircle size={16} style={{ flexShrink: 0, marginTop: 1 }} />
                  <div className="cg-col" style={{ gap: 2 }}>
                    <strong>Run Failed</strong>
                    <span className="mono" style={{ fontSize: 12 }}>
                      {runDetail.error_message}
                    </span>
                  </div>
                </div>
              )}

              {/* Interactive Live DAG Canvas */}
              <DagCanvas
                layout={runDetail.layout}
                steps={runDetail.steps}
                selectedNodeId={selectedNodeId}
                onSelectNode={(nodeId) => setSelectedNodeId(nodeId)}
                forkedFromNode={runDetail.forked_from_node}
                title="Live Checkpoint DAG — Click any node to inspect diff & time-travel fork"
                minHeight={300}
              />

              {/* Bottom Ledger / State Panel */}
              <div className="cg-col" style={{ gap: 10 }}>
                <div className="cg-row-between" style={{ flexWrap: "wrap" }}>
                  <div className="cg-subtabs">
                    <button
                      type="button"
                      className={`cg-subtab ${bottomTab === "events" ? "active" : ""}`}
                      onClick={() => setBottomTab("events")}
                    >
                      Immutable Event Ledger ({runDetail.events?.length ?? 0})
                    </button>
                    <button
                      type="button"
                      className={`cg-subtab ${bottomTab === "state" ? "active" : ""}`}
                      onClick={() => setBottomTab("state")}
                    >
                      Run Input / State / Output
                    </button>
                  </div>
                  <span className="cg-muted" style={{ fontSize: 11.5 }}>
                    Click a node ID in the ledger to jump to its checkpoint
                  </span>
                </div>

                {bottomTab === "events" ? (
                  <div className="cg-table-wrap" style={{ maxHeight: 260 }}>
                    <table className="cg-table">
                      <thead>
                        <tr>
                          <th style={{ width: 58 }}>Seq</th>
                          <th style={{ width: 92 }}>Time</th>
                          <th style={{ width: 168 }}>Event Type</th>
                          <th style={{ width: 150 }}>Node</th>
                          <th>Payload Preview</th>
                        </tr>
                      </thead>
                      <tbody>
                        {(runDetail.events ?? []).length === 0 ? (
                          <tr>
                            <td colSpan={5} className="cg-muted" style={{ textAlign: "center" }}>
                              No events logged yet.
                            </td>
                          </tr>
                        ) : (
                          runDetail.events.map((ev) => (
                            <tr key={`${ev.id}-${ev.seq}`}>
                              <td className="mono cg-muted">#{ev.seq}</td>
                              <td className="mono cg-secondary" style={{ fontSize: 11 }}>
                                {formatTimestamp(ev.created_at)}
                              </td>
                              <td>
                                <span
                                  className={`cg-badge ${eventBadgeTone(ev.event_type)} mono`}
                                >
                                  {ev.event_type}
                                </span>
                              </td>
                              <td className="mono">
                                {ev.node_id ? (
                                  <button
                                    type="button"
                                    className="cg-link-btn"
                                    onClick={() => setSelectedNodeId(ev.node_id)}
                                  >
                                    {ev.node_id}
                                  </button>
                                ) : (
                                  <span className="cg-muted">—</span>
                                )}
                              </td>
                              <td
                                className="mono cg-secondary"
                                style={{
                                  fontSize: 11.2,
                                  maxWidth: 420,
                                  wordBreak: "break-word",
                                }}
                              >
                                {safeJsonStringify(ev.payload ?? {}, 0)}
                              </td>
                            </tr>
                          ))
                        )}
                      </tbody>
                    </table>
                  </div>
                ) : (
                  <div
                    style={{
                      display: "grid",
                      gridTemplateColumns: "repeat(auto-fit, minmax(220px, 1fr))",
                      gap: 10,
                    }}
                  >
                    <div>
                      <span className="cg-label">Input Data</span>
                      <pre className="cg-code-block" style={{ maxHeight: 220 }}>
                        {safeJsonStringify(runDetail.input_data, 2)}
                      </pre>
                    </div>
                    <div>
                      <span className="cg-label">Current State</span>
                      <pre className="cg-code-block" style={{ maxHeight: 220 }}>
                        {safeJsonStringify(runDetail.state, 2)}
                      </pre>
                    </div>
                    <div>
                      <span className="cg-label">Final Output</span>
                      <pre className="cg-code-block" style={{ maxHeight: 220 }}>
                        {safeJsonStringify(runDetail.output, 2)}
                      </pre>
                    </div>
                  </div>
                )}
              </div>
            </div>
          </>
        )}
      </section>

      {/* Right Slide-in Checkpoint & Time-Travel Drawer */}
      {showDrawer && runDetail && selectedLayoutNode && (
        <CheckpointDrawer
          run={runDetail}
          node={selectedLayoutNode}
          step={selectedStep}
          onClose={() => setSelectedNodeId(null)}
          onForkCreated={handleForkCreated}
        />
      )}
    </div>
  );
};
