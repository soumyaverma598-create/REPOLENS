import logging
import os
import re
import signal
import subprocess
import tempfile
import time
from pathlib import Path

from app.config import Settings
from app.errors import AppError

logger = logging.getLogger(__name__)

_URL = re.compile(
    r"https://github\.com/([A-Za-z0-9][A-Za-z0-9-]{0,38})/([A-Za-z0-9._-]{1,100}?)(?:\.git)?/?"
)


def parse_github_url(url: str) -> tuple[str, str]:
    """Allow only https://github.com/<owner>/<repo>. The clone URL is rebuilt from the parts."""
    match = _URL.fullmatch(url)
    if not match or match.group(2) in {".", ".."}:
        raise AppError("URL must look like https://github.com/<owner>/<repo>", 422)
    return match.group(1), match.group(2)


def _directory_size(path: Path) -> int:
    total = 0
    for root, _, files in os.walk(path):
        for name in files:
            try:
                total += os.lstat(os.path.join(root, name)).st_size
            except FileNotFoundError:  # git renames temp files while cloning
                continue
    return total


def clone_repository(owner: str, name: str, destination: Path, settings: Settings) -> None:
    command = [
        settings.git_binary,
        "-c", "protocol.allow=never",
        "-c", "protocol.https.allow=always",
        "-c", "http.followRedirects=false",
        "-c", "core.symlinks=false",
        "-c", "core.hooksPath=/dev/null",
        "clone", "--depth=1", "--single-branch", "--no-tags", "--quiet",
        "--", f"https://github.com/{owner}/{name}.git", str(destination),
    ]
    env = {**os.environ, "GIT_TERMINAL_PROMPT": "0", "GIT_LFS_SKIP_SMUDGE": "1",
           "GIT_CONFIG_GLOBAL": os.devnull}
    if os.name == "posix":  # Git for Windows needs its system config for TLS certificates
        env["GIT_CONFIG_NOSYSTEM"] = "1"
    deadline = time.monotonic() + settings.clone_timeout_seconds
    with tempfile.TemporaryFile() as stderr:
        try:
            process = subprocess.Popen(
                command, env=env, stdout=subprocess.DEVNULL, stderr=stderr,
                start_new_session=os.name == "posix",
            )
        except OSError as exc:
            logger.exception("Could not start git")
            raise AppError("Git is not available on the server", 500) from exc
        try:
            while process.poll() is None:
                if time.monotonic() > deadline:
                    raise AppError("Cloning timed out", 504)
                if _directory_size(destination) > settings.max_repo_bytes:
                    raise AppError("Repository exceeds the size limit", 413)
                time.sleep(0.2)
        finally:
            if process.poll() is None:
                # Kill the whole group so git's helper processes also stop.
                if os.name == "posix":
                    os.killpg(process.pid, signal.SIGKILL)
                else:
                    process.kill()
                process.wait()
        if process.returncode != 0:
            stderr.seek(0)
            logger.warning("Clone failed: %s", stderr.read(2000).decode(errors="replace"))
            raise AppError("Clone failed. Check that the repository exists and is public", 502)
    if _directory_size(destination) > settings.max_repo_bytes:
        raise AppError("Repository exceeds the size limit", 413)


def get_commit_sha(repository: Path, settings: Settings) -> str:
    command = [settings.git_binary, "-C", str(repository), "rev-parse", "HEAD"]
    env = {
        **os.environ,
        "GIT_TERMINAL_PROMPT": "0",
        "GIT_CONFIG_GLOBAL": os.devnull,
    }
    if os.name == "posix":
        env["GIT_CONFIG_NOSYSTEM"] = "1"
    try:
        result = subprocess.run(
            command,
            env=env,
            check=True,
            capture_output=True,
            text=True,
            timeout=settings.clone_timeout_seconds,
        )
    except subprocess.TimeoutExpired as exc:
        raise AppError("Reading the cloned commit timed out", 504) from exc
    except (OSError, subprocess.CalledProcessError) as exc:
        logger.exception("Could not read cloned commit SHA")
        raise AppError("Could not determine the cloned commit", 502) from exc
    commit_sha = result.stdout.strip()
    if not re.fullmatch(r"(?:[0-9a-f]{40}|[0-9a-f]{64})", commit_sha):
        raise AppError("Git returned an invalid commit SHA", 502)
    return commit_sha
