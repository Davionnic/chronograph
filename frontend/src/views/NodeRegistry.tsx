import React, { useEffect, useMemo, useState } from "react";
import {
  AlertCircle,
  Check,
  Copy,
  Cpu,
  Loader2,
  RefreshCw,
  Search,
  Shield,
  Terminal,
} from "lucide-react";
import { api, safeJsonStringify } from "../api";
import type { ExecutorInfo } from "../types";

const SANDBOX_EXAMPLES = [
  {
    expr: "state['composite_risk'] >= 55",
    desc: "Route high-risk executions to a human_gate node",
  },
  {
    expr: "len(state['files_changed']) >= 5 and not state.get('bypass', False)",
    desc: "Evaluate collection counts with safe boolean logic",
  },
  {
    expr: "round(min(100, state['base_score'] * 1.25), 2)",
    desc: "Compute bounded numeric metrics via whitelisted helpers",
  },
  {
    expr: "'security' in lower(state['summary']) or any(state['flags'])",
    desc: "Inspect strings and flags deterministically without eval()",
  },
];

export const NodeRegistry: React.FC = () => {
  const [tools, setTools] = useState<ExecutorInfo[]>([]);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState<string | null>(null);
  const [search, setSearch] = useState("");
  const [category, setCategory] = useState("All");
  const [copiedType, setCopiedType] = useState<string | null>(null);

  const loadTools = async () => {
    setLoading(true);
    setError(null);
    try {
      const data = await api.listTools();
      setTools(data);
    } catch (err) {
      setError(
        err instanceof Error ? err.message : "Failed to fetch node registry."
      );
    } finally {
      setLoading(false);
    }
  };

  useEffect(() => {
    void loadTools();
  }, []);

  const categories = useMemo(() => {
    const set = new Set<string>(["All"]);
    for (const t of tools) set.add(t.category);
    return Array.from(set);
  }, [tools]);

  const filtered = useMemo(() => {
    const q = search.trim().toLowerCase();
    return tools.filter((t) => {
      if (category !== "All" && t.category !== category) return false;
      if (!q) return true;
      return (
        t.display_name.toLowerCase().includes(q) ||
        t.node_type.toLowerCase().includes(q) ||
        t.description.toLowerCase().includes(q) ||
        t.category.toLowerCase().includes(q)
      );
    });
  }, [tools, search, category]);

  const allHelpers = useMemo(() => {
    const set = new Set<string>();
    for (const t of tools) {
      for (const h of t.sandbox_helpers ?? []) set.add(h);
    }
    return Array.from(set).sort();
  }, [tools]);

  const handleCopyYaml = async (tool: ExecutorInfo) => {
    try {
      await navigator.clipboard.writeText(tool.example_yaml);
      setCopiedType(tool.node_type);
      setTimeout(() => setCopiedType(null), 1500);
    } catch {
      // Clipboard unavailable
    }
  };

  return (
    <div className="cg-col" style={{ gap: 16 }}>
      <section className="cg-panel">
        <div className="cg-panel-header">
          <div className="cg-row" style={{ flexWrap: "wrap" }}>
            <div className="cg-panel-title">
              <Cpu size={16} color="#818cf8" />
              Built-in Node Executor Registry ({tools.length})
            </div>
            <div className="cg-subtabs">
              {categories.map((cat) => (
                <button
                  key={cat}
                  type="button"
                  className={`cg-subtab ${category === cat ? "active" : ""}`}
                  onClick={() => setCategory(cat)}
                >
                  {cat}
                </button>
              ))}
            </div>
          </div>

          <div className="cg-row">
            <div style={{ position: "relative", width: 220 }}>
              <Search
                size={14}
                color="#6c7d9e"
                style={{ position: "absolute", left: 10, top: 10 }}
              />
              <input
                className="cg-input"
                style={{ paddingLeft: 32 }}
                placeholder="Search executors…"
                value={search}
                onChange={(e) => setSearch(e.target.value)}
              />
            </div>
            <button
              type="button"
              className="cg-btn cg-btn-sm"
              onClick={() => void loadTools()}
              disabled={loading}
            >
              <RefreshCw size={13} className={loading ? "cg-spinner" : ""} />
            </button>
          </div>
        </div>

        <div className="cg-panel-body">
          {error && (
            <div className="cg-alert rose" style={{ marginBottom: 14 }}>
              <AlertCircle size={15} />
              <span>{error}</span>
            </div>
          )}

          {loading && tools.length === 0 ? (
            <div className="cg-empty">
              <Loader2 size={22} className="cg-spinner" color="#818cf8" />
              <span>Loading built-in node executors…</span>
            </div>
          ) : filtered.length === 0 ? (
            <div className="cg-empty">
              <span>No node executors match your filter.</span>
            </div>
          ) : (
            <div className="cg-grid-cards">
              {filtered.map((tool) => {
                const schemaEntries = Object.entries(tool.config_schema ?? {});
                const isCopied = copiedType === tool.node_type;

                return (
                  <article
                    key={tool.node_type}
                    className="cg-card cg-col"
                    style={{ gap: 12 }}
                  >
                    <div className="cg-row-between" style={{ flexWrap: "wrap" }}>
                      <div className="cg-col" style={{ gap: 3 }}>
                        <strong style={{ fontSize: 15 }}>
                          {tool.display_name}
                        </strong>
                        <span className="cg-badge indigo mono">
                          node_type: {tool.node_type}
                        </span>
                      </div>
                      <span className="cg-badge cyan">{tool.category}</span>
                    </div>

                    <p
                      className="cg-secondary"
                      style={{ margin: 0, fontSize: 12.8 }}
                    >
                      {tool.description}
                    </p>

                    {/* Config Schema */}
                    <div className="cg-col" style={{ gap: 5 }}>
                      <span className="cg-label" style={{ marginBottom: 0 }}>
                        Config Schema
                      </span>
                      {schemaEntries.length > 0 ? (
                        <div className="cg-table-wrap">
                          <table className="cg-table">
                            <tbody>
                              {schemaEntries.map(([key, val]) => (
                                <tr key={key}>
                                  <td
                                    className="mono"
                                    style={{
                                      color: "#a5b4fc",
                                      width: "36%",
                                      fontSize: 11.5,
                                    }}
                                  >
                                    {key}
                                  </td>
                                  <td
                                    className="cg-secondary"
                                    style={{ fontSize: 11.8 }}
                                  >
                                    {typeof val === "string"
                                      ? val
                                      : safeJsonStringify(val, 0)}
                                  </td>
                                </tr>
                              ))}
                            </tbody>
                          </table>
                        </div>
                      ) : (
                        <span className="cg-muted mono" style={{ fontSize: 11.5 }}>
                          No required config keys.
                        </span>
                      )}
                    </div>

                    {/* Example YAML Snippet */}
                    <div className="cg-col" style={{ gap: 5 }}>
                      <div className="cg-row-between">
                        <span className="cg-label" style={{ marginBottom: 0 }}>
                          Example YAML Blueprint Snippet
                        </span>
                        <button
                          type="button"
                          className="cg-btn cg-btn-sm"
                          style={{ padding: "3px 8px", fontSize: 11 }}
                          onClick={() => void handleCopyYaml(tool)}
                        >
                          {isCopied ? (
                            <>
                              <Check size={11} color="#34d399" />
                              Copied
                            </>
                          ) : (
                            <>
                              <Copy size={11} />
                              Copy YAML
                            </>
                          )}
                        </button>
                      </div>
                      <pre className="cg-code-block" style={{ maxHeight: 160 }}>
                        {tool.example_yaml}
                      </pre>
                    </div>
                  </article>
                );
              })}
            </div>
          )}
        </div>
      </section>

      {/* Safe AST Sandbox Expression Reference */}
      <section className="cg-panel">
        <div className="cg-panel-header">
          <div className="cg-panel-title">
            <Shield size={16} color="#22d3ee" />
            Safe AST Sandbox Expression Reference
          </div>
          <span className="cg-badge emerald mono">Zero eval() / exec()</span>
        </div>

        <div
          className="cg-panel-body"
          style={{
            display: "grid",
            gridTemplateColumns: "minmax(0, 1fr) minmax(0, 1.3fr)",
            gap: 16,
          }}
        >
          <div className="cg-card cg-col" style={{ gap: 10 }}>
            <strong style={{ fontSize: 13.5 }}>
              Whitelisted Sandbox Functions ({allHelpers.length})
            </strong>
            <p className="cg-secondary" style={{ margin: 0, fontSize: 12.2 }}>
              Router edge conditions, <code>transform</code> expressions, and{" "}
              <code>aggregator</code> formulas compile strictly via Python{" "}
              <code>ast.parse</code> against this allowlist. Dunder attributes (
              <code>__class__</code>, <code>__import__</code>) and arbitrary
              callables raise <code>SandboxViolationError</code>.
            </p>
            <div className="cg-row" style={{ flexWrap: "wrap", gap: 6 }}>
              {allHelpers.length > 0 ? (
                allHelpers.map((helper) => (
                  <span key={helper} className="cg-badge cyan mono">
                    {helper}()
                  </span>
                ))
              ) : (
                <span className="cg-muted mono" style={{ fontSize: 11.5 }}>
                  Helpers populate automatically from /api/v1/tools.
                </span>
              )}
            </div>
          </div>

          <div className="cg-card cg-col" style={{ gap: 8 }}>
            <div className="cg-row">
              <Terminal size={14} color="#818cf8" />
              <strong style={{ fontSize: 13.5 }}>
                Expression Patterns &amp; Edge Conditions
              </strong>
            </div>
            <div className="cg-col" style={{ gap: 7 }}>
              {SANDBOX_EXAMPLES.map((ex) => (
                <div
                  key={ex.expr}
                  style={{
                    background: "var(--bg-input)",
                    border: "1px solid var(--border-hairline)",
                    borderRadius: 6,
                    padding: "8px 10px",
                  }}
                >
                  <div className="mono" style={{ color: "#67e8f9", fontSize: 11.8 }}>
                    {ex.expr}
                  </div>
                  <div className="cg-muted" style={{ fontSize: 11.4, marginTop: 2 }}>
                    {ex.desc}
                  </div>
                </div>
              ))}
            </div>
          </div>
        </div>
      </section>
    </div>
  );
};
