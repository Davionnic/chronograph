import React, { useEffect, useState } from "react";
import {
  AlertCircle,
  AlertTriangle,
  CheckCircle2,
  Code2,
  ExternalLink,
  FileCode2,
  Loader2,
  Rocket,
  ShieldAlert,
  Sparkles,
} from "lucide-react";
import { api } from "../api";
import { DagCanvas } from "../components/DagCanvas";
import type {
  ValidateWorkflowResponse,
  WorkflowDetail,
  WorkflowSummary,
} from "../types";

interface BlueprintEditorProps {
  initialYaml?: string | null;
  onWorkflowSaved: (workflow: WorkflowDetail) => void;
  onOpenInStudio: (slug: string) => void;
}

const STARTER_PIPELINE_YAML = `slug: incident-triage-blueprint
name: Incident Triage Blueprint
description: Classifies incoming alerts, branches on severity, and aggregates a final response brief.
default_input:
  service: payments-api
  error_rate_pct: 6.4
  region: us-east-1
nodes:
  - id: normalize_alert
    node_type: transform
    label: Normalize Telemetry
    config:
      expressions:
        severity_score: "round(min(100, state['error_rate_pct'] * 12), 1)"
        is_critical: "state['error_rate_pct'] >= 5.0"

  - id: severity_router
    node_type: router_branch
    label: Severity Router

  - id: runbook_agent
    node_type: llm_agent
    label: Mitigation Advisor
    config:
      role: sre_commander
      prompt: "Draft rollback and mitigation plan for {service} in {region} (error rate {error_rate_pct}%)."

  - id: pager_gate
    node_type: human_gate
    label: On-Call Approval
    config:
      prompt: "Approve automated rollback for {service} (severity={severity_score})?"

  - id: routine_log
    node_type: http_tool
    label: Record Ticket
    config:
      tool_name: ticket_tracker
      simulated_latency_ms: 20

  - id: incident_summary
    node_type: aggregator
    label: Consolidate Brief
    config:
      metric_key: severity_score

edges:
  - source: normalize_alert
    target: severity_router
  - source: severity_router
    target: runbook_agent
    condition: "state['is_critical'] == True"
    label: "critical"
  - source: severity_router
    target: routine_log
    condition: "state['is_critical'] == False"
    label: "standard"
  - source: runbook_agent
    target: pager_gate
  - source: pager_gate
    target: incident_summary
  - source: routine_log
    target: incident_summary
`;

const CYCLE_DEMO_YAML = `slug: cyclic-dag-demo
name: Deliberate Cycle Detection Demo
description: Demonstrates Kahn's topological sort catching a circular dependency before deployment.
default_input:
  request_id: demo-cycle-001
nodes:
  - id: ingest_request
    node_type: transform
    label: Ingest Request
    config:
      set:
        stage: intake
  - id: enrich_context
    node_type: http_tool
    label: Enrich Context
    config:
      tool_name: enrichment_service
  - id: verify_policy
    node_type: llm_agent
    label: Verify Policy
    config:
      role: policy_checker
      prompt: "Validate request {request_id}"
edges:
  - source: ingest_request
    target: enrich_context
  - source: enrich_context
    target: verify_policy
  - source: verify_policy
    target: ingest_request
    label: "illegal back-edge (cycle!)"
`;

export const BlueprintEditor: React.FC<BlueprintEditorProps> = ({
  initialYaml,
  onWorkflowSaved,
  onOpenInStudio,
}) => {
  const [yamlSource, setYamlSource] = useState<string>(
    initialYaml || STARTER_PIPELINE_YAML
  );
  const [slugOverride, setSlugOverride] = useState("");
  const [nameOverride, setNameOverride] = useState("");
  const [existingWorkflows, setExistingWorkflows] = useState<WorkflowSummary[]>(
    []
  );
  const [loadingTemplateSlug, setLoadingTemplateSlug] = useState("");

  const [validating, setValidating] = useState(false);
  const [validation, setValidation] = useState<ValidateWorkflowResponse | null>(
    null
  );
  const [validateRequestError, setValidateRequestError] = useState<
    string | null
  >(null);

  const [deploying, setDeploying] = useState(false);
  const [deployError, setDeployError] = useState<string | null>(null);
  const [deployedWorkflow, setDeployedWorkflow] =
    useState<WorkflowDetail | null>(null);

  useEffect(() => {
    if (initialYaml) {
      setYamlSource(initialYaml);
      setValidation(null);
      setDeployedWorkflow(null);
      setDeployError(null);
    }
  }, [initialYaml]);

  useEffect(() => {
    api
      .listWorkflows()
      .then((list) => setExistingWorkflows(list))
      .catch(() => {
        // Non-blocking for editor
      });
  }, []);

  const handleLoadExisting = async (slug: string) => {
    setLoadingTemplateSlug(slug);
    if (!slug) return;
    try {
      const wf = await api.getWorkflow(slug);
      setYamlSource(wf.yaml_source || STARTER_PIPELINE_YAML);
      setSlugOverride("");
      setNameOverride("");
      setValidation(null);
      setDeployedWorkflow(null);
      setDeployError(null);
      setValidateRequestError(null);
    } catch (err) {
      setValidateRequestError(
        err instanceof Error ? err.message : "Failed to load workflow YAML."
      );
    } finally {
      setLoadingTemplateSlug("");
    }
  };

  const handleValidate = async (sourceOverride?: string) => {
    const targetYaml = sourceOverride ?? yamlSource;
    setValidating(true);
    setValidateRequestError(null);
    setDeployError(null);
    try {
      const result = await api.validateWorkflow({ yaml_source: targetYaml });
      setValidation(result);
    } catch (err) {
      setValidation(null);
      setValidateRequestError(
        err instanceof Error ? err.message : "Validation request failed."
      );
    } finally {
      setValidating(false);
    }
  };

  const handleDeploy = async () => {
    setDeploying(true);
    setDeployError(null);
    setDeployedWorkflow(null);
    try {
      const saved = await api.createWorkflow({
        yaml_source: yamlSource,
        slug: slugOverride.trim() || undefined,
        name: nameOverride.trim() || undefined,
      });
      setDeployedWorkflow(saved);
      onWorkflowSaved(saved);
      // Also populate live layout preview cleanly
      const refreshedList = await api.listWorkflows().catch(() => existingWorkflows);
      setExistingWorkflows(refreshedList);
    } catch (err) {
      setDeployError(
        err instanceof Error ? err.message : "Failed to save & deploy workflow."
      );
    } finally {
      setDeploying(false);
    }
  };

  const handleInjectCycleDemo = () => {
    setYamlSource(CYCLE_DEMO_YAML);
    setSlugOverride("");
    setNameOverride("");
    setDeployedWorkflow(null);
    setDeployError(null);
    void handleValidate(CYCLE_DEMO_YAML);
  };

  const handleLoadStarter = () => {
    setYamlSource(STARTER_PIPELINE_YAML);
    setSlugOverride("");
    setNameOverride("");
    setDeployedWorkflow(null);
    setDeployError(null);
    void handleValidate(STARTER_PIPELINE_YAML);
  };

  const lineCount = yamlSource.split("\n").length;

  return (
    <div className="cg-editor-layout">
      {/* Left YAML Blueprint Editor */}
      <section className="cg-panel">
        <div className="cg-panel-header">
          <div className="cg-panel-title">
            <Code2 size={16} color="#818cf8" />
            YAML Blueprint Editor
            <span className="cg-badge slate mono">{lineCount} lines</span>
          </div>

          <div className="cg-row" style={{ flexWrap: "wrap" }}>
            <select
              className="cg-select"
              style={{ width: 175, padding: "5px 9px", fontSize: 12 }}
              value={loadingTemplateSlug}
              onChange={(e) => void handleLoadExisting(e.target.value)}
              aria-label="Load existing workflow YAML"
            >
              <option value="">Load existing…</option>
              {existingWorkflows.map((wf) => (
                <option key={wf.slug} value={wf.slug}>
                  {wf.slug} (v{wf.version})
                </option>
              ))}
            </select>

            <button
              type="button"
              className="cg-btn cg-btn-sm"
              onClick={handleLoadStarter}
            >
              <FileCode2 size={13} />
              Starter DAG
            </button>

            <button
              type="button"
              className="cg-btn cg-btn-sm cg-btn-amber"
              onClick={handleInjectCycleDemo}
              title="Loads a cyclic graph and validates it to demonstrate live DAGCycleError detection"
            >
              <AlertTriangle size={13} />
              Inject Cycle Demo
            </button>
          </div>
        </div>

        <div className="cg-panel-body cg-col" style={{ gap: 12 }}>
          <div
            style={{
              display: "grid",
              gridTemplateColumns: "1fr 1fr",
              gap: 10,
            }}
          >
            <div>
              <label className="cg-label">Optional Slug Override</label>
              <input
                className="cg-input mono"
                placeholder="uses YAML slug if blank"
                value={slugOverride}
                onChange={(e) => setSlugOverride(e.target.value)}
              />
            </div>
            <div>
              <label className="cg-label">Optional Display Name</label>
              <input
                className="cg-input"
                placeholder="uses YAML name if blank"
                value={nameOverride}
                onChange={(e) => setNameOverride(e.target.value)}
              />
            </div>
          </div>

          <textarea
            className="cg-textarea cg-code-editor"
            rows={21}
            value={yamlSource}
            onChange={(e) => setYamlSource(e.target.value)}
            spellCheck={false}
            style={{ minHeight: 380, flex: 1 }}
          />

          <div className="cg-row-between" style={{ flexWrap: "wrap" }}>
            <button
              type="button"
              className="cg-btn cg-btn-cyan"
              disabled={validating || !yamlSource.trim()}
              onClick={() => void handleValidate()}
            >
              {validating ? (
                <>
                  <Loader2 size={14} className="cg-spinner" />
                  Validating Topology…
                </>
              ) : (
                <>
                  <Sparkles size={14} />
                  Validate DAG
                </>
              )}
            </button>

            <button
              type="button"
              className="cg-btn cg-btn-primary"
              disabled={deploying || !yamlSource.trim()}
              onClick={() => void handleDeploy()}
            >
              {deploying ? (
                <>
                  <Loader2 size={14} className="cg-spinner" />
                  Saving &amp; Deploying…
                </>
              ) : (
                <>
                  <Rocket size={14} />
                  Save &amp; Deploy Blueprint
                </>
              )}
            </button>
          </div>
        </div>
      </section>

      {/* Right Live Compiler Diagnostics & SVG Preview */}
      <section className="cg-panel">
        <div className="cg-panel-header">
          <div className="cg-panel-title">
            <Sparkles size={16} color="#22d3ee" />
            Compiler Diagnostics &amp; Live SVG Preview
          </div>
          {validation && (
            <span
              className={`cg-badge ${validation.valid ? "emerald" : "rose"} mono`}
            >
              {validation.valid ? "VALID DAG" : "VALIDATION FAILED"}
            </span>
          )}
        </div>

        <div className="cg-panel-body cg-col" style={{ gap: 14 }}>
          {deployedWorkflow && (
            <div className="cg-alert emerald cg-row-between" style={{ flexWrap: "wrap" }}>
              <div className="cg-row">
                <CheckCircle2 size={16} />
                <span>
                  Deployed{" "}
                  <strong className="mono">{deployedWorkflow.slug}</strong>{" "}
                  (v{deployedWorkflow.version}) successfully!
                </span>
              </div>
              <button
                type="button"
                className="cg-btn cg-btn-sm cg-btn-emerald"
                onClick={() => onOpenInStudio(deployedWorkflow.slug)}
              >
                <ExternalLink size={12} />
                Open in Workflow Studio
              </button>
            </div>
          )}

          {deployError && (
            <div className="cg-alert rose">
              <AlertCircle size={16} style={{ flexShrink: 0, marginTop: 1 }} />
              <div className="cg-col" style={{ gap: 2 }}>
                <strong>Deployment Rejected</strong>
                <span className="mono" style={{ fontSize: 12 }}>
                  {deployError}
                </span>
              </div>
            </div>
          )}

          {validateRequestError && (
            <div className="cg-alert rose">
              <AlertCircle size={16} style={{ flexShrink: 0 }} />
              <span className="mono">{validateRequestError}</span>
            </div>
          )}

          {!validation && !deployedWorkflow && !validateRequestError && (
            <div className="cg-empty" style={{ minHeight: 380 }}>
              <FileCode2 size={28} color="#6366f1" />
              <strong style={{ color: "#dbe6ff" }}>
                Ready to Compile Blueprint
              </strong>
              <span style={{ maxWidth: 400 }}>
                Click <strong>Validate DAG</strong> to run Kahn&apos;s
                topological cycle detection and preview the deterministic layered
                SVG layout — or click <strong>Inject Cycle Demo</strong> to test
                error diagnostics.
              </span>
            </div>
          )}

          {validation && !validation.valid && (
            <div className="cg-col" style={{ gap: 10 }}>
              <div className="cg-alert rose cg-col" style={{ gap: 8 }}>
                <div className="cg-row">
                  <ShieldAlert size={17} color="#fb7185" />
                  <strong style={{ fontSize: 14 }}>
                    DAG Compilation Failed ({validation.errors.length} error
                    {validation.errors.length === 1 ? "" : "s"})
                  </strong>
                </div>
                {validation.errors.map((errText, idx) => {
                  const isCycle = errText.toLowerCase().includes("cycle");
                  return (
                    <div
                      key={idx}
                      style={{
                        width: "100%",
                        padding: "9px 11px",
                        borderRadius: 6,
                        background: "rgba(11, 14, 23, 0.52)",
                        border: "1px solid rgba(244, 63, 94, 0.45)",
                      }}
                    >
                      <div className="cg-row" style={{ marginBottom: 4 }}>
                        <span className="cg-badge rose mono">
                          {isCycle ? "DAGCycleError" : "DAGValidationError"}
                        </span>
                      </div>
                      <div
                        className="mono"
                        style={{ fontSize: 12.2, color: "#fecdd3" }}
                      >
                        {errText}
                      </div>
                    </div>
                  );
                })}
              </div>
            </div>
          )}

          {validation && validation.valid && (
            <div className="cg-col" style={{ gap: 12 }}>
              <div className="cg-alert emerald">
                <CheckCircle2 size={16} style={{ flexShrink: 0 }} />
                <span>
                  <strong>Acyclic Topology Verified:</strong>{" "}
                  {validation.node_count} nodes · {validation.edge_count} edges ·{" "}
                  {validation.layers.length} topological execution layers.
                </span>
              </div>

              {/* Execution Layers Breakdown */}
              <div className="cg-card cg-col" style={{ gap: 8 }}>
                <span className="cg-label" style={{ marginBottom: 0 }}>
                  Topological Execution Layers (Parallel Fan-Out Schedule)
                </span>
                <div className="cg-col" style={{ gap: 6 }}>
                  {validation.layers.map((layerNodes, idx) => (
                    <div
                      key={idx}
                      className="cg-row"
                      style={{ flexWrap: "wrap", gap: 6 }}
                    >
                      <span className="cg-badge indigo mono">Layer {idx}</span>
                      {layerNodes.map((nid) => (
                        <span key={nid} className="cg-badge slate mono">
                          {nid}
                        </span>
                      ))}
                    </div>
                  ))}
                </div>
              </div>

              {/* Instant Live SVG Layout Preview */}
              <DagCanvas
                layout={validation.layout}
                title="Validated DAG Layout Preview"
                minHeight={310}
              />
            </div>
          )}

          {!validation && deployedWorkflow && (
            <DagCanvas
              layout={deployedWorkflow.layout}
              title={`Deployed Blueprint · ${deployedWorkflow.slug}`}
              minHeight={310}
            />
          )}
        </div>
      </section>
    </div>
  );
};
