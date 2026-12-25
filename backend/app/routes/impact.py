from typing import Literal
from urllib.parse import quote
from uuid import UUID

from fastapi import APIRouter, Query

from app.database.registry import registry
from app.errors import AppError
from app.schemas.architecture import ArchitectureLocation
from app.schemas.impact import (
    ImpactAnalyzeRequest,
    ImpactAnalysisResponse,
    ImpactComponent,
    ImpactComponentPage,
    ImpactDatabaseColumn,
    ImpactDatabaseModel,
    ImpactDatabaseRelationship,
    ImpactDatabaseUse,
    ImpactEdge,
    ImpactEndpoint,
    ImpactPath,
    ImpactRelatedTest,
    ImpactScore,
    ImpactScoreItem,
    ImpactScoreThresholds,
    ImpactScoreWeights,
    ImpactUncertainItem,
)
from app.services.architecture.base import EndpointRecord
from app.services.impact.index import (
    DependencyIndex,
    ImpactEdge as IndexEdge,
    ImpactNode,
    IndexedDatabaseModel,
)
from app.services.impact.scoring import score_impact
from app.services.impact.simulations import SimulationResult, simulate_impact
from app.services.impact.traversal import ImpactPath as TraversalPath

router = APIRouter(
    prefix="/repositories/{repository_id}/impact",
    tags=["impact"],
)

ImpactComponentKind = Literal[
    "module", "class", "function", "method", "endpoint", "db_model", "test",
]


def _source_url(record, path: str, line: int) -> str:
    encoded_path = quote(path.replace("\\", "/"), safe="/")
    return (
        f"{record.metadata.url.rstrip('/')}/blob/{record.metadata.commit_sha}/"
        f"{encoded_path}#L{max(1, line)}"
    )


def _component(
    record, node: ImpactNode, *, heuristic: bool | None = None
) -> ImpactComponent:
    return ImpactComponent(
        id=node.id,
        kind=node.kind,
        name=node.name,
        path=node.path,
        qualified_name=node.qualified_name,
        line=node.line,
        source_url=_source_url(record, node.path, node.line),
        heuristic=node.heuristic if heuristic is None else heuristic,
    )


def _normalized_name(value: str) -> str:
    return "".join(character for character in value.casefold() if character.isalnum())


def _heuristic_test_filename_matches(
    component: ImpactNode, test_path: str
) -> bool:
    filename = test_path.replace("\\", "/").rsplit("/", 1)[-1]
    if not filename.endswith(".py"):
        return False
    stem = filename[:-3]
    candidate_stem = (
        stem[5:] if stem.startswith("test_")
        else stem[:-5] if stem.endswith("_test")
        else ""
    )
    if not candidate_stem:
        return False
    names = {component.name, component.qualified_name.rsplit(".", 1)[-1]}
    if component.kind == "module":
        names.add(component.path.replace("\\", "/").rsplit("/", 1)[-1][:-3])
    return _normalized_name(candidate_stem) in {
        _normalized_name(name) for name in names if name
    }


def _edge(record, edge: IndexEdge) -> ImpactEdge:
    return ImpactEdge(
        source=edge.source,
        target=edge.target,
        kind=edge.kind,
        confidence=edge.confidence,
        reason=edge.reason,
        evidence=ArchitectureLocation(
            path=edge.evidence.path,
            line=edge.evidence.line,
        ),
        source_url=_source_url(record, edge.evidence.path, edge.evidence.line),
        database_access=edge.database_access,
        operation=edge.operation,
    )


def _path(record, index: DependencyIndex, path: TraversalPath) -> ImpactPath:
    node = index.by_id[path.node_id]
    return ImpactPath(
        component=_component(record, node),
        depth=path.depth,
        confidence=path.confidence,
        path=list(path.path),
        edges=[_edge(record, edge) for edge in path.edges],
    )


def _score_response(score) -> ImpactScore:
    return ImpactScore(
        score=score.score,
        level=score.level,
        incomplete=score.incomplete,
        incomplete_reasons=list(score.incomplete_reasons),
        items=[
            ImpactScoreItem(
                metric=item.metric,
                count=item.count,
                weight=item.weight,
                points=item.points,
                known=item.known,
            )
            for item in score.items
        ],
        weights=ImpactScoreWeights(
            direct_dependent=score.weights.direct_dependent,
            indirect_dependent=score.weights.indirect_dependent,
            affected_endpoint=score.weights.affected_endpoint,
            written_model=score.weights.written_model,
            no_related_test=score.weights.no_related_test,
        ),
        thresholds=ImpactScoreThresholds(
            low_max=score.thresholds.low_max,
            medium_max=score.thresholds.medium_max,
            high_max=score.thresholds.high_max,
        ),
        uncertain_links_not_scored=score.uncertain_links_not_scored,
    )


@router.get("/components", response_model=ImpactComponentPage)
def components(
    repository_id: UUID,
    query: str | None = Query(default=None, min_length=1, max_length=200),
    kind: ImpactComponentKind | None = None,
    offset: int = Query(default=0, ge=0),
    limit: int = Query(default=50, ge=1, le=100),
) -> ImpactComponentPage:
    record = registry.get(str(repository_id))
    nodes = record.impact_index.nodes
    if kind is not None:
        nodes = [node for node in nodes if node.kind == kind]
    if query is not None:
        folded_query = query.casefold()
        nodes = [
            node for node in nodes
            if folded_query in " ".join((
                node.name, node.qualified_name, node.path,
            )).casefold()
        ]
    return ImpactComponentPage(
        items=[
            _component(record, item) for item in nodes[offset:offset + limit]
        ],
        total=len(nodes),
        offset=offset,
        limit=limit,
    )


def _contained_ids(index: DependencyIndex, root_id: str) -> set[str]:
    members = {root_id}
    pending = [root_id]
    while pending:
        current = pending.pop()
        for edge in index.outgoing.get(current, ()):
            if edge.kind == "contains" and edge.target not in members:
                members.add(edge.target)
                pending.append(edge.target)
    return members


def _db_model_response(record, model: IndexedDatabaseModel) -> ImpactDatabaseModel:
    return ImpactDatabaseModel(
        id=model.node_id,
        name=model.name,
        table=model.table,
        columns=[
            ImpactDatabaseColumn(
                name=item.name,
                type_name=item.type_name,
                nullable=item.nullable,
                primary_key=item.primary_key,
                foreign_key=item.foreign_key,
            )
            for item in model.columns
        ],
        relationships=[
            ImpactDatabaseRelationship(name=item.name, target=item.target)
            for item in model.relationships
        ],
        location=ArchitectureLocation(path=model.path, line=model.line),
        source_url=_source_url(record, model.path, model.line),
    )


def _endpoint_response(
    record,
    endpoint: EndpointRecord,
    confidence: str,
) -> ImpactEndpoint:
    return ImpactEndpoint(
        id=endpoint.id,
        method=endpoint.method,
        path=endpoint.path,
        handler=endpoint.handler,
        request_model=endpoint.request_model,
        response_model=endpoint.response_model,
        auth=endpoint.auth,
        framework=endpoint.framework,
        location=ArchitectureLocation(
            path=endpoint.location_path,
            line=endpoint.location_line,
        ),
        source_url=_source_url(
            record, endpoint.location_path, endpoint.location_line,
        ),
        confidence=confidence,
    )


def _affected_nodes(
    index: DependencyIndex, result: SimulationResult
) -> tuple[set[str], list[TraversalPath]]:
    paths = [*result.traversal.direct, *result.traversal.indirect]
    members = _contained_ids(index, result.component.id)
    members.update(path.node_id for path in paths)
    return members, paths


@router.post("/analyze", response_model=ImpactAnalysisResponse)
def analyze(
    repository_id: UUID, body: ImpactAnalyzeRequest
) -> ImpactAnalysisResponse:
    record = registry.get(str(repository_id))
    index = record.impact_index
    if body.component_id not in index.by_id:
        raise AppError("Impact component not found in this repository", 404)
    try:
        result = simulate_impact(
            index,
            body.component_id,
            body.simulation,
            new_signature=body.new_signature,
            max_depth=body.max_depth,
        )
    except ValueError as exc:
        raise AppError(str(exc), 422) from exc

    direct = [_path(record, index, item) for item in result.traversal.direct]
    indirect = [_path(record, index, item) for item in result.traversal.indirect]
    all_paths = [*direct, *indirect]
    endpoint_paths = {
        index.by_id[item.node_id].artifact_id: item
        for item in (*result.traversal.direct, *result.traversal.indirect)
        if index.by_id[item.node_id].kind == "endpoint"
        and index.by_id[item.node_id].artifact_id is not None
    }
    endpoints_by_id = {
        item.id: item for item in record.architecture_endpoints
    }
    endpoint_results = [
        _endpoint_response(
            record,
            endpoints_by_id[artifact_id],
            path.confidence,
        )
        for artifact_id, path in sorted(endpoint_paths.items())
        if artifact_id in endpoints_by_id
    ]

    relevant_ids, _ = _affected_nodes(index, result)
    database_scope_ids = set(relevant_ids)
    database_scope_ids.update(
        path.node_id
        for path in result.traversal.dependencies
        if path.edges and all(
            edge.kind in {"calls", "handles_route"}
            for edge in path.edges
        )
    )
    models_by_id = {model.node_id: model for model in index.models}
    database_results: list[ImpactDatabaseUse] = []
    written_model_ids: set[str] = set()
    database_uses = [
        item for item in index.database_uses
        if item.source_node_id in database_scope_ids
    ]
    for item in database_uses:
        source_node = index.by_id.get(item.source_node_id)
        if source_node is None:
            continue
        model = (
            models_by_id.get(item.model_node_id)
            if item.model_node_id is not None else None
        )
        if (
            item.access == "write"
            and model is not None
            and item.source_node_id in relevant_ids
        ):
            written_model_ids.add(model.node_id)
        database_results.append(ImpactDatabaseUse(
            source=_component(record, source_node),
            model=_db_model_response(record, model) if model else None,
            model_name=item.model_name,
            operation=item.operation,
            access=item.access,
            confidence=item.confidence,
            evidence=ArchitectureLocation(
                path=item.evidence.path,
                line=item.evidence.line,
            ),
            source_url=_source_url(
                record, item.evidence.path, item.evidence.line,
            ),
        ))

    related_tests_by_id: dict[str, TraversalPath] = {}
    for path in (*result.traversal.direct, *result.traversal.indirect):
        node = index.by_id[path.node_id]
        if node.kind == "test" and node.qualified_name != "__test_file__":
            related_tests_by_id[node.id] = path
    related_tests = [
        ImpactRelatedTest(
            component=_component(record, index.by_id[node_id]),
            confidence=path.confidence,
            path=list(path.path),
            source_url=_source_url(
                record,
                index.by_id[node_id].path,
                index.by_id[node_id].line,
            ),
        )
        for node_id, path in sorted(related_tests_by_id.items())
    ]
    test_file_nodes = {
        item.path: item
        for item in index.nodes
        if item.qualified_name == "__test_file__"
    }
    linked_test_paths = {
        item.component.path for item in related_tests
    }
    heuristic_tests = []
    for test in index.test_files[:1_000]:
        if (
            test.path in linked_test_paths
            or not _heuristic_test_filename_matches(result.component, test.path)
        ):
            continue
        node = test_file_nodes.get(test.path)
        if node is not None:
            heuristic_tests.append(
                _component(record, node, heuristic=True)
            )

    uncertain: list[ImpactUncertainItem] = []
    affected_ids = {
        item.node_id for item in (*result.traversal.direct, *result.traversal.indirect)
    }
    for path in result.traversal.uncertain:
        uncertain_edge = next(
            (edge for edge in path.edges if edge.confidence == "uncertain"),
            None,
        )
        if uncertain_edge is None:
            continue
        source = index.by_id.get(uncertain_edge.source)
        target = index.by_id.get(uncertain_edge.target)
        uncertain.append(ImpactUncertainItem(
            type=(
                "affected_dependency"
                if path.node_id in affected_ids
                else "outgoing_dependency"
            ),
            reason=uncertain_edge.reason,
            source=_component(record, source) if source else None,
            target=_component(record, target) if target else None,
            evidence=ArchitectureLocation(
                path=uncertain_edge.evidence.path,
                line=uncertain_edge.evidence.line,
            ),
            source_url=_source_url(
                record, uncertain_edge.evidence.path, uncertain_edge.evidence.line,
            ),
            path=list(path.path),
        ))
    for item in result.dynamic_accesses:
        source = index.by_id.get(item.source_node_id)
        uncertain.append(ImpactUncertainItem(
            type="dynamic_access",
            reason=item.reason,
            source=_component(record, source) if source else None,
            target=_component(record, result.component),
            evidence=ArchitectureLocation(
                path=item.evidence.path,
                line=item.evidence.line,
            ),
            source_url=_source_url(
                record, item.evidence.path, item.evidence.line,
            ),
        ))
    for item in result.call_checks:
        if item.status != "uncertain":
            continue
        source = index.by_id.get(item.source_node_id)
        uncertain.append(ImpactUncertainItem(
            type="parameter_call",
            reason=item.message,
            source=_component(record, source) if source else None,
            target=_component(record, result.component),
            evidence=ArchitectureLocation(
                path=item.evidence.path,
                line=item.evidence.line,
            ),
            source_url=_source_url(
                record, item.evidence.path, item.evidence.line,
            ),
        ))
    for item in database_results:
        if item.confidence == "uncertain":
            uncertain.append(ImpactUncertainItem(
                type="database_access",
                reason=f"Database target for {item.operation} was not statically resolved",
                source=item.source,
                target=None,
                evidence=item.evidence,
                source_url=item.source_url,
            ))

    database_truncated = len(database_results) > 1_000
    uncertain_truncated = len(uncertain) > 1_000
    test_files_truncated = len(index.test_files) > 1_000
    warnings = list(result.warnings)
    if not record.architecture_frameworks:
        warnings.append("API endpoint linking is unavailable because no supported framework was detected.")
    elif "FastAPI" not in record.architecture_frameworks:
        warnings.append("Only FastAPI endpoint links are currently supported.")
    if record.architecture_truncated:
        warnings.append("Endpoint extraction was truncated.")
    if not index.sqlalchemy_detected:
        warnings.append("SQLAlchemy was not detected; database links are unavailable.")
    if index.sqlalchemy_detected and not index.models:
        warnings.append("No statically recognized SQLAlchemy declarative models were found.")
    if not index.test_files:
        warnings.append("No pytest/unittest test files were statically recognized.")
    warnings.append("Related tests are static links, not a claim of test coverage.")
    if record.metadata.total_files > record.metadata.python_files:
        warnings.append("Only Python source is analyzed; other languages may contain additional dependencies or tests.")
    if database_truncated or uncertain_truncated or test_files_truncated:
        warnings.append(
            "Some related database, uncertain, or heuristic test items were omitted at the response limit."
        )

    endpoint_score_ids = (
        {item.id for item in endpoint_results}
        if "FastAPI" in record.architecture_frameworks
        and not record.architecture_truncated
        else None
    )
    written_model_score_ids = (
        written_model_ids
        if index.sqlalchemy_detected and index.models and not index.truncated
        else None
    )
    has_related_tests = (
        True if related_tests
        else None if heuristic_tests or not index.test_detection_available
        else False
    )
    incomplete_reasons = []
    if record.metadata.total_files > record.metadata.python_files:
        incomplete_reasons.append("Non-Python source files are outside this analysis.")
    if record.architecture_truncated:
        incomplete_reasons.append("API endpoint extraction was truncated.")
    if index.sqlalchemy_detected and not index.models:
        incomplete_reasons.append("SQLAlchemy model/write relationships were not established.")
    if any(
        item.confidence == "uncertain" or item.access == "unknown"
        for item in database_results
    ):
        incomplete_reasons.append(
            "Some related database operations or model targets are unresolved."
        )
    if heuristic_tests:
        incomplete_reasons.append(
            "Only heuristic test filename matches are available."
        )
    if (
        database_truncated or uncertain_truncated or test_files_truncated
    ):
        incomplete_reasons.append(
            "Related database, uncertain, or test-file results were truncated."
        )
    score = score_impact(
        result,
        affected_endpoints=endpoint_score_ids,
        written_models=written_model_score_ids,
        has_related_tests=has_related_tests,
        additional_incomplete_reasons=incomplete_reasons,
    )

    if len(database_results) > 1_000:
        database_results = database_results[:1_000]
    if len(uncertain) > 1_000:
        uncertain = uncertain[:1_000]
    return ImpactAnalysisResponse(
        component=_component(record, result.component),
        simulation=result.simulation,
        commit_sha=record.metadata.commit_sha,
        score=_score_response(score),
        direct=direct,
        indirect=indirect,
        endpoints=endpoint_results,
        database=database_results,
        tests=related_tests,
        heuristic_tests=heuristic_tests,
        paths=all_paths,
        uncertain=uncertain,
        warnings=list(dict.fromkeys(warnings)),
        truncated=(
            result.truncated
            or record.architecture_truncated
            or database_truncated
            or uncertain_truncated
            or test_files_truncated
        ),
    )
