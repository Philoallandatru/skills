"""Capture AI edits, publish pull requests, or report landed AI lines."""

from __future__ import annotations

import argparse
import csv
import hashlib
import json
import os
import shlex
import sqlite3
import subprocess
import sys
import tempfile
from datetime import date
from pathlib import Path

from evidence import advance, capture_opencode, capture_qwen
from git_lines import COMMAND, LEGACY_NAME, git, revision, value


def atomic_write(path, content):
    path.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.NamedTemporaryFile(dir=path.parent, delete=False) as temp:
        name = Path(temp.name)
        try:
            temp.write(content)
        except BaseException:
            temp.close()
            name.unlink(missing_ok=True)
            raise
    try:
        if path.exists():
            name.chmod(path.stat().st_mode)
        os.replace(name, path)
    finally:
        name.unlink(missing_ok=True)


def install_qwen(repo, *, strict=False):
    from qwen_settings import merge_hook

    settings = repo / ".qwen" / "settings.json"
    hook = {"matcher": "^(edit|replace|write_file)$",
            "hooks": [{"type": "command", "command": "git ai-lines capture"}]}
    try:
        raw = settings.read_bytes() if settings.exists() else b""
        source = raw.decode("utf-8-sig")
        merged = merge_hook(source, hook)
        if merged != source:
            encoding = "utf-8-sig" if raw.startswith(b"\xef\xbb\xbf") else "utf-8"
            atomic_write(settings, merged.encode(encoding))
    except ValueError as error:
        if strict:
            raise ValueError(f"请先修正 {settings} 的设置格式。{error}") from error
        print(f"请在现有 {settings} 的 hooks.PostToolUse 数组内加入以下配置。")
        print(json.dumps(hook, indent=2))
    print("重新启动 Qwen，在 /hooks 确认 PostToolUse 已启用。")


def install_command(directory):
    directory = directory.expanduser().resolve()
    interpreter, script = Path(sys.executable), Path(__file__).resolve()
    if os.name == "nt":
        def quote(value):
            return "'" + str(value).replace("'", "''") + "'"

        path = directory / f"{COMMAND}.ps1"
        contents = f"# {COMMAND} launcher\n& {quote(interpreter)} -X utf8 -B {quote(script)} @args\nexit $LASTEXITCODE\n"
        data = contents.encode("utf-8-sig")
    else:
        path = directory / COMMAND
        command = shlex.join([str(interpreter), "-X", "utf8", "-B", str(script)])
        contents = f'#!/bin/sh\n# {COMMAND} launcher\nexec {command} "$@"\n'
        data = contents.encode("utf-8")
    if path.is_symlink() or (path.exists() and f"# {COMMAND} launcher" not in path.read_text(encoding="utf-8-sig")):
        raise ValueError(f"该位置已有别的命令 {path}。")
    atomic_write(path, data)
    if os.name != "nt":
        path.chmod(path.stat().st_mode | 0o111)
    print(path)


def owned_alias(command):
    try:
        parts = shlex.split(command[1:]) if command.startswith("!") else []
    except ValueError:
        return False
    return len(parts) == 5 and parts[1:4] == ["-X", "utf8", "-B"] and (
        Path(parts[-1]).parent.name == "scripts" and Path(parts[-1]).name == "ai_lines.py"
    )


def supports_config_hooks(repo):
    probe = value(repo, "-c", "hook.ai-lines-probe.event=commit-msg",
                  "-c", "hook.ai-lines-probe.command=true", "hook", "list", "commit-msg", optional=True)
    return "ai-lines-probe" in probe.splitlines()


def install_opencode(repo):
    directory = repo / ".opencode" / "plugins"
    content = Path(__file__).with_name("opencode-plugin.js").read_bytes()
    known_paths = [directory / f"{name}.js" for name in (COMMAND, LEGACY_NAME)]
    for path in known_paths:
        if path.is_symlink() or (path.exists() and not path.read_bytes().startswith(content.splitlines()[0])):
            raise ValueError(f"已有内容不同的 OpenCode 插件 {path}，请先核对。")
    plugin, legacy = known_paths
    if not plugin.exists() or plugin.read_bytes() != content:
        atomic_write(plugin, content)
    legacy.unlink(missing_ok=True)
    print(f"已启用 OpenCode 插件 {plugin}，重新启动 OpenCode 加载。")


def install(repo, agent, *, init=False):
    command = "!" + shlex.join([Path(sys.executable).as_posix(), "-X", "utf8", "-B",
                                Path(__file__).resolve().as_posix()])
    alias = value(repo, "config", "--get", "alias.ai-lines", optional=True)
    if alias and alias != command and not owned_alias(alias):
        raise ValueError("git ai-lines 已指向其他命令，请先核对 git config --get alias.ai-lines。")
    if agent in {"opencode", "both"}:
        install_opencode(repo)
    if agent in {"qwen", "both"}:
        install_qwen(repo, strict=init)
    git(repo, "config", "--local", "alias.ai-lines", command)
    custom = value(repo, "config", "--get", "core.hooksPath", optional=True)
    hooks = Path(value(repo, "rev-parse", "--path-format=absolute", "--git-path", "hooks"))
    use_config_hooks = init and supports_config_hooks(repo)
    for name, command, forwarded in (("commit-msg", "git ai-lines stamp", ' "$1"'),
                                     ("post-commit", "git ai-lines advance", "")):
        path = hooks / name
        action = command + forwarded
        script = f"#!/bin/sh\n# {COMMAND}\n{action}\n".encode("utf-8")
        previous = path.read_bytes() if path.is_file() else b""
        legacy_script = script.replace(f"# {COMMAND}\n".encode(), f"# {LEGACY_NAME}\n".encode(), 1)
        configured = any(
            command == value(repo, "config", "--get", f"hook.{label}-{name}.command", optional=True)
            and name == value(repo, "config", "--get", f"hook.{label}-{name}.event", optional=True)
            for label in (COMMAND, LEGACY_NAME)
        )
        if not path.is_symlink() and previous in {script, legacy_script}:
            if previous == legacy_script:
                atomic_write(path, script)
            path.chmod(path.stat().st_mode | 0o111)
        elif configured:
            continue
        elif custom or path.exists() or path.is_symlink():
            if action.encode("utf-8") in previous:
                continue
            if use_config_hooks:
                key = f"hook.{COMMAND}-{name}"
                git(repo, "config", "--local", f"{key}.command", command)
                git(repo, "config", "--local", f"{key}.event", name)
                print(f"已在仓库 Git 配置中接入 {name}")
            else:
                print(f"请将命令接入当前 {name}（{path}）")
                print(action)
        else:
            hooks.mkdir(parents=True, exist_ok=True)
            with path.open("xb") as output:
                output.write(script)
            path.chmod(0o755)
            print(f"已安装 {name}")


START = f"<!-- {COMMAND}:start -->"
END = f"<!-- {COMMAND}:end -->"
LANDED_START = f"<!-- {COMMAND}-landed:start -->"
LANDED_END = f"<!-- {COMMAND}-landed:end -->"


def upsert_body(path, block, start=START, end=END):
    raw = path.read_bytes() if path.exists() else b""
    bom = b"\xef\xbb\xbf" if raw.startswith(b"\xef\xbb\xbf") else b""
    body = raw[len(bom):].decode("utf-8")
    newline = "\r\n" if "\r\n" in body else "\n"
    section = newline.join([start, *block.splitlines(), end])
    legacy = (start.replace(COMMAND, LEGACY_NAME, 1), end.replace(COMMAND, LEGACY_NAME, 1))
    pairs = [(first, last) for first, last in ((start, end), legacy) if first in body or last in body]
    if pairs:
        first, last = pairs[0]
        if len(pairs) != 1 or body.count(first) != 1 or body.count(last) != 1 or body.index(first) > body.index(last):
            raise ValueError("PR 统计区块的标记不完整或重复，请核对正文。")
        text = body[:body.index(first)] + section + body[body.index(last) + len(last):]
    else:
        sep = "" if not body or body.endswith(newline * 2) else newline if body.endswith(newline) else newline * 2
        text = body + sep + section + newline
    atomic_write(path, bom + text.encode("utf-8"))


def input_path(path):
    return Path(os.environ.get("GIT_PREFIX", "")) / path


def show_report(repo, args):
    from receipts import parent_tree
    from snapshots import markdown, pr_range, snapshot

    source = None
    if args.action == "pr":
        before, after = pr_range(repo, args.base, args.head)
    elif args.action == "landed":
        before, after = revision(repo, args.before), revision(repo, args.after)
        if value(repo, "merge-base", before, after, optional=True) != before:
            raise ValueError("合入前 SHA 必须是合入后 SHA 的祖先。")
        if bool(args.base) != bool(args.head):
            raise ValueError("请同时指定 --base 和 --head 以便映射原 PR 的归因。")
        if args.head:
            source = pr_range(repo, args.base, args.head)
            if value(repo, "merge-base", source[0], before, optional=True) != source[0]:
                raise ValueError("PR 共同祖先必须属于合入前的目标历史。")
    else:
        after = revision(repo, args.commit)
        before = parent_tree(repo, after)
    kind = "commit" if args.action == "show-commit" else args.action
    report = snapshot(repo, kind, before, after, map(input_path, args.evidence_file), source)
    if args.body_file:
        markers = (LANDED_START, LANDED_END) if kind == "landed" else (START, END)
        upsert_body(input_path(args.body_file), markdown(report), *markers)
    elif args.json:
        print(json.dumps(report, ensure_ascii=False, indent=2))
    else:
        block = markdown(report)
        if kind == "pr":
            print(f"{START}\n{block}\n{END}")
        elif kind == "landed":
            print(f"{LANDED_START}\n{block}\n{LANDED_END}")
        else:
            print(block)


def audit(repo, args):
    from history_sources import paths
    from session_audit import audit_dir, backfill
    from snapshots import pr_range

    if args.lookback_days is not None and args.lookback_days < 1:
        raise ValueError("--lookback-days 必须至少为 1。")
    for name in ("qwen_transcript", "opencode_export", "qwen_home", "opencode_db"):
        setattr(args, name, list(map(input_path, getattr(args, name))))
    args.session_root = [path if paths(path).is_absolute() else str(input_path(path).resolve())
                         for path in args.session_root]
    renames = {}
    for old, new in args.rename:
        old, new = (item.replace("\\", "/") for item in (old, new))
        for name in (old, new):
            if any(part in ("", ".", "..") for part in name.split("/")) or paths(name).drive or "\0" in name:
                raise ValueError("--rename 需要两个仓库相对文件路径。")
        if old == new or old in renames.values() or new in renames:
            raise ValueError("--rename 的旧路径和新路径必须一一对应。")
        renames[new] = old
    args.rename = renames
    base, head = pr_range(repo, args.base, args.head)
    records, summary = backfill(repo, base, head, args)
    if args.out:
        target = input_path(args.out)
        data = {"schema": "ai-line-audit/v1", "commits": records}
        if renames:
            data["declared_renames"] = renames
        atomic_write(target, json.dumps(data, ensure_ascii=True, indent=2).encode("utf-8") + b"\n")
    else:
        for sha, record in records.items():
            data = json.dumps(record, ensure_ascii=True, sort_keys=True).encode("utf-8")
            digest = hashlib.sha256(data).hexdigest()
            atomic_write(audit_dir(repo) / sha / (digest + ".json"), data)
    print(json.dumps({"before": base, "after": head, **summary}, ensure_ascii=False, indent=2))


def commit_changes(arguments):
    paths = []
    while arguments[:1] == ["--stage"]:
        if len(arguments) < 2 or arguments[1] == "--":
            raise ValueError("请为 --stage 提供要暂存的文件路径。")
        paths.append(arguments[1])
        arguments = arguments[2:]
    # Pass the remaining native Git options and pathspecs through unchanged.
    separator = arguments.index("--") if "--" in arguments else len(arguments)
    working_dir = os.environ.get("GIT_PREFIX") or "."
    if paths:
        git(working_dir, "add", "--", *paths)
    commit_mode = "amend" if "--amend" in arguments[:separator] else "normal"
    return subprocess.call(["git", "-c", "ailines.commitmode=" + commit_mode, "commit",
                            *arguments], cwd=working_dir)


def main(argv):
    parser = argparse.ArgumentParser(prog=COMMAND, description=__doc__)
    sub = parser.add_subparsers(dest="action", required=True)
    sub.add_parser("install").add_argument("--agent", choices=("qwen", "opencode", "both"), default="qwen")
    sub.add_parser("init", help="配置当前仓库的 AI 写入采集和 Git 钩子").add_argument(
        "--agent", choices=("qwen", "opencode", "both"), default="qwen",
    )
    sub.add_parser("install-command", help="在 PATH 目录生成终端启动器").add_argument("--bin-dir", type=Path, required=True)
    sub.add_parser("push", help="推送当前分支").add_argument("--remote")
    sub.add_parser("capture").add_argument("--agent", choices=("qwen", "opencode"), default="qwen")
    sub.add_parser("advance")
    sub.add_parser("stamp").add_argument("message", type=Path)
    pr = sub.add_parser("pr", help="创建或更新 GitHub PR，或预览统计")
    pr.add_argument("--base", help="目标分支，预览时也可使用 Git 引用或 SHA")
    pr.add_argument("--head", help="预览时指定源 SHA，默认 HEAD")
    mode = pr.add_mutually_exclusive_group()
    mode.add_argument("--publish", action="store_true", help="发布到 GitHub，可和 --base 一起使用")
    mode.add_argument("--preview", action="store_true", help="只计算和显示统计")
    pr.add_argument("--remote", help="发布 PR 时使用的 GitHub 远端")
    pr.add_argument("--title")
    pr.add_argument("--draft", action="store_true")
    landed = sub.add_parser("landed", help="按目标分支实际合入区间复算")
    landed.add_argument("--before", required=True)
    landed.add_argument("--after", required=True)
    landed.add_argument("--base", help="原 PR 的目标快照")
    landed.add_argument("--head", help="原 PR 的源 SHA，可恢复 squash/rebase 后的归因")
    commit = sub.add_parser("show-commit")
    commit.add_argument("--commit", default="HEAD")
    for report in (pr, landed, commit):
        report.add_argument("--evidence-file", type=Path, action="append", default=[])
        output = report.add_mutually_exclusive_group()
        output.add_argument("--json", action="store_true")
        if report is not commit:
            output.add_argument("--body-file", type=Path)
    commit.set_defaults(body_file=None)
    history = sub.add_parser("backfill", help="用本地会话补审已有 PR 的提交")
    history.add_argument("--base", required=True)
    history.add_argument("--head", default="HEAD")
    history.add_argument("--qwen-transcript", type=Path, action="append", default=[])
    history.add_argument("--opencode-export", type=Path, action="append", default=[])
    history.add_argument("--qwen-home", type=Path, action="append", default=[], help="额外的 Qwen 会话目录")
    history.add_argument("--opencode-db", type=Path, action="append", default=[], help="只读扫描 OpenCode 会话数据库")
    history.add_argument("--session-root", action="append", default=[])
    history.add_argument("--rename", action="append", nargs=2, metavar=("OLD_PATH", "NEW_PATH"), default=[],
                         help="补充审计员已核实的重命名，可重复")
    history.add_argument("--exports-only", action="store_true", help="只读显式指定的会话来源")
    history.add_argument("--lookback-days", type=int, help="只读取最早待补审提交前指定天数内的写入，默认不限")
    history.add_argument("--out", type=Path, help="将补审行证据写到可复用的 JSON 文件")
    team = sub.add_parser("team-report", help="按日期汇总已合入的 GitHub PR 和历史逐行 CSV")
    team.add_argument("--from", dest="start", required=True, type=date.fromisoformat, help="起始日期，含当天")
    team.add_argument("--to", dest="end", required=True, type=date.fromisoformat, help="结束日期，含当天")
    team.add_argument("--branch", help="目标分支，默认 GitHub 默认分支")
    team.add_argument("--remote", default="origin", help="GitHub 远端，默认 origin")
    team.add_argument("--history-csv", action="append", default=[], type=Path,
                      help="逐行 CSV 文件，或包含 local-evidence.csv 的目录，可重复")
    team.add_argument("--evidence-file", type=Path, action="append", default=[], help="backfill 导出的逐行 JSON，可重复")
    team.add_argument("--out", type=Path, default=Path("ai-lines-team.csv"), help="输出的团队报表 CSV")
    inventory = sub.add_parser("inventory", help="扫描本机会话并按 Git 仓库归档文件和写入量")
    inventory_scope = inventory.add_mutually_exclusive_group()
    inventory_scope.add_argument("--repo", type=Path, help="指定一个工作副本，默认当前仓库")
    inventory_scope.add_argument("--all", dest="all_projects", action="store_true", help="盘点全部可读本机项目")
    inventory.add_argument("--from", dest="start", type=date.fromisoformat, help="起始日期，默认不限")
    inventory.add_argument("--to", dest="end", type=date.fromisoformat, help="结束日期，默认不限")
    inventory.add_argument("--out-root", type=Path, help="报表固定根目录")
    inventory.add_argument("--qwen-home", action="append", default=[], type=Path, help="Qwen 数据目录，可重复")
    inventory.add_argument("--qwen-transcript", action="append", default=[], type=Path)
    inventory.add_argument("--opencode-export", action="append", default=[], type=Path)
    inventory.add_argument("--opencode-db", action="append", default=[], type=Path,
                           help="只读扫描指定的 OpenCode 数据库，可重复")
    inventory.add_argument("--exports-only", action="store_true", help="仅读取显式指定的导出")
    outcome = sub.add_parser("report", help="按仓库归档 Git 提交和 PR 入库报表")
    outcome.add_argument("--repo", type=Path, help="指定一个工作副本，默认当前仓库")
    outcome.add_argument("--from", dest="start", required=True, type=date.fromisoformat)
    outcome.add_argument("--to", dest="end", required=True, type=date.fromisoformat)
    outcome.add_argument("--remote", default="origin", help="提交所属远端，默认 origin")
    outcome.add_argument("--branch", help="PR 目标分支，默认远端默认分支")
    outcome.add_argument("--history-csv", action="append", default=[], type=Path)
    outcome.add_argument("--evidence-file", type=Path, action="append", default=[], help="backfill 导出的逐行 JSON，可重复")
    outcome.add_argument("--out-root", type=Path, help="报表固定根目录")
    outcome.add_argument("--commits-only", action="store_true", help="仅统计远端可见提交")
    sub.add_parser("commit", help="提交已暂存改动，或用 --stage PATH 同时暂存指定文件")
    if argv[:1] == ["commit"]:
        return commit_changes(argv[1:])
    args = parser.parse_args(argv)
    if args.action == "install-command":
        install_command(input_path(args.bin_dir))
        return
    if args.action == "capture":
        handler = capture_opencode if args.agent == "opencode" else capture_qwen
        handler(json.load(sys.stdin.buffer))
        return
    if args.action == "inventory":
        from inventory import run
        return run(args, input_path, atomic_write)
    source_dir = input_path(args.repo) if args.action == "report" and args.repo else "."
    repo = Path(value(source_dir, "rev-parse", "--show-toplevel"))
    if args.action in {"pr", "landed", "backfill", "show-commit", "team-report", "report"} and value(
        repo, "rev-parse", "--is-shallow-repository",
    ) == "true":
        raise ValueError("该工作副本是浅克隆，请补全 Git 历史后复算。")
    if args.action in {"init", "install"}:
        install(repo, args.agent, init=args.action == "init")
    elif args.action == "push":
        from workflow import push
        return push(repo, args.remote)
    elif args.action == "advance":
        advance(repo)
    elif args.action == "stamp":
        from receipts import stamp
        stamp(repo, args.message)
    elif args.action == "backfill":
        audit(repo, args)
    elif args.action == "team-report":
        from team_report import run
        return run(repo, args, input_path, atomic_write)
    elif args.action == "report":
        from outcome_report import run
        return run(repo, args, input_path, atomic_write)
    elif args.action == "pr":
        local_output = args.head or args.json or args.body_file
        publishing = args.publish or args.remote or args.title or args.draft
        if (args.preview and publishing) or (publishing and local_output):
            parser.error("发布 PR 参数不能与 --preview、--head、--json 或 --body-file 混用。")
        if publishing or not (args.preview or args.base or local_output):
            from workflow import publish_pr
            publish_pr(repo, args, tuple(map(input_path, args.evidence_file)), upsert_body)
        else:
            if not args.base:
                parser.error("预览 PR 时需要明确 --base。")
            args.head = args.head or "HEAD"
            show_report(repo, args)
    else:
        show_report(repo, args)


if __name__ == "__main__":
    try:
        sys.exit(main(sys.argv[1:]))
    except (ValueError, OSError, sqlite3.Error, csv.Error) as error:
        sys.exit(f"{COMMAND}: {error}")
