from dataclasses import dataclass

from app.schemas.repository import Graph, ImportStatement, RepositoryMetadata, SourceFile, Symbol


@dataclass(frozen=True)
class RepositoryRecord:
    metadata: RepositoryMetadata
    files: list[SourceFile]
    symbols: list[Symbol]
    imports: list[ImportStatement]
    graph: Graph
