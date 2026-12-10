"""Report visible Git commits and actual GitHub PR landings separately."""

from datetime import datetime, time, timedelta
from pathlib import Path
import json

from git_lines import git, value
from report_html import outcome_html
from report_store import csv_bytes, git_identity, json_bytes, root_path, run_directory, window
from snapshots import snapshot
from team_report import SHANGHAI, fetch_target, merged_pulls, read_history, report_rows, write_csv
from workflow import gh, github_repository

COUNTS = ("eligible_added_lines", "verified_ai_added_lines", "unknown_source_added_lines")
COMMIT_FIELDS = ("sha", "committed_at", *COUNTS)


def visible_commits(repo, remote, start, end):
    refspace = f"refs/ai-lines/report-remotes/{remote}"
    git(repo, "check-ref-format", f"{refspace}/example")
    git(repo, "fetch", "--prune", "--no-tags", "--no-recurse-submodules", "--no-write-fetch-head",
        "--", remote, f"+refs/heads/*:{refspace}/*")
    refs = git(repo, "for-each-ref", "--format=%(objectname)", refspace)
    if not refs:
        return []
    # The complete traversal matters when a newer date appears behind an older parent.
    earliest = datetime.combine(start, time.min, SHANGHAI) - timedelta(seconds=1)
    raw = value(repo, "log", "--no-merges", "--format=%H %ct",
                f"--since-as-filter={earliest.isoformat()}", "--stdin", data=refs)
    commits = []
    for row in raw.splitlines():
        sha, stamp = row.split()
        date = datetime.fromtimestamp(int(stamp), SHANGHAI)
        if start <= date.date() <= end:
            commits.append((date, sha))
    return sorted(commits)


def commit_rows(repo, commits, evidence_files=()):
    rows = []
    for stamp, sha in commits:
        base = value(repo, "rev-parse", "--verify", f"{sha}^1^{{tree}}", optional=True)
        if not base:
            base = value(repo, "hash-object", "-w", "-t", "tree", "--stdin", data=b"")
        result = snapshot(repo, "commit", base, sha, evidence_files)
        rows.append({"sha": sha, "committed_at": stamp.isoformat(),
                     **{field: result[field] for field in COUNTS}})
    return rows


def stage(label, rows, units=None):
    figures = {count: sum(row[count] for row in rows) for count in COUNTS}
    total = figures["eligible_added_lines"]
    verified = figures["verified_ai_added_lines"]
    return {"scope": label, "units": len(rows) if units is None else units, **figures,
            "share": f"{100 * verified / total:.2f}%" if total else None}


def run(repo, args, input_path, atomic_write):
    period = window(args.start, args.end)
    if not args.remote or args.remote.startswith("-"):
        raise ValueError("请指定已配置的远端名称。")
    if args.commits_only and (args.history_csv or args.branch):
        raise ValueError("--history-csv 和 --branch 用于 PR 入库统计。")
    identity = git_identity(repo, args.remote)
    evidence_files = tuple(map(input_path, args.evidence_file))
    landing_status = "not_requested"
    landings = []
    target = None
    if not args.commits_only:
        remote = github_repository(value(repo, "remote", "get-url", args.remote))
        target = args.branch or json.loads(
            gh(repo, remote, "repo", "view", "--json", "defaultBranchRef")
        )["defaultBranchRef"]["name"]
        history = read_history(map(input_path, args.history_csv))
        pulls = merged_pulls(repo, remote, target, args.start, args.end)
        tip = fetch_target(repo, args.remote, target)
        landings = report_rows(repo, args.remote, remote, target, tip, pulls, history, args.start, args.end,
                               evidence_files=evidence_files)
        landing_status = landings[0]["status"]
    commits = commit_rows(repo, visible_commits(repo, args.remote, args.start, args.end), evidence_files)
    stages = [stage("远端可见 Git 提交", commits)]
    if landings:
        stages.append(stage("GitHub PR 实际入库", landings[:1],
                            sum(row["level"] == "landing" for row in landings)))
    root = root_path(input_path(args.out_root) if args.out_root else None)
    directory = run_directory(root, identity, "outcomes", period)
    files = {"commits_csv": str(directory / "commits.csv"), "html": str(directory / "report.html"),
             "json": str(directory / "report.json")}
    if landings:
        files["landed_csv"] = str(directory / "landed.csv")
        atomic_write(Path(files["landed_csv"]), write_csv(landings))
    data = {
        "schema": "ai-lines/outcomes/v1", "repository": identity, "period": period,
        "status": "partial" if landing_status == "partial" else "ok", "landing_status": landing_status,
        "target_branch": target, "stages": stages, "files": files,
    }
    atomic_write(Path(files["commits_csv"]), csv_bytes(COMMIT_FIELDS, commits))
    atomic_write(Path(files["html"]), outcome_html(data, commits, landings))
    atomic_write(Path(files["json"]), json_bytes(data))
    print(json.dumps(data, ensure_ascii=False))
    return 2 if data["status"] == "partial" else 0
