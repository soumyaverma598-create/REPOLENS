import tree_sitter_python
from tree_sitter import Language, Node, Parser

from app.schemas.repository import ImportStatement, Symbol

_LANGUAGE = Language(tree_sitter_python.language())
_IMPORTS = {"import_statement", "import_from_statement", "future_import_statement"}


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


def parse_python(source: bytes, path: str) -> tuple[list[Symbol], list[ImportStatement], bool]:
    """Parse without executing. Iterative traversal, so deep nesting cannot overflow the stack."""
    tree = Parser(_LANGUAGE).parse(source)
    symbols: list[Symbol] = []
    imports: list[ImportStatement] = []
    # (node, enclosing names, directly inside a class body)
    stack: list[tuple[Node, tuple[str, ...], bool]] = [(tree.root_node, (), False)]
    while stack:
        node, scope, in_class = stack.pop()
        if node.type in _IMPORTS:
            imports.extend(_imports(node, path))
            continue
        if node.type in {"function_definition", "class_definition"}:
            name_node = node.child_by_field_name("name")
            if name_node is not None:
                name = _text(name_node)
                is_class = node.type == "class_definition"
                kind = "class" if is_class else "method" if in_class else "function"
                symbols.append(Symbol(
                    name=name, qualified_name=".".join((*scope, name)), kind=kind, path=path,
                    start_line=node.start_point.row + 1, end_line=node.end_point.row + 1,
                ))
                scope, in_class = (*scope, name), is_class
        stack.extend((child, scope, in_class) for child in reversed(node.named_children))
    return symbols, imports, tree.root_node.has_error
