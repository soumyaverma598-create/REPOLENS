from pathlib import PurePosixPath

import networkx as nx

from app.schemas.repository import Graph, GraphEdge, GraphNode, ImportStatement


def _module_path(base: PurePosixPath, module: str, files: set[str]) -> str | None:
    target = base.joinpath(*module.split(".")) if module else base
    candidates = [str(target / "__init__.py")]
    if module:
        candidates.append(f"{target}.py")
    return next((c for c in candidates if c in files), None)


def _roots(importer: PurePosixPath, files: set[str]) -> list[PurePosixPath]:
    """Likely import roots: repo root, src/, and non-package ancestors of the importer."""
    roots = [PurePosixPath("."), PurePosixPath("src")]
    roots += [p for p in importer.parents if str(p / "__init__.py") not in files]
    return list(dict.fromkeys(roots))


def resolve_import(item: ImportStatement, files: set[str]) -> set[str]:
    importer = PurePosixPath(item.path)
    if item.level:
        if item.level > len(importer.parents):
            return set()
        bases = [importer.parents[item.level - 1]]
    else:
        bases = _roots(importer, files)
    for base in bases:
        package = _module_path(base, item.module, files)
        if not item.names:
            if package:
                return {package}
            continue
        targets: set[str] = set()
        for name in item.names:  # in `from a import b`, b may be a submodule or an attribute
            submodule = f"{item.module}.{name}" if item.module else name
            found = None if name == "*" else _module_path(base, submodule, files)
            if target := found or package:
                targets.add(target)
        if targets:
            return targets
    return set()


def build_graph(paths: list[str], imports: list[ImportStatement]) -> Graph:
    files = set(paths)
    graph = nx.DiGraph()
    graph.add_nodes_from(sorted(files))
    for item in imports:
        targets = resolve_import(item, files) - {item.path}  # a package re-export is not a cycle
        graph.add_edges_from((item.path, target) for target in targets)
    # Strongly connected components are linear time; listing every cycle can be exponential.
    cycles = sorted(
        sorted(c) for c in nx.strongly_connected_components(graph)
        if len(c) > 1
    )
    return Graph(
        nodes=[
            GraphNode(
                id=n, incoming=sorted(graph.predecessors(n)), outgoing=sorted(graph.successors(n)),
                in_degree=graph.in_degree(n), out_degree=graph.out_degree(n),
            )
            for n in graph.nodes
        ],
        edges=[GraphEdge(source=s, target=t) for s, t in sorted(graph.edges)],
        circular_dependencies=cycles,
    )
