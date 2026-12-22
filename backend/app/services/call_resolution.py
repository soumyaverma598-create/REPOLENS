import builtins
from collections import defaultdict
from dataclasses import dataclass

from app.schemas.repository import FunctionCall, ImportStatement, Symbol
from app.services.graph_service import resolve_import
from app.services.parser_service import (
    CallSite,
    ImportBinding,
    ParsedPython,
)


@dataclass(frozen=True)
class _Target:
    path: str
    qualified_name: str
    line: int


def _index_symbols(parsed_files: list[ParsedPython]):
    by_scope: dict[tuple[str, tuple[str, ...]], dict[str, list[Symbol]]] = defaultdict(
        lambda: defaultdict(list)
    )
    methods: dict[tuple[str, tuple[str, ...], str], list[Symbol]] = defaultdict(list)
    for parsed in parsed_files:
        for symbol in parsed.symbols:
            parts = tuple(symbol.qualified_name.split("."))
            scope, name = parts[:-1], parts[-1]
            by_scope[(symbol.path, scope)][name].append(symbol)
            if symbol.kind == "method":
                methods[(symbol.path, scope, name)].append(symbol)
    return by_scope, methods


def _target(symbols: list[Symbol] | None) -> _Target | None:
    if symbols is None or len(symbols) != 1:
        return None
    symbol = symbols[0]
    return _Target(symbol.path, symbol.qualified_name, symbol.start_line)


def _update(
    call: FunctionCall,
    target: _Target | None = None,
    *,
    resolution: str = "resolved",
    reason: str | None = None,
) -> FunctionCall:
    return call.model_copy(update={
        "resolution": resolution if target or resolution == "builtin" else "unresolved",
        "target_path": target.path if target else None,
        "target_qualified_name": target.qualified_name if target else None,
        "target_line": target.line if target else None,
        "unresolved_reason": (
            None if target or resolution == "builtin"
            else reason or "definition_not_found"
        ),
    })


def _binding_for(
    bindings: list[ImportBinding], scope: tuple[str, ...], name: str
) -> list[ImportBinding]:
    return [
        binding for binding in bindings
        if binding.scope == scope and binding.local_name == name
    ]


def _import_module_path(
    binding: ImportBinding, files: set[str]
) -> tuple[str | None, str | None]:
    item = ImportStatement(
        path=binding.path,
        module=binding.module,
        names=[],
        level=binding.level,
        start_line=1,
        end_line=1,
    )
    targets = resolve_import(item, files)
    if not targets:
        return None, "import_module_not_found"
    if len(targets) != 1:
        return None, "ambiguous_import_module"
    return next(iter(targets)), None


def _resolve_imported_name(
    binding: ImportBinding,
    files: set[str],
    symbols_by_scope: dict[tuple[str, tuple[str, ...]], dict[str, list[Symbol]]],
) -> tuple[_Target | None, str | None]:
    target_path, reason = _import_module_path(binding, files)
    if target_path is None:
        return None, reason
    targets = _target(symbols_by_scope.get((target_path, ()), {}).get(
        binding.imported_name or ""
    ))
    if targets is None:
        return None, "imported_definition_not_found"
    return targets, None


def _resolve_module_member(
    binding: ImportBinding,
    parts: tuple[str, ...],
    files: set[str],
    symbols_by_scope: dict[tuple[str, tuple[str, ...]], dict[str, list[Symbol]]],
) -> tuple[_Target | None, str | None]:
    access = binding.module_access
    if access is None or len(parts) != len(access) + 1 or parts[:len(access)] != access:
        return None, "unsupported_module_attribute"
    if binding.module == "" and binding.imported_name is not None:
        item = ImportStatement(
            path=binding.path,
            module="",
            names=[binding.imported_name],
            level=binding.level,
            start_line=1,
            end_line=1,
        )
        targets = resolve_import(item, files)
        if len(targets) == 1:
            target_path, reason = next(iter(targets)), None
        elif len(targets) > 1:
            return None, "ambiguous_import_module"
        else:
            return None, "import_module_not_found"
    else:
        target_path, reason = _import_module_path(binding, files)
    if target_path is None:
        return None, reason
    member = parts[-1]
    target = _target(symbols_by_scope.get((target_path, ()), {}).get(member))
    if target is None:
        return None, "module_member_not_found"
    return target, None


def _resolve_self_method(
    site: CallSite,
    parsed: ParsedPython,
    methods: dict[tuple[str, tuple[str, ...], str], list[Symbol]],
) -> FunctionCall | None:
    parts = site.callee_parts
    if parts is None or len(parts) != 2 or parts[0] != "self":
        return None
    if any("self" in scope for scope in site.lambda_bindings):
        return _update(site.call, reason="shadowed_receiver")
    if any("self" in scope for scope in site.comprehension_bindings):
        return _update(site.call, reason="shadowed_receiver")
    for scope in site.function_scopes:
        if "self" in parsed.assigned_names.get(scope, frozenset()):
            return _update(site.call, reason="shadowed_receiver")
    if site.class_scope is None:
        return _update(site.call, reason="receiver_not_known")
    method_scope = next(
        (
            scope for scope in reversed(site.function_scopes)
            if len(scope) > 1 and scope[:-1] == site.class_scope
            and "self" in parsed.parameter_names.get(scope, frozenset())
            and scope not in parsed.static_methods
        ),
        None,
    )
    if method_scope is None:
        return _update(site.call, reason="receiver_not_known")
    target = _target(methods.get((parsed.path, site.class_scope, parts[1])))
    if target is None:
        return _update(site.call, reason="method_not_found")
    return _update(site.call, target, resolution="likely")


def _resolve_local_method(
    site: CallSite,
    parsed: ParsedPython,
    methods: dict[tuple[str, tuple[str, ...], str], list[Symbol]],
    local_instances: dict[
        tuple[str, tuple[str, ...], str],
        tuple[_Target, bool, int],
    ],
    self_enter_classes: dict[str, frozenset[tuple[str, ...]]],
) -> FunctionCall | None:
    parts = site.callee_parts
    if parts is None or len(parts) != 2:
        return None
    variable, method_name = parts
    if (
        any(variable in scope for scope in site.lambda_bindings)
        or any(variable in scope for scope in site.comprehension_bindings)
    ):
        return None
    for scope in site.lookup_scopes:
        instance = local_instances.get((parsed.path, scope, variable))
        if instance is not None:
            class_target, requires_self_enter, binding_line = instance
            if site.call.line <= binding_line:
                return _update(site.call, reason="instance_not_yet_bound")
            class_scope = tuple(class_target.qualified_name.split("."))
            if (
                requires_self_enter
                and class_scope not in self_enter_classes.get(class_target.path, frozenset())
            ):
                return _update(site.call, reason="context_manager_does_not_return_self")
            method = _target(
                methods.get((class_target.path, class_scope, method_name))
            )
            if method is None:
                return _update(site.call, reason="method_not_found")
            return _update(site.call, method, resolution="likely")
        if (
            variable in parsed.bound_names.get(scope, frozenset())
            or variable in parsed.assigned_names.get(scope, frozenset())
            or _binding_for(parsed.import_bindings, scope, variable)
        ):
            return None
    return None


def _resolve_call(
    site: CallSite,
    parsed: ParsedPython,
    files: set[str],
    symbols_by_scope: dict[tuple[str, tuple[str, ...]], dict[str, list[Symbol]]],
    methods: dict[tuple[str, tuple[str, ...], str], list[Symbol]],
    local_instances: dict[
        tuple[str, tuple[str, ...], str],
        tuple[_Target, bool, int],
    ],
    self_enter_classes: dict[str, frozenset[tuple[str, ...]]],
) -> FunctionCall:
    self_call = _resolve_self_method(site, parsed, methods)
    if self_call is not None:
        return self_call
    local_call = _resolve_local_method(
        site, parsed, methods, local_instances, self_enter_classes
    )
    if local_call is not None:
        return local_call
    parts = site.callee_parts
    if parts is None or not parts:
        return _update(site.call, reason="unsupported_expression")
    first = parts[0]
    if any(first in scope for scope in site.lambda_bindings):
        return _update(site.call, reason="shadowed_name")
    if any(first in scope for scope in site.comprehension_bindings):
        return _update(site.call, reason="shadowed_name")

    for scope in site.lookup_scopes:
        bound = parsed.bound_names.get(scope, frozenset())
        if first in parsed.assigned_names.get(scope, frozenset()):
            return _update(site.call, reason="shadowed_name")
        bindings = _binding_for(parsed.import_bindings, scope, first)
        symbols = symbols_by_scope.get((parsed.path, scope), {}).get(first)
        if bindings:
            if symbols:
                return _update(site.call, reason="redefined_import")
            if len(bindings) != 1:
                return _update(site.call, reason="ambiguous_import")
            binding = bindings[0]
            if binding.module_access is not None and len(parts) > 1:
                target, reason = _resolve_module_member(
                    binding, parts, files, symbols_by_scope
                )
                return _update(site.call, target, reason=reason)
            if binding.imported_name is not None:
                if len(parts) != 1:
                    return _update(site.call, reason="unsupported_import_attribute")
                target, reason = _resolve_imported_name(binding, files, symbols_by_scope)
                return _update(site.call, target, reason=reason)
            target, reason = _resolve_module_member(
                binding, parts, files, symbols_by_scope
            )
            return _update(site.call, target, reason=reason)
        if len(parts) == 1:
            target = _target(symbols)
            if target is not None:
                return _update(site.call, target, resolution="resolved")
            if symbols:
                return _update(site.call, reason="ambiguous_definition")
        if first in bound:
            return _update(site.call, reason="shadowed_name")
        if len(parts) > 1 and first in bound:
            return _update(site.call, reason="dynamic_attribute")

    if len(parts) > 1:
        return _update(site.call, reason="unimported_attribute")
    if callable(getattr(builtins, first, None)):
        return _update(site.call, resolution="builtin")
    return _update(site.call, reason="definition_not_found")


def resolve_calls(parsed_files: list[ParsedPython]) -> list[FunctionCall]:
    """Resolve only local definitions and imports that map unambiguously to repository files."""
    files = {parsed.path for parsed in parsed_files}
    symbols_by_scope, methods = _index_symbols(parsed_files)
    self_enter_classes = {
        parsed.path: parsed.self_enter_classes for parsed in parsed_files
    }
    local_instances: dict[
        tuple[str, tuple[str, ...], str],
        tuple[_Target, bool, int],
    ] = {}
    classes: dict[tuple[str, str], list[Symbol]] = defaultdict(list)
    for parsed in parsed_files:
        for symbol in parsed.symbols:
            if symbol.kind == "class":
                classes[(symbol.path, symbol.qualified_name)].append(symbol)
    for parsed in parsed_files:
        for binding in parsed.local_instance_bindings:
            constructor_call = FunctionCall(
                path=parsed.path,
                caller=".".join(binding.scope) or None,
                callee=".".join(binding.constructor_parts),
                line=binding.line,
            )
            constructor_site = CallSite(
                call=constructor_call,
                lookup_scopes=binding.lookup_scopes,
                function_scopes=(binding.scope,) if binding.scope else (),
                class_scope=None,
                lambda_bindings=(),
                comprehension_bindings=(),
                callee_parts=binding.constructor_parts,
            )
            constructor = _resolve_call(
                constructor_site, parsed, files, symbols_by_scope, methods, {}, {}
            )
            if constructor.resolution != "resolved" or constructor.target_path is None:
                continue
            class_qualified_name = constructor.target_qualified_name
            if class_qualified_name is None:
                continue
            class_symbol = _target(
                classes.get((constructor.target_path, class_qualified_name))
            )
            if class_symbol is None:
                continue
            local_instances[
                (parsed.path, binding.scope, binding.variable)
            ] = (
                class_symbol,
                binding.requires_self_enter,
                binding.line,
            )
    calls: list[FunctionCall] = []
    for parsed in parsed_files:
        calls.extend(
            _resolve_call(
                site, parsed, files, symbols_by_scope, methods,
                local_instances, self_enter_classes,
            )
            for site in parsed.call_sites
        )
    return calls
