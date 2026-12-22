import shutil
from unittest.mock import Mock

import pytest
from fastapi.testclient import TestClient

from app.config import Settings, get_settings
from app.database.registry import registry
from app.main import app
from app.services import github_service

API = "/api/v1/repositories"
URL = "https://github.com/octo/demo"
client = TestClient(app)

FIXTURE = {
    "pkg/__init__.py": "",
    "pkg/a.py": "from . import b\nimport os\n\nclass A:\n    @property\n    def m(self):\n        def inner():\n            pass\n",
    "pkg/b.py": "from .a import A\n\nasync def run():\n    pass\n",
    "main.py": "import pkg.a as alias\nfrom pkg.b import (run as r,)\n",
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
    base = f"{API}/{response.json()['id']}"
    assert [f["path"] for f in client.get(f"{base}/files").json()] == [
        "main.py", "untrusted.py", "pkg/__init__.py", "pkg/a.py", "pkg/b.py"]
    repo.assert_called_once()
    symbols = {(s["qualified_name"], s["kind"]) for s in client.get(f"{base}/symbols").json()}
    assert symbols == {("A", "class"), ("A.m", "method"), ("A.m.inner", "function"), ("run", "function")}
    assert {i["module"] for i in client.get(f"{base}/imports").json()} == {"", "os", "a", "pkg.a", "pkg.b"}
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


def test_missing_repository():
    base = f"{API}/00000000-0000-0000-0000-000000000000"
    for suffix in ("", "/files", "/symbols", "/imports", "/graph"):
        assert client.get(base + suffix).status_code == 404
    assert client.delete(base).status_code == 404
