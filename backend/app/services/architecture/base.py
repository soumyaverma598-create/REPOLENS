from dataclasses import dataclass
from typing import Protocol

from tree_sitter import Node

from app.schemas.repository import Symbol


@dataclass(frozen=True)
class ImportFact:
    module: str
    local_name: str
    imported_name: str | None
    level: int
    scope: tuple[str, ...]
    module_access: tuple[str, ...] | None


@dataclass(frozen=True)
class RouterFact:
    name: str
    kind: str
    prefix: str | None
    line: int


@dataclass(frozen=True)
class RouteFact:
    owner: str
    method: str | None
    path: str | None
    handler: str
    params: tuple[str, ...]
    request_model: str | None
    response_model: str | None
    auth: str
    line: int
    handler_line: int


@dataclass(frozen=True)
class IncludeFact:
    owner: str
    target: str | None
    prefix: str | None
    line: int


@dataclass(frozen=True)
class ArchitectureFileFacts:
    path: str
    imports: tuple[ImportFact, ...]
    detected_frameworks: tuple[str, ...]
    routers: tuple[RouterFact, ...]
    routes: tuple[RouteFact, ...]
    includes: tuple[IncludeFact, ...]


@dataclass(frozen=True)
class EndpointRecord:
    id: str
    method: str
    path: str
    handler: str
    params: tuple[str, ...]
    request_model: str | None
    response_model: str | None
    auth: str
    framework: str
    location_path: str
    location_line: int


@dataclass(frozen=True)
class ParsedArchitectureFile:
    path: str
    root: Node
    imports: tuple[ImportFact, ...]
    symbols: tuple[Symbol, ...]


@dataclass(frozen=True)
class AdapterResult:
    detected: bool
    facts: ArchitectureFileFacts
    truncated: bool = False


class ArchitectureAdapter(Protocol):
    framework: str

    def detect(self, source: ParsedArchitectureFile) -> bool: ...

    def extract_endpoints(
        self, source: ParsedArchitectureFile, max_endpoints: int
    ) -> AdapterResult: ...
