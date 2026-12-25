import json
from collections import defaultdict
from dataclasses import dataclass, replace
from pathlib import PurePosixPath
from typing import TYPE_CHECKING, Literal, Mapping
from urllib.parse import urlsplit

from app.schemas.repository import FunctionCall, ImportStatement, SourceFile
from app.services.architecture.base import EndpointRecord
from app.services.architecture.sqlalchemy import (
    DatabaseAccess,
    DatabaseColumnFact,
    DatabaseModelFact,
    DatabaseOperationFact,
    DatabaseRelationshipFact,
)
from app.services.graph_service import resolve_import
from app.services.impact.tests_linker import TestFileFact, TestFunctionFact

if TYPE_CHECKING:
    from app.services.parser_service import ParsedPython

ImpactNodeKind = Literal[
    "module", "class", "function", "method", "endpoint", "db_model", "test",
]
ImpactConfidence = Literal["confirmed", "probable", "uncertain"]
ImpactEdgeKind = Literal[
    "calls", "imports", "references", "inherits", "contains",
    "handles_route", "uses_model", "tests",
]

MAX_IMPACT_NODES = 30_000
MAX_IMPACT_EDGES = 100_000
MAX_IMPACT_STRING_LENGTH = 500
MAX_IMPACT_FACTS_PER_REPOSITORY = 100_000
MAX_SIGNATURE_PARAMETERS = 100


@dataclass(frozen=True)
class ImpactEvidence:
    path: str
    line: int


@dataclass(frozen=True)
class SignatureParameter:
    name: str
    kind: str
    annotation: str | None
    has_default: bool


@dataclass(frozen=True)
class FunctionSignature:
    qualified_name: str
    line: int
    parameters: tuple[SignatureParameter, ...]
    returns: str | None
    truncated: bool = False
    bound_receiver: bool = False


@dataclass(frozen=True)
class BaseClassFact:
    path: str
    qualified_name: str
    line: int
    scope: tuple[str, ...]
    expression: str


@dataclass(frozen=True)
class ReferenceFact:
    path: str
    scope: tuple[str, ...]
    name: str
    line: int


@dataclass(frozen=True)
class CallArguments:
    positional_count: int
    keywords: tuple[str, ...]
    has_star_args: bool
    has_star_kwargs: bool
    callee: str = ""
    literal_strings: tuple[str, ...] = ()
    receiver_is_bound: bool = False


@dataclass(frozen=True)
class ImpactImport:
    source_node_id: str
    source_path: str
    target_module_path: str
    module: str
    local_name: str
    imported_name: str | None
    level: int
    evidence: ImpactEvidence
    reexport: bool
    wildcard: bool = False


@dataclass(frozen=True)
class CallArgumentsFact:
    caller: str | None
    callee: str
    line: int
    arguments: CallArguments


@dataclass(frozen=True)
class ImpactCallSite:
    source_node_id: str
    target_node_id: str | None
    callee: str
    arguments: CallArguments | None
    evidence: ImpactEvidence
    confidence: ImpactConfidence | None


@dataclass(frozen=True)
class ImpactNode:
    id: str
    kind: ImpactNodeKind
    name: str
    path: str
    qualified_name: str
    line: int
    signature: FunctionSignature | None = None
    synthetic: bool = False
    artifact_id: str | None = None
    heuristic: bool = False


@dataclass(frozen=True)
class ImpactEdge:
    source: str
    target: str
    kind: ImpactEdgeKind
    confidence: ImpactConfidence
    reason: str
    evidence: ImpactEvidence
    call_arguments: CallArguments | None = None
    database_access: DatabaseAccess | None = None
    operation: str | None = None


@dataclass(frozen=True)
class IndexedDatabaseModel:
    node_id: str
    name: str
    table: str | None
    columns: tuple[DatabaseColumnFact, ...]
    relationships: tuple[DatabaseRelationshipFact, ...]
    path: str
    line: int
    confidence: ImpactConfidence


@dataclass(frozen=True)
class ImpactDatabaseUse:
    source_node_id: str
    model_node_id: str | None
    model_name: str | None
    operation: str
    access: DatabaseAccess
    confidence: ImpactConfidence
    evidence: ImpactEvidence


@dataclass(frozen=True)
class ImpactTestFile:
    path: str
    heuristic: bool


@dataclass(frozen=True)
class DependencyIndex:
    nodes: tuple[ImpactNode, ...]
    edges: tuple[ImpactEdge, ...]
    by_id: Mapping[str, ImpactNode]
    incoming: Mapping[str, tuple[ImpactEdge, ...]]
    outgoing: Mapping[str, tuple[ImpactEdge, ...]]
    imports: tuple[ImpactImport, ...] = ()
    callsites: tuple[ImpactCallSite, ...] = ()
    models: tuple[IndexedDatabaseModel, ...] = ()
    database_uses: tuple[ImpactDatabaseUse, ...] = ()
    test_files: tuple[ImpactTestFile, ...] = ()
    sqlalchemy_detected: bool = False
    test_detection_available: bool = False
    truncated: bool = False

    @classmethod
    def empty(cls) -> "DependencyIndex":
        return cls((), (), {}, {}, {}, (), (), (), (), (), False, False, False)


def component_id(path: str, qualified_name: str, line: int) -> str:
    return json.dumps([path, qualified_name, line], ensure_ascii=True, separators=(",", ":"))


def _bounded(value: str) -> str:
    return value[:MAX_IMPACT_STRING_LENGTH]


def _bounded_signature(
    signature: FunctionSignature | None,
) -> FunctionSignature | None:
    if signature is None:
        return None
    return replace(
        signature,
        qualified_name=_bounded(signature.qualified_name),
        parameters=tuple(
            replace(
                parameter,
                name=_bounded(parameter.name),
                kind=_bounded(parameter.kind),
                annotation=(
                    _bounded(parameter.annotation)
                    if parameter.annotation is not None else None
                ),
            )
            for parameter in signature.parameters
        ),
        returns=_bounded(signature.returns) if signature.returns is not None else None,
    )


def _bounded_call_arguments(
    arguments: CallArguments | None,
) -> CallArguments | None:
    if arguments is None:
        return None
    return CallArguments(
        positional_count=max(0, arguments.positional_count),
        keywords=tuple(_bounded(value) for value in arguments.keywords),
        has_star_args=arguments.has_star_args,
        has_star_kwargs=arguments.has_star_kwargs,
        callee=_bounded(arguments.callee),
        literal_strings=tuple(
            _bounded(value) for value in arguments.literal_strings
        ),
        receiver_is_bound=arguments.receiver_is_bound,
    )


def _build_adjacency(
    nodes: list[ImpactNode],
    edges: list[ImpactEdge],
    imports: list[ImpactImport],
    callsites: list[ImpactCallSite],
    models: list[IndexedDatabaseModel],
    database_uses: list[ImpactDatabaseUse],
    test_files: list[ImpactTestFile],
    sqlalchemy_detected: bool,
    test_detection_available: bool,
    truncated: bool,
) -> DependencyIndex:
    ordered_nodes = sorted(
        nodes,
        key=lambda item: (
            item.path.casefold(), item.line, item.qualified_name.casefold(),
        ),
    )
    by_id = {node.id: node for node in ordered_nodes}
    incoming: dict[str, list[ImpactEdge]] = defaultdict(list)
    outgoing: dict[str, list[ImpactEdge]] = defaultdict(list)
    for edge in edges:
        incoming[edge.target].append(edge)
        outgoing[edge.source].append(edge)
    return DependencyIndex(
        nodes=tuple(ordered_nodes),
        edges=tuple(edges),
        by_id=by_id,
        incoming={
            node_id: tuple(sorted(items, key=lambda edge: (
                edge.source, edge.kind, edge.evidence.path, edge.evidence.line,
            )))
            for node_id, items in incoming.items()
        },
        outgoing={
            node_id: tuple(sorted(items, key=lambda edge: (
                edge.target, edge.kind, edge.evidence.path, edge.evidence.line,
            )))
            for node_id, items in outgoing.items()
        },
        imports=tuple(imports),
        callsites=tuple(callsites),
        models=tuple(models),
        database_uses=tuple(database_uses),
        test_files=tuple(test_files),
        sqlalchemy_detected=sqlalchemy_detected,
        test_detection_available=test_detection_available,
        truncated=truncated,
    )


def _endpoint_path_matches(route_path: str, request_path: str) -> bool:
    if route_path == "unresolved":
        return False
    route = urlsplit(route_path).path
    request = urlsplit(request_path).path
    route_parts = [part for part in route.strip("/").split("/") if part]
    request_parts = [part for part in request.strip("/").split("/") if part]
    request_index = 0
    for route_part in route_parts:
        if route_part.startswith("{") and route_part.endswith("}"):
            parameter = route_part[1:-1]
            if parameter.partition(":")[2] == "path":
                return bool(request_parts[request_index:])
            if request_index >= len(request_parts):
                return False
            request_index += 1
            continue
        if (
            request_index >= len(request_parts)
            or route_part != request_parts[request_index]
        ):
            return False
        request_index += 1
    return request_index == len(request_parts)


def build_dependency_index(
    parsed_files: list["ParsedPython"],
    calls: list[FunctionCall],
    files: list[SourceFile],
    imports: list[ImportStatement],
    *,
    endpoints: list[EndpointRecord] | None = None,
    endpoints_truncated: bool = False,
    calls_truncated: bool = False,
    max_nodes: int = MAX_IMPACT_NODES,
    max_edges: int = MAX_IMPACT_EDGES,
) -> DependencyIndex:
    """Build one bounded, typed dependency index from facts retained during parsing."""
    nodes: list[ImpactNode] = []
    edges: list[ImpactEdge] = []
    impact_imports: list[ImpactImport] = []
    impact_callsites: list[ImpactCallSite] = []
    indexed_models: list[IndexedDatabaseModel] = []
    database_uses: list[ImpactDatabaseUse] = []
    test_files: list[ImpactTestFile] = []
    node_by_id: dict[str, ImpactNode] = {}
    edge_keys: set[
        tuple[str, str, str, str, int, str | None, str | None]
    ] = set()
    sqlalchemy_detected = any(
        parsed.sqlalchemy_facts.detected for parsed in parsed_files
    )
    test_detection_available = bool(parsed_files) and not any(
        not file.parsed for file in files
    ) and not any(
        parsed.test_facts.truncated for parsed in parsed_files
    )
    truncated = calls_truncated or endpoints_truncated or any(
        not file.parsed for file in files
    ) or any(
        parsed.calls_truncated
        or parsed.impact_facts_truncated
        or parsed.sqlalchemy_facts.truncated
        or parsed.test_facts.truncated
        or any(signature.truncated for signature in parsed.impact_signatures)
        for parsed in parsed_files
    )

    def add_node(node: ImpactNode) -> ImpactNode | None:
        nonlocal truncated
        if node.id in node_by_id:
            return node_by_id[node.id]
        if len(nodes) >= max_nodes:
            truncated = True
            return None
        bounded = ImpactNode(
            id=node.id,
            kind=node.kind,
            name=_bounded(node.name),
            path=_bounded(node.path),
            qualified_name=_bounded(node.qualified_name),
            line=max(1, node.line),
            signature=_bounded_signature(node.signature),
            synthetic=node.synthetic,
            artifact_id=_bounded(node.artifact_id) if node.artifact_id else None,
            heuristic=node.heuristic,
        )
        nodes.append(bounded)
        node_by_id[bounded.id] = bounded
        return bounded

    def add_edge(edge: ImpactEdge) -> None:
        nonlocal truncated
        if edge.source not in node_by_id or edge.target not in node_by_id:
            truncated = True
            return
        key = (
            edge.source, edge.target, edge.kind,
            edge.evidence.path, edge.evidence.line,
            edge.database_access, edge.operation,
        )
        if key in edge_keys:
            return
        if len(edges) >= max_edges:
            truncated = True
            return
        edge_keys.add(key)
        edges.append(ImpactEdge(
            source=edge.source,
            target=edge.target,
            kind=edge.kind,
            confidence=edge.confidence,
            reason=_bounded(edge.reason),
            evidence=ImpactEvidence(
                _bounded(edge.evidence.path), max(1, edge.evidence.line),
            ),
            call_arguments=_bounded_call_arguments(edge.call_arguments),
            database_access=edge.database_access,
            operation=_bounded(edge.operation) if edge.operation else None,
        ))

    def add_import(item: ImpactImport) -> None:
        nonlocal truncated
        if len(impact_imports) >= MAX_IMPACT_FACTS_PER_REPOSITORY:
            truncated = True
            return
        impact_imports.append(ImpactImport(
            source_node_id=item.source_node_id,
            source_path=_bounded(item.source_path),
            target_module_path=_bounded(item.target_module_path),
            module=_bounded(item.module),
            local_name=_bounded(item.local_name),
            imported_name=(
                _bounded(item.imported_name)
                if item.imported_name is not None else None
            ),
            level=max(0, item.level),
            evidence=ImpactEvidence(
                _bounded(item.evidence.path), max(1, item.evidence.line),
            ),
            reexport=item.reexport,
            wildcard=item.wildcard,
        ))

    def add_callsite(item: ImpactCallSite) -> None:
        nonlocal truncated
        if len(impact_callsites) >= MAX_IMPACT_FACTS_PER_REPOSITORY:
            truncated = True
            return
        impact_callsites.append(ImpactCallSite(
            source_node_id=item.source_node_id,
            target_node_id=item.target_node_id,
            callee=_bounded(item.callee),
            arguments=_bounded_call_arguments(item.arguments),
            evidence=ImpactEvidence(
                _bounded(item.evidence.path), max(1, item.evidence.line),
            ),
            confidence=item.confidence,
        ))

    def add_database_use(item: ImpactDatabaseUse) -> None:
        nonlocal truncated
        if len(database_uses) >= MAX_IMPACT_FACTS_PER_REPOSITORY:
            truncated = True
            return
        database_uses.append(ImpactDatabaseUse(
            source_node_id=item.source_node_id,
            model_node_id=item.model_node_id,
            model_name=_bounded(item.model_name) if item.model_name else None,
            operation=_bounded(item.operation),
            access=item.access,
            confidence=item.confidence,
            evidence=ImpactEvidence(
                _bounded(item.evidence.path), max(1, item.evidence.line),
            ),
        ))

    file_ids: dict[str, str] = {}
    for file in files:
        node = add_node(ImpactNode(
            id=component_id(file.path, "__module__", 1),
            kind="module",
            name=file.path.replace("\\", "/").rsplit("/", 1)[-1],
            path=file.path,
            qualified_name="__module__",
            line=1,
        ))
        if node is not None:
            file_ids[file.path] = node.id

    model_facts: dict[tuple[str, str, int], DatabaseModelFact] = {}
    test_facts: dict[tuple[str, str, int], TestFunctionFact] = {}
    for parsed in parsed_files:
        for model in parsed.sqlalchemy_facts.models:
            model_facts[(model.path, model.qualified_name, model.line)] = model
        for test in parsed.test_facts.tests:
            test_facts[(parsed.path, test.qualified_name, test.line)] = test
        if parsed.test_facts.file is not None:
            test_files.append(ImpactTestFile(
                path=_bounded(parsed.test_facts.file.path),
                heuristic=parsed.test_facts.file.heuristic,
            ))
            test_file_node = add_node(ImpactNode(
                id=component_id(parsed.path, "__test_file__", 1),
                kind="test",
                name=parsed.path.replace("\\", "/").rsplit("/", 1)[-1],
                path=parsed.path,
                qualified_name="__test_file__",
                line=1,
                heuristic=parsed.test_facts.file.heuristic,
            ))
            if test_file_node is None:
                truncated = True

    symbol_nodes: dict[tuple[str, str, int], ImpactNode] = {}
    symbols_by_file_name: dict[tuple[str, str], list[ImpactNode]] = defaultdict(list)
    symbols_by_file_qualified: dict[tuple[str, str], list[ImpactNode]] = defaultdict(list)
    for parsed in parsed_files:
        signatures = {
            (signature.qualified_name, signature.line): signature
            for signature in parsed.impact_signatures
        }
        for symbol in parsed.symbols:
            node = add_node(ImpactNode(
                id=component_id(symbol.path, symbol.qualified_name, symbol.start_line),
                kind=(
                    "db_model"
                    if (symbol.path, symbol.qualified_name, symbol.start_line)
                    in model_facts
                    else "test"
                    if (symbol.path, symbol.qualified_name, symbol.start_line)
                    in test_facts
                    else symbol.kind
                ),
                name=symbol.name,
                path=symbol.path,
                qualified_name=symbol.qualified_name,
                line=symbol.start_line,
                signature=signatures.get((symbol.qualified_name, symbol.start_line)),
                heuristic=(
                    test_facts[(symbol.path, symbol.qualified_name, symbol.start_line)].heuristic
                    if (symbol.path, symbol.qualified_name, symbol.start_line)
                    in test_facts
                    else False
                ),
            ))
            if node is None:
                continue
            symbol_nodes[(symbol.path, symbol.qualified_name, symbol.start_line)] = node
            symbols_by_file_name[(symbol.path, symbol.name)].append(node)
            symbols_by_file_qualified[(symbol.path, symbol.qualified_name)].append(node)
            model_fact = model_facts.get((
                symbol.path, symbol.qualified_name, symbol.start_line,
            ))
            if node.kind == "db_model" and model_fact is not None:
                indexed_models.append(IndexedDatabaseModel(
                    node_id=node.id,
                    name=_bounded(model_fact.name),
                    table=_bounded(model_fact.table) if model_fact.table else None,
                    columns=model_fact.columns,
                    relationships=model_fact.relationships,
                    path=_bounded(model_fact.path),
                    line=max(1, model_fact.line),
                    confidence=model_fact.confidence,
                ))

    for parsed in parsed_files:
        file_id = file_ids.get(parsed.path)
        for symbol in parsed.symbols:
            symbol_node = symbol_nodes.get(
                (symbol.path, symbol.qualified_name, symbol.start_line)
            )
            if file_id is None or symbol_node is None:
                continue
            parent_qualified = symbol.qualified_name.rpartition(".")[0]
            parents = (
                [file_ids[parsed.path]]
                if not parent_qualified
                else [
                    node.id for node in symbols_by_file_qualified.get(
                        (parsed.path, parent_qualified), []
                    )
                ]
            )
            for parent_id in parents:
                add_edge(ImpactEdge(
                    source=parent_id,
                    target=symbol_node.id,
                    kind="contains",
                    confidence="confirmed",
                    reason="lexically contained definition",
                    evidence=ImpactEvidence(symbol.path, symbol.start_line),
                ))

    endpoint_nodes: dict[str, str] = {}
    for endpoint in endpoints or []:
        endpoint_id = component_id(
            endpoint.location_path,
            f"__endpoint__:{endpoint.id}",
            endpoint.location_line,
        )
        endpoint_node = add_node(ImpactNode(
            id=endpoint_id,
            kind="endpoint",
            name=f"{endpoint.method} {endpoint.path}",
            path=endpoint.location_path,
            qualified_name=f"__endpoint__:{endpoint.id}",
            line=endpoint.location_line,
            artifact_id=endpoint.id,
        ))
        if endpoint_node is None:
            continue
        endpoint_nodes[endpoint.id] = endpoint_node.id
        handlers = symbols_by_file_qualified.get(
            (endpoint.location_path, endpoint.handler), []
        )
        target = handlers[0] if len(handlers) == 1 else None
        confidence: ImpactConfidence = "confirmed"
        reason = "endpoint handler resolves to one function definition"
        if target is None:
            confidence = "uncertain"
            reason = "endpoint handler expression is not uniquely resolved"
            target = add_node(ImpactNode(
                id=component_id(
                    endpoint.location_path,
                    f"__unresolved_endpoint_handler__:{endpoint.handler}",
                    endpoint.location_line,
                ),
                kind="function",
                name=endpoint.handler,
                path=endpoint.location_path,
                qualified_name=f"__unresolved_endpoint_handler__:{endpoint.handler}",
                line=endpoint.location_line,
                synthetic=True,
            ))
        if target is not None:
            add_edge(ImpactEdge(
                source=endpoint_node.id,
                target=target.id,
                kind="handles_route",
                confidence=confidence,
                reason=reason,
                evidence=ImpactEvidence(
                    endpoint.location_path, endpoint.location_line,
                ),
            ))

    all_paths = set(file_ids)
    import_resolution_cache: dict[tuple[str, str, tuple[str, ...], int], set[str]] = {}

    def resolve_once(statement: ImportStatement) -> set[str]:
        key = (
            statement.path, statement.module, tuple(statement.names),
            statement.level,
        )
        if key not in import_resolution_cache:
            import_resolution_cache[key] = resolve_import(statement, all_paths)
        return import_resolution_cache[key]

    for statement in imports:
        source_id = file_ids.get(statement.path)
        if source_id is None:
            continue
        targets = resolve_once(statement)
        confidence = "probable" if len(targets) == 1 else "uncertain"
        reason = (
            "statically resolved internal import"
            if len(targets) == 1
            else "import resolves to multiple internal modules"
        )
        for target_path in sorted(targets):
            target_id = file_ids.get(target_path)
            if target_id is not None:
                add_edge(ImpactEdge(
                    source=source_id,
                    target=target_id,
                    kind="imports",
                    confidence=confidence,
                    reason=reason,
                    evidence=ImpactEvidence(statement.path, statement.start_line),
                ))

    binding_targets: dict[tuple[str, tuple[str, ...], str], ImpactNode] = {}
    reexports: dict[tuple[str, str], ImpactNode] = {}
    pending_reexports: list[tuple[str, str, ImpactNode]] = []
    bindings_by_file: dict[
        str, dict[tuple[tuple[str, ...], str], list]
    ] = {}
    for parsed in parsed_files:
        scoped_bindings: dict[tuple[tuple[str, ...], str], list] = defaultdict(list)
        for binding in parsed.import_bindings:
            scoped_bindings[(binding.scope, binding.local_name)].append(binding)
            statement = ImportStatement(
                path=parsed.path,
                module=binding.module,
                names=[binding.imported_name] if binding.imported_name else [],
                level=binding.level,
                start_line=binding.line,
                end_line=binding.line,
            )
            target_paths = resolve_once(statement)
            if len(target_paths) != 1:
                continue
            target_path = next(iter(target_paths))
            source_id = (
                file_ids.get(parsed.path)
                if not binding.scope
                else next((
                    candidate.id
                    for candidate in symbols_by_file_qualified.get(
                        (parsed.path, ".".join(binding.scope)), []
                    )
                ), None)
            )
            if source_id is not None:
                add_import(ImpactImport(
                    source_node_id=source_id,
                    source_path=parsed.path,
                    target_module_path=target_path,
                    module=binding.module,
                    local_name=binding.local_name,
                    imported_name=binding.imported_name,
                    level=binding.level,
                    evidence=ImpactEvidence(parsed.path, binding.line),
                    reexport=(
                        parsed.path.replace("\\", "/").rsplit("/", 1)[-1]
                        == "__init__.py"
                        and not binding.scope
                    ),
                    wildcard=binding.imported_name == "*",
                ))
            if binding.imported_name:
                candidates = symbols_by_file_name.get(
                    (target_path, binding.imported_name), []
                )
                target = candidates[0] if len(candidates) == 1 else None
                if target is None:
                    module_id = file_ids.get(target_path)
                    target = node_by_id.get(module_id) if module_id else None
            else:
                module_id = file_ids.get(target_path)
                target = node_by_id.get(module_id) if module_id else None
            if target is not None:
                binding_targets[(parsed.path, binding.scope, binding.local_name)] = target
                if source_id is not None and binding.imported_name:
                    add_edge(ImpactEdge(
                        source=source_id,
                        target=target.id,
                        kind="imports",
                        confidence="probable" if len(candidates) == 1 else "uncertain",
                        reason=(
                            "statically resolved imported symbol"
                            if len(candidates) == 1
                            else "imported name could not be uniquely resolved"
                        ),
                        evidence=ImpactEvidence(parsed.path, binding.line),
                    ))
                    if (
                        parsed.path.replace("\\", "/").rsplit("/", 1)[-1]
                        == "__init__.py"
                        and not binding.scope
                        and len(candidates) == 1
                    ):
                        pending_reexports.append((
                            parsed.path, binding.local_name, target,
                        ))
        bindings_by_file[parsed.path] = scoped_bindings

    for path, exported_name, target in pending_reexports:
        reexports[(path, exported_name)] = target

    for item in impact_imports:
        if item.reexport and item.imported_name is not None:
            target = binding_targets.get((
                item.source_path,
                (),
                item.local_name,
            ))
            if target is not None:
                reexports[(item.source_path, item.local_name)] = target

    for item in impact_imports:
        if item.imported_name is None:
            continue
        target = reexports.get((
            item.target_module_path, item.imported_name,
        ))
        if target is not None:
            add_edge(ImpactEdge(
                source=item.source_node_id,
                target=target.id,
                kind="imports",
                confidence="probable",
                reason="statically resolved through a package re-export",
                evidence=item.evidence,
            ))

    call_arguments: dict[tuple[str, str | None, str, int], list[CallArguments]] = defaultdict(list)
    for parsed in parsed_files:
        for fact in parsed.impact_call_arguments:
            call_arguments[(
                parsed.path, fact.caller, fact.callee, fact.line,
            )].append(fact.arguments)
    for call in calls:
        source_candidates = (
            symbols_by_file_qualified.get((call.path, call.caller), [])
            if call.caller else []
        )
        source_ambiguous = bool(call.caller and len(source_candidates) != 1)
        source_id = (
            source_candidates[0].id
            if len(source_candidates) == 1 else file_ids.get(call.path)
        )
        if source_id is None:
            continue
        args_list = call_arguments.get((
            call.path, call.caller, call.callee, call.line,
        ), [])
        args = args_list.pop(0) if args_list else None
        target: ImpactNode | None = None
        if (
            call.resolution in {"resolved", "likely"}
            and call.target_path is not None
            and call.target_qualified_name is not None
        ):
            matches = symbols_by_file_qualified.get(
                (call.target_path, call.target_qualified_name), []
            )
            if call.target_line is not None:
                target = next(
                    (item for item in matches if item.line == call.target_line), None
                )
        if call.resolution == "builtin":
            add_callsite(ImpactCallSite(
                source_node_id=source_id,
                target_node_id=None,
                callee=call.callee,
                arguments=args,
                evidence=ImpactEvidence(call.path, call.line),
                confidence=None,
            ))
            continue
        if target is None:
            unresolved_name = call.target_qualified_name or call.callee
            target = add_node(ImpactNode(
                id=component_id(
                    call.target_path or call.path,
                    f"__unresolved__:{unresolved_name}",
                    call.target_line or call.line,
                ),
                kind="function",
                name=unresolved_name,
                path=call.target_path or call.path,
                qualified_name=f"__unresolved__:{unresolved_name}",
                line=call.target_line or call.line,
                synthetic=True,
            ))
        if target is None:
            continue
        confidence: ImpactConfidence
        if call.resolution == "resolved" and not target.synthetic and not source_ambiguous:
            confidence = "confirmed"
            reason = "call target statically resolved"
        elif call.resolution == "likely" and not target.synthetic and not source_ambiguous:
            confidence = "probable"
            reason = "call target resolved with override or local-instance uncertainty"
        elif source_ambiguous:
            confidence = "uncertain"
            reason = "caller definition is ambiguous"
        else:
            confidence = "uncertain"
            reason = call.unresolved_reason or "call target not statically resolved"
        add_callsite(ImpactCallSite(
            source_node_id=source_id,
            target_node_id=target.id,
            callee=call.callee,
            arguments=args,
            evidence=ImpactEvidence(call.path, call.line),
            confidence=confidence,
        ))
        add_edge(ImpactEdge(
            source=source_id,
            target=target.id,
            kind="calls",
            confidence=confidence,
            reason=_bounded(reason),
            evidence=ImpactEvidence(call.path, call.line),
            call_arguments=args,
        ))

    for parsed in parsed_files:
        for base in parsed.impact_bases:
            derived = symbols_by_file_qualified.get(
                (base.path, base.qualified_name), []
            )
            if len(derived) != 1:
                continue
            expression_parts = tuple(base.expression.split("."))
            if not expression_parts or not all(part.isidentifier() for part in expression_parts):
                continue
            target = None
            scopes = [base.scope[:i] for i in range(len(base.scope), -1, -1)]
            for scope in scopes:
                if expression_parts[0] in parsed.assigned_names.get(scope, frozenset()):
                    break
                bindings = bindings_by_file.get(parsed.path, {}).get(
                    (scope, expression_parts[0]), []
                )
                if len(bindings) == 1:
                    binding = bindings[0]
                    candidate = binding_targets.get(
                        (parsed.path, scope, expression_parts[0])
                    )
                    if (
                        candidate is not None
                        and candidate.kind == "module"
                        and binding.module_access is not None
                        and expression_parts[:len(binding.module_access)]
                        == binding.module_access
                    ):
                        members = expression_parts[len(binding.module_access):]
                        if len(members) == 1:
                            candidates = [
                                item for item in symbols_by_file_name.get(
                                    (candidate.path, members[0]), []
                                )
                                if item.kind == "class"
                            ]
                            target = candidates[0] if len(candidates) == 1 else None
                    elif candidate is not None and candidate.kind in {"class", "db_model"}:
                        target = candidate
                    break
                if len(expression_parts) == 1:
                    candidates = [
                        item for item in symbols_by_file_qualified.get(
                            (base.path, ".".join((*scope, expression_parts[0]))), []
                        )
                        if item.kind in {"class", "db_model"}
                    ]
                    if len(candidates) == 1:
                        target = candidates[0]
                        break
                    if len(candidates) > 1:
                        break
            if target is not None and target.kind in {"class", "db_model"}:
                add_edge(ImpactEdge(
                    source=derived[0].id,
                    target=target.id,
                    kind="inherits",
                    confidence="confirmed",
                    reason="base class expression resolves to one repository class",
                    evidence=ImpactEvidence(base.path, base.line),
                ))

    for parsed in parsed_files:
        binding_index = bindings_by_file.get(parsed.path, {})
        for reference in parsed.impact_references:
            source_symbol = symbols_by_file_qualified.get(
                (reference.path, ".".join(reference.scope)), []
            )
            source_id = (
                source_symbol[0].id
                if len(source_symbol) == 1
                else file_ids.get(reference.path)
            )
            if source_id is None:
                continue
            scopes = [
                reference.scope[:i]
                for i in range(len(reference.scope), -1, -1)
            ]
            target = None
            confidence: ImpactConfidence = "confirmed"
            for scope in scopes:
                if reference.name in parsed.assigned_names.get(scope, frozenset()):
                    break
                bindings = binding_index.get((scope, reference.name), [])
                if bindings:
                    if len(bindings) == 1:
                        target = binding_targets.get(
                            (reference.path, scope, reference.name)
                        )
                        if target is not None:
                            confidence = "probable"
                    break
                candidates = symbols_by_file_qualified.get(
                    (reference.path, ".".join((*scope, reference.name))), []
                )
                if len(candidates) == 1:
                    target = candidates[0]
                    break
                if len(candidates) > 1 or reference.name in parsed.bound_names.get(scope, frozenset()):
                    break
            if target is None or target.id == source_id:
                continue
            add_edge(ImpactEdge(
                source=source_id,
                target=target.id,
                kind="references",
                confidence=confidence,
                reason="identifier reference resolves to one repository definition",
                evidence=ImpactEvidence(reference.path, reference.line),
            ))

    def resolve_model(path: str, caller: str | None, name: str) -> ImpactNode | None:
        parts = tuple(name.split("."))
        if not parts or not all(part.isidentifier() for part in parts):
            return None
        caller_scope = tuple(caller.split(".")) if caller else ()
        scopes = [caller_scope[:index] for index in range(len(caller_scope), -1, -1)]
        for scope in scopes:
            if len(parts) == 1:
                candidates = [
                    item for item in symbols_by_file_name.get((path, parts[0]), [])
                    if item.kind == "db_model"
                ]
                if len(candidates) == 1:
                    return candidates[0]
                bindings = bindings_by_file.get(path, {}).get((scope, parts[0]), [])
                if len(bindings) == 1:
                    imported = binding_targets.get((path, scope, parts[0]))
                    if imported is not None and imported.kind == "db_model":
                        return imported
            bindings = bindings_by_file.get(path, {}).get((scope, parts[0]), [])
            if len(bindings) != 1:
                continue
            binding = bindings[0]
            imported = binding_targets.get((path, scope, parts[0]))
            if imported is None or imported.kind != "module":
                continue
            access = binding.module_access or ()
            if parts[:len(access)] != access:
                continue
            member_parts = parts[len(access):]
            if len(member_parts) != 1:
                continue
            candidates = [
                item for item in symbols_by_file_name.get(
                    (imported.path, member_parts[0]), []
                )
                if item.kind == "db_model"
            ]
            if len(candidates) == 1:
                return candidates[0]
        return None

    for parsed in parsed_files:
        for operation in parsed.sqlalchemy_facts.operations:
            source_candidates = (
                symbols_by_file_qualified.get((operation.path, operation.caller), [])
                if operation.caller else []
            )
            source_id = (
                source_candidates[0].id if len(source_candidates) == 1
                else file_ids.get(operation.path)
            )
            if source_id is None:
                truncated = True
                continue
            names = operation.model_names or (None,)
            for model_name in names:
                target = (
                    resolve_model(operation.path, operation.caller, model_name)
                    if model_name is not None else None
                )
                confidence: ImpactConfidence = (
                    "uncertain" if target is None
                    else "probable"
                    if next((
                        fact.confidence
                        for fact in parsed.sqlalchemy_facts.models
                        if fact.path == target.path
                        and fact.qualified_name == target.qualified_name
                    ), "confirmed") == "probable"
                    else "confirmed"
                )
                evidence = ImpactEvidence(operation.path, operation.line)
                add_database_use(ImpactDatabaseUse(
                    source_node_id=source_id,
                    model_node_id=target.id if target is not None else None,
                    model_name=model_name,
                    operation=operation.operation,
                    access=operation.access,
                    confidence=confidence,
                    evidence=evidence,
                ))
                if target is not None:
                    add_edge(ImpactEdge(
                        source=source_id,
                        target=target.id,
                        kind="uses_model",
                        confidence=confidence,
                        reason=(
                            f"SQLAlchemy Session.{operation.operation} "
                            f"may {operation.access} this mapped model"
                        ),
                        evidence=evidence,
                        database_access=operation.access,
                        operation=operation.operation,
                    ))

    fixture_nodes: list[tuple[str, str, str, int]] = []
    test_function_nodes: list[tuple[str, TestFunctionFact]] = []
    for parsed in parsed_files:
        for fixture in parsed.test_facts.fixtures:
            matches = symbols_by_file_qualified.get(
                (parsed.path, fixture.qualified_name), []
            )
            if len(matches) == 1:
                fixture_nodes.append((
                    parsed.path, fixture.name, matches[0].id, fixture.line,
                ))
        for test in parsed.test_facts.tests:
            matches = symbols_by_file_qualified.get(
                (parsed.path, test.qualified_name), []
            )
            if len(matches) == 1 and matches[0].kind == "test":
                test_function_nodes.append((parsed.path, test))

    for test_path, test in test_function_nodes:
        test_node = symbols_by_file_qualified[
            (test_path, test.qualified_name)
        ][0]
        for fixture_name in test.fixture_names:
            visible = []
            for fixture_path, name, node_id, fixture_line in fixture_nodes:
                if name != fixture_name:
                    continue
                same_file = fixture_path == test_path
                fixture_dir = PurePosixPath(fixture_path).parent
                test_dir = PurePosixPath(test_path).parent
                shared_conftest = (
                    PurePosixPath(fixture_path).name == "conftest.py"
                    and (fixture_dir == test_dir or fixture_dir in test_dir.parents)
                )
                if same_file or shared_conftest:
                    visible.append((
                        node_id, fixture_line,
                        "confirmed" if same_file else "probable",
                    ))
            if len(visible) == 1:
                fixture_id, _, confidence = visible[0]
                add_edge(ImpactEdge(
                    source=test_node.id,
                    target=fixture_id,
                    kind="tests",
                    confidence=confidence,
                    reason=f"test parameter resolves to pytest fixture {fixture_name}",
                    evidence=ImpactEvidence(test_path, test.line),
                ))

    for edge in tuple(edges):
        source = node_by_id.get(edge.source)
        if source is None or source.kind != "test":
            continue
        if edge.kind not in {"calls", "imports", "references"}:
            continue
        add_edge(ImpactEdge(
            source=edge.source,
            target=edge.target,
            kind="tests",
            confidence=edge.confidence,
            reason=f"test is linked through a {edge.kind} relationship",
            evidence=edge.evidence,
        ))

    endpoints_by_method: dict[
        str, list[tuple[EndpointRecord, str]]
    ] = defaultdict(list)
    for item in endpoints or []:
        if item.id in endpoint_nodes:
            endpoints_by_method[item.method.upper()].append(
                (item, endpoint_nodes[item.id])
            )
    test_request_lines = {
        parsed.path: set(parsed.test_facts.http_request_lines)
        for parsed in parsed_files
    }
    for callsite in impact_callsites:
        source = node_by_id.get(callsite.source_node_id)
        arguments = callsite.arguments
        if (
            source is None
            or source.kind != "test"
            or arguments is None
            or callsite.evidence.line
            not in test_request_lines.get(callsite.evidence.path, set())
        ):
            continue
        method = callsite.callee.rsplit(".", 1)[-1].upper()
        literal_paths = set(arguments.literal_strings)
        if method == "REQUEST" and len(arguments.literal_strings) >= 2:
            method = arguments.literal_strings[0].upper()
            literal_paths.add(arguments.literal_strings[1])
        for route_path in literal_paths:
            matched_endpoints = [
                (endpoint, endpoint_node_id)
                for endpoint, endpoint_node_id in endpoints_by_method.get(method, ())
                if _endpoint_path_matches(endpoint.path, route_path)
            ]
            if not matched_endpoints:
                continue
            for _, endpoint_node_id in matched_endpoints:
                add_edge(ImpactEdge(
                    source=source.id,
                    target=endpoint_node_id,
                    kind="tests",
                    confidence=(
                        "confirmed" if len(matched_endpoints) == 1 else "probable"
                    ),
                    reason="test request method and literal path match an API endpoint",
                    evidence=callsite.evidence,
                ))

    return _build_adjacency(
        nodes,
        edges,
        impact_imports,
        impact_callsites,
        indexed_models,
        database_uses,
        test_files,
        sqlalchemy_detected,
        test_detection_available,
        truncated,
    )
