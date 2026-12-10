"""Store portable line ranges in commit trailers and resolve them in a PR."""

from __future__ import annotations

import json
import re
import uuid
from functools import lru_cache
from itertools import groupby

from evidence import AGENTS, compact, ledger, marks_after_rename, project_marks
from git_lines import additions, blob_at, branch, empty_tree, fingerprints, git, origins, rename_sources, revision, tip, value


NAMES = ("AI-Agent", "AI-Added-Lines", "Code-Added-Lines", "AI-Snapshot", "AI-Line-Map")
KEYS = {name.lower().encode() for name in NAMES}


def ranges(numbers):
    pieces = []
    for _, group in groupby(enumerate(sorted(numbers)), lambda pair: pair[1] - pair[0]):
        values = [number for _, number in group]
        pieces.append(str(values[0]) if len(values) == 1 else f"{values[0]}-{values[-1]}")
    return ",".join(pieces)


def intervals(text):
    for piece in text.split(","):
        if not re.fullmatch(r"[1-9]\d{0,9}(?:-[1-9]\d{0,9})?", piece):
            raise ValueError("invalid line range")
        start, _, end = piece.partition("-")
        first, last = int(start), int(end or start)
        if first > last:
            raise ValueError("invalid line range")
        yield first, last


def fields(repo, message):
    result = {}
    pairs = git(repo, "interpret-trailers", "--parse", "--no-divider", data=message)
    for line in pairs.splitlines():
        name, _, val = line.partition(b":")
        if name.lower() in KEYS:
            result[name.lower()] = val.strip()
    return result


def trailers(repo, message, contents):
    # Let Git place a temporary trailer around sign-offs, comments and scissors.
    marker = b"AI-Lines-" + uuid.uuid4().hex.encode() + b": insert"
    prepared = git(repo, "interpret-trailers", "--no-divider", "--where=end", "--if-missing=add",
                   "--trailer", marker.decode(), data=message)
    lines = prepared.splitlines(keepends=True)
    end = next(i for i, line in enumerate(lines) if line.rstrip(b"\r\n") == marker)
    start = end
    while start > 0 and lines[start - 1].strip():
        start -= 1
    peers = [line for line in lines[start:end] if line.partition(b":")[0].lower() not in KEYS]
    stamped = [f"{k}: {v}\n".encode("ascii") for k, v in zip(NAMES, contents)]
    return b"".join(lines[:start] + peers + stamped + lines[end + 1:])


def parent_tree(repo, sha):
    return value(repo, "rev-parse", "--verify", sha + "^1^{tree}", optional=True) or empty_tree(repo)


@lru_cache(maxsize=512)
def receipt(repo, sha):
    if not sha:
        return None
    msg = git(repo, "show", "-s", "--format=%B", sha)
    meta = fields(repo, msg)
    if not KEYS.issubset(meta):
        return None
    version, _, snapshot = meta[b"ai-snapshot"].partition(b" ")
    expected = f"{parent_tree(repo, sha)} {value(repo, 'rev-parse', sha + '^{tree}')}".encode("ascii")
    if version not in {b"v1", b"v2"} or snapshot != expected:
        return None
    try:
        if version == b"v1" and meta[b"ai-agent"] != b"Qwen Code":
            return None
        return parse_line_map(json.loads(meta[b"ai-line-map"]), legacy=version == b"v1")
    except (ValueError, TypeError, AttributeError):
        return None


def parse_line_map(raw, *, legacy=False):
    paths = {}
    for path, (blob, agents) in raw.items():
        if not re.fullmatch(r"[a-f0-9]{40}(?:[a-f0-9]{24})?", blob):
            raise ValueError("invalid blob")
        if legacy:
            agents = {"qwen": agents}
        if not isinstance(agents, dict) or agents.keys() - AGENTS.keys():
            raise ValueError("invalid agent attribution")
        paths[path] = (blob, {agent: tuple(intervals(nums)) for agent, nums in agents.items()})
    return paths


def previous_marks(repo, entries, sha, change, previous_path):
    path = previous_path or change.path
    if path not in entries:
        return {}
    blob, by_agent = entries[path]
    if blob_at(repo, sha, path) != blob:
        return {}
    tokens = fingerprints(git(repo, "cat-file", "blob", blob))
    if tokens is None:
        return {}
    marks = {agent: {n for a, b in spans for n in range(a, min(b, len(tokens)) + 1)}
             for agent, spans in by_agent.items()}
    return project_marks(tokens, change.tokens, marks)


def stamp(repo, message_file):
    message = message_file.read_bytes()
    if not git(repo, "stripspace", "--strip-comments", data=message).strip():
        return
    head = tip(repo)
    mode = (value(repo, "config", "--get", "ailines.commitmode", optional=True)
            or value(repo, "config", "--get", "qwenlines.commitmode", optional=True))
    old_msg = git(repo, "show", "-s", "--format=%B", head) if head else b""
    old_meta = fields(repo, old_msg) if old_msg else {}
    # An unchanged annotated message is the usual native --amend --no-edit case.
    copied = bool(old_meta.get(b"ai-snapshot")) and fields(repo, message).get(b"ai-snapshot") == old_meta[b"ai-snapshot"]
    amend = bool(head) and (mode == "amend" or (not mode and copied))
    if amend:
        base = parent_tree(repo, head)
    elif head:
        base = value(repo, "rev-parse", head + "^{tree}")
    else:
        base = empty_tree(repo)
    tree = value(repo, "write-tree")  # Includes Git's alternate index for -a / --only.
    prior = (receipt(repo, head) or {}) if amend else {}
    amended_moves = rename_sources(repo, head, tree) if amend else {}
    ref = branch(repo)
    files = {}
    agents = set()
    total = verified = 0
    with ledger(repo) as db:
        for change in additions(repo, base, tree):
            total += len(change.numbers)
            previous_path = amended_moves.get(change.path) if amend else change.previous_path
            owned = marks_after_rename(db, (ref, head, change.path), change.tokens, previous_path)
            current = set().union(*owned.values())
            for agent, numbers in previous_marks(repo, prior, head, change, previous_path).items():
                owned.setdefault(agent, set()).update(numbers - current)
            confirmed = {agent: numbers & change.numbers for agent, numbers in owned.items()}
            confirmed = {agent: numbers for agent, numbers in confirmed.items() if numbers}
            if confirmed:
                files[change.path] = [change.blob, {agent: ranges(numbers) for agent, numbers in confirmed.items()}]
                verified += len(set().union(*confirmed.values()))
                agents.update(confirmed)
    label = ", ".join(AGENTS[agent] for agent in sorted(agents)) or "Unverified"
    contents = (label, verified, total, f"v2 {base} {tree}", compact(files))
    message_file.write_bytes(trailers(repo, message, contents))
