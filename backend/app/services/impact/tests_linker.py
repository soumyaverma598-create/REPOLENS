from dataclasses import dataclass

from tree_sitter import Node

from app.services.architecture.base import ImportFact
from app.schemas.repository import Symbol


@dataclass(frozen=True)
class TestFunctionFact:
    qualified_name: str
    line: int
    heuristic: bool
    fixture_names: tuple[str, ...]


@dataclass(frozen=True)
class FixtureFunctionFact:
    qualified_name: str
    name: str
    line: int


@dataclass(frozen=True)
class TestFileFact:
    path: str
    heuristic: bool


@dataclass(frozen=True)
class TestFileFacts:
    tests: tuple[TestFunctionFact, ...]
    fixtures: tuple[FixtureFunctionFact, ...]
    file: TestFileFact | None
    truncated: bool = False
    http_request_lines: tuple[int, ...] = ()

    @property
    def fact_count(self) -> int:
        return len(self.tests) + len(self.fixtures) + int(self.file is not None)


def _text(node: Node | None) -> str:
    return node.text.decode("utf-8", errors="replace") if node is not None else ""


def _walk(root: Node):
    stack = [root]
    while stack:
        node = stack.pop()
        yield node
        stack.extend(reversed(node.named_children))


def _callee_parts(node: Node | None) -> tuple[str, ...] | None:
    if node is None:
        return None
    if node.type == "identifier":
        return (_text(node),)
    if node.type != "attribute":
        return None
    parent = _callee_parts(node.child_by_field_name("object"))
    attribute = node.child_by_field_name("attribute")
    return (*parent, _text(attribute)) if parent and attribute is not None else None


def _is_imported(
    parts: tuple[str, ...] | None,
    imports: tuple[ImportFact, ...],
    module_prefix: str,
    names: set[str],
) -> bool:
    if not parts:
        return False
    for item in imports:
        if item.scope or not item.module.startswith(module_prefix):
            continue
        if (
            item.imported_name in names
            and item.local_name == parts[0]
            and len(parts) == 1
        ):
            return True
        access = item.module_access
        if (
            item.imported_name is None
            and access is not None
            and parts[:len(access)] == access
            and parts[len(access):]
            and parts[len(access):][-1] in names
            and item.module.startswith(module_prefix)
        ):
            return True
    return False


def _test_path(path: str) -> bool:
    normalized = path.replace("\\", "/")
    filename = normalized.rsplit("/", 1)[-1]
    return (
        filename.startswith("test_")
        or filename.endswith("_test.py")
        or "/tests/" in f"/{normalized}/"
    )


def _function_parameters(function: Node) -> tuple[str, ...]:
    parameters = function.child_by_field_name("parameters")
    if parameters is None:
        return ()
    names = []
    for parameter in parameters.named_children:
        if parameter.type not in {
            "identifier", "typed_parameter", "default_parameter",
            "typed_default_parameter",
        }:
            continue
        name = (
            parameter if parameter.type == "identifier"
            else parameter.child_by_field_name("name")
        )
        if name is None:
            name = next(
                (
                    child for child in parameter.named_children
                    if child.type == "identifier"
                ),
                None,
            )
        if name is not None and _text(name) not in {"self", "cls"}:
            names.append(_text(name)[:500])
    return tuple(names)


def _scope_name(
    node: Node, symbols_by_line: dict[int, Symbol], classes_by_line: dict[int, str]
) -> str:
    current = node.parent
    while current is not None:
        if current.type in {"function_definition", "async_function_definition"}:
            symbol = symbols_by_line.get(current.start_point.row + 1)
            if symbol is not None:
                return symbol.qualified_name
        if current.type == "class_definition":
            qualified_name = classes_by_line.get(current.start_point.row + 1)
            if qualified_name is not None:
                return qualified_name
        current = current.parent
    return ""


def _http_client_constructor(
    parts: tuple[str, ...] | None, imports: tuple[ImportFact, ...]
) -> bool:
    return any(
        _is_imported(parts, imports, prefix, {"TestClient", "Client", "AsyncClient"})
        for prefix in ("fastapi.testclient", "starlette.testclient", "httpx")
    )


def _http_request_lines(
    root: Node,
    imports: tuple[ImportFact, ...],
    symbols_by_line: dict[int, Symbol],
    classes_by_line: dict[int, str],
    tests: list[TestFunctionFact],
) -> tuple[int, ...]:
    test_by_scope = {test.qualified_name: test for test in tests}
    client_names: dict[str, set[str]] = {}
    assignments: dict[tuple[str, str], list[bool]] = {}
    assigned_names: dict[str, set[str]] = {}
    for item in imports:
        if (
            not item.scope
            and item.imported_name is None
            and item.module in {"requests", "httpx"}
        ):
            client_names.setdefault("", set()).add(item.local_name)

    nodes = list(_walk(root))
    for node in nodes:
        if node.type not in {"assignment", "annotated_assignment"}:
            continue
        left = node.child_by_field_name("left")
        value = node.child_by_field_name("right")
        if value is None:
            value = node.child_by_field_name("value")
        if left is None or left.type != "identifier":
            continue
        scope = _scope_name(node, symbols_by_line, classes_by_line)
        name = _text(left)
        assigned_names.setdefault(scope, set()).add(name)
        is_client = (
            value is not None
            and value.type == "call"
            and _http_client_constructor(
                _callee_parts(value.child_by_field_name("function")),
                imports,
            )
        )
        assignments.setdefault((scope, name), []).append(is_client)
    for (scope, name), writes in assignments.items():
        if len(writes) == 1 and writes[0]:
            client_names.setdefault(scope, set()).add(name)

    request_methods = {
        "GET", "POST", "PUT", "PATCH", "DELETE", "OPTIONS", "HEAD", "REQUEST",
    }
    imported_request_methods = {
        method.lower() for method in request_methods
    }
    request_lines: set[int] = set()
    for node in nodes:
        if node.type != "call":
            continue
        scope = _scope_name(node, symbols_by_line, classes_by_line)
        test = test_by_scope.get(scope)
        if test is None:
            continue
        parts = _callee_parts(node.child_by_field_name("function"))
        if not parts or parts[-1].upper() not in request_methods:
            continue
        method = parts[-1].upper()
        receiver = ".".join(parts[:-1])
        is_client_call = bool(receiver) and (
            receiver in client_names.get(scope, set())
            or (
                receiver in client_names.get("", set())
                and receiver not in test.fixture_names
                and receiver not in assigned_names.get(scope, set())
            )
        )
        is_imported_request = not receiver and any(
            _is_imported(parts, imports, prefix, imported_request_methods)
            for prefix in ("requests", "httpx")
        )
        if is_client_call or is_imported_request:
            request_lines.add(node.start_point.row + 1)
    return tuple(sorted(request_lines))


def extract_test_facts(
    path: str,
    root: Node,
    imports: tuple[ImportFact, ...],
    symbols: list[Symbol],
    *,
    max_facts: int = 10_000,
) -> TestFileFacts:
    normalized = path.replace("\\", "/")
    filename_candidate = _test_path(normalized)
    symbol_by_line = {
        symbol.start_line: symbol
        for symbol in symbols if symbol.kind in {"function", "method"}
    }
    testcase_classes: set[str] = set()
    class_by_line = {
        symbol.start_line: symbol.qualified_name
        for symbol in symbols if symbol.kind == "class"
    }
    class_nodes = [
        node for node in _walk(root)
        if node.type == "class_definition"
    ]
    for node in class_nodes:
        qualified = class_by_line.get(node.start_point.row + 1)
        bases = node.child_by_field_name("superclasses")
        if qualified is None or bases is None:
            continue
        if any(
            _is_imported(
                _callee_parts(base), imports, "unittest", {"TestCase"},
            )
            for base in bases.named_children
        ):
            testcase_classes.add(qualified)
    available_facts = max(0, max_facts - int(bool(filename_candidate or testcase_classes)))

    tests: list[TestFunctionFact] = []
    fixtures: list[FixtureFunctionFact] = []
    for node in _walk(root):
        if node.type == "decorated_definition":
            function = next(
                (
                    child for child in node.named_children
                    if child.type in {"function_definition", "async_function_definition"}
                ),
                None,
            )
            if function is not None:
                symbol = symbol_by_line.get(function.start_point.row + 1)
                if symbol is not None:
                    decorators = [
                        child.named_children[0]
                        for child in node.named_children
                        if child.type == "decorator" and child.named_children
                    ]
                    if any(
                        (
                            _is_imported(
                                _callee_parts(
                                    decorator.child_by_field_name("function")
                                    if decorator.type == "call" else decorator
                                ),
                                imports,
                                "pytest",
                                {"fixture"},
                            )
                        )
                        for decorator in decorators
                    ):
                        name = symbol.name
                        if len(fixtures) < available_facts:
                            fixtures.append(FixtureFunctionFact(
                                qualified_name=symbol.qualified_name,
                                name=name[:500],
                                line=symbol.start_line,
                            ))
                        else:
                            return TestFileFacts(
                                tuple(tests), tuple(fixtures),
                                TestFileFact(path, True) if filename_candidate else None,
                                True,
                            )
        if node.type not in {"function_definition", "async_function_definition"}:
            continue
        symbol = symbol_by_line.get(node.start_point.row + 1)
        if symbol is None or not symbol.name.startswith("test_"):
            continue
        parent_class = symbol.qualified_name.rpartition(".")[0]
        is_unittest_test = parent_class in testcase_classes
        if not is_unittest_test and not filename_candidate:
            continue
        if len(tests) + len(fixtures) >= available_facts:
            return TestFileFacts(
                tuple(tests), tuple(fixtures),
                TestFileFact(path, True) if filename_candidate else None,
                True,
            )
        tests.append(TestFunctionFact(
            qualified_name=symbol.qualified_name,
            line=symbol.start_line,
            heuristic=not is_unittest_test,
            fixture_names=_function_parameters(node),
        ))

    http_request_lines = _http_request_lines(
        root, imports, symbol_by_line, class_by_line, tests,
    )
    if filename_candidate and max_facts > 0:
        file_fact = TestFileFact(path, True)
    elif testcase_classes and max_facts > 0:
        file_fact = TestFileFact(path, False)
    else:
        file_fact = None
    return TestFileFacts(
        tuple(tests),
        tuple(fixtures),
        file_fact,
        truncated=(filename_candidate or bool(testcase_classes)) and max_facts <= 0,
        http_request_lines=http_request_lines,
    )
