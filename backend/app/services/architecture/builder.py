import hashlib
from collections import defaultdict

from app.schemas.repository import ImportStatement, Symbol
from app.services.architecture.base import (
    ArchitectureFileFacts,
    EndpointRecord,
    ImportFact,
    ParsedArchitectureFile,
)
from app.services.architecture.fastapi import FastAPIAdapter
from app.services.graph_service import resolve_import

MAX_ARCHITECTURE_ENDPOINTS = 500
MAX_ARCHITECTURE_STRING_LENGTH = 500
_adapters = (FastAPIAdapter(),)


def analyze_python_file(
    path: str,
    root,
    imports: list[ImportFact],
    symbols: list[Symbol],
    max_endpoints: int,
) -> tuple[ArchitectureFileFacts, bool]:
    source = ParsedArchitectureFile(path, root, tuple(imports), tuple(symbols))
    facts = ArchitectureFileFacts(path, tuple(imports), (), (), (), ())
    truncated = False
    frameworks: list[str] = []
    for adapter in _adapters:
        if not adapter.detect(source):
            continue
        result = adapter.extract_endpoints(source, max_endpoints)
        frameworks.append(adapter.framework)
        if result.facts.routers or result.facts.routes or result.facts.includes:
            facts = result.facts
        else:
            facts = ArchitectureFileFacts(
                path, tuple(imports), tuple(frameworks), (), (), ()
            )
        truncated = truncated or result.truncated
    if frameworks and facts.detected_frameworks != tuple(frameworks):
        facts = ArchitectureFileFacts(
            facts.path, facts.imports, tuple(frameworks), facts.routers,
            facts.routes, facts.includes,
        )
    return facts, truncated


def _resolve_include_target(
    fact: ArchitectureFileFacts,
    target_expression: str | None,
    files: set[str],
) -> tuple[str, str] | None:
    if not target_expression:
        return None
    parts = tuple(target_expression.split("."))
    for item in fact.imports:
        if item.scope:
            continue
        if item.imported_name is not None and parts == (item.local_name,):
            statement = ImportStatement(
                path=fact.path, module=item.module, names=[item.imported_name],
                level=item.level, start_line=1, end_line=1,
            )
            targets = resolve_import(statement, files)
            if len(targets) == 1:
                return next(iter(targets)), item.imported_name
            continue
        access = item.module_access
        if (
            item.imported_name is None and access is not None
            and parts[:len(access)] == access and len(parts) > len(access)
        ):
            statement = ImportStatement(
                path=fact.path, module=item.module, names=[],
                level=item.level, start_line=1, end_line=1,
            )
            targets = resolve_import(statement, files)
            if len(targets) == 1:
                return next(iter(targets)), ".".join(parts[len(access):])
    if len(parts) == 1:
        return fact.path, parts[0]
    return None


def build_endpoints(
    facts_by_path: list[ArchitectureFileFacts],
    max_endpoints: int = MAX_ARCHITECTURE_ENDPOINTS,
) -> tuple[list[EndpointRecord], list[str], bool]:
    files = {facts.path for facts in facts_by_path}
    facts_by_file = {facts.path: facts for facts in facts_by_path}
    instances: dict[tuple[str, str], tuple[str, str | None]] = {}
    routes: dict[tuple[str, str], list] = defaultdict(list)
    includes: dict[tuple[str, str], list] = defaultdict(list)
    for facts in facts_by_path:
        for router in facts.routers:
            instances[(facts.path, router.name)] = (router.kind, router.prefix)
        for route in facts.routes:
            routes[(facts.path, route.owner)].append(route)
        for include in facts.includes:
            target = _resolve_include_target(facts, include.target, files)
            if target is not None:
                includes[(facts.path, include.owner)].append(
                    (target[0], target[1], include.prefix)
                )

    endpoints: list[EndpointRecord] = []
    truncated = False
    def add_route(
        path: str,
        owner: str,
        prefix: str,
        ancestry: frozenset[tuple[str, str]],
    ) -> None:
        nonlocal truncated
        key = (path, owner)
        if key in ancestry:
            return
        ancestry = ancestry | {key}
        for route in routes.get(key, []):
            if len(endpoints) >= max_endpoints:
                truncated = True
                return
            route_path = (
                _join_path(prefix, route.path)
                if route.path is not None else "unresolved"
            )
            method = route.method or "unresolved"
            identity = "\0".join((
                path, str(route.line), method, route_path, route.handler,
            ))
            endpoint_id = hashlib.sha256(identity.encode()).hexdigest()[:24]
            endpoints.append(EndpointRecord(
                id=endpoint_id,
                method=method[:MAX_ARCHITECTURE_STRING_LENGTH],
                path=route_path[:MAX_ARCHITECTURE_STRING_LENGTH],
                handler=route.handler[:MAX_ARCHITECTURE_STRING_LENGTH],
                params=tuple(param[:MAX_ARCHITECTURE_STRING_LENGTH] for param in route.params),
                request_model=(
                    route.request_model[:MAX_ARCHITECTURE_STRING_LENGTH]
                    if route.request_model else None
                ),
                response_model=(
                    route.response_model[:MAX_ARCHITECTURE_STRING_LENGTH]
                    if route.response_model else None
                ),
                auth=route.auth[:MAX_ARCHITECTURE_STRING_LENGTH],
                framework="FastAPI",
                location_path=path[:MAX_ARCHITECTURE_STRING_LENGTH],
                location_line=max(1, route.handler_line),
            ))
        for target_path, target_name, extra_prefix in includes.get(key, []):
            target_fact = facts_by_file.get(target_path)
            if target_fact is None:
                continue
            target_instance = instances.get((target_path, target_name))
            if target_instance is None or target_instance[0] != "router":
                continue
            next_prefix = _join_path(
                prefix,
                extra_prefix if extra_prefix is not None else "",
                target_instance[1] if target_instance[1] is not None else "",
            )
            add_route(target_path, target_name, next_prefix, ancestry)
            if truncated:
                return

    for key, (kind, prefix) in instances.items():
        if kind == "app":
            add_route(key[0], key[1], prefix or "", frozenset())
            if truncated:
                break

    frameworks = sorted({
        framework
        for facts in facts_by_path
        for framework in facts.detected_frameworks
    })
    return endpoints, frameworks, truncated


def _join_path(*parts: str) -> str:
    if "unresolved" in parts:
        return "unresolved"
    values = [part.strip("/") for part in parts if part and part != "/"]
    return "/" + "/".join(values) if values else "/"
