"""Git line provenance for AI commit receipts and Bitbucket snapshots."""

from __future__ import annotations

import ast
import hashlib
import inspect
import json
import os
import sys
import tempfile
from collections import Counter, defaultdict
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from pathlib import Path

SHARED_SCRIPTS = Path(__file__).resolve().parents[2] / "ai-code-history-report" / "scripts"
if not (SHARED_SCRIPTS / "report_history.py").is_file():
    raise SystemExit("请把 ai-code-history-report 放在此技能旁边。团队安装包包含两个目录。")
sys.path.insert(0, str(SHARED_SCRIPTS))

from history_sources import collect
from report_history import (
    BLAME_HEADER, OID, FileChange, ReportError, blob, changes, file_delta, get_roots,
    git, git_text, matched_positions, source_file, write_csv,
)

SCHEMA = "ai-code-usage/v1"
NOTES = "refs/notes/ai-code-usage"
INCOMING_NOTES = "refs/notes/ai-code-usage-remote"
SHANGHAI = timezone(timedelta(hours=8))
TOOLS = {"opencode", "qwen"}


@dataclass(frozen=True)
class Origin:
    commit: str
    path: str
    number: int
    email: str


def read_json(path):
    with path.open(encoding="utf-8-sig") as source:
        return json.load(source)


def save_json(path, data):
    path.parent.mkdir(parents=True, exist_ok=True)
    # A reader sees the old or new complete receipt, including after an interrupted run.
    fd, temporary = tempfile.mkstemp(prefix=f".{path.name}.", dir=path.parent)
    try:
        with os.fdopen(fd, "w", encoding="utf-8", newline="\n") as output:
            json.dump(data, output, ensure_ascii=True, indent=2, sort_keys=True)
            output.write("\n")
        os.replace(temporary, path)
    finally:
        Path(temporary).unlink(missing_ok=True)


def now():
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def parse_date(value):
    try:
        result = datetime.fromisoformat(value.replace("Z", "+00:00"))
    except (AttributeError, ValueError) as exc:
        raise ReportError("事件时间需包含日期、时间和时区。") from exc
    if result.utcoffset() is None:
        raise ReportError("事件时间需包含时区。")
    return result


def repo_top(path):
    if git_text(path, "rev-parse", "--is-bare-repository") == "true":
        return Path(git_text(path, "rev-parse", "--absolute-git-dir"))
    return Path(git_text(path, "rev-parse", "--show-toplevel"))


def state_dir(repo):
    common = git_text(repo, "rev-parse", "--path-format=absolute", "--git-common-dir")
    return Path(common) / "ai-code-usage"


def verified_commit(repo, rev):
    if not isinstance(rev, str) or not rev:
        raise ReportError("需要一个 Git 提交或引用。")
    sha = git_text(repo, "rev-parse", "--verify", "--end-of-options", rev + "^{commit}")
    if not OID.fullmatch(sha):
        raise ReportError("目标无法解析为 Git commit。")
    return sha


def first_parent(repo, sha):
    values = git_text(repo, "rev-list", "--parents", "-n", "1", sha).split()
    if len(values) > 1:
        return values[1]
    return git(repo, "hash-object", "-t", "tree", "--stdin", input_bytes=b"").decode().strip()


def new_code(repo, before, after, include=(), exclude=()):
    for change in changes(repo, before, after):
        if not source_file(change.path, include, exclude):
            continue
        old = blob(repo, change.old_blob)
        new = blob(repo, change.new_blob)
        if old is None or new is None:
            continue
        delta = file_delta(repo, change, old, new)
        if delta.added:
            yield change, old, new, delta


def unquote_path(encoded):
    if not encoded.startswith('"'):
        return encoded
    try:
        literal = ast.literal_eval(encoded)
        return literal.encode("latin-1").decode("utf-8", errors="surrogateescape")
    except (SyntaxError, ValueError, UnicodeError):
        return encoded


def blame_origins(repo, commit, path, positions):
    output = git(repo, "-c", "core.quotePath=true", "blame", "--incremental", commit, "--", path)
    emails = {}
    origins = {}
    sha = None
    for line in output.decode("utf-8", errors="surrogateescape").split("\n"):
        header = BLAME_HEADER.fullmatch(line)
        if header:
            sha, original, final, count = header.groups()
        elif sha and line.startswith("author-mail "):
            emails[sha] = line[len("author-mail "):].strip("<>").casefold()
        elif sha and line.startswith("filename "):
            original_path = unquote_path(line[len("filename "):])
            for offset in range(int(count)):
                target = int(final) + offset
                if target in positions:
                    origins[target] = Origin(sha, original_path, int(original) + offset, emails.get(sha, ""))
            sha = None
    return origins


def make_counts(eligible=0, verified=0):
    return {
        "eligible_added_lines": eligible,
        "verified_ai_added_lines": verified,
        "unknown_source_added_lines": eligible - verified,
    }


def write_digest(path, write):
    value = [path, write.tool, write.event_id, write.completed_at, write.hunk.before, write.hunk.after]
    encoded = json.dumps(value, ensure_ascii=True, separators=(",", ":")).encode()
    return hashlib.sha256(encoded).digest()


def receipt_claims(lines):
    return {digest for numbers in lines.values() for proofs in numbers.values() for digest in proofs}


def consumed_claims(repo, sha, candidates):
    used = set()
    for path in (state_dir(repo) / "commits").glob("*.json"):
        previous = path.stem
        if previous == sha or not OID.fullmatch(previous):
            continue
        receipt = read_json(path)
        if receipt.get("status") != "recorded":
            continue
        overlap = candidates.intersection(receipt_claims(receipt.get("lines", {}))) - used
        if overlap and git_text(repo, "merge-base", previous, sha, check=False) == previous:
            used.update(overlap)
        if used == candidates:
            break
    return used


def commit_receipt(repo, cwd, sha, settings, args, saved):
    _, authored_email, stamp = git_text(repo, "show", "-s", "--format=%H%x09%aE%x09%ct", sha).split("\t")
    stamp = int(stamp)
    stamp_limit = stamp - settings["lookback_days"] * 86400
    roots = get_roots(repo, ())
    discovery = {"updated_after": stamp_limit} if "updated_after" in inspect.signature(collect).parameters else {}
    history = collect(
        repo, cwd, roots, stamp + 1, args.opencode_export, args.qwen_transcript,
        args.exports_only, **discovery,
    )
    before = first_parent(repo, sha)
    counts = 0
    scope = {"include": settings["include"], "exclude": settings["exclude"]}
    keep = not args.replace and saved.get("status") == "recorded" and saved["scope"] == scope
    candidate_hits = saved["lines"] if keep else {}
    author_matches = authored_email.casefold() in settings["emails"]
    for change, old, new, delta in new_code(repo, before, sha, settings["include"], settings["exclude"]):
        counts += len(delta.added)
        if not author_matches:
            continue
        writes = [(path, write) for path in change.evidence_paths for write in history.by_path.get(path, ())]
        if not writes:
            continue
        origins = blame_origins(repo, sha, change.path, delta.added)
        for path, write in writes:
            if write.completed_at > stamp or write.completed_at < stamp_limit:
                continue
            digest = write_digest(path, write)
            for offset, number in matched_positions(write, old, new, delta):
                origin = origins.get(number)
                if origin and origin.commit == sha:
                    claim = hashlib.sha256(digest + offset.to_bytes(8, "big")).hexdigest()
                    candidate_hits.setdefault(change.path, {}).setdefault(str(number), {})[claim] = write.tool
    candidate_claims = receipt_claims(candidate_hits)
    used = consumed_claims(repo, sha, candidate_claims) if candidate_claims else set()
    hits = {}
    for path, numbers in candidate_hits.items():
        file_hits = {}
        for number, proofs in numbers.items():
            fresh = {digest: tool for digest, tool in proofs.items() if digest not in used}
            if fresh:
                file_hits[number] = fresh
        if file_hits:
            hits[path] = file_hits
    verified = sum(map(len, hits.values()))
    return {
        "schema": SCHEMA, "kind": "commit", "status": "recorded", "repository": settings["repository"],
        "employee": settings["employee"], "commit": sha, "parent": before, "recorded_at": now(),
        "scope": scope, "counts": make_counts(counts, verified), "lines": hits,
        "capture": {
            "lookback_days": settings["lookback_days"],
            "matching_git_author": author_matches,
            "sessions": {name: len(history.sessions[name]) for name in sorted(TOOLS)},
            "gaps": dict(history.gaps),
        },
    }


class EvidenceIndex:
    def __init__(self, repo, repository):
        self.repo = repo
        self.repository = repository
        self.notes = defaultdict(set)
        self.cache = {}
        state = state_dir(repo)
        self.local = state / "commits"
        settings = state / "settings.json"
        self.local_producer = read_json(settings).get("producer") if settings.is_file() else None
        refs = git_text(repo, "for-each-ref", "--format=%(refname)", NOTES, INCOMING_NOTES)
        producers = {}
        for ref in refs.splitlines():
            producer = ref.rsplit("/", 1)[-1]
            if producer in producers and (not ref.startswith(INCOMING_NOTES + "/") or producer == self.local_producer):
                continue
            producers[producer] = ref
        for producer, ref in producers.items():
            for line in git_text(repo, "notes", "--ref=" + ref, "list").splitlines():
                note_oid, author_sha = line.split()
                if OID.fullmatch(note_oid) and OID.fullmatch(author_sha):
                    self.notes[author_sha].add((producer, note_oid))

    def receipts(self, sha):
        path = self.local / (sha + ".json")
        local = None
        if path.is_file():
            local = read_json(path)
            yield local
        for producer, note_oid in sorted(self.notes.get(sha, ())):
            if producer == self.local_producer and local and local.get("status") == "recorded":
                continue
            try:
                raw = git(self.repo, "cat-file", "blob", note_oid)
                yield json.loads(raw)
            except (ValueError, UnicodeError):
                continue

    def load(self, sha):
        if sha in self.cache:
            return self.cache[sha]
        matches = defaultdict(set)
        for note in self.receipts(sha):
            if not isinstance(note, dict) or note.get("schema") != SCHEMA:
                continue
            if (note.get("kind"), note.get("status"), note.get("repository"), note.get("commit")) != (
                "commit", "recorded", self.repository, sha,
            ):
                continue
            employee, lines = note.get("employee"), note.get("lines")
            if not isinstance(employee, str) or not isinstance(lines, dict):
                continue
            for path, numbers in lines.items():
                if not isinstance(numbers, dict):
                    continue
                for number, proofs in numbers.items():
                    if number.isascii() and number.isdecimal() and isinstance(proofs, dict):
                        for digest, tool in proofs.items():
                            if OID.fullmatch(digest) and len(digest) == 64 and isinstance(tool, str) and tool in TOOLS:
                                matches[path, number].add((employee, digest, tool))
        self.cache[sha] = matches
        return matches

    def proofs(self, origin, identity):
        if not origin:
            return set()
        candidates = self.load(origin.commit).get((origin.path, str(origin.number)), ())
        employee = identity.get(origin.email)
        return {(digest, tool) for actor, digest, tool in candidates if employee is None or actor == employee}


def match_source_positions(repo, change, target_lines, target_added, source_file):
    source_blob, source_lines, source_added = source_file
    if source_blob == change.new_blob:
        return {number: number for number in target_added.keys() & source_added.keys()}
    comparison = FileChange(change.path, source_blob, change.new_blob)
    unchanged = file_delta(repo, comparison, source_lines, target_lines).unchanged
    source_counts, target_counts = Counter(source_lines), Counter(target_lines)
    return {
        new: old for old, new in unchanged.items()
        if old in source_added and new in target_added
        and source_lines[old - 1] == target_lines[new - 1]
        and source_counts[source_lines[old - 1]] == target_counts[target_lines[new - 1]] == 1
    }


def build_snapshot(repo, args, index, identity, *, ref, before, after, stamp, pr=None, source=None, preview=False):
    before, after = verified_commit(repo, before), verified_commit(repo, after)
    if preview:
        before = git_text(repo, "merge-base", before, after)
    elif git_text(repo, "merge-base", before, after) != before:
        raise ReportError("目标分支存在非快进替换。请先确定实际纳入报表的合入区间。")
    observed_source = source
    gaps = []
    if source:
        try:
            source = verified_commit(repo, source)
        except ReportError:
            source = None
            gaps.append("pr_source_unavailable")
    by_author = defaultdict(lambda: [0, 0])
    claims_by_author = defaultdict(list)
    source_changes = {}
    source_paths = {}
    if source and source != after:
        source_base = git_text(repo, "merge-base", before, source)
        source_changes = {
            change.path: (change.new_blob, lines, delta.added)
            for change, _, lines, delta in new_code(repo, source_base, source, args.include, args.exclude)
        }
        source_paths = {
            change.path: change.previous_path
            for change in changes(repo, source, after, include_unchanged_renames=True)
            if change.previous_path
        }
    all_lines = verified = 0
    by_tool = defaultdict(int)
    for change, _, lines, delta in new_code(repo, before, after, args.include, args.exclude):
        target_origins = blame_origins(repo, after, change.path, delta.added)
        source_origins = {}
        source_path = source_paths.get(change.path, change.path)
        if source_path in source_changes:
            source_positions = match_source_positions(repo, change, lines, delta.added, source_changes[source_path])
            if source_positions:
                origins = blame_origins(repo, source, source_path, set(source_positions.values()))
                source_origins = {new: origins[old] for new, old in source_positions.items() if old in origins}
        for number in delta.added:
            target_origin = target_origins.get(number)
            original = source_origins.get(number) or target_origin
            proofs = index.proofs(original, identity)
            if not proofs and original != target_origin:
                proofs = index.proofs(target_origin, identity)
                if proofs:
                    original = target_origin
            email = original.email if original else ""
            contributor = identity.get(email, email) or "unknown"
            all_lines += 1
            by_author[contributor][0] += 1
            if proofs:
                verified += 1
                by_author[contributor][1] += 1
                claims_by_author[contributor].append(sorted({digest for digest, _ in proofs}))
                tools = {tool for _, tool in proofs}
                tool = next(iter(tools)) if len(tools) == 1 else "multiple"
                by_tool[tool] += 1
    return {
        "schema": SCHEMA, "kind": "preview" if preview else "landed",
        "repository": args.repository, "target_ref": ref, "before": before, "after": after,
        "scope": {"include": sorted(set(args.include)), "exclude": sorted(set(args.exclude))},
        "occurred_at": parse_date(stamp).isoformat(), "pr": pr, "source": source or observed_source,
        "gaps": gaps,
        "counts": make_counts(all_lines, verified),
        "contributors": {name: make_counts(*count) for name, count in sorted(by_author.items())},
        "claims_by_contributor": dict(claims_by_author),
        "tools": dict(sorted(by_tool.items())),
    }


def load_identity(path):
    if path is None:
        return {}
    values = read_json(path)
    if not isinstance(values, dict) or any(not isinstance(value, str) or not value for value in values.values()):
        raise ReportError("身份表需为 Git 邮箱到员工编号的 JSON 对象。")
    return {key.strip().casefold(): value for key, value in values.items()}
