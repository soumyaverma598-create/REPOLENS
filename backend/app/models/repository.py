from dataclasses import dataclass, field

from app.schemas.repository import (
    FunctionCall,
    Graph,
    ImportStatement,
    RepositoryMetadata,
    SourceFile,
    Symbol,
)
from app.services.architecture.base import EndpointRecord
from app.services.impact.index import DependencyIndex


@dataclass(frozen=True)
class FunctionCodeMetrics:
    path: str
    qualified_name: str
    start_line: int
    end_line: int
    cyclomatic_complexity: int
    statement_count: int
    normalized_syntax_hash: str | None


@dataclass(frozen=True)
class RepositoryRecord:
    metadata: RepositoryMetadata
    files: list[SourceFile]
    symbols: list[Symbol]
    imports: list[ImportStatement]
    calls: list[FunctionCall]
    graph: Graph
    function_sources: dict[tuple[str, int], str] = field(default_factory=dict)
    import_sources: dict[tuple[str, int], str] = field(default_factory=dict)
    function_code_metrics: list[FunctionCodeMetrics] = field(default_factory=list)
    code_health_truncated: bool = False
    architecture_endpoints: list[EndpointRecord] = field(default_factory=list)
    architecture_frameworks: list[str] = field(default_factory=list)
    architecture_truncated: bool = False
    impact_index: DependencyIndex = field(default_factory=DependencyIndex.empty)
