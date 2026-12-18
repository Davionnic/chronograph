import React from "react";
import {
  Activity,
  AlertTriangle,
  Clock,
  FastForward,
  GitBranch,
  Layers,
  ShieldAlert,
} from "lucide-react";
import { formatDuration } from "../api";
import type { AppTab, OverviewMetrics } from "../types";

interface MetricsBarProps {
  metrics: OverviewMetrics | null;
  loading: boolean;
  onNavigate: (tab: AppTab) => void;
}

const STATUS_SEGMENTS: Array<{ key: string; label: string; color: string }> = [
  { key: "succeeded", label: "Succeeded", color: "#10b981" },
  { key: "waiting_approval", label: "Waiting Approval", color: "#f59e0b" },
  { key: "running", label: "Running", color: "#6366f1" },
  { key: "failed", label: "Failed", color: "#f43f5e" },
  { key: "pending", label: "Pending", color: "#64748b" },
  { key: "cancelled", label: "Cancelled", color: "#475569" },
];

export const MetricsBar: React.FC<MetricsBarProps> = ({
  metrics,
  loading,
  onNavigate,
}) => {
  const statusTotal = metrics
    ? Object.values(metrics.status_breakdown ?? {}).reduce((sum, n) => sum + n, 0)
    : 0;

  const statusBars = React.useMemo(() => {
    if (!metrics || statusTotal <= 0) return [];
    let cursor = 0;
    return STATUS_SEGMENTS.map((seg) => {
      const count = metrics.status_breakdown?.[seg.key] ?? 0;
      const pct = (count / statusTotal) * 100;
      const x = cursor;
      cursor += pct;
      return { ...seg, count, pct, x };
    }).filter((s) => s.count > 0);
  }, [metrics, statusTotal]);

  const topWorkflows = (metrics?.workflow_run_counts ?? []).slice(0, 4);
  const maxWfTotal = Math.max(
    1,
    ...topWorkflows.map((w) => w.total)
  );

  return (
    <section className="cg-metrics-strip" aria-label="Platform Overview Analytics">
      <div className="cg-kpi-grid">
        <div
          className="cg-kpi-card clickable"
          onClick={() => onNavigate("studio")}
          role="button"
          tabIndex={0}
          onKeyDown={(e) => e.key === "Enter" && onNavigate("studio")}
        >
          <div className="cg-kpi-label">
            <span>Workflows</span>
            <Layers size={13} color="#818cf8" />
          </div>
          <div className="cg-kpi-value">
            {loading && !metrics ? "—" : (metrics?.total_workflows ?? 0)}
          </div>
          <div className="cg-kpi-sub">Active DAG blueprints</div>
        </div>

        <div
          className="cg-kpi-card clickable"
          onClick={() => onNavigate("debugger")}
          role="button"
          tabIndex={0}
          onKeyDown={(e) => e.key === "Enter" && onNavigate("debugger")}
        >
          <div className="cg-kpi-label">
            <span>Durable Runs</span>
            <Activity size={13} color="#10b981" />
          </div>
          <div className="cg-kpi-value">
            {loading && !metrics ? "—" : (metrics?.total_runs ?? 0)}
          </div>
          <div className="cg-kpi-sub">
            {metrics
              ? `${metrics.succeeded_runs} ok · ${metrics.forked_runs} forked`
              : "Loading telemetry…"}
          </div>
        </div>

        <div className="cg-kpi-card">
          <div className="cg-kpi-label">
            <span>Replay Savings</span>
            <FastForward size={13} color="#22d3ee" />
          </div>
          <div className="cg-kpi-value" style={{ color: "#22d3ee" }}>
            {loading && !metrics
              ? "—"
              : `${(metrics?.replay_savings_pct ?? 0).toFixed(1)}%`}
          </div>
          <div className="cg-kpi-sub mono">
            {metrics
              ? `${metrics.total_steps_replayed} replayed · ${metrics.total_steps_executed} exec`
              : "Memoized steps"}
          </div>
        </div>

        <div className="cg-kpi-card">
          <div className="cg-kpi-label">
            <span>Avg Latency</span>
            <Clock size={13} color="#9fb0d0" />
          </div>
          <div className="cg-kpi-value">
            {loading && !metrics
              ? "—"
              : formatDuration(metrics?.avg_run_duration_ms)}
          </div>
          <div className="cg-kpi-sub">
            Provider:{" "}
            <span className="mono" style={{ color: "#c7d2fe" }}>
              {metrics?.llm_provider ?? "—"}
            </span>
          </div>
        </div>

        <div
          className="cg-kpi-card clickable"
          style={
            metrics && metrics.pending_approvals > 0
              ? { borderColor: "rgba(245, 158, 11, 0.55)" }
              : undefined
          }
          onClick={() => onNavigate("approvals")}
          role="button"
          tabIndex={0}
          onKeyDown={(e) => e.key === "Enter" && onNavigate("approvals")}
        >
          <div className="cg-kpi-label">
            <span>Pending Approvals</span>
            <ShieldAlert
              size={13}
              color={metrics && metrics.pending_approvals > 0 ? "#f59e0b" : "#6c7d9e"}
            />
          </div>
          <div
            className="cg-kpi-value"
            style={{
              color:
                metrics && metrics.pending_approvals > 0 ? "#fbbf24" : undefined,
            }}
          >
            {loading && !metrics ? "—" : (metrics?.pending_approvals ?? 0)}
          </div>
          <div className="cg-kpi-sub">
            {metrics && metrics.waiting_approval_runs > 0
              ? `${metrics.waiting_approval_runs} paused run(s)`
              : "HITL queue clear"}
          </div>
        </div>

        <div
          className="cg-kpi-card clickable"
          style={
            metrics && metrics.unresolved_dlq > 0
              ? { borderColor: "rgba(244, 63, 94, 0.55)" }
              : undefined
          }
          onClick={() => onNavigate("dlq")}
          role="button"
          tabIndex={0}
          onKeyDown={(e) => e.key === "Enter" && onNavigate("dlq")}
        >
          <div className="cg-kpi-label">
            <span>Unresolved DLQ</span>
            <AlertTriangle
              size={13}
              color={metrics && metrics.unresolved_dlq > 0 ? "#f43f5e" : "#6c7d9e"}
            />
          </div>
          <div
            className="cg-kpi-value"
            style={{
              color:
                metrics && metrics.unresolved_dlq > 0 ? "#fb7185" : undefined,
            }}
          >
            {loading && !metrics ? "—" : (metrics?.unresolved_dlq ?? 0)}
          </div>
          <div className="cg-kpi-sub">
            {metrics && metrics.unresolved_dlq > 0
              ? "Ready for fork replay"
              : "Zero dead-letter faults"}
          </div>
        </div>
      </div>

      {/* Custom Responsive SVG Analytics Strip */}
      <div className="cg-charts-row">
        <div className="cg-chart-card">
          <div className="cg-chart-header">
            <strong style={{ color: "#dbe6ff", fontSize: 12 }}>
              Run Status Breakdown
            </strong>
            <div className="cg-chart-legend">
              {statusBars.length > 0 ? (
                statusBars.map((seg) => (
                  <span key={seg.key} className="mono">
                    <i
                      className="cg-legend-dot"
                      style={{ background: seg.color }}
                    />
                    {seg.label}: {seg.count}
                  </span>
                ))
              ) : (
                <span className="mono">No runs recorded yet</span>
              )}
            </div>
          </div>
          <svg
            viewBox="0 0 600 18"
            width="100%"
            height="18"
            preserveAspectRatio="none"
            role="img"
            aria-label="Run status stacked bar chart"
          >
            <rect x="0" y="2" width="600" height="14" rx="7" fill="#0e1322" />
            {statusBars.map((seg) => (
              <rect
                key={seg.key}
                x={(seg.x / 100) * 600}
                y="2"
                width={Math.max(4, (seg.pct / 100) * 600)}
                height="14"
                rx="3"
                fill={seg.color}
              >
                <title>{`${seg.label}: ${seg.count} (${seg.pct.toFixed(1)}%)`}</title>
              </rect>
            ))}
          </svg>
        </div>

        <div className="cg-chart-card">
          <div className="cg-chart-header">
            <strong
              className="cg-row"
              style={{ color: "#dbe6ff", fontSize: 12, gap: 5 }}
            >
              <GitBranch size={13} color="#22d3ee" />
              Workflow Executions &amp; Time-Travel Forks
            </strong>
            <div className="cg-chart-legend">
              <span>
                <i className="cg-legend-dot" style={{ background: "#10b981" }} />
                OK
              </span>
              <span>
                <i className="cg-legend-dot" style={{ background: "#f43f5e" }} />
                Failed
              </span>
              <span>
                <i className="cg-legend-dot" style={{ background: "#22d3ee" }} />
                Forked
              </span>
            </div>
          </div>

          {topWorkflows.length === 0 ? (
            <div className="cg-muted mono" style={{ fontSize: 11.5 }}>
              Launch a workflow run to populate per-workflow telemetry.
            </div>
          ) : (
            <svg
              viewBox={`0 0 460 ${topWorkflows.length * 22 + 4}`}
              width="100%"
              height={topWorkflows.length * 22 + 4}
              role="img"
              aria-label="Workflow execution counts chart"
            >
              {topWorkflows.map((wf, idx) => {
                const y = idx * 22 + 4;
                const barStart = 152;
                const barMaxW = 248;
                const totalW = (wf.total / maxWfTotal) * barMaxW;
                const okW = (wf.succeeded / maxWfTotal) * barMaxW;
                const failW = (wf.failed / maxWfTotal) * barMaxW;
                const otherW = Math.max(0, totalW - okW - failW);

                return (
                  <g key={wf.workflow_slug} transform={`translate(0, ${y})`}>
                    <text
                      x="0"
                      y="11"
                      fill="#9fb0d0"
                      fontSize="10.5"
                      fontFamily="JetBrains Mono, monospace"
                    >
                      {wf.workflow_slug.length > 21
                        ? `${wf.workflow_slug.slice(0, 20)}…`
                        : wf.workflow_slug}
                    </text>
                    <rect
                      x={barStart}
                      y="2"
                      width={barMaxW}
                      height="11"
                      rx="5.5"
                      fill="#0e1322"
                    />
                    {okW > 0 && (
                      <rect
                        x={barStart}
                        y="2"
                        width={okW}
                        height="11"
                        rx="3"
                        fill="#10b981"
                      >
                        <title>{`${wf.workflow_slug}: ${wf.succeeded} succeeded`}</title>
                      </rect>
                    )}
                    {failW > 0 && (
                      <rect
                        x={barStart + okW}
                        y="2"
                        width={failW}
                        height="11"
                        rx="2"
                        fill="#f43f5e"
                      >
                        <title>{`${wf.workflow_slug}: ${wf.failed} failed`}</title>
                      </rect>
                    )}
                    {otherW > 0 && (
                      <rect
                        x={barStart + okW + failW}
                        y="2"
                        width={otherW}
                        height="11"
                        rx="2"
                        fill="#f59e0b"
                      >
                        <title>{`${wf.workflow_slug}: ${wf.total - wf.succeeded - wf.failed} in-progress/waiting`}</title>
                      </rect>
                    )}
                    <text
                      x={barStart + barMaxW + 8}
                      y="11"
                      fill="#dbe6ff"
                      fontSize="10.2"
                      fontFamily="JetBrains Mono, monospace"
                    >
                      {wf.total}
                      {wf.forked > 0 ? ` (${wf.forked}⚡)` : ""}
                    </text>
                  </g>
                );
              })}
            </svg>
          )}
        </div>
      </div>
    </section>
  );
};
