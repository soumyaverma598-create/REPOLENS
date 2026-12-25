import json
import shutil
from types import SimpleNamespace
from unittest.mock import Mock

import pytest
from fastapi.testclient import TestClient

from app.config import Settings, get_settings
from app.database.registry import registry
from app.main import app
from app.services import repository_service
from app.services import github_service
from app.services import llm_service
from app.services.call_resolution import resolve_calls
from app.services.parser_service import MAX_CALLEE_LENGTH, parse_python

API = "/api/v1/repositories"
URL = "https://github.com/octo/demo"
client = TestClient(app)
ORIGINAL_GET_COMMIT_SHA = github_service.get_commit_sha

FIXTURE = {
    "pkg/__init__.py": "",
    "pkg/a.py": "from . import b\nimport os\n\nclass A:\n    @property\n    def m(self):\n        def inner():\n            pass\n",
    "pkg/b.py": "from .a import A\n\nasync def run():\n    pass\n",
    "main.py": "import pkg.a as alias\nfrom pkg.b import (run as r,)\nmodule_call()\n",
    "venv/skip.py": "def no(): pass\n",
    "blob.py": "\0binary",
    "untrusted.py": 'raise RuntimeError("repository code must not execute")\n',
}


@pytest.fixture(autouse=True)
def clean(monkeypatch):
    registry.clear()
    monkeypatch.setattr(
        github_service, "get_commit_sha", lambda repository, settings: "a" * 40
    )
    yield
    app.dependency_overrides.clear()
    registry.clear()


@pytest.fixture
def repo(tmp_path, monkeypatch):
    source = tmp_path / "source"
    for name, content in FIXTURE.items():
        (source / name).parent.mkdir(parents=True, exist_ok=True)
        (source / name).write_text(content)
    clone = Mock(
        side_effect=lambda owner, name, dest, settings: shutil.copytree(source, dest)
    )
    monkeypatch.setattr(github_service, "clone_repository", clone)
    return clone


@pytest.fixture
def trace_repo(tmp_path, monkeypatch):
    source = tmp_path / "trace-source"
    source.mkdir()
    (source / "flow.py").write_text(
        "def root():\n"
        "    child()\n"
        "    missing()\n"
        "\n"
        "def child():\n"
        "    root()\n"
        "    leaf()\n"
        "\n"
        "def leaf():\n"
        "    pass\n"
    )
    monkeypatch.setattr(
        github_service,
        "clone_repository",
        lambda owner, name, dest, settings: shutil.copytree(source, dest),
    )
    return create()


@pytest.fixture
def code_health_sources(tmp_path, monkeypatch):
    source = tmp_path / "code-health-source"
    source.mkdir()
    (source / "a.py").write_text("import b\n")
    (source / "b.py").write_text("import a\n")
    (source / "metrics.py").write_text(
        "def duplicate_first(value):\n"
        "    if value:\n"
        "        result = process(value)\n"
        "    else:\n"
        "        result = process(0)\n"
        "    return result\n"
        "\n"
        "def duplicate_second(other):\n"
        "    if other:\n"
        "        output = process(other)\n"
        "    else:\n"
        "        output = process(99)\n"
        "    return output\n"
        "\n"
        "def branched(a, b, c):\n"
        "    if a and b:\n"
        "        first()\n"
        "    elif c:\n"
        "        second()\n"
        "\n"
        "def too_long():\n"
        "    first()\n"
        "    second()\n"
        "    return\n"
        "\n"
        "def trivial_one(value): return value\n"
        "def trivial_two(other): return other\n"
    )
    monkeypatch.setattr(
        github_service,
        "clone_repository",
        lambda owner, name, dest, settings: shutil.copytree(source, dest),
    )
    return source


def create():
    return client.post(API, json={"url": URL})


def test_health():
    assert client.get("/api/v1/health").json() == {"status": "ok"}


def test_future_import_is_recorded_without_becoming_a_name_binding():
    parsed = parse_python(
        b"from __future__ import annotations\n\ndef target():\n    pass\n",
        "future_import.py",
    )

    assert [(item.module, item.names) for item in parsed.imports] == [
        ("__future__", ["annotations"])
    ]
    assert parsed.import_bindings == []
    assert [symbol.qualified_name for symbol in parsed.symbols] == ["target"]


def test_function_code_metrics_count_branches_and_exclude_nested_functions():
    parsed = parse_python(
        b"def outer(a, b, c):\n"
        b"    if a and b:\n"
        b"        pass\n"
        b"    elif c:\n"
        b"        pass\n"
        b"    def inner(value):\n"
        b"        if value:\n"
        b"            pass\n",
        "metrics.py",
    )
    metrics = {item.qualified_name: item for item in parsed.function_code_metrics}

    assert metrics["outer"].cyclomatic_complexity == 4
    assert metrics["outer.inner"].cyclomatic_complexity == 2


def test_code_health_reports_thresholded_tree_sitter_and_graph_findings(
    code_health_sources, monkeypatch
):
    del code_health_sources
    settings = Settings(
        code_health_complexity_threshold=3,
        code_health_long_function_lines=3,
        code_health_incoming_coupling_threshold=0,
        code_health_outgoing_coupling_threshold=0,
        code_health_cycle_min_files=2,
        code_health_duplicate_min_functions=2,
        code_health_duplicate_min_statements=2,
    )
    monkeypatch.setitem(app.dependency_overrides, get_settings, lambda: settings)
    created = create()
    response = client.get(f"{API}/{created.json()['id']}/code-health")

    assert response.status_code == 200
    report = response.json()
    findings = report["findings"]
    rules = {finding["rule"] for finding in findings}
    assert {
        "cyclomatic_complexity",
        "long_function",
        "incoming_coupling",
        "outgoing_coupling",
        "circular_dependency",
        "duplicate_function",
    }.issubset(rules)

    complexity = next(
        finding for finding in findings
        if finding["rule"] == "cyclomatic_complexity"
        and finding["subject"] == "branched"
    )
    assert (complexity["value"], complexity["threshold"]) == (4, 3)
    assert (complexity["path"], complexity["line"]) == ("metrics.py", 15)

    duplicate_findings = [
        finding for finding in findings if finding["rule"] == "duplicate_function"
    ]
    assert len(duplicate_findings) == 1
    duplicate = duplicate_findings[0]
    assert duplicate["value"] == duplicate["threshold"] == 2
    assert [location["label"] for location in duplicate["related"]] == [
        "duplicate_second"
    ]
    assert report["thresholds"]["cyclomatic_complexity"] == 3
    assert report["analyzed_functions"] == 6
    assert report["truncated"] is False


def test_impact_api_returns_endpoint_database_and_related_test_links(
    tmp_path, monkeypatch
):
    source = tmp_path / "impact-source"
    (source / "tests").mkdir(parents=True)
    (source / "app.py").write_text(
        "from fastapi import FastAPI\n"
        "from sqlalchemy import select, text\n"
        "from sqlalchemy.orm import DeclarativeBase, Mapped, Session, mapped_column\n"
        "\n"
        "app = FastAPI()\n"
        "\n"
        "class Base(DeclarativeBase):\n"
        "    pass\n"
        "\n"
        "class User(Base):\n"
        "    __tablename__ = 'users'\n"
        "    id: Mapped[int] = mapped_column(primary_key=True)\n"
        "\n"
        "def read_user(db: Session, user_id: int):\n"
        "    db.execute(select(User))\n"
        "    db.execute(text('SELECT * FROM users'))\n"
        "    return db.get(User, user_id)\n"
        "\n"
        "@app.get('/users/{user_id}')\n"
        "def get_user(db: Session, user_id: int):\n"
        "    return read_user(db, user_id)\n"
    )
    (source / "tests" / "test_users.py").write_text(
        "from fastapi.testclient import TestClient\n"
        "from app import app\n"
        "\n"
        "client = TestClient(app)\n"
        "\n"
        "def test_get_user():\n"
        "    client.get('/users/1')\n"
    )
    monkeypatch.setattr(
        github_service,
        "clone_repository",
        lambda owner, name, dest, settings: shutil.copytree(source, dest),
    )
    repository_id = create().json()["id"]
    component_page = client.get(
        f"{API}/{repository_id}/impact/components",
        params={"query": "get_user", "kind": "function"},
    )

    assert component_page.status_code == 200
    assert component_page.json()["total"] == 1
    component = component_page.json()["items"][0]
    assert component["source_url"].endswith("/blob/" + "a" * 40 + "/app.py#L20")

    response = client.post(
        f"{API}/{repository_id}/impact/analyze",
        json={"component_id": component["id"], "simulation": "modify"},
    )

    assert response.status_code == 200
    report = response.json()
    assert report["commit_sha"] == "a" * 40
    assert [(item["method"], item["path"]) for item in report["endpoints"]] == [
        ("GET", "/users/{user_id}")
    ]
    assert [
        (
            item["operation"],
            item["access"],
            item["model"]["name"] if item["model"] else None,
        )
        for item in report["database"]
    ] == [
        ("execute select", "read", "User"),
        ("execute", "unknown", None),
        ("get", "read", "User"),
    ]
    assert [item["component"]["name"] for item in report["tests"]] == [
        "test_get_user"
    ]
    assert all(
        item["source_url"].endswith(f"#L{item['evidence']['line']}")
        for item in report["database"]
    )
    assert any(item["type"] == "database_access" for item in report["uncertain"])
    assert any(
        "database operations" in reason
        for reason in report["score"]["incomplete_reasons"]
    )


def test_impact_api_validates_unknown_components_and_search_pagination(repo):
    del repo
    repository_id = create().json()["id"]
    component_page = client.get(
        f"{API}/{repository_id}/impact/components",
        params={"kind": "function", "offset": 0, "limit": 1},
    )
    assert component_page.status_code == 200
    assert len(component_page.json()["items"]) <= 1
    assert component_page.json()["total"] >= len(component_page.json()["items"])
    selected = client.get(
        f"{API}/{repository_id}/impact/components",
        params={"query": "run", "kind": "function"},
    ).json()["items"][0]
    analysis = client.post(
        f"{API}/{repository_id}/impact/analyze",
        json={"component_id": selected["id"], "simulation": "delete"},
    )
    assert analysis.status_code == 200
    no_test_item = next(
        item for item in analysis.json()["score"]["items"]
        if item["metric"] == "no_related_tests_found"
    )
    assert (no_test_item["known"], no_test_item["count"]) == (True, 1)

    missing = client.post(
        f"{API}/{repository_id}/impact/analyze",
        json={"component_id": "not-a-component", "simulation": "delete"},
    )
    assert missing.status_code == 404


def test_impact_api_limits_filename_matches_to_heuristic_test_candidates(
    tmp_path, monkeypatch
):
    source = tmp_path / "heuristic-impact-source"
    (source / "tests").mkdir(parents=True)
    (source / "app.py").write_text("def target():\n    pass\n")
    (source / "tests" / "test_target.py").write_text(
        "def test_unrelated_behavior():\n    pass\n"
    )
    (source / "tests" / "test_elsewhere.py").write_text(
        "def test_other_behavior():\n    pass\n"
    )
    monkeypatch.setattr(
        github_service,
        "clone_repository",
        lambda owner, name, dest, settings: shutil.copytree(source, dest),
    )
    repository_id = create().json()["id"]
    component = client.get(
        f"{API}/{repository_id}/impact/components",
        params={"query": "target", "kind": "function"},
    ).json()["items"][0]

    response = client.post(
        f"{API}/{repository_id}/impact/analyze",
        json={"component_id": component["id"], "simulation": "delete"},
    )

    assert response.status_code == 200
    report = response.json()
    assert report["tests"] == []
    assert [
        (item["path"], item["heuristic"])
        for item in report["heuristic_tests"]
    ] == [("tests/test_target.py", True)]
    no_test_item = next(
        item for item in report["score"]["items"]
        if item["metric"] == "no_related_tests_found"
    )
    assert no_test_item["known"] is False
    assert report["score"]["incomplete"] is True


def test_home_page_is_served_without_unsafe_html_insertion():
    response = client.get("/")

    assert response.status_code == 200
    assert "text/html" in response.headers["content-type"]
    assert "GitHub repository URL" in response.text
    assert "textContent" in response.text
    assert "innerHTML" not in response.text
    assert "blob/${repository.commit_sha}/" in response.text
    assert "#L${line}" in response.text
    assert 'id="show-noisy-calls" type="checkbox"' in response.text
    assert "0 calls hidden" in response.text
    assert "No matching function was found in the analyzed repository." in response.text


def test_trace_labels_unshadowed_builtin_calls():
    calls = _resolve_sources({
        "app.py": """def caller():
    len([])
    print("hello")
    unknown()
"""
    })

    assert [
        (call.callee, call.resolution, call.unresolved_reason)
        for call in calls
    ] == [
        ("len", "builtin", None),
        ("print", "builtin", None),
        ("unknown", "unresolved", "definition_not_found"),
    ]


def test_builtin_names_shadowed_or_redefined_are_not_labeled_builtin():
    calls = _resolve_sources({
        "app.py": """def parameter_shadow(len):
    len([])

def assignment_shadow():
    sum([])
    sum = lambda values: 0

def print():
    pass

def redefined_builtin():
    print()
"""
    })

    assert [
        (call.callee, call.resolution, call.unresolved_reason,
         call.target_qualified_name)
        for call in calls
    ] == [
        ("len", "unresolved", "shadowed_name", None),
        ("sum", "unresolved", "shadowed_name", None),
        ("print", "resolved", None, "print"),
    ]


def test_trace_returns_builtin_confidence_for_unshadowed_builtin(tmp_path, monkeypatch):
    source = tmp_path / "builtin-trace-source"
    source.mkdir()
    (source / "main.py").write_text(
        "def caller():\n"
        "    len([])\n"
        "    unknown()\n"
    )
    monkeypatch.setattr(
        github_service,
        "clone_repository",
        lambda owner, name, dest, settings: shutil.copytree(source, dest),
    )
    repository = create().json()

    response = client.get(
        f"{API}/{repository['id']}/trace",
        params={"path": "main.py", "symbol": "caller"},
    )

    assert response.status_code == 200
    children = response.json()["root"]["children"]
    assert [(child["qualified_name"], child["confidence"]) for child in children] == [
        ("len", "builtin"),
        ("unknown", "unresolved"),
    ]


def test_trace_shows_resolved_class_constructor_and_instance_method(tmp_path, monkeypatch):
    source = tmp_path / "class-trace-source"
    source.mkdir()
    (source / "main.py").write_text(
        "class Foo:\n"
        "    def method(self):\n"
        "        pass\n"
        "\n"
        "def caller():\n"
        "    instance = Foo()\n"
        "    instance.method()\n"
    )
    monkeypatch.setattr(
        github_service,
        "clone_repository",
        lambda owner, name, dest, settings: shutil.copytree(source, dest),
    )
    repository = create().json()

    response = client.get(
        f"{API}/{repository['id']}/trace",
        params={"path": "main.py", "symbol": "caller"},
    )

    assert response.status_code == 200
    children = response.json()["root"]["children"]
    assert [(child["qualified_name"], child["confidence"]) for child in children] == [
        ("Foo", "resolved"),
        ("Foo.method", "likely"),
    ]


def test_trace_includes_resolved_calls_unresolved_leaves_and_recursion(trace_repo):
    assert trace_repo.status_code == 201
    repository = trace_repo.json()
    response = client.get(
        f"{API}/{repository['id']}/trace",
        params={"path": "flow.py", "symbol": "root"},
    )

    assert response.status_code == 200
    result = response.json()
    assert result["truncated"] is False
    assert result["root"]["qualified_name"] == "root"
    assert result["root"]["definition_line"] == 1
    assert result["root"]["children"][0]["qualified_name"] == "child"
    assert result["root"]["children"][0]["call_line"] == 2
    assert result["root"]["children"][0]["confidence"] == "resolved"
    unresolved = result["root"]["children"][1]
    assert unresolved["qualified_name"] == "missing"
    assert unresolved["confidence"] == "unresolved"
    assert unresolved["unresolved_reason"] == "definition_not_found"
    recursion = result["root"]["children"][0]["children"][0]
    assert recursion["qualified_name"] == "root"
    assert recursion["stop_reason"] == "recursion"
    assert result["node_count"] == 5
    assert repository["commit_sha"] == "a" * 40


def test_trace_depth_limit_and_unknown_symbol(trace_repo):
    repository_id = trace_repo.json()["id"]
    response = client.get(
        f"{API}/{repository_id}/trace",
        params={"path": "flow.py", "symbol": "root", "max_depth": 1},
    )

    assert response.status_code == 200
    result = response.json()
    assert result["truncated"] is True
    assert result["root"]["children"][0]["stop_reason"] == "depth_limit"
    assert client.get(
        f"{API}/{repository_id}/trace",
        params={"path": "missing.py", "symbol": "unknown"},
    ).status_code == 404


def test_trace_caps_total_nodes_and_flags_truncation(tmp_path, monkeypatch):
    source = tmp_path / "large-trace-source"
    source.mkdir()
    calls = "\n".join("    missing()" for _ in range(1_005))
    (source / "large.py").write_text(f"def root():\n{calls}\n")
    monkeypatch.setattr(
        github_service,
        "clone_repository",
        lambda owner, name, dest, settings: shutil.copytree(source, dest),
    )
    repository = create().json()

    response = client.get(
        f"{API}/{repository['id']}/trace",
        params={"path": "large.py", "symbol": "root", "max_depth": 5},
    )

    assert response.status_code == 200
    result = response.json()
    assert result["truncated"] is True
    assert result["node_count"] == 1_000
    assert len(result["root"]["children"]) == 999
    assert result["root"]["stop_reason"] == "node_limit"


def test_trace_hard_caps_requested_depth(tmp_path, monkeypatch):
    source = tmp_path / "deep-trace-source"
    source.mkdir()
    lines = []
    for index in range(12):
        lines.extend([
            f"def f{index}():",
            f"    f{index + 1}()" if index < 11 else "    pass",
            "",
        ])
    (source / "deep.py").write_text("\n".join(lines))
    monkeypatch.setattr(
        github_service,
        "clone_repository",
        lambda owner, name, dest, settings: shutil.copytree(source, dest),
    )
    repository = create().json()

    response = client.get(
        f"{API}/{repository['id']}/trace",
        params={"path": "deep.py", "symbol": "f0", "max_depth": 1_000},
    )

    assert response.status_code == 200
    result = response.json()
    assert result["truncated"] is True
    assert result["node_count"] == 11
    node = result["root"]
    for _ in range(10):
        node = node["children"][0]
    assert node["qualified_name"] == "f10"
    assert node["stop_reason"] == "depth_limit"


def test_get_commit_sha_uses_git_and_validates_result(tmp_path, monkeypatch):
    run = Mock(return_value=Mock(stdout=f"{'b' * 40}\n"))
    monkeypatch.setattr(github_service.subprocess, "run", run)
    monkeypatch.setattr(github_service, "get_commit_sha", ORIGINAL_GET_COMMIT_SHA)

    assert github_service.get_commit_sha(tmp_path, Settings()) == "b" * 40
    command = run.call_args.args[0]
    assert command[-3:] == [str(tmp_path), "rev-parse", "HEAD"]


def test_full_flow(repo):
    response = create()
    assert response.status_code == 201
    assert response.json()["calls_truncated"] is False
    assert response.json()["analysis_time_seconds"] >= 0
    base = f"{API}/{response.json()['id']}"
    assert [f["path"] for f in client.get(f"{base}/files").json()] == [
        "main.py", "untrusted.py", "pkg/__init__.py", "pkg/a.py", "pkg/b.py"]
    repo.assert_called_once()
    symbols = {(s["qualified_name"], s["kind"]) for s in client.get(f"{base}/symbols").json()}
    assert symbols == {("A", "class"), ("A.m", "method"), ("A.m.inner", "function"), ("run", "function")}
    assert {i["module"] for i in client.get(f"{base}/imports").json()} == {"", "os", "a", "pkg.a", "pkg.b"}
    assert client.get(f"{base}/calls").json() == [
        {
            "path": "main.py", "caller": None, "callee": "module_call", "line": 3,
            "resolution": "unresolved", "target_path": None,
            "target_qualified_name": None, "target_line": None,
            "unresolved_reason": "definition_not_found",
        },
        {
            "path": "untrusted.py", "caller": None, "callee": "RuntimeError", "line": 1,
            "resolution": "builtin", "target_path": None,
            "target_qualified_name": None, "target_line": None,
            "unresolved_reason": None,
        },
    ]
    graph = client.get(f"{base}/graph").json()
    assert {(e["source"], e["target"]) for e in graph["edges"]} == {
        ("main.py", "pkg/a.py"), ("main.py", "pkg/b.py"),
        ("pkg/a.py", "pkg/b.py"), ("pkg/b.py", "pkg/a.py")}
    assert graph["circular_dependencies"] == [["pkg/a.py", "pkg/b.py"]]
    assert len(client.get(API).json()) == 1
    assert client.get(base).status_code == 200
    assert client.delete(base).status_code == 204
    assert client.get(base).status_code == 404


@pytest.mark.parametrize("url", [
    "http://github.com/a/b", "https://github.com.evil.com/a/b", "https://u@github.com/a/b",
    "https://github.com:22/a/b", "https://github.com/a/..", "https://github.com/a/b/tree/main",
    "file:///etc/passwd", "https://127.0.0.1/a/b", "https://github.com/a/b?x=1",
])
def test_invalid_url(url):
    assert client.post(API, json={"url": url}).status_code == 422


@pytest.mark.parametrize("mode,status", [("failed", 502), ("timeout", 504)])
def test_clone_failure(monkeypatch, mode, status):
    process = Mock()
    process.poll.return_value = 128 if mode == "failed" else None
    process.returncode = 128 if mode == "failed" else None
    monkeypatch.setattr(github_service.subprocess, "Popen", Mock(return_value=process))
    app.dependency_overrides[get_settings] = lambda: Settings(
        git_binary="git", clone_timeout_seconds=-1 if mode == "timeout" else 5)
    assert create().status_code == status
    assert client.get(API).json() == []
    if mode == "timeout":
        process.kill.assert_called_once()
        process.wait.assert_called_once()


def test_clone_uses_fixed_https_url_and_restricted_git_options(tmp_path, monkeypatch):
    process = Mock()
    process.poll.return_value = 0
    process.returncode = 0
    popen = Mock(return_value=process)
    monkeypatch.setattr(github_service.subprocess, "Popen", popen)
    destination = tmp_path / "repo"

    github_service.clone_repository("octo", "demo", destination, Settings())

    command = popen.call_args.args[0]
    assert "https://github.com/octo/demo.git" in command
    assert ["-c", "protocol.allow=never"] == command[1:3]
    assert ["-c", "protocol.https.allow=always"] == command[3:5]
    assert "--" in command
    assert command[-1] == str(destination)


def test_git_unavailable_is_reported(monkeypatch):
    monkeypatch.setattr(
        github_service.subprocess, "Popen", Mock(side_effect=OSError("git not found"))
    )
    assert create().status_code == 500
    assert client.get(API).json() == []


def test_file_count_limit(repo):
    app.dependency_overrides[get_settings] = lambda: Settings(max_files=1)
    assert create().status_code == 413


def test_call_extraction_and_scope():
    source = b"""@decorate(decorator_arg())
def outer(value=default(), callback=lambda: default_lambda()):
    class Inner:
        value = class_setup()

        @method_decorator()
        def method(self, arg=method_default()):
            return self.repo.get_user(wrap(inner()))

    return lambda: lambda_body()

async def async_outer():
    await self.client.fetch(build_request())

class Top:
    value = top_class_setup()

    def member(self):
        self.run()
"""

    parsed = parse_python(source, "calls.py")

    assert not parsed.has_syntax_errors
    assert parsed.calls_truncated is False
    assert [(site.call.callee, site.call.caller, site.call.line) for site in parsed.call_sites] == [
        ("decorate", None, 1),
        ("decorator_arg", None, 1),
        ("default", None, 2),
        ("default_lambda", None, 2),
        ("class_setup", "outer", 4),
        ("method_decorator", "outer", 6),
        ("method_default", "outer", 7),
        ("self.repo.get_user", "outer.Inner.method", 8),
        ("wrap", "outer.Inner.method", 8),
        ("inner", "outer.Inner.method", 8),
        ("lambda_body", "outer", 10),
        ("self.client.fetch", "async_outer", 13),
        ("build_request", "async_outer", 13),
        ("top_class_setup", None, 16),
        ("self.run", "Top.member", 19),
    ]


def test_call_text_and_count_are_bounded():
    long_callee = "a." * MAX_CALLEE_LENGTH + "method"
    source = f"def caller():\n    {long_callee}()\n    second()\n".encode()

    parsed = parse_python(source, "bounded.py", max_calls=1)

    assert len(parsed.call_sites) == 1
    assert parsed.calls_truncated is True
    assert parsed.call_sites[0].call.callee == long_callee[:MAX_CALLEE_LENGTH]
    assert len(parsed.call_sites[0].call.callee) == MAX_CALLEE_LENGTH


def test_call_limit_is_aggregated_across_repository_files(tmp_path, monkeypatch):
    (tmp_path / "a.py").write_text("first()\nsecond()\n")
    (tmp_path / "b.py").write_text("third()\nfourth()\n")
    monkeypatch.setattr(repository_service, "MAX_CALLS_PER_REPOSITORY", 3)

    _, _, _, calls, calls_truncated, _, _, _, _, _, _ = repository_service._analyze(
        tmp_path, Settings()
    )

    assert calls_truncated is True
    assert [(call.path, call.callee) for call in calls] == [
        ("a.py", "first"),
        ("a.py", "second"),
        ("b.py", "third"),
    ]


def test_retained_function_source_obeys_per_function_size_limit(tmp_path):
    (tmp_path / "large.py").write_text(
        "def oversized():\n    return '" + ("x" * 15_000) + "'\n"
    )

    *_, function_sources, _, _, _ = repository_service._analyze(tmp_path, Settings())

    assert len(function_sources[("large.py", 1)]) == (
        repository_service.MAX_FUNCTION_SOURCE_CHARS
    )


def test_ai_insights_use_fake_model_and_filter_unprovided_citations(repo, monkeypatch):
    captured = {}

    class FakeModel:
        def __init__(self, **options):
            captured["options"] = options

        def invoke(self, prompt):
            captured["prompt"] = "\n".join(message.content for message in prompt)
            return SimpleNamespace(content=json.dumps({
                "answer": "The package has a dependency cycle [pkg/a.py:1].",
                "citations": [
                    {"path": "pkg/a.py", "line": 1},
                    {"path": "not-sent.py", "line": 999},
                ],
            }))

    monkeypatch.setattr(llm_service, "ChatGoogleGenerativeAI", FakeModel)
    app.dependency_overrides[get_settings] = lambda: Settings(
        google_api_key="test-key-that-must-not-leak"
    )
    repository_id = create().json()["id"]

    response = client.post(f"{API}/{repository_id}/insights")

    assert response.status_code == 200
    result = response.json()
    assert result["citations"] == [{"path": "pkg/a.py", "line": 1}]
    assert "not-sent.py:999" not in result["answer"]
    assert "pkg/a.py" in captured["prompt"]
    assert "circular_dependencies" not in captured["prompt"]
    assert "cycle_group_count" in captured["prompt"]
    assert captured["options"]["timeout"] == llm_service.MODEL_TIMEOUT_SECONDS
    assert captured["options"]["max_retries"] == 0
    assert "test-key-that-must-not-leak" not in response.text


def test_ai_question_includes_matched_function_and_direct_callers_and_callees(
    tmp_path, monkeypatch
):
    source = tmp_path / "question-source"
    source.mkdir()
    (source / "flow.py").write_text(
        "def root():\n"
        "    leaf()\n"
        "\n"
        "def leaf():\n"
        "    return 1\n"
        "\n"
        "def outer():\n"
        "    root()\n"
    )
    monkeypatch.setattr(
        github_service,
        "clone_repository",
        lambda owner, name, dest, settings: shutil.copytree(source, dest),
    )
    captured = {}

    class FakeModel:
        def __init__(self, **options):
            pass

        def invoke(self, prompt):
            captured["prompt"] = "\n".join(message.content for message in prompt)
            return SimpleNamespace(content=json.dumps({
                "answer": "root calls leaf [flow.py:2].",
                "citations": [
                    {"path": "flow.py", "line": 2},
                    {"path": "flow.py", "line": 999},
                ],
            }))

    monkeypatch.setattr(llm_service, "ChatGoogleGenerativeAI", FakeModel)
    app.dependency_overrides[get_settings] = lambda: Settings(
        google_api_key="fake-key"
    )
    repository_id = create().json()["id"]

    response = client.post(
        f"{API}/{repository_id}/questions",
        json={"question": "Explain root"},
    )

    assert response.status_code == 200
    prompt = captured["prompt"]
    assert '"name":"root"' in prompt
    assert '"name":"leaf"' in prompt
    assert '"name":"outer"' in prompt
    assert response.json()["citations"] == [{"path": "flow.py", "line": 2}]
    assert "flow.py:999" not in response.json()["answer"]


def test_ai_endpoints_report_missing_key(repo):
    app.dependency_overrides[get_settings] = lambda: Settings(google_api_key="")
    repository_id = create().json()["id"]

    response = client.post(f"{API}/{repository_id}/insights")

    assert response.status_code == 503
    assert "GOOGLE_API_KEY" in response.json()["detail"]


def test_ai_rate_limit_error_is_reported_without_provider_details(repo, monkeypatch):
    class RateLimitError(Exception):
        status_code = 429

    class FakeModel:
        def __init__(self, **options):
            pass

        def invoke(self, prompt):
            raise RateLimitError("provider response included private data")

    monkeypatch.setattr(llm_service, "ChatGoogleGenerativeAI", FakeModel)
    app.dependency_overrides[get_settings] = lambda: Settings(
        google_api_key="fake-key"
    )
    repository_id = create().json()["id"]

    response = client.post(f"{API}/{repository_id}/insights")

    assert response.status_code == 429
    assert response.json()["detail"] == (
        "AI provider rate limit reached. Please wait and try again."
    )
    assert "private data" not in response.text


def test_ingest_reports_call_truncation_without_changing_calls_response(
    repo, monkeypatch
):
    monkeypatch.setattr(repository_service, "MAX_CALLS_PER_REPOSITORY", 1)

    response = create()

    assert response.status_code == 201
    assert response.json()["calls_truncated"] is True
    base = f"{API}/{response.json()['id']}"
    calls = client.get(f"{base}/calls")
    assert calls.status_code == 200
    assert calls.json() == [
        {
            "path": "main.py", "caller": None, "callee": "module_call", "line": 3,
            "resolution": "unresolved", "target_path": None,
            "target_qualified_name": None, "target_line": None,
            "unresolved_reason": "definition_not_found",
        }
    ]
    assert client.get(base).json()["calls_truncated"] is True


def test_calls_endpoint_includes_resolved_target(tmp_path, monkeypatch):
    source = tmp_path / "source"
    source.mkdir()
    (source / "lib.py").write_text("def target():\n    pass\n")
    (source / "app.py").write_text("from lib import target as renamed\nrenamed()\n")
    monkeypatch.setattr(
        github_service,
        "clone_repository",
        lambda owner, name, dest, settings: shutil.copytree(source, dest),
    )

    response = create()
    base = f"{API}/{response.json()['id']}"

    assert response.status_code == 201
    assert client.get(f"{base}/calls").json() == [
        {
            "path": "app.py", "caller": None, "callee": "renamed", "line": 2,
            "resolution": "resolved", "target_path": "lib.py",
            "target_qualified_name": "target", "target_line": 1,
            "unresolved_reason": None,
        }
    ]


def test_fastapi_architecture_resolves_router_prefixes_and_dynamic_paths(
    tmp_path, monkeypatch
):
    source = tmp_path / "fastapi-source"
    (source / "api").mkdir(parents=True)
    (source / "main.py").write_text(
        "from fastapi import FastAPI\n"
        "from api.v1 import router\n"
        "app = FastAPI()\n"
        "app.include_router(router, prefix='/api')\n"
    )
    (source / "api" / "v1.py").write_text(
        "from fastapi import APIRouter\n"
        "from pydantic import BaseModel\n"
        "router = APIRouter(prefix='/v1')\n"
        "class Item(BaseModel):\n"
        "    name: str\n"
        "@router.get('/items/{item_id}', response_model=Item)\n"
        "def get_item(item_id: int):\n"
        "    pass\n"
        "path_value = get_path()\n"
        "@router.post(path_value)\n"
        "def create_item(payload: Item):\n"
        "    pass\n"
        "@router.api_route('/dynamic-method', methods=route_methods)\n"
        "def dynamic_method():\n"
        "    pass\n"
    )
    monkeypatch.setattr(
        github_service,
        "clone_repository",
        lambda owner, name, dest, settings: shutil.copytree(source, dest),
    )

    created = create()
    base = f"{API}/{created.json()['id']}/architecture"
    summary_response = client.get(f"{base}/summary")
    endpoints_response = client.get(f"{base}/endpoints")

    assert summary_response.status_code == 200
    assert summary_response.json()["frameworks"] == ["FastAPI"]
    endpoints = endpoints_response.json()
    assert endpoints["total"] == 3
    get_endpoint = next(item for item in endpoints["items"] if item["method"] == "GET")
    post_endpoint = next(item for item in endpoints["items"] if item["method"] == "POST")
    assert get_endpoint["path"] == "/api/v1/items/{item_id}"
    assert get_endpoint["handler"] == "get_item"
    assert get_endpoint["response_model"] == "Item"
    assert get_endpoint["location"] == {"path": "api/v1.py", "line": 7}
    assert post_endpoint["path"] == "unresolved"
    assert post_endpoint["request_model"] == "Item"
    assert post_endpoint["auth"] == "unknown"

    filtered = client.get(f"{base}/endpoints", params={"method": "get", "text": "item_id"})
    assert filtered.status_code == 200
    assert filtered.json()["total"] == 1
    assert filtered.json()["items"][0]["id"] == get_endpoint["id"]
    unresolved_filter = client.get(
        f"{base}/endpoints", params={"method": "unresolved"}
    )
    assert unresolved_filter.json()["total"] == 1
    assert unresolved_filter.json()["items"][0]["method"] == "unresolved"
    detail = client.get(f"{base}/endpoints/{get_endpoint['id']}")
    assert detail.status_code == 200
    assert detail.json()["endpoint"]["id"] == get_endpoint["id"]


def test_fastapi_architecture_ignores_lookalike_decorators_and_reassigned_apps(
    tmp_path, monkeypatch
):
    source = tmp_path / "lookalike-source"
    source.mkdir()
    (source / "app.py").write_text(
        "from fastapi import FastAPI\n"
        "app = FastAPI()\n"
        "app = replacement\n"
        "fake = object()\n"
        "@fake.get('/not-an-endpoint')\n"
        "def not_an_endpoint():\n"
        "    pass\n"
        "@app.get('/also-not-an-endpoint')\n"
        "def reassigned_app():\n"
        "    pass\n"
    )
    monkeypatch.setattr(
        github_service,
        "clone_repository",
        lambda owner, name, dest, settings: shutil.copytree(source, dest),
    )

    created = create()
    base = f"{API}/{created.json()['id']}/architecture"

    assert client.get(f"{base}/summary").json()["frameworks"] == ["FastAPI"]
    assert client.get(f"{base}/endpoints").json()["items"] == []


def test_fastapi_architecture_supports_api_route_and_add_api_route(
    tmp_path, monkeypatch
):
    source = tmp_path / "fastapi-route-source"
    source.mkdir()
    (source / "app.py").write_text(
        "from fastapi import FastAPI\n"
        "app = FastAPI()\n"
        "@app.api_route('/items', methods=['GET', 'PUT'])\n"
        "def items():\n"
        "    pass\n"
        "def health():\n"
        "    pass\n"
        "app.add_api_route('/health', endpoint=health, methods=['GET'])\n"
    )
    monkeypatch.setattr(
        github_service,
        "clone_repository",
        lambda owner, name, dest, settings: shutil.copytree(source, dest),
    )

    created = create()
    base = f"{API}/{created.json()['id']}/architecture"
    endpoints = client.get(f"{base}/endpoints").json()["items"]

    assert {(item["method"], item["path"]) for item in endpoints} == {
        ("GET", "/items"),
        ("PUT", "/items"),
        ("GET", "/health"),
    }
    assert next(item for item in endpoints if item["path"] == "/health")["handler"] == "health"


def test_unsupported_architecture_reports_framework_warning(tmp_path, monkeypatch):
    source = tmp_path / "unsupported-source"
    source.mkdir()
    (source / "app.py").write_text("def handler():\n    pass\n")
    monkeypatch.setattr(
        github_service,
        "clone_repository",
        lambda owner, name, dest, settings: shutil.copytree(source, dest),
    )

    created = create()
    base = f"{API}/{created.json()['id']}/architecture"

    assert client.get(f"{base}/summary").json()["frameworks"] == []
    assert client.get(f"{base}/summary").json()["warnings"]
    assert client.get(f"{base}/endpoints").json()["total"] == 0


def _resolve_sources(sources):
    parsed = [
        parse_python(source.encode(), path)
        for path, source in sources.items()
    ]
    return resolve_calls(parsed)


def test_resolves_same_file_and_enclosing_definitions():
    calls = _resolve_sources({
        "app.py": """def target():
    pass

def outer():
    def helper():
        pass
    helper()
    def inner():
        helper()
        target()
    inner()
"""
    })

    assert [(call.callee, call.resolution, call.target_qualified_name, call.target_line)
            for call in calls] == [
        ("helper", "resolved", "outer.helper", 5),
        ("helper", "resolved", "outer.helper", 5),
        ("target", "resolved", "target", 1),
        ("inner", "resolved", "outer.inner", 8),
    ]
    assert all(call.target_path == "app.py" for call in calls)


def test_resolves_from_import_and_alias_and_imported_module_alias():
    calls = _resolve_sources({
        "lib.py": "def target():\n    pass\n",
        "app.py": (
            "from lib import target as renamed\n"
            "import lib as module\n"
            "import lib\n"
            "renamed()\n"
            "module.target()\n"
            "lib.target()\n"
        ),
    })

    assert [(call.callee, call.resolution, call.target_path,
             call.target_qualified_name, call.target_line) for call in calls] == [
        ("renamed", "resolved", "lib.py", "target", 1),
        ("module.target", "resolved", "lib.py", "target", 1),
        ("lib.target", "resolved", "lib.py", "target", 1),
    ]


def test_self_method_resolution_is_likely_and_missing_methods_are_unresolved():
    calls = _resolve_sources({
        "service.py": """class Service:
    def target(self):
        pass
    def run(self):
        self.target()
        self.missing()

        class Child(Service):
            def target(self):
                pass
        """
    })

    assert [(call.callee, call.resolution, call.target_qualified_name,
             call.unresolved_reason) for call in calls] == [
        ("self.target", "likely", "Service.target", None),
        ("self.missing", "unresolved", None, "method_not_found"),
    ]


def test_shadowed_and_unimported_calls_remain_unresolved():
    calls = _resolve_sources({
        "definitions.py": "def target():\n    pass\n",
        "app.py": """def parameter_shadow(target):
    target()

def assignment_shadow():
    target()
    target = 1

def external():
    target()
    obj.method()
    get_service().method()
"""
    })

    assert [(call.callee, call.resolution, call.unresolved_reason) for call in calls] == [
        ("target", "unresolved", "shadowed_name"),
        ("target", "unresolved", "shadowed_name"),
        ("target", "unresolved", "definition_not_found"),
        ("obj.method", "unresolved", "unimported_attribute"),
        ("get_service().method", "unresolved", "unsupported_expression"),
        ("get_service", "unresolved", "definition_not_found"),
    ]
    assert all(call.target_path is None for call in calls)


def test_module_import_alias_shadowing_and_unknown_imports_are_unresolved():
    calls = _resolve_sources({
        "lib.py": "def target():\n    pass\n",
        "app.py": """import lib as module
def shadow():
    module = 1
    module.target()
module.missing()
from absent import target as missing
missing()
"""
    })

    assert [(call.callee, call.resolution, call.unresolved_reason) for call in calls] == [
        ("module.target", "unresolved", "shadowed_name"),
        ("module.missing", "unresolved", "module_member_not_found"),
        ("missing", "unresolved", "import_module_not_found"),
    ]


def test_later_function_bindings_shadow_names_for_entire_function():
    calls = _resolve_sources({
        "app.py": """def target():
    pass

def caller():
    target()
    target = 1
"""
    })

    assert len(calls) == 1
    assert calls[0].callee == "target"
    assert calls[0].resolution == "unresolved"
    assert calls[0].target_path is None


def test_for_with_except_and_comprehension_targets_shadow_names():
    calls = _resolve_sources({
        "app.py": """def target():
    pass

def for_case(items):
    for target in items:
        target()

def with_case(resource):
    with resource as target:
        target()

def except_case():
    try:
        pass
    except Exception as target:
        target()

def comprehension_case(items):
    [target() for target in items]
"""
    })

    target_calls = [call for call in calls if call.callee == "target"]
    assert len(target_calls) == 4
    assert all(call.resolution == "unresolved" for call in target_calls)
    assert all(call.target_path is None for call in target_calls)


def test_imported_name_redefined_or_reassigned_is_unresolved():
    calls = _resolve_sources({
        "lib.py": "def target():\n    pass\n",
        "app.py": """from lib import target
def target():
    pass
target()

from lib import target as reassigned
reassigned = 1
reassigned()

from lib import target as redefined
def redefined():
    pass
redefined()
"""
    })

    target_calls = [
        call for call in calls if call.callee in {"target", "reassigned", "redefined"}
    ]
    assert [call.callee for call in target_calls] == [
        "target", "reassigned", "redefined"
    ]
    assert all(call.resolution == "unresolved" for call in target_calls)
    assert all(call.target_path is None for call in target_calls)


def test_conditional_duplicate_definitions_are_unresolved():
    calls = _resolve_sources({
        "app.py": """if condition:
    def target():
        pass
else:
    def target():
        pass

target()
"""
    })

    assert len(calls) == 1
    assert calls[0].callee == "target"
    assert calls[0].resolution == "unresolved"
    assert calls[0].target_path is None


def test_self_method_is_unresolved_for_staticmethod_or_reassigned_self():
    calls = _resolve_sources({
        "app.py": """class Example:
    def target(self):
        pass

    @staticmethod
    def static(self):
        self.target()

    def reassigned(self):
        self = object()
        self.target()
"""
    })

    assert [call.callee for call in calls] == ["self.target", "object", "self.target"]
    target_calls = [call for call in calls if call.callee == "self.target"]
    assert len(target_calls) == 2
    assert all(call.resolution == "unresolved" for call in target_calls)
    assert all(call.target_path is None for call in target_calls)


def test_local_instance_method_calls_resolve_likely_from_constructor():
    calls = _resolve_sources({
        "app.py": """class Foo:
    def method(self):
        pass

def caller():
    instance = Foo()
    instance.method()
"""
    })

    method_call = next(call for call in calls if call.callee == "instance.method")
    assert (
        method_call.resolution,
        method_call.target_path,
        method_call.target_qualified_name,
        method_call.target_line,
    ) == ("likely", "app.py", "Foo.method", 2)


def test_local_instance_constructor_class_can_be_imported():
    calls = _resolve_sources({
        "lib.py": """class Foo:
    def method(self):
        pass
""",
        "app.py": """from lib import Foo as ImportedFoo

def caller():
    instance = ImportedFoo()
    instance.method()
""",
    })

    method_call = next(call for call in calls if call.callee == "instance.method")
    assert method_call.resolution == "likely"
    assert method_call.target_path == "lib.py"
    assert method_call.target_qualified_name == "Foo.method"


def test_local_instance_constructor_class_can_be_in_relative_imported_module():
    calls = _resolve_sources({
        "pkg/__init__.py": "",
        "pkg/thing.py": """class Foo:
    def method(self):
        pass
""",
        "pkg/api.py": """from . import thing as imported_module

def caller():
    instance = imported_module.Foo()
    instance.method()
""",
    })

    method_call = next(call for call in calls if call.callee == "instance.method")
    assert method_call.resolution == "likely"
    assert method_call.target_path == "pkg/thing.py"
    assert method_call.target_qualified_name == "Foo.method"


def test_with_local_instance_requires_self_returning_enter():
    calls = _resolve_sources({
        "app.py": """class Foo:
    def method(self):
        pass
    def __enter__(self):
        return self

class Other:
    def method(self):
        pass
    def __enter__(self):
        return object()

def caller():
    with Foo() as instance:
        instance.method()
    with Other() as other:
        other.method()
"""
    })

    method_calls = [
        call for call in calls if call.callee in {"instance.method", "other.method"}
    ]
    assert [(call.callee, call.resolution, call.target_qualified_name,
             call.unresolved_reason) for call in method_calls] == [
        ("instance.method", "likely", "Foo.method", None),
        ("other.method", "unresolved", None, "context_manager_does_not_return_self"),
    ]


def test_local_instance_calls_stay_unresolved_when_reassigned_or_branch_assigned():
    calls = _resolve_sources({
        "app.py": """class Foo:
    def method(self):
        pass

def caller(flag):
    reassigned = Foo()
    reassigned = Foo()
    reassigned.method()
    if flag:
        branch_assigned = Foo()
    branch_assigned.method()
"""
    })

    method_calls = [
        call for call in calls
        if call.callee in {"reassigned.method", "branch_assigned.method"}
    ]
    assert [(call.callee, call.resolution, call.target_path)
            for call in method_calls] == [
        ("reassigned.method", "unresolved", None),
        ("branch_assigned.method", "unresolved", None),
    ]


def test_local_instance_resolution_respects_lambda_and_comprehension_shadowing():
    calls = _resolve_sources({
        "app.py": """class Foo:
    def method(self):
        pass

def caller(items):
    instance = Foo()
    lambda_call = lambda instance: instance.method()
    [instance.method() for instance in items]
"""
    })

    method_calls = [call for call in calls if call.callee == "instance.method"]
    assert len(method_calls) == 2
    assert all(call.resolution == "unresolved" for call in method_calls)


def test_local_instance_method_must_exist_on_resolved_class():
    calls = _resolve_sources({
        "app.py": """class Foo:
    def method(self):
        pass

def caller():
    instance = Foo()
    instance.missing()
"""
    })

    method_call = next(call for call in calls if call.callee == "instance.missing")
    assert method_call.resolution == "unresolved"
    assert method_call.unresolved_reason == "method_not_found"
    assert method_call.target_path is None


def test_method_does_not_resolve_bare_name_to_same_class_method():
    calls = _resolve_sources({
        "app.py": """class Example:
    def target(self):
        pass

    def caller(self):
        target()
"""
    })

    assert len(calls) == 1
    assert calls[0].callee == "target"
    assert calls[0].resolution == "unresolved"
    assert calls[0].target_path is None


def test_missing_repository():
    base = f"{API}/00000000-0000-0000-0000-000000000000"
    for suffix in ("", "/files", "/symbols", "/imports", "/calls", "/graph"):
        assert client.get(base + suffix).status_code == 404
    assert client.delete(base).status_code == 404
