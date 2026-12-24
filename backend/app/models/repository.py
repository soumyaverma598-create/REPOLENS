from dataclasses import dataclass, field

from app.schemas.repository import (
    FunctionCall,
    Graph,
    ImportStatement,
    RepositoryMetadata,
    SourceFile,
    Symbol,
)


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
