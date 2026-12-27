export interface RepositoryMetadata {
  id: string;
  url: string;
  owner: string;
  name: string;
  commit_sha: string;
  created_at: string;
  analysis_time_seconds: number;
  calls_truncated: boolean;
  total_files: number;
  python_files: number;
  directories: string[];
  symbol_count: number;
  import_count: number;
}

export interface SourceFile {
  path: string;
  size_bytes: number;
  parsed: boolean;
  has_syntax_errors: boolean;
  skip_reason: string | null;
}

export interface Symbol {
  name: string;
  qualified_name: string;
  kind: "function" | "class" | "method";
  path: string;
  start_line: number;
  end_line: number;
}

export interface ImportStatement {
  path: string;
  module: string;
  names: string[];
  level: number;
  start_line: number;
  end_line: number;
}

export interface Graph {
  nodes: Array<{
    id: string;
    incoming: string[];
    outgoing: string[];
    in_degree: number;
    out_degree: number;
  }>;
  edges: Array<{ source: string; target: string }>;
  circular_dependencies: string[][];
}

export interface TraceNode {
  file: string;
  qualified_name: string;
  definition_line: number | null;
  call_file: string | null;
  call_line: number | null;
  confidence: "root" | "resolved" | "likely" | "builtin" | "unresolved";
  unresolved_reason: string | null;
  stop_reason: "recursion" | "depth_limit" | "node_limit" | null;
  children: TraceNode[];
}

export interface TraceResponse {
  root: TraceNode;
  truncated: boolean;
  node_count: number;
}

export interface AICitation {
  path: string;
  line: number;
}

export interface AIResponse {
  answer: string;
  citations: AICitation[];
}

export interface CodeHealthThresholds {
  cyclomatic_complexity: number;
  long_function_lines: number;
  incoming_coupling: number;
  outgoing_coupling: number;
  circular_min_files: number;
  duplicate_min_functions: number;
  duplicate_min_statements: number;
}

export interface CodeHealthLocation {
  path: string;
  line: number;
  label: string | null;
}

export interface CodeHealthFinding {
  rule:
    | "cyclomatic_complexity"
    | "long_function"
    | "incoming_coupling"
    | "outgoing_coupling"
    | "circular_dependency"
    | "duplicate_function";
  title: string;
  subject: string;
  subject_path: string;
  path: string;
  line: number;
  value: number;
  threshold: number;
  comparison: "greater_than" | "at_least";
  related: CodeHealthLocation[];
}

export interface CodeHealthReport {
  thresholds: CodeHealthThresholds;
  analyzed_files: number;
  analyzed_functions: number;
  truncated: boolean;
  findings: CodeHealthFinding[];
}

export interface ArchitectureEndpoint {
  id: string;
  method: string;
  path: string;
  handler: string;
  params: string[];
  request_model: string | null;
  response_model: string | null;
  auth: string;
  framework: string;
  location: { path: string; line: number };
}

export interface ArchitectureEndpointPage {
  items: ArchitectureEndpoint[];
  total: number;
  offset: number;
  limit: number;
}

export interface ArchitectureSummary {
  frameworks: string[];
  counts: Record<string, number>;
  warnings: string[];
  truncated: boolean;
}

export interface ArchitectureEndpointDetail {
  endpoint: ArchitectureEndpoint;
  nodes: Array<Record<string, unknown>>;
  edges: Array<Record<string, unknown>>;
}

export interface ImpactComponent {
  id: string;
  kind: "module" | "class" | "function" | "method" | "endpoint" | "db_model" | "test";
  name: string;
  path: string;
  qualified_name: string;
  line: number;
  source_url: string;
  heuristic: boolean;
}

export interface ImpactComponentPage {
  items: ImpactComponent[];
  total: number;
  offset: number;
  limit: number;
}

export interface ImpactEdge {
  source: string;
  target: string;
  kind: string;
  confidence: "confirmed" | "probable" | "uncertain";
  reason: string;
  evidence: { path: string; line: number };
  source_url: string;
  database_access: "read" | "write" | "unknown" | null;
  operation: string | null;
}

export interface ImpactPath {
  component: ImpactComponent;
  depth: number;
  confidence: "confirmed" | "probable" | "uncertain";
  path: string[];
  edges: ImpactEdge[];
}

export interface ImpactScoreItem {
  metric: string;
  count: number | null;
  weight: number;
  points: number;
  known: boolean;
}

export interface ImpactAnalysisResponse {
  component: ImpactComponent;
  simulation: "delete" | "rename" | "move" | "change_parameters" | "modify";
  commit_sha: string;
  score: {
    score: number;
    level: "Low" | "Medium" | "High" | "Critical";
    incomplete: boolean;
    incomplete_reasons: string[];
    items: ImpactScoreItem[];
    uncertain_links_not_scored: number;
  };
  direct: ImpactPath[];
  indirect: ImpactPath[];
  endpoints: Array<{
    id: string;
    method: string;
    path: string;
    handler: string;
    auth: string;
    framework: string;
    source_url: string;
    confidence: "confirmed" | "probable" | "uncertain";
  }>;
  database: Array<{
    source: ImpactComponent;
    model: {
      id: string;
      name: string;
      table: string | null;
      source_url: string;
    } | null;
    model_name: string | null;
    operation: string;
    access: "read" | "write" | "unknown";
    confidence: "confirmed" | "probable" | "uncertain";
    evidence: { path: string; line: number };
    source_url: string;
  }>;
  tests: Array<{
    component: ImpactComponent;
    confidence: "confirmed" | "probable" | "uncertain";
    path: string[];
    source_url: string;
  }>;
  heuristic_tests: ImpactComponent[];
  uncertain: Array<Record<string, unknown>>;
  warnings: string[];
  truncated: boolean;
  paths: ImpactPath[];
}

const API_BASE =
  process.env.NEXT_PUBLIC_REPOLENS_API_URL ?? "http://127.0.0.1:8000";

export class ApiError extends Error {
  constructor(message: string, readonly status: number | null) {
    super(message);
    this.name = "ApiError";
  }
}

export async function requestJson<T>(
  path: string,
  options?: RequestInit,
): Promise<T> {
  let response: Response;
  try {
    response = await fetch(`${API_BASE}/api/v1${path}`, options);
  } catch {
    throw new ApiError("Network request failed.", null);
  }

  const body: unknown = await response.json().catch(() => null);
  if (!response.ok) {
    const detail =
      typeof body === "object" &&
      body !== null &&
      "detail" in body &&
      typeof body.detail === "string"
        ? body.detail
        : `Request failed (${response.status}).`;
    throw new ApiError(detail, response.status);
  }
  return body as T;
}
