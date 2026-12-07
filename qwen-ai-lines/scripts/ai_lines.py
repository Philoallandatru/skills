"""Install the Qwen/Git integration or update a commit or pull request locally."""

from __future__ import annotations

import argparse
import hashlib
import json
import os
import shlex
import sqlite3
import subprocess
import sys
import tempfile
from pathlib import Path

from evidence import advance, capture_opencode, capture_qwen
from git_lines import git, revision, value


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


def install_qwen(repo):
    settings = repo / ".qwen" / "settings.json"
    hook = {"matcher": "^(edit|replace|write_file)$",
            "hooks": [{"type": "command", "command": "git ai-lines capture"}]}
    try:
        config = json.loads(settings.read_text(encoding="utf-8-sig")) if settings.exists() else {}
        event = config.setdefault("hooks", {}).setdefault("PostToolUse", [])
        if not isinstance(event, list):
            raise ValueError("hooks.PostToolUse 需要为数组")
        if hook not in event:
            event.append(hook)
            atomic_write(settings, (json.dumps(config, ensure_ascii=False, indent=2) + "\n").encode("utf-8"))
    except (ValueError, AttributeError):
        print(f"请在现有 {settings} 的 hooks.PostToolUse 数组内加入以下配置。")
        print(json.dumps(hook, indent=2))
    print("重新启动 Qwen，在 /hooks 确认 PostToolUse 已启用。")


def install(repo, agent):
    command = "!" + shlex.join([Path(sys.executable).as_posix(), "-X", "utf8", "-B",
                                Path(__file__).resolve().as_posix()])
    alias = value(repo, "config", "--get", "alias.ai-lines", optional=True)
    if alias and alias != command:
        raise ValueError("git ai-lines 已指向其他命令，请先核对 git config --get alias.ai-lines。")
    if agent in {"opencode", "both"}:
        plugin = repo / ".opencode" / "plugins" / "qwen-ai-lines.js"
        content = Path(__file__).with_name("opencode-plugin.js").read_bytes()
        installed = plugin.read_bytes() if plugin.exists() else b""
        if installed and installed != content and not installed.startswith(content.splitlines()[0]):
            raise ValueError(f"已有内容不同的 OpenCode 插件 {plugin}，请先核对。")
        if installed != content:
            atomic_write(plugin, content)
        print(f"已启用 OpenCode 插件 {plugin}，重新启动 OpenCode 加载。")
    if agent in {"qwen", "both"}:
        install_qwen(repo)
    git(repo, "config", "--local", "alias.ai-lines", command)
    custom = value(repo, "config", "--get", "core.hooksPath", optional=True)
    hooks = Path(value(repo, "rev-parse", "--path-format=absolute", "--git-path", "hooks"))
    for name, action in (("commit-msg", 'git ai-lines stamp "$1"'), ("post-commit", "git ai-lines advance")):
        path = hooks / name
        script = f"#!/bin/sh\n# qwen-ai-lines\n{action}\n".encode("utf-8")
        if path.is_file() and path.read_bytes() == script:
            path.chmod(path.stat().st_mode | 0o111)
        elif custom or path.exists() or path.is_symlink():
            print(f"接入已有 {name}（{path}）：{action}")
        else:
            hooks.mkdir(parents=True, exist_ok=True)
            with path.open("xb") as output:
                output.write(script)
            path.chmod(0o755)
            print(f"已安装 {name}")


START = "<!-- qwen-ai-lines:start -->"
END = "<!-- qwen-ai-lines:end -->"
LANDED_START = "<!-- qwen-ai-lines-landed:start -->"
LANDED_END = "<!-- qwen-ai-lines-landed:end -->"


def upsert_body(path, block, start=START, end=END):
    raw = path.read_bytes() if path.exists() else b""
    bom = b"\xef\xbb\xbf" if raw.startswith(b"\xef\xbb\xbf") else b""
    body = raw[len(bom):].decode("utf-8")
    newline = "\r\n" if "\r\n" in body else "\n"
    section = newline.join([start, *block.splitlines(), end])
    if start in body or end in body:
        if body.count(start) != 1 or body.count(end) != 1 or body.index(start) > body.index(end):
            raise ValueError("PR 统计区块的标记不完整或重复，请核对正文。")
        text = body[:body.index(start)] + section + body[body.index(end) + len(end):]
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

    if args.lookback_days < 1:
        raise ValueError("--lookback-days 必须至少为 1。")
    args.qwen_transcript = list(map(input_path, args.qwen_transcript))
    args.opencode_export = list(map(input_path, args.opencode_export))
    args.session_root = [path if paths(path).is_absolute() else str(input_path(path).resolve())
                         for path in args.session_root]
    base, head = pr_range(repo, args.base, args.head)
    records, summary = backfill(repo, base, head, args)
    if args.out:
        target = input_path(args.out)
        data = {"schema": "ai-line-audit/v1", "commits": records}
        atomic_write(target, json.dumps(data, ensure_ascii=True, indent=2).encode("utf-8") + b"\n")
    else:
        for sha, record in records.items():
            data = json.dumps(record, ensure_ascii=True, sort_keys=True).encode("utf-8")
            digest = hashlib.sha256(data).hexdigest()
            atomic_write(audit_dir(repo) / sha / (digest + ".json"), data)
    print(json.dumps({"before": base, "after": head, **summary}, ensure_ascii=False, indent=2))


def main(argv):
    parser = argparse.ArgumentParser(description=__doc__)
    sub = parser.add_subparsers(dest="action", required=True)
    sub.add_parser("install").add_argument("--agent", choices=("qwen", "opencode", "both"), default="qwen")
    sub.add_parser("capture").add_argument("--agent", choices=("qwen", "opencode"), default="qwen")
    sub.add_parser("advance")
    sub.add_parser("stamp").add_argument("message", type=Path)
    pr = sub.add_parser("pr")
    pr.add_argument("--base", required=True, help="PR 的实际目标分支或 SHA")
    pr.add_argument("--head", default="HEAD")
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
    history.add_argument("--session-root", action="append", default=[])
    history.add_argument("--exports-only", action="store_true")
    history.add_argument("--lookback-days", type=int, default=30)
    history.add_argument("--out", type=Path, help="将补审行证据写到可复用的 JSON 文件")
    sub.add_parser("commit", help="传递普通 git commit 参数，可准确识别 --amend 和 -C")
    if argv[:1] == ["commit"]:
        options = argv[1:argv.index("--")] if "--" in argv else argv[1:]
        mode = "amend" if "--amend" in options else "normal"
        return subprocess.call(["git", "-c", "qwenlines.commitmode=" + mode, "commit", *argv[1:]],
                               cwd=os.environ.get("GIT_PREFIX") or ".")
    args = parser.parse_args(argv)
    if args.action == "capture":
        handler = capture_opencode if args.agent == "opencode" else capture_qwen
        handler(json.load(sys.stdin.buffer))
        return
    repo = Path(value(".", "rev-parse", "--show-toplevel"))
    if args.action in {"pr", "landed", "backfill", "show-commit"} and value(
        repo, "rev-parse", "--is-shallow-repository",
    ) == "true":
        raise ValueError("该工作副本是浅克隆，请补全 Git 历史后复算。")
    if args.action == "install":
        install(repo, args.agent)
    elif args.action == "advance":
        advance(repo)
    elif args.action == "stamp":
        from receipts import stamp
        stamp(repo, args.message)
    elif args.action == "backfill":
        audit(repo, args)
    else:
        show_report(repo, args)


if __name__ == "__main__":
    try:
        sys.exit(main(sys.argv[1:]))
    except (ValueError, OSError, sqlite3.Error) as error:
        sys.exit(f"qwen-ai-lines: {error}")
