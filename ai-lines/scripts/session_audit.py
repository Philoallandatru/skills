"""Recover attribution from completed writes before an existing commit."""

from collections import Counter, defaultdict
from difflib import SequenceMatcher
from pathlib import Path

from git_lines import additions, attribution_dir, blob_at, fingerprints, git, value
from history_sources import collect
from receipts import parent_tree, ranges


def audit_dir(repo):
    common_dir = Path(value(repo, "rev-parse", "--path-format=absolute", "--git-common-dir"))
    return attribution_dir(common_dir) / "audit"


def unique(tokens, block):
    found = None
    for index in range(len(tokens) - len(block) + 1):
        if tokens[index] == block[0] and tokens[index:index + len(block)] == block:
            if found is not None:
                return None
            found = index
    return found


def aligned(before, after):
    """Map surviving positions, using matching context to disambiguate repeated text."""
    if before == after:
        return {i: i for i in range(len(before))}
    old_counts, new_counts = Counter(before), Counter(after)
    matches = {}
    for a, b, size in SequenceMatcher(None, before, after, autojunk=len(after) > 1000).get_matching_blocks():
        anchors = [offset for offset in range(size) if before[a + offset]
                   and old_counts[before[a + offset]] == new_counts[before[a + offset]] == 1]
        if anchors:
            matches.update((a + offset, b + offset) for offset in anchors)
            matches.update((a + offset, b + offset) for offset in range(anchors[0] + 1, anchors[-1])
                           if old_counts[before[a + offset]] == new_counts[before[a + offset]])
    return matches


def hunk_tokens(lines):
    return fingerprints("\n".join(lines) + "\n") if lines else []


def independent_matches(before, change, write, old, new, carried):
    """Use Git context when other writes prevent replaying this hunk in place."""
    if not new or not write.hunk.added:
        return
    location = unique(change.tokens, new)
    if location is None:
        return
    added = set(write.hunk.added)
    retained = [offset for offset in range(len(new)) if offset not in added]
    if old and unique(before, old) is not None:
        if any(location + offset + 1 in change.numbers for offset in retained):
            return
    else:
        anchors = [offset for offset in retained if new[offset] and location + offset in carried
                   and location + offset + 1 not in change.numbers]
        if not anchors:
            return
        added = {offset for offset in added if anchors[0] < offset < anchors[-1]}
    for offset in added:
        number = location + offset + 1
        if number in change.numbers:
            yield offset, number


def match_writes(change, before, candidates, *, use_positions=True):
    working = before.copy()
    ownership = [None] * len(working)
    unresolved = []
    used_positions = False
    for path, write in candidates:
        hunk = write.hunk
        old, new = hunk_tokens(hunk.before), hunk_tokens(hunk.after)
        if old is None or new is None:
            continue
        start = unique(working, old) if old else (0 if not working and hunk.old_start == 0 else None)
        if start is None:
            location = hunk.old_start - 1 if old else hunk.old_start
            if not use_positions or not 0 <= location <= len(working) or working[location:location + len(old)] != old:
                unresolved.append((path, write, old, new))
                continue
            start = location
            used_positions = True
        removed = set(hunk.removed)
        surviving = iter(ownership[start + i] for i in range(len(old)) if i not in removed)
        added = set(hunk.added)
        ownership[start:start + len(old)] = [(path, write, i) if i in added else next(surviving)
                                              for i in range(len(new))]
        working[start:start + len(old)] = new

    if used_positions and working != change.tokens:
        # An isolated line number without contextual anchors only proves an exact replay.
        return match_writes(change, before, candidates, use_positions=False)
    positions = aligned(working, change.tokens)
    matches = {}
    # On a partially rewritten new file require more than one matching source line.
    if before or working == change.tokens or sum(bool(working[i]) for i in positions) >= 2:
        matches = {target + 1: ownership[source] for source, target in positions.items()
                   if ownership[source] and target + 1 in change.numbers}
    independent = defaultdict(set)
    carried = set(aligned(before, change.tokens).values()) if unresolved else set()
    for path, write, old, new in unresolved:
        for offset, number in independent_matches(before, change, write, old, new, carried):
            independent[number].add((path, write, offset))
    for number, claims in independent.items():
        if number not in matches and len(claims) == 1:
            matches[number] = next(iter(claims))
    return matches


def evidence_paths(repo, tree, change, moves, declared, lower, timestamp):
    paths = [change.path]
    while True:
        predecessors = {move.source for move in moves.get(paths[-1], ())
                        if (lower is None or lower <= move.completed_at)
                        and move.completed_at < timestamp + 1
                        and move.source not in paths and not blob_at(repo, tree, move.source)}
        if not predecessors and (not change.previous_path or len(paths) > 1):
            source = declared.get(paths[-1])
            if source and source not in paths and not blob_at(repo, tree, source):
                predecessors.add(source)
        if len(predecessors) != 1:
            break
        paths.append(predecessors.pop())
    if change.previous_path and change.previous_path not in paths:
        paths.append(change.previous_path)
    return paths


def backfill(repo, base, head, options):
    commits = value(repo, "log", "--reverse", "--topo-order", "--format=%H%x09%ct", f"{base}..{head}")
    timeline = [(sha, int(epoch)) for sha, epoch in (line.split("\t") for line in commits.splitlines())]
    summary = {"commits": len(timeline), "matched_commits": 0, "matched_commit_lines": 0,
               "eligible_commit_lines": 0, "unmatched_commit_lines": 0,
               "candidate_write_hunks": 0, "unmatched_write_hunks": 0,
               "lookback_days": options.lookback_days, "sessions": {}, "gaps": {}}
    if options.rename:
        summary["declared_renames"] = options.rename
    if not timeline:
        return {}, summary
    earliest, cutoff = min(t for _, t in timeline), max(t for _, t in timeline) + 1
    lookback = earliest - options.lookback_days * 86400 if options.lookback_days is not None else None
    roots = {str(repo.resolve()), *options.session_root}
    for item in git(repo, "worktree", "list", "--porcelain", "-z").split(b"\0"):
        if item.startswith(b"worktree "):
            roots.add(item[9:].decode("utf-8", "surrogateescape"))
    history = collect(repo, tuple(sorted(roots, key=lambda path: (-len(path), path))),
                      cutoff, options.opencode_export, options.qwen_transcript, options.exports_only,
                      updated_after=lookback, qwen_homes=options.qwen_home, opencode_databases=options.opencode_db)
    summary["sessions"] = {tool: len(ids) for tool, ids in sorted(history.sessions.items())}
    moves = defaultdict(list)
    for move in history.moves:
        moves[move.destination].append(move)
    receipts = {}
    consumed = set()
    considered = set()
    folded = defaultdict(set)
    if value(repo, "config", "--bool", "--get", "core.ignorecase", optional=True) == "true":
        for path in history.by_path:
            folded[path.casefold()].add(path)
    for sha, timestamp in timeline:
        parent = parent_tree(repo, sha)
        tree = value(repo, "rev-parse", sha + "^{tree}")
        paths = {}
        for change in additions(repo, parent, tree):
            summary["eligible_commit_lines"] += len(change.numbers)
            aliases = evidence_paths(repo, tree, change, moves, options.rename, lookback, timestamp)
            logged = {path for alias in aliases for path in (folded.get(alias.casefold(), ()) or (alias,))
                      if len(folded.get(alias.casefold(), ())) <= 1 or path == alias}
            candidates = [(path, write) for path in logged for write in history.by_path.get(path, ())
                          if write.completed_at < timestamp + 1 and (lookback is None or lookback <= write.completed_at)]
            if not candidates:
                continue
            candidates.sort(key=lambda item: (item[1].completed_at, item[1].tool, item[1].session, item[1].order,
                                              item[1].event_id, -item[1].hunk.old_start, item[0]))
            source_blob = change.old_blob or (blob_at(repo, parent, aliases[-1]) if len(aliases) > 1 else "")
            before = fingerprints(git(repo, "cat-file", "blob", source_blob, optional=True)) if source_blob else []
            if before is None:
                continue
            considered.update((path, write) for path, write in candidates if write.hunk.added)
            matched = defaultdict(set)
            for number, claim in match_writes(change, before, candidates).items():
                if claim not in consumed:
                    matched[claim[1].tool].add(number)
                    consumed.add(claim)
            if matched:
                paths[change.path] = [change.blob, {tool: ranges(numbers) for tool, numbers in sorted(matched.items())}]
                summary["matched_commit_lines"] += len(set().union(*matched.values()))
        if paths:
            receipts[sha] = {"snapshot": [parent, tree], "lines": paths}
            if options.rename:
                receipts[sha]["declared_renames"] = options.rename
    summary["matched_commits"] = len(receipts)
    summary["unmatched_commit_lines"] = summary["eligible_commit_lines"] - summary["matched_commit_lines"]
    summary["candidate_write_hunks"] = len(considered)
    summary["unmatched_write_hunks"] = len(considered - {(path, write) for path, write, _ in consumed})
    summary["gaps"] = dict(sorted(history.gaps.items()))
    return receipts, summary
