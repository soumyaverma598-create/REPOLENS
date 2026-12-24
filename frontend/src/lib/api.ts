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

const API_BASE =
  process.env.NEXT_PUBLIC_REPOLENS_API_URL ?? "http://127.0.0.1:8000";

export async function requestJson<T>(
  path: string,
  options?: RequestInit,
): Promise<T> {
  let response: Response;
  try {
    response = await fetch(`${API_BASE}/api/v1${path}`, options);
  } catch {
    throw new Error(
      `Cannot reach RepoLens at ${API_BASE}. Start the backend and try again.`,
    );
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
    throw new Error(detail);
  }
  return body as T;
}
