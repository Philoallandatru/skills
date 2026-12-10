"""Read eligible added lines and their originating commits from Git objects."""

from __future__ import annotations

import ast
import hashlib
import os
import re
import subprocess
from dataclasses import dataclass
from functools import lru_cache
from pathlib import Path

from source_scope import is_source

COMMAND = "ai-lines"
LEGACY_NAME = "qwen-ai-lines"


def attribution_dir(git_dir):
    directory = git_dir / COMMAND
    legacy = git_dir / LEGACY_NAME
    return legacy if legacy.is_dir() and not directory.exists() else directory


def git(repo, *args, data=None, optional=False):
    result = subprocess.run(
        ["git", "--literal-pathspecs", "-C", str(repo), *args],
        input=data, capture_output=True,
    )
    if result.returncode:
        if optional:
            return b""
        raise ValueError(result.stderr.decode("utf-8", "replace").strip() or f"git {args[0]} failed")
    return result.stdout


def value(repo, *args, **kwargs):
    return os.fsdecode(git(repo, *args, **kwargs)).rstrip("\r\n")


def revision(repo, ref):
    return value(repo, "rev-parse", "--verify", "--end-of-options", ref + "^{commit}")


def empty_tree(repo):
    return value(repo, "hash-object", "-w", "-t", "tree", "--stdin", data=b"")


def tip(repo):
    return value(repo, "rev-parse", "--verify", "HEAD", optional=True)


def branch(repo):
    return value(repo, "symbolic-ref", "-q", "HEAD", optional=True) or "detached"


def line_hash(row):
    line = row.rstrip(b" \t\r")
    return hashlib.sha256(line).hexdigest() if line else ""


def fingerprints(content):
    if isinstance(content, str):
        content = content.encode("utf-8", "surrogateescape")
    if b"\0" in content:
        return None
    lines = content.removeprefix(b"\xef\xbb\xbf").split(b"\n")
    if lines[-1] == b"":
        lines.pop()
    return [line_hash(row) for row in lines]


@dataclass
class Addition:
    path: str
    old_blob: str
    blob: str
    tokens: list[str]
    numbers: set[int]  # One-based positions in the new blob.
    previous_path: str | None = None


HUNK = re.compile(rb"^@@ -\d+(?:,\d+)? \+(\d+)(?:,(\d+))? @@")


def file_changes(repo, base, tree):
    raw = git(repo, "diff", "--raw", "--no-abbrev", "-z", "--find-renames",
              "--ignore-submodules=all", base, tree, "--")
    fields = iter(raw.split(b"\0"))
    for header in fields:
        if not header:
            break
        old_mode, mode, old, new, status = header[1:].decode("ascii").split()
        path = os.fsdecode(next(fields))
        previous_path = path if status.startswith("R") else None
        if status.startswith(("R", "C")):
            path = os.fsdecode(next(fields))
        yield old_mode, mode, old, new, path, previous_path


def rename_sources(repo, base, tree):
    """Map a renamed destination to its source in the older snapshot."""
    return {path: previous_path for old_mode, mode, _, _, path, previous_path in file_changes(repo, base, tree)
            if previous_path and old_mode in ("100644", "100755") and mode in ("100644", "100755")}


def additions(repo, base, tree):
    for old_mode, mode, old, new, path, previous_path in file_changes(repo, base, tree):
        if mode not in ("100644", "100755") or new == old or not is_source(path):
            continue
        tokens = fingerprints(git(repo, "cat-file", "blob", new))
        if not tokens:
            continue
        if old_mode in ("100644", "100755"):
            patch = git(repo, "diff", "--no-color", "--no-ext-diff", "--no-textconv",
                        "--ignore-space-at-eol", "--unified=0", "--no-indent-heuristic",
                        "--diff-algorithm=myers", old, new)
            numbers = set()
            for line in patch.split(b"\n"):
                match = HUNK.match(line)
                if match:
                    start = int(match[1])
                    numbers.update(range(start, start + int(match[2] or b"1")))
        else:
            numbers = set(range(1, len(tokens) + 1))
        numbers = {n for n in numbers if tokens[n - 1]}
        if numbers:
            yield Addition(path, old if old_mode in ("100644", "100755") else "", new, tokens, numbers, previous_path)


@lru_cache(maxsize=512)
def blob_at(repo, rev, path):
    return value(repo, "rev-parse", "--verify", "--end-of-options", f"{rev}:{path}", optional=True)


def origins(repo, rev, change):
    raw = git(repo, "-c", "core.quotePath=true", "blame", "--incremental",
              rev, "--", change.path)
    for line in raw.split(b"\n"):
        header = re.fullmatch(rb"([a-f0-9]{40,64}) (\d+) (\d+) (\d+)", line)
        if header:
            sha = header[1].decode("ascii")
            origin, final, count = map(int, header.groups()[1:])
        elif line.startswith(b"filename "):
            name = line[9:]
            if name.startswith(b'"'):
                name = ast.literal_eval("b" + name.decode("ascii"))
            for offset in range(count):
                if final + offset in change.numbers:
                    yield final + offset, sha, os.fsdecode(name), origin + offset
