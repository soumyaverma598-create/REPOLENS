from collections import deque
from dataclasses import dataclass

from app.services.impact.index import (
    DependencyIndex,
    ImpactConfidence,
    ImpactEdge,
    ImpactNode,
)

MAX_IMPACT_DEPTH = 10
MAX_TRAVERSAL_NODES = 1_000
MAX_TRAVERSAL_EDGES = 5_000
_CONFIDENCE_RANK = {"confirmed": 3, "probable": 2, "uncertain": 1}


@dataclass(frozen=True)
class ImpactPath:
    origin_id: str
    node_id: str
    depth: int
    confidence: ImpactConfidence
    path: tuple[str, ...]
    edges: tuple[ImpactEdge, ...]


@dataclass(frozen=True)
class TraversalResult:
    component: ImpactNode
    direct: tuple[ImpactPath, ...]
    indirect: tuple[ImpactPath, ...]
    dependencies: tuple[ImpactPath, ...]
    uncertain: tuple[ImpactPath, ...]
    truncated: bool
    nodes_visited: int
    edges_examined: int


def _weakest_confidence(
    current: ImpactConfidence, edge: ImpactEdge
) -> ImpactConfidence:
    if _CONFIDENCE_RANK[edge.confidence] < _CONFIDENCE_RANK[current]:
        return edge.confidence
    return current


def _selection_seeds(
    index: DependencyIndex, component: ImpactNode, max_nodes: int
) -> tuple[set[str], bool]:
    seeds = {component.id}
    if component.kind not in {"module", "class"}:
        return seeds, False
    queue = deque([component.id])
    truncated = False
    while queue:
        parent = queue.popleft()
        for edge in index.outgoing.get(parent, ()):
            if edge.kind != "contains" or edge.target in seeds:
                continue
            if len(seeds) >= max_nodes:
                truncated = True
                return seeds, truncated
            seeds.add(edge.target)
            queue.append(edge.target)
    return seeds, truncated


def _walk(
    index: DependencyIndex,
    seeds: set[str],
    *,
    reverse: bool,
    max_depth: int,
    max_nodes: int,
    max_edges: int,
) -> tuple[tuple[ImpactPath, ...], bool, int, int]:
    queue = deque(
        (seed, seed, (seed,), (), "confirmed")
        for seed in sorted(seeds)
    )
    best_depth = {seed: 0 for seed in seeds}
    results: dict[str, ImpactPath] = {}
    truncated = False
    examined_edges = 0
    visited_nodes = len(seeds)

    while queue:
        current, origin, path, path_edges, confidence = queue.popleft()
        adjacent = (
            index.incoming.get(current, ())
            if reverse
            else index.outgoing.get(current, ())
        )
        relevant = [edge for edge in adjacent if edge.kind != "contains"]
        if len(path_edges) >= max_depth:
            if relevant:
                truncated = True
            continue
        for edge in relevant:
            if examined_edges >= max_edges:
                truncated = True
                return (
                    tuple(sorted(results.values(), key=lambda item: (
                        item.depth, item.node_id, item.origin_id,
                    ))),
                    truncated,
                    visited_nodes,
                    examined_edges,
                )
            examined_edges += 1
            next_id = edge.source if reverse else edge.target
            if next_id in seeds:
                continue
            depth = len(path_edges) + 1
            previous_depth = best_depth.get(next_id)
            next_confidence = _weakest_confidence(confidence, edge)
            if previous_depth is not None and previous_depth <= depth:
                existing = results.get(next_id)
                if (
                    previous_depth == depth
                    and existing is not None
                    and _CONFIDENCE_RANK[next_confidence]
                    > _CONFIDENCE_RANK[existing.confidence]
                ):
                    results[next_id] = ImpactPath(
                        origin_id=origin,
                        node_id=next_id,
                        depth=depth,
                        confidence=next_confidence,
                        path=(*path, next_id),
                        edges=(*path_edges, edge),
                    )
                continue
            if visited_nodes >= max_nodes:
                truncated = True
                return (
                    tuple(sorted(results.values(), key=lambda item: (
                        item.depth, item.node_id, item.origin_id,
                    ))),
                    truncated,
                    visited_nodes,
                    examined_edges,
                )
            best_depth[next_id] = depth
            visited_nodes += 1
            path_record = ImpactPath(
                origin_id=origin,
                node_id=next_id,
                depth=depth,
                confidence=next_confidence,
                path=(*path, next_id),
                edges=(*path_edges, edge),
            )
            results[next_id] = path_record
            queue.append((
                next_id,
                origin,
                path_record.path,
                path_record.edges,
                next_confidence,
            ))
    return (
        tuple(sorted(results.values(), key=lambda item: (
            item.depth, item.node_id, item.origin_id,
        ))),
        truncated,
        visited_nodes,
        examined_edges,
    )


def traverse_impact(
    index: DependencyIndex,
    component_id: str,
    max_depth: int = 5,
    *,
    max_nodes: int = MAX_TRAVERSAL_NODES,
    max_edges: int = MAX_TRAVERSAL_EDGES,
) -> TraversalResult:
    """Find reverse dependents and separately report forward dependencies."""
    component = index.by_id.get(component_id)
    if component is None:
        raise KeyError(f"Unknown impact component id: {component_id}")

    hard_depth = min(max(0, max_depth), MAX_IMPACT_DEPTH)
    truncated = index.truncated or max_depth > MAX_IMPACT_DEPTH
    seeds, seeds_truncated = _selection_seeds(index, component, max_nodes)
    truncated |= seeds_truncated
    affected, affected_truncated, affected_nodes, affected_edges = _walk(
        index,
        seeds,
        reverse=True,
        max_depth=hard_depth,
        max_nodes=max_nodes,
        max_edges=max_edges,
    )
    dependencies, dependencies_truncated, dependency_nodes, dependency_edges = _walk(
        index,
        seeds,
        reverse=False,
        max_depth=hard_depth,
        max_nodes=max_nodes,
        max_edges=max_edges,
    )
    direct = tuple(path for path in affected if path.depth == 1)
    indirect = tuple(path for path in affected if path.depth > 1)
    uncertain = tuple(
        path for path in (*affected, *dependencies)
        if path.confidence == "uncertain"
    )
    return TraversalResult(
        component=component,
        direct=direct,
        indirect=indirect,
        dependencies=dependencies,
        uncertain=uncertain,
        truncated=(
            truncated
            or affected_truncated
            or dependencies_truncated
        ),
        nodes_visited=affected_nodes + dependency_nodes,
        edges_examined=affected_edges + dependency_edges,
    )
