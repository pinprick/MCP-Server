from mcp.server.fastmcp import FastMCP
import requests
import sqlite3
import json
import threading
import time
import uuid
import re
import os
import fnmatch
import difflib
from pathlib import Path
from datetime import datetime, timedelta, timezone
from typing import Optional
import time
from fastapi import Request
import uvicorn
import argparse
import subprocess

from fake_crm import FakeCRMRepository

mcp = FastMCP("demo-server")

DB_PATH = "scheduler.db"
POLL_INTERVAL_SECONDS = 5
OUTPUTS_DIR = Path("outputs")
WORKSPACE_ROOT = Path(__file__).resolve().parents[1]
IOS_PROJECT_REPO = WORKSPACE_ROOT / "APIClient"
DEFAULT_PROJECT_ROOT = Path(os.environ.get("MCP_PROJECT_ROOT", IOS_PROJECT_REPO)).resolve()
FAKE_CRM_DIR = Path(__file__).resolve().parent / "mock_data"
fake_crm_repository = FakeCRMRepository(FAKE_CRM_DIR)
IGNORED_DIRECTORY_NAMES = {
    ".git",
    "build",
    "Build",
    "DerivedData",
    ".deriveddata",
    ".build",
    "Pods",
    "index",
    "outputs",
    "node_modules",
    "__pycache__",
    ".venv",
}
DEFAULT_FILE_TOOL_EXTENSIONS = [
    ".swift",
    ".md",
    ".markdown",
    ".txt",
    ".json",
    ".yml",
    ".yaml",
    ".plist",
]
MAX_FILE_READ_CHARS = 12000
MAX_LIST_FILES_RESULTS = 2000
MAX_SEARCH_RESULTS = 200
MAX_DIFF_LINES = 240


# =========================
# Helpers
# =========================

def log_tool(name: str, payload: dict) -> None:
    print(f"[tool] {name}: {json.dumps(payload, ensure_ascii=False)}")

def utc_now() -> datetime:
    return datetime.now(timezone.utc)


def utc_now_iso() -> str:
    return utc_now().isoformat()


def parse_iso(dt: str) -> datetime:
    if dt.endswith("Z"):
        dt = dt[:-1] + "+00:00"
    return datetime.fromisoformat(dt)


def make_id(prefix: str) -> str:
    return f"{prefix}_{uuid.uuid4().hex[:12]}"


def get_conn() -> sqlite3.Connection:
    conn = sqlite3.connect(DB_PATH, check_same_thread=False)
    conn.row_factory = sqlite3.Row
    return conn


def init_db() -> None:
    conn = get_conn()
    try:
        conn.execute(
            """
            CREATE TABLE IF NOT EXISTS scheduled_tasks (
                task_id TEXT PRIMARY KEY,
                kind TEXT NOT NULL,
                title TEXT NOT NULL,
                latitude REAL NOT NULL,
                longitude REAL NOT NULL,
                interval_minutes INTEGER NOT NULL,
                status TEXT NOT NULL,
                next_run_at TEXT NOT NULL,
                last_run_at TEXT,
                created_at TEXT NOT NULL,
                updated_at TEXT NOT NULL
            )
            """
        )
        conn.execute(
            """
            CREATE TABLE IF NOT EXISTS task_results (
                result_id TEXT PRIMARY KEY,
                task_id TEXT NOT NULL,
                ready_at TEXT NOT NULL,
                summary TEXT NOT NULL,
                payload_json TEXT NOT NULL,
                delivery_status TEXT NOT NULL,
                delivered_at TEXT,
                FOREIGN KEY(task_id) REFERENCES scheduled_tasks(task_id)
            )
            """
        )
        conn.commit()
    finally:
        conn.close()


def ensure_outputs_dir() -> None:
    OUTPUTS_DIR.mkdir(parents=True, exist_ok=True)


def normalize_whitespace(text: str) -> str:
    return re.sub(r"\s+", " ", text).strip()


def split_sentences(text: str) -> list[str]:
    text = normalize_whitespace(text)
    if not text:
        return []
    parts = re.split(r"(?<=[.!?])\s+", text)
    return [p.strip() for p in parts if p.strip()]


def safe_filename(name: str) -> str:
    name = normalize_whitespace(name)
    name = re.sub(r'[\\/*?:"<>|]', "_", name)
    return name or "result.txt"


def resolve_repo_path(repo_path: Optional[str] = None) -> Path:
    if repo_path:
        raise ValueError("This MCP server is pinned to the APIClient iOS project and does not accept repo_path.")

    repo_root = DEFAULT_PROJECT_ROOT
    if (repo_root / ".git").exists():
        return repo_root

    raise ValueError(f"Git repository for APIClient not found at {repo_root}")


def resolve_project_root() -> Path:
    root = DEFAULT_PROJECT_ROOT.resolve()
    if not root.exists():
        raise ValueError(f"Configured project root does not exist: {root}")
    if not root.is_dir():
        raise ValueError(f"Configured project root is not a directory: {root}")
    return root


def run_git(repo_path: Path, *args: str) -> str:
    completed = subprocess.run(
        ["git", "-C", str(repo_path), *args],
        capture_output=True,
        text=True,
        check=True,
    )
    return completed.stdout.strip()


def run_git_allow_failure(repo_path: Path, *args: str) -> str:
    completed = subprocess.run(
        ["git", "-C", str(repo_path), *args],
        capture_output=True,
        text=True,
        check=False,
    )
    if completed.returncode != 0:
        return ""
    return completed.stdout.strip()


def git_status_entries(repo_path: Path) -> list[dict]:
    lines = run_git_allow_failure(repo_path, "status", "--short").splitlines()
    entries: list[dict] = []

    for raw_line in lines:
        if not raw_line.strip():
            continue

        status = raw_line[:2].strip() or "??"
        path = raw_line[3:].strip()

        if " -> " in path:
            _, path = path.split(" -> ", 1)

        entries.append(
            {
                "path": path,
                "status": status,
            }
        )

    return entries


def safe_repo_relative_path(repo_path: Path, relative_path: str) -> Path:
    trimmed = normalize_whitespace(relative_path)
    if not trimmed:
        raise ValueError("path must not be empty")

    candidate = (repo_path / trimmed).resolve()
    repo_root = repo_path.resolve()

    try:
        candidate.relative_to(repo_root)
    except ValueError as exc:
        raise ValueError("path must stay within the pinned repository") from exc

    if not candidate.exists():
        raise ValueError(f"file not found: {trimmed}")
    if not candidate.is_file():
        raise ValueError(f"path is not a file: {trimmed}")

    return candidate


def normalize_relative_path(path: Optional[str]) -> str:
    if path is None:
        return "."
    trimmed = path.strip()
    return trimmed or "."


def resolve_project_path(
    project_root: Path,
    relative_path: Optional[str],
    *,
    must_exist: bool,
    allow_directory: bool,
) -> tuple[Path, str]:
    normalized_relative_path = normalize_relative_path(relative_path)
    candidate = (project_root / normalized_relative_path).resolve()
    root = project_root.resolve()

    try:
        relative_to_root = candidate.relative_to(root)
    except ValueError as exc:
        raise ValueError("path must stay within the configured project root") from exc

    relative_string = str(relative_to_root) if str(relative_to_root) else "."

    if must_exist and not candidate.exists():
        raise ValueError(f"path not found: {relative_string}")
    if not allow_directory and candidate.exists() and not candidate.is_file():
        raise ValueError(f"path is not a file: {relative_string}")
    if allow_directory and candidate.exists() and not candidate.is_dir():
        raise ValueError(f"path is not a directory: {relative_string}")

    return candidate, relative_string


def normalized_extension_set(extensions: Optional[list[str]]) -> set[str]:
    if not extensions:
        return set()
    values: set[str] = set()
    for item in extensions:
        trimmed = normalize_whitespace(item or "")
        if not trimmed:
            continue
        values.add(trimmed if trimmed.startswith(".") else f".{trimmed}")
    return values


def normalized_patterns(patterns: Optional[list[str]]) -> list[str]:
    if not patterns:
        return []
    return [normalize_whitespace(item) for item in patterns if normalize_whitespace(item)]


def is_ignored_path(relative_path: Path, exclude_patterns: list[str]) -> bool:
    parts = relative_path.parts
    if any(part in IGNORED_DIRECTORY_NAMES for part in parts[:-1]):
        return True
    relative_string = relative_path.as_posix()
    return any(fnmatch.fnmatch(relative_string, pattern) for pattern in exclude_patterns)


def matches_include_patterns(relative_path: Path, include_patterns: list[str]) -> bool:
    if not include_patterns:
        return True
    relative_string = relative_path.as_posix()
    return any(fnmatch.fnmatch(relative_string, pattern) for pattern in include_patterns)


def collect_project_files(
    project_root: Path,
    relative_path: Optional[str] = None,
    *,
    recursive: bool = True,
    extensions: Optional[list[str]] = None,
    include_patterns: Optional[list[str]] = None,
    exclude_patterns: Optional[list[str]] = None,
    limit: int = MAX_LIST_FILES_RESULTS,
) -> list[str]:
    if limit <= 0:
        raise ValueError("limit must be > 0")
    if limit > MAX_LIST_FILES_RESULTS:
        raise ValueError(f"limit must be <= {MAX_LIST_FILES_RESULTS}")

    base_path, base_relative = resolve_project_path(
        project_root,
        relative_path,
        must_exist=True,
        allow_directory=True,
    )
    extension_set = normalized_extension_set(extensions)
    include = normalized_patterns(include_patterns)
    exclude = normalized_patterns(exclude_patterns)
    files: list[str] = []

    if base_path == project_root:
        base_display_prefix = ""
    elif base_relative == ".":
        base_display_prefix = ""
    else:
        base_display_prefix = f"{base_relative}/"

    def append_file(candidate: Path) -> None:
        relative_file_path = candidate.relative_to(base_path)
        if base_display_prefix:
            project_relative = Path(base_display_prefix) / relative_file_path
        else:
            project_relative = relative_file_path

        if is_ignored_path(project_relative, exclude):
            return
        if extension_set and candidate.suffix not in extension_set:
            return
        if not matches_include_patterns(project_relative, include):
            return

        files.append(project_relative.as_posix())

    if recursive:
        for current_root, dir_names, file_names in os.walk(base_path):
            current_root_path = Path(current_root)
            relative_root = current_root_path.relative_to(base_path)
            if base_display_prefix:
                project_relative_root = Path(base_display_prefix) / relative_root
            else:
                project_relative_root = relative_root

            filtered_dir_names: list[str] = []
            for dir_name in dir_names:
                candidate_relative = project_relative_root / dir_name
                if dir_name in IGNORED_DIRECTORY_NAMES or is_ignored_path(candidate_relative, exclude):
                    continue
                filtered_dir_names.append(dir_name)
            dir_names[:] = filtered_dir_names

            for file_name in sorted(file_names):
                append_file(current_root_path / file_name)
                if len(files) >= limit:
                    return files
    else:
        for child in sorted(base_path.iterdir(), key=lambda item: item.name):
            if not child.is_file():
                continue
            append_file(child)
            if len(files) >= limit:
                return files

    return files


def read_text_file_limited(file_path: Path, max_chars: int = MAX_FILE_READ_CHARS) -> tuple[str, bool]:
    if max_chars <= 0:
        raise ValueError("max_chars must be > 0")

    content = read_text_file(file_path)
    truncated = len(content) > max_chars
    return content[:max_chars], truncated


def generate_unified_diff(path: str, old_text: str, new_text: str, max_lines: int = MAX_DIFF_LINES) -> tuple[list[str], bool]:
    if max_lines <= 0:
        raise ValueError("max_lines must be > 0")

    diff_lines = list(
        difflib.unified_diff(
            old_text.splitlines(),
            new_text.splitlines(),
            fromfile=f"a/{path}",
            tofile=f"b/{path}",
            lineterm="",
        )
    )
    truncated = len(diff_lines) > max_lines
    return diff_lines[:max_lines], truncated


def search_match_kind(line: str, query: str) -> str:
    normalized_line = line.strip().lower()
    normalized_query = query.lower()
    if normalized_line.startswith("import ") or normalized_line.startswith("@import "):
        return "import"
    if "protocol " in normalized_line or "class " in normalized_line or "struct " in normalized_line:
        return "declaration"
    if normalized_query in normalized_line and "(" in normalized_line and ")" in normalized_line:
        return "call"
    if "=" in normalized_line:
        return "assignment"
    return "reference"


def read_text_file(file_path: Path) -> str:
    data = file_path.read_bytes()
    if b"\x00" in data:
        raise ValueError("binary files are not supported")
    return data.decode("utf-8", errors="replace")


def ensure_non_empty_id(value: str, field_name: str) -> str:
    trimmed = normalize_whitespace(value)
    if not trimmed:
        raise ValueError(f"{field_name} must not be empty")
    return trimmed


def fetch_weather(latitude: float, longitude: float) -> dict:
    url = "https://api.open-meteo.com/v1/forecast"
    params = {
        "latitude": latitude,
        "longitude": longitude,
        "current_weather": "true",
    }

    response = requests.get(url, params=params, timeout=10)
    response.raise_for_status()
    data = response.json()

    current = data.get("current_weather", {})
    return {
        "latitude": latitude,
        "longitude": longitude,
        "temperature": current.get("temperature"),
        "windspeed": current.get("windspeed"),
        "winddirection": current.get("winddirection"),
        "weathercode": current.get("weathercode"),
        "time": current.get("time"),
    }


def build_weather_summary(title: str, weather: dict) -> str:
    temp = weather.get("temperature")
    wind = weather.get("windspeed")
    weather_time = weather.get("time")
    return f"{title}: temperature={temp}°C, windspeed={wind} km/h, observed_at={weather_time}"


def run_due_tasks_once() -> int:
    now_iso = utc_now_iso()
    conn = get_conn()
    executed = 0

    try:
        due_tasks = conn.execute(
            """
            SELECT *
            FROM scheduled_tasks
            WHERE status = 'scheduled'
              AND next_run_at <= ?
            ORDER BY next_run_at ASC
            """,
            (now_iso,),
        ).fetchall()

        for task in due_tasks:
            task_id = task["task_id"]
            title = task["title"]
            latitude = task["latitude"]
            longitude = task["longitude"]
            interval_minutes = task["interval_minutes"]

            try:
                weather = fetch_weather(latitude, longitude)
                summary = build_weather_summary(title, weather)

                result_id = make_id("res")
                ready_at = utc_now_iso()

                conn.execute(
                    """
                    INSERT INTO task_results (
                        result_id, task_id, ready_at, summary, payload_json,
                        delivery_status, delivered_at
                    )
                    VALUES (?, ?, ?, ?, ?, 'pending', NULL)
                    """,
                    (
                        result_id,
                        task_id,
                        ready_at,
                        summary,
                        json.dumps(weather, ensure_ascii=False),
                    ),
                )

                next_run_at = (utc_now() + timedelta(minutes=interval_minutes)).isoformat()

                conn.execute(
                    """
                    UPDATE scheduled_tasks
                    SET last_run_at = ?,
                        next_run_at = ?,
                        updated_at = ?
                    WHERE task_id = ?
                    """,
                    (ready_at, next_run_at, ready_at, task_id),
                )

                executed += 1

            except Exception as e:
                error_payload = {
                    "error": str(e),
                    "latitude": latitude,
                    "longitude": longitude,
                }
                result_id = make_id("res")
                ready_at = utc_now_iso()

                conn.execute(
                    """
                    INSERT INTO task_results (
                        result_id, task_id, ready_at, summary, payload_json,
                        delivery_status, delivered_at
                    )
                    VALUES (?, ?, ?, ?, ?, 'pending', NULL)
                    """,
                    (
                        result_id,
                        task_id,
                        ready_at,
                        f"{title}: failed to fetch weather: {e}",
                        json.dumps(error_payload, ensure_ascii=False),
                    ),
                )

                next_run_at = (utc_now() + timedelta(minutes=interval_minutes)).isoformat()
                conn.execute(
                    """
                    UPDATE scheduled_tasks
                    SET last_run_at = ?,
                        next_run_at = ?,
                        updated_at = ?
                    WHERE task_id = ?
                    """,
                    (ready_at, next_run_at, ready_at, task_id),
                )

        conn.commit()
        return executed
    finally:
        conn.close()


def scheduler_loop() -> None:
    while True:
        try:
            run_due_tasks_once()
        except Exception as e:
            print(f"[scheduler] error: {e}")
        time.sleep(POLL_INTERVAL_SECONDS)


# =========================
# Existing tools
# =========================

@mcp.tool()
def echo(text: str) -> str:
    """Returns the same text back."""
    return text


@mcp.tool()
def add(a: int, b: int) -> int:
    """Adds two numbers."""
    return a + b


@mcp.tool()
def get_weather(latitude: float, longitude: float) -> dict:
    """
    Returns current weather for given coordinates.
    """
    return fetch_weather(latitude, longitude)


@mcp.tool()
def current_git_branch(repo_path: Optional[str] = None) -> dict:
    """Returns the current git branch for the APIClient iOS project."""
    log_tool("current_git_branch", {"repo_path": repo_path})
    repo = resolve_repo_path(repo_path)
    branch = run_git(repo, "rev-parse", "--abbrev-ref", "HEAD")
    return {
        "workspaceRoot": str(WORKSPACE_ROOT),
        "repoPath": str(repo),
        "repoName": repo.name,
        "branch": branch,
        "pinnedProject": "APIClient",
    }


@mcp.tool()
def list_project_files(repo_path: Optional[str] = None, limit: int = 200) -> dict:
    """Returns tracked project files for the APIClient iOS project."""
    log_tool("list_project_files", {"repo_path": repo_path, "limit": limit})
    if limit <= 0:
        raise ValueError("limit must be > 0")

    repo = resolve_repo_path(repo_path)
    files = run_git(repo, "ls-files").splitlines()
    return {
        "repoPath": str(repo),
        "count": len(files),
        "files": files[:limit],
        "truncated": len(files) > limit,
    }


@mcp.tool()
def git_diff_summary(repo_path: Optional[str] = None, max_lines: int = 120) -> dict:
    """Returns a compact git diff summary for the APIClient iOS project."""
    log_tool("git_diff_summary", {"repo_path": repo_path, "max_lines": max_lines})
    if max_lines <= 0:
        raise ValueError("max_lines must be > 0")

    repo = resolve_repo_path(repo_path)
    branch = run_git(repo, "rev-parse", "--abbrev-ref", "HEAD")
    status_lines = run_git(repo, "status", "--short").splitlines()
    diff_stat = run_git(repo, "diff", "--stat") or ""
    summary_lines = [line for line in diff_stat.splitlines() if line.strip()]
    return {
        "repoPath": str(repo),
        "branch": branch,
        "status": status_lines[:max_lines],
        "diffStat": summary_lines[:max_lines],
        "hasChanges": bool(status_lines or summary_lines),
    }


@mcp.tool()
def git_changed_files(repo_path: Optional[str] = None, limit: int = 200) -> dict:
    """Returns changed and untracked files for the APIClient iOS project."""
    log_tool("git_changed_files", {"repo_path": repo_path, "limit": limit})
    if limit <= 0:
        raise ValueError("limit must be > 0")

    repo = resolve_repo_path(repo_path)
    branch = run_git(repo, "rev-parse", "--abbrev-ref", "HEAD")
    entries = git_status_entries(repo)
    truncated_entries = entries[:limit]

    return {
        "repoPath": str(repo),
        "branch": branch,
        "count": len(entries),
        "files": truncated_entries,
        "paths": [entry["path"] for entry in truncated_entries],
        "truncated": len(entries) > limit,
        "hasChanges": bool(entries),
    }


@mcp.tool()
def git_diff(repo_path: Optional[str] = None, max_chars: int = 40000) -> dict:
    """Returns the current git diff for the APIClient iOS project."""
    log_tool("git_diff", {"repo_path": repo_path, "max_chars": max_chars})
    if max_chars <= 0:
        raise ValueError("max_chars must be > 0")

    repo = resolve_repo_path(repo_path)
    branch = run_git(repo, "rev-parse", "--abbrev-ref", "HEAD")
    diff_text = run_git_allow_failure(repo, "diff", "--no-ext-diff", "--minimal", "HEAD", "--")
    entries = git_status_entries(repo)
    untracked = [entry["path"] for entry in entries if "?" in entry["status"]]
    truncated = len(diff_text) > max_chars

    return {
        "repoPath": str(repo),
        "branch": branch,
        "diff": diff_text[:max_chars],
        "truncated": truncated,
        "changedFiles": [entry["path"] for entry in entries],
        "untrackedFiles": untracked,
        "hasChanges": bool(diff_text.strip() or entries),
    }


@mcp.tool()
def read_project_file(repo_path: Optional[str] = None, path: str = "", max_chars: int = 12000) -> dict:
    """Reads a text file from the pinned APIClient repository."""
    log_tool("read_project_file", {"repo_path": repo_path, "path": path, "max_chars": max_chars})
    if max_chars <= 0:
        raise ValueError("max_chars must be > 0")

    repo = resolve_repo_path(repo_path)
    file_path = safe_repo_relative_path(repo, path)
    content = read_text_file(file_path)
    truncated = len(content) > max_chars

    return {
        "repoPath": str(repo),
        "path": path,
        "size": len(content),
        "content": content[:max_chars],
        "truncated": truncated,
    }


@mcp.tool()
def list_files(
    path: str = ".",
    recursive: bool = True,
    extensions: Optional[list[str]] = None,
    include_patterns: Optional[list[str]] = None,
    exclude_patterns: Optional[list[str]] = None,
    limit: int = 500,
) -> dict:
    """Lists files inside the configured project root with safe path validation."""
    log_tool(
        "list_files",
        {
            "path": path,
            "recursive": recursive,
            "extensions": extensions,
            "include_patterns": include_patterns,
            "exclude_patterns": exclude_patterns,
            "limit": limit,
        },
    )
    project_root = resolve_project_root()
    files = collect_project_files(
        project_root,
        path,
        recursive=recursive,
        extensions=extensions,
        include_patterns=include_patterns,
        exclude_patterns=exclude_patterns,
        limit=limit,
    )

    return {
        "projectRoot": str(project_root),
        "path": normalize_relative_path(path),
        "recursive": recursive,
        "extensions": extensions or [],
        "count": len(files),
        "files": files,
        "ignoredDirectories": sorted(IGNORED_DIRECTORY_NAMES),
        "truncated": len(files) >= limit,
    }


@mcp.tool()
def read_file(path: str, max_chars: int = MAX_FILE_READ_CHARS) -> dict:
    """Reads a text file from the configured project root."""
    log_tool("read_file", {"path": path, "max_chars": max_chars})
    project_root = resolve_project_root()
    file_path, normalized_path = resolve_project_path(
        project_root,
        path,
        must_exist=True,
        allow_directory=False,
    )
    content, truncated = read_text_file_limited(file_path, max_chars=max_chars)

    return {
        "projectRoot": str(project_root),
        "path": normalized_path,
        "size": file_path.stat().st_size,
        "content": content,
        "truncated": truncated,
    }


@mcp.tool()
def search_in_files(
    query: str,
    path: str = ".",
    extensions: Optional[list[str]] = None,
    include_patterns: Optional[list[str]] = None,
    exclude_patterns: Optional[list[str]] = None,
    max_results: int = 80,
    max_chars_per_snippet: int = 240,
) -> dict:
    """Searches a query across multiple project files and returns file/line/snippet matches."""
    log_tool(
        "search_in_files",
        {
            "query": query,
            "path": path,
            "extensions": extensions,
            "include_patterns": include_patterns,
            "exclude_patterns": exclude_patterns,
            "max_results": max_results,
            "max_chars_per_snippet": max_chars_per_snippet,
        },
    )
    query = normalize_whitespace(query)
    if not query:
        raise ValueError("query must not be empty")
    if max_results <= 0:
        raise ValueError("max_results must be > 0")
    if max_results > MAX_SEARCH_RESULTS:
        raise ValueError(f"max_results must be <= {MAX_SEARCH_RESULTS}")
    if max_chars_per_snippet <= 0:
        raise ValueError("max_chars_per_snippet must be > 0")

    project_root = resolve_project_root()
    files = collect_project_files(
        project_root,
        path,
        recursive=True,
        extensions=extensions,
        include_patterns=include_patterns,
        exclude_patterns=exclude_patterns,
        limit=MAX_LIST_FILES_RESULTS,
    )

    results: list[dict] = []
    lowered_query = query.lower()

    for relative_path in files:
        file_path, _ = resolve_project_path(
            project_root,
            relative_path,
            must_exist=True,
            allow_directory=False,
        )

        try:
            content = read_text_file(file_path)
        except ValueError:
            continue

        for line_number, line in enumerate(content.splitlines(), start=1):
            if lowered_query not in line.lower():
                continue

            snippet = line.strip()
            if len(snippet) > max_chars_per_snippet:
                snippet = snippet[:max_chars_per_snippet] + "..."

            results.append(
                {
                    "path": relative_path,
                    "line": line_number,
                    "snippet": snippet,
                    "matchKind": search_match_kind(line, query),
                }
            )
            if len(results) >= max_results:
                return {
                    "projectRoot": str(project_root),
                    "query": query,
                    "searchedFiles": len(files),
                    "matchCount": len(results),
                    "truncated": True,
                    "matches": results,
                }

    return {
        "projectRoot": str(project_root),
        "query": query,
        "searchedFiles": len(files),
        "matchCount": len(results),
        "truncated": False,
        "matches": results,
    }


@mcp.tool()
def generate_diff(path: str, new_content: str, max_lines: int = MAX_DIFF_LINES) -> dict:
    """Generates a unified diff for a file inside the configured project root without writing it."""
    log_tool("generate_diff", {"path": path, "max_lines": max_lines})
    project_root = resolve_project_root()
    file_path, normalized_path = resolve_project_path(
        project_root,
        path,
        must_exist=False,
        allow_directory=False,
    )
    old_content = ""
    existed_before = file_path.exists()
    if existed_before:
        old_content = read_text_file(file_path)

    diff_lines, truncated = generate_unified_diff(
        normalized_path,
        old_content,
        new_content,
        max_lines=max_lines,
    )

    return {
        "projectRoot": str(project_root),
        "path": normalized_path,
        "existedBefore": existed_before,
        "changed": old_content != new_content,
        "diff": "\n".join(diff_lines),
        "truncated": truncated,
    }


@mcp.tool()
def write_file(path: str, content: str, max_diff_lines: int = MAX_DIFF_LINES) -> dict:
    """Creates or overwrites a file inside the configured project root and returns a diff summary."""
    log_tool("write_file", {"path": path, "content_length": len(content), "max_diff_lines": max_diff_lines})
    project_root = resolve_project_root()
    file_path, normalized_path = resolve_project_path(
        project_root,
        path,
        must_exist=False,
        allow_directory=False,
    )

    old_content = ""
    existed_before = file_path.exists()
    if existed_before:
        old_content = read_text_file(file_path)

    file_path.parent.mkdir(parents=True, exist_ok=True)
    file_path.write_text(content, encoding="utf-8")

    diff_lines, diff_truncated = generate_unified_diff(
        normalized_path,
        old_content,
        content,
        max_lines=max_diff_lines,
    )

    change_type = "unchanged"
    if not existed_before:
        change_type = "created"
    elif old_content != content:
        change_type = "updated"

    return {
        "projectRoot": str(project_root),
        "path": normalized_path,
        "changeType": change_type,
        "existedBefore": existed_before,
        "bytesWritten": len(content.encode("utf-8")),
        "changed": old_content != content,
        "oldLineCount": len(old_content.splitlines()),
        "newLineCount": len(content.splitlines()),
        "diff": "\n".join(diff_lines),
        "diffTruncated": diff_truncated,
    }


# =========================
# Fake CRM tools
# =========================

@mcp.tool()
def get_user_by_id(user_id: str) -> dict:
    """Returns a fake CRM user by ID from local JSON files."""
    user_id = ensure_non_empty_id(user_id, "user_id")
    log_tool("get_user_by_id", {"user_id": user_id})

    user = fake_crm_repository.get_user_by_id(user_id)
    if user is None:
        return {
            "found": False,
            "userId": user_id,
            "message": f"User '{user_id}' was not found in fake CRM.",
            "user": None,
        }

    return {
        "found": True,
        "userId": user_id,
        "message": f"Loaded user '{user_id}' from fake CRM.",
        "user": {
            "id": user.id,
            "name": user.name,
            "email": user.email,
            "platform": user.platform,
            "appVersion": user.appVersion,
            "plan": user.plan,
            "accountStatus": user.accountStatus,
        },
    }


@mcp.tool()
def get_ticket_by_id(ticket_id: str) -> dict:
    """Returns a fake CRM ticket by ID from local JSON files."""
    ticket_id = ensure_non_empty_id(ticket_id, "ticket_id")
    log_tool("get_ticket_by_id", {"ticket_id": ticket_id})

    ticket = fake_crm_repository.get_ticket_by_id(ticket_id)
    if ticket is None:
        return {
            "found": False,
            "ticketId": ticket_id,
            "message": f"Ticket '{ticket_id}' was not found in fake CRM.",
            "ticket": None,
        }

    return {
        "found": True,
        "ticketId": ticket_id,
        "message": f"Loaded ticket '{ticket_id}' from fake CRM.",
        "ticket": {
            "id": ticket.id,
            "userId": ticket.userId,
            "title": ticket.title,
            "text": ticket.text,
            "status": ticket.status,
            "category": ticket.category,
            "priority": ticket.priority,
        },
    }


@mcp.tool()
def get_support_context(user_id: str, ticket_id: str) -> dict:
    """Returns combined fake CRM support context for a user and ticket."""
    user_id = ensure_non_empty_id(user_id, "user_id")
    ticket_id = ensure_non_empty_id(ticket_id, "ticket_id")
    log_tool("get_support_context", {"user_id": user_id, "ticket_id": ticket_id})

    context = fake_crm_repository.get_support_context(user_id, ticket_id)
    message_parts: list[str] = []

    if context["user"] is None:
        message_parts.append(f"user '{user_id}' not found")
    if context["ticket"] is None:
        message_parts.append(f"ticket '{ticket_id}' not found")

    ticket_matches_user = context["consistency"]["ticketMatchesUser"]
    if ticket_matches_user is True:
        message_parts.append("ticket matches user")
    elif ticket_matches_user is False:
        message_parts.append("ticket does not belong to requested user")

    if not message_parts:
        message_parts.append("support context loaded")

    return {
        "requestedUserId": user_id,
        "requestedTicketId": ticket_id,
        "message": "; ".join(message_parts),
        **context,
    }


# =========================
# Pipeline tools
# =========================

WIKIPEDIA_HEADERS = {
    "User-Agent": "MCPDemoServer/1.0 (contact: your-email@example.com)",
    "Accept": "application/json",
}

@mcp.tool()
def search(query: str, limit: int = 3) -> dict:
    log_tool("search", {"query": query, "limit": limit})
    """
    Searches Wikipedia and returns text suitable for summarize/save_to_file pipeline.
    """
    query = normalize_whitespace(query)

    if not query:
        raise ValueError("query must not be empty")
    if limit <= 0:
        raise ValueError("limit must be > 0")

    url = "https://en.wikipedia.org/w/api.php"
    params = {
        "action": "query",
        "list": "search",
        "srsearch": query,
        "format": "json",
        "utf8": 1,
        "srlimit": limit,
    }

    response = requests.get(
        url,
        params=params,
        headers=WIKIPEDIA_HEADERS,
        timeout=10,
    )
    response.raise_for_status()
    data = response.json()

    raw_items = data.get("query", {}).get("search", [])
    items = []
    snippets = []

    for item in raw_items:
        title = item.get("title", "")
        snippet_html = item.get("snippet", "")
        snippet = re.sub(r"<.*?>", "", snippet_html)
        snippet = normalize_whitespace(snippet)

        items.append({
            "title": title,
            "snippet": snippet,
        })

        if title or snippet:
            snippets.append(f"{title}. {snippet}")

    return {
        "query": query,
        "count": len(items),
        "items": items,
        "text": " ".join(snippets).strip(),
    }


@mcp.tool()
def summarize(text: str, max_sentences: int = 3) -> dict:
    log_tool("summarize", {"text": text, "max_sentences": max_sentences})
    """
    Creates a simple summary from the first N sentences.
    """
    text = normalize_whitespace(text)

    if not text:
        raise ValueError("text must not be empty")
    if max_sentences <= 0:
        raise ValueError("max_sentences must be > 0")

    sentences = split_sentences(text)
    summary_sentences = sentences[:max_sentences]
    summary = " ".join(summary_sentences).strip()

    if not summary:
        summary = text[:300]

    return {
        "summary": summary,
        "originalLength": len(text),
        "summaryLength": len(summary),
        "sentenceCount": len(sentences),
        "usedSentences": len(summary_sentences),
    }


@mcp.tool()
def save_to_file(filename: str, content: str) -> dict:
    log_tool("save_to_file", {"filename": filename, "content": content})
    """
    Saves content to outputs/<filename>.
    """
    ensure_outputs_dir()

    filename = safe_filename(filename)
    path = OUTPUTS_DIR / filename
    path.write_text(content, encoding="utf-8")

    return {
        "filename": filename,
        "path": str(path.resolve()),
        "bytesWritten": len(content.encode("utf-8")),
    }


# =========================
# Scheduler tools
# =========================

@mcp.tool()
def create_weather_task(
    title: str,
    latitude: float,
    longitude: float,
    interval_minutes: int,
) -> dict:
    log_tool("create_weather_task", {"title": title, "latitude": latitude, "longitude": longitude, "interval_minutes": interval_minutes})
    """
    Creates a periodic weather task.
    """
    if interval_minutes <= 0:
        raise ValueError("interval_minutes must be > 0")

    task_id = make_id("task")
    now = utc_now_iso()
    next_run_at = now

    conn = get_conn()
    try:
        conn.execute(
            """
            INSERT INTO scheduled_tasks (
                task_id, kind, title, latitude, longitude, interval_minutes,
                status, next_run_at, last_run_at, created_at, updated_at
            )
            VALUES (?, 'weather', ?, ?, ?, ?, 'scheduled', ?, NULL, ?, ?)
            """,
            (
                task_id,
                title,
                latitude,
                longitude,
                interval_minutes,
                next_run_at,
                now,
                now,
            ),
        )
        conn.commit()
    finally:
        conn.close()

    return {
        "taskId": task_id,
        "status": "scheduled",
        "kind": "weather",
        "title": title,
        "latitude": latitude,
        "longitude": longitude,
        "intervalMinutes": interval_minutes,
        "nextRunAt": next_run_at,
    }


@mcp.tool()
def list_scheduled_tasks(status: Optional[str] = None) -> dict:
    log_tool("list_scheduled_tasks", {})
    """
    Returns scheduled tasks.
    """
    conn = get_conn()
    try:
        if status:
            rows = conn.execute(
                """
                SELECT *
                FROM scheduled_tasks
                WHERE status = ?
                ORDER BY created_at DESC
                """,
                (status,),
            ).fetchall()
        else:
            rows = conn.execute(
                """
                SELECT *
                FROM scheduled_tasks
                ORDER BY created_at DESC
                """
            ).fetchall()

        items = []
        for row in rows:
            items.append(
                {
                    "taskId": row["task_id"],
                    "kind": row["kind"],
                    "title": row["title"],
                    "latitude": row["latitude"],
                    "longitude": row["longitude"],
                    "intervalMinutes": row["interval_minutes"],
                    "status": row["status"],
                    "nextRunAt": row["next_run_at"],
                    "lastRunAt": row["last_run_at"],
                    "createdAt": row["created_at"],
                    "updatedAt": row["updated_at"],
                }
            )

        return {"items": items}
    finally:
        conn.close()


@mcp.tool()
def list_ready_task_results(limit: int = 50) -> dict:
    log_tool("list_ready_task_results", {"limit": limit})
    """
    Returns results that are ready and not yet acknowledged by the client.
    """
    if limit <= 0:
        raise ValueError("limit must be > 0")

    conn = get_conn()
    try:
        rows = conn.execute(
            """
            SELECT *
            FROM task_results
            WHERE delivery_status = 'pending'
            ORDER BY ready_at ASC
            LIMIT ?
            """,
            (limit,),
        ).fetchall()

        items = []
        for row in rows:
            items.append(
                {
                    "resultId": row["result_id"],
                    "taskId": row["task_id"],
                    "readyAt": row["ready_at"],
                    "summary": row["summary"],
                    "payload": json.loads(row["payload_json"]),
                    "deliveryStatus": row["delivery_status"],
                }
            )

        return {"items": items}
    finally:
        conn.close()


@mcp.tool()
def ack_task_results(result_ids: list[str]) -> dict:
    log_tool("ack_task_results", {})
    """
    Marks task results as delivered.
    """
    if not result_ids:
        return {"acked": 0}

    now = utc_now_iso()
    conn = get_conn()
    try:
        placeholders = ",".join("?" for _ in result_ids)
        sql = f"""
            UPDATE task_results
            SET delivery_status = 'delivered',
                delivered_at = ?
            WHERE result_id IN ({placeholders})
              AND delivery_status = 'pending'
        """
        cursor = conn.execute(sql, [now, *result_ids])
        conn.commit()
        return {"acked": cursor.rowcount}
    finally:
        conn.close()


@mcp.tool()
def cancel_scheduled_task(task_id: str) -> dict:
    log_tool("cancel_scheduled_task", {"task_id": task_id})
    """
    Cancels a scheduled task.
    """
    now = utc_now_iso()
    conn = get_conn()
    try:
        cursor = conn.execute(
            """
            UPDATE scheduled_tasks
            SET status = 'cancelled',
                updated_at = ?
            WHERE task_id = ?
              AND status = 'scheduled'
            """,
            (now, task_id),
        )
        conn.commit()

        if cursor.rowcount == 0:
            return {
                "taskId": task_id,
                "status": "not_found_or_not_active",
            }

        return {
            "taskId": task_id,
            "status": "cancelled",
        }
    finally:
        conn.close()


@mcp.tool()
def run_due_tasks() -> dict:
    log_tool("run_due_tasks", {})
    """
    Debug/manual tool: runs due tasks immediately once.
    """
    executed = run_due_tasks_once()
    return {"executed": executed}
    
@mcp.tool()
def delete_all_scheduled_tasks() -> dict:
    log_tool("delete_all_scheduled_tasks", {})
    conn = get_conn()
    try:
        deleted_results = conn.execute("DELETE FROM task_results").rowcount
        deleted_tasks = conn.execute("DELETE FROM scheduled_tasks").rowcount
        conn.commit()
        return {
            "deletedTasks": deleted_tasks,
            "deletedResults": deleted_results,
        }
    finally:
        conn.close()


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description="Run MCP server")
    parser.add_argument(
        "--host",
        default="127.0.0.1",
        help="Host to bind the server to"
    )
    parser.add_argument(
        "--port",
        type=int,
        default=8000,
        help="Port to bind the server to"
    )
    
    parser.add_argument(
        "--name",
        default="mcp-server",
    )
    parser.add_argument(
        "--project-root",
        default=str(DEFAULT_PROJECT_ROOT),
        help="Project root used by file tools and git-backed project tools",
    )

    args = parser.parse_args()
    DEFAULT_PROJECT_ROOT = Path(args.project_root).expanduser().resolve()

    print(f"[{args.name}] starting on {args.host}:{args.port}")
    print(f"[{args.name}] project root: {DEFAULT_PROJECT_ROOT}")

    uvicorn.run(
        mcp.streamable_http_app(),
        host=args.host,
        port=args.port,
    )
