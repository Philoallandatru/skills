"""Report structured AI writes even when nothing was committed."""

from __future__ import annotations

import json
import os
import shutil
import sqlite3
from collections import defaultdict
from contextlib import closing
from datetime import datetime
from functools import lru_cache
from hashlib import sha256
from itertools import groupby
from pathlib import Path, PureWindowsPath

from git_lines import value
from history_sources import (History, discover_opencode, local_command, opencode_writes,
                             paths, qwen_writes, remember_session)
from report_store import csv_bytes, git_identity, json_bytes, root_path, run_directory, window
from source_scope import is_source
from team_report import SHANGHAI

TOOLS = ("opencode", "qwen")
FILE_FIELDS = ("file", "is_source", "confirmed_created", "write_events", "unmeasured_write_events",
               "added_lines", "removed_lines", "tools")


def qwen_files(roots):
    for root in roots:
        yield from root.expanduser().glob("projects/*/chats/**/*.jsonl")


def read_opencode_db(database, history):
    # Read a SQLite snapshot without loading prompts, assistant text, or credentials.
    uri = database.expanduser().resolve().as_uri() + "?mode=ro"
    with closing(sqlite3.connect(uri, uri=True, timeout=5)) as connection:
        connection.execute("BEGIN")
        for sid, directory in connection.execute("SELECT id, directory FROM session"):
            remember_session(history, "opencode", sid, directory)
        rows = connection.execute("""
            SELECT s.id, s.directory, m.data, p.id, p.data
            FROM part AS p JOIN message AS m ON m.id = p.message_id
            JOIN session AS s ON s.id = p.session_id
            WHERE json_valid(p.data) AND json_valid(m.data)
                AND json_extract(m.data, '$.role') = 'assistant'
                AND json_extract(p.data, '$.type') = 'tool'
                AND json_extract(p.data, '$.tool') IN ('write', 'edit', 'apply_patch', 'patch')
            ORDER BY s.id, m.time_created, p.time_created, p.id
        """)
        for (sid, directory), parts in groupby(rows, key=lambda row: row[:2]):
            messages = []
            for _, _, message, part_id, raw in parts:
                part = json.loads(raw)
                part.setdefault("id", part_id)
                messages.append({"info": json.loads(message), "parts": [part]})
            opencode_writes({"info": {"id": sid, "directory": directory}, "messages": messages}, None, history)


def inventory_opencode(cwd, args, history):
    databases = list(args.opencode_db)
    if not args.exports_only and not databases:
        program = shutil.which("opencode")
        if program:
            path = (local_command(program, ["--pure", "db", "path"], cwd) or "").strip()
            if path and Path(path).is_absolute() and Path(path).is_file():
                databases.append(Path(path))
    read_database = False
    for database in databases:
        try:
            read_opencode_db(database, history)
            read_database = True
        except (sqlite3.Error, OSError, ValueError):
            history.gaps["opencode_database_unreadable"] += 1
    if not read_database and not args.exports_only:
        discover_opencode(cwd, None, float("inf"), history, limit=None)


def collect_inventory(cwd, args):
    history = History(inventory=True)
    inventory_opencode(cwd, args, history)
    qwen_roots = args.qwen_home or [Path(os.environ.get("QWEN_HOME") or Path.home() / ".qwen")]
    transcripts = list(args.qwen_transcript)
    if not args.exports_only:
        transcripts.extend(qwen_files(qwen_roots))
        if not any(root.expanduser().is_dir() for root in qwen_roots):
            history.gaps["qwen_home_unavailable"] += 1
    for file in dict.fromkeys(path.expanduser().resolve() for path in transcripts):
        try:
            qwen_writes(file, None, history)
        except (OSError, UnicodeError):
            history.gaps["qwen_read_failed"] += 1
    for file in dict.fromkeys(path.expanduser().resolve() for path in args.opencode_export):
        try:
            opencode_writes(json.loads(file.read_text(encoding="utf-8-sig")), None, history)
        except (OSError, ValueError):
            history.gaps["opencode_export_unreadable"] += 1
    return history


@lru_cache(maxsize=8192)
def native_path(text):
    if not text or (os.name != "nt" and isinstance(paths(text), PureWindowsPath)):
        return None
    candidate = Path(text).expanduser()
    return candidate.resolve() if candidate.is_absolute() else None


@lru_cache(maxsize=2048)
def git_root(path):
    if path is None:
        return None
    while not path.is_dir() and path != path.parent:
        path = path.parent
    found = value(path, "rev-parse", "--show-toplevel", optional=True)
    return Path(found).resolve() if found else None


@lru_cache(maxsize=8192)
def project(directory, file=None):
    cwd = native_path(directory)
    output = native_path(file) if file else None
    repo = git_root(output.parent) if output else None
    cwd_repo = git_root(cwd)
    if repo is None and cwd_repo and (not output or output.is_relative_to(cwd_repo)):
        repo = cwd_repo
    if repo:
        identity = git_identity(repo)
    else:
        fallback = (cwd if cwd and (not output or output.is_relative_to(cwd))
                    else output.parent if output else cwd)
        original = str(fallback) if fallback else directory or "unmapped"
        digest = sha256(os.path.normcase(original).encode()).hexdigest()[:10]
        name = fallback.name if fallback else paths(original).name
        identity = f"workspace/{name or 'local'}-{digest}"
    root = repo if repo else fallback
    name = output.relative_to(root).as_posix() if output and root and output.is_relative_to(root) else file
    return identity, name


def local_date(seconds):
    return datetime.fromtimestamp(seconds, SHANGHAI).date()


def event(write):
    return write.tool, write.session, write.event_id


def file_metrics(path, writes):
    # Re-exporting the same hunk must not add churn, even if a copy uses another absolute worktree path.
    distinct = {(event(write), write.hunk): write for write in writes}
    added = sum(sum(bool(hunk.after[i]) for i in hunk.added) for _, hunk in distinct)
    removed = sum(sum(bool(hunk.before[i]) for i in hunk.removed) for _, hunk in distinct)
    return {
        "file": path,
        "is_source": is_source(path),
        "confirmed_created": any(write.created for write in writes),
        "write_events": len({event(write) for write in writes}),
        "unmeasured_write_events": len({event(write) for write in writes if not write.measured}),
        "added_lines": added,
        "removed_lines": removed,
        "tools": " ".join(sorted({write.tool for write in writes})),
    }


def inventory_groups(history, start, end, selected=None):
    sessions = defaultdict(set)
    files = defaultdict(lambda: defaultdict(set))
    for tool, keys in history.sessions.items():
        for key in keys:
            identity, _ = project(history.directories.get((tool, key), ""))
            if selected is None or identity == selected:
                sessions[identity].add((tool, key))
    for file, writes in history.by_path.items():
        for write in writes:
            if start and not start <= local_date(write.completed_at) <= end:
                continue
            identity, name = project(write.directory, file)
            if selected is None or identity == selected:
                files[identity][name].add(write)
    identities = {selected} if selected else set(sessions) | set(files)
    for identity in sorted(identities):
        file_map = files[identity]
        rows = [file_metrics(path, writes) for path, writes in sorted(file_map.items())]
        source = [row for row in rows if row["is_source"]]
        writes = [write for group in file_map.values() for write in group]
        yield identity, {
            "sessions_read": len(sessions[identity]),
            "sessions_with_writes": len({(item.tool, item.session) for item in writes}),
            "write_events": len({event(item) for item in writes}),
            "unmeasured_write_events": len({event(item) for item in writes if not item.measured}),
            "files_touched": len(rows),
            "files_created": sum(row["confirmed_created"] for row in rows),
            "source_files_touched": len(source),
            "source_files_created": sum(row["confirmed_created"] for row in source),
            "source_added_lines": sum(row["added_lines"] for row in source),
            "source_removed_lines": sum(row["removed_lines"] for row in source),
        }, rows


def run(args, input_path, atomic_write):
    from report_html import inventory_html

    period = window(args.start, args.end, optional=True)
    for name in ("qwen_home", "qwen_transcript", "opencode_export", "opencode_db"):
        setattr(args, name, list(map(input_path, getattr(args, name))))
    cwd = Path.cwd()
    selected = None
    if not args.all_projects:
        cwd = input_path(args.repo).resolve() if args.repo else cwd
        repo = git_root(cwd)
        if repo is None:
            raise ValueError("请在 Git 仓库中运行，或指定 --repo <工作副本> / --all。")
        selected = git_identity(repo)
    history = collect_inventory(cwd, args)
    root = root_path(input_path(args.out_root) if args.out_root else None)
    reports = []
    status = "partial" if history.gaps else "ok"
    for identity, counts, rows in inventory_groups(history, args.start, args.end, selected):
        output = run_directory(root, identity, "inventory", period)
        data = {"schema": "ai-lines/inventory/v1", "repository": identity, "status": status, "period": period,
                "metrics": counts, "gaps": dict(history.gaps)}
        files = {"csv": str(output / "files.csv"), "html": str(output / "report.html"),
                 "json": str(output / "report.json")}
        atomic_write(Path(files["csv"]), csv_bytes(FILE_FIELDS, rows))
        atomic_write(Path(files["html"]), inventory_html(data, rows))
        atomic_write(Path(files["json"]), json_bytes({**data, "files": files}))
        reports.append({"repository": identity, "metrics": counts, "files": files})
    result = {"schema": "ai-lines/inventory-index/v1", "status": status, "reports": reports,
              "sessions_read": {tool: len(history.sessions[tool]) for tool in TOOLS}, "gaps": dict(history.gaps)}
    print(json.dumps(result, ensure_ascii=False))
    return 2 if status == "partial" else 0
