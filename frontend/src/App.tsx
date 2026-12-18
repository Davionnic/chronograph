import React, { useCallback, useEffect, useState } from "react";
import {
  Activity,
  AlertTriangle,
  Code2,
  Cpu,
  Layers,
  RefreshCw,
  ShieldCheck,
  Sparkles,
  type LucideIcon,
} from "lucide-react";
import { api } from "./api";
import { MetricsBar } from "./components/MetricsBar";
import type { AppTab, OverviewMetrics, RunDetail, WorkflowDetail } from "./types";
import { ApprovalQueue } from "./views/ApprovalQueue";
import { BlueprintEditor } from "./views/BlueprintEditor";
import { DeadLetterQueue } from "./views/DeadLetterQueue";
import { NodeRegistry } from "./views/NodeRegistry";
import { RunDebugger } from "./views/RunDebugger";
import { WorkflowStudio } from "./views/WorkflowStudio";

const NAV_ITEMS: Array<{
  id: AppTab;
  label: string;
  icon: LucideIcon;
}> = [
  { id: "studio", label: "Workflow Studio", icon: Layers },
  { id: "debugger", label: "Run Debugger", icon: Activity },
  { id: "approvals", label: "Approval Queue", icon: ShieldCheck },
  { id: "dlq", label: "Dead-Letter Queue", icon: AlertTriangle },
  { id: "registry", label: "Node Registry", icon: Cpu },
  { id: "editor", label: "Blueprint Editor", icon: Code2 },
];

export const App: React.FC = () => {
  const [activeTab, setActiveTab] = useState<AppTab>("studio");
  const [metrics, setMetrics] = useState<OverviewMetrics | null>(null);
  const [loadingMetrics, setLoadingMetrics] = useState(true);
  const [metricsError, setMetricsError] = useState<string | null>(null);

  const [activeRunId, setActiveRunId] = useState<string | null>(null);
  const [studioSlug, setStudioSlug] = useState<string | null>(null);
  const [editorInitialYaml, setEditorInitialYaml] = useState<string | null>(null);
  const [workflowRefreshTrigger, setWorkflowRefreshTrigger] = useState(0);

  const refreshMetrics = useCallback(async () => {
    setLoadingMetrics(true);
    try {
      const data = await api.getOverviewMetrics();
      setMetrics(data);
      setMetricsError(null);
    } catch (err) {
      setMetricsError(
        err instanceof Error ? err.message : "Backend API unreachable"
      );
    } finally {
      setLoadingMetrics(false);
    }
  }, []);

  useEffect(() => {
    void refreshMetrics();
  }, [refreshMetrics]);

  const handleRunLaunched = useCallback(
    (run: RunDetail) => {
      setActiveRunId(run.run_id);
      setActiveTab("debugger");
      void refreshMetrics();
    },
    [refreshMetrics]
  );

  const handleOpenRun = useCallback((runId: string) => {
    setActiveRunId(runId);
    setActiveTab("debugger");
  }, []);

  const handleRecoveredRun = useCallback(
    (run: RunDetail) => {
      setActiveRunId(run.run_id);
      setActiveTab("debugger");
      void refreshMetrics();
    },
    [refreshMetrics]
  );

  const handleEditInBlueprint = useCallback((wf: WorkflowDetail) => {
    setEditorInitialYaml(wf.yaml_source);
    setActiveTab("editor");
  }, []);

  const handleWorkflowSaved = useCallback(
    (wf: WorkflowDetail) => {
      setStudioSlug(wf.slug);
      setWorkflowRefreshTrigger((n) => n + 1);
      void refreshMetrics();
    },
    [refreshMetrics]
  );

  const handleOpenInStudio = useCallback((slug: string) => {
    setStudioSlug(slug);
    setWorkflowRefreshTrigger((n) => n + 1);
    setActiveTab("studio");
  }, []);

  const pendingApprovalsCount = metrics?.pending_approvals ?? 0;
  const unresolvedDlqCount = metrics?.unresolved_dlq ?? 0;

  return (
    <div className="cg-shell">
      {/* Top Brand Header */}
      <header className="cg-header">
        <div className="cg-brand">
          <div className="cg-brand-icon" aria-hidden="true">
            <svg width="22" height="22" viewBox="0 0 24 24" fill="none">
              <circle
                cx="6"
                cy="12"
                r="2.7"
                stroke="#818cf8"
                strokeWidth="1.9"
              />
              <circle
                cx="18"
                cy="6"
                r="2.6"
                stroke="#22d3ee"
                strokeWidth="1.9"
              />
              <circle
                cx="18"
                cy="18"
                r="2.6"
                stroke="#10b981"
                strokeWidth="1.9"
              />
              <path
                d="M8.5 10.8L15.4 7.2M8.5 13.2L15.4 16.8"
                stroke="#c7d2fe"
                strokeWidth="1.7"
                strokeLinecap="round"
              />
            </svg>
          </div>
          <div>
            <div className="cg-brand-title">
              ChronoGraph
              <span className="cg-badge indigo mono" style={{ fontSize: 10.2 }}>
                DAG STUDIO
              </span>
            </div>
            <div className="cg-brand-sub">
              Durable Workflow Orchestration &amp; Time-Travel Replay Engine
            </div>
          </div>
        </div>

        <div className="cg-header-meta">
          <span className="cg-badge indigo mono" title="Active LLM execution provider">
            <Sparkles size={11} />
            LLM: {metrics?.llm_provider ?? "connecting…"}
          </span>

          <span
            className={`cg-badge ${metricsError ? "rose" : "emerald"} mono`}
            title={metricsError ?? "Connected to ChronoGraph FastAPI Engine"}
          >
            {metricsError ? "API Offline" : "Engine Online"}
          </span>

          <button
            type="button"
            className="cg-btn cg-btn-sm"
            onClick={() => void refreshMetrics()}
            disabled={loadingMetrics}
          >
            <RefreshCw size={13} className={loadingMetrics ? "cg-spinner" : ""} />
            Sync
          </button>
        </div>
      </header>

      {/* Top Overview KPI & SVG Charts Strip */}
      <MetricsBar
        metrics={metrics}
        loading={loadingMetrics}
        onNavigate={setActiveTab}
      />

      {/* 6-Tab Navigation Rail */}
      <nav className="cg-nav-rail" aria-label="Primary Views">
        {NAV_ITEMS.map((item) => {
          const Icon = item.icon;
          const isActive = activeTab === item.id;
          return (
            <button
              key={item.id}
              type="button"
              className={`cg-nav-tab ${isActive ? "active" : ""}`}
              onClick={() => setActiveTab(item.id)}
            >
              <Icon size={15} />
              <span>{item.label}</span>
              {item.id === "approvals" && pendingApprovalsCount > 0 && (
                <span className="cg-tab-count amber">
                  {pendingApprovalsCount}
                </span>
              )}
              {item.id === "dlq" && unresolvedDlqCount > 0 && (
                <span className="cg-tab-count rose">{unresolvedDlqCount}</span>
              )}
            </button>
          );
        })}
      </nav>

      {/* Main Content Area */}
      <main className="cg-main">
        {metricsError && (
          <div className="cg-alert rose">
            <AlertTriangle size={16} style={{ flexShrink: 0 }} />
            <span>
              Unable to reach ChronoGraph backend API (<code>{metricsError}</code>
              ). Ensure the FastAPI server is running on{" "}
              <code>127.0.0.1:8000</code>.
            </span>
          </div>
        )}

        {activeTab === "studio" && (
          <WorkflowStudio
            initialSlug={studioSlug}
            refreshTrigger={workflowRefreshTrigger}
            onRunLaunched={handleRunLaunched}
            onEditInBlueprint={handleEditInBlueprint}
          />
        )}

        {activeTab === "debugger" && (
          <RunDebugger
            activeRunId={activeRunId}
            onSelectRunId={setActiveRunId}
            onMetricsChanged={() => void refreshMetrics()}
          />
        )}

        {activeTab === "approvals" && (
          <ApprovalQueue
            onOpenRun={handleOpenRun}
            onMetricsChanged={() => void refreshMetrics()}
          />
        )}

        {activeTab === "dlq" && (
          <DeadLetterQueue
            onOpenRun={handleOpenRun}
            onRecoveredRun={handleRecoveredRun}
            onMetricsChanged={() => void refreshMetrics()}
          />
        )}

        {activeTab === "registry" && <NodeRegistry />}

        {activeTab === "editor" && (
          <BlueprintEditor
            initialYaml={editorInitialYaml}
            onWorkflowSaved={handleWorkflowSaved}
            onOpenInStudio={handleOpenInStudio}
          />
        )}
      </main>
    </div>
  );
};

export default App;
