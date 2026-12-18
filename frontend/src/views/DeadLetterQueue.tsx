import React, { useCallback, useEffect, useState } from "react";
import {
  AlertCircle,
  AlertTriangle,
  CheckCircle2,
  Clock,
  GitBranch,
  Loader2,
  RefreshCw,
  RotateCcw,
} from "lucide-react";
import { api, formatDateTime, safeJsonStringify, shortId } from "../api";
import type { DeadLetterItem, RunDetail } from "../types";

interface DeadLetterQueueProps {
  onOpenRun: (runId: string) => void;
  onRecoveredRun: (run: RunDetail) => void;
  onMetricsChanged: () => void;
}

const DEFAULT_RECOVERY_PATCH = JSON.stringify(
  { simulate_failure: false },
  null,
  2
);

export const DeadLetterQueue: React.FC<DeadLetterQueueProps> = ({
  onOpenRun,
  onRecoveredRun,
  onMetricsChanged,
}) => {
  const [filter, setFilter] = useState<"unresolved" | "all">("unresolved");
  const [items, setItems] = useState<DeadLetterItem[]>([]);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState<string | null>(null);
  const [patchInputs, setPatchInputs] = useState<Record<string, string>>({});
  const [retryingId, setRetryingId] = useState<string | null>(null);
  const [retryError, setRetryError] = useState<string | null>(null);

  const loadDlq = useCallback(async () => {
    setLoading(true);
    setError(null);
    try {
      const data = await api.listDlq(
        filter === "unresolved" ? { resolved: false } : undefined
      );
      setItems(data);
    } catch (err) {
      setError(
        err instanceof Error ? err.message : "Failed to load Dead-Letter Queue."
      );
    } finally {
      setLoading(false);
    }
  }, [filter]);

  useEffect(() => {
    void loadDlq();
  }, [loadDlq]);

  const getPatchText = (id: string | number): string => {
    const key = String(id);
    return patchInputs[key] ?? DEFAULT_RECOVERY_PATCH;
  };

  const setPatchText = (id: string | number, value: string) => {
    setPatchInputs((prev) => ({ ...prev, [String(id)]: value }));
  };

  const handleRetry = async (item: DeadLetterItem) => {
    const rawText = getPatchText(item.id).trim();
    let parsedPatch: Record<string, unknown> = {};
    if (rawText) {
      try {
        const parsed: unknown = JSON.parse(rawText);
        if (parsed === null || typeof parsed !== "object" || Array.isArray(parsed)) {
          setRetryError("Recovery state patch must be a JSON object.");
          return;
        }
        parsedPatch = parsed as Record<string, unknown>;
      } catch (err) {
        setRetryError(
          `Invalid JSON patch for item #${item.id}: ${
            err instanceof Error ? err.message : "syntax error"
          }`
        );
        return;
      }
    }

    setRetryingId(String(item.id));
    setRetryError(null);
    try {
      const recoveredRun = await api.retryDlqItem(item.id, {
        state_patch: parsedPatch,
      });
      await loadDlq();
      onMetricsChanged();
      onRecoveredRun(recoveredRun);
    } catch (err) {
      setRetryError(
        err instanceof Error
          ? err.message
          : "Failed to replay and recover DLQ item."
      );
    } finally {
      setRetryingId(null);
    }
  };

  return (
    <section className="cg-panel">
      <div className="cg-panel-header">
        <div className="cg-row" style={{ flexWrap: "wrap" }}>
          <div className="cg-panel-title">
            <AlertTriangle size={16} color="#f43f5e" />
            Dead-Letter Queue &amp; Fork Recovery
          </div>
          <div className="cg-subtabs">
            <button
              type="button"
              className={`cg-subtab ${filter === "unresolved" ? "active" : ""}`}
              onClick={() => setFilter("unresolved")}
            >
              Unresolved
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
          onClick={() => void loadDlq()}
          disabled={loading}
        >
          <RefreshCw size={13} className={loading ? "cg-spinner" : ""} />
          Refresh
        </button>
      </div>

      <div className="cg-panel-body cg-col" style={{ gap: 14 }}>
        {retryError && (
          <div className="cg-alert rose">
            <AlertCircle size={15} style={{ flexShrink: 0 }} />
            <span>{retryError}</span>
          </div>
        )}

        {error && (
          <div className="cg-alert rose">
            <AlertCircle size={15} style={{ flexShrink: 0 }} />
            <span>{error}</span>
          </div>
        )}

        {loading && items.length === 0 ? (
          <div className="cg-empty">
            <Loader2 size={22} className="cg-spinner" color="#f43f5e" />
            <span>Inspecting dead-letter fault records…</span>
          </div>
        ) : items.length === 0 ? (
          <div className="cg-empty">
            <CheckCircle2 size={28} color="#10b981" />
            <strong style={{ color: "#dbe6ff" }}>
              {filter === "unresolved"
                ? "Zero unresolved dead-letter failures"
                : "Dead-Letter Queue is empty"}
            </strong>
            <span>
              Nodes that exhaust their retry policy are captured here with full
              checkpoint snapshots for zero-cost ancestor replay recovery.
            </span>
          </div>
        ) : (
          <div className="cg-grid-cards">
            {items.map((item) => {
              const isBusy = retryingId === String(item.id);
              const patchText = getPatchText(item.id);

              let patchValid = true;
              if (patchText.trim()) {
                try {
                  const p: unknown = JSON.parse(patchText);
                  patchValid =
                    p !== null && typeof p === "object" && !Array.isArray(p);
                } catch {
                  patchValid = false;
                }
              }

              return (
                <article
                  key={item.id}
                  className="cg-card cg-col"
                  style={{
                    gap: 12,
                    borderColor: !item.resolved
                      ? "rgba(244, 63, 94, 0.45)"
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
                        <span>Failed Run:</span>
                        <button
                          type="button"
                          className="cg-link-btn"
                          onClick={() => onOpenRun(item.run_id)}
                        >
                          {shortId(item.run_id, 16)}
                        </button>
                      </div>
                    </div>

                    <div className="cg-row">
                      <span className="cg-badge rose mono">
                        {item.attempts} attempt{item.attempts === 1 ? "" : "s"}
                      </span>
                      <span
                        className={`cg-badge ${item.resolved ? "emerald" : "rose"} mono`}
                      >
                        {item.resolved ? "RESOLVED" : "OPEN"}
                      </span>
                    </div>
                  </div>

                  {/* Error Detail Callout */}
                  <div className="cg-alert rose" style={{ padding: "9px 11px" }}>
                    <AlertCircle size={15} style={{ flexShrink: 0, marginTop: 1 }} />
                    <span
                      className="mono"
                      style={{ fontSize: 11.8, wordBreak: "break-word" }}
                    >
                      {item.error_message}
                    </span>
                  </div>

                  {/* Captured Fault Payload */}
                  <div>
                    <span className="cg-label">Captured Fault Payload</span>
                    <pre className="cg-code-block" style={{ maxHeight: 155 }}>
                      {safeJsonStringify(item.payload, 2)}
                    </pre>
                  </div>

                  <div
                    className="cg-row-between mono cg-muted"
                    style={{ fontSize: 11 }}
                  >
                    <span>
                      <Clock size={11} style={{ verticalAlign: "-1px" }} /> Failed:{" "}
                      {formatDateTime(item.created_at)}
                    </span>
                    {item.resolved_at && (
                      <span>Recovered: {formatDateTime(item.resolved_at)}</span>
                    )}
                  </div>

                  {!item.resolved && (
                    <div
                      className="cg-col"
                      style={{
                        gap: 8,
                        paddingTop: 10,
                        borderTop: "1px solid var(--border-hairline)",
                      }}
                    >
                      <div className="cg-row-between">
                        <label className="cg-label" style={{ marginBottom: 0 }}>
                          Recovery State Patch Override (JSON)
                        </label>
                        <button
                          type="button"
                          className="cg-btn cg-btn-sm"
                          style={{ padding: "2px 7px", fontSize: 10.5 }}
                          onClick={() => setPatchText(item.id, "{}")}
                        >
                          <RotateCcw size={11} />
                          Empty {}
                        </button>
                      </div>
                      <textarea
                        className="cg-textarea cg-code-editor"
                        rows={3}
                        value={patchText}
                        onChange={(e) => setPatchText(item.id, e.target.value)}
                        spellCheck={false}
                      />
                      <span className="cg-muted" style={{ fontSize: 11.2 }}>
                        Hint: Keep{" "}
                        <code style={{ color: "#22d3ee" }}>
                          {`{"simulate_failure": false}`}
                        </code>{" "}
                        to clear chaos fault flags while replaying all completed
                        upstream ancestors at 0ms.
                      </span>
                      {!patchValid && (
                        <span
                          className="mono"
                          style={{ color: "#fb7185", fontSize: 11.2 }}
                        >
                          Invalid JSON object.
                        </span>
                      )}

                      <button
                        type="button"
                        className="cg-btn cg-btn-cyan"
                        disabled={isBusy || !patchValid}
                        onClick={() => void handleRetry(item)}
                        style={{ width: "100%" }}
                      >
                        {isBusy ? (
                          <>
                            <Loader2 size={14} className="cg-spinner" />
                            Replaying &amp; Forking…
                          </>
                        ) : (
                          <>
                            <GitBranch size={14} />
                            Replay &amp; Recover via Fork
                          </>
                        )}
                      </button>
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
