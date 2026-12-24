import logging
import os
import tempfile
import time
import uuid
from datetime import datetime, timezone
from pathlib import Path
from threading import BoundedSemaphore

from app.config import Settings, get_settings
from app.database.registry import registry
from app.errors import AppError
from app.models.repository import FunctionCodeMetrics, RepositoryRecord
from app.schemas.repository import (
    ImportStatement,
    RepositoryMetadata,
    SourceFile,
    Symbol,
)
from app.services import github_service
from app.services.call_resolution import resolve_calls
from app.services.code_health_service import (
    MAX_FUNCTION_CODE_METRICS_PER_REPOSITORY,
    MAX_HEALTH_HASH_NODES_PER_REPOSITORY,
)
from app.services.graph_service import build_graph
from app.services.parser_service import MAX_CALLS_PER_REPOSITORY, ParsedPython, parse_python

logger = logging.getLogger(__name__)

MAX_FUNCTION_SOURCE_CHARS = 12_000
MAX_REPOSITORY_FUNCTION_SOURCE_CHARS = 500_000
MAX_IMPORT_SOURCE_CHARS = 1_000
MAX_REPOSITORY_IMPORT_SOURCE_CHARS = 100_000

EXCLUDED_DIRS = {
    ".git", "node_modules", ".venv", "venv", "env", "__pycache__", "build", "dist",
    "site-packages", ".tox", ".mypy_cache", ".pytest_cache",
}
_slots = BoundedSemaphore(get_settings().max_concurrent_analyses)


def _is_binary(path: Path) -> bool:
    with path.open("rb") as handle:
        return b"\0" in handle.read(8192)


def _raise(error: OSError) -> None:
    raise error


def _analyze(root: Path, settings: Settings):
    deadline = time.monotonic() + settings.analysis_timeout_seconds
    files: list[SourceFile] = []
    symbols: list[Symbol] = []
    imports: list[ImportStatement] = []
    parsed_files: list[ParsedPython] = []
    function_sources: dict[tuple[str, int], str] = {}
    retained_source_chars = 0
    function_code_metrics: list[FunctionCodeMetrics] = []
    function_code_metrics_truncated = False
    health_hash_nodes = 0
    import_sources: dict[tuple[str, int], str] = {}
    retained_import_chars = 0
    call_count = 0
    calls_truncated = False
    directories: list[str] = []
    total = 0

    for current, dirs, names in os.walk(root, followlinks=False, onerror=_raise):
        here = Path(current)
        dirs[:] = sorted(
            d for d in dirs if d not in EXCLUDED_DIRS and not (here / d).is_symlink()
        )
        directories.extend((here / d).relative_to(root).as_posix() for d in dirs)
        for name in sorted(names):
            if time.monotonic() > deadline:
                raise AppError("Analysis timed out", 504)
            path = here / name
            if path.is_symlink() or not path.is_file() or _is_binary(path):
                continue
            total += 1
            if total > settings.max_files or len(directories) > settings.max_files:
                raise AppError("Repository exceeds the file count limit", 413)
            if path.suffix != ".py":
                continue
            relative = path.relative_to(root).as_posix()
            entry = SourceFile(path=relative, size_bytes=path.stat().st_size)
            files.append(entry)
            if entry.size_bytes > settings.max_file_bytes:
                entry.parsed, entry.skip_reason = False, "file too large"
                continue
            try:
                source_bytes = path.read_bytes()
                parsed = parse_python(
                    source_bytes, relative,
                    max_calls=MAX_CALLS_PER_REPOSITORY - call_count,
                    max_function_metrics=(
                        MAX_FUNCTION_CODE_METRICS_PER_REPOSITORY
                        - len(function_code_metrics)
                    ),
                    max_health_hash_nodes=(
                        MAX_HEALTH_HASH_NODES_PER_REPOSITORY - health_hash_nodes
                    ),
                )
            except (OSError, ValueError) as exc:
                logger.warning("Could not parse %s", relative, exc_info=True)
                entry.parsed, entry.skip_reason = False, type(exc).__name__
                continue
            symbols.extend(parsed.symbols)
            imports.extend(parsed.imports)
            parsed_files.append(parsed)
            function_code_metrics.extend(parsed.function_code_metrics)
            function_code_metrics_truncated |= (
                parsed.function_code_metrics_truncated
            )
            health_hash_nodes += parsed.health_hash_nodes
            source_lines = source_bytes.decode("utf-8", errors="replace").splitlines()
            for statement in parsed.imports:
                source = "\n".join(
                    source_lines[statement.start_line - 1:statement.end_line]
                )[:MAX_IMPORT_SOURCE_CHARS]
                if (
                    source
                    and retained_import_chars + len(source)
                    <= MAX_REPOSITORY_IMPORT_SOURCE_CHARS
                ):
                    import_sources[(relative, statement.start_line)] = source
                    retained_import_chars += len(source)
            for symbol in parsed.symbols:
                if symbol.kind not in {"function", "method"}:
                    continue
                source = "\n".join(
                    source_lines[symbol.start_line - 1:symbol.end_line]
                )[:MAX_FUNCTION_SOURCE_CHARS]
                if (
                    source
                    and retained_source_chars + len(source)
                    <= MAX_REPOSITORY_FUNCTION_SOURCE_CHARS
                ):
                    function_sources[(relative, symbol.start_line)] = source
                    retained_source_chars += len(source)
            call_count += len(parsed.call_sites)
            calls_truncated = calls_truncated or parsed.calls_truncated
    calls = resolve_calls(parsed_files)
    return (
        files, symbols, imports, calls, calls_truncated, directories, total,
        function_sources, import_sources, function_code_metrics,
        function_code_metrics_truncated,
    )


def ingest(url: str, settings: Settings) -> RepositoryMetadata:
    analysis_started = time.monotonic()
    owner, name = github_service.parse_github_url(url)
    if len(registry.all()) >= settings.max_repositories:
        raise AppError("Repository limit reached; delete one first", 409)
    if not _slots.acquire(blocking=False):
        raise AppError("Server is busy; try again shortly", 429)
    try:
        # The clone is deleted as soon as this block exits, on success or failure.
        with tempfile.TemporaryDirectory(prefix="repolens-") as workspace:
            root = Path(workspace) / "repo"
            github_service.clone_repository(owner, name, root, settings)
            commit_sha = github_service.get_commit_sha(root, settings)
            (
                files, symbols, imports, calls, calls_truncated, directories, total,
                function_sources, import_sources, function_code_metrics,
                function_code_metrics_truncated,
            ) = _analyze(root, settings)
        graph = build_graph([f.path for f in files], imports)
        metadata = RepositoryMetadata(
            id=str(uuid.uuid4()), url=f"https://github.com/{owner}/{name}", owner=owner,
            commit_sha=commit_sha,
            name=name, created_at=datetime.now(timezone.utc),
            analysis_time_seconds=round(time.monotonic() - analysis_started, 2),
            calls_truncated=calls_truncated, total_files=total,
            python_files=len(files), directories=directories,
            symbol_count=len(symbols), import_count=len(imports),
        )
        registry.add(
            RepositoryRecord(
                metadata, files, symbols, imports, calls, graph, function_sources,
                import_sources, function_code_metrics, function_code_metrics_truncated,
            ),
            settings.max_repositories,
        )
        logger.info("Analyzed %s/%s: %d Python files", owner, name, len(files))
        return metadata
    finally:
        _slots.release()
