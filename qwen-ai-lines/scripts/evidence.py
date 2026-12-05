"""Keep successful Qwen writes in a ledger local to one Git worktree."""

from __future__ import annotations

import json
import sqlite3
from collections import Counter
from contextlib import contextmanager
from difflib import SequenceMatcher
from pathlib import Path

from git_lines import blob_at, branch, fingerprints, git, tip, value
from source_scope import is_source


def compact(obj):
    return json.dumps(obj, ensure_ascii=True, separators=(",", ":"))


@contextmanager
def ledger(repo):
    directory = Path(value(repo, "rev-parse", "--absolute-git-dir")) / "qwen-ai-lines"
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


def marks_for(db, key, tokens):
    rows = db.execute("""SELECT tokens, marks FROM writes
                      WHERE branch=? AND tip=? AND path=? ORDER BY seq DESC""", key)
    latest = None
    encoded = compact(tokens)
    for saved, marked in rows:
        if saved == encoded:
            return set(json.loads(marked))
        if latest is None:
            latest = saved, marked
    if latest is None:
        return set()
    return project(json.loads(latest[0]), tokens, set(json.loads(latest[1])))


def save(db, key, event, tokens, marks):
    db.execute("""INSERT OR IGNORE INTO writes
                  (branch,tip,path,event,tokens,marks) VALUES (?,?,?,?,?,?)""",
               (*key, event, compact(tokens), compact(sorted(marks))))


def capture(event):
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
    if not session or not call or not args.get("file_path") or not event.get("cwd"):
        return
    cwd = Path(event["cwd"])
    root = value(cwd, "rev-parse", "--show-toplevel", optional=True)
    if not root:
        return
    repo = Path(root).resolve()
    path = (cwd / args["file_path"]).resolve()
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
    stat = display.get("diffStat") or {}
    mixed = args.get("modified_by_user") or stat.get("user_added_lines") or stat.get("user_removed_lines")
    with ledger(repo) as db:
        if not path.is_file() or fingerprints(path.read_bytes()) != after:
            return
        ident = compact([session, call])
        if db.execute("SELECT 1 FROM writes WHERE branch=? AND tip=? AND path=? AND event=?",
                      (*key, ident)).fetchone():
            return
        owned = project(before, after, marks_for(db, key, before))
        if not mixed:
            seen_before = set(before)
            for tag, _, _, start, stop in SequenceMatcher(None, before, after).get_opcodes():
                if tag in ("replace", "insert"):
                    # If identical text already existed, its origin can be ambiguous.
                    owned.update(i + 1 for i in range(start, stop) if after[i] and after[i] not in seen_before)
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
        for (path,) in paths:
            working = repo / path
            if not working.is_file() or working.is_symlink() or not working.resolve().is_relative_to(repo.resolve()):
                continue
            current = fingerprints(working.read_bytes())
            if current is None:
                continue
            pending = marks_for(db, (ref, old, path), current)
            blob = blob_at(repo, head, path)
            landed = fingerprints(git(repo, "cat-file", "blob", blob)) if blob else []
            # Even an ambiguous duplicate in the commit must not be credited again.
            present = set(landed or ())
            pending = {n for n in pending if current[n - 1] not in present}
            if pending:
                save(db, (ref, head, path), "carry/" + old, current, pending)
        db.execute("DELETE FROM writes WHERE branch=? AND tip=?", (ref, old))
