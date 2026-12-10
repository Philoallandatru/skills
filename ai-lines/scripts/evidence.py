"""Keep successful agent writes in a ledger local to one Git worktree."""

from __future__ import annotations

import json
import re
import sqlite3
from collections import Counter
from contextlib import contextmanager
from difflib import SequenceMatcher
from pathlib import Path

from git_lines import attribution_dir, blob_at, branch, fingerprints, git, line_hash, rename_sources, tip, value
from source_scope import is_source

AGENTS = {"qwen": "Qwen Code", "opencode": "OpenCode"}


def compact(obj):
    return json.dumps(obj, ensure_ascii=True, separators=(",", ":"))


@contextmanager
def ledger(repo):
    directory = attribution_dir(Path(value(repo, "rev-parse", "--absolute-git-dir")))
    directory.mkdir(exist_ok=True)
    db = sqlite3.connect(directory / "writes.sqlite3", timeout=12)
    try:
        with db:
            db.execute("""CREATE TABLE IF NOT EXISTS writes (
                seq INTEGER PRIMARY KEY, branch TEXT, tip TEXT, path TEXT,
                event TEXT, tokens TEXT, marks TEXT, UNIQUE(branch,tip,path,event))""")
            db.execute("BEGIN IMMEDIATE")
            yield db
    finally:
        db.close()


def project(before, after, marked):
    """Move evidence only across unchanged lines with unambiguous ownership."""
    if not marked or before == after:
        return set(marked)
    old_counts, new_counts = Counter(before), Counter(after)
    owned_counts = Counter(before[n - 1] for n in marked)
    mapped = set()
    for a, b, size in SequenceMatcher(None, before, after).get_matching_blocks():
        for offset in range(size):
            token = before[a + offset]
            if (a + offset + 1 in marked and old_counts[token] == new_counts[token]
                    and owned_counts[token] == old_counts[token]):
                mapped.add(b + offset + 1)
    return mapped


def decode_marks(data):
    marks = json.loads(data)
    if isinstance(marks, list):
        return {"qwen": set(marks)} if marks else {}
    return {agent: set(numbers) for agent, numbers in marks.items()}


def project_marks(before, after, marks):
    return {agent: project(before, after, numbers) for agent, numbers in marks.items()}


def reported_additions(patch, before, after):
    """Read Qwen's exact edit positions, including added copies of existing text."""
    pattern = r"^@@ -(\d+)(?:,(\d+))? \+(\d+)(?:,(\d+))? @@"
    old = new = old_end = new_end = 0
    added = set()
    seen_hunk = False
    for row in patch.split("\n"):
        header = re.match(pattern, row)
        if header:
            if (old, new) != (old_end, new_end):
                return None
            old_count, new_count = int(header[2] or 1), int(header[4] or 1)
            a, b = int(header[1]) - bool(old_count), int(header[3]) - bool(new_count)
            if a < old or b < new or before[old:a] != after[new:b]:
                return None
            old, new = a, b
            old_end, new_end = a + old_count, b + new_count
            seen_hunk = True
        elif old < old_end or new < new_end:
            if row.startswith("\\ No newline"):
                continue
            sign = row[:1]
            if sign not in (" ", "+", "-"):
                return None
            token = line_hash(row[1:].encode("utf-8", "surrogateescape"))
            if sign != "+":
                if old >= min(old_end, len(before)) or before[old] != token:
                    return None
                old += 1
            if sign != "-":
                if new >= min(new_end, len(after)) or after[new] != token:
                    return None
                new += 1
                if sign == "+" and token:
                    added.add(new)
    if seen_hunk and (old, new) == (old_end, new_end) and before[old:] == after[new:]:
        return added
    return None


def written_lines(display, before, after):
    reported = reported_additions(display.get("fileDiff") or "", before, after)
    if reported is not None:
        return reported
    seen_before = set(before)
    added = set()
    for tag, _, _, start, stop in SequenceMatcher(None, before, after).get_opcodes():
        if tag in ("replace", "insert"):
            added.update(i + 1 for i in range(start, stop) if after[i] and after[i] not in seen_before)
    return added


def marks_for(db, key, tokens):
    rows = db.execute("""SELECT tokens, marks FROM writes
                      WHERE branch=? AND tip=? AND path=? ORDER BY seq DESC""", key)
    latest = None
    encoded = compact(tokens)
    for saved, marked in rows:
        if saved == encoded:
            return decode_marks(marked)
        if latest is None:
            latest = saved, marked
    if latest is None:
        return {}
    return project_marks(json.loads(latest[0]), tokens, decode_marks(latest[1]))


def marks_after_rename(db, key, tokens, previous_path):
    owned = marks_for(db, key, tokens)
    if previous_path:
        current = set().union(*owned.values())
        for agent, numbers in marks_for(db, (*key[:2], previous_path), tokens).items():
            owned.setdefault(agent, set()).update(numbers - current)
    return owned


def save(db, key, event, tokens, marks):
    db.execute("""INSERT OR IGNORE INTO writes
                  (branch,tip,path,event,tokens,marks) VALUES (?,?,?,?,?,?)""",
               (*key, event, compact(tokens),
                compact({agent: sorted(numbers) for agent, numbers in marks.items() if numbers})))


def capture_qwen(event):
    if event.get("hook_event_name") != "PostToolUse" or event.get("tool_name") not in {
        "edit", "replace", "write_file",
    }:
        return
    args = event.get("tool_input") or {}
    response = event.get("tool_response") or {}
    display = response.get("returnDisplay") if isinstance(response, dict) else None
    if not isinstance(display, dict) or response.get("error"):
        return
    if any(display.get(k) for k in ("fileDiffTruncated", "originalContentTruncated", "newContentTruncated")):
        return
    if "originalContent" not in display or not isinstance(display.get("newContent"), str):
        return
    session, call = event.get("session_id"), event.get("tool_use_id") or event.get("tool_call_id")
    stat = display.get("diffStat") or {}
    mixed = args.get("modified_by_user") or stat.get("user_added_lines") or stat.get("user_removed_lines")
    record("qwen", session, call, event.get("cwd"), args.get("file_path"), display, mixed)


def capture_opencode(event):
    display = {k: event.get(k) for k in ("originalContent", "newContent", "fileDiff")}
    if isinstance(display["newContent"], str):
        record("opencode", event.get("sessionID"), event.get("callID"),
               event.get("cwd"), event.get("filePath"), display, False)


def record(agent, session, call, working_directory, file_path, display, mixed):
    if not session or not call or not file_path or not working_directory:
        return
    cwd = Path(working_directory)
    root = value(cwd, "rev-parse", "--show-toplevel", optional=True)
    if not root:
        return
    repo = Path(root).resolve()
    path = (cwd / file_path).resolve()
    if not path.is_relative_to(repo) or not path.is_file():
        return
    relative = path.relative_to(repo).as_posix()
    if not is_source(relative):
        return
    before = fingerprints(display["originalContent"] or "")
    after = fingerprints(display["newContent"])
    if before is None or after is None:
        return

    key = branch(repo), tip(repo), relative
    with ledger(repo) as db:
        if not path.is_file() or fingerprints(path.read_bytes()) != after:
            return
        ident = compact([agent, session, call])
        old_ident = compact([session, call])  # Rows created by the original Qwen-only hook.
        if db.execute("SELECT 1 FROM writes WHERE branch=? AND tip=? AND path=? AND event=?",
                      (*key, ident)).fetchone() or (agent == "qwen" and db.execute(
                          "SELECT 1 FROM writes WHERE branch=? AND tip=? AND path=? AND event=?",
                          (*key, old_ident)).fetchone()):
            return
        owned = project_marks(before, after, marks_for(db, key, before))
        if not mixed:
            written = written_lines(display, before, after)
            for numbers in owned.values():
                numbers.difference_update(written)
            owned.setdefault(agent, set()).update(written)
        save(db, key, ident, after, owned)


def advance(repo):
    """After a successful commit, carry only outstanding working-tree lines."""
    head = tip(repo)
    ref = branch(repo)
    old = value(repo, "rev-parse", "--verify", "HEAD@{1}", optional=True)
    if not old:
        old = value(repo, "rev-parse", "--verify", "HEAD^1", optional=True)
    if old == head:
        return
    with ledger(repo) as db:
        paths = db.execute("SELECT DISTINCT path FROM writes WHERE branch=? AND tip=?", (ref, old)).fetchall()
        sources = rename_sources(repo, old, head) if paths and old else {}
        destinations = {previous: current for current, previous in sources.items()}
        for path in sorted({destinations.get(path, path) for (path,) in paths}):
            working = repo / path
            if not working.is_file() or working.is_symlink() or not working.resolve().is_relative_to(repo.resolve()):
                continue
            current = fingerprints(working.read_bytes())
            if current is None:
                continue
            pending = marks_after_rename(db, (ref, old, path), current, sources.get(path))
            blob = blob_at(repo, head, path)
            landed = fingerprints(git(repo, "cat-file", "blob", blob)) if blob else []
            # Even an ambiguous duplicate in the commit must not be credited again.
            present = set(landed or ())
            pending = {agent: {n for n in numbers if current[n - 1] not in present}
                       for agent, numbers in pending.items()}
            if any(pending.values()):
                save(db, (ref, head, path), "carry/" + old, current, pending)
        db.execute("DELETE FROM writes WHERE branch=? AND tip=?", (ref, old))
