from dataclasses import dataclass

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
