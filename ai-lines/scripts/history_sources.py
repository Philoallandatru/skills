"""Read completed AI file writes from locally saved session data."""

from __future__ import annotations

import json
import os
import re
import shutil
import sqlite3
import subprocess
from collections import Counter, defaultdict
from contextlib import closing
from dataclasses import dataclass, field
from datetime import datetime
from difflib import unified_diff
from itertools import count, groupby
from pathlib import Path, PurePosixPath, PureWindowsPath
from tempfile import TemporaryFile

HUNK_HEADER = re.compile(r"^@@ -(\d+)(?:,(\d+))? \+(\d+)(?:,(\d+))? @@")
SESSION_ID = re.compile(r"[A-Za-z0-9_][A-Za-z0-9_-]*\Z")
RECORD_LIMIT = 5000


@dataclass(frozen=True)
class Hunk:
    before: tuple[str, ...]
    after: tuple[str, ...]
    added: tuple[int, ...]
    start: int
    old_start: int
    removed: tuple[int, ...]


@dataclass(frozen=True)
class Write:
    tool: str
    completed_at: float
    event_id: str
    hunk: Hunk
    session: str = ""
    directory: str = ""
    created: bool = False
    measured: bool = True
    order: int = field(default=0, compare=False)


@dataclass(frozen=True)
class Move:
    source: str
    destination: str
    completed_at: float


@dataclass
class History:
    inventory: bool = False
    by_path: dict[str, set[Write]] = field(default_factory=lambda: defaultdict(set))
    sessions: dict[str, set[str]] = field(default_factory=lambda: defaultdict(set))
    gaps: Counter[str] = field(default_factory=Counter)
    directories: dict[tuple[str, str], str] = field(default_factory=dict)
    moves: set[Move] = field(default_factory=set)


def code_lines(text: str) -> tuple[str, ...]:
    rows = text.removeprefix("\ufeff").split("\n")
    if rows[-1] == "":
        rows.pop()
    return tuple(row.rstrip(" \t\r") for row in rows)


def hunks(patch: str):
    """Yield only complete unified-diff hunks, validating both line counts."""
    rows = patch.replace("\r\n", "\n").split("\n")
    index = 0
    while index < len(rows):
        header = HUNK_HEADER.match(rows[index])
        index += 1
        if not header:
            continue
        old_start, old_count, new_start, new_count = header.groups()
        old_count = int(old_count) if old_count is not None else 1
        new_count = int(new_count) if new_count is not None else 1
        before, after, added, removed = [], [], [], []
        while index < len(rows) and (len(before) < old_count or len(after) < new_count):
            row = rows[index]
            if row.startswith("\\ No newline"):
                index += 1
                continue
            if not row or row[0] not in " +-":
                break
            sign, text = row[0], row[1:].rstrip(" \t\r")
            if sign == "+":
                added.append(len(after))
            if sign == "-":
                removed.append(len(before))
            if sign != "+":
                before.append(text)
            if sign != "-":
                after.append(text)
            index += 1
        if len(before) == old_count and len(after) == new_count:
            yield Hunk(tuple(before), tuple(after), tuple(added),
                       int(new_start), int(old_start), tuple(removed))


def timestamp(value) -> float | None:
    if isinstance(value, (int, float)) and 0 < value < 10**15:
        return value / 1000 if value > 10**11 else float(value)
    if isinstance(value, str):
        try:
            dt = datetime.fromisoformat(value.replace("Z", "+00:00"))
            return dt.timestamp() if dt.tzinfo is not None else None
        except (ValueError, OverflowError, OSError):
            pass
    return None


def mapping(value) -> dict:
    return value if isinstance(value, dict) else {}


def records(value) -> list:
    return value if isinstance(value, list) else []


def paths(value: str):
    return PureWindowsPath(value) if re.match(r"^(?:[A-Za-z]:|\\\\)", value) else PurePosixPath(value)


def within(value: str | None, roots: tuple[str, ...] | None):
    if not isinstance(value, str) or not value:
        return None
    path = paths(value)
    if not path.is_absolute() or ".." in path.parts:
        return None
    if roots is None:
        return path
    for root in roots:
        root_path = paths(root)
        if type(path) is type(root_path) and path.is_relative_to(root_path):
            return path.relative_to(root_path)
    if os.name == "nt" and isinstance(path, PureWindowsPath) and re.fullmatch(r"[A-Za-z]:", path.drive):
        # Windows transcripts can preserve the short (8.3) checkout path
        # while Git reports the long form of the same directory.
        try:
            resolved = Path(value).resolve()
            for root in roots:
                root_path = paths(root)
                if not isinstance(root_path, PureWindowsPath) or root_path.drive.casefold() != path.drive.casefold():
                    continue
                resolved_root = Path(root).resolve()
                if resolved.is_relative_to(resolved_root):
                    return resolved.relative_to(resolved_root)
        except (OSError, RuntimeError):
            pass
    return None


def project_file(value, cwd, roots: tuple[str, ...] | None) -> str | None:
    if not isinstance(value, str) or not value or "\x00" in value:
        return None
    path = paths(value)
    if path.is_absolute():
        relative = within(value, roots)
    else:
        directory = within(cwd, roots)
        relative = directory / value if directory is not None else None
    if relative is not None and relative.parts and ".." not in relative.parts:
        # A root-relative path must remain relative even when a Windows path
        # is encountered in an export produced on another operating system.
        if (roots is None and relative.is_absolute()) or (not relative.is_absolute() and not relative.drive):
            return relative.as_posix()
    return None


def add_write(history, source, event_id, completed_at, path, patch="", new_file=None, *,
              session="", directory=None, created=False, order=0, snapshots=None):
    if completed_at is None or not path:
        history.gaps[f"{source}_unscoped_write"] += 1
        return
    parts = list(hunks(patch)) if isinstance(patch, str) else []
    if snapshots is not None and all(isinstance(content, str) for content in snapshots):
        before, after = map(code_lines, snapshots)
        if not parts:
            parts = list(hunks("\n".join(unified_diff(before, after, lineterm=""))))
        if not parts and before == after:
            return
    if not parts and isinstance(new_file, str):
        lines = code_lines(new_file)
        parts = [Hunk((), lines, tuple(range(len(lines))), 1, 0, ())]
    if not parts:
        history.gaps[f"{source}_missing_patch"] += 1
    created = created or (history.inventory and isinstance(patch, str) and any(
        line.startswith("new file mode ") or line.rstrip("\r") == "--- /dev/null"
        for line in patch.splitlines()
    ))
    if history.inventory and not parts:
        history.by_path[path].add(Write(source, completed_at, event_id, Hunk((), (), (), 0, 0, ()),
                                        str(session), directory or "", created, measured=False))
    for part in parts:
        if part.added or part.removed or (history.inventory and created):
            write = Write(source, completed_at, event_id, part, str(session),
                          (directory or "") if history.inventory else "", created, order=order)
            history.by_path[path].add(write)


def remember_session(history, tool, session, cwd):
    session = str(session)
    history.sessions[tool].add(session)
    if history.inventory and isinstance(cwd, str) and cwd:
        history.directories[tool, session] = cwd


def opencode_writes(data, roots, history, cwd_hint=None):
    data = mapping(data)
    info = mapping(data.get("info"))
    messages = data.get("messages")
    if not info.get("id") or not isinstance(messages, list):
        history.gaps["opencode_unsupported_export"] += 1
        return
    location = mapping(info.get("location"))
    cwd = info.get("directory") or location.get("directory") or cwd_hint
    if cwd and within(cwd, roots) is None:
        history.gaps["opencode_outside_repo"] += 1
        return
    remember_session(history, "opencode", info["id"], cwd)
    ordinals = count()
    for item in messages:
        item = mapping(item)
        message = mapping(item.get("info")) or item
        if message.get("role", message.get("type")) != "assistant":
            continue
        for raw in records(item.get("parts")) or records(message.get("content")):
            order = next(ordinals)
            part = mapping(raw)
            tool = part.get("tool") or part.get("name")
            state = mapping(part.get("state"))
            if part.get("type") != "tool" or state.get("status") != "completed":
                continue
            if tool not in ("write", "edit", "apply_patch", "patch"):
                continue
            meta = mapping(state.get("metadata"))
            params = mapping(state.get("input"))
            time = mapping(state.get("time")) or mapping(part.get("time"))
            completed = timestamp(time.get("end") or time.get("completed"))
            if completed is None:
                completed = timestamp(mapping(message.get("time")).get("completed"))
            event_id = str(part.get("callID") or part.get("id") or "")
            if not event_id or params.get("redacted") or meta.get("redacted"):
                history.gaps["opencode_redacted_or_unidentified"] += 1
                continue
            if tool in ("apply_patch", "patch"):
                files = records(meta.get("files"))
                if not files:
                    history.gaps["opencode_missing_patch"] += 1
                for raw_file in files:
                    file = mapping(raw_file)
                    source = project_file(file.get("filePath"), cwd, roots)
                    destination = project_file(file.get("movePath"), cwd, roots)
                    patch = file.get("patch") or file.get("diff")
                    if source and destination and source != destination and completed is not None:
                        history.moves.add(Move(source, destination, completed))
                        if not patch and file.get("type") == "move":
                            continue
                    path = destination or source
                    add_write(history, "opencode", event_id, completed, path,
                              patch, session=info["id"], directory=cwd, order=order,
                              created=file.get("type") in ("add", "create"),
                              snapshots=(file.get("before"), file.get("after")))
                continue
            filediff = mapping(meta.get("filediff"))
            path = project_file(
                filediff.get("file") or meta.get("filepath") or params.get("filePath") or params.get("path"),
                cwd, roots,
            )
            new_content = params.get("content") if tool == "write" and meta.get("exists") is False else None
            add_write(history, "opencode", event_id, completed, path,
                      filediff.get("patch") or meta.get("diff"), new_content,
                      session=info["id"], directory=cwd, order=order,
                      snapshots=(filediff.get("before"), filediff.get("after")),
                      created=tool == "write" and meta.get("exists") is False)


def qwen_writes(file: Path, roots, history, cwd_hint=None):
    calls = {}
    directories = {}
    valid = False
    with file.open("rb") as transcript:
        for order, line in enumerate(transcript):
            if not line.strip():
                continue
            try:
                entry = mapping(json.loads(line.decode("utf-8-sig" if order == 0 else "utf-8")))
            except (json.JSONDecodeError, UnicodeDecodeError):
                history.gaps["qwen_invalid_record"] += 1
                continue
            session = entry.get("sessionId")
            if not session:
                continue
            session = str(session)
            cwd = entry.get("cwd") or directories.get(session) or cwd_hint
            if cwd:
                directories[session] = cwd
            valid = True
            if cwd and within(cwd, roots) is None:
                continue
            remember_session(history, "qwen", session, cwd)
            parts = records(mapping(entry.get("message")).get("parts"))
            if entry.get("type") == "assistant":
                for raw in parts:
                    call = mapping(mapping(raw).get("functionCall"))
                    if call.get("id"):
                        calls[(session, str(call["id"]))] = (call, cwd)
                continue
            if entry.get("type") != "tool_result":
                continue
            result = mapping(entry.get("toolCallResult"))
            if result.get("status") != "success" or result.get("error") or result.get("errorType"):
                continue
            call_id = str(result.get("callId") or "")
            call, call_cwd = calls.get((session, call_id), ({}, None))
            name = call.get("name") or result.get("name")
            display = mapping(result.get("resultDisplay"))
            if name not in ("edit", "write_file", "replace"):
                if not name and display.get("fileDiff"):
                    history.gaps["qwen_unpaired_write"] += 1
                continue
            params = mapping(call.get("args")) or mapping(result.get("args"))
            if not call_id:
                history.gaps["qwen_unpaired_write"] += 1
                continue
            stat = mapping(display.get("diffStat"))
            if params.get("modified_by_user") or stat.get("user_added_lines") or stat.get("user_removed_lines"):
                history.gaps["qwen_mixed_write"] += 1
                continue
            if display.get("fileDiffTruncated"):
                history.gaps["qwen_truncated_patch"] += 1
            path = project_file(params.get("file_path") or display.get("filePath"), call_cwd or cwd, roots)
            created = display.get("isNewFile") is True
            old = display.get("originalContent")
            new = display.get("newContent")
            patch = display.get("fileDiff")
            if display.get("fileDiffTruncated") and isinstance(new, str) and (isinstance(old, str) or created):
                patch = None  # The complete snapshots also recover hunks omitted from the truncated patch.
            add_write(history, "qwen", call_id, timestamp(entry.get("timestamp")),
                      path, patch, new_file=new if created else None, session=session, directory=call_cwd or cwd,
                      created=created, order=order, snapshots=(old, new))
    if not valid:
        history.gaps["qwen_unsupported_transcript"] += 1


def local_command(program, args, directory):
    """Capture raw output without printing it or creating a persistent export."""
    with TemporaryFile() as standard_output:
        try:
            result = subprocess.run(
                [program, *args], cwd=directory, stdin=subprocess.DEVNULL,
                stdout=standard_output, stderr=subprocess.DEVNULL, timeout=60,
                check=False,
            )
        except (OSError, subprocess.TimeoutExpired):
            return None
        if result.returncode != 0:
            return None
        standard_output.seek(0)
        return standard_output.read().decode("utf-8-sig", errors="replace")


def discover_opencode(repo, roots, cutoff, history, updated_after=None, *, limit=RECORD_LIMIT):
    program = shutil.which("opencode")
    if not program:
        history.gaps["opencode_cli_unavailable"] += 1
        return
    version = local_command(program, ["--version"], repo) or ""
    major = re.search(r"\b(\d+)\.\d+\.\d+\b", version)
    v1 = major is not None and major[1] == "1"
    prefix = ["--pure"] if v1 else []
    list_args = ["session", "list", "--format", "json"]
    if limit is not None:
        list_args.extend(("--max-count", str(limit)))
    listing = local_command(program, [*prefix, *list_args], repo)
    if listing is None and prefix:
        prefix = []
        listing = local_command(program, list_args, repo)
    if listing is None:
        history.gaps["opencode_list_failed"] += 1
        return
    try:
        entries = records(json.loads(listing or "[]"))
    except json.JSONDecodeError:
        history.gaps["opencode_list_failed"] += 1
        return
    if limit is not None and len(entries) >= limit:
        history.gaps["opencode_list_limit"] += 1
    for raw in entries:
        session = mapping(raw)
        cwd = session.get("directory") or mapping(session.get("location")).get("directory")
        sid = session.get("id")
        created = timestamp(session.get("created") or mapping(session.get("time")).get("created"))
        updated = timestamp(session.get("updated") or mapping(session.get("time")).get("updated"))
        if not isinstance(sid, str) or not SESSION_ID.fullmatch(sid):
            continue
        if within(cwd, roots) is None or (created and created >= cutoff):
            continue
        if updated_after is not None and updated is not None and updated < updated_after:
            continue
        export = ["export", sid] if v1 else ["session", "export", sid]
        payload = local_command(program, [*prefix, *export], repo)
        try:
            data = json.loads(payload or "null")
        except json.JSONDecodeError:
            data = None
        if not data:
            history.gaps["opencode_export_failed"] += 1
            continue
        opencode_writes(data, roots, history, cwd_hint=cwd)


def discover_qwen(directories, roots, cutoff, history, updated_after=None):
    program = shutil.which("qwen")
    if not program:
        history.gaps["qwen_cli_unavailable"] += 1
        return
    seen = set()
    for directory in directories:
        listing = local_command(program, ["sessions", "list", "--json", "--limit", str(RECORD_LIMIT)], directory)
        if listing is None:
            history.gaps["qwen_list_failed"] += 1
            continue
        lines = listing.splitlines()
        if len(lines) >= RECORD_LIMIT:
            history.gaps["qwen_list_limit"] += 1
        for line in lines:
            try:
                data = mapping(json.loads(line))
            except json.JSONDecodeError:
                history.gaps["qwen_list_record_unreadable"] += 1
                continue
            cwd = data.get("cwd")
            first = timestamp(data.get("startTime"))
            updated = timestamp(data.get("mtime"))
            file = data.get("filePath")
            if not isinstance(file, str) or within(cwd, roots) is None or (first and first >= cutoff):
                continue
            if updated_after is not None and updated is not None and updated < updated_after:
                continue
            try:
                transcript = Path(file).resolve()
                if transcript in seen:
                    continue
                seen.add(transcript)
                qwen_writes(transcript, roots, history, cwd_hint=cwd)
            except (OSError, UnicodeError, RuntimeError):
                history.gaps["qwen_read_failed"] += 1


def qwen_files(roots):
    for root in roots:
        yield from root.expanduser().glob("projects/*/chats/**/*.jsonl")


def opencode_database(cwd):
    program = shutil.which("opencode")
    if program:
        path = (local_command(program, ["--pure", "db", "path"], cwd) or "").strip()
        if path and Path(path).is_absolute():
            return Path(path) if Path(path).is_file() else None
    configured = os.environ.get("OPENCODE_DB")
    if configured:
        candidate = Path(configured).expanduser()
        return candidate if candidate.is_absolute() and candidate.is_file() else None
    data_home = Path(os.environ.get("XDG_DATA_HOME") or Path.home() / ".local" / "share")
    candidate = data_home / "opencode" / "opencode.db"
    return candidate if candidate.is_file() else None


def read_opencode_db(database, history, roots=None):
    # Read a SQLite snapshot without loading prompts, assistant text, or credentials.
    uri = database.expanduser().resolve().as_uri() + "?mode=ro"
    with closing(sqlite3.connect(uri, uri=True, timeout=5)) as connection:
        connection.execute("BEGIN")
        for sid, directory in connection.execute("SELECT id, directory FROM session"):
            if roots is None or within(directory, roots) is not None:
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
            if roots is not None and within(directory, roots) is None:
                continue
            messages = []
            for _, _, message, part_id, raw in parts:
                part = json.loads(raw)
                part.setdefault("id", part_id)
                messages.append({"info": json.loads(message), "parts": [part]})
            opencode_writes({"info": {"id": sid, "directory": directory}, "messages": messages}, roots, history)


def collect(repo, roots, cutoff, opencode_files, transcripts, exports_only, *, updated_after=None,
            qwen_homes=(), opencode_databases=()) -> History:
    history = History()
    database = opencode_database(repo) if not exports_only else None
    databases = dict.fromkeys([*opencode_databases, *([database] if database else [])])
    read_default_db = False
    for file in databases:
        try:
            read_opencode_db(file, history, roots)
            read_default_db |= file == database
        except (sqlite3.Error, OSError, ValueError):
            history.gaps["opencode_database_unreadable"] += 1
    if not exports_only and not read_default_db:
        discover_opencode(repo, roots, cutoff, history, updated_after, limit=None)

    homes = list(qwen_homes)
    for home in qwen_homes:
        if not home.expanduser().is_dir():
            history.gaps["qwen_home_unavailable"] += 1
    if not exports_only:
        homes.append(Path(os.environ.get("QWEN_HOME") or Path.home() / ".qwen"))
    local_transcripts = list(qwen_files(dict.fromkeys(homes)))
    if not exports_only and not local_transcripts:
        directories = {repo.resolve()}
        directories.update(Path(root).resolve() for root in roots
                           if Path(root).is_absolute() and Path(root).is_dir())
        discover_qwen(sorted(directories), roots, cutoff, history, updated_after)
    for file in opencode_files:
        try:
            data = json.loads(file.read_text(encoding="utf-8-sig"))
            opencode_writes(data, roots, history)
        except (OSError, ValueError):
            history.gaps["opencode_export_unreadable"] += 1
    for file in dict.fromkeys([*transcripts, *local_transcripts]):
        try:
            qwen_writes(file, roots, history)
        except (OSError, UnicodeError):
            history.gaps["qwen_read_failed"] += 1
    return history
