import React, { useMemo, useState } from "react";
import { Maximize2, ZoomIn, ZoomOut } from "lucide-react";
import { formatDuration } from "../api";
import type { DAGLayout, LayoutEdge, LayoutNode, StepExecution } from "../types";

interface DagCanvasProps {
  layout: DAGLayout | null | undefined;
  steps?: StepExecution[];
  selectedNodeId?: string | null;
  onSelectNode?: (nodeId: string) => void;
  forkedFromNode?: string | null;
  title?: string;
  minHeight?: number;
}

interface PositionedNode {
  node: LayoutNode;
  cx: number;
  cy: number;
  x: number;
  y: number;
  w: number;
  h: number;
}

const NODE_W = 220;
const NODE_H = 88;

const NODE_TYPE_META: Record<
  string,
  { tag: string; accent: string; bg: string }
> = {
  llm_agent: { tag: "LLM AGENT", accent: "#a5b4fc", bg: "rgba(99,102,241,0.2)" },
  transform: { tag: "TRANSFORM", accent: "#67e8f9", bg: "rgba(34,211,238,0.16)" },
  http_tool: { tag: "HTTP TOOL", accent: "#93c5fd", bg: "rgba(59,130,246,0.18)" },
  router_branch: { tag: "ROUTER", accent: "#c4b5fd", bg: "rgba(139,92,246,0.2)" },
  human_gate: { tag: "HUMAN GATE", accent: "#fcd34d", bg: "rgba(245,158,11,0.18)" },
  aggregator: { tag: "AGGREGATOR", accent: "#6ee7b7", bg: "rgba(16,185,129,0.18)" },
};

function getNodeTypeMeta(nodeType: string) {
  return (
    NODE_TYPE_META[nodeType] ?? {
      tag: nodeType.toUpperCase().slice(0, 12),
      accent: "#cbd5e1",
      bg: "rgba(148,163,184,0.16)",
    }
  );
}

function truncate(text: string, maxLen: number): string {
  if (text.length <= maxLen) return text;
  return `${text.slice(0, maxLen - 1)}…`;
}

type EffectiveStatus =
  | "replayed"
  | "waiting_approval"
  | "succeeded"
  | "failed"
  | "skipped"
  | "running"
  | "retrying"
  | "pending"
  | "blueprint";

function resolveStatus(step: StepExecution | undefined): EffectiveStatus {
  if (!step) return "blueprint";
  if (step.replayed || step.status === "replayed") return "replayed";
  switch (step.status) {
    case "waiting_approval":
      return "waiting_approval";
    case "succeeded":
      return "succeeded";
    case "failed":
      return "failed";
    case "skipped":
      return "skipped";
    case "running":
      return "running";
    case "retrying":
      return "retrying";
    default:
      return "pending";
  }
}

function getStatusVisual(status: EffectiveStatus) {
  switch (status) {
    case "replayed":
      return {
        stroke: "#22d3ee",
        fill: "#112233",
        dash: "6 3",
        pillBg: "rgba(34, 211, 238, 0.18)",
        pillText: "#22d3ee",
        pillBorder: "rgba(34, 211, 238, 0.5)",
        opacity: 1,
      };
    case "waiting_approval":
      return {
        stroke: "#f59e0b",
        fill: "#1f1c16",
        dash: undefined,
        pillBg: "rgba(245, 158, 11, 0.2)",
        pillText: "#fbbf24",
        pillBorder: "rgba(245, 158, 11, 0.55)",
        opacity: 1,
      };
    case "succeeded":
      return {
        stroke: "#10b981",
        fill: "#132325",
        dash: undefined,
        pillBg: "rgba(16, 185, 129, 0.18)",
        pillText: "#34d399",
        pillBorder: "rgba(16, 185, 129, 0.48)",
        opacity: 1,
      };
    case "failed":
      return {
        stroke: "#f43f5e",
        fill: "#261522",
        dash: undefined,
        pillBg: "rgba(244, 63, 94, 0.2)",
        pillText: "#fb7185",
        pillBorder: "rgba(244, 63, 94, 0.55)",
        opacity: 1,
      };
    case "skipped":
      return {
        stroke: "#64748b",
        fill: "#131927",
        dash: "4 4",
        pillBg: "rgba(100, 116, 139, 0.2)",
        pillText: "#94a3b8",
        pillBorder: "rgba(100, 116, 139, 0.45)",
        opacity: 0.56,
      };
    case "running":
    case "retrying":
      return {
        stroke: "#6366f1",
        fill: "#171c36",
        dash: undefined,
        pillBg: "rgba(99, 102, 241, 0.22)",
        pillText: "#a5b4fc",
        pillBorder: "rgba(99, 102, 241, 0.55)",
        opacity: 1,
      };
    default:
      return {
        stroke: "#2f3d63",
        fill: "#161d31",
        dash: undefined,
        pillBg: "rgba(100, 116, 139, 0.14)",
        pillText: "#9fb0d0",
        pillBorder: "rgba(100, 116, 139, 0.35)",
        opacity: 1,
      };
  }
}

export const DagCanvas: React.FC<DagCanvasProps> = ({
  layout,
  steps,
  selectedNodeId,
  onSelectNode,
  forkedFromNode,
  title = "DAG Topology Blueprint",
  minHeight = 320,
}) => {
  const [zoom, setZoom] = useState(1);
  const [hoveredNodeId, setHoveredNodeId] = useState<string | null>(null);

  const stepMap = useMemo(() => {
    const map = new Map<string, StepExecution>();
    if (!steps) return map;
    for (const step of steps) {
      const existing = map.get(step.node_id);
      if (!existing || step.attempt >= existing.attempt) {
        map.set(step.node_id, step);
      }
    }
    return map;
  }, [steps]);

  const computed = useMemo(() => {
    const nodes = layout?.nodes ?? [];
    const edges = layout?.edges ?? [];
    if (nodes.length === 0) {
      return {
        positioned: [] as PositionedNode[],
        byId: new Map<string, PositionedNode>(),
        edges: [] as LayoutEdge[],
        viewBox: "0 0 600 240",
        vbWidth: 600,
        vbHeight: 240,
      };
    }

    // Measure minimum spacing along X (across layers) and Y (within same layer)
    let minDx = Infinity;
    let minDy = Infinity;
    for (let i = 0; i < nodes.length; i += 1) {
      for (let j = i + 1; j < nodes.length; j += 1) {
        const a = nodes[i];
        const b = nodes[j];
        const dx = Math.abs(a.x - b.x);
        const dy = Math.abs(a.y - b.y);
        if (dx > 1 && dx < minDx) minDx = dx;
        if (dy > 1 && dy < minDy && dx < 120) minDy = dy;
      }
    }

    const desiredDx = NODE_W + 76;
    const desiredDy = NODE_H + 38;
    const scaleX = Number.isFinite(minDx) && minDx < desiredDx ? desiredDx / minDx : 1;
    const scaleY = Number.isFinite(minDy) && minDy < desiredDy ? desiredDy / minDy : 1;

    const positioned: PositionedNode[] = nodes.map((node) => {
      const cx = node.x * scaleX;
      const cy = node.y * scaleY;
      return {
        node,
        cx,
        cy,
        x: cx - NODE_W / 2,
        y: cy - NODE_H / 2,
        w: NODE_W,
        h: NODE_H,
      };
    });

    const byId = new Map<string, PositionedNode>();
    let minX = Infinity;
    let maxX = -Infinity;
    let minY = Infinity;
    let maxY = -Infinity;

    for (const p of positioned) {
      byId.set(p.node.id, p);
      minX = Math.min(minX, p.x);
      maxX = Math.max(maxX, p.x + p.w);
      minY = Math.min(minY, p.y);
      maxY = Math.max(maxY, p.y + p.h);
    }

    const padX = 56;
    const padY = 52;
    const rawW = maxX - minX + padX * 2;
    const rawH = maxY - minY + padY * 2;
    const vbWidth = Math.max(rawW, 560);
    const vbHeight = Math.max(rawH, 240);
    const offsetX = minX - padX - (vbWidth - rawW) / 2;
    const offsetY = minY - padY - (vbHeight - rawH) / 2;

    return {
      positioned,
      byId,
      edges,
      viewBox: `${offsetX} ${offsetY} ${vbWidth} ${vbHeight}`,
      vbWidth,
      vbHeight,
    };
  }, [layout]);

  const hasRunOverlay = Boolean(steps && steps.length > 0);
  const patternId = useMemo(
    () => `cg-dots-${Math.random().toString(36).slice(2, 8)}`,
    []
  );

  if (!layout || computed.positioned.length === 0) {
    return (
      <div className="cg-canvas-wrapper" style={{ minHeight }}>
        <div className="cg-canvas-toolbar">
          <span className="cg-secondary" style={{ fontSize: 12, fontWeight: 600 }}>
            {title}
          </span>
        </div>
        <div className="cg-empty" style={{ minHeight: minHeight - 44 }}>
          <span className="mono" style={{ fontSize: 12 }}>
            No DAG nodes available to render.
          </span>
        </div>
      </div>
    );
  }

  return (
    <div className="cg-canvas-wrapper">
      <div className="cg-canvas-toolbar">
        <div className="cg-row" style={{ flexWrap: "wrap" }}>
          <span style={{ fontSize: 12, fontWeight: 600, color: "#dbe6ff" }}>
            {title}
          </span>
          <span className="cg-badge slate mono">
            {layout.nodes.length} nodes · {layout.edges.length} edges ·{" "}
            {layout.layer_count} layers
          </span>
        </div>

        <div className="cg-row" style={{ flexWrap: "wrap", gap: 10 }}>
          {hasRunOverlay && (
            <div className="cg-chart-legend">
              <span>
                <i className="cg-legend-dot" style={{ background: "#10b981" }} />
                Succeeded
              </span>
              <span>
                <i className="cg-legend-dot" style={{ background: "#22d3ee" }} />
                Replayed
              </span>
              <span>
                <i className="cg-legend-dot" style={{ background: "#f59e0b" }} />
                Approval
              </span>
              <span>
                <i className="cg-legend-dot" style={{ background: "#f43f5e" }} />
                Failed
              </span>
              <span>
                <i className="cg-legend-dot" style={{ background: "#64748b" }} />
                Skipped
              </span>
            </div>
          )}

          <div className="cg-row" style={{ gap: 4 }}>
            <button
              type="button"
              className="cg-btn cg-btn-sm"
              title="Zoom out"
              onClick={() => setZoom((z) => Math.max(0.65, Number((z - 0.15).toFixed(2))))}
            >
              <ZoomOut size={13} />
            </button>
            <span
              className="mono cg-secondary"
              style={{ fontSize: 11, minWidth: 40, textAlign: "center" }}
            >
              {Math.round(zoom * 100)}%
            </span>
            <button
              type="button"
              className="cg-btn cg-btn-sm"
              title="Zoom in"
              onClick={() => setZoom((z) => Math.min(1.75, Number((z + 0.15).toFixed(2))))}
            >
              <ZoomIn size={13} />
            </button>
            <button
              type="button"
              className="cg-btn cg-btn-sm"
              title="Fit view"
              onClick={() => setZoom(1)}
            >
              <Maximize2 size={13} />
            </button>
          </div>
        </div>
      </div>

      <div className="cg-canvas-stage" style={{ minHeight }}>
        <svg
          viewBox={computed.viewBox}
          width={zoom === 1 ? "100%" : `${Math.round(computed.vbWidth * zoom)}px`}
          height={
            zoom === 1
              ? Math.max(minHeight, Math.min(540, computed.vbHeight))
              : `${Math.round(computed.vbHeight * zoom)}px`
          }
          style={{ display: "block", minWidth: "100%" }}
          role="img"
          aria-label={title}
        >
          <defs>
            <pattern
              id={patternId}
              width="22"
              height="22"
              patternUnits="userSpaceOnUse"
            >
              <rect width="22" height="22" fill="#0d1220" />
              <circle cx="2" cy="2" r="1.25" fill="#1c2541" />
            </pattern>

            <filter id={`${patternId}-glow`} x="-25%" y="-25%" width="150%" height="150%">
              <feDropShadow
                dx="0"
                dy="0"
                stdDeviation="5"
                floodColor="#6366f1"
                floodOpacity="0.55"
              />
            </filter>

            {[
              { id: "default", color: "#4e608e" },
              { id: "indigo", color: "#818cf8" },
              { id: "emerald", color: "#10b981" },
              { id: "cyan", color: "#22d3ee" },
              { id: "amber", color: "#f59e0b" },
              { id: "rose", color: "#f43f5e" },
              { id: "skipped", color: "#475569" },
            ].map((m) => (
              <marker
                key={m.id}
                id={`${patternId}-arrow-${m.id}`}
                viewBox="0 0 10 10"
                refX="8.5"
                refY="5"
                markerWidth="6.5"
                markerHeight="6.5"
                orient="auto-start-reverse"
              >
                <path d="M 0 1.2 L 9 5 L 0 8.8 z" fill={m.color} />
              </marker>
            ))}
          </defs>

          {/* Dot-grid blueprint canvas */}
          <rect
            x="-5000"
            y="-5000"
            width="12000"
            height="12000"
            fill={`url(#${patternId})`}
          />

          {/* Directed Bezier Edges */}
          <g>
            {computed.edges.map((edge, idx) => {
              const src = computed.byId.get(edge.source);
              const tgt = computed.byId.get(edge.target);
              if (!src || !tgt) return null;

              const srcStatus = resolveStatus(stepMap.get(edge.source));
              const tgtStatus = resolveStatus(stepMap.get(edge.target));
              const isRelatedToHover =
                hoveredNodeId !== null &&
                (hoveredNodeId === edge.source || hoveredNodeId === edge.target);
              const isRelatedToSelected =
                selectedNodeId !== null &&
                (selectedNodeId === edge.source || selectedNodeId === edge.target);

              let stroke = "#4e608e";
              let marker = "default";
              let dash: string | undefined;
              let opacity = 0.88;

              if (tgtStatus === "skipped" || srcStatus === "skipped") {
                stroke = "#475569";
                marker = "skipped";
                dash = "4 4";
                opacity = 0.42;
              } else if (tgtStatus === "replayed" && srcStatus === "replayed") {
                stroke = "#22d3ee";
                marker = "cyan";
                dash = "6 3";
              } else if (tgtStatus === "failed") {
                stroke = "#f43f5e";
                marker = "rose";
              } else if (tgtStatus === "waiting_approval") {
                stroke = "#f59e0b";
                marker = "amber";
              } else if (
                (srcStatus === "succeeded" || srcStatus === "replayed") &&
                (tgtStatus === "succeeded" || tgtStatus === "replayed")
              ) {
                stroke = "#10b981";
                marker = "emerald";
              } else if (isRelatedToHover || isRelatedToSelected) {
                stroke = "#818cf8";
                marker = "indigo";
              }

              const horizontalFlow = Math.abs(tgt.cx - src.cx) >= Math.abs(tgt.cy - src.cy) * 0.45;
              let sx: number;
              let sy: number;
              let tx: number;
              let ty: number;
              let pathD: string;
              let midX: number;
              let midY: number;

              if (horizontalFlow) {
                const forward = tgt.cx >= src.cx;
                sx = forward ? src.x + src.w : src.x;
                sy = src.cy;
                tx = forward ? tgt.x - 4 : tgt.x + tgt.w + 4;
                ty = tgt.cy;
                const dx = Math.max(48, Math.abs(tx - sx) * 0.46);
                const c1x = forward ? sx + dx : sx - dx;
                const c2x = forward ? tx - dx : tx + dx;
                pathD = `M ${sx} ${sy} C ${c1x} ${sy}, ${c2x} ${ty}, ${tx} ${ty}`;
                midX = (sx + tx) / 2;
                midY = (sy + ty) / 2;
              } else {
                const down = tgt.cy >= src.cy;
                sx = src.cx;
                sy = down ? src.y + src.h : src.y;
                tx = tgt.cx;
                ty = down ? tgt.y - 4 : tgt.y + tgt.h + 4;
                const dy = Math.max(40, Math.abs(ty - sy) * 0.46);
                const c1y = down ? sy + dy : sy - dy;
                const c2y = down ? ty - dy : ty + dy;
                pathD = `M ${sx} ${sy} C ${sx} ${c1y}, ${tx} ${c2y}, ${tx} ${ty}`;
                midX = (sx + tx) / 2;
                midY = (sy + ty) / 2;
              }

              const edgeText = (edge.label || edge.condition || "").trim();
              const pillText = edgeText ? truncate(edgeText, 24) : "";
              const pillW = Math.max(54, pillText.length * 6.4 + 16);

              return (
                <g key={`${edge.source}-${edge.target}-${idx}`} opacity={opacity}>
                  <path
                    d={pathD}
                    fill="none"
                    stroke={stroke}
                    strokeWidth={isRelatedToHover || isRelatedToSelected ? 2.4 : 1.85}
                    strokeDasharray={dash}
                    markerEnd={`url(#${patternId}-arrow-${marker})`}
                  />
                  {pillText && (
                    <g transform={`translate(${midX}, ${midY})`}>
                      <title>{edge.condition || edge.label}</title>
                      <rect
                        x={-pillW / 2}
                        y={-11}
                        width={pillW}
                        height={20}
                        rx={10}
                        fill="#121726"
                        stroke={edge.condition ? "rgba(99,102,241,0.55)" : "#2c395c"}
                        strokeWidth={1}
                      />
                      <text
                        x={0}
                        y={2.5}
                        textAnchor="middle"
                        fill={edge.condition ? "#c7d2fe" : "#9fb0d0"}
                        fontSize={9.8}
                        fontFamily="JetBrains Mono, monospace"
                      >
                        {pillText}
                      </text>
                    </g>
                  )}
                </g>
              );
            })}
          </g>

          {/* DAG Node Cards */}
          <g>
            {computed.positioned.map((pos) => {
              const { node } = pos;
              const step = stepMap.get(node.id);
              const status = resolveStatus(step);
              const visual = getStatusVisual(status);
              const typeMeta = getNodeTypeMeta(node.node_type);
              const isSelected = selectedNodeId === node.id;
              const isForkOrigin = Boolean(forkedFromNode && forkedFromNode === node.id);

              let statusBadgeLabel = "";
              if (status === "replayed") {
                statusBadgeLabel = "REPLAYED 0ms";
              } else if (status === "waiting_approval") {
                statusBadgeLabel = "APPROVAL";
              } else if (status === "succeeded" && step) {
                statusBadgeLabel = `${formatDuration(step.duration_ms)} · #${step.attempt}`;
              } else if (status === "failed" && step) {
                statusBadgeLabel = `FAILED · #${step.attempt}`;
              } else if (status === "skipped") {
                statusBadgeLabel = "SKIPPED";
              } else if (status === "running" || status === "retrying") {
                statusBadgeLabel = status.toUpperCase();
              } else if (node.retry_policy?.max_retries) {
                statusBadgeLabel = `retry ×${node.retry_policy.max_retries}`;
              }

              const badgeW = statusBadgeLabel
                ? Math.max(54, statusBadgeLabel.length * 6.2 + 12)
                : 0;
              const typeW = Math.max(52, typeMeta.tag.length * 6.1 + 12);

              return (
                <g
                  key={node.id}
                  className="cg-dag-node"
                  transform={`translate(${pos.x}, ${pos.y})`}
                  opacity={visual.opacity}
                  onClick={() => onSelectNode?.(node.id)}
                  onMouseEnter={() => setHoveredNodeId(node.id)}
                  onMouseLeave={() => setHoveredNodeId(null)}
                >
                  <title>
                    {`${node.label || node.id} (${node.node_type})${
                      step ? ` — ${status} (${formatDuration(step.duration_ms)})` : ""
                    }`}
                  </title>

                  {/* Waiting Approval Animated Pulse Ring */}
                  {status === "waiting_approval" && (
                    <rect
                      x={-5}
                      y={-5}
                      width={pos.w + 10}
                      height={pos.h + 10}
                      rx={14}
                      fill="none"
                      stroke="#f59e0b"
                      className="cg-pulse-amber"
                    />
                  )}

                  {/* Running Animated Ring */}
                  {(status === "running" || status === "retrying") && (
                    <rect
                      x={-4}
                      y={-4}
                      width={pos.w + 8}
                      height={pos.h + 8}
                      rx={14}
                      fill="none"
                      stroke="#6366f1"
                      strokeWidth={2.5}
                      className="cg-pulse-indigo"
                    />
                  )}

                  {/* Selection Halo */}
                  {isSelected && (
                    <rect
                      x={-4}
                      y={-4}
                      width={pos.w + 8}
                      height={pos.h + 8}
                      rx={14}
                      fill="none"
                      stroke="#6366f1"
                      strokeWidth={2.5}
                      filter={`url(#${patternId}-glow)`}
                    />
                  )}

                  {/* Fork Origin Ribbon */}
                  {isForkOrigin && (
                    <g transform="translate(8, -12)">
                      <rect
                        x={0}
                        y={0}
                        width={84}
                        height={16}
                        rx={8}
                        fill="#0c2633"
                        stroke="#22d3ee"
                        strokeWidth={1}
                      />
                      <text
                        x={42}
                        y={11}
                        textAnchor="middle"
                        fill="#22d3ee"
                        fontSize={8.5}
                        fontWeight={700}
                        fontFamily="JetBrains Mono, monospace"
                      >
                        FORK ORIGIN
                      </text>
                    </g>
                  )}

                  {/* Node Card Body */}
                  <rect
                    className="cg-node-card"
                    x={0}
                    y={0}
                    width={pos.w}
                    height={pos.h}
                    rx={11}
                    fill={visual.fill}
                    stroke={isSelected ? "#818cf8" : visual.stroke}
                    strokeWidth={isSelected ? 2.2 : 1.75}
                    strokeDasharray={visual.dash}
                  />

                  {/* Subtle top accent bar */}
                  <rect
                    x={1}
                    y={1}
                    width={pos.w - 2}
                    height={3.5}
                    rx={2}
                    fill={visual.stroke}
                    opacity={status === "blueprint" ? 0.45 : 0.9}
                  />

                  {/* Node Type Pill */}
                  <g transform="translate(11, 13)">
                    <rect
                      x={0}
                      y={0}
                      width={typeW}
                      height={17}
                      rx={5}
                      fill={typeMeta.bg}
                    />
                    <text
                      x={typeW / 2}
                      y={11.5}
                      textAnchor="middle"
                      fill={typeMeta.accent}
                      fontSize={8.8}
                      fontWeight={700}
                      fontFamily="JetBrains Mono, monospace"
                    >
                      {typeMeta.tag}
                    </text>
                  </g>

                  {/* Status / Latency Pill */}
                  {statusBadgeLabel && (
                    <g transform={`translate(${pos.w - badgeW - 10}, 13)`}>
                      <rect
                        x={0}
                        y={0}
                        width={badgeW}
                        height={17}
                        rx={8.5}
                        fill={visual.pillBg}
                        stroke={visual.pillBorder}
                        strokeWidth={0.9}
                      />
                      <text
                        x={badgeW / 2}
                        y={11.5}
                        textAnchor="middle"
                        fill={visual.pillText}
                        fontSize={8.6}
                        fontWeight={700}
                        fontFamily="JetBrains Mono, monospace"
                      >
                        {statusBadgeLabel}
                      </text>
                    </g>
                  )}

                  {/* Node Display Title */}
                  <text
                    x={12}
                    y={51}
                    fill="#eef2ff"
                    fontSize={12.6}
                    fontWeight={600}
                    fontFamily="Inter, system-ui, sans-serif"
                  >
                    {truncate(node.label || node.id, 26)}
                  </text>

                  {/* Node Monospace ID + Layer */}
                  <text
                    x={12}
                    y={70}
                    fill="#7c8fb5"
                    fontSize={10.2}
                    fontFamily="JetBrains Mono, monospace"
                  >
                    {truncate(node.id, 22)}
                  </text>

                  <text
                    x={pos.w - 11}
                    y={70}
                    textAnchor="end"
                    fill="#5c6d92"
                    fontSize={9.6}
                    fontFamily="JetBrains Mono, monospace"
                  >
                    L{node.layer}
                  </text>
                </g>
              );
            })}
          </g>
        </svg>
      </div>
    </div>
  );
};
