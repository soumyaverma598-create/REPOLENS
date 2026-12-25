from dataclasses import replace

import pytest

from app.config import Settings
from app.schemas.repository import SourceFile
from app.services.architecture.base import EndpointRecord
from app.services.architecture.builder import build_endpoints
from app.services.impact.index import (
    ImpactEvidence,
    ImpactNode,
    _endpoint_path_matches,
    component_id,
    build_dependency_index,
)
from app.services.impact.traversal import traverse_impact
from app.services.impact.scoring import (
    ImpactScoringConfig,
    ImpactScoreThresholds,
    ImpactScoreWeights,
    score_impact,
    scoring_config_from_settings,
)
from app.services.impact.simulations import simulate_impact
from app.services.call_resolution import resolve_calls
from app.services.parser_service import parse_python


def _build(
    sources, *, max_nodes=30_000, max_edges=100_000, endpoints=None
):
    parsed_files = [
        parse_python(source.encode(), path)
        for path, source in sources.items()
    ]
    if endpoints is None:
        endpoints = build_endpoints([
            parsed.architecture_facts for parsed in parsed_files
        ])[0]
    calls = resolve_calls(parsed_files)
    imports = [item for parsed in parsed_files for item in parsed.imports]
    files = [
        SourceFile(path=path, size_bytes=len(source.encode()))
        for path, source in sources.items()
    ]
    index = build_dependency_index(
        parsed_files,
        calls,
        files,
        imports,
        endpoints=endpoints,
        max_nodes=max_nodes,
        max_edges=max_edges,
    )
    return index, parsed_files


def _node(index, path, qualified_name, line=None):
    matches = [
        node for node in index.nodes
        if node.path == path and node.qualified_name == qualified_name
        and (line is None or node.line == line)
    ]
    assert len(matches) == 1
    return matches[0]


def test_reverse_bfs_finds_direct_transitive_and_multiple_dependents_once():
    index, _ = _build({
        "app.py": """def target():
    pass

def middle():
    target()

def caller_one():
    middle()

def caller_two():
    middle()
""",
    })

    result = traverse_impact(index, _node(index, "app.py", "target").id)

    assert {index.by_id[item.node_id].qualified_name for item in result.direct} == {
        "middle",
    }
    assert {index.by_id[item.node_id].qualified_name for item in result.indirect} == {
        "caller_one",
        "caller_two",
    }
    assert [item.depth for item in result.indirect] == [2, 2]
    assert all(item.confidence == "confirmed" for item in (*result.direct, *result.indirect))
    assert all(edge.evidence.line > 0 for item in (*result.direct, *result.indirect) for edge in item.edges)


def test_cycles_are_safe_and_containment_is_not_an_impact_edge():
    index, _ = _build({
        "app.py": """def first():
    second()

def second():
    first()

class Group:
    def member(self):
        pass

def member_caller():
    value = Group()
    value.member()
""",
    })

    first = traverse_impact(index, _node(index, "app.py", "first").id)
    group = traverse_impact(index, _node(index, "app.py", "Group").id)

    assert [index.by_id[item.node_id].qualified_name for item in first.direct] == [
        "second",
    ]
    assert all(item.node_id != _node(index, "app.py", "first").id for item in first.direct)
    assert {
        index.by_id[item.node_id].qualified_name for item in group.direct
    } == {"member_caller"}
    assert not any(edge.kind == "contains" for item in group.direct for edge in item.edges)


def test_dependencies_are_separate_and_import_edges_include_module_dependents():
    index, _ = _build({
        "lib.py": "def target():\n    pass\n",
        "service.py": "from lib import target\n\ndef middle():\n    target()\n",
        "app.py": "from service import middle\n\ndef caller():\n    middle()\n",
    })

    target = _node(index, "lib.py", "__module__")
    impact = traverse_impact(index, target.id)
    function_impact = traverse_impact(
        index, _node(index, "lib.py", "target").id
    )
    caller = _node(index, "app.py", "caller")
    forward = traverse_impact(index, caller.id)

    assert any(index.by_id[item.node_id].kind == "module" for item in impact.direct)
    assert any(
        index.by_id[item.node_id].qualified_name == "middle"
        for item in function_impact.direct
    )
    assert forward.direct == ()
    assert index.by_id[forward.dependencies[0].node_id].qualified_name == "middle"


def test_parser_retains_signatures_base_classes_references_and_call_arguments():
    index, parsed_files = _build({
        "base.py": """class Parent:
    pass

def target(first: int, /, *, flag: bool = False, **options) -> str:
    return str(first)
""",
        "app.py": """from base import Parent, target as renamed

class Child(Parent):
    pass

def caller(*args, **kwargs):
    value = renamed(1, flag=True, *args, **kwargs)
    return Child
""",
    })

    parent = _node(index, "base.py", "Parent")
    child = _node(index, "app.py", "Child")
    assert any(
        edge.kind == "inherits" and edge.source == child.id and edge.target == parent.id
        for edge in index.edges
    )

    target = _node(index, "base.py", "target")
    signature = target.signature
    assert signature is not None
    assert [(item.name, item.kind, item.annotation, item.has_default) for item in signature.parameters] == [
        ("first", "positional_only", "int", False),
        ("flag", "keyword_only", "bool", True),
        ("options", "var_keyword", None, False),
    ]
    call_edge = next(
        edge for edge in index.edges
        if edge.kind == "calls" and edge.target == target.id
    )
    assert call_edge.call_arguments is not None
    assert call_edge.call_arguments.positional_count == 1
    assert call_edge.call_arguments.keywords == ("flag",)
    assert call_edge.call_arguments.has_star_args is True
    assert call_edge.call_arguments.has_star_kwargs is True
    assert any(
        edge.kind == "references" and edge.source == _node(index, "app.py", "caller").id
        and edge.target == child.id
        for edge in index.edges
    )
    assert all(parsed.impact_signatures for parsed in parsed_files)


def test_unresolved_calls_are_visible_as_uncertain_and_have_evidence():
    index, _ = _build({
        "app.py": "def caller():\n    missing()\n",
    })
    unresolved = next(node for node in index.nodes if node.synthetic)

    result = traverse_impact(index, unresolved.id)

    assert len(result.direct) == 1
    assert result.direct[0].confidence == "uncertain"
    assert result.uncertain == result.direct
    assert result.direct[0].edges[0].evidence == ImpactEvidence("app.py", 2)


def test_no_dependents_and_traversal_caps_are_reported():
    index, _ = _build({
        "app.py": "def lone():\n    pass\n",
    })
    lone = _node(index, "app.py", "lone")
    assert traverse_impact(index, lone.id).direct == ()

    large, _ = _build({
        "app.py": "def target():\n    pass\n" + "".join(
            f"def caller_{number}():\n    target()\n"
            for number in range(8)
        ),
    })
    capped = traverse_impact(
        large,
        _node(large, "app.py", "target").id,
        max_nodes=3,
        max_edges=100,
    )
    assert capped.truncated is True
    assert len(capped.direct) == 2


def test_index_caps_and_windows_style_paths():
    path = r"C:\work\repo\app.py"
    index, _ = _build(
        {path: "def first():\n    pass\n"},
        max_nodes=1,
    )

    assert index.truncated is True
    assert component_id(path, "first", 1) not in index.by_id
    module_id = component_id(path, "__module__", 1)
    assert index.by_id[module_id].name == "app.py"
    manual_node = ImpactNode(
        id=component_id(path, "first", 1),
        kind="function",
        name="first",
        path=path,
        qualified_name="first",
        line=1,
    )
    assert manual_node.path == path


def test_reverse_bfs_uses_the_shortest_path_when_cycles_exist():
    index, _ = _build({
        "app.py": """def target():
    direct()

def direct():
    target()
    via_middle()

def via_middle():
    target()
""",
    })

    result = traverse_impact(index, _node(index, "app.py", "target").id)
    by_name = {
        index.by_id[item.node_id].qualified_name: item
        for item in (*result.direct, *result.indirect)
    }

    assert by_name["direct"].depth == 1
    assert by_name["via_middle"].depth == 1
    assert all(item.depth == 1 for item in by_name.values())


def test_rename_uses_import_aliases_reexports_and_reports_dynamic_access():
    index, _ = _build({
        "pkg/__init__.py": "from .core import target as public_target\n",
        "pkg/core.py": "def target(value):\n    return value\n",
        "app.py": """from pkg import public_target as alias
def caller():
    alias(1)
    getattr(alias, "target")
    globals()["target"]
""",
        "wildcard.py": "from pkg.core import *\n",
    })
    target = _node(index, "pkg/core.py", "target")

    result = simulate_impact(index, target.id, "rename")

    assert "imports" in result.by_relation
    assert any(
        edge.target == target.id
        and edge.kind == "imports"
        and edge.evidence.path == "pkg/__init__.py"
        for edge in index.edges
    )
    assert {
        (item.evidence.path, item.evidence.line)
        for item in result.dynamic_accesses
    } >= {("app.py", 4), ("app.py", 5), ("wildcard.py", 1)}
    assert all(item.reason and item.evidence.line > 0 for item in result.dynamic_accesses)


def test_move_reports_importers_relative_imports_and_destination_limit():
    index, _ = _build({
        "pkg/lib.py": "def target():\n    from .helper import work\n    work()\n",
        "pkg/helper.py": "def work():\n    pass\n",
        "pkg/app.py": "from .lib import target\n\ndef caller():\n    target()\n",
    })
    module = _node(index, "pkg/lib.py", "__module__")

    result = simulate_impact(index, module.id, "move")

    assert result.by_relation["imports"]
    assert len(result.relative_imports) == 1
    assert result.relative_imports[0].level == 1
    assert any("No destination module path" in warning for warning in result.warnings)
    assert all(
        edge.kind == "imports"
        for path in result.by_relation["imports"]
        for edge in path.edges
    )
    target = _node(index, "pkg/lib.py", "target")
    moved_function = simulate_impact(index, target.id, "move")
    assert moved_function.by_relation["calls"]
    assert len(moved_function.relative_imports) == 1
    assert moved_function.relative_imports[0].source_node_id == target.id


def test_modify_and_delete_report_only_call_relationships():
    index, _ = _build({
        "app.py": """def target():
    pass
def middle():
    target()
def caller():
    middle()
""",
    })
    target = _node(index, "app.py", "target")

    modified = simulate_impact(index, target.id, "modify")
    deleted = simulate_impact(index, target.id, "delete")

    assert len(modified.by_relation["calls"]) == 2
    assert {
        path.depth for path in modified.by_relation["calls"]
    } == {1, 2}
    assert all(
        edge.kind == "calls"
        for path in modified.by_relation["calls"]
        for edge in path.edges
    )
    assert "calls" in deleted.by_relation


def test_parameter_simulation_checks_arguments_and_keeps_star_calls_uncertain():
    index, _ = _build({
        "app.py": """def target(first, second=0):
    pass
def accepted():
    target(1, required=2)
def too_many():
    target(1, 2, 3)
def old_keyword():
    target(first=1, old=2)
def missing_required():
    target(1)
def dynamic(*args, **kwargs):
    target(*args, **kwargs)
""",
    })
    target = _node(index, "app.py", "target")

    result = simulate_impact(
        index,
        target.id,
        "change_parameters",
        new_signature="def target(first, *, required):",
    )

    checks = {
        item.evidence.line: item.status
        for item in result.call_checks
    }
    assert checks == {
        4: "compatible",
        6: "likely_incompatible",
        8: "likely_incompatible",
        10: "likely_incompatible",
        12: "uncertain",
    }
    with pytest.raises(ValueError, match="valid Python"):
        simulate_impact(
            index,
            target.id,
            "change_parameters",
            new_signature="def target(",
        )


def test_score_counts_unique_dependents_and_exposes_unknown_inputs():
    index, _ = _build({
        "app.py": """def target():
    pass
def caller():
    target()
    target()
""",
    })
    target = _node(index, "app.py", "target")
    result = simulate_impact(index, target.id, "delete")
    config = ImpactScoringConfig(
        weights=ImpactScoreWeights(
            direct_dependent=2,
            indirect_dependent=1,
            affected_endpoint=4,
            written_model=5,
            no_related_test=3,
        ),
        thresholds=ImpactScoreThresholds(low_max=4, medium_max=10, high_max=20),
    )

    scored = score_impact(
        result,
        affected_endpoints=["endpoint", "endpoint"],
        written_models=["model"],
        has_related_tests=False,
        config=config,
    )

    assert scored.score == 14
    assert scored.level == "High"
    assert scored.incomplete is False
    assert next(
        item for item in scored.items if item.metric == "unique_direct_dependents"
    ).count == 1
    unknown = score_impact(result, config=config)
    assert unknown.incomplete is True
    assert {
        item.metric for item in unknown.items if not item.known
    } == {
        "affected_endpoints",
        "database_models_written",
        "no_related_tests_found",
    }


def test_uncertain_links_receive_no_points_and_settings_are_configurable():
    index, _ = _build({
        "app.py": """def target():
    pass
def caller():
    target()
""",
    })
    target = _node(index, "app.py", "target")
    result = simulate_impact(index, target.id, "delete")
    uncertain = replace(result.traversal.direct[0], confidence="uncertain")
    uncertain_traversal = replace(
        result.traversal,
        direct=(uncertain,),
        uncertain=(uncertain,),
    )
    result = replace(result, traversal=uncertain_traversal)
    settings_config = scoring_config_from_settings(Settings(
        impact_score_weight_direct_dependent=9,
        impact_score_low_max=2,
        impact_score_medium_max=8,
        impact_score_high_max=15,
    ))

    scored = score_impact(
        result,
        affected_endpoints=[],
        written_models=[],
        has_related_tests=True,
        config=settings_config,
    )

    assert scored.score == 0
    assert scored.incomplete is True
    assert scored.uncertain_links_not_scored == 1
    assert scored.weights.direct_dependent == 9


def test_sqlalchemy_models_and_session_operations_are_linked_statically():
    index, _ = _build({
        "app.py": """from sqlalchemy import ForeignKey, select, text
from sqlalchemy.orm import DeclarativeBase, Mapped, Session, mapped_column, relationship

class Base(DeclarativeBase):
    pass

class User(Base):
    __tablename__ = "users"
    id: Mapped[int] = mapped_column(primary_key=True)
    posts: Mapped[list["Post"]] = relationship("Post")

class Post(Base):
    __tablename__ = "posts"
    id: Mapped[int] = mapped_column(primary_key=True)
    user_id: Mapped[int] = mapped_column(ForeignKey("users.id"))

def read_user(db: Session):
    db.execute(select(User))
    db.execute(text("SELECT * FROM users"))
    db.add(Post())

def read_with_session():
    db = Session()
    db.query(User)

def unrelated_query():
    db = object()
    db.query(User)
""",
    })

    user = _node(index, "app.py", "User")
    post = _node(index, "app.py", "Post")
    user_model = next(item for item in index.models if item.node_id == user.id)
    model = next(item for item in index.models if item.node_id == post.id)
    uses = [
        item for item in index.database_uses
        if item.source_node_id == _node(index, "app.py", "read_user").id
    ]

    assert user.kind == "db_model"
    assert [(item.name, item.target) for item in user_model.relationships] == [
        ("posts", "Post")
    ]
    assert model.table == "posts"
    assert next(column for column in model.columns if column.name == "user_id").foreign_key == "users.id"
    assert [(item.operation, item.access, item.model_name) for item in uses] == [
        ("execute select", "read", "User"),
        ("execute", "unknown", None),
        ("add", "write", "Post"),
    ]
    session_uses = [
        item for item in index.database_uses
        if item.source_node_id == _node(index, "app.py", "read_with_session").id
    ]
    assert [(item.operation, item.access, item.model_name) for item in session_uses] == [
        ("query", "read", "User")
    ]
    assert not any(
        item.source_node_id == _node(index, "app.py", "unrelated_query").id
        for item in index.database_uses
    )
    assert {
        edge.database_access for edge in index.edges
        if edge.kind == "uses_model"
    } == {"read", "write"}
    assert all(
        edge.evidence.line > 0
        for edge in index.edges if edge.kind == "uses_model"
    )


def test_test_fixture_and_parameterized_endpoint_links_use_literal_evidence():
    endpoint = EndpointRecord(
        id="GET /users/{user_id}",
        method="GET",
        path="/users/{user_id}",
        handler="read_user_route",
        params=(),
        request_model=None,
        response_model=None,
        auth="unknown",
        framework="FastAPI",
        location_path="app.py",
        location_line=8,
    )
    index, _ = _build({
        "app.py": """from fastapi import FastAPI
app = FastAPI()

def read_user(user_id: int):
    return user_id

@app.get("/users/{user_id}")
def read_user_route(user_id: int):
    return read_user(user_id)
""",
        "tests/conftest.py": """import pytest
from app import read_user

@pytest.fixture
def user_result():
    return read_user(1)
""",
        "tests/test_users.py": """from fastapi.testclient import TestClient
from app import app

client = TestClient(app)

def test_read_user(user_result):
    assert user_result
    client.get("/users/1")

def test_mapping_get_is_not_a_request():
    {"/users/1": True}.get("/users/1")

def test_shadowed_client(client):
    client.get("/users/1")
""",
    }, endpoints=[endpoint])
    test_node = _node(index, "tests/test_users.py", "test_read_user")
    mapping_test = _node(index, "tests/test_users.py", "test_mapping_get_is_not_a_request")
    shadowed_test = _node(index, "tests/test_users.py", "test_shadowed_client")
    fixture_node = _node(index, "tests/conftest.py", "user_result")
    handler = _node(index, "app.py", "read_user_route")
    endpoint_node_id = component_id(
        "app.py", f"__endpoint__:{endpoint.id}", endpoint.location_line
    )

    assert any(
        edge.source == test_node.id and edge.target == fixture_node.id
        and edge.kind == "tests" and edge.evidence.line == 6
        for edge in index.edges
    )
    assert any(
        edge.source == test_node.id and edge.kind == "tests"
        and edge.target == endpoint_node_id
        and edge.evidence.line == 8
        for edge in index.edges
    )
    assert not any(
        edge.source in {mapping_test.id, shadowed_test.id}
        and edge.target == endpoint_node_id and edge.kind == "tests"
        for edge in index.edges
    )
    endpoint_impact = traverse_impact(index, handler.id)
    assert any(
        index.by_id[item.node_id].kind == "endpoint"
        for item in endpoint_impact.direct
    )


def test_unittest_test_links_through_resolved_calls():
    index, _ = _build({
        "app.py": "def target():\n    pass\n",
        "tests/test_target.py": """from unittest import TestCase
from app import target

class TargetTests(TestCase):
    def test_target(self):
        target()
""",
    })
    test = _node(index, "tests/test_target.py", "TargetTests.test_target")
    target = _node(index, "app.py", "target")

    assert test.heuristic is False
    assert any(
        edge.source == test.id and edge.target == target.id
        and edge.kind == "tests" and edge.evidence.path == "tests/test_target.py"
        for edge in index.edges
    )


def test_literal_endpoint_paths_match_catchall_route_segments():
    assert _endpoint_path_matches(
        "/files/{file_path:path}", "/files/docs/api/schema.json"
    )
    assert not _endpoint_path_matches(
        "/files/{file_path:path}", "/users/docs/api/schema.json"
    )
    assert not _endpoint_path_matches("unresolved", "/unresolved")
