"""Reconcile GitHub PR landings with line-level history exports."""

from __future__ import annotations

import csv
import io
import json
import re
from collections import defaultdict
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from functools import lru_cache
from pathlib import Path
from urllib.parse import urlencode

from git_lines import git, revision, value
from snapshots import pr_range, snapshot
from workflow import gh, github_repository

SHANGHAI = timezone(timedelta(hours=8))
OID = re.compile(r"[a-f0-9]{40}(?:[a-f0-9]{24})?")
HISTORY_FIELDS = {"integration_sha", "file", "line", "tool"}
HISTORY_TOOLS = {"qwen", "opencode", "multiple"}
COUNT_FIELDS = (
    "eligible_added_lines", "verified_ai_added_lines", "unknown_source_added_lines",
    "git_ai_added_lines", "history_ai_added_lines", "overlap_ai_added_lines",
)
REPORT_FIELDS = (
    "level", "repository", "target_branch", "from_date", "to_date", "status",
    "pr_numbers", "merged_at", "before", "after", "detail", *COUNT_FIELDS, "verified_ai_share_pct",
)


@dataclass(frozen=True)
class Pull:
    number: int
    merged_at: datetime
    head: str | None
    after: str | None


@dataclass(frozen=True)
class Landing:
    before: str
    after: str
    commits: tuple[str, ...]
    source: tuple[str, str]


def history_paths(inputs):
    for path in inputs:
        if path.is_dir():
            files = sorted(path.rglob("local-evidence.csv"))
            if not files:
                raise ValueError(f"{path} 中找不到 local-evidence.csv。")
            yield from files
        else:
            yield path


def read_history(inputs, output=None):
    history = defaultdict(lambda: defaultdict(set))
    for path in dict.fromkeys(path.resolve() for path in history_paths(inputs)):
        if path == output:
            raise ValueError("报表输出路径与历史逐行 CSV 相同，请另选输出路径。")
        with path.open(encoding="utf-8-sig", newline="") as stream:
            rows = csv.DictReader(stream, strict=True)
            if not HISTORY_FIELDS.issubset(rows.fieldnames or ()):
                raise ValueError(f"{path} 缺少逐行明细。请提供 local-evidence.csv，汇总 report.csv 无法用于去重。")
            for row in rows:
                sha, file, position, tool = (row[field] or "" for field in ("integration_sha", "file", "line", "tool"))
                # The history exporter protects spreadsheet cells beginning with these characters.
                if file.startswith("'") and file[1:].lstrip().startswith(("=", "+", "-", "@")):
                    file = file[1:]
                if (not OID.fullmatch(sha) or not file or not re.fullmatch(r"[1-9][0-9]{0,9}", position)
                        or tool not in HISTORY_TOOLS):
                    raise ValueError(f"{path}:{rows.line_num} 的 SHA、文件、行号或工具无效。")
                history[sha][file, int(position)].add(tool)
    return history


def merged_pulls(repo, repository, branch, start, end):
    query = urlencode({"state": "closed", "base": branch, "per_page": 100})
    endpoint = f"repos/{repository.split('/', 1)[1]}/pulls?{query}"
    fields = ".[] | select(.merged_at != null) | {number, merged_at, merge_commit_sha, head_sha: .head.sha}"
    payload = gh(repo, repository, "api", endpoint, "--paginate", "--jq", fields)
    selected = {}
    for line in payload.splitlines():
        item = json.loads(line)
        merged = datetime.fromisoformat(item["merged_at"].replace("Z", "+00:00")).astimezone(SHANGHAI)
        if start <= merged.date() <= end:
            number = int(item["number"])
            selected[number] = Pull(number, merged, item.get("head_sha"), item.get("merge_commit_sha"))
    return sorted(selected.values(), key=lambda pull: (pull.merged_at, pull.number))


def fetch_target(repo, remote, branch):
    target = f"refs/heads/{branch}"
    tracking = f"refs/remotes/{remote}/{branch}"
    git(repo, "check-ref-format", target)
    git(repo, "check-ref-format", tracking)
    git(repo, "fetch", "--no-tags", "--no-recurse-submodules", "--no-write-fetch-head", "--", remote,
        f"+{target}:{tracking}")
    return revision(repo, tracking)


def pull_head(repo, remote, pull):
    if not OID.fullmatch(pull.head or ""):
        raise ValueError("GitHub 未提供有效的 PR 源 SHA。")
    try:
        if not value(repo, "rev-parse", "--verify", "--end-of-options", pull.head + "^{commit}", optional=True):
            source = f"refs/pull/{pull.number}/head"
            cache = f"refs/ai-lines/github/{remote}/{pull.number}"
            git(repo, "fetch", "--no-tags", "--no-recurse-submodules", "--no-write-fetch-head", "--",
                remote, f"+{source}:{cache}")
        return revision(repo, pull.head)
    except ValueError as error:
        raise ValueError("无法取回 GitHub 提供的原 PR 源提交。") from error


@lru_cache(maxsize=1024)
def commit_patch(repo, before, after):
    patch = git(repo, "diff", "--no-ext-diff", "--no-textconv", "--no-color",
                "--no-renames", "--unified=0", "--binary", before, after, "--")
    return value(repo, "patch-id", "--stable", data=patch).partition(" ")[0]


@lru_cache(maxsize=1024)
def author(repo, sha):
    return value(repo, "show", "-s", "--format=%ae%x00%at", sha)


def rebase_matches(repo, original, target):
    before_source, head = original
    before_target, after = target
    if author(repo, head) != author(repo, after):
        return False
    return bool(patch := commit_patch(repo, before_source, head)) and patch == commit_patch(repo, before_target, after)


def linear_landing(repo, after, head, parents):
    if after == head:
        raise ValueError("源 SHA 和合入 SHA 相同，缺少用于确定快进范围的历史事件。")
    before = parents[after][0]
    fork, _ = pr_range(repo, before, head)
    if fork == head:
        raise ValueError("PR 源提交在合入前已可达，无法还原首次入库范围。")
    source = [row.split() for row in value(repo, "rev-list", "--first-parent", "--parents",
                                         f"{fork}..{head}").splitlines()]
    if len(source) == 1 and source[0] == [head, fork]:
        return before, (after,)

    # Rebase creates new SHAs. Verify the entire corresponding first-parent sequence.
    current = after
    matched = []
    for row in source:
        current_parents = parents.get(current, ())
        if len(row) != 2 or len(current_parents) != 1:
            break
        original, parent = row
        previous = current_parents[0]
        if not rebase_matches(repo, (parent, original), (previous, current)):
            break
        matched.append(current)
        current = previous
    if source and len(matched) == len(source) and source[-1][1] == fork:
        return current, tuple(matched)

    # Verify the net diff for a squash. A partial rebase match alone cannot define a landing.
    if not matched:
        original_patch = commit_patch(repo, fork, head)
        if original_patch and original_patch == commit_patch(repo, before, after):
            return before, (after,)
        merged_tree = value(repo, "merge-tree", "--write-tree", before, head, optional=True)
        if merged_tree == value(repo, "rev-parse", "--verify", after + "^{tree}"):
            return before, (after,)
    raise ValueError("无法从 Git 历史验证 squash 或 rebase 的合入区间。")


def resolve_landing(repo, remote, pull, parents):
    after = pull.after
    if not after or not parents.get(after):
        raise ValueError("合入提交不在目标分支的第一父链上，或缺少合入前的提交。")
    head = pull_head(repo, remote, pull)
    if len(parents[after]) > 1:
        before, commits = parents[after][0], (after,)
        if value(repo, "merge-base", head, after, optional=True) != head:
            raise ValueError("GitHub 提供的 PR 源提交不是该合入提交的祖先。")
    else:
        before, commits = linear_landing(repo, after, head, parents)
    return Landing(before, after, commits, pr_range(repo, before, head))


def report_rows(repo, remote, repository, branch, tip, pulls, history, start, end, *, evidence_files=()):
    parents = {}
    for line in value(repo, "rev-list", "--first-parent", "--parents", tip).splitlines():
        sha, *previous = line.split()
        parents[sha] = previous

    groups = defaultdict(list)
    owners = defaultdict(set)
    skipped = []
    for pull in pulls:
        try:
            landing = resolve_landing(repo, remote, pull, parents)
        except ValueError as error:
            skipped.append((pull, str(error)))
            continue
        key = landing.before, landing.after
        groups[key].append((pull, landing))
        for commit in landing.commits:
            owners[commit].add(key)

    overlaps = {key for linked in owners.values() if len(linked) > 1 for key in linked}
    common = {"repository": repository, "target_branch": branch, "from_date": start, "to_date": end}
    rows = []
    for (before, after), members in groups.items():
        if (before, after) in overlaps:
            skipped.extend((pull, "与另一个 PR 的目标分支合入区间重叠。") for pull, _ in members)
            continue
        pull, landing = members[0]
        sources = tuple(dict.fromkeys(item.source for _, item in members))
        result = snapshot(repo, "landed", before, after, evidence_files, sources=sources, history=history,
                          intermediate=landing.commits)
        rows.append({
            **common, "level": "landing", "status": "ok",
            "pr_numbers": " ".join(str(item.number) for item, _ in members),
            "merged_at": pull.merged_at.isoformat(), "before": before, "after": after,
            **{field: result[field] for field in COUNT_FIELDS},
        })
    for pull, reason in skipped:
        # Errors may contain multiline Git diagnostics and can be read by a spreadsheet.
        rows.append({**common, "level": "pr", "status": "unresolved", "pr_numbers": pull.number,
                     "merged_at": pull.merged_at.isoformat(), "after": pull.after or "",
                     "detail": " ".join(reason.split())})
    totals = {field: sum(row.get(field, 0) for row in rows) for field in COUNT_FIELDS}
    summary = {
        **common, **totals, "level": "total", "status": "partial" if skipped else "ok",
        "detail": f"发现 {len(pulls)} 个已合入 PR，统计 {len(groups) - len(overlaps)} 次入库，待核对 {len(skipped)} 个 PR。",
    }
    return [summary, *sorted(rows, key=lambda row: (row["merged_at"], str(row["pr_numbers"])))]


def write_csv(rows):
    output = io.StringIO(newline="")
    writer = csv.DictWriter(output, fieldnames=REPORT_FIELDS)
    writer.writeheader()
    for row in rows:
        added = row.get("eligible_added_lines", 0)
        share = f"{100 * row['verified_ai_added_lines'] / added:.2f}" if added else ""
        writer.writerow({key: "'" + item if isinstance(item, str) and item.lstrip().startswith(("=", "+", "-", "@"))
                         else item for key, item in {**row, "verified_ai_share_pct": share}.items()})
    return output.getvalue().encode("utf-8-sig")


def run(repo, args, input_path, atomic_write):
    if args.start > args.end:
        raise ValueError("起始日期须早于或等于结束日期。")
    if not args.remote or args.remote.startswith("-"):
        raise ValueError("请指定已配置的远端名称。")
    path = input_path(args.out)
    try:
        history = read_history(map(input_path, args.history_csv), path.resolve())
    except csv.Error as error:
        raise ValueError(f"无法读取历史逐行 CSV：{error}") from error
    repository = github_repository(value(repo, "remote", "get-url", args.remote))
    branch = args.branch
    if not branch:
        config = json.loads(gh(repo, repository, "repo", "view", "--json", "defaultBranchRef"))
        branch = config["defaultBranchRef"]["name"]
    pulls = merged_pulls(repo, repository, branch, args.start, args.end)
    tip = fetch_target(repo, args.remote, branch)
    evidence_files = tuple(map(input_path, args.evidence_file))
    rows = report_rows(repo, args.remote, repository, branch, tip, pulls, history, args.start, args.end,
                       evidence_files=evidence_files)
    atomic_write(path, write_csv(rows))
    total = rows[0]
    print(f"{path} | 有效新增 {total['eligible_added_lines']} | 已确认 AI {total['verified_ai_added_lines']}"
          f" | 重叠 {total['overlap_ai_added_lines']}。{total['detail']}")
    return 2 if total["status"] == "partial" else 0
