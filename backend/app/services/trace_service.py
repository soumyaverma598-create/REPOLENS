from collections import defaultdict

from app.errors import AppError
from app.models.repository import RepositoryRecord
from app.schemas.repository import FunctionCall, TraceNode, TraceResponse

MAX_TRACE_DEPTH = 10
MAX_TRACE_NODES = 1_000


def build_trace(
    record: RepositoryRecord, path: str, symbol_name: str, max_depth: int
) -> TraceResponse:
    definitions = {
        (symbol.path, symbol.qualified_name): symbol
        for symbol in record.symbols
        if symbol.kind in {"function", "method"}
    }
    root_symbol = definitions.get((path, symbol_name))
    if root_symbol is None:
        raise AppError("Function or method not found in this repository", 404)
    matching = [
        symbol for symbol in record.symbols
        if symbol.path == path and symbol.qualified_name == symbol_name
        and symbol.kind in {"function", "method"}
    ]
    if len(matching) != 1:
        raise AppError("Function or method is ambiguous in this file", 409)

    calls_by_caller: dict[tuple[str, str], list[FunctionCall]] = defaultdict(list)
    for call in record.calls:
        if call.caller is not None:
            calls_by_caller[(call.path, call.caller)].append(call)
    for calls in calls_by_caller.values():
        calls.sort(key=lambda call: (call.line, call.callee))

    root = TraceNode(
        file=root_symbol.path,
        qualified_name=root_symbol.qualified_name,
        definition_line=root_symbol.start_line,
        call_file=None,
        call_line=None,
        confidence="root",
    )
    truncated = False
    node_count = 1
    depth_limit = min(max_depth, MAX_TRACE_DEPTH)

    def expand(
        parent: TraceNode,
        target_key: tuple[str, str],
        depth: int,
        ancestors: frozenset[tuple[str, str]],
    ) -> None:
        nonlocal truncated, node_count
        outgoing = calls_by_caller.get(target_key, [])
        if depth >= depth_limit:
            if outgoing:
                parent.stop_reason = "depth_limit"
                truncated = True
            return
        for call in outgoing:
            if node_count >= MAX_TRACE_NODES:
                parent.stop_reason = "node_limit"
                truncated = True
                return
            target_key = (
                (call.target_path, call.target_qualified_name)
                if call.resolution in {"resolved", "likely"}
                and call.target_path is not None
                and call.target_qualified_name is not None
                else None
            )
            target = definitions.get(target_key) if target_key is not None else None
            if target is None:
                child = TraceNode(
                    file=call.path,
                    qualified_name=call.callee,
                    definition_line=None,
                    call_file=call.path,
                    call_line=call.line,
                    confidence=(
                        "builtin" if call.resolution == "builtin" else "unresolved"
                    ),
                    unresolved_reason=(
                        None if call.resolution == "builtin"
                        else call.unresolved_reason or "target_not_found"
                    ),
                )
            else:
                child = TraceNode(
                    file=target.path,
                    qualified_name=target.qualified_name,
                    definition_line=target.start_line,
                    call_file=call.path,
                    call_line=call.line,
                    confidence=call.resolution,
                    unresolved_reason=None,
                )
            parent.children.append(child)
            node_count += 1
            if target_key is None or target is None:
                continue
            if target_key in ancestors:
                child.stop_reason = "recursion"
                continue
            expand(child, target_key, depth + 1, ancestors | {target_key})

    root_key = (root_symbol.path, root_symbol.qualified_name)
    expand(root, root_key, 0, frozenset({root_key}))
    return TraceResponse(root=root, truncated=truncated, node_count=node_count)
