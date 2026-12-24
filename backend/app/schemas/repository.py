from datetime import datetime
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field


class RepositoryCreate(BaseModel):
    model_config = ConfigDict(extra="forbid")
    url: str = Field(max_length=300)


class SourceFile(BaseModel):
    path: str
    size_bytes: int
    parsed: bool = True
    has_syntax_errors: bool = False
    skip_reason: str | None = None


class Symbol(BaseModel):
    name: str
    qualified_name: str
    kind: Literal["function", "class", "method"]
    path: str
    start_line: int
    end_line: int


class ImportStatement(BaseModel):
    path: str
    module: str
    names: list[str]
    level: int
    start_line: int
    end_line: int


class FunctionCall(BaseModel):
    path: str
    caller: str | None
    callee: str = Field(max_length=500)
    line: int
    resolution: Literal["resolved", "likely", "builtin", "unresolved"] = "unresolved"
    target_path: str | None = None
    target_qualified_name: str | None = None
    target_line: int | None = None
    unresolved_reason: str | None = None


class RepositoryMetadata(BaseModel):
    id: str
    url: str
    owner: str
    name: str
    commit_sha: str
    created_at: datetime
    analysis_time_seconds: float = Field(ge=0)
    calls_truncated: bool = False
    total_files: int
    python_files: int
    directories: list[str]
    symbol_count: int
    import_count: int


class GraphNode(BaseModel):
    id: str
    incoming: list[str]
    outgoing: list[str]
    in_degree: int
    out_degree: int


class GraphEdge(BaseModel):
    source: str
    target: str


class Graph(BaseModel):
    nodes: list[GraphNode]
    edges: list[GraphEdge]
    circular_dependencies: list[list[str]]


class TraceNode(BaseModel):
    file: str
    qualified_name: str
    definition_line: int | None
    call_file: str | None
    call_line: int | None
    confidence: Literal["root", "resolved", "likely", "builtin", "unresolved"]
    unresolved_reason: str | None = None
    stop_reason: Literal["recursion", "depth_limit", "node_limit"] | None = None
    children: list["TraceNode"] = Field(default_factory=list)


class TraceResponse(BaseModel):
    root: TraceNode
    truncated: bool
    node_count: int


class AIQuestion(BaseModel):
    question: str = Field(min_length=1, max_length=1500)


class AICitation(BaseModel):
    path: str = Field(min_length=1, max_length=1000)
    line: int = Field(ge=1)


class AIResponse(BaseModel):
    answer: str = Field(min_length=1, max_length=6000)
    citations: list[AICitation] = Field(default_factory=list, max_length=20)


class CodeHealthThresholds(BaseModel):
    cyclomatic_complexity: int
    long_function_lines: int
    incoming_coupling: int
    outgoing_coupling: int
    circular_min_files: int
    duplicate_min_functions: int
    duplicate_min_statements: int


class CodeHealthLocation(BaseModel):
    path: str
    line: int = Field(ge=1)
    label: str | None = None


class CodeHealthFinding(BaseModel):
    rule: Literal[
        "cyclomatic_complexity",
        "long_function",
        "incoming_coupling",
        "outgoing_coupling",
        "circular_dependency",
        "duplicate_function",
    ]
    title: str
    subject: str
    subject_path: str
    path: str
    line: int = Field(ge=1)
    value: int = Field(ge=0)
    threshold: int = Field(ge=0)
    comparison: Literal["greater_than", "at_least"]
    related: list[CodeHealthLocation] = Field(default_factory=list, max_length=20)


class CodeHealthReport(BaseModel):
    thresholds: CodeHealthThresholds
    analyzed_files: int = Field(ge=0)
    analyzed_functions: int = Field(ge=0)
    truncated: bool = False
    findings: list[CodeHealthFinding]
