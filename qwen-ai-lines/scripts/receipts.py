"""Store portable line ranges in commit trailers and resolve them in a PR."""

from __future__ import annotations

import json
import re
import uuid
from functools import lru_cache
from itertools import groupby

from evidence import compact, ledger, marks_for, project
from git_lines import additions, blob_at, branch, empty_tree, fingerprints, git, origins, revision, tip, value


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
    marker = b"Qwen-Lines-" + uuid.uuid4().hex.encode() + b": insert"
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
    if meta.get(b"ai-agent") != b"Qwen Code" or not KEYS.issubset(meta):
        return None
    expected = f"v1 {parent_tree(repo, sha)} {value(repo, 'rev-parse', sha + '^{tree}')}".encode("ascii")
    if meta[b"ai-snapshot"] != expected:
        return None
    try:
        raw = json.loads(meta[b"ai-line-map"])
        paths = {}
        if not isinstance(raw, dict):
            return None
        for path, pair in raw.items():
            blob, nums = pair
            if not re.fullmatch(r"[a-f0-9]{40}(?:[a-f0-9]{24})?", blob):
                return None
            paths[path] = (blob, tuple(intervals(nums)))
        return paths
    except (ValueError, TypeError):
        return None


def previous_marks(repo, entries, sha, change):
    if change.path not in entries:
        return set()
    blob, spans = entries[change.path]
    if blob_at(repo, sha, change.path) != blob:
        return set()
    tokens = fingerprints(git(repo, "cat-file", "blob", blob))
    if tokens is None:
        return set()
    numbers = {n for a, b in spans for n in range(a, min(b, len(tokens)) + 1)}
    return project(tokens, change.tokens, numbers)


def stamp(repo, message_file):
    message = message_file.read_bytes()
    if not git(repo, "stripspace", "--strip-comments", data=message).strip():
        return
    head = tip(repo)
    mode = value(repo, "config", "--get", "qwenlines.commitmode", optional=True)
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
    ref = branch(repo)
    files = {}
    total = verified = 0
    with ledger(repo) as db:
        for change in additions(repo, base, tree):
            total += len(change.numbers)
            owned = marks_for(db, (ref, head, change.path), change.tokens)
            owned.update(previous_marks(repo, prior, head, change))
            confirmed = owned & change.numbers
            if confirmed:
                files[change.path] = [change.blob, ranges(confirmed)]
                verified += len(confirmed)
    contents = ("Qwen Code", verified, total, f"v1 {base} {tree}", compact(files))
    message_file.write_bytes(trailers(repo, message, contents))


def pr_block(repo, base, head):
    base, head = revision(repo, base), revision(repo, head)
    common = value(repo, "merge-base", base, head)
    total = verified = missing = 0
    for change in additions(repo, common, head):
        total += len(change.numbers)
        for sha, path, number in origins(repo, head, change):
            proof = receipt(repo, sha)
            if proof is None:
                missing += 1
            elif path in proof:
                blob, spans = proof[path]
                if blob_at(repo, sha, path) == blob and any(a <= number <= b for a, b in spans):
                    verified += 1
    ratio = f"{100 * verified / total:.1f}%" if total else "—"
    return (
        f"### AI 代码行数\n\n"
        f"| 指标 | 行数 |\n| --- | ---: |\n"
        f"| Qwen Code 已确认新增 | {verified} |\n"
        f"| PR 最终新增源码 | {total} |\n"
        f"| 来源未确认 | {total - verified} |\n\n"
        f"Qwen Code 占比 **{ratio}**。来源未确认的行中，有 {missing} 行来自缺少有效统计记录的提交。\n\n"
        f"比较范围 `{common[:12]}...{head[:12]}`（共同祖先到 PR 头提交）。"
    )
