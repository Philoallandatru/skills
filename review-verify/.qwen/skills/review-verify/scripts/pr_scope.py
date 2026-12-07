"""Pin a PR comparison and prepare its diff for read-only Qwen subagents."""

import argparse
import json
from pathlib import Path
import subprocess
import tempfile


def git(*args, cwd=None):
    proc = subprocess.run(["git", *args], cwd=cwd, capture_output=True, check=False)
    if proc.returncode:
        raise ValueError(proc.stderr.decode("utf-8", errors="replace").strip())
    return proc.stdout


def commit(ref, root):
    return git("rev-parse", "--verify", "--end-of-options", f"{ref}^{{commit}}", cwd=root).decode().strip()


def prepare(base, head):
    root = Path(git("rev-parse", "--show-toplevel").decode().strip())
    head_sha = commit(head, root)
    if commit("HEAD", root) != head_sha:
        raise ValueError("Run the review from a checkout at the requested PR head.")
    if git("status", "--porcelain", "--untracked-files=no", cwd=root):
        raise ValueError("Tracked files differ from the PR head. Use a clean checkout at that commit.")
    merge_base = git("merge-base", commit(base, root), head_sha, cwd=root).decode().strip()
    diff = git("diff", "--no-color", "--no-ext-diff", "--no-textconv", "--find-renames",
               merge_base, head_sha, "--", cwd=root)
    if not diff.strip():
        raise ValueError("The requested PR range contains no changes.")
    text_paths = []
    stats = git("diff", "--no-ext-diff", "--no-textconv", "--no-renames", "--diff-filter=ACMRT",
                "--numstat", "-z", merge_base, head_sha, "--", cwd=root)
    for entry in stats.strip(b"\0").split(b"\0"):
        if not entry:
            continue
        additions, deletions, name = entry.split(b"\t", 2)
        if additions != b"-" and deletions != b"-":
            text_paths.append(name.decode("utf-8", errors="replace"))
    scratch = root / ".qwen" / "tmp"
    if not scratch.resolve().is_relative_to(root.resolve()):
        raise ValueError("The Qwen scratch directory resolves outside the repository.")
    scratch.mkdir(parents=True, exist_ok=True)
    with tempfile.NamedTemporaryFile(prefix="review-verify-", suffix=".patch", dir=scratch, delete=False) as output:
        output.write(diff)
    return {
        "mode": "pr",
        "base": merge_base,
        "head": head_sha,
        "diff": Path(output.name).relative_to(root).as_posix(),
        "changed_paths": text_paths,
    }


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--base", required=True)
    parser.add_argument("--head", default="HEAD")
    options = parser.parse_args()
    try:
        print(json.dumps(prepare(options.base, options.head)))
    except (OSError, ValueError) as error:
        parser.exit(1, f"{error}\n")
