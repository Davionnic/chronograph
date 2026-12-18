import React, { useEffect, useMemo, useState } from "react";
import {
  AlertCircle,
  Code2,
  Layers,
  Loader2,
  Play,
  RefreshCw,
  RotateCcw,
  Search,
  Sparkles,
} from "lucide-react";
import { api, formatDateTime, safeJsonStringify } from "../api";
import { DagCanvas } from "../components/DagCanvas";
import type { RunDetail, WorkflowDetail, WorkflowSummary } from "../types";

interface WorkflowStudioProps {
  initialSlug?: string | null;
  refreshTrigger: number;
  onRunLaunched: (run: RunDetail) => void;
  onEditInBlueprint: (workflow: WorkflowDetail) => void;
}

export const WorkflowStudio: React.FC<WorkflowStudioProps> = ({
  initialSlug,
  refreshTrigger,
  onRunLaunched,
  onEditInBlueprint,
}) => {
  const [workflows, setWorkflows] = useState<WorkflowSummary[]>([]);
  const [loadingList, setLoadingList] = useState(true);
  const [listError, setListError] = useState<string | null>(null);
  const [search, setSearch] = useState("");

  const [selectedSlug, setSelectedSlug] = useState<string | null>(
    initialSlug ?? null
  );
  const [detail, setDetail] = useState<WorkflowDetail | null>(null);
  const [loadingDetail, setLoadingDetail] = useState(false);
  const [detailError, setDetailError] = useState<string | null>(null);

  const [selectedNodeId, setSelectedNodeId] = useState<string | null>(null);
  const [inputText, setInputText] = useState<string>("{}");
  const [launching, setLaunching] = useState(false);
  const [launchError, setLaunchError] = useState<string | null>(null);

  const fetchWorkflows = async () => {
    setLoadingList(true);
    setListError(null);
    try {
      const list = await api.listWorkflows();
      setWorkflows(list);
      setSelectedSlug((prev) => {
        if (initialSlug && list.some((w) => w.slug === initialSlug)) {
          return initialSlug;
        }
        if (prev && list.some((w) => w.slug === prev)) return prev;
        return list[0]?.slug ?? null;
      });
    } catch (err) {
      setListError(
        err instanceof Error ? err.message : "Failed to load workflows."
      );
    } finally {
      setLoadingList(false);
    }
  };

  useEffect(() => {
    void fetchWorkflows();
  }, [refreshTrigger]);

  useEffect(() => {
    if (initialSlug) {
      setSelectedSlug(initialSlug);
    }
  }, [initialSlug]);

  useEffect(() => {
    if (!selectedSlug) {
      setDetail(null);
      return;
    }
    let cancelled = false;
    setLoadingDetail(true);
    setDetailError(null);
    setLaunchError(null);
    setSelectedNodeId(null);

    api
      .getWorkflow(selectedSlug)
      .then((wf) => {
        if (cancelled) return;
        setDetail(wf);
        setInputText(safeJsonStringify(wf.default_input ?? {}, 2));
      })
      .catch((err) => {
        if (cancelled) return;
        setDetail(null);
        setDetailError(
          err instanceof Error ? err.message : "Failed to load workflow detail."
        );
      })
      .finally(() => {
        if (!cancelled) setLoadingDetail(false);
      });

    return () => {
      cancelled = true;
    };
  }, [selectedSlug, refreshTrigger]);

  const filteredWorkflows = useMemo(() => {
    const q = search.trim().toLowerCase();
    if (!q) return workflows;
    return workflows.filter(
      (w) =>
        w.name.toLowerCase().includes(q) ||
        w.slug.toLowerCase().includes(q) ||
        w.description.toLowerCase().includes(q)
    );
  }, [workflows, search]);

  const parsedInput = useMemo(() => {
    const trimmed = inputText.trim();
    if (!trimmed) {
      return { ok: true as const, value: {} as Record<string, unknown> };
    }
    try {
      const parsed: unknown = JSON.parse(trimmed);
      if (parsed === null || typeof parsed !== "object" || Array.isArray(parsed)) {
        return {
          ok: false as const,
          error: "Run input payload must be a JSON object.",
        };
      }
      return { ok: true as const, value: parsed as Record<string, unknown> };
    } catch (err) {
      return {
        ok: false as const,
        error: err instanceof Error ? err.message : "Invalid JSON syntax.",
      };
    }
  }, [inputText]);

  const selectedLayoutNode = useMemo(() => {
    if (!detail || !selectedNodeId) return null;
    return detail.layout.nodes.find((n) => n.id === selectedNodeId) ?? null;
  }, [detail, selectedNodeId]);

  const handleLaunchRun = async () => {
    if (!detail || !parsedInput.ok) return;
    setLaunching(true);
    setLaunchError(null);
    try {
      const run = await api.createRun({
        workflow_slug: detail.slug,
        input_data: parsedInput.value,
      });
      onRunLaunched(run);
    } catch (err) {
      setLaunchError(
        err instanceof Error ? err.message : "Failed to launch workflow run."
      );
    } finally {
      setLaunching(false);
    }
  };

  return (
    <div className="cg-studio-layout">
      {/* Left Workflow Catalog */}
      <section className="cg-panel">
        <div className="cg-panel-header">
          <div className="cg-panel-title">
            <Layers size={15} color="#818cf8" />
            Workflow Blueprints
          </div>
          <button
            type="button"
            className="cg-btn cg-btn-sm"
            onClick={() => void fetchWorkflows()}
            disabled={loadingList}
            title="Refresh workflows"
          >
            <RefreshCw size={13} className={loadingList ? "cg-spinner" : ""} />
          </button>
        </div>

        <div className="cg-panel-body cg-col" style={{ gap: 10 }}>
          <div style={{ position: "relative" }}>
            <Search
              size={14}
              color="#6c7d9e"
              style={{ position: "absolute", left: 10, top: 10 }}
            />
            <input
              type="text"
              className="cg-input"
              style={{ paddingLeft: 32 }}
              placeholder="Filter blueprints…"
              value={search}
              onChange={(e) => setSearch(e.target.value)}
            />
          </div>

          {listError && (
            <div className="cg-alert rose">
              <AlertCircle size={15} style={{ flexShrink: 0 }} />
              <span>{listError}</span>
            </div>
          )}

          {loadingList && workflows.length === 0 ? (
            <div className="cg-empty">
              <Loader2 size={20} className="cg-spinner" color="#818cf8" />
              <span>Loading workflow blueprints…</span>
            </div>
          ) : filteredWorkflows.length === 0 ? (
            <div className="cg-empty">
              <span>No matching workflows found.</span>
            </div>
          ) : (
            <div className="cg-list">
              {filteredWorkflows.map((wf) => (
                <button
                  key={wf.slug}
                  type="button"
                  className={`cg-list-item ${selectedSlug === wf.slug ? "active" : ""}`}
                  onClick={() => setSelectedSlug(wf.slug)}
                >
                  <div className="cg-row-between">
                    <strong style={{ fontSize: 13 }}>{wf.name}</strong>
                    <span className="cg-badge indigo mono">v{wf.version}</span>
                  </div>
                  <div className="mono cg-muted" style={{ fontSize: 11 }}>
                    {wf.slug}
                  </div>
                  {wf.description && (
                    <div
                      className="cg-secondary"
                      style={{
                        fontSize: 11.8,
                        display: "-webkit-box",
                        WebkitLineClamp: 2,
                        WebkitBoxOrient: "vertical",
                        overflow: "hidden",
                      }}
                    >
                      {wf.description}
                    </div>
                  )}
                  <div className="cg-row" style={{ flexWrap: "wrap", gap: 6 }}>
                    <span className="cg-badge slate mono">
                      {wf.node_count} nodes
                    </span>
                    <span className="cg-badge slate mono">
                      {wf.edge_count} edges
                    </span>
                    <span className="cg-badge slate mono">
                      {wf.layer_count} layers
                    </span>
                  </div>
                </button>
              ))}
            </div>
          )}
        </div>
      </section>

      {/* Right Topology + Launch Workbench */}
      <section className="cg-panel">
        {loadingDetail && !detail ? (
          <div className="cg-empty" style={{ minHeight: 420 }}>
            <Loader2 size={22} className="cg-spinner" color="#818cf8" />
            <span>Compiling DAG layout preview…</span>
          </div>
        ) : detailError ? (
          <div className="cg-panel-body">
            <div className="cg-alert rose">
              <AlertCircle size={16} />
              <span>{detailError}</span>
            </div>
          </div>
        ) : !detail ? (
          <div className="cg-empty" style={{ minHeight: 420 }}>
            <Sparkles size={22} color="#6366f1" />
            <span>Select a workflow blueprint to inspect and launch a durable run.</span>
          </div>
        ) : (
          <>
            <div className="cg-panel-header">
              <div className="cg-col" style={{ gap: 3 }}>
                <div className="cg-row" style={{ flexWrap: "wrap" }}>
                  <span style={{ fontSize: 16, fontWeight: 700 }}>
                    {detail.name}
                  </span>
                  <span className="cg-badge indigo mono">v{detail.version}</span>
                  {detail.is_active && (
                    <span className="cg-badge emerald">Active</span>
                  )}
                </div>
                <div className="cg-row" style={{ flexWrap: "wrap", gap: 10 }}>
                  <span className="mono cg-muted" style={{ fontSize: 11.5 }}>
                    slug: {detail.slug}
                  </span>
                  <span className="cg-muted" style={{ fontSize: 11.5 }}>
                    Updated {formatDateTime(detail.updated_at)}
                  </span>
                </div>
              </div>

              <button
                type="button"
                className="cg-btn cg-btn-sm"
                onClick={() => onEditInBlueprint(detail)}
              >
                <Code2 size={14} />
                Open YAML in Editor
              </button>
            </div>

            <div className="cg-panel-body cg-col" style={{ gap: 16 }}>
              {detail.description && (
                <p
                  className="cg-secondary"
                  style={{ margin: 0, fontSize: 13 }}
                >
                  {detail.description}
                </p>
              )}

              {/* Interactive SVG DAG Preview */}
              <DagCanvas
                layout={detail.layout}
                selectedNodeId={selectedNodeId}
                onSelectNode={(id) =>
                  setSelectedNodeId((prev) => (prev === id ? null : id))
                }
                title={`DAG Blueprint · ${detail.slug}`}
                minHeight={310}
              />

              {/* Selected Node Blueprint Inspector */}
              {selectedLayoutNode && (
                <div
                  className="cg-card cg-col"
                  style={{
                    gap: 8,
                    borderColor: "rgba(99, 102, 241, 0.45)",
                  }}
                >
                  <div className="cg-row-between" style={{ flexWrap: "wrap" }}>
                    <div className="cg-row">
                      <strong>{selectedLayoutNode.label || selectedLayoutNode.id}</strong>
                      <span className="mono cg-muted" style={{ fontSize: 11.5 }}>
                        ({selectedLayoutNode.id})
                      </span>
                      <span className="cg-badge indigo mono">
                        {selectedLayoutNode.node_type}
                      </span>
                      <span className="cg-badge slate mono">
                        Layer {selectedLayoutNode.layer}
                      </span>
                    </div>
                    {selectedLayoutNode.retry_policy && (
                      <span className="cg-badge amber mono">
                        max_retries:{" "}
                        {String(selectedLayoutNode.retry_policy.max_retries ?? 0)}
                      </span>
                    )}
                  </div>
                  <pre className="cg-code-block" style={{ maxHeight: 170 }}>
                    {safeJsonStringify(selectedLayoutNode.config, 2)}
                  </pre>
                </div>
              )}

              {/* Launch Durable Run Panel */}
              <div
                className="cg-card cg-col"
                style={{
                  gap: 10,
                  background:
                    "linear-gradient(180deg, rgba(24, 31, 51, 0.96), rgba(16, 22, 38, 0.96))",
                }}
              >
                <div className="cg-row-between" style={{ flexWrap: "wrap" }}>
                  <div className="cg-col" style={{ gap: 2 }}>
                    <strong style={{ fontSize: 13.5 }}>
                      Run Input Payload (JSON)
                    </strong>
                    <span className="cg-muted" style={{ fontSize: 11.8 }}>
                      Prefilled with blueprint <code>default_input</code>. Edit any
                      fields before triggering durable checkpointed execution.
                    </span>
                  </div>
                  <div className="cg-row">
                    <button
                      type="button"
                      className="cg-btn cg-btn-sm"
                      onClick={() => {
                        if (parsedInput.ok) {
                          setInputText(safeJsonStringify(parsedInput.value, 2));
                        }
                      }}
                      disabled={!parsedInput.ok}
                    >
                      Format JSON
                    </button>
                    <button
                      type="button"
                      className="cg-btn cg-btn-sm"
                      onClick={() =>
                        setInputText(safeJsonStringify(detail.default_input ?? {}, 2))
                      }
                    >
                      <RotateCcw size={12} />
                      Reset Default
                    </button>
                  </div>
                </div>

                <textarea
                  className="cg-textarea cg-code-editor"
                  rows={7}
                  value={inputText}
                  onChange={(e) => setInputText(e.target.value)}
                  spellCheck={false}
                />

                {!parsedInput.ok && (
                  <div
                    className="mono"
                    style={{ color: "#fb7185", fontSize: 11.8 }}
                  >
                    JSON Error: {parsedInput.error}
                  </div>
                )}

                {launchError && (
                  <div className="cg-alert rose">
                    <AlertCircle size={15} style={{ flexShrink: 0 }} />
                    <span>{launchError}</span>
                  </div>
                )}

                <div className="cg-row-between" style={{ flexWrap: "wrap" }}>
                  <span className="cg-muted" style={{ fontSize: 11.8 }}>
                    Launching jumps directly into the live Run Debugger &amp;
                    Checkpoint Inspector.
                  </span>
                  <button
                    type="button"
                    className="cg-btn cg-btn-primary"
                    disabled={launching || !parsedInput.ok}
                    onClick={() => void handleLaunchRun()}
                  >
                    {launching ? (
                      <>
                        <Loader2 size={15} className="cg-spinner" />
                        Executing Durable Run…
                      </>
                    ) : (
                      <>
                        <Play size={15} />
                        Launch Durable Run
                      </>
                    )}
                  </button>
                </div>
              </div>
            </div>
          </>
        )}
      </section>
    </div>
  );
};
