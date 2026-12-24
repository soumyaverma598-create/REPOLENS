import hashlib
from collections import defaultdict
from typing import Literal

from tree_sitter import Node

from app.config import Settings
from app.models.repository import FunctionCodeMetrics, RepositoryRecord
from app.schemas.repository import (
    CodeHealthFinding,
    CodeHealthLocation,
    CodeHealthReport,
    CodeHealthThresholds,
)
from app.services.graph_service import resolve_import

MAX_FUNCTION_CODE_METRICS_PER_REPOSITORY = 25_000
MAX_HEALTH_HASH_NODES_PER_REPOSITORY = 2_000_000
MAX_HEALTH_HASH_NODES_PER_FUNCTION = 20_000
MAX_CODE_HEALTH_FINDINGS = 2_000
MAX_RELATED_CODE_LOCATIONS = 20
CodeHealthRule = Literal[
    "cyclomatic_complexity",
    "long_function",
    "incoming_coupling",
    "outgoing_coupling",
    "circular_dependency",
    "duplicate_function",
]
Comparison = Literal["greater_than", "at_least"]

_DECISION_NODES = {
    "if_statement",
    "elif_clause",
    "for_statement",
    "while_statement",
    "except_clause",
    "except_group_clause",
    "boolean_operator",
    "conditional_expression",
    "for_in_clause",
    "if_clause",
    "case_clause",
}
_NESTED_SCOPE_NODES = {"function_definition", "class_definition", "lambda"}
_NORMALIZED_LITERAL_NODES = {
    "integer",
    "float",
    "string_content",
    "escape_sequence",
    "string_start",
    "string_end",
    "true",
    "false",
    "none",
    "ellipsis",
}


def _normalized_syntax_hash(node: Node, max_nodes: int) -> tuple[str | None, int]:
    if max_nodes <= 0:
        return None, 0

    digest = hashlib.sha256()
    stack: list[tuple[Node, bool]] = [(node, False)]
    visited = 0
    while stack:
        current, closing = stack.pop()
        if closing:
            digest.update(b")")
            continue
        if current.type == "comment":
            continue
        visited += 1
        if visited > max_nodes:
            return None, max_nodes

        digest.update(b"(")
        digest.update(current.type.encode("utf-8"))
        digest.update(b":")
        children = [child for child in current.children if child.type != "comment"]
        if children:
            stack.append((current, True))
            stack.extend((child, False) for child in reversed(children))
        else:
            if current.type == "identifier":
                digest.update(b"<identifier>")
            elif current.type in _NORMALIZED_LITERAL_NODES:
                digest.update(b"<literal>")
            else:
                digest.update(current.text or b"")
            digest.update(b")")
    return digest.hexdigest(), visited


def _meaningful_statement_count(body: Node | None) -> int:
    if body is None:
        return 0
    statements = [
        child for child in body.named_children
        if child.type not in {"comment", "pass_statement"}
    ]
    if statements and statements[0].type == "expression_statement":
        if any(
            child.type in {"string", "concatenated_string"}
            for child in statements[0].named_children
        ):
            statements.pop(0)
    return len(statements)


def analyze_function_node(
    node: Node,
    path: str,
    qualified_name: str,
    max_hash_nodes: int,
) -> tuple[FunctionCodeMetrics, int]:
    body = node.child_by_field_name("body")
    complexity = 1
    stack = list(reversed(body.named_children)) if body is not None else []
    while stack:
        current = stack.pop()
        if current.type in _NESTED_SCOPE_NODES:
            continue
        if current.type in _DECISION_NODES:
            complexity += 1
        stack.extend(reversed(current.named_children))

    syntax_hash, hashed_nodes = _normalized_syntax_hash(
        node, min(max_hash_nodes, MAX_HEALTH_HASH_NODES_PER_FUNCTION)
    )
    return (
        FunctionCodeMetrics(
            path=path,
            qualified_name=qualified_name,
            start_line=node.start_point.row + 1,
            end_line=node.end_point.row + 1,
            cyclomatic_complexity=complexity,
            statement_count=_meaningful_statement_count(body),
            normalized_syntax_hash=syntax_hash,
        ),
        hashed_nodes,
    )


def _thresholds(settings: Settings) -> CodeHealthThresholds:
    return CodeHealthThresholds(
        cyclomatic_complexity=settings.code_health_complexity_threshold,
        long_function_lines=settings.code_health_long_function_lines,
        incoming_coupling=settings.code_health_incoming_coupling_threshold,
        outgoing_coupling=settings.code_health_outgoing_coupling_threshold,
        circular_min_files=settings.code_health_cycle_min_files,
        duplicate_min_functions=settings.code_health_duplicate_min_functions,
        duplicate_min_statements=settings.code_health_duplicate_min_statements,
    )


def _finding(
    *,
    rule: CodeHealthRule,
    title: str,
    subject: str,
    subject_path: str,
    path: str,
    line: int,
    value: int,
    threshold: int,
    comparison: Comparison,
    related: list[CodeHealthLocation] | None = None,
) -> CodeHealthFinding:
    return CodeHealthFinding(
        rule=rule,
        title=title,
        subject=subject,
        subject_path=subject_path,
        path=path,
        line=line,
        value=value,
        threshold=threshold,
        comparison=comparison,
        related=(related or [])[:MAX_RELATED_CODE_LOCATIONS],
    )


def build_code_health_report(
    record: RepositoryRecord, settings: Settings
) -> CodeHealthReport:
    thresholds = _thresholds(settings)
    findings: list[CodeHealthFinding] = []

    for metric in record.function_code_metrics:
        if metric.cyclomatic_complexity > thresholds.cyclomatic_complexity:
            findings.append(_finding(
                rule="cyclomatic_complexity",
                title="High cyclomatic complexity",
                subject=metric.qualified_name,
                subject_path=metric.path,
                path=metric.path,
                line=metric.start_line,
                value=metric.cyclomatic_complexity,
                threshold=thresholds.cyclomatic_complexity,
                comparison="greater_than",
            ))
        line_count = metric.end_line - metric.start_line + 1
        if line_count > thresholds.long_function_lines:
            findings.append(_finding(
                rule="long_function",
                title="Long function",
                subject=metric.qualified_name,
                subject_path=metric.path,
                path=metric.path,
                line=metric.start_line,
                value=line_count,
                threshold=thresholds.long_function_lines,
                comparison="greater_than",
            ))

    duplicate_groups: dict[str, list[FunctionCodeMetrics]] = defaultdict(list)
    for metric in record.function_code_metrics:
        if (
            metric.normalized_syntax_hash is not None
            and metric.statement_count >= thresholds.duplicate_min_statements
        ):
            duplicate_groups[metric.normalized_syntax_hash].append(metric)
    for group in duplicate_groups.values():
        if len(group) < thresholds.duplicate_min_functions:
            continue
        members = sorted(group, key=lambda item: (item.path, item.start_line))
        primary = members[0]
        findings.append(_finding(
            rule="duplicate_function",
            title="Duplicate function body",
            subject=primary.qualified_name,
            subject_path=primary.path,
            path=primary.path,
            line=primary.start_line,
            value=len(members),
            threshold=thresholds.duplicate_min_functions,
            comparison="at_least",
            related=[
                CodeHealthLocation(
                    path=item.path, line=item.start_line, label=item.qualified_name
                )
                for item in members[1:]
            ],
        ))

    graph_edges = {(edge.source, edge.target) for edge in record.graph.edges}
    edge_lines: dict[tuple[str, str], int] = {}
    files = {item.path for item in record.files}
    for statement in record.imports:
        for target in resolve_import(statement, files):
            edge = (statement.path, target)
            if statement.path != target and edge in graph_edges:
                edge_lines.setdefault(edge, statement.start_line)

    def edge_location(source: str, target: str) -> CodeHealthLocation:
        line = edge_lines.get((source, target))
        if line is None:
            raise RuntimeError(
                f"Graph edge {source!r} -> {target!r} has no import source location"
            )
        return CodeHealthLocation(
            path=source, line=line, label=f"imports {target}"
        )

    for node in record.graph.nodes:
        if node.in_degree > thresholds.incoming_coupling:
            incoming_edges = sorted(
                (edge.source, edge.target)
                for edge in record.graph.edges
                if edge.target == node.id
            )
            locations = [
                edge_location(source, target) for source, target in incoming_edges
            ]
            if locations:
                evidence = locations[0]
                findings.append(_finding(
                    rule="incoming_coupling",
                    title="High incoming file coupling",
                    subject=node.id,
                    subject_path=node.id,
                    path=evidence.path,
                    line=evidence.line,
                    value=node.in_degree,
                    threshold=thresholds.incoming_coupling,
                    comparison="greater_than",
                    related=locations,
                ))
        if node.out_degree > thresholds.outgoing_coupling:
            outgoing_edges = sorted(
                (edge.source, edge.target)
                for edge in record.graph.edges
                if edge.source == node.id
            )
            locations = [
                edge_location(source, target) for source, target in outgoing_edges
            ]
            if locations:
                evidence = locations[0]
                findings.append(_finding(
                    rule="outgoing_coupling",
                    title="High outgoing file coupling",
                    subject=node.id,
                    subject_path=node.id,
                    path=evidence.path,
                    line=evidence.line,
                    value=node.out_degree,
                    threshold=thresholds.outgoing_coupling,
                    comparison="greater_than",
                    related=locations,
                ))

    for group in record.graph.circular_dependencies:
        if len(group) < thresholds.circular_min_files:
            continue
        members = set(group)
        internal_edges = sorted(
            (edge.source, edge.target)
            for edge in record.graph.edges
            if edge.source in members and edge.target in members
        )
        locations = [
            edge_location(source, target) for source, target in internal_edges
        ]
        if not locations:
            continue
        evidence = locations[0]
        findings.append(_finding(
            rule="circular_dependency",
            title="Circular file dependency",
            subject=f"{len(group)} mutually dependent files",
            subject_path=group[0],
            path=evidence.path,
            line=evidence.line,
            value=len(group),
            threshold=thresholds.circular_min_files,
            comparison="at_least",
            related=locations,
        ))

    findings.sort(key=lambda item: (item.path, item.line, item.rule, item.subject))
    findings_truncated = len(findings) > MAX_CODE_HEALTH_FINDINGS
    return CodeHealthReport(
        thresholds=thresholds,
        analyzed_files=sum(1 for item in record.files if item.parsed),
        analyzed_functions=len(record.function_code_metrics),
        truncated=record.code_health_truncated or findings_truncated,
        findings=findings[:MAX_CODE_HEALTH_FINDINGS],
    )
