import tree_sitter_python
from tree_sitter import Language, Node, Parser

from app.schemas.repository import FunctionCall, ImportStatement, Symbol

_LANGUAGE = Language(tree_sitter_python.language())
_IMPORTS = {"import_statement", "import_from_statement", "future_import_statement"}
MAX_CALLS_PER_REPOSITORY = 10_000
MAX_CALLEE_LENGTH = 500


def _text(node: Node) -> str:
    return node.text.decode("utf-8", errors="replace")


def _imports(node: Node, path: str) -> list[ImportStatement]:
    names = [
        _text(n.child_by_field_name("name") if n.type == "aliased_import" else n)
        for n in node.children_by_field_name("name")
    ]
    lines = {"path": path, "start_line": node.start_point.row + 1,
             "end_line": node.end_point.row + 1}
    if node.type == "import_statement":
        return [ImportStatement(module=n, names=[], level=0, **lines) for n in names]
    if node.type == "future_import_statement":
        return [ImportStatement(module="__future__", names=names, level=0, **lines)]
    raw = _text(node.child_by_field_name("module_name"))
    module = raw.lstrip(".")
    if any(child.type == "wildcard_import" for child in node.children):
        names = ["*"]
    return [ImportStatement(module=module, names=names, level=len(raw) - len(module), **lines)]


def parse_python(
    source: bytes, path: str, max_calls: int = MAX_CALLS_PER_REPOSITORY
) -> tuple[list[Symbol], list[ImportStatement], list[FunctionCall], bool, bool]:
    """Parse without executing. Iterative traversal, so deep nesting cannot overflow the stack."""
    tree = Parser(_LANGUAGE).parse(source)
    symbols: list[Symbol] = []
    imports: list[ImportStatement] = []
    calls: list[FunctionCall] = []
    calls_truncated = False
    # (node, qualified scope, directly inside a class body, nearest named function)
    stack: list[tuple[Node, tuple[str, ...], bool, str | None]] = [
        (tree.root_node, (), False, None)
    ]
    while stack:
        node, scope, in_class, caller = stack.pop()
        if node.type in _IMPORTS:
            imports.extend(_imports(node, path))
            continue
        if node.type == "call":
            function = node.child_by_field_name("function")
            if function is not None:
                if len(calls) < max_calls:
                    calls.append(FunctionCall(
                        path=path,
                        caller=caller,
                        callee=_text(function)[:MAX_CALLEE_LENGTH],
                        line=node.start_point.row + 1,
                    ))
                else:
                    calls_truncated = True
        if node.type == "function_definition":
            name_node = node.child_by_field_name("name")
            if name_node is not None:
                name = _text(name_node)
                qualified_name = ".".join((*scope, name))
                symbols.append(Symbol(
                    name=name, qualified_name=qualified_name,
                    kind="method" if in_class else "function", path=path,
                    start_line=node.start_point.row + 1, end_line=node.end_point.row + 1,
                ))
                function_scope = (*scope, name)
                for child in reversed(node.named_children):
                    if child.type == "block":
                        stack.append((child, function_scope, False, qualified_name))
                    else:
                        stack.append((child, scope, in_class, caller))
                continue
        elif node.type == "class_definition":
            name_node = node.child_by_field_name("name")
            if name_node is not None:
                name = _text(name_node)
                symbols.append(Symbol(
                    name=name, qualified_name=".".join((*scope, name)), kind="class",
                    path=path, start_line=node.start_point.row + 1,
                    end_line=node.end_point.row + 1,
                ))
                class_scope = (*scope, name)
                stack.extend(
                    (child, class_scope, True, caller)
                    for child in reversed(node.named_children)
                )
                continue
        stack.extend(
            (child, scope, in_class, caller) for child in reversed(node.named_children)
        )
    return symbols, imports, calls, calls_truncated, tree.root_node.has_error
