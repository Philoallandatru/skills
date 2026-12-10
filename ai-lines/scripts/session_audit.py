"""Recover attribution from completed writes before an existing commit."""

from collections import Counter, defaultdict
from difflib import SequenceMatcher
from pathlib import Path

from git_lines import additions, attribution_dir, blob_at, fingerprints, git, value
from history_sources import collect
from receipts import parent_tree, ranges

AUDIT_REVISION = 2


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
    # SequenceMatcher preserves order. Recover moved text with unique identities
    # when the content is a permutation or a neighboring line moved with it.
    targets = {token: j for j, token in enumerate(after) if token and new_counts[token] == 1}
    permutation = old_counts == new_counts
    for i, token in enumerate(before):
        if i in matches or old_counts[token] != 1 or token not in targets:
            continue
        j = targets[token]
        same_neighbor = any(0 <= i + d < len(before) and 0 <= j + d < len(after)
                            and before[i + d] and before[i + d] == after[j + d] for d in (-1, 1))
        if permutation or same_neighbor:
            matches[i] = j
    return matches


def hunk_tokens(lines):
    return fingerprints("\n".join(lines) + "\n") if lines else []


def independent_matches(before, change, write, old, new, carried):
    """Use Git context when other writes prevent replaying this hunk in place."""
    if not new or not write.hunk.added:
        return
    added = set(write.hunk.added)
    retained = [offset for offset in range(len(new)) if offset not in added]
    location = unique(change.tokens, new)
    if location is not None and old and unique(before, old) is not None:
        if any(location + offset + 1 in change.numbers for offset in retained):
            return
        positions = {offset: location + offset for offset in added}
    else:
        positions = aligned(new, change.tokens)
        if not old and write.hunk.old_start == 0 and before:
            # The parent can already contain a staged subset of this creation.
            # Require its nonblank text to appear in order in the recorded write.
            prior = aligned(before, new)
            parent_offsets = [i for i, token in enumerate(before) if token]
            if not parent_offsets or any(i not in prior for i in parent_offsets):
                return
            offsets = [prior[i] for i in parent_offsets]
            if offsets != sorted(offsets) or not any(positions.get(i) in carried for i in offsets):
                return
        else:
            anchors = [(offset, positions[offset]) for offset in retained if offset in positions
                       and new[offset] and positions[offset] in carried
                       and positions[offset] + 1 not in change.numbers]
            added = {offset for offset in added if offset in positions and any(
                left < offset < right and actual_left < positions[offset] < actual_right
                for (left, actual_left), (right, actual_right) in zip(anchors, anchors[1:])
            )}
    for offset in added & positions.keys():
        position = positions[offset] + 1
        if position in change.numbers:
            yield offset, position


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


def latest_deletion(repo, ancestor, path):
    """Find the most recent path removal in this commit's first-parent history."""
    if not ancestor:
        return None
    raw = value(repo, "log", "-1", "--first-parent", "--no-renames", "--diff-filter=D",
                "--format=%ct", ancestor, "--", path)
    return int(raw) if raw else None


def write_order(item):
    path, write = item
    return (write.completed_at, write.tool, write.session, write.order, write.event_id, -write.hunk.old_start, path)


def backfill(repo, base, head, options):
    commits = value(repo, "log", "--reverse", "--topo-order", "--format=%H%x09%ct%x09%P", f"{base}..{head}")
    timeline = [(sha, int(epoch), parents.split(" ")[0])
                for sha, epoch, parents in (line.split("\t") for line in commits.splitlines())]
    summary = {"commits": len(timeline), "matched_commits": 0, "matched_commit_lines": 0,
               "eligible_commit_lines": 0, "unmatched_commit_lines": 0,
               "candidate_write_hunks": 0, "unmatched_write_hunks": 0, "stale_write_hunks": 0,
               "lookback_days": options.lookback_days, "sessions": {}, "gaps": {}}
    if options.rename:
        summary["declared_renames"] = options.rename
    if not timeline:
        return {}, summary
    earliest, cutoff = min(t for _, t, _ in timeline), max(t for _, t, _ in timeline) + 1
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
    stale = set()
    folded = defaultdict(set)
    if value(repo, "config", "--bool", "--get", "core.ignorecase", optional=True) == "true":
        for path in history.by_path:
            folded[path.casefold()].add(path)
    for sha, timestamp, ancestor in timeline:
        parent = parent_tree(repo, sha)
        tree = value(repo, "rev-parse", sha + "^{tree}")
        paths = {}
        legacy_exclusions = {}
        for change in additions(repo, parent, tree):
            summary["eligible_commit_lines"] += len(change.numbers)
            aliases = evidence_paths(repo, tree, change, moves, options.rename, lookback, timestamp)
            logged = {}
            for alias in aliases:
                alternates = folded.get(alias.casefold(), ())
                path = next(iter(alternates)) if len(alternates) == 1 else alias
                logged.setdefault(path, alias)
            candidates = []
            rejected = []
            for path, alias in logged.items():
                writes = [write for write in history.by_path.get(path, ()) if write.completed_at < timestamp + 1]
                if not writes:
                    continue
                removed_at = latest_deletion(repo, ancestor, alias)
                for write in writes:
                    if removed_at is not None and write.completed_at < removed_at + 1:
                        rejected.append((path, write))
                        if write.hunk.added:
                            stale.add((path, write))
                    elif lookback is None or lookback <= write.completed_at:
                        candidates.append((path, write))
            if not candidates and not rejected:
                continue
            source_blob = change.old_blob or (blob_at(repo, parent, aliases[-1]) if len(aliases) > 1 else "")
            before = fingerprints(git(repo, "cat-file", "blob", source_blob, optional=True)) if source_blob else []
            if before is None:
                continue
            if rejected:
                excluded = defaultdict(set)
                for number, (_, write, _) in match_writes(change, before, sorted(rejected, key=write_order)).items():
                    excluded[write.tool].add(number)
                if excluded:
                    legacy_exclusions[change.path] = [change.blob, {tool: ranges(numbers) for tool, numbers in excluded.items()}]
            candidates.sort(key=write_order)
            considered.update((path, write) for path, write in candidates if write.hunk.added)
            matched = defaultdict(set)
            for number, claim in match_writes(change, before, candidates).items():
                if claim not in consumed:
                    matched[claim[1].tool].add(number)
                    consumed.add(claim)
            if matched:
                paths[change.path] = [change.blob, {tool: ranges(numbers) for tool, numbers in sorted(matched.items())}]
                summary["matched_commit_lines"] += len(set().union(*matched.values()))
        if paths or legacy_exclusions:
            receipts[sha] = {"snapshot": [parent, tree], "lines": paths, "audit_revision": AUDIT_REVISION}
            if legacy_exclusions:
                receipts[sha]["legacy_exclusions"] = legacy_exclusions
            if options.rename:
                receipts[sha]["declared_renames"] = options.rename
    summary["matched_commits"] = sum(bool(record["lines"]) for record in receipts.values())
    summary["unmatched_commit_lines"] = summary["eligible_commit_lines"] - summary["matched_commit_lines"]
    summary["candidate_write_hunks"] = len(considered)
    summary["unmatched_write_hunks"] = len(considered - {(path, write) for path, write, _ in consumed})
    summary["stale_write_hunks"] = len(stale)
    summary["gaps"] = dict(sorted(history.gaps.items()))
    return receipts, summary
