"""Keep AI-code receipts for commits and calculate Bitbucket PR and merge statistics."""

from __future__ import annotations

import argparse
import errno
import hashlib
import json
import os
import re
import shlex
import subprocess
import sys
import time
import uuid
from collections import defaultdict
from contextlib import contextmanager
from datetime import date
from pathlib import Path

from usage_core import (
    INCOMING_NOTES, NOTES, OID, SCHEMA, SHANGHAI, EvidenceIndex, ReportError,
    build_snapshot, commit_receipt, first_parent, git, git_text, load_identity,
    now, parse_date, read_json, repo_top, save_json, state_dir, verified_commit,
    write_csv,
)

HOOK_MARKER = "# ai-code-usage-tracking"
PREVIEW_EVENTS = {"pr:opened", "pr:from_ref_updated", "pr:modified"}


def configuration(state):
    path = state / "settings.json"
    if not path.is_file():
        raise ReportError("请先在该工作仓库运行 install。")
    return read_json(path)


def hook_command(*args):
    parts = [Path(sys.executable).as_posix(), "-X", "utf8", "-B", Path(__file__).resolve().as_posix(), *args]
    return shlex.join(parts)


def install(repo, state, args):
    if git_text(repo, "rev-parse", "--is-bare-repository") == "true":
        raise ReportError("本地提交钩子需要一个 Git 工作副本。")
    config_path = state / "settings.json"
    existing = read_json(config_path) if config_path.is_file() else {}
    if existing and (existing["repository"], existing["employee"]) != (args.repository, args.employee):
        raise ReportError("该工作副本已绑定另一个仓库 ID 或员工。请使用对应副本。")
    emails = args.email or [git_text(repo, "config", "--get", "user.email", check=False)]
    emails = sorted({email.strip().casefold() for email in emails if email.strip()})
    if not emails:
        raise ReportError("需要 Git 作者邮箱。可通过 --email 提供别名。")
    if args.lookback_days < 1:
        raise ReportError("--lookback-days 至少为 1。")
    settings = {
        "schema": SCHEMA, "repository": args.repository, "employee": args.employee,
        "producer": existing.get("producer", uuid.uuid4().hex), "emails": emails,
        "include": args.include, "exclude": args.exclude, "lookback_days": args.lookback_days,
    }
    save_json(config_path, settings)
    commands = {
        "post-commit": hook_command("enqueue"),
        "post-rewrite": hook_command("enqueue", "--rewritten"),
    }
    configured = git_text(repo, "config", "--get", "core.hooksPath", check=False)
    if configured or args.manual:
        print("请将以下命令接入当前仓库的 Git 钩子。post-rewrite 需要原样传递 stdin。")
        for name, command in commands.items():
            print(f"{name}\n{command}")
        return
    hook_dir = Path(git_text(repo, "rev-parse", "--path-format=absolute", "--git-path", "hooks"))
    hook_dir.mkdir(parents=True, exist_ok=True)
    for name, command in commands.items():
        path = hook_dir / name
        if path.exists():
            if HOOK_MARKER in path.read_text(encoding="utf-8", errors="replace"):
                print(f"{name} 已启用")
            else:
                print(f"请把下面的命令接入已有 {name} 钩子\n{command}")
            continue
        with path.open("x", encoding="utf-8", newline="\n") as hook:
            hook.write(f"#!/bin/sh\n{HOOK_MARKER}\n{command}\nexit 0\n")
        path.chmod(path.stat().st_mode | 0o111)
        print(f"已启用 {name}")


def enqueue(repo, state, original_cwd, args):
    settings = configuration(state)
    if args.rewritten:
        revisions = set()
        for line in sys.stdin:
            fields = line.split()
            if len(fields) >= 2 and OID.fullmatch(fields[1]):
                revisions.add(fields[1])
    else:
        revisions = {verified_commit(repo, "HEAD")}
    waiting = False
    for sha in revisions:
        path = state / "commits" / (sha + ".json")
        if not path.exists():
            save_json(path, {
                "schema": SCHEMA, "kind": "commit", "status": "pending",
                "repository": settings["repository"], "employee": settings["employee"],
                "commit": sha, "queued_at": now(),
            })
        if read_json(path).get("status") == "pending":
            waiting = True
    if waiting:
        command = [sys.executable, "-X", "utf8", "-B", str(Path(__file__).resolve()),
                   "--repo", str(original_cwd), "record", "--pending", "--quiet"]
        process = {
            "stdin": subprocess.DEVNULL, "stdout": subprocess.DEVNULL, "stderr": subprocess.DEVNULL,
            "cwd": str(original_cwd),
        }
        if os.name == "nt":
            process["creationflags"] = subprocess.DETACHED_PROCESS | subprocess.CREATE_NEW_PROCESS_GROUP
        else:
            process["start_new_session"] = True
        subprocess.Popen(command, **process)


@contextmanager
def write_lock(state):
    with (state / "receipts.lock").open("a+b") as lock:
        lock.seek(0)
        if os.name == "nt":
            import msvcrt
            deadline = time.monotonic() + 55
            while True:
                try:
                    msvcrt.locking(lock.fileno(), msvcrt.LK_NBLCK, 1)
                    break
                except OSError as error:
                    if error.errno not in (errno.EACCES, errno.EAGAIN, errno.EDEADLK):
                        raise
                    if time.monotonic() >= deadline:
                        raise ReportError("已有采集进程正在整理这个仓库的回执。") from error
                    time.sleep(0.25)
        else:
            import fcntl
            fcntl.flock(lock.fileno(), fcntl.LOCK_EX)
        yield


def record(repo, state, original_cwd, args):
    settings = configuration(state)
    with write_lock(state):
        if args.pending:
            revisions = [
                path.stem for path in sorted((state / "commits").glob("*.json"))
                if OID.fullmatch(path.stem) and read_json(path).get("status") in ("pending", "capture_failed")
            ]
        else:
            revisions = [verified_commit(repo, revision) for revision in args.commit or ["HEAD"]]
        revisions = list(dict.fromkeys(revisions))
        if len(revisions) > 1:
            wanted = set(revisions)
            stdin = ("\n".join(revisions) + "\n").encode("ascii")
            ancestry = git(repo, "rev-list", "--reverse", "--topo-order", "--ignore-missing", "--stdin",
                           input_bytes=stdin).decode("ascii").splitlines()
            ordered = [sha for sha in ancestry if sha in wanted]
            available = set(ordered)
            revisions = ordered + [sha for sha in revisions if sha not in available]
        for sha in revisions:
            path = state / "commits" / (sha + ".json")
            old = read_json(path) if path.is_file() else {}
            try:
                result = commit_receipt(repo, original_cwd, sha, settings, args, old)
            except (OSError, ReportError, ValueError) as exc:
                if not args.pending:
                    raise
                if old.get("status") != "recorded":
                    save_json(path, {**old, "status": "capture_failed", "checked_at": now()})
                if not args.quiet:
                    print(f"{sha[:12]} 采集待重试。{exc}", file=sys.stderr)
                continue
            save_json(path, result)
            if not args.quiet:
                print(f"{sha[:12]} {json.dumps(result['counts'])}")


def note_ref(settings):
    producer = settings["producer"]
    if not re.fullmatch(r"[0-9a-f]{32}", producer):
        raise ReportError("本地回执发布 ID 无效。")
    return NOTES + "/" + producer


def valid_remote(repo, remote):
    if not re.fullmatch(r"[A-Za-z0-9_][A-Za-z0-9_.-]*", remote):
        raise ReportError("请提供已配置的 Git remote 名称。")
    git(repo, "remote", "get-url", remote)
    return remote


def publish(repo, state, args):
    settings = configuration(state)
    ref = note_ref(settings)
    count = 0
    with write_lock(state):
        object_format = git_text(repo, "rev-parse", "--show-object-format")
        existing = {sha: note for note, sha in (line.split() for line in
                    git_text(repo, "notes", "--ref=" + ref, "list").splitlines())}
        for path in sorted((state / "commits").glob("*.json")):
            receipt = read_json(path)
            if receipt.get("status") != "recorded" or not OID.fullmatch(path.stem):
                continue
            if (receipt.get("employee"), receipt.get("repository"), receipt.get("commit")) != (
                settings["employee"], settings["repository"], path.stem,
            ):
                continue
            content = (json.dumps(receipt, ensure_ascii=True, sort_keys=True) + "\n").encode()
            header = f"blob {len(content)}\0".encode("ascii")
            digest = hashlib.new(object_format, header + content).hexdigest()
            if existing.get(path.stem) != digest:
                git(repo, "notes", "--ref=" + ref, "add", "-f", "-F", "-", path.stem, input_bytes=content)
            count += 1
    if args.push and count:
        git(repo, "push", valid_remote(repo, args.remote), f"{ref}:{ref}")
    print(f"{count} 个 commit 回执对应 {ref}")


def fetch_notes(repo, args):
    git(repo, "fetch", "--no-tags", valid_remote(repo, args.remote), f"+{NOTES}/*:{INCOMING_NOTES}/*")


def print_snapshot(repo, args, **kwargs):
    result = build_snapshot(
        repo, args, EvidenceIndex(repo, args.repository), load_identity(args.identity), **kwargs,
    )
    if args.out:
        save_json(args.out, result)
    print(json.dumps(result["counts"]))
    return result


def push_changes(payload, ref):
    for change in payload.get("changes", ()):
        source_ref = change.get("refId") or change.get("ref", {}).get("id")
        before, after = change.get("fromHash"), change.get("toHash")
        if source_ref == ref and isinstance(before, str) and isinstance(after, str):
            if OID.fullmatch(before) and OID.fullmatch(after) and before.strip("0") and after.strip("0"):
                yield before, after


def event(repo, args):
    payload = read_json(args.payload)
    key = args.event_key or payload.get("eventKey")
    stamp = payload.get("date")
    request = payload.get("pullRequest", {})
    ref = args.branch
    extra = {}
    if key in PREVIEW_EVENTS or key == "pr:merged":
        target = request.get("toRef", {})
        if target.get("id") != ref:
            print(f"此 PR 的目标分支为 {target.get('id')}。")
            return
        source = request.get("fromRef", {}).get("latestCommit")
        extra["pr"] = request.get("id")
        if key in PREVIEW_EVENTS:
            ranges = [(target.get("latestCommit"), source)]
            extra["preview"] = True
        else:
            merge_commit = request.get("properties", {}).get("mergeCommit", {})
            after = args.after or merge_commit.get("id") or target.get("latestCommit")
            after = verified_commit(repo, after)
            before = args.before
            if not before and args.ref_event:
                related = read_json(args.ref_event)
                target_repo = target.get("repository", {}).get("id")
                related_repo = related.get("repository", {}).get("id")
                if target_repo is not None and related_repo is not None and target_repo != related_repo:
                    raise ReportError("PR 和 ref 更新事件来自不同仓库。")
                candidates = {old for old, new in push_changes(related, ref) if new == after}
                if len(candidates) == 1:
                    before = candidates.pop()
            if not before:
                parent_count = len(git_text(repo, "rev-list", "--parents", "-n", "1", after).split()) - 1
                if parent_count >= 2 and merge_commit.get("id") == after:
                    before = first_parent(repo, after)
            if not before:
                raise ReportError("需要目标分支该次更新的准确旧 SHA。请传 --ref-event 或 --before。")
            ranges = [(before, after)]
            extra["source"] = source
    elif key == "repo:refs_changed":
        ranges = list(push_changes(payload, ref))
    else:
        raise ReportError("此事件类型没有配置统计。")
    index = EvidenceIndex(repo, args.repository)
    identity = load_identity(args.identity)
    for before, after in ranges:
        result = build_snapshot(repo, args, index, identity, ref=ref, before=before, after=after,
                                stamp=stamp, **extra)
        # One slot per delivery class and transition. Monthly aggregation
        # joins the PR and ref events for the same actual branch update.
        identifier = [result["repository"], ref, result["before"], result["after"], key, result["pr"]]
        digest = hashlib.sha256(json.dumps(identifier, ensure_ascii=True).encode()).hexdigest()[:24]
        path = args.directory / f"{result['kind']}-{digest}.json"
        save_json(path, result)
        print(path)


def consolidate(args):
    if args.start > args.end:
        raise ReportError("起始日期应早于或等于结束日期。")
    if not args.directory.is_dir():
        raise ReportError("合入快照目录不存在。")
    merged = {}
    intervals = {}
    for path in sorted(args.directory.glob("landed-*.json")):
        item = read_json(path)
        if item.get("schema") != SCHEMA or item.get("kind") != "landed":
            continue
        repository, branch, after, before = (item[key] for key in ("repository", "target_ref", "after", "before"))
        if args.repository and args.repository != repository:
            continue
        if args.branch and args.branch != branch:
            continue
        end_key = (repository, branch, after)
        if end_key in intervals and intervals[end_key] != before:
            raise ReportError(f"{repository} {branch} 有多份合入记录使用同一目标 SHA 和不同基线，请核对原始事件。")
        intervals[end_key] = before
        transition = (*end_key, before)
        old = merged.get(transition)
        if old and old["scope"] != item["scope"]:
            raise ReportError("同一合入区间使用了两套文件过滤口径。")
        weight = (item["pr"] is not None, item["counts"]["verified_ai_added_lines"])
        if not old or weight > (old["pr"] is not None, old["counts"]["verified_ai_added_lines"]):
            merged[transition] = item
    totals = defaultdict(lambda: [0, 0, 0, 0])
    scopes = {}
    consumed = defaultdict(set)
    chronological = sorted(merged.values(), key=lambda item: (parse_date(item["occurred_at"]), item["after"]))
    for item in chronological:
        day = parse_date(item["occurred_at"]).astimezone(SHANGHAI).date()
        if day > args.end:
            continue
        key = item["repository"], item["target_ref"]
        fresh = defaultdict(int)
        for person, lines in item["claims_by_contributor"].items():
            for claims in lines:
                if set(claims) - consumed[key]:
                    fresh[person] += 1
                consumed[key].update(claims)
        if day < args.start:
            continue
        if key in scopes and scopes[key] != item["scope"]:
            raise ReportError(f"{key[0]} {key[1]} 在统计周期内使用多套过滤口径。")
        scopes[key] = item["scope"]
        groups = {("repository", ""): item["counts"]}
        groups.update({("contributor", person): counts for person, counts in item["contributors"].items()})
        for (level, person), counts in groups.items():
            total = totals[(*key, level, person)]
            eligible = counts["eligible_added_lines"]
            verified = sum(fresh.values()) if level == "repository" else fresh[person]
            total[0] += eligible
            total[1] += verified
            total[2] += 1
            total[3] += int(verified > 0)
    rows = []
    for (repository, branch, level, person), (eligible, verified, landings, covered) in sorted(totals.items()):
        rows.append({
            "repository": repository, "target_ref": branch, "level": level, "contributor": person,
            "start_date": args.start.isoformat(), "end_date": args.end.isoformat(),
            "eligible_added_lines": eligible, "verified_ai_added_lines": verified,
            "unknown_source_added_lines": eligible - verified,
            "verified_ai_share_pct": f"{verified / eligible * 100:.2f}" if verified else "",
            "landings": landings, "landings_with_verified_lines": covered,
        })
    fields = ["repository", "target_ref", "level", "contributor", "start_date", "end_date",
              "eligible_added_lines", "verified_ai_added_lines", "unknown_source_added_lines",
              "verified_ai_share_pct", "landings", "landings_with_verified_lines"]
    args.out.parent.mkdir(parents=True, exist_ok=True)
    write_csv(args.out, fields, rows)
    print(args.out)


def filters(parser):
    parser.add_argument("--include", action="append", default=[])
    parser.add_argument("--exclude", action="append", default=[])


def snapshot_arguments(parser):
    filters(parser)
    parser.add_argument("--repo-id", dest="repository", required=True)
    parser.add_argument("--branch", required=True, help="Canonical target ref such as refs/heads/main.")
    parser.add_argument("--identity", type=Path, help="Optional JSON object mapping Git emails to employee IDs.")


def parse_args():
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("--repo", type=Path, default=Path.cwd())
    subs = cli.add_subparsers(dest="action", required=True)

    setup = subs.add_parser("install", help="Install local commit and rewrite hooks.")
    setup.add_argument("--repo-id", dest="repository", required=True)
    setup.add_argument("--employee", required=True)
    setup.add_argument("--email", action="append", default=[])
    setup.add_argument("--lookback-days", type=int, default=30)
    setup.add_argument("--manual", action="store_true")
    filters(setup)

    queue = subs.add_parser("enqueue", help="Queue a commit receipt and start a local worker.")
    queue.add_argument("--rewritten", action="store_true")

    capture = subs.add_parser("record", help="Reconcile local edit evidence against commits.")
    mode = capture.add_mutually_exclusive_group()
    mode.add_argument("--commit", action="append")
    mode.add_argument("--pending", action="store_true")
    capture.add_argument("--quiet", action="store_true")
    capture.add_argument("--replace", action="store_true", help="Replace earlier evidence on an explicit recheck.")
    capture.add_argument("--exports-only", action="store_true")
    capture.add_argument("--opencode-export", action="append", default=[], type=Path)
    capture.add_argument("--qwen-transcript", action="append", default=[], type=Path)

    push = subs.add_parser("publish", help="Create Git Notes and optionally push the receipt ref.")
    push.add_argument("--push", action="store_true")
    push.add_argument("--remote", default="origin")
    pull = subs.add_parser("fetch-notes", help="Fetch the server's AI receipt notes.")
    pull.add_argument("--remote", default="origin")

    pr = subs.add_parser("pr", help="Calculate a PR preview from a merge base and head.")
    snapshot_arguments(pr)
    pr.add_argument("--base", required=True)
    pr.add_argument("--head", default="HEAD")
    pr.add_argument("--pr")
    pr.add_argument("--out", type=Path)

    landed = subs.add_parser("landed", help="Calculate the authoritative target branch change.")
    snapshot_arguments(landed)
    landed.add_argument("--before", required=True)
    landed.add_argument("--after", required=True)
    landed.add_argument("--source", help="PR source SHA captured at merge.")
    landed.add_argument("--at", required=True, help="ISO-8601 integration time with offset.")
    landed.add_argument("--pr")
    landed.add_argument("--out", type=Path)

    webhook = subs.add_parser("event", help="Reconcile a stored Bitbucket webhook delivery.")
    snapshot_arguments(webhook)
    webhook.add_argument("--payload", type=Path, required=True)
    webhook.add_argument("--event-key")
    webhook.add_argument("--directory", type=Path, required=True)
    webhook.add_argument("--ref-event", type=Path)
    webhook.add_argument("--before")
    webhook.add_argument("--after")

    month = subs.add_parser("monthly", help="Summarize landed event files by repository and contributor.")
    month.add_argument("--directory", type=Path, required=True)
    month.add_argument("--repo-id", dest="repository")
    month.add_argument("--branch")
    month.add_argument("--from", dest="start", type=date.fromisoformat, required=True)
    month.add_argument("--to", dest="end", type=date.fromisoformat, required=True)
    month.add_argument("--out", type=Path, required=True)
    return cli.parse_args()


def main():
    args = parse_args()
    try:
        if args.action == "monthly":
            consolidate(args)
            return 0
        original_cwd = args.repo.resolve()
        repo = repo_top(original_cwd)
        state = state_dir(repo)
        if args.action == "install":
            install(repo, state, args)
        elif args.action == "enqueue":
            enqueue(repo, state, original_cwd, args)
        elif args.action == "record":
            record(repo, state, original_cwd, args)
        elif args.action == "publish":
            publish(repo, state, args)
        elif args.action == "fetch-notes":
            fetch_notes(repo, args)
        elif args.action == "pr":
            print_snapshot(repo, args, ref=args.branch, before=args.base, after=args.head,
                           stamp=now(), pr=args.pr, preview=True)
        elif args.action == "landed":
            print_snapshot(repo, args, ref=args.branch, before=args.before, after=args.after,
                           stamp=args.at, pr=args.pr, source=args.source)
        elif args.action == "event":
            event(repo, args)
    except (ReportError, OSError, ValueError, KeyError, TypeError) as error:
        print(f"统计任务未完成。{error}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
