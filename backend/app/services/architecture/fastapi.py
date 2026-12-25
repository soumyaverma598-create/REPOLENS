import ast
from collections import Counter

from tree_sitter import Node

from app.services.architecture.base import (
    AdapterResult,
    ArchitectureFileFacts,
    ImportFact,
    IncludeFact,
    ParsedArchitectureFile,
    RouteFact,
    RouterFact,
)

_HTTP_METHODS = {
    "get", "post", "put", "delete", "patch", "options", "head", "trace",
}
_SECURITY_PREFIXES = ("OAuth2", "HTTPBearer", "HTTPBasic", "APIKey")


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
    if parent is None or attribute is None:
        return None
    return (*parent, _text(attribute))


def _arguments(call: Node) -> list[Node]:
    arguments = call.child_by_field_name("arguments")
    return list(arguments.named_children) if arguments is not None else []


def _keyword(call: Node, name: str) -> Node | None:
    for argument in _arguments(call):
        if argument.type == "keyword_argument" and _text(
            argument.child_by_field_name("name")
        ) == name:
            return argument.child_by_field_name("value")
    return None


def _literal_string(node: Node | None) -> str | None:
    if node is None or node.type != "string":
        return None
    try:
        value = ast.literal_eval(_text(node))
    except (SyntaxError, ValueError):
        return None
    return value if isinstance(value, str) else None


def _literal_strings(node: Node | None) -> list[str] | None:
    if node is None or node.type not in {"list", "tuple", "set"}:
        return None
    values = [_literal_string(item) for item in node.named_children]
    return [value for value in values if value is not None] if all(
        value is not None for value in values
    ) else None


def _matches_import(
    parts: tuple[str, ...] | None, imports: tuple[ImportFact, ...], names: set[str]
) -> bool:
    if not parts:
        return False
    for item in imports:
        if item.scope:
            continue
        if (
            item.imported_name in names
            and item.local_name == parts[0]
            and len(parts) == 1
            and item.module.startswith("fastapi")
        ):
            return True
        access = item.module_access
        if (
            item.imported_name is None
            and access is not None
            and parts[:len(access)] == access
            and ".".join(item.module.split(".") + list(parts[len(access):]))
            .startswith("fastapi.")
            and parts[len(access):]
            and parts[len(access)] in names
        ):
            return True
    return False


def _is_constructor(
    call: Node, imports: tuple[ImportFact, ...], kind: str
) -> bool:
    parts = _callee_parts(call.child_by_field_name("function"))
    return _matches_import(parts, imports, {kind})


def _module_statements(root: Node):
    for node in root.named_children:
        if node.type == "expression_statement" and node.named_children:
            yield node.named_children[0]
        else:
            yield node


def _instance_assignments(source: ParsedArchitectureFile) -> dict[str, RouterFact]:
    candidates: dict[str, list[RouterFact]] = {}
    for statement in _module_statements(source.root):
        if statement.type not in {"assignment", "annotated_assignment"}:
            continue
        name = statement.child_by_field_name("left")
        value = statement.child_by_field_name("right")
        if value is None:
            value = statement.child_by_field_name("value")
        if name is None or name.type != "identifier":
            continue
        kind = None
        if value is not None and value.type == "call":
            if _is_constructor(value, source.imports, "FastAPI"):
                kind = "app"
            elif _is_constructor(value, source.imports, "APIRouter"):
                kind = "router"
        if kind is None:
            continue
        prefix_node = _keyword(value, "prefix")
        prefix = (
            _literal_string(prefix_node)
            if prefix_node is None or _literal_string(prefix_node) is not None
            else "unresolved"
        )
        candidates.setdefault(_text(name), []).append(RouterFact(
            name=_text(name),
            kind=kind,
            prefix=prefix,
            line=statement.start_point.row + 1,
        ))

    writes: Counter[str] = Counter()
    for statement in _module_statements(source.root):
        if statement.type in {"assignment", "annotated_assignment", "augmented_assignment"}:
            left = statement.child_by_field_name("left")
            if left is not None and left.type == "identifier":
                writes[_text(left)] += 1
    return {
        name: facts[0]
        for name, facts in candidates.items()
        if len(facts) == 1 and writes[name] == 1
    }


def _params(function: Node) -> tuple[str, ...]:
    parameters = function.child_by_field_name("parameters")
    if parameters is None:
        return ()
    result: list[str] = []
    for parameter in parameters.named_children:
        if parameter.type in {"identifier", "typed_parameter", "typed_default_parameter"}:
            name = parameter if parameter.type == "identifier" else parameter.child_by_field_name("name")
            annotation = parameter.child_by_field_name("type")
            if name is not None:
                value = _text(name)
                if annotation is not None:
                    value += f": {_text(annotation)}"
                result.append(value[:500])
        elif parameter.type in {"list_splat_pattern", "dictionary_splat_pattern"}:
            result.append(_text(parameter)[:500])
    return tuple(result)


def _request_model(function: Node) -> str | None:
    parameters = function.child_by_field_name("parameters")
    if parameters is None:
        return None
    for parameter in parameters.named_children:
        annotation = parameter.child_by_field_name("type")
        if annotation is None:
            continue
        text = _text(annotation)
        if any(token in text for token in ("Depends", "Request", "Response")):
            continue
        candidate = (
            text[len("Annotated["):].split(",", 1)[0].strip()
            if text.startswith("Annotated[")
            else text.split("[", 1)[0].strip()
        )
        if candidate and candidate not in {
            "str", "int", "float", "bool", "bytes", "dict", "list", "set", "tuple",
        }:
            return candidate[:500]
    return None


def _auth_evidence(
    function: Node, imports: tuple[ImportFact, ...], decorators: list[Node]
) -> str:
    for decorator in decorators:
        parts = _callee_parts(
            decorator.child_by_field_name("function")
            if decorator.type == "call" else decorator
        )
        if parts and parts[-1] == "login_required":
            return "login_required decorator"

    for call in _walk(function):
        if call.type != "call":
            continue
        parts = _callee_parts(call.child_by_field_name("function"))
        if _matches_import(parts, imports, {"Security"}):
            return "FastAPI Security dependency"
        if _matches_import(parts, imports, {"Depends"}):
            for nested in _walk(call):
                if nested.id == call.id or nested.type != "call":
                    continue
                nested_parts = _callee_parts(nested.child_by_field_name("function"))
                if not nested_parts:
                    continue
                for item in imports:
                    if (
                        not item.scope
                        and item.module.startswith("fastapi.security")
                        and item.imported_name == nested_parts[-1]
                        and item.local_name == nested_parts[0]
                        and nested_parts[-1].startswith(_SECURITY_PREFIXES)
                    ):
                        return f"FastAPI security dependency: {nested_parts[-1]}"
    return "unknown"


class FastAPIAdapter:
    framework = "FastAPI"

    def detect(self, source: ParsedArchitectureFile) -> bool:
        recognized_constructor = any(
            call.type == "call"
            and (
                _is_constructor(call, source.imports, "FastAPI")
                or _is_constructor(call, source.imports, "APIRouter")
            )
            for call in _walk(source.root)
        )
        return recognized_constructor

    def extract_endpoints(
        self, source: ParsedArchitectureFile, max_endpoints: int
    ) -> AdapterResult:
        detected = self.detect(source)
        facts = ArchitectureFileFacts(
            path=source.path,
            imports=source.imports,
            detected_frameworks=(self.framework,) if detected else (),
            routers=(),
            routes=(),
            includes=(),
        )
        if not detected:
            return AdapterResult(False, facts)

        instances = _instance_assignments(source)
        routes: list[RouteFact] = []
        includes: list[IncludeFact] = []
        symbols_by_line = {
            symbol.start_line: symbol.qualified_name
            for symbol in source.symbols
            if symbol.kind in {"function", "method"}
        }
        for node in _walk(source.root):
            if node.type == "decorated_definition":
                function = next(
                    (child for child in node.named_children
                     if child.type in {"function_definition", "async_function_definition"}),
                    None,
                )
                if function is None:
                    continue
                function_line = function.start_point.row + 1
                handler = symbols_by_line.get(function_line)
                if handler is None:
                    continue
                decorators = [
                    child for child in node.named_children if child.type == "decorator"
                ]
                for decorator in decorators:
                    expression = decorator.named_children[0] if decorator.named_children else None
                    call = expression if expression and expression.type == "call" else None
                    parts = _callee_parts(
                        call.child_by_field_name("function") if call else expression
                    )
                    if parts is None or len(parts) < 2 or parts[-2] not in instances:
                        continue
                    route_name = parts[-1]
                    if route_name in _HTTP_METHODS:
                        methods: list[str] | None = [route_name.upper()]
                    elif route_name in {"api_route", "get"}:
                        raw_methods = _literal_strings(_keyword(call, "methods")) if call else None
                        methods = raw_methods if raw_methods is not None else (
                            ["GET"] if route_name == "api_route" and call is not None
                            and _keyword(call, "methods") is None else None
                        )
                        if route_name == "get":
                            methods = ["GET"]
                    else:
                        continue
                    path_node = _arguments(call)[0] if call and _arguments(call) else None
                    route_path = _literal_string(path_node)
                    methods = [method.upper() for method in methods] if methods else None
                    response_model_node = _keyword(call, "response_model") if call else None
                    route_auth = _auth_evidence(function, source.imports, decorators)
                    for method in methods or [None]:
                        if len(routes) >= max_endpoints:
                            return AdapterResult(
                                True,
                                ArchitectureFileFacts(
                                    source.path, source.imports, (self.framework,),
                                    tuple(instances.values()), tuple(routes),
                                    tuple(includes),
                                ),
                                True,
                            )
                        routes.append(RouteFact(
                            owner=parts[-2],
                            method=method,
                            path=route_path,
                            handler=handler,
                            params=_params(function),
                            request_model=_request_model(function),
                            response_model=(
                                _text(response_model_node)[:500]
                                if response_model_node is not None else None
                            ),
                            auth=route_auth,
                            line=decorator.start_point.row + 1,
                            handler_line=function_line,
                        ))

            if node.type != "call":
                continue
            parts = _callee_parts(node.child_by_field_name("function"))
            if parts is None or len(parts) != 2 or parts[0] not in instances:
                continue
            arguments = _arguments(node)
            if parts[1] == "include_router":
                target_node = next(
                    (argument for argument in arguments
                     if argument.type != "keyword_argument"),
                    None,
                )
                includes.append(IncludeFact(
                    owner=parts[0],
                    target=_text(target_node)[:500] if target_node is not None else None,
                    prefix=(
                        _literal_string(_keyword(node, "prefix"))
                        if _keyword(node, "prefix") is None
                        or _literal_string(_keyword(node, "prefix")) is not None
                        else "unresolved"
                    ),
                    line=node.start_point.row + 1,
                ))
                continue
            if parts[1] != "add_api_route":
                continue
            path_node = next(
                (argument for argument in arguments
                 if argument.type != "keyword_argument"),
                None,
            )
            handler_node = next(
                (argument for argument in arguments
                 if argument.type != "keyword_argument" and argument.id != (
                     path_node.id if path_node is not None else None
                 )),
                None,
            )
            if handler_node is None:
                handler_node = _keyword(node, "endpoint")
            methods_node = _keyword(node, "methods")
            methods = _literal_strings(methods_node) if methods_node else ["GET"]
            method_values = [value.upper() for value in methods] if methods else [None]
            handler = _text(handler_node)[:500] if handler_node is not None else "unresolved"
            for method in method_values:
                if len(routes) >= max_endpoints:
                    return AdapterResult(
                        True,
                        ArchitectureFileFacts(
                            source.path, source.imports, (self.framework,),
                            tuple(instances.values()), tuple(routes), tuple(includes),
                        ),
                        True,
                    )
                routes.append(RouteFact(
                    owner=parts[0],
                    method=method,
                    path=_literal_string(path_node),
                    handler=handler,
                    params=(),
                    request_model=None,
                    response_model=(
                        _text(_keyword(node, "response_model"))[:500]
                        if _keyword(node, "response_model") is not None else None
                    ),
                    auth="unknown",
                    line=node.start_point.row + 1,
                    handler_line=node.start_point.row + 1,
                ))

        facts = ArchitectureFileFacts(
            path=source.path,
            imports=source.imports,
            detected_frameworks=(self.framework,),
            routers=tuple(instances.values()),
            routes=tuple(routes),
            includes=tuple(includes),
        )
        return AdapterResult(True, facts, False)
