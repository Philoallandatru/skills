"""Push one branch and publish its line-attributed GitHub pull request."""

from __future__ import annotations

import html
import json
import re
import subprocess
import tempfile
from pathlib import Path
from urllib.parse import urlsplit

from git_lines import branch, git, revision, value
from snapshots import markdown, pr_range, snapshot


def config(repo, key):
    return value(repo, "config", "--get", key, optional=True)


def push_target(repo, preferred=None):
    local = branch(repo)
    if not local.startswith("refs/heads/"):
        raise ValueError("请先切换到要发布的本地分支。")
    name = local.removeprefix("refs/heads/")
    tracked = config(repo, f"branch.{name}.remote")
    remote = (preferred or config(repo, f"branch.{name}.pushRemote")
              or config(repo, "remote.pushDefault") or tracked or "origin")
    if remote not in value(repo, "remote").splitlines():
        raise ValueError("找不到推送远端。请配置 origin 或通过 --remote 指定已有远端。")
    dest = config(repo, f"branch.{name}.merge") if remote == tracked else ""
    dest = dest or local
    if not dest.startswith("refs/heads/"):
        raise ValueError("推送目标需要是远端分支。")
    return remote, local, dest


def push(repo, preferred=None):
    remote, local, dest = push_target(repo, preferred)
    return subprocess.call(["git", "push", "--set-upstream", "--", remote, f"{local}:{dest}"], cwd=repo)


def github_repository(url):
    if "://" in url:
        info = urlsplit(url)
        host, path = info.hostname, info.path
    else:
        scp = re.fullmatch(r"(?:[^@/:]+@)?([^/:]+):(.+)", url)
        host, path = scp.groups() if scp else (None, "")
    if host not in {"github.com", "ssh.github.com"}:
        raise ValueError("自动发布 PR 需要 GitHub 远端。可用 pr --preview --base <目标引用> 生成描述。")
    name = path.strip("/").removesuffix(".git")
    if not re.fullmatch(r"[A-Za-z0-9_.-]+/[A-Za-z0-9_.-]+", name):
        raise ValueError("无法从 GitHub 远端识别仓库。")
    return "github.com/" + name


def gh(repo, repository, *args):
    if args[:2] == ("repo", "view"):
        command = ["gh", "repo", "view", repository, *args[2:]]
    elif args[:1] == ("api",):
        command = ["gh", *args, "--hostname", repository.split("/", 1)[0]]
    else:
        command = ["gh", *args, "--repo", repository]
    try:
        result = subprocess.run(command, cwd=repo,
                                capture_output=True, encoding="utf-8", errors="replace")
    except FileNotFoundError as error:
        raise ValueError("请安装 GitHub CLI 并运行 gh auth login。") from error
    if result.returncode:
        raise ValueError(result.stderr.strip() or "GitHub CLI 请求失败。")
    return result.stdout.strip()


def open_pull_request(repo, repository, name, base):
    found = json.loads(gh(repo, repository, "pr", "list", "--head", name, "--state", "open",
                          "--limit", "100", "--json", "number,baseRefName,isCrossRepository"))
    candidates = [item for item in found if not item["isCrossRepository"]
                  and (not base or item["baseRefName"] == base)]
    if len(candidates) > 1:
        branches = ", ".join(sorted({item["baseRefName"] for item in candidates}))
        raise ValueError(f"此源分支有多个 PR。请用 pr --publish --base <目标分支> 指定其中一个（{branches}）。")
    return candidates[0] if candidates else None


def published_range(repo, remote, source, base):
    target = f"refs/heads/{base}"
    git(repo, "check-ref-format", target)
    if source == target:
        raise ValueError("源分支和目标分支相同，请先切换到功能分支。")
    # Read both tips from one fetch. Do not change the checkout or FETCH_HEAD.
    prefix = f"refs/remotes/{remote}/"
    source_ref = prefix + source.removeprefix("refs/heads/")
    base_ref = prefix + base
    git(repo, "fetch", "--no-tags", "--no-recurse-submodules", "--no-write-fetch-head", "--", remote,
        f"+{source}:{source_ref}", f"+{target}:{base_ref}")
    before, after = pr_range(repo, base_ref, source_ref)
    if after != revision(repo, "HEAD"):
        raise ValueError("本地 HEAD 与远端源分支不同。请同步分支或先运行 ai-lines push。")
    if before == after:
        raise ValueError("源分支的提交已包含在目标分支里。")
    return before, after


def publish_pr(repo, args, evidence_files, upsert_body):
    remote, local, source = push_target(repo, args.remote)
    source_name = source.removeprefix("refs/heads/")
    local_name = local.removeprefix("refs/heads/")
    repository = github_repository(value(repo, "remote", "get-url", "--push", remote))
    if github_repository(value(repo, "remote", "get-url", remote)).lower() != repository.lower():
        raise ValueError("该远端的读取和推送 URL 指向不同仓库，请指定同一 GitHub 仓库的远端。")
    chosen = args.base.removeprefix(f"{remote}/").removeprefix("refs/heads/") if args.base else None
    existing = open_pull_request(repo, repository, source_name, chosen)
    base = chosen or (existing["baseRefName"] if existing else None)
    if not base:
        base = config(repo, f"branch.{local_name}.gh-merge-base")
    if not base:
        data = json.loads(gh(repo, repository, "repo", "view", "--json", "defaultBranchRef"))
        base = data["defaultBranchRef"]["name"]
    before, after = published_range(repo, remote, source, base)
    block = markdown(snapshot(repo, "pr", before, after, evidence_files))

    if existing:
        number = str(existing["number"])
        details = json.loads(gh(repo, repository, "pr", "view", number,
                                "--json", "body,url,headRefOid,baseRefName"))
        if details["headRefOid"] != after or details["baseRefName"] != base:
            raise ValueError("GitHub 上的 PR 分支刚刚发生调整，请重新运行命令。")
        body = details["body"]
        command = ["pr", "edit", number]
        if args.title:
            command += ["--title", args.title]
    else:
        subjects = value(repo, "log", "--reverse", "--topo-order", "--format=%s", f"{before}..{after}").splitlines()
        subjects = subjects or [local_name]
        body = "## 变更\n\n" + "\n".join(f"- {html.escape(subject)}" for subject in subjects) + "\n"
        command = ["pr", "create", "--base", base, "--head", source_name,
                   "--title", args.title or subjects[0]]
        if args.draft:
            command.append("--draft")

    with tempfile.TemporaryDirectory(prefix="ai-lines-pr-") as directory:
        path = Path(directory) / "description.md"
        path.write_bytes(body.encode("utf-8"))
        upsert_body(path, block)
        if existing and not args.title and path.read_bytes() == body.encode("utf-8"):
            print(details["url"])
        else:
            print(gh(repo, repository, *command, "--body-file", str(path)))
