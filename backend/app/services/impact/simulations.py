import ast
from dataclasses import dataclass, replace
from typing import Literal, Mapping

from app.services.impact.index import (
    CallArguments,
    DependencyIndex,
    FunctionSignature,
    ImpactConfidence,
    ImpactEvidence,
    ImpactImport,
    ImpactNode,
)
from app.services.impact.traversal import ImpactPath, TraversalResult, traverse_impact
from app.services.parser_service import parse_python

SimulationKind = Literal["delete", "rename", "move", "change_parameters", "modify"]
MAX_NEW_SIGNATURE_LENGTH = 5_000
_DYNAMIC_ACCESSORS = {
    "getattr",
    "setattr",
    "hasattr",
    "globals",
    "locals",
    "__import__",
    "import_module",
}


@dataclass(frozen=True)
class DynamicAccess:
    source_node_id: str
    evidence: ImpactEvidence
    reason: str


@dataclass(frozen=True)
class CallSiteCheck:
    source_node_id: str
    evidence: ImpactEvidence
    status: Literal["compatible", "likely_incompatible", "uncertain"]
    confidence: ImpactConfidence | None
    message: str


@dataclass(frozen=True)
class SimulationResult:
    component: ImpactNode
    simulation: SimulationKind
    traversal: TraversalResult
    by_relation: Mapping[str, tuple[ImpactPath, ...]]
    call_checks: tuple[CallSiteCheck, ...]
    dynamic_accesses: tuple[DynamicAccess, ...]
    relative_imports: tuple[ImpactImport, ...]
    warnings: tuple[str, ...]

    @property
    def truncated(self) -> bool:
        return self.traversal.truncated


def _new_signature(text: str, current: FunctionSignature) -> FunctionSignature:
    if not text or len(text) > MAX_NEW_SIGNATURE_LENGTH:
        raise ValueError(
            f"new_signature must contain 1 to {MAX_NEW_SIGNATURE_LENGTH} characters"
        )
    supplied = text.strip()
    if "\n" in supplied or "\r" in supplied:
        raise ValueError("new_signature must be a single-line function signature")
    if supplied.startswith(("def ", "async def ")):
        header = supplied if supplied.endswith(":") else f"{supplied}:"
    else:
        parameters = supplied if supplied.startswith("(") else f"({supplied})"
        if not parameters.endswith(")"):
            raise ValueError("new_signature must contain a complete parameter list")
        header = f"def __impact_signature__{parameters}:"

    source = f"{header}\n    pass\n"
    try:
        parsed_ast = ast.parse(source)
    except (SyntaxError, ValueError) as exc:
        raise ValueError(f"new_signature is not valid Python: {exc.msg if isinstance(exc, SyntaxError) else exc}") from exc
    if (
        len(parsed_ast.body) != 1
        or not isinstance(parsed_ast.body[0], (ast.FunctionDef, ast.AsyncFunctionDef))
        or len(parsed_ast.body[0].body) != 1
        or not isinstance(parsed_ast.body[0].body[0], ast.Pass)
    ):
        raise ValueError("new_signature must be a function header, without a body")

    parsed = parse_python(source.encode("utf-8"), "<impact-new-signature>")
    if parsed.has_syntax_errors or len(parsed.impact_signatures) != 1:
        raise ValueError("new_signature could not be parsed")
    signature = parsed.impact_signatures[0]
    if signature.truncated:
        raise ValueError("new_signature exceeds the supported parameter limit")
    return replace(
        signature,
        qualified_name=current.qualified_name,
        line=current.line,
        bound_receiver=current.bound_receiver,
    )


def _check_arguments(
    arguments: CallArguments | None,
    signature: FunctionSignature,
    confidence: ImpactConfidence | None,
) -> tuple[Literal["compatible", "likely_incompatible", "uncertain"], str]:
    if arguments is None or confidence != "confirmed":
        return "uncertain", "Call arguments or target resolution are incomplete"
    if arguments.has_star_args or arguments.has_star_kwargs:
        return "uncertain", "Starred arguments prevent a static compatibility check"
    if signature.truncated:
        return "uncertain", "The supplied signature exceeds the analysis limit"

    parameters = list(signature.parameters)
    if (
        signature.bound_receiver
        and arguments.receiver_is_bound
        and parameters
        and parameters[0].name in {"self", "cls"}
    ):
        parameters = parameters[1:]

    positional = [
        parameter for parameter in parameters
        if parameter.kind in {"positional_only", "positional_or_keyword"}
    ]
    has_var_positional = any(
        parameter.kind == "var_positional" for parameter in parameters
    )
    has_var_keyword = any(
        parameter.kind == "var_keyword" for parameter in parameters
    )
    if arguments.positional_count > len(positional) and not has_var_positional:
        return "likely_incompatible", (
            f"{arguments.positional_count} positional arguments exceed "
            f"the {len(positional)} accepted by the new signature"
        )

    assigned_by_position = {
        parameter.name
        for parameter in positional[:arguments.positional_count]
    }
    by_name = {parameter.name: parameter for parameter in parameters}
    for keyword in arguments.keywords:
        parameter = by_name.get(keyword)
        if parameter is None:
            if has_var_keyword:
                continue
            return "likely_incompatible", f"Keyword argument {keyword!r} is no longer accepted"
        if parameter.kind == "positional_only":
            return "likely_incompatible", (
                f"Positional-only parameter {keyword!r} is supplied by keyword"
            )
        if keyword in assigned_by_position:
            return "likely_incompatible", (
                f"Parameter {keyword!r} is supplied both positionally and by keyword"
            )

    supplied_by_name = set(arguments.keywords)
    for parameter in parameters:
        if parameter.kind in {"var_positional", "var_keyword"} or parameter.has_default:
            continue
        if parameter.name in assigned_by_position or parameter.name in supplied_by_name:
            continue
        return "likely_incompatible", (
            f"Required parameter {parameter.name!r} is not supplied at this call site"
        )
    return "compatible", "Call arguments satisfy the new signature"


def _dynamic_accesses(
    index: DependencyIndex, component: ImpactNode
) -> tuple[DynamicAccess, ...]:
    candidate_names = {component.name, component.qualified_name}
    if component.kind == "module":
        module_name = component.path.replace("\\", "/").rsplit("/", 1)[-1]
        if module_name.endswith(".py"):
            module_name = module_name[:-3]
        if module_name == "__init__":
            module_name = component.path.replace("\\", "/").rsplit("/", 2)[-2]
        candidate_names.add(module_name)
        candidate_names.add(module_name.replace("/", "."))
        candidate_names.update(
            item.module for item in index.imports
            if item.target_module_path == component.path and item.module
        )
    found: dict[tuple[str, str, int], DynamicAccess] = {}
    for callsite in index.callsites:
        arguments = callsite.arguments
        if arguments is None:
            continue
        callee_name = callsite.callee.rsplit(".", 1)[-1]
        if (
            callee_name in _DYNAMIC_ACCESSORS
            and candidate_names.intersection(arguments.literal_strings)
        ):
            key = (
                callsite.source_node_id,
                callsite.evidence.path,
                callsite.evidence.line,
            )
            found[key] = DynamicAccess(
                source_node_id=callsite.source_node_id,
                evidence=callsite.evidence,
                reason=(
                    "A dynamic access uses a string matching the selected name; "
                    "the target cannot be statically confirmed"
                ),
            )
    for item in index.imports:
        if item.wildcard and item.target_module_path == component.path:
            key = (item.source_node_id, item.evidence.path, item.evidence.line)
            found[key] = DynamicAccess(
                source_node_id=item.source_node_id,
                evidence=item.evidence,
                reason="A wildcard import may depend on the selected name",
            )
    return tuple(sorted(
        found.values(),
        key=lambda item: (item.evidence.path, item.evidence.line, item.source_node_id),
    ))


def _component_members(index: DependencyIndex, component: ImpactNode) -> set[str]:
    members = {component.id}
    pending = [component.id]
    while pending:
        parent = pending.pop()
        for edge in index.outgoing.get(parent, ()):
            if edge.kind == "contains" and edge.target not in members:
                members.add(edge.target)
                pending.append(edge.target)
    return members


def simulate_impact(
    index: DependencyIndex,
    component_id: str,
    simulation: SimulationKind,
    *,
    new_signature: str | None = None,
    max_depth: int = 5,
) -> SimulationResult:
    if simulation not in {"delete", "rename", "move", "change_parameters", "modify"}:
        raise ValueError(f"Unsupported impact simulation: {simulation}")
    try:
        traversal = traverse_impact(index, component_id, max_depth=max_depth)
    except KeyError as exc:
        raise ValueError(str(exc)) from exc
    component = traversal.component
    paths = (*traversal.direct, *traversal.indirect)
    by_relation: dict[str, list[ImpactPath]] = {}
    call_checks: list[CallSiteCheck] = []
    dynamic_accesses: tuple[DynamicAccess, ...] = ()
    relative_imports: tuple[ImpactImport, ...] = ()
    warnings: list[str] = []

    if simulation == "move":
        moved_members = _component_members(index, component)
        allowed_edges = (
            {"imports"}
            if component.kind == "module"
            else {"calls", "imports", "references", "inherits"}
        )
        paths = tuple(
            path for path in paths
            if path.edges and all(edge.kind in allowed_edges for edge in path.edges)
        )
        relative_imports = tuple(
            item for item in index.imports
            if item.source_node_id in moved_members and item.level > 0
        )
        for path in paths:
            if path.edges:
                by_relation.setdefault(path.edges[0].kind, []).append(path)
        warnings.append(
            "No destination module path was supplied; destination-dependent "
            "relative imports and new import cycles cannot be determined."
        )
    elif simulation == "modify":
        paths = tuple(
            path for path in paths
            if path.edges and all(edge.kind == "calls" for edge in path.edges)
        )
        by_relation["calls"] = list(paths)
        warnings.append(
            "Callers could be affected by body changes; static analysis cannot "
            "establish runtime behavior."
        )
    elif simulation == "change_parameters":
        if component.kind not in {"function", "method"} or component.signature is None:
            raise ValueError("Parameter simulation requires a function or method signature")
        if new_signature is None:
            raise ValueError("new_signature is required for parameter simulation")
        updated_signature = _new_signature(new_signature, component.signature)
        for edge in index.incoming.get(component.id, ()):
            if edge.kind != "calls":
                continue
            status, message = _check_arguments(
                edge.call_arguments, updated_signature, edge.confidence,
            )
            call_checks.append(CallSiteCheck(
                source_node_id=edge.source,
                evidence=edge.evidence,
                status=status,
                confidence=edge.confidence,
                message=message,
            ))
            path = next(
                (item for item in traversal.direct if item.node_id == edge.source),
                None,
            )
            if path is not None:
                by_relation.setdefault("calls", []).append(path)
        if updated_signature.truncated:
            warnings.append("The new signature was only partially analyzed.")
    else:
        by_relation = {}
        for path in paths:
            if path.edges:
                by_relation.setdefault(path.edges[0].kind, []).append(path)
        if simulation == "rename":
            dynamic_accesses = _dynamic_accesses(index, component)

    if simulation == "delete":
        warnings.append(
            "These dependencies could be affected by deletion; the analysis cannot "
            "guarantee that no other behavior will break."
        )
    elif simulation == "rename":
        warnings.append(
            "Statically resolved references and imports may need updates; dynamic "
            "accesses remain uncertain."
        )
    elif simulation == "change_parameters":
        warnings.append(
            "Call compatibility is checked only for resolved call sites; other "
            "runtime callers may exist."
        )
    if traversal.truncated:
        warnings.append("Traversal was capped; the affected set is incomplete.")
    if traversal.uncertain:
        warnings.append(
            "Uncertain dependency links are shown separately and are not treated "
            "as confirmed impact."
        )

    return SimulationResult(
        component=component,
        simulation=simulation,
        traversal=traversal,
        by_relation={
            relation: tuple(sorted(
                {
                    (item.node_id, item.origin_id): item
                    for item in relation_paths
                }.values(),
                key=lambda item: (item.depth, item.node_id, item.origin_id),
            ))
            for relation, relation_paths in by_relation.items()
        },
        call_checks=tuple(sorted(
            call_checks,
            key=lambda item: (item.evidence.path, item.evidence.line, item.source_node_id),
        )),
        dynamic_accesses=dynamic_accesses,
        relative_imports=relative_imports,
        warnings=tuple(warnings),
    )
