"""Install the Qwen/Git integration or update a commit or pull request locally."""

from __future__ import annotations

import argparse
import json
import os
import shlex
import sqlite3
import subprocess
import sys
import tempfile
from pathlib import Path

from evidence import advance, capture
from git_lines import git, value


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


def install(repo):
    command = "!" + shlex.join([Path(sys.executable).as_posix(), "-X", "utf8", "-B",
                                Path(__file__).resolve().as_posix()])
    alias = value(repo, "config", "--get", "alias.ai-lines", optional=True)
    if alias and alias != command:
        raise ValueError("git ai-lines 已指向其他命令，请先核对 git config --get alias.ai-lines。")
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
    print("重新启动 Qwen，在 /hooks 确认 PostToolUse 已启用。")


START = "<!-- qwen-ai-lines:start -->"
END = "<!-- qwen-ai-lines:end -->"


def upsert_body(path, block):
    raw = path.read_bytes() if path.exists() else b""
    bom = b"\xef\xbb\xbf" if raw.startswith(b"\xef\xbb\xbf") else b""
    body = raw[len(bom):].decode("utf-8")
    newline = "\r\n" if "\r\n" in body else "\n"
    section = newline.join([START, *block.splitlines(), END])
    if START in body or END in body:
        if body.count(START) != 1 or body.count(END) != 1 or body.index(START) > body.index(END):
            raise ValueError("PR 统计区块的标记不完整或重复，请核对正文。")
        text = body[:body.index(START)] + section + body[body.index(END) + len(END):]
    else:
        sep = "" if not body or body.endswith(newline * 2) else newline if body.endswith(newline) else newline * 2
        text = body + sep + section + newline
    atomic_write(path, bom + text.encode("utf-8"))


def main(argv):
    parser = argparse.ArgumentParser(description=__doc__)
    sub = parser.add_subparsers(dest="action", required=True)
    for name in ("install", "capture", "advance"):
        sub.add_parser(name)
    sub.add_parser("stamp").add_argument("message", type=Path)
    pr = sub.add_parser("pr")
    pr.add_argument("--base", required=True, help="PR 的实际目标分支或 SHA")
    pr.add_argument("--head", default="HEAD")
    pr.add_argument("--body-file", type=Path, help="写入或原位更新 UTF-8 PR 描述文件")
    sub.add_parser("commit", help="传递普通 git commit 参数，可准确识别 --amend 和 -C")
    if argv[:1] == ["commit"]:
        options = argv[1:argv.index("--")] if "--" in argv else argv[1:]
        mode = "amend" if "--amend" in options else "normal"
        return subprocess.call(["git", "-c", "qwenlines.commitmode=" + mode, "commit", *argv[1:]],
                               cwd=os.environ.get("GIT_PREFIX") or ".")
    args = parser.parse_args(argv)
    if args.action == "capture":
        capture(json.load(sys.stdin.buffer))
        return
    repo = Path(value(".", "rev-parse", "--show-toplevel"))
    if args.action == "install":
        install(repo)
    elif args.action == "advance":
        advance(repo)
    else:
        from receipts import pr_block, stamp
        if args.action == "stamp":
            stamp(repo, args.message)
        else:
            block = pr_block(repo, args.base, args.head)
            if args.body_file:
                path = Path(os.environ.get("GIT_PREFIX", "")) / args.body_file
                upsert_body(path, block)
            else:
                print(f"{START}\n{block}\n{END}")


if __name__ == "__main__":
    try:
        sys.exit(main(sys.argv[1:]))
    except (ValueError, OSError, sqlite3.Error) as error:
        sys.exit(f"qwen-ai-lines: {error}")
