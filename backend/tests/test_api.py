import shutil
from unittest.mock import Mock

import pytest
from fastapi.testclient import TestClient

from app.config import Settings, get_settings
from app.database.registry import registry
from app.main import app
from app.services import repository_service
from app.services import github_service
from app.services.parser_service import MAX_CALLEE_LENGTH, parse_python

API = "/api/v1/repositories"
URL = "https://github.com/octo/demo"
client = TestClient(app)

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
def clean():
    registry.clear()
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


def create():
    return client.post(API, json={"url": URL})


def test_health():
    assert client.get("/api/v1/health").json() == {"status": "ok"}


def test_full_flow(repo):
    response = create()
    assert response.status_code == 201
    assert response.json()["calls_truncated"] is False
    base = f"{API}/{response.json()['id']}"
    assert [f["path"] for f in client.get(f"{base}/files").json()] == [
        "main.py", "untrusted.py", "pkg/__init__.py", "pkg/a.py", "pkg/b.py"]
    repo.assert_called_once()
    symbols = {(s["qualified_name"], s["kind"]) for s in client.get(f"{base}/symbols").json()}
    assert symbols == {("A", "class"), ("A.m", "method"), ("A.m.inner", "function"), ("run", "function")}
    assert {i["module"] for i in client.get(f"{base}/imports").json()} == {"", "os", "a", "pkg.a", "pkg.b"}
    assert client.get(f"{base}/calls").json() == [
        {"path": "main.py", "caller": None, "callee": "module_call", "line": 3},
        {"path": "untrusted.py", "caller": None, "callee": "RuntimeError", "line": 1},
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

    _, _, calls, calls_truncated, syntax_errors = parse_python(source, "calls.py")

    assert not syntax_errors
    assert calls_truncated is False
    assert [(call.callee, call.caller, call.line) for call in calls] == [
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

    _, _, calls, calls_truncated, _ = parse_python(source, "bounded.py", max_calls=1)

    assert len(calls) == 1
    assert calls_truncated is True
    assert calls[0].callee == long_callee[:MAX_CALLEE_LENGTH]
    assert len(calls[0].callee) == MAX_CALLEE_LENGTH


def test_call_limit_is_aggregated_across_repository_files(tmp_path, monkeypatch):
    (tmp_path / "a.py").write_text("first()\nsecond()\n")
    (tmp_path / "b.py").write_text("third()\nfourth()\n")
    monkeypatch.setattr(repository_service, "MAX_CALLS_PER_REPOSITORY", 3)

    _, _, _, calls, calls_truncated, _, _ = repository_service._analyze(
        tmp_path, Settings()
    )

    assert calls_truncated is True
    assert [(call.path, call.callee) for call in calls] == [
        ("a.py", "first"),
        ("a.py", "second"),
        ("b.py", "third"),
    ]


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
        {"path": "main.py", "caller": None, "callee": "module_call", "line": 3}
    ]
    assert client.get(base).json()["calls_truncated"] is True


def test_missing_repository():
    base = f"{API}/00000000-0000-0000-0000-000000000000"
    for suffix in ("", "/files", "/symbols", "/imports", "/calls", "/graph"):
        assert client.get(base + suffix).status_code == 404
    assert client.delete(base).status_code == 404
