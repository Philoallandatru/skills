"""Store reports in a stable directory derived from the Git remote."""

from __future__ import annotations

import csv
import io
import json
import os
import re
from datetime import datetime
from functools import lru_cache
from hashlib import sha256
from pathlib import Path
from urllib.parse import urlsplit
from uuid import uuid4

from git_lines import value
from team_report import SHANGHAI


def safe_folder(name):
    simple = re.sub(r"[^A-Za-z0-9_.-]", "-", name).strip(".-")
    if simple == name and 1 <= len(simple) <= 110 and not re.fullmatch(
        r"(?i)(con|prn|aux|nul|com[1-9]|lpt[1-9])(?:\..+)?", simple,
    ):
        return simple
    return f"{simple[:80] or 'project'}-{sha256(name.encode()).hexdigest()[:10]}"


@lru_cache(maxsize=2048)
def git_identity(repo, remote="origin"):
    remote_url = value(repo, "remote", "get-url", remote, optional=True)
    if "://" in remote_url:
        parsed = urlsplit(remote_url)
        host, path = parsed.hostname, parsed.path
    else:
        ssh = re.fullmatch(r"(?:[^@/:]+@)?([^/:]{2,}):(.+)", remote_url)
        host, path = ssh.groups() if ssh else (None, "")
    if host and path.strip("/"):
        # Never persist usernames, credentials, queries or fragments from a remote URL.
        host = "github.com" if host.lower() == "ssh.github.com" else host.lower()
        identity = "/".join((host, path.strip("/").removesuffix(".git")))
        if host == "github.com":
            identity = identity.lower()
        return identity
    common_git = value(repo, "rev-parse", "--path-format=absolute", "--git-common-dir")
    common_root = Path(common_git).resolve()
    name = common_root.parent.name
    digest = sha256(os.path.normcase(str(common_root)).encode()).hexdigest()[:10]
    return f"local/{name}-{digest}"


def run_directory(root, identity, category, period):
    stamp = datetime.now(SHANGHAI).strftime("%Y%m%d-%H%M%S")
    root = root.expanduser().resolve()
    slug = identity.replace("/", "--")
    if identity != identity.lower() or any("--" in part for part in identity.split("/")):
        slug += "--" + sha256(identity.encode()).hexdigest()[:10]
    directory = root / safe_folder(slug) / category / period / f"{stamp}-{uuid4().hex[:8]}"
    if not directory.resolve().is_relative_to(root):
        raise ValueError("报表路径必须位于指定的输出根目录下。")
    directory.mkdir(parents=True, exist_ok=False)
    return directory


def root_path(option):
    return option or Path(os.environ.get("AI_LINES_REPORT_ROOT") or Path.home() / ".ai-lines" / "reports")


def window(start, end, *, optional=False):
    if (start is None) != (end is None) or (start is None and not optional):
        raise ValueError("请同时指定 --from 和 --to。")
    if start and start > end:
        raise ValueError("起始日期须早于或等于结束日期。")
    return f"{start}_to_{end}" if start else "all"


def json_bytes(data):
    return (json.dumps(data, ensure_ascii=False, indent=2, default=str) + "\n").encode("utf-8")


def csv_bytes(fields, rows):
    output = io.StringIO(newline="")
    writer = csv.DictWriter(output, fieldnames=fields)
    writer.writeheader()
    for row in rows:
        writer.writerow({key: "'" + cell if isinstance(cell, str) and cell.lstrip().startswith(("=", "+", "-", "@"))
                         else cell for key, cell in row.items()})
    return output.getvalue().encode("utf-8-sig")
