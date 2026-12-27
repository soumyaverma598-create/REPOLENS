"use client";

import { FormEvent, useCallback, useEffect, useMemo, useRef, useState } from "react";
import Logo from "@/components/Logo";
import GraphView from "../GraphView";
import {
  AIResponse,
  ArchitectureEndpointDetail,
  ArchitectureEndpointPage,
  ArchitectureSummary,
  CodeHealthFinding,
  CodeHealthReport,
  Graph,
  ImpactAnalysisResponse,
  ImpactComponent,
  ImpactComponentPage,
  ImpactPath,
  ImportStatement,
  ApiError,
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
  imports: ImportStatement[];
  graph: Graph;
}

type SearchResult =
  | { kind: "file"; name: string; path: string; line: number }
  | { kind: "symbol"; name: string; path: string; line: number; symbol: Symbol };

interface AnalysisError {
  kind: "request" | "no-python";
  title: string;
  explanation: string;
  nextStep: string;
  retryable: boolean;
}

const NO_PYTHON_FILES_ERROR: AnalysisError = {
  kind: "no-python",
  title: "No Python files found",
  explanation: "This repository contains no Python files for RepoLens to analyze.",
  nextStep: "Choose a GitHub repository that contains Python source files.",
  retryable: false,
};

function getAnalysisError(error: unknown): AnalysisError {
  if (!(error instanceof ApiError)) {
    return {
      kind: "request",
      title: "Unexpected analysis error",
      explanation: "RepoLens could not complete the analysis.",
      nextStep: "Try again in a moment. If the problem persists, contact the administrator.",
      retryable: false,
    };
  }

  const detail = error.message.trim();
  const withDetail = (fallback: string) =>
    detail && !detail.startsWith("Request failed (") ? detail : fallback;

  if (error.status === null) {
    return {
      kind: "request",
      title: "Could not reach RepoLens",
      explanation: "The server may be waking up.",
      nextStep: "Wait a minute, then retry.",
      retryable: true,
    };
  }

  switch (error.status) {
    case 422:
      return {
        kind: "request",
        title: "Invalid GitHub URL",
        explanation: withDetail("Enter a URL in the format https://github.com/owner/repo."),
        nextStep: "Check the repository URL and try again.",
        retryable: false,
      };
    case 502:
      return {
        kind: "request",
        title: "Repository could not be cloned",
        explanation: withDetail("RepoLens could not access the repository."),
        nextStep: "Confirm that it exists and is public, then retry.",
        retryable: true,
      };
    case 413:
      return {
        kind: "request",
        title: "Repository is too large",
        explanation: withDetail("The repository exceeds RepoLens analysis limits."),
        nextStep: "Try a smaller repository.",
        retryable: false,
      };
    case 504:
      return {
        kind: "request",
        title: "Analysis timed out",
        explanation: withDetail("The repository took too long to clone or analyze."),
        nextStep: "Retry, or try a smaller repository if it times out again.",
        retryable: true,
      };
    case 429:
      return {
        kind: "request",
        title: "RepoLens is busy",
        explanation: withDetail("Too many analyses are running right now."),
        nextStep: "Wait a moment, then retry.",
        retryable: true,
      };
    case 409:
      return {
        kind: "request",
        title: "Repository storage is full",
        explanation: withDetail("RepoLens has reached its saved-repository limit."),
        nextStep: "Free a repository slot, then try again.",
        retryable: false,
      };
    case 500:
      return {
        kind: "request",
        title: "Unexpected analysis error",
        explanation: detail === "Git is not available on the server"
          ? "Git is not available on the server."
          : "RepoLens could not complete the analysis due to a server error.",
        nextStep: "Retry in a moment. If the problem persists, contact the administrator.",
        retryable: true,
      };
    default:
      return {
        kind: "request",
        title: "Analysis request failed",
        explanation: "RepoLens could not complete the analysis.",
        nextStep: "Check the repository URL and try again.",
        retryable: false,
      };
  }
}

function getErrorMessage(error: unknown): string {
  return error instanceof Error ? error.message : "An unexpected error occurred.";
}

function sourceUrl(metadata: RepositoryMetadata, path: string, line: number): string {
  const encodedPath = path.split("/").map(encodeURIComponent).join("/");
  return `${metadata.url}/blob/${metadata.commit_sha}/${encodedPath}#L${line}`;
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

function AIAnswerPanel({
  title,
  response,
  metadata,
}: {
  title: string;
  response: AIResponse;
  metadata: RepositoryMetadata;
}) {
  return (
    <article aria-label={title} className="panel ai-output-panel">
      <div className="panel-heading">
        <div className="panel-title"><Icon name="sparkle" /><h2>{title}</h2></div>
        <span className="ai-generated-label">AI-generated</span>
      </div>
      <p className="ai-answer">{response.answer}</p>
      {response.citations.length > 0 && (
        <ul className="ai-citations">
          {response.citations.map((citation) => (
            <li key={`${citation.path}:${citation.line}`}>
              <a
                href={sourceUrl(metadata, citation.path, citation.line)}
                rel="noreferrer"
                target="_blank"
              >
                {citation.path}:{citation.line} ↗
              </a>
            </li>
          ))}
        </ul>
      )}
    </article>
  );
}

function CodeHealthFindingCard({
  finding,
  metadata,
}: {
  finding: CodeHealthFinding;
  metadata: RepositoryMetadata;
}) {
  const threshold = finding.comparison === "greater_than"
    ? `> ${finding.threshold}`
    : `at least ${finding.threshold}`;
  return (
    <article className="panel code-health-finding">
      <div className="code-health-finding-heading">
        <div>
          <h3>{finding.title}</h3>
          <p>{finding.subject}</p>
          <small>{finding.subject_path}</small>
        </div>
        <span className="code-health-value">{finding.value}</span>
      </div>
      <p className="code-health-threshold">
        Value: <strong>{finding.value}</strong>
        <span aria-hidden="true"> · </span>
        Threshold: <strong>{threshold}</strong>
      </p>
      <a
        className="code-health-location"
        href={sourceUrl(metadata, finding.path, finding.line)}
        rel="noreferrer"
        target="_blank"
      >
        Evidence: {finding.path}:{finding.line} ↗
      </a>
      {finding.related.length > 0 && (
        <ul className="code-health-related">
          {finding.related.map((location) => (
            <li key={`${location.path}:${location.line}:${location.label ?? ""}`}>
              <a
                href={sourceUrl(metadata, location.path, location.line)}
                rel="noreferrer"
                target="_blank"
              >
                {location.label ?? location.path}:{location.line} ↗
              </a>
            </li>
          ))}
        </ul>
      )}
    </article>
  );
}

function ImpactPathList({
  title,
  paths,
}: {
  title: string;
  paths: ImpactPath[];
}) {
  return (
    <article className="panel impact-list-panel">
      <div className="panel-heading">
        <div className="panel-title"><h3>{title}</h3></div>
        <span className="panel-subtitle">{paths.length}</span>
      </div>
      {paths.length === 0 ? (
        <p className="empty-panel-text">No {title.toLocaleLowerCase()} found.</p>
      ) : (
        <ul className="impact-path-list">
          {paths.map((path) => (
            <li key={`${path.component.id}:${path.depth}`}>
              <div className="impact-path-heading">
                <span className={`impact-confidence impact-confidence-${path.confidence}`}>
                  {path.confidence}
                </span>
                <strong>{path.component.qualified_name || path.component.name}</strong>
                <small>depth {path.depth}</small>
              </div>
              <a href={path.component.source_url} rel="noreferrer" target="_blank">
                {path.component.path}:{path.component.line} ↗
              </a>
            </li>
          ))}
        </ul>
      )}
    </article>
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
    health: "M3 12h4l2.2-6 4.1 12 2.2-6H21",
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
  const [searchQuery, setSearchQuery] = useState("");
  const [searchSelection, setSearchSelection] = useState<SearchResult | null>(null);
  const [compareIds, setCompareIds] = useState<[string, string]>(["", ""]);
  const [compareData, setCompareData] = useState<RepositoryData[] | null>(null);
  const [compareLoading, setCompareLoading] = useState(false);
  const [compareError, setCompareError] = useState<string | null>(null);
  const [insights, setInsights] = useState<AIResponse | null>(null);
  const [generatingInsights, setGeneratingInsights] = useState(false);
  const [question, setQuestion] = useState("");
  const [answer, setAnswer] = useState<AIResponse | null>(null);
  const [askingQuestion, setAskingQuestion] = useState(false);
  const [aiError, setAIError] = useState<string | null>(null);
  const [codeHealth, setCodeHealth] = useState<CodeHealthReport | null>(null);
  const [codeHealthLoading, setCodeHealthLoading] = useState(false);
  const [codeHealthError, setCodeHealthError] = useState<string | null>(null);
  const [architectureSummary, setArchitectureSummary] = useState<ArchitectureSummary | null>(null);
  const [architecturePage, setArchitecturePage] = useState<ArchitectureEndpointPage | null>(null);
  const [architectureDetail, setArchitectureDetail] = useState<ArchitectureEndpointDetail | null>(null);
  const [architectureLoading, setArchitectureLoading] = useState(false);
  const [architectureError, setArchitectureError] = useState<string | null>(null);
  const [architectureMethod, setArchitectureMethod] = useState("");
  const [architectureText, setArchitectureText] = useState("");
  const [architectureOffset, setArchitectureOffset] = useState(0);
  const [impactComponents, setImpactComponents] = useState<ImpactComponentPage | null>(null);
  const [impactComponentQuery, setImpactComponentQuery] = useState("");
  const [impactComponent, setImpactComponent] = useState<ImpactComponent | null>(null);
  const [impactSimulation, setImpactSimulation] = useState<
    "delete" | "rename" | "move" | "change_parameters" | "modify"
  >("delete");
  const [impactSignature, setImpactSignature] = useState("");
  const [impactReport, setImpactReport] = useState<ImpactAnalysisResponse | null>(null);
  const [impactLoading, setImpactLoading] = useState(false);
  const [impactError, setImpactError] = useState<string | null>(null);
  const [trace, setTrace] = useState<TraceResponse | null>(null);
  const [tracing, setTracing] = useState<string | null>(null);
  const [loadingList, setLoadingList] = useState(true);
  const [analyzing, setAnalyzing] = useState(false);
  const [loadingRepository, setLoadingRepository] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [analysisError, setAnalysisError] = useState<AnalysisError | null>(null);
  const [listError, setListError] = useState<string | null>(null);
  const [notice, setNotice] = useState<string | null>(null);
  const [graphMode, setGraphMode] = useState<"files" | "modules">("files");
  const [activeSection, setActiveSection] = useState("Overview");
  const initialRepositoryRequested = useRef(false);
  const unparsedFileCount = repositoryData?.files.filter((file) => !file.parsed).length ?? 0;

  const loadRepositoryData = useCallback(async (metadata: RepositoryMetadata): Promise<RepositoryData> => {
    const id = encodeURIComponent(metadata.id);
    const [files, symbols, imports, graph] = await Promise.all([
      requestJson<SourceFile[]>(`/repositories/${id}/files`),
      requestJson<Symbol[]>(`/repositories/${id}/symbols`),
      requestJson<ImportStatement[]>(`/repositories/${id}/imports`),
      requestJson<Graph>(`/repositories/${id}/graph`),
    ]);
    return { metadata, files, symbols, imports, graph };
  }, []);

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

  const openRepository = useCallback(async (metadata: RepositoryMetadata): Promise<boolean> => {
    if (metadata.python_files === 0) {
      setRepositoryData(null);
      setLoadingRepository(false);
      setError(null);
      setAnalysisError(NO_PYTHON_FILES_ERROR);
      setActiveSection("Overview");
      return false;
    }

    setLoadingRepository(true);
    setError(null);
    setAnalysisError(null);
    setSelectedFile(null);
    setTrace(null);
    setSearchSelection(null);
    setInsights(null);
    setAnswer(null);
    setAIError(null);
    setCodeHealth(null);
    setCodeHealthError(null);
    setImpactComponents(null);
    setImpactComponent(null);
    setImpactComponentQuery("");
    setImpactSignature("");
    setImpactReport(null);
    setImpactError(null);
    setNotice(null);
    try {
      setRepositoryData(await loadRepositoryData(metadata));
      return true;
    } catch (caught) {
      setRepositoryData(null);
      setError(getErrorMessage(caught));
      return false;
    } finally {
      setLoadingRepository(false);
    }
  }, [loadRepositoryData]);

  const generateInsights = async () => {
    if (!repositoryData || generatingInsights) return;
    setGeneratingInsights(true);
    setAIError(null);
    setInsights(null);
    try {
      const id = encodeURIComponent(repositoryData.metadata.id);
      setInsights(await requestJson<AIResponse>(`/repositories/${id}/insights`, {
        method: "POST",
      }));
    } catch (caught) {
      setAIError(getErrorMessage(caught));
    } finally {
      setGeneratingInsights(false);
    }
  };

  const submitQuestion = async (event: FormEvent<HTMLFormElement>) => {
    event.preventDefault();
    if (!repositoryData || !question.trim() || askingQuestion) return;
    setAskingQuestion(true);
    setAIError(null);
    setAnswer(null);
    try {
      const id = encodeURIComponent(repositoryData.metadata.id);
      setAnswer(await requestJson<AIResponse>(`/repositories/${id}/questions`, {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ question: question.trim() }),
      }));
    } catch (caught) {
      setAIError(getErrorMessage(caught));
    } finally {
      setAskingQuestion(false);
    }
  };

  useEffect(() => {
    void loadRepositories();
  }, [loadRepositories]);

  useEffect(() => {
    if (
      !initialRepositoryRequested.current
      && !repositoryData
      && !loadingList
      && repositories.length > 0
    ) {
      const latest = [...repositories].sort(
        (a, b) => Date.parse(b.created_at) - Date.parse(a.created_at),
      )[0];
      void openRepository(latest);
    }
  }, [loadingList, openRepository, repositories, repositoryData]);

  const analyzeRepository = useCallback(async (
    repositoryUrl: string,
    preserveError = false,
  ) => {
    if (!repositoryUrl.trim() || analyzing) return;
    initialRepositoryRequested.current = true;
    setAnalyzing(true);
    setError(null);
    if (!preserveError) setAnalysisError(null);
    setActiveSection("Overview");
    try {
      let metadata: RepositoryMetadata;
      try {
        metadata = await requestJson<RepositoryMetadata>("/repositories", {
          method: "POST",
          headers: { "Content-Type": "application/json" },
          body: JSON.stringify({ url: repositoryUrl.trim() }),
        });
      } catch (caught) {
        setAnalysisError(getAnalysisError(caught));
        return;
      }

      if (metadata.python_files === 0) {
        setAnalysisError(NO_PYTHON_FILES_ERROR);
        setRepositories((current) => [
          metadata,
          ...current.filter((repository) => repository.id !== metadata.id),
        ]);
        return;
      }

      setAnalysisError(null);
      try {
        setRepositories(await requestJson<RepositoryMetadata[]>("/repositories"));
        setListError(null);
      } catch (caught) {
        setListError(getErrorMessage(caught));
      }
      if (await openRepository(metadata)) setUrl("");
    } finally {
      setAnalyzing(false);
    }
  }, [analyzing, openRepository]);

  useEffect(() => {
    const params = new URLSearchParams(window.location.search);
    const repositoryUrl = params.get("repo");
    if (!repositoryUrl) return;
    initialRepositoryRequested.current = true;
    window.history.replaceState(null, "", "/dashboard");
    setUrl(repositoryUrl);
    void analyzeRepository(repositoryUrl);
  }, [analyzeRepository]);

  useEffect(() => {
    const repositoryId = repositoryData?.metadata.id;
    if (activeSection !== "Code health" || !repositoryId) return undefined;

    let current = true;
    setCodeHealthLoading(true);
    setCodeHealthError(null);
    void requestJson<CodeHealthReport>(
      `/repositories/${encodeURIComponent(repositoryId)}/code-health`,
    )
      .then((report) => {
        if (current) setCodeHealth(report);
      })
      .catch((caught: unknown) => {
        if (current) setCodeHealthError(getErrorMessage(caught));
      })
      .finally(() => {
        if (current) setCodeHealthLoading(false);
      });
    return () => {
      current = false;
    };
  }, [activeSection, repositoryData?.metadata.id]);

  useEffect(() => {
    const repositoryId = repositoryData?.metadata.id;
    if (activeSection !== "API Architecture" || !repositoryId) return undefined;

    let current = true;
    setArchitectureLoading(true);
    setArchitectureError(null);
    setArchitectureDetail(null);
    const query = new URLSearchParams({
      offset: String(architectureOffset),
      limit: "50",
    });
    if (architectureMethod) query.set("method", architectureMethod);
    if (architectureText.trim()) query.set("text", architectureText.trim());
    const id = encodeURIComponent(repositoryId);
    void Promise.all([
      requestJson<ArchitectureSummary>(`/repositories/${id}/architecture/summary`),
      requestJson<ArchitectureEndpointPage>(
        `/repositories/${id}/architecture/endpoints?${query}`,
      ),
    ])
      .then(([summary, page]) => {
        if (current) {
          setArchitectureSummary(summary);
          setArchitecturePage(page);
        }
      })
      .catch((caught: unknown) => {
        if (current) setArchitectureError(getErrorMessage(caught));
      })
      .finally(() => {
        if (current) setArchitectureLoading(false);
      });
    return () => {
      current = false;
    };
  }, [
    activeSection,
    architectureMethod,
    architectureOffset,
    architectureText,
    repositoryData?.metadata.id,
  ]);

  useEffect(() => {
    const repositoryId = repositoryData?.metadata.id;
    if (activeSection !== "Change Impact" || !repositoryId) return undefined;

    let current = true;
    setImpactLoading(true);
    setImpactError(null);
    const query = new URLSearchParams({ limit: "50", offset: "0" });
    if (impactComponentQuery.trim()) query.set("query", impactComponentQuery.trim());
    void requestJson<ImpactComponentPage>(
      `/repositories/${encodeURIComponent(repositoryId)}/impact/components?${query}`,
    )
      .then((page) => {
        if (!current) return;
        setImpactComponents(page);
        setImpactComponent((currentComponent) => {
          if (currentComponent && page.items.some((item) => item.id === currentComponent.id)) {
            return currentComponent;
          }
          return page.items[0] ?? null;
        });
      })
      .catch((caught: unknown) => {
        if (current) setImpactError(getErrorMessage(caught));
      })
      .finally(() => {
        if (current) setImpactLoading(false);
      });
    return () => {
      current = false;
    };
  }, [
    activeSection,
    impactComponentQuery,
    repositoryData?.metadata.id,
  ]);

  const analyze = (event: FormEvent<HTMLFormElement>) => {
    event.preventDefault();
    void analyzeRepository(url);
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
  const searchResults = useMemo(() => {
    const query = searchQuery.trim().toLocaleLowerCase();
    if (!query || !repositoryData) return [];
    const files: SearchResult[] = repositoryData.files
      .filter((file) => file.path.toLocaleLowerCase().includes(query))
      .map((file) => ({
        kind: "file",
        name: file.path.split("/").pop() ?? file.path,
        path: file.path,
        line: 1,
      }));
    const symbols: SearchResult[] = repositoryData.symbols
      .filter((symbol) =>
        `${symbol.name} ${symbol.qualified_name}`.toLocaleLowerCase().includes(query),
      )
      .map((symbol) => ({
        kind: "symbol",
        name: symbol.qualified_name,
        path: symbol.path,
        line: symbol.start_line,
        symbol,
      }));
    return [...symbols, ...files].sort((a, b) =>
      a.name.localeCompare(b.name) || a.path.localeCompare(b.path) || a.line - b.line,
    );
  }, [repositoryData, searchQuery]);

  useEffect(() => {
    if (!repositories.length) return;
    setCompareIds(([first, second]) => {
      const nextFirst = repositories.some((repo) => repo.id === first)
        ? first
        : repositories[0].id;
      const nextSecond = repositories.some((repo) => repo.id === second && repo.id !== nextFirst)
        ? second
        : repositories.find((repo) => repo.id !== nextFirst)?.id ?? "";
      return [nextFirst, nextSecond];
    });
  }, [repositories]);

  useEffect(() => {
    if (activeSection !== "Compare") return;
    const selected = compareIds.map((id) => repositories.find((repo) => repo.id === id));
    const first = selected[0];
    const second = selected[1];
    if (!first || !second || first.id === second.id) {
      setCompareData(null);
      setCompareLoading(false);
      setCompareError(null);
      return;
    }
    let current = true;
    setCompareLoading(true);
    setCompareError(null);
    setCompareData(null);
    Promise.all([loadRepositoryData(first), loadRepositoryData(second)])
      .then((data) => {
        if (current) setCompareData(data);
      })
      .catch((caught: unknown) => {
        if (current) setCompareError(getErrorMessage(caught));
      })
      .finally(() => {
        if (current) setCompareLoading(false);
      });
    return () => {
      current = false;
    };
  }, [activeSection, compareIds, loadRepositoryData, repositories]);

  const startTrace = (symbol?: Symbol) => {
    const first = symbol ?? (selectedFile
      ? selectedSymbols[0]
      : repositoryData?.symbols.find(
          (item) => item.kind === "function" || item.kind === "method",
        ));
    if (first) void runTrace(first);
    else setNotice("No functions are available to trace in this repository.");
  };

  const runImpactAnalysis = async () => {
    if (!repositoryData || !impactComponent || impactLoading) return;
    setImpactLoading(true);
    setImpactError(null);
    setImpactReport(null);
    try {
      const id = encodeURIComponent(repositoryData.metadata.id);
      const body: {
        component_id: string;
        simulation: typeof impactSimulation;
        new_signature?: string;
      } = {
        component_id: impactComponent.id,
        simulation: impactSimulation,
      };
      if (impactSimulation === "change_parameters" && impactSignature.trim()) {
        body.new_signature = impactSignature.trim();
      }
      setImpactReport(await requestJson<ImpactAnalysisResponse>(
        `/repositories/${id}/impact/analyze`,
        {
          method: "POST",
          headers: { "Content-Type": "application/json" },
          body: JSON.stringify(body),
        },
      ));
    } catch (caught) {
      setImpactError(getErrorMessage(caught));
    } finally {
      setImpactLoading(false);
    }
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
    setNotice(null);
  };

  return (
    <main className="app-shell">
      <aside className="sidebar">
        <button
          aria-label="Return to overview, RepoLens"
          className="brand"
          onClick={() => navigate("Overview")}
          type="button"
        >
          <span className="brand-copy">
            <Logo />
            <small>Codebase Intelligence</small>
          </span>
        </button>

        <nav aria-label="Main navigation" className="main-nav">
          {[
            ["Overview", "graph"],
            ["Dependency Graph", "dependencies"],
            ["Execution Flow", "trace"],
            ["API Architecture", "layers"],
            ["Change Impact", "dependencies"],
            ["Code health", "health"],
            ["Code Search", "search"],
            ["AI Q&A", "sparkle"],
            ["Compare", "layers"],
          ].map(([label, icon]) => (
            <button
              aria-label={label}
              aria-current={activeSection === label ? "page" : undefined}
              className={`nav-item ${activeSection === label ? "is-active" : ""}`}
              key={label}
              onClick={() => navigate(label)}
              type="button"
            >
              <Icon name={icon} />
              <span>{label}</span>
            </button>
          ))}
        </nav>

        <div className="sidebar-bottom">
          <div className="sidebar-divider" />
          <div className="sidebar-note">
            <span className="github-mark" aria-hidden="true">◉</span>
            <p>Built for developers.<br />Powered by deep code understanding.</p>
          </div>
        </div>
      </aside>

      <div className="main-content">
        <header className="welcome">
          <div>
            <h1>Welcome to <Logo /> <span aria-hidden="true">👋</span></h1>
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
            Analyze
            <span aria-hidden="true">→</span>
          </button>
        </form>

        {analyzing && (
          <p className="loading-message" role="status">Analyzing repository…</p>
        )}
        {analysisError && analysisError.kind !== "no-python" && (
          <div className="error-block" role="alert">
            <div>
              <p className="error-message">{analysisError.title}</p>
              <p>{analysisError.explanation}</p>
              <p>{analysisError.nextStep}</p>
            </div>
            {analysisError.retryable && (
              <button
                className="text-button"
                disabled={analyzing}
                onClick={() => void analyzeRepository(url, true)}
                type="button"
              >
                Retry
              </button>
            )}
          </div>
        )}
        {error && <p className="error-message" role="alert">{error}</p>}
        {listError && (
          <div className="error-block" role="alert">
            <p className="error-message">{listError}</p>
            <button
              className="text-button"
              disabled={analyzing}
              onClick={() => void loadRepositories()}
              type="button"
            >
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

        {analysisError?.kind === "no-python" ? (
          <section aria-labelledby="no-python-title" className="workspace-page" role="alert">
            <div className="workspace-heading">
              <div>
                <h2 id="no-python-title">{analysisError.title}</h2>
                <p>{analysisError.explanation}</p>
                <p>{analysisError.nextStep}</p>
              </div>
            </div>
          </section>
        ) : activeSection === "API Architecture" ? (
          <section aria-label="API Architecture" className="workspace-page">
            <div className="workspace-heading">
              <div>
                <h2>API Architecture</h2>
                <p>Statically detected API endpoints in the analyzed repository.</p>
              </div>
              {repositoryData && (
                <span className="panel-subtitle">{repositoryData.metadata.owner}/{repositoryData.metadata.name}</span>
              )}
            </div>
            {loadingRepository ? (
              <p className="loading-message" role="status">Loading analyzed repository…</p>
            ) : !repositoryData ? (
              <p className="empty-panel-text">Analyze or select a repository to inspect its API architecture.</p>
            ) : architectureLoading ? (
              <p className="loading-message" role="status">Loading API architecture…</p>
            ) : architectureError ? (
              <p className="error-message" role="alert">{architectureError}</p>
            ) : architectureSummary && architecturePage ? (
              <>
                <article className="panel architecture-summary">
                  <div className="architecture-summary-metrics">
                    <span><strong>{architectureSummary.frameworks.join(", ") || "Unsupported"}</strong> frameworks</span>
                    <span><strong>{architectureSummary.counts.endpoints ?? 0}</strong> endpoints</span>
                  </div>
                  {architectureSummary.warnings.map((warning) => (
                    <p className="architecture-warning" key={warning}>{warning}</p>
                  ))}
                  {!architectureSummary.frameworks.length && (
                    <p className="empty-panel-text">
                      This project does not use a currently supported API framework.
                    </p>
                  )}
                </article>
                <div className="architecture-filters">
                  <label>
                    <span>HTTP method</span>
                    <select
                      onChange={(event) => {
                        setArchitectureOffset(0);
                        setArchitectureMethod(event.target.value);
                      }}
                      value={architectureMethod}
                    >
                      <option value="">All methods</option>
                      {["GET", "POST", "PUT", "PATCH", "DELETE", "OPTIONS", "HEAD", "TRACE", "UNRESOLVED"].map((method) => (
                        <option key={method} value={method === "UNRESOLVED" ? "unresolved" : method}>
                          {method}
                        </option>
                      ))}
                    </select>
                  </label>
                  <label className="architecture-search">
                    <span>Filter endpoints</span>
                    <input
                      onChange={(event) => {
                        setArchitectureOffset(0);
                        setArchitectureText(event.target.value);
                      }}
                      placeholder="Path, handler, or schema…"
                      type="search"
                      value={architectureText}
                    />
                  </label>
                </div>
                {architecturePage.items.length === 0 ? (
                  <p className="empty-panel-text">
                    {architectureSummary.frameworks.length
                      ? "No endpoints match these filters."
                      : "No endpoints are available for this project."}
                  </p>
                ) : (
                  <div className="architecture-layout">
                    <div aria-label="API endpoints" className="architecture-endpoint-list">
                      {architecturePage.items.map((endpoint) => (
                        <button
                          aria-pressed={architectureDetail?.endpoint.id === endpoint.id}
                          className={`architecture-endpoint ${architectureDetail?.endpoint.id === endpoint.id ? "is-selected" : ""}`}
                          key={endpoint.id}
                          onClick={() => {
                            const id = encodeURIComponent(repositoryData.metadata.id);
                            void requestJson<ArchitectureEndpointDetail>(
                              `/repositories/${id}/architecture/endpoints/${encodeURIComponent(endpoint.id)}`,
                            )
                              .then(setArchitectureDetail)
                              .catch((caught: unknown) => setArchitectureError(getErrorMessage(caught)));
                          }}
                          type="button"
                        >
                          <span className={`architecture-method method-${endpoint.method.toLowerCase()}`}>
                            {endpoint.method}
                          </span>
                          <code>{endpoint.path}</code>
                          <small>{endpoint.handler}</small>
                        </button>
                      ))}
                      <div className="architecture-pagination">
                        <button
                          className="text-button"
                          disabled={architecturePage.offset === 0}
                          onClick={() => setArchitectureOffset(Math.max(0, architectureOffset - architecturePage.limit))}
                          type="button"
                        >
                          Previous
                        </button>
                        <span>
                          {architecturePage.total === 0
                            ? "0 endpoints"
                            : `${architecturePage.offset + 1}–${Math.min(architecturePage.offset + architecturePage.items.length, architecturePage.total)} of ${architecturePage.total}`}
                        </span>
                        <button
                          className="text-button"
                          disabled={architecturePage.offset + architecturePage.items.length >= architecturePage.total}
                          onClick={() => setArchitectureOffset(architectureOffset + architecturePage.limit)}
                          type="button"
                        >
                          Next
                        </button>
                      </div>
                    </div>
                    {architectureDetail && (
                      <article className="panel architecture-detail">
                        <div className="panel-heading">
                          <div className="panel-title">
                            <span className={`architecture-method method-${architectureDetail.endpoint.method.toLowerCase()}`}>
                              {architectureDetail.endpoint.method}
                            </span>
                            <h3>{architectureDetail.endpoint.path}</h3>
                          </div>
                        </div>
                        <p><strong>Handler</strong> {architectureDetail.endpoint.handler}</p>
                        <p><strong>Framework</strong> {architectureDetail.endpoint.framework}</p>
                        <p><strong>Authentication</strong> {architectureDetail.endpoint.auth}</p>
                        <p><strong>Parameters</strong> {architectureDetail.endpoint.params.join(", ") || "Not statically identified"}</p>
                        <p><strong>Request model</strong> {architectureDetail.endpoint.request_model ?? "Not statically identified"}</p>
                        <p><strong>Response model</strong> {architectureDetail.endpoint.response_model ?? "Not statically identified"}</p>
                        <a
                          href={sourceUrl(repositoryData.metadata, architectureDetail.endpoint.location.path, architectureDetail.endpoint.location.line)}
                          rel="noreferrer"
                          target="_blank"
                        >
                          Open handler on analyzed commit ↗
                        </a>
                      </article>
                    )}
                  </div>
                )}
              </>
            ) : null}
          </section>
        ) : activeSection === "Change Impact" ? (
          <section aria-label="Change Impact" className="workspace-page">
            <div className="workspace-heading">
              <div>
                <h2>Change Impact</h2>
                <p>Estimate static impact for a selected component or file.</p>
              </div>
              {repositoryData && (
                <span className="panel-subtitle">{repositoryData.metadata.owner}/{repositoryData.metadata.name}</span>
              )}
            </div>
            {loadingRepository ? (
              <p className="loading-message" role="status">Loading analyzed repository…</p>
            ) : !repositoryData ? (
              <p className="empty-panel-text">Analyze or select a repository to run a change impact simulation.</p>
            ) : (
              <>
                <article className="panel impact-controls">
                  <label>
                    <span>Search components</span>
                    <input
                      onChange={(event) => setImpactComponentQuery(event.target.value)}
                      placeholder="Function, class, file, endpoint…"
                      type="search"
                      value={impactComponentQuery}
                    />
                  </label>
                  <label>
                    <span>Component</span>
                    <select
                      onChange={(event) => {
                        setImpactComponent(
                          impactComponents?.items.find((item) => item.id === event.target.value) ?? null,
                        );
                        setImpactReport(null);
                      }}
                      value={impactComponent?.id ?? ""}
                    >
                      {impactComponents?.items.map((item) => (
                        <option key={item.id} value={item.id}>
                          {item.kind}: {item.qualified_name || item.name}
                        </option>
                      ))}
                    </select>
                  </label>
                  <label>
                    <span>Simulation</span>
                    <select
                      onChange={(event) => setImpactSimulation(event.target.value as typeof impactSimulation)}
                      value={impactSimulation}
                    >
                      <option value="delete">Delete</option>
                      <option value="rename">Rename</option>
                      <option value="move">Move</option>
                      <option value="change_parameters">Change parameters</option>
                      <option value="modify">Modify body</option>
                    </select>
                  </label>
                  {impactSimulation === "change_parameters" && (
                    <label>
                      <span>New signature</span>
                      <input
                        onChange={(event) => setImpactSignature(event.target.value)}
                        placeholder="def target(first, *, required):"
                        value={impactSignature}
                      />
                    </label>
                  )}
                  <button
                    className="primary-button impact-run"
                    disabled={!impactComponent || impactLoading}
                    onClick={() => void runImpactAnalysis()}
                    type="button"
                  >
                    {impactLoading ? "Analyzing…" : "Analyze impact"}
                    <span aria-hidden="true">→</span>
                  </button>
                </article>
                {impactError ? (
                  <p className="error-message" role="alert">{impactError}</p>
                ) : impactReport ? (
                  <>
                    <article className="panel impact-score">
                      <div className="impact-score-heading">
                        <div>
                          <span className={`impact-level impact-level-${impactReport.score.level.toLocaleLowerCase()}`}>
                            {impactReport.score.level}
                          </span>
                          <strong>{impactReport.score.score}</strong>
                          <small>impact points</small>
                        </div>
                        {impactReport.truncated && (
                          <p className="impact-truncated">Results are truncated.</p>
                        )}
                      </div>
                      {impactReport.score.incomplete && (
                        <p className="impact-incomplete">
                          Incomplete analysis: {impactReport.score.incomplete_reasons.join(" ")}
                        </p>
                      )}
                      <ul className="impact-score-breakdown">
                        {impactReport.score.items.map((item) => (
                          <li key={item.metric}>
                            <span>{item.metric.replace(/_/g, " ")}</span>
                            <strong>{item.known ? `${item.count ?? 0} × ${item.weight} = ${item.points}` : "unknown"}</strong>
                          </li>
                        ))}
                      </ul>
                      {impactReport.warnings.length > 0 && (
                        <ul className="impact-warnings">
                          {impactReport.warnings.map((warning) => (
                            <li key={warning}>{warning}</li>
                          ))}
                        </ul>
                      )}
                    </article>
                    <div className="impact-lists">
                      <ImpactPathList paths={impactReport.direct} title="Direct" />
                      <ImpactPathList paths={impactReport.indirect} title="Indirect" />
                    </div>
                    <div className="impact-lists impact-lists-three">
                      <article className="panel impact-list-panel">
                        <div className="panel-heading"><div className="panel-title"><h3>Affected endpoints</h3></div></div>
                        {impactReport.endpoints.length === 0 ? (
                          <p className="empty-panel-text">No affected endpoints found.</p>
                        ) : (
                          <ul className="impact-simple-list">
                            {impactReport.endpoints.map((endpoint) => (
                              <li key={endpoint.id}>
                                <span className={`impact-confidence impact-confidence-${endpoint.confidence}`}>{endpoint.confidence}</span>
                                <strong>{endpoint.method} {endpoint.path}</strong>
                                <a href={endpoint.source_url} rel="noreferrer" target="_blank">{endpoint.handler} ↗</a>
                              </li>
                            ))}
                          </ul>
                        )}
                      </article>
                      <article className="panel impact-list-panel">
                        <div className="panel-heading"><div className="panel-title"><h3>Database models</h3></div></div>
                        {impactReport.database.length === 0 ? (
                          <p className="empty-panel-text">No database access found.</p>
                        ) : (
                          <ul className="impact-simple-list">
                            {impactReport.database.map((item, index) => (
                              <li key={`${item.operation}:${item.evidence.path}:${item.evidence.line}:${index}`}>
                                <span className={`impact-confidence impact-confidence-${item.confidence}`}>{item.confidence}</span>
                                <strong>{item.model?.name ?? item.model_name ?? "Unknown model"} · {item.operation} · {item.access}</strong>
                                <a href={item.source_url} rel="noreferrer" target="_blank">{item.evidence.path}:{item.evidence.line} ↗</a>
                              </li>
                            ))}
                          </ul>
                        )}
                      </article>
                      <article className="panel impact-list-panel">
                        <div className="panel-heading"><div className="panel-title"><h3>Related tests</h3></div></div>
                        {impactReport.tests.length === 0 && impactReport.heuristic_tests.length === 0 ? (
                          <p className="empty-panel-text">No related tests found.</p>
                        ) : (
                          <ul className="impact-simple-list">
                            {impactReport.tests.map((test) => (
                              <li key={test.component.id}>
                                <span className={`impact-confidence impact-confidence-${test.confidence}`}>{test.confidence}</span>
                                <strong>{test.component.qualified_name}</strong>
                                <a href={test.source_url} rel="noreferrer" target="_blank">{test.component.path}:{test.component.line} ↗</a>
                              </li>
                            ))}
                            {impactReport.heuristic_tests.map((test) => (
                              <li key={test.id}>
                                <span className="impact-confidence impact-confidence-uncertain">heuristic</span>
                                <strong>{test.name}</strong>
                                <a href={test.source_url} rel="noreferrer" target="_blank">{test.path}:{test.line} ↗</a>
                              </li>
                            ))}
                          </ul>
                        )}
                      </article>
                    </div>
                  </>
                ) : (
                  <p className="empty-panel-text">Select a component and run a simulation.</p>
                )}
              </>
            )}
          </section>
        ) : activeSection === "Code health" ? (
          <section aria-label="Code health" className="workspace-page">
            <div className="workspace-heading">
              <div>
                <h2>Code health</h2>
                <p>Tree-sitter findings and file coupling from the analyzed import graph. No aggregate score.</p>
              </div>
              {repositoryData && (
                <span className="panel-subtitle">{repositoryData.metadata.owner}/{repositoryData.metadata.name}</span>
              )}
            </div>
            {loadingRepository ? (
              <p className="loading-message" role="status">Loading analyzed repository…</p>
            ) : !repositoryData ? (
              <p className="empty-panel-text">Analyze or select a repository to inspect code health.</p>
            ) : codeHealthLoading ? (
              <p className="loading-message" role="status">Measuring code health…</p>
            ) : codeHealthError ? (
              <p className="error-message" role="alert">{codeHealthError}</p>
            ) : codeHealth ? (
              <>
                <article className="panel code-health-summary">
                  <p>
                    Thresholds: complexity &gt; {codeHealth.thresholds.cyclomatic_complexity};
                    function length &gt; {codeHealth.thresholds.long_function_lines} lines;
                    incoming/outgoing file coupling &gt; {codeHealth.thresholds.incoming_coupling}/{codeHealth.thresholds.outgoing_coupling};
                    cycles with at least {codeHealth.thresholds.circular_min_files} files;
                    duplicates with at least {codeHealth.thresholds.duplicate_min_functions} functions and {codeHealth.thresholds.duplicate_min_statements} statements.
                  </p>
                  <small>
                    Analyzed {codeHealth.analyzed_functions} functions in {codeHealth.analyzed_files} files · {codeHealth.findings.length} findings
                  </small>
                  {codeHealth.truncated && (
                    <p className="code-health-truncated" role="status">
                      Results are capped; some function metrics or findings may be omitted.
                    </p>
                  )}
                </article>
                {codeHealth.findings.length === 0 ? (
                  <p className="empty-panel-text">No configured code health thresholds were exceeded.</p>
                ) : (
                  <div className="code-health-findings">
                    {codeHealth.findings.map((finding, index) => (
                      <CodeHealthFindingCard
                        finding={finding}
                        key={`${finding.rule}:${finding.path}:${finding.line}:${index}`}
                        metadata={repositoryData.metadata}
                      />
                    ))}
                  </div>
                )}
              </>
            ) : null}
          </section>
        ) : activeSection === "Code Search" ? (
          <section aria-label="Code Search" className="workspace-page">
            <div className="workspace-heading">
              <div>
                <h2>Code Search</h2>
                <p>Find files, functions, classes, and methods in the selected analyzed repository.</p>
              </div>
              {repositoryData && (
                <span className="panel-subtitle">{repositoryData.metadata.owner}/{repositoryData.metadata.name}</span>
              )}
            </div>
            <label className="search-box">
              <Icon name="search" />
              <span className="sr-only">Search names</span>
              <input
                onChange={(event) => {
                  setSearchQuery(event.target.value);
                  setSearchSelection(null);
                }}
                placeholder="Search file or symbol names…"
                type="search"
                value={searchQuery}
              />
            </label>
            {loadingRepository ? (
              <p className="empty-panel-text" role="status">Loading analyzed repository…</p>
            ) : !repositoryData ? (
              <p className="empty-panel-text">Analyze or select a repository before searching.</p>
            ) : !searchQuery.trim() ? (
              <p className="empty-panel-text">Enter a name to search this repository&rsquo;s analyzed files and symbols.</p>
            ) : (
              <div className="search-results">
                <p className="result-count">{searchResults.length} results</p>
                {searchResults.length ? searchResults.map((result) => (
                  <button
                    aria-pressed={searchSelection === result}
                    className={`search-result ${searchSelection === result ? "is-selected" : ""}`}
                    key={`${result.kind}:${result.path}:${result.line}:${result.name}`}
                    onClick={() => setSearchSelection(result)}
                    type="button"
                  >
                    <span className={`result-kind result-kind-${result.kind}`}>
                      {result.kind === "file" ? "File" : result.symbol.kind}
                    </span>
                    <span className="search-result-name">{result.name}</span>
                    <span className="search-result-location">{result.path}:{result.line}</span>
                  </button>
                )) : <p className="empty-panel-text">No matching analyzed files or symbols.</p>}
              </div>
            )}
            {searchSelection && repositoryData && (
              <article className="panel search-detail">
                <strong>{searchSelection.name}</strong>
                <code>{searchSelection.path}:{searchSelection.line}</code>
                <div className="search-detail-actions">
                  <a
                    href={sourceUrl(repositoryData.metadata, searchSelection.path, searchSelection.line)}
                    rel="noreferrer"
                    target="_blank"
                  >
                    Open on GitHub <span aria-hidden="true">↗</span>
                  </a>
                  {searchSelection.kind === "symbol" &&
                    (searchSelection.symbol.kind === "function" || searchSelection.symbol.kind === "method") && (
                    <button
                      className="text-button"
                      disabled={tracing !== null}
                      onClick={() => {
                        setSelectedFile(searchSelection.path);
                        void runTrace(searchSelection.symbol);
                      }}
                      type="button"
                    >
                      {tracing === `${searchSelection.path}:${searchSelection.symbol.qualified_name}` ? "Tracing…" : "Trace"}
                    </button>
                  )}
                </div>
              </article>
            )}
          </section>
        ) : activeSection === "Compare" ? (
          <section aria-label="Repository comparison" className="workspace-page">
            <div className="workspace-heading">
              <div>
                <h2>Compare repositories</h2>
                <p>Compare analyzed files, symbols, dependencies, cycles, and import hotspots.</p>
              </div>
            </div>
            {repositories.length < 2 ? (
              <article className="panel compare-empty">
                <Icon name="layers" />
                <strong>Two analyzed repositories are required</strong>
                <p>Analyze another repository to compare real repository data side by side.</p>
              </article>
            ) : (
              <>
                <div className="compare-selectors">
                  {[0, 1].map((index) => (
                    <label className="compare-selector" key={index}>
                      <span>{index === 0 ? "Repository A" : "Repository B"}</span>
                      <select
                        onChange={(event) => {
                          const nextId = event.target.value;
                          setCompareIds((current) => {
                            const otherIndex = index === 0 ? 1 : 0;
                            const otherId = current[otherIndex];
                            const next: [string, string] = [...current];
                            if (nextId === otherId) {
                              next[otherIndex] = current[index];
                            }
                            next[index] = nextId;
                            return next;
                          });
                        }}
                        value={compareIds[index]}
                      >
                        {repositories.map((repository) => (
                          <option key={repository.id} value={repository.id}>
                            {repository.owner}/{repository.name}
                          </option>
                        ))}
                      </select>
                    </label>
                  ))}
                </div>
                {compareLoading && <p className="loading-message" role="status">Loading repository comparisons…</p>}
                {compareError && <p className="error-message" role="alert">{compareError}</p>}
                {compareData && (
                  <div className="compare-grid">
                    {compareData.map((data) => {
                      const functions = data.symbols.filter(
                        (symbol) => symbol.kind === "function" || symbol.kind === "method",
                      );
                      const mostImportedFiles = [...data.graph.nodes]
                        .filter((node) => node.in_degree > 0)
                        .sort((a, b) => b.in_degree - a.in_degree || a.id.localeCompare(b.id))
                        .slice(0, 5);
                      const dependencies = [...new Set(data.imports.map((item) => item.module || "."))].sort();
                      return (
                        <article className="panel compare-column" key={data.metadata.id}>
                          <div className="panel-heading">
                            <div className="panel-title"><Icon name="layers" /><h3>{data.metadata.owner}/{data.metadata.name}</h3></div>
                            <a href={data.metadata.url} rel="noreferrer" target="_blank">GitHub ↗</a>
                          </div>
                          <div className="compare-metrics">
                            <span><strong>{data.files.length}</strong> files</span>
                            <span><strong>{functions.length}</strong> functions</span>
                            <span><strong>{dependencies.length}</strong> dependencies</span>
                            <span><strong>{data.graph.circular_dependencies.length}</strong> circular groups</span>
                          </div>
                          <CompareList title="Files" items={data.files.map((file) => file.path)} empty="No analyzed files." />
                          <CompareList
                            title="Functions"
                            items={functions.map((symbol) => `${symbol.qualified_name} — ${symbol.path}:${symbol.start_line}`)}
                            empty="No functions or methods found."
                          />
                          <CompareList
                            title="Dependencies"
                            items={dependencies}
                            empty="No imports found."
                          />
                          <CompareList
                            title="Circular groups"
                            items={data.graph.circular_dependencies.map((group) => group.join(" ↔ "))}
                            empty="No circular dependencies."
                          />
                          <CompareList
                            title="Most-imported files"
                            items={mostImportedFiles.map((node) => `${node.id} — ${node.in_degree} imports`)}
                            empty="No internal imports found."
                          />
                        </article>
                      );
                    })}
                  </div>
                )}
              </>
            )}
          </section>
        ) : activeSection === "AI Q&A" ? (
          <section aria-label="AI Q&A" className="workspace-page">
            <div className="workspace-heading">
              <div>
                <h2>AI Q&amp;A</h2>
                <p>Ask about analyzed functions and their direct callers and callees.</p>
              </div>
              {repositoryData && (
                <span className="panel-subtitle">{repositoryData.metadata.owner}/{repositoryData.metadata.name}</span>
              )}
            </div>
            {aiError && <p className="error-message" role="alert">{aiError}</p>}
            <form className="ai-question-form" onSubmit={submitQuestion}>
              <label htmlFor="ai-question">Question</label>
              <textarea
                id="ai-question"
                maxLength={1500}
                onChange={(event) => setQuestion(event.target.value)}
                placeholder="What does this function do?"
                value={question}
              />
              <button
                className="primary-button"
                disabled={!repositoryData || askingQuestion || !question.trim()}
                type="submit"
              >
                <Icon name="sparkle" />
                {askingQuestion ? "Thinking…" : "Ask"}
              </button>
            </form>
            {!repositoryData && (
              <p className="empty-panel-text">Analyze or select a repository before asking a question.</p>
            )}
            {answer && repositoryData && (
              <AIAnswerPanel metadata={repositoryData.metadata} response={answer} title="Answer" />
            )}
          </section>
        ) : (
        <>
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

        {loadingRepository && !analyzing && <p className="loading-message" role="status">Loading repository structure…</p>}
        {unparsedFileCount > 0 && (
          <p className="architecture-warning" role="status">
            {unparsedFileCount} Python file{unparsedFileCount === 1 ? "" : "s"} could not be parsed; check individual file statuses for details.
          </p>
        )}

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
                  <Icon name="sparkle" /><span>Ask about this repo</span>
                </button>
                <button onClick={() => navigate("Code Search")} type="button">
                  <Icon name="search" /><span>Search code</span>
                </button>
                <button
                  disabled={!repositoryData || generatingInsights}
                  onClick={() => void generateInsights()}
                  type="button"
                >
                  <Icon name="sparkle" /><span>{generatingInsights ? "Generating insights…" : "Generate insights"}</span>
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

            {aiError && <p className="error-message" role="alert">{aiError}</p>}
            {insights && repositoryData && (
              <AIAnswerPanel
                metadata={repositoryData.metadata}
                response={insights}
                title="Generated insights"
              />
            )}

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
            analyzing ? null : (
              <p className="empty-panel-text" role="status">Loading analyzed repositories…</p>
            )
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
        </>
        )}
      </div>
    </main>
  );
}

function CompareList({ title, items, empty }: { title: string; items: string[]; empty: string }) {
  return (
    <section className="compare-list">
      <h4>{title} <span>{items.length}</span></h4>
      {items.length ? (
        <ul>{items.map((item) => <li key={item}>{item}</li>)}</ul>
      ) : <p>{empty}</p>}
    </section>
  );
}
