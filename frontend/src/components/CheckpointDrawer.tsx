import React, { useEffect, useMemo, useState } from "react";
import {
  AlertCircle,
  Check,
  Clock,
  Copy,
  GitBranch,
  History,
  Loader2,
  X,
} from "lucide-react";
import { api, formatDuration, formatTimestamp, safeJsonStringify } from "../api";
import type { LayoutNode, RunDetail, StateDiff, StepExecution } from "../types";

interface CheckpointDrawerProps {
  run: RunDetail;
  node: LayoutNode;
  step: StepExecution | null;
  onClose: () => void;
  onForkCreated: (childRun: RunDetail) => void;
}

type SnapshotTab = "input" | "output" | "state_after" | "config";

function getStatusBadgeClass(step: StepExecution | null): string {
  if (!step) return "slate";
  if (step.replayed || step.status === "replayed") return "cyan";
  switch (step.status) {
    case "succeeded":
      return "emerald";
    case "waiting_approval":
      return "amber";
    case "failed":
      return "rose";
    case "running":
    case "retrying":
      return "indigo";
    default:
      return "slate";
  }
}

export const StateDiffView: React.FC<{ diff: StateDiff | null | undefined }> = ({
  diff,
}) => {
  const addedEntries = Object.entries(diff?.added ?? {});
  const removedEntries = Object.entries(diff?.removed ?? {});
  const changedEntries = Object.entries(diff?.changed ?? {});
  const total = addedEntries.length + removedEntries.length + changedEntries.length;

  if (total === 0) {
    return (
      <div className="cg-muted mono" style={{ fontSize: 11.5, padding: "6px 2px" }}>
        No state mutations recorded in this checkpoint.
      </div>
    );
  }

  return (
    <div className="cg-diff-list">
      {addedEntries.map(([key, val]) => (
        <div key={`add-${key}`} className="cg-diff-row added">
          <strong>+ {key}</strong>: {safeJsonStringify(val, 0)}
        </div>
      ))}
      {changedEntries.map(([key, delta]) => (
        <div key={`chg-${key}`} className="cg-diff-row changed">
          <strong>~ {key}</strong>: {safeJsonStringify(delta.before, 0)}{" "}
          <span style={{ opacity: 0.75 }}>-&gt;</span>{" "}
          {safeJsonStringify(delta.after, 0)}
        </div>
      ))}
      {removedEntries.map(([key, val]) => (
        <div key={`rem-${key}`} className="cg-diff-row removed">
          <strong>- {key}</strong>: {safeJsonStringify(val, 0)}
        </div>
      ))}
    </div>
  );
};

export const CheckpointDrawer: React.FC<CheckpointDrawerProps> = ({
  run,
  node,
  step,
  onClose,
  onForkCreated,
}) => {
  const [snapshotTab, setSnapshotTab] = useState<SnapshotTab>("output");
  const [patchText, setPatchText] = useState<string>("{}");
  const [forking, setForking] = useState(false);
  const [forkError, setForkError] = useState<string | null>(null);
  const [copied, setCopied] = useState(false);

  useEffect(() => {
    setForkError(null);
    // Helpful default patch if this node failed with simulate_failure in state/input
    const hasSimFailure =
      run.state?.simulate_failure === true ||
      run.input_data?.simulate_failure === true ||
      step?.input_snapshot?.simulate_failure === true;
    if (step?.status === "failed" && hasSimFailure) {
      setPatchText(JSON.stringify({ simulate_failure: false }, null, 2));
    } else {
      setPatchText("{}");
    }
    if (!step) {
      setSnapshotTab("config");
    } else {
      setSnapshotTab("output");
    }
  }, [run.run_id, node.id, step?.id]);

  const parsedPatch = useMemo(() => {
    const trimmed = patchText.trim();
    if (!trimmed) return { ok: true as const, value: {} as Record<string, unknown> };
    try {
      const parsed: unknown = JSON.parse(trimmed);
      if (parsed === null || typeof parsed !== "object" || Array.isArray(parsed)) {
        return {
          ok: false as const,
          error: "State patch must be a JSON object (e.g. {\"key\": \"value\"}).",
        };
      }
      return { ok: true as const, value: parsed as Record<string, unknown> };
    } catch (err) {
      return {
        ok: false as const,
        error: err instanceof Error ? err.message : "Invalid JSON",
      };
    }
  }, [patchText]);

  const activeJsonPayload = useMemo(() => {
    if (snapshotTab === "config") {
      return {
        node_type: node.node_type,
        config: node.config,
        retry_policy: node.retry_policy,
      };
    }
    if (!step) return {};
    if (snapshotTab === "input") return step.input_snapshot ?? {};
    if (snapshotTab === "output") return step.output_snapshot ?? {};
    return step.state_after ?? {};
  }, [snapshotTab, node, step]);

  const handleCopyJson = async () => {
    try {
      await navigator.clipboard.writeText(safeJsonStringify(activeJsonPayload, 2));
      setCopied(true);
      setTimeout(() => setCopied(false), 1400);
    } catch {
      // Clipboard unavailable
    }
  };

  const handleFork = async () => {
    if (!parsedPatch.ok) return;
    setForking(true);
    setForkError(null);
    try {
      const childRun = await api.forkRun(run.run_id, {
        from_node_id: node.id,
        state_patch: parsedPatch.value,
      });
      onForkCreated(childRun);
    } catch (err) {
      setForkError(err instanceof Error ? err.message : "Failed to fork run.");
    } finally {
      setForking(false);
    }
  };

  const isReplayed = Boolean(step && (step.replayed || step.status === "replayed"));

  return (
    <aside className="cg-panel" style={{ height: "100%" }}>
      <div className="cg-panel-header">
        <div className="cg-col" style={{ gap: 2, minWidth: 0 }}>
          <div className="cg-panel-title" style={{ fontSize: 13.5 }}>
            <History size={15} color="#818cf8" />
            <span
              style={{
                overflow: "hidden",
                textOverflow: "ellipsis",
                whiteSpace: "nowrap",
              }}
            >
              {node.label || node.id}
            </span>
          </div>
          <div className="cg-row" style={{ flexWrap: "wrap", gap: 6 }}>
            <span className="mono cg-muted" style={{ fontSize: 11 }}>
              {node.id}
            </span>
            <span className="cg-badge indigo mono">{node.node_type}</span>
          </div>
        </div>
        <button
          type="button"
          className="cg-btn cg-btn-sm"
          onClick={onClose}
          title="Close checkpoint inspector"
        >
          <X size={14} />
        </button>
      </div>

      <div className="cg-panel-body cg-col" style={{ gap: 14 }}>
        {/* Status & Timing Summary */}
        <div className="cg-card cg-col" style={{ gap: 8, padding: "11px 13px" }}>
          <div className="cg-row-between" style={{ flexWrap: "wrap" }}>
            <span className={`cg-badge ${getStatusBadgeClass(step)} mono`}>
              {isReplayed ? "REPLAYED" : (step?.status ?? "not_executed").toUpperCase()}
            </span>
            <div className="cg-row mono cg-secondary" style={{ fontSize: 11.5 }}>
              <Clock size={12} />
              <span>{step ? formatDuration(step.duration_ms) : "—"}</span>
              {step && <span>· attempt #{step.attempt}</span>}
            </div>
          </div>

          {step && (
            <div
              className="cg-row-between mono cg-muted"
              style={{ fontSize: 10.8, flexWrap: "wrap" }}
            >
              <span>Start: {formatTimestamp(step.started_at)}</span>
              <span>End: {formatTimestamp(step.finished_at)}</span>
            </div>
          )}

          {isReplayed && (
            <div className="cg-alert cyan" style={{ padding: "8px 10px", fontSize: 12 }}>
              <History size={15} style={{ flexShrink: 0, marginTop: 1 }} />
              <span>
                <strong>Memoized Checkpoint (0ms):</strong> Replayed deterministically
                from ancestor state without re-executing this node.
              </span>
            </div>
          )}

          {step?.error_message && (
            <div className="cg-alert rose" style={{ padding: "8px 10px", fontSize: 12 }}>
              <AlertCircle size={15} style={{ flexShrink: 0, marginTop: 1 }} />
              <span className="mono" style={{ wordBreak: "break-word" }}>
                {step.error_message}
              </span>
            </div>
          )}
        </div>

        {/* State Diff */}
        <div className="cg-col" style={{ gap: 6 }}>
          <span className="cg-label" style={{ marginBottom: 0 }}>
            Checkpoint State Diff
          </span>
          <StateDiffView diff={step?.state_diff} />
        </div>

        {/* JSON Snapshot Tabs */}
        <div className="cg-col" style={{ gap: 8 }}>
          <div className="cg-row-between" style={{ flexWrap: "wrap" }}>
            <div className="cg-subtabs">
              {(
                [
                  { id: "input", label: "Input" },
                  { id: "output", label: "Output" },
                  { id: "state_after", label: "State" },
                  { id: "config", label: "Config" },
                ] as const
              ).map((t) => (
                <button
                  key={t.id}
                  type="button"
                  className={`cg-subtab ${snapshotTab === t.id ? "active" : ""}`}
                  onClick={() => setSnapshotTab(t.id)}
                >
                  {t.label}
                </button>
              ))}
            </div>
            <button
              type="button"
              className="cg-btn cg-btn-sm"
              onClick={handleCopyJson}
              title="Copy JSON"
            >
              {copied ? <Check size={12} color="#34d399" /> : <Copy size={12} />}
              {copied ? "Copied" : "Copy"}
            </button>
          </div>
          <pre className="cg-code-block">{safeJsonStringify(activeJsonPayload, 2)}</pre>
        </div>

        {/* Time-Travel Fork Panel */}
        <div
          className="cg-card cg-col"
          style={{
            gap: 9,
            borderColor: "rgba(34, 211, 238, 0.36)",
            background: "linear-gradient(180deg, rgba(16, 32, 48, 0.72), rgba(24, 31, 51, 0.9))",
          }}
        >
          <div className="cg-row-between">
            <div className="cg-row" style={{ gap: 6 }}>
              <GitBranch size={15} color="#22d3ee" />
              <strong style={{ fontSize: 13, color: "#e0f7ff" }}>
                Rewind &amp; Time-Travel Fork
              </strong>
            </div>
            <span className="cg-badge cyan mono">0ms ancestors</span>
          </div>

          <p className="cg-secondary" style={{ margin: 0, fontSize: 11.8 }}>
            Replays all upstream ancestors of{" "}
            <code style={{ color: "#22d3ee" }}>{node.id}</code> from memoized
            checkpoints, injects your JSON state patch, and executes forward as a new
            branch run.
          </p>

          <div>
            <div className="cg-row-between" style={{ marginBottom: 4 }}>
              <label className="cg-label" style={{ marginBottom: 0 }}>
                State Patch (JSON)
              </label>
              <div className="cg-row" style={{ gap: 4 }}>
                <button
                  type="button"
                  className="cg-btn cg-btn-sm"
                  style={{ padding: "2px 7px", fontSize: 10.5 }}
                  onClick={() => setPatchText("{}")}
                >
                  Reset
                </button>
                <button
                  type="button"
                  className="cg-btn cg-btn-sm"
                  style={{ padding: "2px 7px", fontSize: 10.5 }}
                  onClick={() =>
                    setPatchText(JSON.stringify({ simulate_failure: false }, null, 2))
                  }
                >
                  Clear Failure Flag
                </button>
              </div>
            </div>
            <textarea
              className="cg-textarea cg-code-editor"
              rows={4}
              value={patchText}
              onChange={(e) => setPatchText(e.target.value)}
              spellCheck={false}
            />
            {!parsedPatch.ok && (
              <div
                style={{
                  color: "#fb7185",
                  fontSize: 11.5,
                  marginTop: 4,
                  fontFamily: "var(--font-mono)",
                }}
              >
                {parsedPatch.error}
              </div>
            )}
          </div>

          {forkError && (
            <div className="cg-alert rose" style={{ padding: "7px 10px", fontSize: 12 }}>
              <AlertCircle size={14} />
              <span>{forkError}</span>
            </div>
          )}

          <button
            type="button"
            className="cg-btn cg-btn-cyan"
            disabled={forking || !parsedPatch.ok}
            onClick={handleFork}
            style={{ width: "100%" }}
          >
            {forking ? (
              <>
                <Loader2 size={14} className="cg-spinner" />
                Forking &amp; Replaying…
              </>
            ) : (
              <>
                <GitBranch size={14} />
                Fork From This Node ({node.id})
              </>
            )}
          </button>
        </div>
      </div>
    </aside>
  );
};
