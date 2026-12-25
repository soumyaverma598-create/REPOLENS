import ast
from dataclasses import dataclass
from typing import Literal

from tree_sitter import Node

from app.services.architecture.base import ImportFact

DatabaseAccess = Literal["read", "write", "unknown"]


@dataclass(frozen=True)
class DatabaseColumnFact:
    name: str
    type_name: str | None
    nullable: bool | None
    primary_key: bool
    foreign_key: str | None


@dataclass(frozen=True)
class DatabaseRelationshipFact:
    name: str
    target: str | None


@dataclass(frozen=True)
class DatabaseModelFact:
    path: str
    name: str
    qualified_name: str
    line: int
    table: str | None
    columns: tuple[DatabaseColumnFact, ...]
    relationships: tuple[DatabaseRelationshipFact, ...]
    confidence: Literal["confirmed", "probable"]


@dataclass(frozen=True)
class DatabaseOperationFact:
    path: str
    caller: str | None
    model_names: tuple[str, ...]
    operation: str
    access: DatabaseAccess
    line: int


@dataclass(frozen=True)
class SQLAlchemyFileFacts:
    detected: bool
    models: tuple[DatabaseModelFact, ...]
    operations: tuple[DatabaseOperationFact, ...]
    truncated: bool = False


def _text(node: Node | None) -> str:
    return node.text.decode("utf-8", errors="replace") if node is not None else ""


def _walk(root: Node | None):
    if root is None:
        return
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


def _positional_arguments(call: Node) -> list[Node]:
    return [
        item for item in _arguments(call)
        if item.type not in {"keyword_argument", "list_splat", "dictionary_splat"}
    ]


def _literal_string(node: Node | None) -> str | None:
    if node is None or node.type != "string":
        return None
    try:
        value = ast.literal_eval(_text(node))
    except (SyntaxError, ValueError):
        return None
    return value if isinstance(value, str) else None


def _keyword_value(call: Node, name: str) -> Node | None:
    for argument in _arguments(call):
        if (
            argument.type == "keyword_argument"
            and _text(argument.child_by_field_name("name")) == name
        ):
            return argument.child_by_field_name("value")
    return None


def _keyword_bool(call: Node, name: str) -> bool | None:
    value = _keyword_value(call, name)
    if value is None:
        return None
    try:
        result = ast.literal_eval(_text(value))
    except (SyntaxError, ValueError):
        return None
    return result if isinstance(result, bool) else None


def _is_sqlalchemy_symbol(
    parts: tuple[str, ...] | None,
    imports: tuple[ImportFact, ...],
    names: set[str],
) -> bool:
    if not parts:
        return False
    for item in imports:
        if item.scope or not item.module.startswith("sqlalchemy"):
            continue
        if (
            item.imported_name in names
            and item.local_name == parts[0]
            and len(parts) == 1
        ):
            return True
        if (
            item.imported_name is not None
            and item.local_name == parts[0]
            and parts[-1] in names
            and item.module.startswith("sqlalchemy")
        ):
            qualified = ".".join((item.module, item.imported_name, *parts[1:]))
            if qualified.split(".")[-1] in names:
                return True
        access = item.module_access
        if (
            item.imported_name is None
            and access is not None
            and parts[:len(access)] == access
            and ".".join((item.module, *parts[len(access):])).split(".")[-1] in names
        ):
            return True
    return False


def _assignment_parts(node: Node) -> tuple[str, Node | None, Node | None]:
    left = node.child_by_field_name("left")
    value = node.child_by_field_name("right")
    if value is None:
        value = node.child_by_field_name("value")
    annotation = node.child_by_field_name("type")
    return _text(left), value, annotation


def _class_bodies(root: Node, symbols) -> list[tuple[Node, str]]:
    by_line = {
        symbol.start_line: symbol.qualified_name
        for symbol in symbols if symbol.kind == "class"
    }
    return [
        (node, by_line[node.start_point.row + 1])
        for node in _walk(root)
        if node.type == "class_definition"
        and node.start_point.row + 1 in by_line
    ]


def _class_bases(class_node: Node) -> tuple[str, ...]:
    superclasses = class_node.child_by_field_name("superclasses")
    if superclasses is None:
        return ()
    return tuple(
        _text(item).strip()
        for item in superclasses.named_children
        if _text(item).strip()
    )


def _class_members(class_node: Node):
    body = class_node.child_by_field_name("body")
    if body is None:
        return
    for statement in body.named_children:
        current = (
            statement.named_children[0]
            if statement.type == "expression_statement" and statement.named_children
            else statement
        )
        if current.type in {"assignment", "annotated_assignment"}:
            yield current


def _mapped_annotation(annotation: Node | None, imports: tuple[ImportFact, ...]) -> bool:
    if annotation is None or annotation.type != "subscript":
        return False
    return _is_sqlalchemy_symbol(
        _callee_parts(annotation.child_by_field_name("value")),
        imports,
        {"Mapped"},
    )


def _column_fact(
    name: str,
    value: Node | None,
    annotation: Node | None,
    imports: tuple[ImportFact, ...],
) -> DatabaseColumnFact | None:
    call = value if value is not None and value.type == "call" else None
    is_column = call is not None and _is_sqlalchemy_symbol(
        _callee_parts(call.child_by_field_name("function")),
        imports,
        {"Column", "mapped_column"},
    )
    is_mapped = _mapped_annotation(annotation, imports)
    if not is_column and not is_mapped:
        return None
    type_node = None
    if call is not None:
        positional = _positional_arguments(call)
        if positional:
            type_node = positional[0]
    if type_node is None and annotation is not None:
        annotation_value = annotation.child_by_field_name("subscript")
        if annotation_value is not None:
            type_node = annotation_value
    type_name = _text(type_node)[:500] if type_node is not None else None
    foreign_key = None
    if call is not None:
        for nested in _walk(call):
            if (
                nested.type == "call"
                and _is_sqlalchemy_symbol(
                    _callee_parts(nested.child_by_field_name("function")),
                    imports,
                    {"ForeignKey"},
                )
            ):
                arguments = _positional_arguments(nested)
                foreign_key = _literal_string(arguments[0]) if arguments else None
                break
    return DatabaseColumnFact(
        name=name[:500],
        type_name=type_name,
        nullable=_keyword_bool(call, "nullable") if call is not None else None,
        primary_key=(
            _keyword_bool(call, "primary_key") is True if call is not None else False
        ),
        foreign_key=foreign_key[:500] if foreign_key else None,
    )


def _relationship_fact(
    name: str, value: Node | None, imports: tuple[ImportFact, ...]
) -> DatabaseRelationshipFact | None:
    if value is None or value.type != "call" or not _is_sqlalchemy_symbol(
        _callee_parts(value.child_by_field_name("function")),
        imports,
        {"relationship"},
    ):
        return None
    positional = _positional_arguments(value)
    target = None
    if positional:
        target = _literal_string(positional[0])
        if target is None and positional[0].type in {"identifier", "attribute"}:
            target = _text(positional[0])
    return DatabaseRelationshipFact(name=name[:500], target=target[:500] if target else None)


def _model_facts(
    path: str,
    root: Node,
    imports: tuple[ImportFact, ...],
    symbols,
) -> tuple[DatabaseModelFact, ...]:
    detected = any(item.module.startswith("sqlalchemy") for item in imports)
    if not detected:
        return ()
    classes = _class_bodies(root, symbols)
    base_names: set[str] = set()
    for node in _walk(root):
        if node.type not in {"assignment", "annotated_assignment"}:
            continue
        name, value, _ = _assignment_parts(node)
        if (
            name.isidentifier()
            and value is not None
            and value.type == "call"
            and _is_sqlalchemy_symbol(
                _callee_parts(value.child_by_field_name("function")),
                imports,
                {"declarative_base"},
            )
        ):
            base_names.add(name)
    declarative_bases: set[str] = set()
    for node, qualified_name in classes:
        if any(
            _is_sqlalchemy_symbol(
                tuple(base.split(".")), imports, {"DeclarativeBase"},
            )
            for base in _class_bases(node)
        ):
            declarative_bases.add(qualified_name)
            declarative_bases.add(qualified_name.rsplit(".", 1)[-1])
    models: list[DatabaseModelFact] = []
    for node, qualified_name in classes:
        class_name_node = node.child_by_field_name("name")
        class_name = _text(class_name_node)
        if not class_name:
            continue
        bases = _class_bases(node)
        inherited_base = any(
            base in base_names
            or base in declarative_bases
            or base.rsplit(".", 1)[-1] in base_names
            or base.rsplit(".", 1)[-1] in declarative_bases
            for base in bases
        )
        table = None
        columns: list[DatabaseColumnFact] = []
        relationships: list[DatabaseRelationshipFact] = []
        for member in _class_members(node):
            name, value, annotation = _assignment_parts(member)
            if not name.isidentifier():
                continue
            if name == "__tablename__":
                table = _literal_string(value)
                continue
            column = _column_fact(name, value, annotation, imports)
            if column is not None:
                columns.append(column)
            relation = _relationship_fact(name, value, imports)
            if relation is not None:
                relationships.append(relation)
        if class_name in base_names or qualified_name in declarative_bases:
            continue
        if not (inherited_base or table is not None or columns):
            continue
        confidence: Literal["confirmed", "probable"] = (
            "confirmed" if inherited_base or table is not None else "probable"
        )
        models.append(DatabaseModelFact(
            path=path,
            name=class_name[:500],
            qualified_name=qualified_name[:500],
            line=max(1, node.start_point.row + 1),
            table=table[:500] if table else None,
            columns=tuple(columns[:200]),
            relationships=tuple(relationships[:200]),
            confidence=confidence,
        ))
    return tuple(models)


def _scope_name(node: Node | None, function_names: dict[int, str]) -> str | None:
    current = node
    while current is not None:
        if current.type in {"function_definition", "async_function_definition"}:
            return function_names.get(current.id)
        current = current.parent
    return None


def _function_parameters(function: Node) -> list[Node]:
    parameters = function.child_by_field_name("parameters")
    return list(parameters.named_children) if parameters is not None else []


def _parameter_annotation(parameter: Node) -> Node | None:
    if parameter.type in {"typed_parameter", "typed_default_parameter"}:
        return parameter.child_by_field_name("type")
    return None


def _parameter_name(parameter: Node) -> str:
    if parameter.type == "identifier":
        return _text(parameter)
    name = parameter.child_by_field_name("name")
    if name is not None:
        return _text(name)
    return next(
        (_text(child) for child in parameter.named_children if child.type == "identifier"),
        "",
    )


def _session_annotation(
    annotation: Node | None, imports: tuple[ImportFact, ...]
) -> bool:
    if annotation is None:
        return False
    return any(
        _is_sqlalchemy_symbol(_callee_parts(node), imports, {"Session"})
        for node in _walk(annotation)
        if node.type in {"identifier", "attribute"}
    )


def _model_names(expression: Node | None) -> tuple[str, ...]:
    if expression is None:
        return ()
    candidates: list[str] = []
    if expression.type == "call":
        parts = _callee_parts(expression.child_by_field_name("function"))
        if parts:
            candidates.append(".".join(parts))
    elif expression.type in {"identifier", "attribute"}:
        candidates.append(_text(expression))
    elif expression.type in {"list", "tuple", "set"}:
        for item in expression.named_children:
            candidates.extend(_model_names(item))
    return tuple(dict.fromkeys(value[:500] for value in candidates))


def _operation_facts(
    path: str,
    root: Node,
    imports: tuple[ImportFact, ...],
    symbols,
    max_facts: int,
) -> tuple[tuple[DatabaseOperationFact, ...], bool]:
    function_names = {
        node.id: next((
            symbol.qualified_name for symbol in symbols
            if symbol.start_line == node.start_point.row + 1
            and symbol.kind in {"function", "method"}
        ), "")
        for node in _walk(root)
        if node.type in {"function_definition", "async_function_definition"}
    }
    session_factories: set[str] = set()
    assignments: dict[tuple[str | None, str], list[Node]] = {}
    for node in _walk(root):
        if node.type not in {"assignment", "annotated_assignment"}:
            continue
        name, value, annotation = _assignment_parts(node)
        if not name.isidentifier():
            continue
        scope = _scope_name(node, function_names)
        assignments.setdefault((scope, name), []).append(node)
        if (
            scope is None
            and value is not None
            and value.type == "call"
            and _is_sqlalchemy_symbol(
                _callee_parts(value.child_by_field_name("function")),
                imports,
                {
                    "sessionmaker", "async_sessionmaker",
                    "Session", "AsyncSession",
                },
            )
        ):
            session_factories.add(name)

    session_names: dict[str, set[str]] = {}
    model_variables: dict[tuple[str | None, str], str] = {}
    for node in _walk(root):
        if node.type not in {"function_definition", "async_function_definition"}:
            continue
        scope = function_names.get(node.id)
        if not scope:
            continue
        names: set[str] = set()
        for parameter in _function_parameters(node):
            parameter_name = _parameter_name(parameter)
            if _session_annotation(_parameter_annotation(parameter), imports):
                names.add(parameter_name)
        session_names[scope] = names
        for (assignment_scope, name), writes in assignments.items():
            if assignment_scope != scope or len(writes) != 1:
                continue
            assignment = writes[0]
            _, value, annotation = _assignment_parts(assignment)
            if _session_annotation(annotation, imports):
                names.add(name)
            if value is not None and value.type == "call":
                parts = _callee_parts(value.child_by_field_name("function"))
                if (
                    parts is not None
                    and (
                        len(parts) == 1 and parts[0] in session_factories
                        or _is_sqlalchemy_symbol(
                            parts, imports, {"Session", "AsyncSession"},
                        )
                    )
                ):
                    names.add(name)
            if value is not None and value.type == "call":
                model_parts = _callee_parts(value.child_by_field_name("function"))
                if model_parts and model_parts[-1][:1].isupper():
                    model_variables[(scope, name)] = ".".join(model_parts)

    operations: list[DatabaseOperationFact] = []
    truncated = False
    for node in _walk(root):
        if node.type != "call":
            continue
        function = node.child_by_field_name("function")
        if function is None or function.type != "attribute":
            continue
        receiver = function.child_by_field_name("object")
        method_node = function.child_by_field_name("attribute")
        if receiver is None or receiver.type != "identifier" or method_node is None:
            continue
        scope = _scope_name(node, function_names)
        if scope is None or _text(receiver) not in session_names.get(scope, set()):
            continue
        method = _text(method_node)
        if method not in {"query", "get", "add", "add_all", "delete", "execute"}:
            continue
        positional = _positional_arguments(node)
        access: DatabaseAccess = (
            "read" if method in {"query", "get"} else "write"
            if method in {"add", "add_all", "delete"} else "unknown"
        )
        model_names: list[str] = []
        operation = method
        if method in {"query", "get"}:
            model_names.extend(_model_names(positional[0] if positional else None))
        elif method in {"add", "add_all"}:
            model_names.extend(_model_names(positional[0] if positional else None))
        elif method == "delete":
            argument = positional[0] if positional else None
            model_names.extend(_model_names(argument))
            if argument is not None and argument.type == "identifier":
                assigned_model = model_variables.get((scope, _text(argument)))
                if assigned_model:
                    model_names.append(assigned_model)
        else:
            statement_calls = [
                child for child in _walk(positional[0] if positional else None)
                if child.type == "call"
            ]
            for statement in statement_calls:
                statement_parts = _callee_parts(
                    statement.child_by_field_name("function")
                )
                if not _is_sqlalchemy_symbol(
                    statement_parts, imports, {"select", "insert", "update", "delete"}
                ):
                    continue
                statement_name = statement_parts[-1] if statement_parts else "execute"
                operation = f"execute {statement_name}"
                access = "read" if statement_name == "select" else "write"
                statement_args = _positional_arguments(statement)
                if statement_args:
                    model_names.extend(_model_names(statement_args[0]))
            if not model_names:
                operation = "execute"
                access = "unknown"

        unique_models = tuple(dict.fromkeys(name[:500] for name in model_names))
        if max_facts <= 0 or len(operations) >= max_facts:
            truncated = True
            continue
        operations.append(DatabaseOperationFact(
            path=path,
            caller=scope,
            model_names=unique_models,
            operation=operation[:500],
            access=access,
            line=max(1, node.start_point.row + 1),
        ))
    return tuple(operations), truncated


def extract_sqlalchemy_facts(
    path: str,
    root: Node,
    imports: tuple[ImportFact, ...],
    symbols,
    *,
    max_facts: int = 10_000,
) -> SQLAlchemyFileFacts:
    detected = any(item.module.startswith("sqlalchemy") for item in imports)
    if not detected:
        return SQLAlchemyFileFacts(False, (), ())
    models = _model_facts(path, root, imports, symbols)
    remaining = max(0, max_facts - len(models))
    operations, truncated = _operation_facts(
        path, root, imports, symbols, remaining,
    )
    if len(models) > max_facts:
        models = models[:max_facts]
        truncated = True
    return SQLAlchemyFileFacts(True, models, operations, truncated)
