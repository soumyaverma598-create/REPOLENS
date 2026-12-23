"use client";

import { FormEvent, useCallback, useEffect, useMemo, useState } from "react";
import GraphView from "./GraphView";
import {
  Graph,
  RepositoryMetadata,
  requestJson,
  SourceFile,
  Symbol,
  TraceNode,
  TraceResponse,
} from "@/lib/api";

interface RepositoryData {
  metadata: RepositoryMetadata;
  files: SourceFile[];
  symbols: Symbol[];
  graph: Graph;
}

function getErrorMessage(error: unknown): string {
  return error instanceof Error ? error.message : "An unexpected error occurred.";
}

function formatDuration(seconds: number): string {
  return seconds < 10 ? `${seconds.toFixed(1)}s` : `${Math.round(seconds)}s`;
}

function formatAge(timestamp: string): string {
  const elapsed = Math.max(0, Date.now() - new Date(timestamp).getTime());
  const minutes = Math.floor(elapsed / 60_000);
  if (minutes < 1) return "just now";
  if (minutes < 60) return `${minutes}m ago`;
  const hours = Math.floor(minutes / 60);
  if (hours < 24) return `${hours}h ago`;
  return `${Math.floor(hours / 24)}d ago`;
}

function TraceBranch({ node, depth = 0 }: { node: TraceNode; depth?: number }) {
  return (
    <li className="trace-branch">
      <div className="trace-line" style={{ "--trace-depth": depth } as React.CSSProperties}>
        <span className={`trace-status trace-status-${node.confidence}`} />
        <span className="trace-name">{node.qualified_name}</span>
        <span className="trace-location">
          {node.file}
          {node.definition_line ? `:${node.definition_line}` : ""}
        </span>
        {node.stop_reason && <span className="trace-stop">{node.stop_reason}</span>}
      </div>
      {node.children.length > 0 && (
        <ul className="trace-children">
          {node.children.map((child, index) => (
            <TraceBranch
              depth={depth + 1}
              key={`${child.file}:${child.qualified_name}:${child.call_line ?? index}`}
              node={child}
            />
          ))}
        </ul>
      )}
    </li>
  );
}

function Icon({ name }: { name: string }) {
  const paths: Record<string, string> = {
    files: "M5 3.5h9l5 5V20H5z M14 3.5V9h5 M8 13h8 M8 16h8",
    functions: "M12 3l8 4.5v9L12 21l-8-4.5v-9z M8.5 9.5l7 5 M15.5 9.5l-7 5",
    dependencies: "M12 4v5m0 6v5M4.5 8l4.2 2.5m6.6 3 4.2 2.5M19.5 8l-4.2 2.5m-6.6 3L4.5 16",
    time: "M12 3a9 9 0 1 0 0 18 9 9 0 0 0 0-18zm0 4v5l3 2",
    graph: "M5 18V9m7 9V4m7 14v-6M3 18h18",
    search: "M10.5 4a6.5 6.5 0 1 0 0 13 6.5 6.5 0 0 0 0-13zm5 11 4 4",
    trace: "M4 6h5l3 6h8m-4-4 4 4-4 4M4 18h5l2-4",
    layers: "m12 3 9 5-9 5-9-5 9-5zm-9 9 9 5 9-5m-18 5 9 5 9-5",
    sparkle: "m12 3 1.7 5.3L19 10l-5.3 1.7L12 17l-1.7-5.3L5 10l5.3-1.7L12 3zm7 12 .8 2.2L22 18l-2.2.8L19 21l-.8-2.2L16 18l2.2-.8L19 15z",
    check: "m5 12 4 4L19 6",
  };
  return (
    <svg aria-hidden="true" className="icon" fill="none" viewBox="0 0 24 24">
      <path d={paths[name] ?? paths.graph} stroke="currentColor" strokeLinecap="round" strokeLinejoin="round" strokeWidth="1.7" />
    </svg>
  );
}

export default function Home() {
  const [repositories, setRepositories] = useState<RepositoryMetadata[]>([]);
  const [repositoryData, setRepositoryData] = useState<RepositoryData | null>(null);
  const [url, setUrl] = useState("");
  const [selectedFile, setSelectedFile] = useState<string | null>(null);
  const [trace, setTrace] = useState<TraceResponse | null>(null);
  const [tracing, setTracing] = useState<string | null>(null);
  const [loadingList, setLoadingList] = useState(true);
  const [analyzing, setAnalyzing] = useState(false);
  const [loadingRepository, setLoadingRepository] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [listError, setListError] = useState<string | null>(null);
  const [notice, setNotice] = useState<string | null>(null);
  const [graphMode, setGraphMode] = useState<"files" | "modules">("files");
  const [activeSection, setActiveSection] = useState("Overview");

  const selectFile = useCallback((path: string) => {
    setSelectedFile(path);
    setTrace(null);
    setActiveSection("Overview");
    setNotice(null);
  }, []);

  const loadRepositories = useCallback(async () => {
    setLoadingList(true);
    setListError(null);
    try {
      setRepositories(await requestJson<RepositoryMetadata[]>("/repositories"));
    } catch (caught) {
      setListError(getErrorMessage(caught));
    } finally {
      setLoadingList(false);
    }
  }, []);

  const openRepository = useCallback(async (metadata: RepositoryMetadata) => {
    setLoadingRepository(true);
    setError(null);
    setSelectedFile(null);
    setTrace(null);
    setNotice(null);
    try {
      const id = encodeURIComponent(metadata.id);
      const [files, symbols, graph] = await Promise.all([
        requestJson<SourceFile[]>(`/repositories/${id}/files`),
        requestJson<Symbol[]>(`/repositories/${id}/symbols`),
        requestJson<Graph>(`/repositories/${id}/graph`),
      ]);
      setRepositoryData({ metadata, files, symbols, graph });
    } catch (caught) {
      setRepositoryData(null);
      setError(getErrorMessage(caught));
    } finally {
      setLoadingRepository(false);
    }
  }, []);

  useEffect(() => {
    void loadRepositories();
  }, [loadRepositories]);

  useEffect(() => {
    if (!repositoryData && !loadingList && repositories.length > 0) {
      const latest = [...repositories].sort(
        (a, b) => Date.parse(b.created_at) - Date.parse(a.created_at),
      )[0];
      void openRepository(latest);
    }
  }, [loadingList, openRepository, repositories, repositoryData]);

  const analyze = async (event: FormEvent<HTMLFormElement>) => {
    event.preventDefault();
    if (!url.trim() || analyzing) return;
    setAnalyzing(true);
    setError(null);
    try {
      const metadata = await requestJson<RepositoryMetadata>("/repositories", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ url: url.trim() }),
      });
      setRepositories(await requestJson<RepositoryMetadata[]>("/repositories"));
      setUrl("");
      await openRepository(metadata);
    } catch (caught) {
      setError(getErrorMessage(caught));
    } finally {
      setAnalyzing(false);
    }
  };

  const symbolsByFile = useMemo(() => {
    const map = new Map<string, Symbol[]>();
    for (const symbol of repositoryData?.symbols ?? []) {
      if (symbol.kind === "function" || symbol.kind === "method") {
        map.set(symbol.path, [...(map.get(symbol.path) ?? []), symbol]);
      }
    }
    return map;
  }, [repositoryData]);

  const runTrace = useCallback(async (symbol: Symbol) => {
    if (!repositoryData) return;
    setTracing(`${symbol.path}:${symbol.qualified_name}`);
    setTrace(null);
    setError(null);
    setActiveSection("Execution Flow");
    try {
      const id = encodeURIComponent(repositoryData.metadata.id);
      const query = new URLSearchParams({
        path: symbol.path,
        symbol: symbol.qualified_name,
      });
      setTrace(await requestJson<TraceResponse>(`/repositories/${id}/trace?${query}`));
    } catch (caught) {
      setError(getErrorMessage(caught));
    } finally {
      setTracing(null);
    }
  }, [repositoryData]);

  const latestRepositories = useMemo(
    () =>
      [...repositories]
        .sort((a, b) => Date.parse(b.created_at) - Date.parse(a.created_at))
        .slice(0, 4),
    [repositories],
  );
  const functionCount =
    repositoryData?.symbols.filter(
      (symbol) => symbol.kind === "function" || symbol.kind === "method",
    ).length ?? 0;
  const mostImported = repositoryData?.graph.nodes.reduce<
    { id: string; count: number } | null
  >((best, node) => (node.in_degree > (best?.count ?? 0)
    ? { id: node.id, count: node.in_degree }
    : best), null);
  const selectedSymbols = selectedFile ? symbolsByFile.get(selectedFile) ?? [] : [];

  const startTrace = (symbol?: Symbol) => {
    const first = symbol ?? (selectedFile
      ? selectedSymbols[0]
      : repositoryData?.symbols.find(
          (item) => item.kind === "function" || item.kind === "method",
        ));
    if (first) void runTrace(first);
    else setNotice("No functions are available to trace in this repository.");
  };

  const navigate = (section: string) => {
    setActiveSection(section);
    if (section === "Overview") {
      setGraphMode("files");
      return;
    }
    if (section === "Dependency Graph") {
      setGraphMode("modules");
      document.getElementById("repository-structure")?.scrollIntoView({ behavior: "smooth", block: "center" });
      return;
    }
    if (section === "Execution Flow") {
      startTrace();
      return;
    }
    if (["Code Search", "AI Q&A", "Compare"].includes(section)) {
      setNotice(`${section} is coming soon.`);
    }
  };

  return (
    <main className="app-shell">
      <aside className="sidebar">
        <button
          aria-label="Return to overview"
          className="brand"
          onClick={() => navigate("Overview")}
          type="button"
        >
          <span className="brand-mark">&lt;/&gt;</span>
          <span className="brand-copy">
            <strong>RepoLens</strong>
            <small>Codebase Intelligence</small>
          </span>
        </button>

        <nav aria-label="Main navigation" className="main-nav">
          {[
            ["Overview", "graph"],
            ["Dependency Graph", "dependencies"],
            ["Execution Flow", "trace"],
            ["Code Search", "search"],
            ["AI Q&A", "sparkle"],
            ["Compare", "layers"],
          ].map(([label, icon]) => (
            <button
              aria-current={activeSection === label ? "page" : undefined}
              className={`nav-item ${activeSection === label ? "is-active" : ""}`}
              key={label}
              onClick={() => navigate(label)}
              type="button"
            >
              <Icon name={icon} />
              <span>{label}</span>
              {["Code Search", "AI Q&A", "Compare"].includes(label) && (
                <span className="nav-coming-soon">Coming soon</span>
              )}
            </button>
          ))}
        </nav>

        <div className="sidebar-bottom">
          <div className="sidebar-divider" />
          <button
            className={`nav-item ${activeSection === "Settings" ? "is-active" : ""}`}
            onClick={() => {
              setActiveSection("Settings");
              setNotice("Settings are coming soon.");
            }}
            type="button"
          >
            <span aria-hidden="true" className="settings-icon">⚙</span>
            <span>Settings</span>
          </button>
          <div className="sidebar-note">
            <span className="github-mark" aria-hidden="true">◉</span>
            <p>Built for developers.<br />Powered by deep code understanding.</p>
          </div>
        </div>
      </aside>

      <div className="main-content">
        <header className="welcome">
          <div>
            <h1>Welcome to <span>RepoLens</span> <span aria-hidden="true">👋</span></h1>
            <p>Paste a GitHub repository URL and explore its entire codebase like never before.</p>
          </div>
          <div className="user-avatar" aria-label="User profile">SV</div>
        </header>

        <form className="analyze-form" onSubmit={analyze}>
          <label className="sr-only" htmlFor="repository-url">
            Public GitHub repository URL
          </label>
          <Icon name="graph" />
          <input
            autoComplete="url"
            id="repository-url"
            onChange={(event) => setUrl(event.target.value)}
            placeholder="https://github.com/owner/repo"
            type="url"
            value={url}
          />
          <button className="primary-button" disabled={analyzing || !url.trim()}>
            <Icon name="sparkle" />
            {analyzing ? "Analyzing…" : "Analyze"}
            <span aria-hidden="true">→</span>
          </button>
        </form>

        {error && <p className="error-message" role="alert">{error}</p>}
        {listError && (
          <div className="error-block" role="alert">
            <p className="error-message">{listError}</p>
            <button className="text-button" onClick={() => void loadRepositories()} type="button">
              Retry
            </button>
          </div>
        )}
        {notice && (
          <div className="notice-message" role="status">
            <span>{notice}</span>
            <button aria-label="Dismiss message" onClick={() => setNotice(null)} type="button">×</button>
          </div>
        )}

        <section aria-label="Repository statistics" className="stat-grid">
          {[
            { label: "Files", value: repositoryData?.metadata.python_files ?? "—", icon: "files", tone: "neutral" },
            { label: "Functions", value: repositoryData ? functionCount : "—", icon: "functions", tone: "green" },
            { label: "Dependencies", value: repositoryData?.metadata.import_count ?? "—", icon: "dependencies", tone: "purple" },
            { label: "Analysis Time", value: repositoryData ? formatDuration(repositoryData.metadata.analysis_time_seconds) : "—", icon: "time", tone: "amber" },
          ].map((stat) => (
            <article className="stat-card" key={stat.label}>
              <span className={`stat-icon stat-icon-${stat.tone}`}><Icon name={stat.icon} /></span>
              <span className="stat-copy">
                <strong>{stat.value}</strong>
                <small>{stat.label}</small>
              </span>
            </article>
          ))}
        </section>

        {loadingRepository && <p className="loading-message">Loading repository structure…</p>}

        <section aria-label="Repository overview" className="overview-grid">
          <article aria-label="Repository structure" className="panel graph-panel" id="repository-structure">
            <div className="panel-heading">
              <div className="panel-title"><Icon name="dependencies" /><h2>Repository Structure</h2></div>
              {repositoryData && <span className="panel-subtitle">{repositoryData.metadata.owner}/{repositoryData.metadata.name}</span>}
            </div>
            <GraphView
              files={repositoryData?.files ?? []}
              graph={repositoryData?.graph ?? { nodes: [], edges: [], circular_dependencies: [] }}
              mode={graphMode}
              onModeChange={setGraphMode}
              onSelectFile={selectFile}
              repositoryName={repositoryData?.metadata.name ?? "Repository"}
            />
          </article>

          <div className="insights-column">
            <article className="panel insights-panel">
              <div className="panel-heading">
                <div className="panel-title"><span className="bulb-icon">♧</span><h2>Key Insights</h2></div>
                {repositoryData && (
                  <span className="insight-count">
                    {repositoryData.graph.circular_dependencies.length} cycles
                  </span>
                )}
              </div>
              {repositoryData ? (
                <div className="insight-list">
                  <div className="insight-row">
                    <span className={`insight-icon ${repositoryData.graph.circular_dependencies.length ? "insight-warn" : "insight-good"}`}>
                      <Icon name={repositoryData.graph.circular_dependencies.length ? "dependencies" : "check"} />
                    </span>
                    <div>
                      <strong>
                        {repositoryData.graph.circular_dependencies.length
                          ? `${repositoryData.graph.circular_dependencies.length} circular ${repositoryData.graph.circular_dependencies.length === 1 ? "dependency" : "dependencies"} detected`
                          : "No circular dependencies detected"}
                      </strong>
                      <small>
                        {repositoryData.graph.circular_dependencies[0]?.join(" ↔ ") ?? "Your analyzed modules have no import cycles."}
                      </small>
                    </div>
                  </div>
                  <div className="insight-row">
                    <span className="insight-icon insight-blue"><Icon name="dependencies" /></span>
                    <div>
                      <strong>
                        {mostImported && mostImported.count > 0
                          ? `${mostImported.id} is imported by ${mostImported.count} ${mostImported.count === 1 ? "module" : "modules"}`
                          : "No internal imports detected"}
                      </strong>
                      <small>
                        {repositoryData.graph.edges.length} resolved internal import links across {repositoryData.graph.nodes.length} files.
                      </small>
                    </div>
                  </div>
                  <div className="insight-row">
                    <span className="insight-icon insight-purple"><Icon name="graph" /></span>
                    <div>
                      <strong>{repositoryData.metadata.import_count} import statements analyzed</strong>
                      <small>
                        {repositoryData.metadata.calls_truncated
                          ? "Some execution calls were omitted after reaching the analysis limit."
                          : "Counts come from imports parsed from repository files."}
                      </small>
                    </div>
                  </div>
                </div>
              ) : (
                <p className="empty-panel-text">Analyze or select a repository to see import and cycle insights.</p>
              )}
            </article>

            <article className="panel actions-panel">
              <div className="panel-heading">
                <div className="panel-title"><span className="bolt-icon">ϟ</span><h2>Quick Actions</h2></div>
              </div>
              <div className="quick-actions">
                <button onClick={() => navigate("AI Q&A")} type="button">
                  <Icon name="sparkle" /><span>Ask about this repo</span><small>Coming soon</small>
                </button>
                <button onClick={() => navigate("Code Search")} type="button">
                  <Icon name="search" /><span>Find a function</span><small>Coming soon</small>
                </button>
                <button disabled={!repositoryData || functionCount === 0} onClick={() => startTrace()} type="button">
                  <Icon name="trace" /><span>Trace execution flow</span>
                </button>
                <button onClick={() => {
                  setGraphMode("modules");
                  setActiveSection("Dependency Graph");
                  document.getElementById("repository-structure")?.scrollIntoView({ behavior: "smooth", block: "center" });
                }} type="button">
                  <Icon name="layers" /><span>View architecture</span>
                </button>
              </div>
            </article>

            {selectedFile && (
              <article className="panel file-detail-panel">
                <div className="panel-heading">
                  <div className="panel-title"><Icon name="files" /><h2>File Functions</h2></div>
                  <button
                    aria-label="Close file details"
                    className="close-button"
                    onClick={() => {
                      setSelectedFile(null);
                      setTrace(null);
                    }}
                    type="button"
                  >×</button>
                </div>
                <p className="selected-file-path" title={selectedFile}>{selectedFile}</p>
                <div className="function-list">
                  {selectedSymbols.length ? selectedSymbols.map((symbol) => (
                    <button
                      className="function-row"
                      disabled={tracing !== null}
                      key={`${symbol.qualified_name}:${symbol.start_line}`}
                      onClick={() => void runTrace(symbol)}
                      type="button"
                    >
                      <span className="function-symbol">ƒ</span>
                      <span className="function-name">{symbol.qualified_name}</span>
                      <span className="function-line">:{symbol.start_line}</span>
                      <span className="trace-button-label">
                        {tracing === `${symbol.path}:${symbol.qualified_name}` ? "Tracing…" : "Trace →"}
                      </span>
                    </button>
                  )) : <p className="empty-panel-text">No functions found in this file.</p>}
                </div>
                {trace && (
                  <div aria-live="polite" className="trace-result">
                    <div className="trace-result-heading">
                      <strong>Execution Trace</strong>
                      <span>{trace.node_count} nodes{trace.truncated ? " · truncated" : ""}</span>
                    </div>
                    <ul className="trace-tree"><TraceBranch node={trace.root} /></ul>
                  </div>
                )}
              </article>
            )}
          </div>
        </section>

        <section aria-label="Recent analysis" className="panel recent-panel">
          <div className="panel-heading">
            <div className="panel-title"><span className="recent-icon">◷</span><h2>Recent Analysis</h2></div>
            {repositories.length > 4 && <span className="panel-subtitle">{repositories.length} repositories</span>}
          </div>
          {loadingList ? (
            <p className="empty-panel-text">Loading analyzed repositories…</p>
          ) : latestRepositories.length ? (
            <div className="recent-list">
              {latestRepositories.map((repository) => (
                <button
                  className={`recent-row ${repositoryData?.metadata.id === repository.id ? "is-current" : ""}`}
                  key={repository.id}
                  onClick={() => void openRepository(repository)}
                  type="button"
                >
                  <span className="recent-repo-icon">⌘</span>
                  <span className="recent-repo-name">
                    <strong>{repository.owner}/{repository.name}</strong>
                    <small>Analyzed {formatAge(repository.created_at)} · {repository.python_files} files</small>
                  </span>
                  <span className="recent-time">{formatDuration(repository.analysis_time_seconds)}</span>
                  <span className="recent-open">View Report <b aria-hidden="true">→</b></span>
                </button>
              ))}
            </div>
          ) : (
            <p className="empty-panel-text">No repositories analyzed yet. Paste a GitHub URL above to get started.</p>
          )}
        </section>
      </div>
    </main>
  );
}
