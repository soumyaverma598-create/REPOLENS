import ast
from dataclasses import dataclass

import tree_sitter_python
from tree_sitter import Language, Node, Parser

from app.models.repository import FunctionCodeMetrics
from app.schemas.repository import FunctionCall, ImportStatement, Symbol
from app.services.code_health_service import (
    MAX_FUNCTION_CODE_METRICS_PER_REPOSITORY,
    MAX_HEALTH_HASH_NODES_PER_REPOSITORY,
    analyze_function_node,
)
from app.services.architecture.base import ArchitectureFileFacts, ImportFact
from app.services.architecture.builder import analyze_python_file
from app.services.architecture.sqlalchemy import (
    SQLAlchemyFileFacts,
    extract_sqlalchemy_facts,
)
from app.services.impact.index import (
    BaseClassFact,
    CallArguments,
    CallArgumentsFact,
    FunctionSignature,
    MAX_IMPACT_FACTS_PER_REPOSITORY,
    MAX_SIGNATURE_PARAMETERS,
    ReferenceFact,
    SignatureParameter,
)
from app.services.impact.tests_linker import TestFileFacts, extract_test_facts

_LANGUAGE = Language(tree_sitter_python.language())
_IMPORTS = {"import_statement", "import_from_statement", "future_import_statement"}
MAX_CALLS_PER_REPOSITORY = 10_000
MAX_CALLEE_LENGTH = 500


@dataclass(frozen=True)
class ImportBinding:
    path: str
    scope: tuple[str, ...]
    local_name: str
    module: str
    imported_name: str | None
    level: int
    module_access: tuple[str, ...] | None
    line: int = 1


@dataclass(frozen=True)
class CallSite:
    call: FunctionCall
    lookup_scopes: tuple[tuple[str, ...], ...]
    function_scopes: tuple[tuple[str, ...], ...]
    class_scope: tuple[str, ...] | None
    lambda_bindings: tuple[frozenset[str], ...]
    comprehension_bindings: tuple[frozenset[str], ...]
    callee_parts: tuple[str, ...] | None


@dataclass(frozen=True)
class LocalInstanceBinding:
    scope: tuple[str, ...]
    variable: str
    constructor_parts: tuple[str, ...]
    lookup_scopes: tuple[tuple[str, ...], ...]
    line: int
    requires_self_enter: bool


@dataclass
class ParsedPython:
    path: str
    symbols: list[Symbol]
    imports: list[ImportStatement]
    call_sites: list[CallSite]
    import_bindings: list[ImportBinding]
    bound_names: dict[tuple[str, ...], frozenset[str]]
    assigned_names: dict[tuple[str, ...], frozenset[str]]
    parameter_names: dict[tuple[str, ...], frozenset[str]]
    static_methods: frozenset[tuple[str, ...]]
    local_instance_bindings: list[LocalInstanceBinding]
    self_enter_classes: frozenset[tuple[str, ...]]
    calls_truncated: bool
    has_syntax_errors: bool
    function_code_metrics: list[FunctionCodeMetrics]
    function_code_metrics_truncated: bool
    health_hash_nodes: int
    architecture_facts: ArchitectureFileFacts
    architecture_truncated: bool
    impact_signatures: list[FunctionSignature]
    impact_bases: list[BaseClassFact]
    impact_references: list[ReferenceFact]
    impact_call_arguments: list[CallArgumentsFact]
    impact_fact_count: int
    impact_facts_truncated: bool
    sqlalchemy_facts: SQLAlchemyFileFacts
    test_facts: TestFileFacts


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


def _import_bindings(node: Node, path: str, scope: tuple[str, ...]) -> list[ImportBinding]:
    if node.type == "future_import_statement":
        return []
    if node.type == "import_statement":
        result = []
        for item in node.children_by_field_name("name"):
            imported = _text(item.child_by_field_name("name") if item.type == "aliased_import" else item)
            alias = item.child_by_field_name("alias") if item.type == "aliased_import" else None
            module_parts = tuple(imported.split("."))
            result.append(ImportBinding(
                path=path,
                scope=scope,
                local_name=_text(alias) if alias is not None else module_parts[0],
                module=imported,
                imported_name=None,
                level=0,
                module_access=(tuple([_text(alias)]) if alias is not None else module_parts),
                line=node.start_point.row + 1,
            ))
        return result
    raw_module = _text(node.child_by_field_name("module_name"))
    module = raw_module.lstrip(".")
    level = len(raw_module) - len(module)
    if any(child.type == "wildcard_import" for child in node.children):
        return [ImportBinding(
            path=path,
            scope=scope,
            local_name="*",
            module=module,
            imported_name="*",
            level=level,
            module_access=None,
            line=node.start_point.row + 1,
        )]
    result = []
    for item in node.children_by_field_name("name"):
        imported_node = item.child_by_field_name("name") if item.type == "aliased_import" else item
        imported = _text(imported_node)
        alias = item.child_by_field_name("alias") if item.type == "aliased_import" else None
        local_name = _text(alias) if alias is not None else imported
        if not module and level:
            result.append(ImportBinding(
                path=path,
                scope=scope,
                local_name=local_name,
                module="",
                imported_name=imported,
                level=level,
                module_access=(local_name,),
                line=node.start_point.row + 1,
            ))
            continue
        result.append(ImportBinding(
            path=path,
            scope=scope,
            local_name=local_name,
            module=module,
            imported_name=imported,
            level=level,
            module_access=None,
            line=node.start_point.row + 1,
        ))
    return result


def _target_names(node: Node | None) -> set[str]:
    if node is None:
        return set()
    if node.type == "identifier":
        return {_text(node)}
    if node.type in {"attribute", "subscript"}:
        return set()
    names: set[str] = set()
    for child in node.named_children:
        names.update(_target_names(child))
    return names


def _parameter_names(parameters: Node | None) -> set[str]:
    if parameters is None:
        return set()
    names: set[str] = set()
    for parameter in parameters.named_children:
        name = _parameter_name(parameter)
        if name is not None:
            names.add(_text(name))
        elif parameter.type in {"list_splat_pattern", "dictionary_splat_pattern"}:
            names.update(_target_names(parameter))
    return names


def _parameter_name(parameter: Node) -> Node | None:
    if parameter.type == "identifier":
        return parameter
    name = parameter.child_by_field_name("name")
    if name is not None:
        return name
    return next(
        (
            child for child in parameter.named_children
            if child.type == "identifier"
        ),
        None,
    )


def _function_signature(
    function: Node, qualified_name: str, line: int, bound_receiver: bool
) -> FunctionSignature:
    parameters = function.child_by_field_name("parameters")
    facts: list[SignatureParameter] = []
    keyword_only = False
    truncated = False
    if parameters is not None:
        for parameter in parameters.named_children:
            if parameter.type == "positional_separator":
                facts = [
                    SignatureParameter(
                        name=item.name,
                        kind="positional_only"
                        if item.kind == "positional_or_keyword" else item.kind,
                        annotation=item.annotation,
                        has_default=item.has_default,
                    )
                    for item in facts
                ]
                continue
            if parameter.type == "keyword_separator":
                keyword_only = True
                continue
            if parameter.type not in {
                "identifier", "typed_parameter", "default_parameter",
                "typed_default_parameter", "list_splat_pattern",
                "dictionary_splat_pattern",
            }:
                continue
            name = _parameter_name(parameter)
            if name is None:
                continue
            if len(facts) >= MAX_SIGNATURE_PARAMETERS:
                truncated = True
                continue
            if parameter.type == "list_splat_pattern":
                kind = "var_positional"
                keyword_only = True
            elif parameter.type == "dictionary_splat_pattern":
                kind = "var_keyword"
            else:
                kind = "keyword_only" if keyword_only else "positional_or_keyword"
            annotation = parameter.child_by_field_name("type")
            facts.append(SignatureParameter(
                name=_text(name)[:500],
                kind=kind,
                annotation=_text(annotation)[:500] if annotation is not None else None,
                has_default=parameter.child_by_field_name("value") is not None,
            ))
    return_node = function.child_by_field_name("return_type")
    return FunctionSignature(
        qualified_name=qualified_name,
        line=line,
        parameters=tuple(facts),
        returns=_text(return_node)[:500] if return_node is not None else None,
        truncated=truncated,
        bound_receiver=bound_receiver,
    )


def _is_descendant(node: Node, ancestor: Node | None) -> bool:
    if ancestor is None:
        return False
    current: Node | None = node
    while current is not None:
        if current.id == ancestor.id:
            return True
        current = current.parent
    return False


def _is_reference_identifier(node: Node) -> bool:
    parent = node.parent
    if parent is None:
        return False
    current: Node | None = node
    while current is not None and current.parent is not None:
        parent = current.parent
        name = parent.child_by_field_name("name")
        if (
            parent.type in {"function_definition", "class_definition"}
            and name is not None and _is_descendant(node, name)
        ):
            return False
        if parent.type == "attribute":
            attribute = parent.child_by_field_name("attribute")
            if attribute is not None and _is_descendant(node, attribute):
                return False
        if parent.type == "keyword_argument":
            keyword_name = parent.child_by_field_name("name")
            if keyword_name is not None and _is_descendant(node, keyword_name):
                return False
        if parent.type == "call":
            function = parent.child_by_field_name("function")
            if _is_descendant(node, function):
                return False
        if parent.type in {"assignment", "augmented_assignment", "named_expression"}:
            if _is_descendant(node, parent.child_by_field_name("left")):
                return False
        if parent.type in {"for_in_clause", "for_statement"}:
            if _is_descendant(node, parent.child_by_field_name("left")):
                return False
        if parent.type in {"with_item", "except_clause"}:
            value = parent.child_by_field_name("value")
            alias = value.child_by_field_name("alias") if value is not None else None
            if _is_descendant(node, alias):
                return False
        if parent.type in _IMPORTS | {"global_statement", "nonlocal_statement"}:
            return False
        if parent.type in {
            "typed_parameter", "typed_default_parameter", "default_parameter",
            "list_splat_pattern", "dictionary_splat_pattern",
        }:
            parameter_name = _parameter_name(parent)
            if parameter_name is not None and _is_descendant(node, parameter_name):
                return False
        if parent.type in {"function_definition", "class_definition"}:
            if (
                parent.type == "class_definition"
                and _is_descendant(node, parent.child_by_field_name("superclasses"))
            ):
                return False
            break
        current = parent
    return True


def _call_arguments(node: Node) -> CallArguments:
    function = node.child_by_field_name("function")
    arguments = node.child_by_field_name("arguments")
    positional_count = 0
    keywords: list[str] = []
    literal_strings: list[str] = []
    has_star_args = False
    has_star_kwargs = False

    def retain_literal_string(expression: Node | None) -> None:
        if expression is None or expression.type != "string":
            return
        text = _text(expression)
        if len(text) > MAX_CALLEE_LENGTH:
            return
        try:
            value = ast.literal_eval(text)
        except (SyntaxError, ValueError):
            return
        if isinstance(value, str) and len(value) <= MAX_CALLEE_LENGTH:
            literal_strings.append(value)

    if arguments is not None:
        for argument in arguments.named_children:
            if argument.type == "keyword_argument":
                name = argument.child_by_field_name("name")
                if name is not None:
                    keywords.append(_text(name)[:500])
                retain_literal_string(argument.child_by_field_name("value"))
            elif argument.type == "list_splat":
                has_star_args = True
            elif argument.type == "dictionary_splat":
                has_star_kwargs = True
            else:
                positional_count += 1
                retain_literal_string(argument)
    parent = node.parent
    if (
        parent is not None
        and parent.type == "subscript"
        and _is_descendant(node, parent.child_by_field_name("value"))
    ):
        for child in parent.named_children:
            if not _is_descendant(child, node):
                retain_literal_string(child)
    return CallArguments(
        positional_count=positional_count,
        keywords=tuple(keywords),
        has_star_args=has_star_args,
        has_star_kwargs=has_star_kwargs,
        callee=_text(function)[:MAX_CALLEE_LENGTH] if function is not None else "",
        literal_strings=tuple(literal_strings),
        receiver_is_bound=function is not None and function.type == "attribute",
    )


def _scope_facts(
    node: Node,
    initial_bound: set[str] | None = None,
    initial_assigned: set[str] | None = None,
) -> tuple[frozenset[str], frozenset[str]]:
    bound = set(initial_bound or ())
    assigned = set(initial_assigned or ())
    stack = list(reversed(node.named_children))
    while stack:
        current = stack.pop()
        if current.type in {"function_definition", "class_definition"}:
            name = current.child_by_field_name("name")
            if name is not None:
                bound.add(_text(name))
            continue
        if current.type in {"lambda", "list_comprehension", "set_comprehension",
                            "dictionary_comprehension", "generator_expression"}:
            continue
        if current.type in {"assignment", "augmented_assignment", "named_expression"}:
            names = _target_names(current.child_by_field_name("left"))
            bound.update(names)
            assigned.update(names)
        elif current.type in {"for_statement", "for_in_clause"}:
            names = _target_names(current.child_by_field_name("left"))
            bound.update(names)
            assigned.update(names)
        elif current.type in {"with_item", "except_clause"}:
            pattern = current.child_by_field_name("value")
            alias = pattern.child_by_field_name("alias") if pattern is not None else None
            names = _target_names(alias)
            bound.update(names)
            assigned.update(names)
        elif current.type in _IMPORTS:
            bound.update(binding.local_name for binding in _import_bindings(current, "", ()))
            continue
        stack.extend(reversed(current.named_children))
    return frozenset(bound), frozenset(assigned)


def _comprehension_names(node: Node) -> frozenset[str]:
    names: set[str] = set()
    stack = [node]
    while stack:
        current = stack.pop()
        if current.type == "for_in_clause":
            names.update(_target_names(current.child_by_field_name("left")))
        stack.extend(reversed(current.named_children))
    return frozenset(names)


def _callee_parts(node: Node | None) -> tuple[str, ...] | None:
    if node is None:
        return None
    if node.type == "identifier":
        return (_text(node),)
    if node.type != "attribute":
        return None
    obj = node.child_by_field_name("object")
    attr = node.child_by_field_name("attribute")
    parent = _callee_parts(obj)
    if parent is None or attr is None:
        return None
    return (*parent, _text(attr))


def _lookup_scopes(
    function_scopes: tuple[tuple[str, ...], ...],
    class_scope: tuple[str, ...] | None,
    in_class_body: bool,
) -> tuple[tuple[str, ...], ...]:
    scopes: list[tuple[str, ...]] = []
    if in_class_body and class_scope is not None:
        scopes.append(class_scope)
    scopes.extend(reversed(function_scopes))
    scopes.append(())
    return tuple(dict.fromkeys(scopes))


def _local_instance_bindings(
    body: Node,
    scope: tuple[str, ...],
    lookup_scopes: tuple[tuple[str, ...], ...],
    parameters: set[str] | None = None,
) -> list[LocalInstanceBinding]:
    direct_candidates: list[LocalInstanceBinding] = []
    writes: dict[str, int] = {}
    stack = [body]
    while stack:
        current = stack.pop()
        if current.id != body.id and current.type in {
            "function_definition", "class_definition", "lambda",
            "list_comprehension", "set_comprehension",
            "dictionary_comprehension", "generator_expression",
        }:
            if current.type in {"function_definition", "class_definition"}:
                name = current.child_by_field_name("name")
                if name is not None:
                    local_name = _text(name)
                    writes[local_name] = writes.get(local_name, 0) + 1
            continue

        names: set[str] = set()
        if current.type in {"assignment", "augmented_assignment", "named_expression"}:
            names.update(_target_names(current.child_by_field_name("left")))
        elif current.type == "for_in_clause":
            names.update(_target_names(current.child_by_field_name("left")))
        elif current.type in {"with_item", "except_clause"}:
            pattern = current.child_by_field_name("value")
            alias = pattern.child_by_field_name("alias") if pattern is not None else None
            names.update(_target_names(alias))
        elif current.type in _IMPORTS:
            names.update(
                binding.local_name
                for binding in _import_bindings(current, "", scope)
            )
        for name in names:
            writes[name] = writes.get(name, 0) + 1

        if current.type == "assignment" and current.parent is not None:
            left = current.child_by_field_name("left")
            right = current.child_by_field_name("right")
            statement_parent = current.parent
            if statement_parent.type == "expression_statement":
                statement_parent = statement_parent.parent
            if left is not None and left.type == "identifier" and right is not None:
                constructor = _callee_parts(
                    right.child_by_field_name("function")
                    if right.type == "call" else None
                )
                if (
                    constructor is not None
                    and statement_parent is not None
                    and statement_parent.id == body.id
                ):
                    direct_candidates.append(LocalInstanceBinding(
                        scope=scope,
                        variable=_text(left),
                        constructor_parts=constructor,
                        lookup_scopes=lookup_scopes,
                        line=current.start_point.row + 1,
                        requires_self_enter=False,
                    ))

        if current.type == "with_statement" and current.parent is not None:
            clause = next(
                (child for child in current.named_children if child.type == "with_clause"),
                None,
            )
            if clause is not None and current.parent.id == body.id:
                for item in clause.named_children:
                    if item.type != "with_item":
                        continue
                    pattern = item.child_by_field_name("value")
                    if pattern is None or pattern.type != "as_pattern":
                        continue
                    alias = pattern.child_by_field_name("alias")
                    if alias is None:
                        continue
                    expression = next(
                        (child for child in pattern.named_children
                         if child.id != alias.id),
                        None,
                    )
                    if expression is None or expression.type != "call":
                        continue
                    targets = _target_names(alias)
                    constructor = _callee_parts(expression.child_by_field_name("function"))
                    if len(targets) != 1 or constructor is None:
                        continue
                    variable = next(iter(targets))
                    direct_candidates.append(LocalInstanceBinding(
                        scope=scope,
                        variable=variable,
                        constructor_parts=constructor,
                        lookup_scopes=lookup_scopes,
                        line=current.start_point.row + 1,
                        requires_self_enter=True,
                    ))

        stack.extend(reversed(current.named_children))

    parameters = parameters or set()
    return [
        candidate for candidate in direct_candidates
        if writes.get(candidate.variable) == 1
        and candidate.variable not in parameters
    ]


def _returns_self(body: Node | None) -> bool:
    if body is None:
        return False
    returns: list[Node] = []
    stack = list(body.named_children)
    while stack:
        current = stack.pop()
        if current.type in {"function_definition", "class_definition", "lambda"}:
            continue
        if current.type == "return_statement":
            returns.append(current)
        stack.extend(current.named_children)
    if len(returns) != 1 or returns[0].parent is None or returns[0].parent.id != body.id:
        return False
    return (
        len(returns[0].named_children) == 1
        and returns[0].named_children[0].type == "identifier"
        and _text(returns[0].named_children[0]) == "self"
    )


def parse_python(
    source: bytes,
    path: str,
    max_calls: int = MAX_CALLS_PER_REPOSITORY,
    max_function_metrics: int = MAX_FUNCTION_CODE_METRICS_PER_REPOSITORY,
    max_health_hash_nodes: int = MAX_HEALTH_HASH_NODES_PER_REPOSITORY,
    max_endpoints: int = 500,
    max_impact_facts: int = MAX_IMPACT_FACTS_PER_REPOSITORY,
) -> ParsedPython:
    """Parse without executing. Iterative traversal, so deep nesting cannot overflow the stack."""
    tree = Parser(_LANGUAGE).parse(source)
    symbols: list[Symbol] = []
    imports: list[ImportStatement] = []
    call_sites: list[CallSite] = []
    import_bindings: list[ImportBinding] = []
    bound_names: dict[tuple[str, ...], frozenset[str]] = {}
    assigned_names: dict[tuple[str, ...], frozenset[str]] = {}
    parameter_names: dict[tuple[str, ...], frozenset[str]] = {}
    static_methods: set[tuple[str, ...]] = set()
    local_instance_bindings: list[LocalInstanceBinding] = []
    self_enter_classes: set[tuple[str, ...]] = set()
    impact_signatures: list[FunctionSignature] = []
    impact_bases: list[BaseClassFact] = []
    impact_references: list[ReferenceFact] = []
    impact_call_arguments: list[CallArgumentsFact] = []
    impact_fact_count = 0
    impact_facts_truncated = False
    max_impact_facts = max(0, max_impact_facts)

    def retain_impact_fact(collection: list, fact) -> None:
        nonlocal impact_fact_count, impact_facts_truncated
        if impact_fact_count >= max_impact_facts:
            impact_facts_truncated = True
            return
        collection.append(fact)
        impact_fact_count += 1
    calls_truncated = False
    function_code_metrics: list[FunctionCodeMetrics] = []
    function_code_metrics_truncated = False
    health_hash_nodes = 0
    module_bound, module_assigned = _scope_facts(tree.root_node)
    bound_names[()] = module_bound
    assigned_names[()] = module_assigned
    local_instance_bindings.extend(
        _local_instance_bindings(tree.root_node, (), ((),))
    )

    # node, scopes, class context, lambda/comprehension bindings, caller
    stack: list[
        tuple[Node, tuple[str, ...], tuple[tuple[str, ...], ...],
              tuple[str, ...] | None, bool, tuple[frozenset[str], ...],
              tuple[frozenset[str], ...], str | None]
    ] = [(tree.root_node, (), (), None, False, (), (), None)]
    while stack:
        (node, scope, function_scopes, class_scope, in_class_body, lambda_bindings,
         comprehension_bindings, caller) = stack.pop()
        if node.type == "identifier" and _is_reference_identifier(node):
            retain_impact_fact(impact_references, ReferenceFact(
                path=path,
                scope=scope,
                name=_text(node)[:500],
                line=node.start_point.row + 1,
            ))
        if node.type in _IMPORTS:
            imports.extend(_imports(node, path))
            import_bindings.extend(_import_bindings(node, path, scope))
            continue
        if node.type == "call":
            function = node.child_by_field_name("function")
            if len(call_sites) < max_calls:
                if function is not None:
                    call = FunctionCall(
                        path=path,
                        caller=caller,
                        callee=_text(function)[:MAX_CALLEE_LENGTH],
                        line=node.start_point.row + 1,
                    )
                    call_sites.append(CallSite(
                        call=call,
                        lookup_scopes=_lookup_scopes(
                            function_scopes, class_scope, in_class_body
                        ),
                        function_scopes=function_scopes,
                        class_scope=class_scope,
                        lambda_bindings=lambda_bindings,
                        comprehension_bindings=comprehension_bindings,
                        callee_parts=_callee_parts(function),
                    ))
                    retain_impact_fact(impact_call_arguments, CallArgumentsFact(
                        caller=caller,
                        callee=_text(function)[:MAX_CALLEE_LENGTH],
                        line=node.start_point.row + 1,
                        arguments=_call_arguments(node),
                    ))
            else:
                calls_truncated = True
        if node.type == "function_definition":
            name_node = node.child_by_field_name("name")
            if name_node is not None:
                name = _text(name_node)
                qualified_name = ".".join((*scope, name))
                symbols.append(Symbol(
                    name=name,
                    qualified_name=qualified_name,
                    kind="method" if in_class_body else "function",
                    path=path,
                    start_line=node.start_point.row + 1,
                    end_line=node.end_point.row + 1,
                ))
                if len(function_code_metrics) < max(0, max_function_metrics):
                    metric, hashed_nodes = analyze_function_node(
                        node,
                        path,
                        qualified_name,
                        max(0, max_health_hash_nodes - health_hash_nodes),
                    )
                    function_code_metrics.append(metric)
                    health_hash_nodes += hashed_nodes
                    function_code_metrics_truncated |= (
                        metric.normalized_syntax_hash is None
                    )
                else:
                    function_code_metrics_truncated = True
                function_scope = (*scope, name)
                parent = node.parent
                if parent is not None and parent.type == "decorated_definition":
                    decorators = [
                        child for child in parent.named_children if child.type == "decorator"
                    ]
                    if any(_text(decorator).strip("@ ") == "staticmethod"
                           for decorator in decorators):
                        static_methods.add(function_scope)
                parameter_node = node.child_by_field_name("parameters")
                first_parameter = (
                    _parameter_name(parameter_node.named_children[0])
                    if parameter_node is not None and parameter_node.named_children
                    else None
                )
                retain_impact_fact(
                    impact_signatures,
                    _function_signature(
                        node,
                        qualified_name,
                        node.start_point.row + 1,
                        bound_receiver=(
                            in_class_body
                            and function_scope not in static_methods
                            and first_parameter is not None
                            and _text(first_parameter) in {"self", "cls"}
                        ),
                    ),
                )
                parameters = node.child_by_field_name("parameters")
                params = _parameter_names(parameters)
                body = node.child_by_field_name("body")
                if body is not None:
                    bound, assigned = _scope_facts(body, params)
                    bound_names[function_scope] = bound
                    assigned_names[function_scope] = assigned
                    parameter_names[function_scope] = frozenset(params)
                    function_lookup_scopes = _lookup_scopes(
                        (*function_scopes, function_scope), class_scope, False
                    )
                    local_instance_bindings.extend(_local_instance_bindings(
                        body, function_scope, function_lookup_scopes, params
                    ))
                    if (
                        name == "__enter__"
                        and class_scope is not None
                        and parameters is not None
                        and parameters.named_children
                        and _text(parameters.named_children[0]) == "self"
                        and function_scope not in static_methods
                        and _returns_self(body)
                    ):
                        self_enter_classes.add(class_scope)
                for child in reversed(node.named_children):
                    if child.type == "block":
                        stack.append((
                            child, function_scope, (*function_scopes, function_scope),
                            class_scope, False, lambda_bindings, comprehension_bindings,
                            qualified_name,
                        ))
                    else:
                        stack.append((
                            child, scope, function_scopes, class_scope, in_class_body,
                            lambda_bindings, comprehension_bindings, caller,
                        ))
                continue
        if node.type == "class_definition":
            name_node = node.child_by_field_name("name")
            if name_node is not None:
                name = _text(name_node)
                class_path = (*scope, name)
                superclasses = node.child_by_field_name("superclasses")
                if superclasses is not None:
                    for base_node in superclasses.named_children:
                        if base_node.type == "keyword_argument":
                            continue
                        retain_impact_fact(impact_bases, BaseClassFact(
                            path=path,
                            qualified_name=".".join(class_path),
                            line=base_node.start_point.row + 1,
                            scope=scope,
                            expression=_text(base_node)[:500],
                        ))
                symbols.append(Symbol(
                    name=name,
                    qualified_name=".".join(class_path),
                    kind="class",
                    path=path,
                    start_line=node.start_point.row + 1,
                    end_line=node.end_point.row + 1,
                ))
                body = node.child_by_field_name("body")
                if body is not None:
                    bound, assigned = _scope_facts(body)
                    bound_names[class_path] = bound
                    assigned_names[class_path] = assigned
                for child in reversed(node.named_children):
                    if child.type == "block":
                        stack.append((
                            child, class_path, function_scopes, class_path, True,
                            lambda_bindings, comprehension_bindings, caller,
                        ))
                    else:
                        stack.append((
                            child, scope, function_scopes, class_scope, in_class_body,
                            lambda_bindings, comprehension_bindings, caller,
                        ))
                continue
        if node.type == "lambda":
            parameters = node.child_by_field_name("parameters")
            body = node.child_by_field_name("body")
            parameter_set = frozenset(_parameter_names(parameters))
            for child in reversed(node.named_children):
                if body is not None and child.id == body.id:
                    stack.append((
                        child, scope, function_scopes, class_scope, in_class_body,
                        (*lambda_bindings, parameter_set), comprehension_bindings, caller,
                    ))
                else:
                    stack.append((
                        child, scope, function_scopes, class_scope, in_class_body,
                        lambda_bindings, comprehension_bindings, caller,
                    ))
            continue
        if node.type in {"list_comprehension", "set_comprehension",
                         "dictionary_comprehension", "generator_expression"}:
            bindings = _comprehension_names(node)
            stack.extend(
                (child, scope, function_scopes, class_scope, in_class_body,
                 lambda_bindings, (*comprehension_bindings, bindings), caller)
                for child in reversed(node.named_children)
            )
            continue
        stack.extend(
            (child, scope, function_scopes, class_scope, in_class_body, lambda_bindings,
             comprehension_bindings, caller)
            for child in reversed(node.named_children)
        )

    architecture_imports = tuple(
        ImportFact(
            module=binding.module,
            local_name=binding.local_name,
            imported_name=binding.imported_name,
            level=binding.level,
            scope=binding.scope,
            module_access=binding.module_access,
        )
        for binding in import_bindings
    )
    architecture_facts, architecture_truncated = analyze_python_file(
        path, tree.root_node, architecture_imports, symbols, max_endpoints,
    )
    sqlalchemy_facts = extract_sqlalchemy_facts(
        path,
        tree.root_node,
        architecture_imports,
        symbols,
        max_facts=max(0, max_impact_facts - impact_fact_count),
    )
    impact_fact_count += len(sqlalchemy_facts.models) + len(sqlalchemy_facts.operations)
    impact_facts_truncated |= sqlalchemy_facts.truncated
    test_facts = extract_test_facts(
        path,
        tree.root_node,
        architecture_imports,
        symbols,
        max_facts=max(0, max_impact_facts - impact_fact_count),
    )
    impact_fact_count += test_facts.fact_count
    impact_facts_truncated |= test_facts.truncated
    return ParsedPython(
        path=path,
        symbols=symbols,
        imports=imports,
        call_sites=call_sites,
        import_bindings=import_bindings,
        bound_names=bound_names,
        assigned_names=assigned_names,
        parameter_names=parameter_names,
        static_methods=frozenset(static_methods),
        local_instance_bindings=local_instance_bindings,
        self_enter_classes=frozenset(self_enter_classes),
        calls_truncated=calls_truncated,
        has_syntax_errors=tree.root_node.has_error,
        function_code_metrics=function_code_metrics,
        function_code_metrics_truncated=function_code_metrics_truncated,
        health_hash_nodes=health_hash_nodes,
        architecture_facts=architecture_facts,
        architecture_truncated=architecture_truncated,
        impact_signatures=impact_signatures,
        impact_bases=impact_bases,
        impact_references=impact_references,
        impact_call_arguments=impact_call_arguments,
        impact_fact_count=impact_fact_count,
        impact_facts_truncated=impact_facts_truncated,
        sqlalchemy_facts=sqlalchemy_facts,
        test_facts=test_facts,
    )
