import os
import re
import subprocess
from pathlib import Path

_URL_RE = re.compile(r"^https://[A-Za-z0-9.-]+(?::\d+)?/[A-Za-z0-9._~/-]+?(?:\.git)?/?$")
GIT_TIMEOUT_SECONDS = 300

class GitSourceError(RuntimeError):
    pass

def validate_git_url(url: str) -> str:
    url = url.strip()
    if not _URL_RE.match(url):
        raise GitSourceError("Only public https:// git URLs are supported")
    return url

def repo_name_from_url(url: str) -> str:
    return url.rstrip("/").removesuffix(".git").rsplit("/", 1)[-1]

def run_git(args: list[str], cwd: Path | None = None) -> None:
    env = {**os.environ, "GIT_TERMINAL_PROMPT": "0"}
    try:
        subprocess.run(
            ["git", *args], cwd=cwd, env=env, check=True, capture_output=True, text=True, timeout=GIT_TIMEOUT_SECONDS,
        )
    except subprocess.CalledProcessError as exc:
        raise GitSourceError(exc.stderr.strip().splitlines()[-1] if exc.stderr.strip() else "git failed") from exc
    except subprocess.TimeoutExpired as exc:
        raise GitSourceError("git timed out") from exc

def clone_or_update(url: str, destination: Path) -> Path:
    url = validate_git_url(url)
    if (destination / ".git").is_dir():
        run_git(["fetch", "--depth", "1", "origin"], cwd=destination)
        run_git(["reset", "--hard", "FETCH_HEAD"], cwd=destination)
    else:
        destination.parent.mkdir(parents=True, exist_ok=True)
        run_git(["clone", "--depth", "1", "--single-branch", url, str(destination)])
    return destination
