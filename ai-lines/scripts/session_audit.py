"""Recover attribution from completed writes before an existing commit."""

from collections import Counter, defaultdict
from pathlib import Path

from git_lines import additions, attribution_dir, fingerprints, git, value
from history_sources import collect
from receipts import parent_tree, ranges


def audit_dir(repo):
    common_dir = Path(value(repo, "rev-parse", "--path-format=absolute", "--git-common-dir"))
    return attribution_dir(common_dir) / "audit"


def unique(tokens, block):
    if not block:
        return None
    hits = [index for index in range(len(tokens) - len(block) + 1)
            if tokens[index] == block[0] and tokens[index:index + len(block)] == block]
    return hits[0] if len(hits) == 1 else None


def hunk_matches(change, before, hunk):
    old = fingerprints("\n".join(hunk.before) + "\n") if hunk.before else []
    new = fingerprints("\n".join(hunk.after) + "\n") if hunk.after else []
    if not new or old is None or before is None:
        return
    if not old:
        if before:
            return
        if change.tokens != new:
            # A freshly created file can still have some lines edited before staging.
            new_counts, final_counts = Counter(new), Counter(change.tokens)
            positions = {token: number for number, token in enumerate(change.tokens, 1)
                         if token and final_counts[token] == 1}
            confirmed = [(offset, positions[new[offset]]) for offset in hunk.added
                         if new_counts[new[offset]] == 1 and new[offset] in positions]
            # Preserve the original relative order when the entire file no longer matches.
            if len(confirmed) >= 2 and [n for _, n in confirmed] == sorted(n for _, n in confirmed):
                yield from ((offset, n) for offset, n in confirmed if n in change.numbers)
            return
        location = 0
    else:
        if unique(before, old) is None:
            return
        location = unique(change.tokens, new)
        if location is None:
            return
        added = set(hunk.added)
        # Require the unchanged context to be present without being introduced by the commit.
        if any(location + offset + 1 in change.numbers for offset in range(len(new)) if offset not in added):
            return
        if all(change.tokens[location + i] in before for i in hunk.added):
            return
    for offset in hunk.added:
        number = location + offset + 1
        if number in change.numbers:
            yield offset, number


def backfill(repo, base, head, options):
    commits = value(repo, "log", "--reverse", "--topo-order", "--format=%H%x09%ct", f"{base}..{head}")
    timeline = [(sha, int(epoch)) for sha, epoch in (line.split("\t") for line in commits.splitlines())]
    summary = {"commits": len(timeline), "matched_commits": 0, "matched_commit_lines": 0,
               "sessions": {}, "gaps": {}}
    if not timeline:
        return {}, summary
    earliest, cutoff = min(t for _, t in timeline), max(t for _, t in timeline) + 1
    lookback = earliest - options.lookback_days * 86400
    roots = {str(repo.resolve()), *options.session_root}
    for item in git(repo, "worktree", "list", "--porcelain", "-z").split(b"\0"):
        if item.startswith(b"worktree "):
            roots.add(item[9:].decode("utf-8", "surrogateescape"))
    history = collect(repo, repo, tuple(sorted(roots, key=lambda path: (-len(path), path))),
                      cutoff, options.opencode_export, options.qwen_transcript, options.exports_only,
                      updated_after=lookback)
    summary["sessions"] = {tool: len(ids) for tool, ids in sorted(history.sessions.items())}
    summary["gaps"] = dict(history.gaps)
    receipts = {}
    consumed = set()
    for sha, timestamp in timeline:
        parent = parent_tree(repo, sha)
        tree = value(repo, "rev-parse", sha + "^{tree}")
        paths = {}
        for change in additions(repo, parent, tree):
            candidates = [write for write in history.by_path.get(change.path, ())
                          if lookback <= write.completed_at <= timestamp]
            if not candidates:
                continue
            before = fingerprints(git(repo, "cat-file", "blob", change.old_blob)) if change.old_blob else []
            matched = defaultdict(set)
            for write in candidates:
                for offset, number in hunk_matches(change, before, write.hunk):
                    claim = (change.path, write, offset)
                    if claim not in consumed:
                        matched[write.tool].add(number)
                        consumed.add(claim)
            if matched:
                paths[change.path] = [change.blob, {tool: ranges(numbers) for tool, numbers in sorted(matched.items())}]
                summary["matched_commit_lines"] += len(set().union(*matched.values()))
        if paths:
            receipts[sha] = {"snapshot": [parent, tree], "lines": paths}
    summary["matched_commits"] = len(receipts)
    return receipts, summary
