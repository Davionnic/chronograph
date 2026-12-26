import React, { useCallback, useEffect, useState } from "react";
import {
  AlertCircle,
  CheckCircle2,
  Clock,
  ExternalLink,
  Loader2,
  RefreshCw,
  ShieldCheck,
  XCircle,
} from "lucide-react";
import { api, formatDateTime, safeJsonStringify, shortId } from "../api";
import type { ApprovalRequest, RunDetail } from "../types";

interface ApprovalQueueProps {
  onOpenRun: (runId: string) => void;
  onMetricsChanged: () => void;
}

interface ApprovalFormState {
  reviewer: string;
  comment: string;
  patchText: string;
}

export const ApprovalQueue: React.FC<ApprovalQueueProps> = ({
  onOpenRun,
  onMetricsChanged,
}) => {
  const [filter, setFilter] = useState<"pending" | "all">("pending");
  const [items, setItems] = useState<ApprovalRequest[]>([]);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState<string | null>(null);
  const [forms, setForms] = useState<Record<string, ApprovalFormState>>({});
  const [busyId, setBusyId] = useState<string | null>(null);
  const [actionBanner, setActionBanner] = useState<{
    tone: "emerald" | "rose";
    message: string;
    runId?: string;
  } | null>(null);

  const loadApprovals = useCallback(async () => {
    setLoading(true);
    setError(null);
    try {
      const data = await api.listApprovals(
        filter === "pending" ? { status: "pending" } : undefined
      );
      setItems(data);
    } catch (err) {
      setError(
        err instanceof Error ? err.message : "Failed to load approval queue."
      );
    } finally {
      setLoading(false);
    }
  }, [filter]);

  useEffect(() => {
    void loadApprovals();
  }, [loadApprovals]);

  const getForm = (id: string | number): ApprovalFormState => {
    const key = String(id);
    return (
      forms[key] ?? {
        reviewer: "ops-reviewer",
        comment: "",
        patchText: "{}",
      }
    );
  };

  const updateForm = (
    id: string | number,
    patch: Partial<ApprovalFormState>
  ) => {
    const key = String(id);
    setForms((prev) => ({
      ...prev,
      [key]: {
        ...getForm(id),
        ...patch,
      },
    }));
  };

  const handleDecision = async (
    item: ApprovalRequest,
    decision: "approve" | "reject"
  ) => {
    const form = getForm(item.id);
    let parsedPatch: Record<string, unknown> = {};
    if (decision === "approve" && form.patchText.trim()) {
      try {
        const parsed: unknown = JSON.parse(form.patchText);
        if (parsed === null || typeof parsed !== "object" || Array.isArray(parsed)) {
          setActionBanner({
            tone: "rose",
            message: "State patch must be a valid JSON object.",
          });
          return;
        }
        parsedPatch = parsed as Record<string, unknown>;
      } catch (err) {
        setActionBanner({
          tone: "rose",
          message: `Invalid state patch JSON: ${
            err instanceof Error ? err.message : "parse error"
          }`,
        });
        return;
      }
    }

    setBusyId(String(item.id));
    setActionBanner(null);
    try {
      let updatedRun: RunDetail;
      if (decision === "approve") {
        updatedRun = await api.approveRun(item.run_id, {
          reviewer: form.reviewer.trim() || "ops-reviewer",
          comment: form.comment.trim() || "Approved via HITL Queue",
          node_id: item.node_id,
          state_patch: parsedPatch,
        });
        setActionBanner({
          tone: "emerald",
          message: `Approved node "${item.node_id}" — run ${shortId(
            updatedRun.run_id
          )} resumed (status: ${updatedRun.status}).`,
          runId: updatedRun.run_id,
        });
      } else {
        updatedRun = await api.rejectRun(item.run_id, {
          reviewer: form.reviewer.trim() || "ops-reviewer",
          comment: form.comment.trim() || "Rejected via HITL Queue",
          node_id: item.node_id,
        });
        setActionBanner({
          tone: "rose",
          message: `Rejected approval for node "${item.node_id}" (run status: ${updatedRun.status}).`,
          runId: updatedRun.run_id,
        });
      }
      await loadApprovals();
      onMetricsChanged();
    } catch (err) {
      setActionBanner({
        tone: "rose",
        message:
          err instanceof Error ? err.message : `Failed to ${decision} approval.`,
      });
    } finally {
      setBusyId(null);
    }
  };

  return (
    <section className="cg-panel">
      <div className="cg-panel-header">
        <div className="cg-row" style={{ flexWrap: "wrap" }}>
          <div className="cg-panel-title">
            <ShieldCheck size={16} color="#f59e0b" />
            Human-in-the-Loop Approval Queue
          </div>
          <div className="cg-subtabs">
            <button
              type="button"
              className={`cg-subtab ${filter === "pending" ? "active" : ""}`}
              onClick={() => setFilter("pending")}
            >
              Pending
            </button>
            <button
              type="button"
              className={`cg-subtab ${filter === "all" ? "active" : ""}`}
              onClick={() => setFilter("all")}
            >
              All History
            </button>
          </div>
        </div>

        <button
          type="button"
          className="cg-btn cg-btn-sm"
          onClick={() => void loadApprovals()}
          disabled={loading}
        >
          <RefreshCw size={13} className={loading ? "cg-spinner" : ""} />
          Refresh
        </button>
      </div>

      <div className="cg-panel-body cg-col" style={{ gap: 14 }}>
        {actionBanner && (
          <div className={`cg-alert ${actionBanner.tone} cg-row-between`}>
            <span>{actionBanner.message}</span>
            {actionBanner.runId && (
              <button
                type="button"
                className="cg-btn cg-btn-sm"
                onClick={() => onOpenRun(actionBanner.runId!)}
              >
                <ExternalLink size={12} />
                Open in Run Debugger
              </button>
            )}
          </div>
        )}

        {error && (
          <div className="cg-alert rose">
            <AlertCircle size={15} />
            <span>{error}</span>
          </div>
        )}

        {loading && items.length === 0 ? (
          <div className="cg-empty">
            <Loader2 size={22} className="cg-spinner" color="#f59e0b" />
            <span>Loading approval gates…</span>
          </div>
        ) : items.length === 0 ? (
          <div className="cg-empty">
            <ShieldCheck size={28} color="#10b981" />
            <strong style={{ color: "#dbe6ff" }}>
              {filter === "pending"
                ? "No pending HITL approvals"
                : "No approval requests recorded yet"}
            </strong>
            <span>
              Workflows containing a <code>human_gate</code> node will pause
              checkpointed execution and appear here for operator review.
            </span>
          </div>
        ) : (
          <div className="cg-grid-cards">
            {items.map((item) => {
              const form = getForm(item.id);
              const isPending = item.status === "pending";
              const isBusy = busyId === String(item.id);
              const badgeTone =
                item.status === "approved"
                  ? "emerald"
                  : item.status === "rejected"
                  ? "rose"
                  : "amber";

              return (
                <article
                  key={item.id}
                  className="cg-card cg-col"
                  style={{
                    gap: 12,
                    borderColor: isPending
                      ? "rgba(245, 158, 11, 0.45)"
                      : undefined,
                  }}
                >
                  <div className="cg-row-between" style={{ flexWrap: "wrap" }}>
                    <div className="cg-col" style={{ gap: 3 }}>
                      <div className="cg-row" style={{ flexWrap: "wrap" }}>
                        <strong style={{ fontSize: 14 }}>{item.workflow_slug}</strong>
                        <span className="cg-badge indigo mono">
                          {item.node_id}
                        </span>
                      </div>
                      <div className="cg-row mono cg-muted" style={{ fontSize: 11.2 }}>
                        <span>Run:</span>
                        <button
                          type="button"
                          className="cg-link-btn"
                          onClick={() => onOpenRun(item.run_id)}
                        >
                          {shortId(item.run_id, 16)}
                        </button>
                      </div>
                    </div>

                    <span className={`cg-badge ${badgeTone} mono`}>
                      {item.status.toUpperCase()}
                    </span>
                  </div>

                  <div
                    style={{
                      padding: "10px 12px",
                      borderRadius: 8,
                      background: "rgba(245, 158, 11, 0.08)",
                      border: "1px solid rgba(245, 158, 11, 0.25)",
                      color: "#fef3c7",
                      fontSize: 13,
                    }}
                  >
                    {item.prompt}
                  </div>

                  <div>
                    <span className="cg-label">Checkpointed State Preview</span>
                    <pre className="cg-code-block" style={{ maxHeight: 165 }}>
                      {safeJsonStringify(item.state_preview, 2)}
                    </pre>
                  </div>

                  <div
                    className="cg-row-between cg-muted mono"
                    style={{ fontSize: 11 }}
                  >
                    <span>
                      <Clock size={11} style={{ verticalAlign: "-1px" }} /> Created:{" "}
                      {formatDateTime(item.created_at)}
                    </span>
                    {item.resolved_at && (
                      <span>Resolved: {formatDateTime(item.resolved_at)}</span>
                    )}
                  </div>

                  {isPending ? (
                    <div
                      className="cg-col"
                      style={{
                        gap: 9,
                        paddingTop: 10,
                        borderTop: "1px solid var(--border-hairline)",
                      }}
                    >
                      <div
                        style={{
                          display: "grid",
                          gridTemplateColumns: "1fr 1.3fr",
                          gap: 8,
                        }}
                      >
                        <div>
                          <label className="cg-label">Reviewer</label>
                          <input
                            className="cg-input"
                            value={form.reviewer}
                            onChange={(e) =>
                              updateForm(item.id, { reviewer: e.target.value })
                            }
                            placeholder="ops-reviewer"
                          />
                        </div>
                        <div>
                          <label className="cg-label">Comment</label>
                          <input
                            className="cg-input"
                            value={form.comment}
                            onChange={(e) =>
                              updateForm(item.id, { comment: e.target.value })
                            }
                            placeholder="Decision rationale…"
                          />
                        </div>
                      </div>

                      <div>
                        <label className="cg-label">
                          Optional State Patch (JSON)
                        </label>
                        <textarea
                          className="cg-textarea cg-code-editor"
                          rows={2}
                          value={form.patchText}
                          onChange={(e) =>
                            updateForm(item.id, { patchText: e.target.value })
                          }
                          spellCheck={false}
                        />
                      </div>

                      <div className="cg-row" style={{ flexWrap: "wrap" }}>
                        <button
                          type="button"
                          className="cg-btn cg-btn-emerald"
                          disabled={isBusy}
                          onClick={() => void handleDecision(item, "approve")}
                          style={{ flex: 1 }}
                        >
                          {isBusy ? (
                            <Loader2 size={14} className="cg-spinner" />
                          ) : (
                            <CheckCircle2 size={14} />
                          )}
                          Approve &amp; Resume
                        </button>
                        <button
                          type="button"
                          className="cg-btn cg-btn-rose"
                          disabled={isBusy}
                          onClick={() => void handleDecision(item, "reject")}
                        >
                          <XCircle size={14} />
                          Reject
                        </button>
                      </div>
                    </div>
                  ) : (
                    <div
                      className="cg-card"
                      style={{
                        padding: "8px 11px",
                        background: "var(--bg-input)",
                        fontSize: 12,
                      }}
                    >
                      <div>
                        <span className="cg-muted">Reviewer:</span>{" "}
                        <strong className="mono">{item.reviewer ?? "—"}</strong>
                      </div>
                      {item.comment && (
                        <div className="cg-secondary" style={{ marginTop: 3 }}>
                          “{item.comment}”
                        </div>
                      )}
                    </div>
                  )}
                </article>
              );
            })}
          </div>
        )}
      </div>
    </section>
  );
};
