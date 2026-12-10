"""Reconstruct a conservative personal AI-code count from Git and local logs."""

from __future__ import annotations

import argparse
import csv
import os
import re
import subprocess
import sys
from collections import Counter, defaultdict
from collections.abc import Collection
from dataclasses import dataclass
from datetime import date, datetime, time, timedelta, timezone
from fnmatch import fnmatchcase
from pathlib import Path, PurePosixPath
from urllib.parse import urlsplit

from history_sources import Write, code_lines, collect, hunks

REPORT_VERSION = "1.0"
SHANGHAI_TIME = timezone(timedelta(hours=8))
OID = re.compile(r"[0-9a-f]{40}(?:[0-9a-f]{24})?\Z")
BLAME_HEADER = re.compile(r"([0-9a-f]{40,64}) (\d+) (\d+) (\d+)\Z")
SOURCE_SUFFIXES = frozenset("""
    .asm .bash .bat .c .cc .cfg .clj .cmake .conf .cpp .cs .css .cxx .dart .el
    .elm .erl .ex .exs .fish .fs .f90 .go .gradle .groovy .h .hh .hpp .hrl
    .hs .html .hxx .ini .java .js .json .jsonc .jsx .kt .kts .less .lua .m
    .mjs .mm .pas .php .pl .pm .proto .ps1 .psm1 .py .pyi .r .rb .rs .scala
    .scss .sh .sol .sql .svelte .swift .tcl .toml .ts .tsx .vb .vhd .vhdl
    .vue .xml .yaml .yml .zsh
""".split())
SOURCE_NAMES = {"dockerfile", "gemfile", "makefile", "justfile", "jenkinsfile"}
EXCLUDED_DIRS = {"node_modules", "vendor", "dist", "build", "target", "generated", ".venv"}
EXCLUDED_NAMES = {"package-lock.json", "npm-shrinkwrap.json", "composer.lock", ".terraform.lock.hcl",
                  "pnpm-lock.yaml", "poetry.lock", "yarn.lock", "go.sum", "gemfile.lock",
                  "pipfile.lock", "uv.lock", "cargo.lock"}
EXCLUDED_GLOBS = ("*.min.js", "*.min.css", "*.lock", "*.pb.go", "*_pb2.py", "*.generated.*",
                  "*.designer.cs", "*.snap")


class ReportError(Exception):
    pass


@dataclass(frozen=True)
class FileChange:
    path: str
    old_blob: str
    new_blob: str
    previous_path: str | None = None

    @property
    def evidence_paths(self):
        return (self.path, self.previous_path) if self.previous_path else (self.path,)


@dataclass
class FileDelta:
    added: dict[int, int]
    removed: dict[int, int]
    unchanged: dict[int, int]


@dataclass(frozen=True, order=True)
class LandedLine:
    integration_commit: str
    path: str
    number: int
    source_commit: str


def git(repo: Path, *args: str, check=True, input_bytes=None) -> bytes:
    try:
        done = subprocess.run(
            ["git", "--literal-pathspecs", "-C", str(repo), *args],
            input=input_bytes, capture_output=True, check=False,
        )
    except FileNotFoundError as exc:
        raise ReportError("需要可执行的 Git。") from exc
    if done.returncode != 0:
        if not check:
            return b""
        raise ReportError(f"Git {args[0]} 失败。请核对仓库、目标引用和本地对象是否完整。")
    return done.stdout


def git_text(repo: Path, *args: str, check=True) -> str:
    return git(repo, *args, check=check).decode("utf-8", errors="surrogateescape").strip()


def source_file(path: str, include: list[str], exclude: list[str]) -> bool:
    candidate = PurePosixPath(path.casefold())
    if EXCLUDED_DIRS.intersection(candidate.parts) or candidate.name in EXCLUDED_NAMES:
        return False
    if any(fnmatchcase(path, item) for item in exclude):
        return False
    if any(fnmatchcase(candidate.name, item) for item in EXCLUDED_GLOBS):
        return False
    if include:
        return any(fnmatchcase(path, item) for item in include)
    return candidate.suffix in SOURCE_SUFFIXES or candidate.name in SOURCE_NAMES


def repo_id(repo: Path, target: str) -> str:
    remote = target.removeprefix("refs/remotes/").split("/", 1)[0] if "/" in target else "origin"
    origin = git_text(repo, "config", "--get", f"remote.{remote}.url", check=False)
    if "://" in origin:
        tail = urlsplit(origin).path
    elif ":" in origin and "@" in origin.split(":", 1)[0]:
        tail = origin.split(":", 1)[1]
    else:
        tail = origin.replace("\\", "/")
    parts = PurePosixPath(tail.removesuffix(".git")).parts
    parts = [part for part in parts if re.fullmatch(r"[\w.-]+", part) and part not in (".", "..")]
    return "/".join(parts[-2:]) or repo.name


def get_roots(repo: Path, extra: list[str]) -> tuple[str, ...]:
    paths = {str(repo), *extra}
    for line in git(repo, "worktree", "list", "--porcelain", "-z").split(b"\0"):
        if line.startswith(b"worktree "):
            paths.add(os.fsdecode(line[len(b"worktree "):]))
    return tuple(sorted(paths, key=len, reverse=True))


def integration_units(repo: Path, target: str, start: int, end: int):
    log = git(repo, "log", "--first-parent", "--format=%H%x09%P%x09%ct%x09%aE", target)
    for raw in reversed(log.decode("utf-8", errors="surrogateescape").splitlines()):
        commit, parent_list, when, author = raw.split("\t", 3)
        if start <= int(when) < end:
            yield commit, parent_list.split(), author.casefold(), int(when)


def changes(repo: Path, base: str, commit: str, *, include_unchanged_renames=False):
    result = git(repo, "diff", "--raw", "-z", "--no-abbrev", "--find-renames",
                 "--ignore-submodules=all", base, commit, "--")
    fields = iter(result.split(b"\0"))
    for raw in fields:
        if not raw:
            break
        old_mode, new_mode, old_sha, new_sha, status = raw[1:].decode("ascii").split()
        path = os.fsdecode(next(fields))
        previous_path = path if status.startswith("R") and old_mode in ("100644", "100755") else None
        if status.startswith(("R", "C")):
            path = os.fsdecode(next(fields))
        if new_mode in ("100644", "100755") and (old_sha != new_sha or (include_unchanged_renames and previous_path)):
            yield FileChange(path, old_sha, new_sha, previous_path)


def blob(repo: Path, sha: str) -> tuple[str, ...] | None:
    if not sha.strip("0"):
        return ()
    content = git(repo, "cat-file", "blob", sha)
    if b"\0" in content:
        return None
    return code_lines(content.decode("utf-8", errors="surrogateescape"))


def file_delta(repo: Path, change: FileChange, before, after) -> FileDelta:
    if not before:
        return FileDelta({i: 1 for i, line in enumerate(after, 1) if line}, {}, {})
    if Counter(line for line in before if line) == Counter(line for line in after if line):
        return FileDelta({}, {}, {})
    patch = git(repo, "diff", "--no-ext-diff", "--no-textconv", "--no-color",
                "--diff-algorithm=myers", "--no-indent-heuristic", "--ignore-space-at-eol",
                "--unified=0", change.old_blob, change.new_blob)
    delta = FileDelta({}, {}, {})
    old_cursor = new_cursor = 1
    for group, part in enumerate(hunks(patch.decode("utf-8", errors="surrogateescape")), 1):
        # For an empty side Git gives the preceding line, not the start of a range.
        old_start = part.old_start if part.before else part.old_start + 1
        new_start = part.start if part.after else part.start + 1
        delta.unchanged.update(zip(range(old_cursor, old_start), range(new_cursor, new_start)))
        delta.removed.update((old_start + offset, group) for offset in part.removed)
        delta.added.update((new_start + offset, group) for offset in part.added if part.after[offset])
        old_cursor = old_start + len(part.before)
        new_cursor = new_start + len(part.after)
    delta.unchanged.update(zip(range(old_cursor, len(before) + 1), range(new_cursor, len(after) + 1)))
    return delta


def authors(repo: Path, commit: str, path: str, numbers: Collection[int], emails: set[str]):
    if not numbers:
        return {}
    # Incremental blame emits metadata once per source commit, with no code bodies.
    blame = git(repo, "blame", "--incremental", commit, "--", path)
    known = {}
    owned = {}
    sha = ""
    for line in blame.decode("utf-8", errors="surrogateescape").splitlines():
        match = BLAME_HEADER.fullmatch(line)
        if match:
            sha, _original, start, count = match.groups()
            author, commit_time = known.get(sha, ("", 0))
        elif line.startswith("author-mail ") and sha:
            author = line[len("author-mail "):].strip("<>").casefold()
        elif line.startswith("committer-time ") and sha:
            commit_time = int(line.split(" ", 1)[1])
        elif line.startswith("filename ") and sha:
            known[sha] = (author, commit_time)
            if author in emails:
                first = int(start)
                for number in range(first, first + int(count)):
                    if number in numbers:
                        owned[number] = (sha, commit_time)
            sha = ""
    return owned


def unique_position(lines: tuple[str, ...], block: tuple[str, ...]) -> int | None:
    if not block or len(block) > len(lines):
        return None
    found = None
    for i in range(len(lines) - len(block) + 1):
        if lines[i] == block[0] and lines[i:i + len(block)] == block:
            if found is not None:
                return None
            found = i
    return found


def matched_positions(write: Write, before, after, delta: FileDelta):
    part = write.hunk
    if not part.before:
        if not before and after == part.after:
            yield from ((offset, offset + 1) for offset in part.added)
        return
    if sum(bool(line) for line in part.after) < 2:
        return
    old = unique_position(before, part.before)
    new = unique_position(after, part.after)
    if old is None or new is None:
        return
    old = old + 1
    new = new + 1
    added = set(part.added)
    removed = set(part.removed)
    only_changes = len(removed) == len(part.before)
    old_context = [old + i for i in range(len(part.before)) if i not in removed]
    new_context = [new + i for i in range(len(part.after)) if i not in added]
    if any(delta.unchanged.get(a) != b for a, b in zip(old_context, new_context)):
        return
    if any(old + i not in delta.removed for i in removed):
        return
    old_groups = {delta.removed[old + i] for i in removed}
    for offset in part.added:
        group = delta.added.get(new + offset)
        if group is not None and (not only_changes or group in old_groups):
            yield offset, new + offset


def count_history(repo, target, start, end, emails, history, include, exclude):
    eligible = 0
    integration_count = 0
    # Reverse index prevents one logged write from claiming multiple
    # landed positions when a matching patch appears more than once.
    occurrences = defaultdict(set)
    empty_tree = None
    for commit, parents, author, integrated_at in integration_units(repo, target, start, end):
        if len(parents) <= 1 and author not in emails:
            continue
        if not parents and empty_tree is None:
            empty_tree = git(repo, "hash-object", "-t", "tree", "--stdin", input_bytes=b"").decode().strip()
        base = parents[0] if parents else empty_tree
        has_personal_lines = False
        for change in changes(repo, base, commit):
            if not source_file(change.path, include, exclude):
                continue
            before = blob(repo, change.old_blob)
            after = blob(repo, change.new_blob)
            if before is None or after is None:
                continue
            delta = file_delta(repo, change, before, after)
            owned = authors(repo, commit, change.path, delta.added, emails)
            if not owned:
                continue
            eligible += len(owned)
            has_personal_lines = True
            for path in change.evidence_paths:
                for write in history.by_path.get(path, ()):
                    if write.completed_at > integrated_at:
                        continue
                    for offset, number in matched_positions(write, before, after, delta):
                        if number in owned and write.completed_at <= owned[number][1]:
                            landed = LandedLine(commit, change.path, number, owned[number][0])
                            occurrences[(path, write, offset)].add(landed)
        integration_count += int(has_personal_lines)
    matches = defaultdict(set)
    for (_, write, _), landed in occurrences.items():
        if len(landed) == 1:
            line = next(iter(landed))
            matches[line].add((write.tool, write.event_id, write.completed_at))
    return eligible, integration_count, matches


def safe_cell(value):
    if isinstance(value, str) and value.lstrip().startswith(("=", "+", "-", "@")):
        return "'" + value
    return value


def write_csv(path, fields, rows):
    with path.open("x", encoding="utf-8-sig", errors="backslashreplace", newline="") as output:
        writer = csv.DictWriter(output, fieldnames=fields)
        writer.writeheader()
        writer.writerows({key: safe_cell(value) for key, value in row.items()} for row in rows)


def publish(args, target, canonical_id, history, eligible, integration_count, matches):
    if eligible == 0:
        status = "no_eligible_lines"
    elif not history.by_path:
        status = "no_usable_history"
    elif not matches:
        status = "no_verified_match"
    else:
        status = "evidence_lower_bound"

    by_tool = Counter()
    detail = []
    for line, evidence in sorted(matches.items()):
        tools = {tool for tool, _event, _stamp in evidence}
        tool = next(iter(tools)) if len(tools) == 1 else "multiple"
        by_tool[tool] += 1
        detail.append({
            "integration_sha": line.integration_commit, "git_author_sha": line.source_commit,
            "file": line.path, "line": line.number, "tool": tool,
            "evidence": " ".join(f"{name}/{event}" for name, event in sorted(
                {(name, event) for name, event, _stamp in evidence})),
        })
    summary = {
        "report_version": REPORT_VERSION,
        "employee": args.employee, "repository": canonical_id,
        "target_ref": args.target, "target_sha": target,
        "start_date": args.start.isoformat(), "end_date": args.end.isoformat(),
        "date_timezone": "Asia/Shanghai", "status": status,
        "integration_commits_with_my_lines": integration_count,
        "eligible_added_lines": eligible, "verified_ai_added_lines": len(matches),
        "unknown_source_added_lines": eligible - len(matches),
        "verified_ai_share_pct": f"{len(matches) / eligible * 100:.2f}" if matches else "",
        "opencode_lines": by_tool["opencode"], "qwen_code_lines": by_tool["qwen"],
        "multiple_tools_lines": by_tool["multiple"],
        "opencode_sessions_read": len(history.sessions["opencode"]),
        "qwen_code_sessions_read": len(history.sessions["qwen"]),
        "scope_filters": " ".join([*(f"include={p}" for p in args.include),
                                    *(f"exclude={p}" for p in args.exclude)]),
        "history_notes": " ".join(f"{key}={count}" for key, count in sorted(history.gaps.items())),
    }
    args.out.mkdir(parents=True, exist_ok=False)
    write_csv(args.out / "report.csv", list(summary), [summary])
    write_csv(args.out / "local-evidence.csv",
              ["integration_sha", "git_author_sha", "file", "line", "tool", "evidence"], detail)
    print(f"{status} | AI {len(matches)} | unknown {eligible - len(matches)} | total {eligible}")
    print(args.out.resolve())


def parse_args():
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("--repo", type=Path, default=Path.cwd(), help="Local Git checkout.")
    cli.add_argument("--target", required=True, help="Bitbucket target as a local ref or pinned SHA.")
    cli.add_argument("--from", dest="start", type=date.fromisoformat, required=True)
    cli.add_argument("--to", dest="end", type=date.fromisoformat, required=True)
    cli.add_argument("--employee", required=True, help="Company account or employee identifier.")
    cli.add_argument("--email", action="append", default=[], help="Git author email, repeat for aliases.")
    cli.add_argument("--repo-id", help="Canonical Bitbucket project/repository identifier.")
    cli.add_argument("--out", type=Path, required=True, help="A new local output directory.")
    cli.add_argument("--history-root", action="append", default=[], help="Original absolute checkout path.")
    cli.add_argument("--opencode-export", action="append", default=[], type=Path)
    cli.add_argument("--qwen-transcript", action="append", default=[], type=Path)
    cli.add_argument("--exports-only", action="store_true", help="Skip discovery using installed agent CLIs.")
    cli.add_argument("--include", action="append", default=[], help="Override source suffixes with path globs.")
    cli.add_argument("--exclude", action="append", default=[], help="Additional repository-relative path glob.")
    return cli, cli.parse_args()


def main():
    cli, args = parse_args()
    if args.start > args.end:
        cli.error("--from must be on or before --to")
    if args.out.exists():
        cli.error("--out must be a new directory")
    try:
        repo = Path(git_text(args.repo, "rev-parse", "--show-toplevel"))
        if git_text(repo, "rev-parse", "--is-shallow-repository") == "true":
            raise ReportError("当前仓库是浅克隆。请使用包含完整目标分支历史的已有克隆，或补齐历史后重跑。")
        target = git_text(repo, "rev-parse", "--verify", "--end-of-options", args.target + "^{commit}")
        if not OID.fullmatch(target):
            raise ReportError("目标分支无法解析为单个 commit。")
        emails = args.email or [git_text(repo, "config", "--get", "user.email", check=False)]
        emails = {email.strip().casefold() for email in emails if email.strip()}
        if not emails:
            raise ReportError("请提供自己的 Git author 邮箱。")
        start = int(datetime.combine(args.start, time.min, SHANGHAI_TIME).timestamp())
        end = int(datetime.combine(args.end + timedelta(days=1), time.min, SHANGHAI_TIME).timestamp())
        roots = get_roots(repo, args.history_root)
        history = collect(repo, args.repo, roots, end, args.opencode_export,
                          args.qwen_transcript, args.exports_only)
        eligible, integration_count, matches = count_history(
            repo, target, start, end, emails, history, args.include, args.exclude,
        )
        canonical_id = args.repo_id or repo_id(repo, args.target)
        publish(args, target, canonical_id, history, eligible, integration_count, matches)
    except (ReportError, OSError, ValueError, OverflowError) as error:
        print(f"无法生成历史统计。{error}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
