"""Materialize pinned public reviews without issue links, gold annotations, or Git history."""

import json
import os
from pathlib import Path, PurePosixPath
import shutil
import subprocess
from urllib.request import urlopen
from zipfile import ZipFile


HOME = Path(__file__).resolve().parent
CACHE = HOME / ".cache"
CODIT = "https://huggingface.co/datasets/FM-Agent/Codit-Bench/resolve/d1bfc3ccb2c3f241aefd14622840401e695f8683/data/test.jsonl"
REVIEWBENCH = "https://raw.githubusercontent.com/review-bench/ReviewBench/86b8fd643e7bbcf41d1cdddd54cc450a420075d1/corpus/test"
CCRAB = "https://raw.githubusercontent.com/c-CRAB-Benchmark/dataset/856dfa3102b8996d168c4f195217b7603e1d1bc6/results_preprocessed/preprocess_dataset.jsonl"

AUDITS = {
    "c01": ("30363", "django/utils/numberformat.py", "if abs(exponent) + len(digits) > 200:",
            "Tiny Decimal values take the scientific-notation shortcut before fixed-decimal truncation. "
            "For Decimal('1e-300') at three fractional places the expected output is 0.000. "
            "Reference fix: django/django PR 11206."),
    "c02": ("30543", "django/contrib/admin/checks.py", "elif hasattr(obj.model, item):",
            "ModelAdmin rejects a valid list_display field when the ORM resolves it but its descriptor "
            "raises AttributeError on class access. The hasattr guard prevents _meta.get_field from running. "
            "Reference fix: django/django PR 11551."),
}

PRS = {
    "r01": ("ardevd/jadx-collaboration", "3"),
    "r02": ("allan-mobley-jr/gimmes", "468"),
}


def fetch(url, name):
    CACHE.mkdir(parents=True, exist_ok=True)
    target = CACHE / name
    if not target.is_file():
        partial = target.with_suffix(f".{os.getpid()}.tmp")
        try:
            with urlopen(url) as response, partial.open("wb") as output:
                shutil.copyfileobj(response, output)
            partial.replace(target)
        finally:
            partial.unlink(missing_ok=True)
    return target


def snapshot(root, repo, commit, fallback=None):
    name = f"{repo.replace('/', '--')}-{commit}.zip"
    try:
        archive = fetch(f"https://codeload.github.com/{repo}/zip/{commit}", name)
    except OSError:
        if not fallback:
            raise
        archive = fetch(f"https://codeload.github.com/{fallback}/zip/{commit}", name)
    with ZipFile(archive) as contents:
        for item in contents.infolist():
            entry = PurePosixPath(item.filename)
            relative = entry.parts[1:]
            if item.is_dir() or not relative or any(part in {"..", ".git", ".qwen", ".agents",
                                                            ".claude", "AGENTS.md", "QWEN.md"} for part in relative):
                continue
            if entry.is_absolute() or any("\\" in part or ":" in part for part in relative):
                raise ValueError(f"Unsafe archive entry {item.filename}")
            target = root.joinpath(*relative)
            target.parent.mkdir(parents=True, exist_ok=True)
            # Copy zip members as bytes, including symlink entries as plain files.
            with contents.open(item) as data, target.open("wb") as output:
                shutil.copyfileobj(data, output)


def prepare_audit(case_id, root):
    issue, file, anchor, cause = AUDITS[case_id]
    dataset = fetch(CODIT, "codit-d1bfc3c.jsonl")
    with dataset.open(encoding="utf-8") as stream:
        rows = (json.loads(line) for line in stream)
        task = next(row for row in rows if row["repo"] == "django/django" and str(row["bug_issue"]) == issue)
    snapshot(root, task["repo"], task["buggy_commit"])
    lines = (root / file).read_text(encoding="utf-8").splitlines()
    anchors = [line for line, text in enumerate(lines, 1) if text.strip() == anchor]
    if len(anchors) != 1:
        raise ValueError(f"{case_id}: source anchor must appear once")
    functions = ", ".join(node["id"].split("::", 1)[-1] for node in task["call_graph"]["nodes"])
    request = {"mode": "code", "paths": [file],
               "brief": f"{task['graph_spec']} Focus on these functions: {functions}."}
    return request, [{"id": "G1", "file": file, "start": anchors[0], "end": anchors[0], "cause": cause}]


def prepare_pr(case_id, root):
    repo, number = PRS[case_id]
    dataset = json.loads(fetch(f"{REVIEWBENCH}/test.json", "reviewbench-86b8fd6-test.json").read_bytes())
    task = next(row for row in dataset if row["nwo"] == repo and str(row["pr_number"]) == number)
    base, head = task["base"], task["head"]
    mirror = f"review-bench/{repo.replace('/', '_')}"
    snapshot(root, mirror, head, fallback=repo)
    diff_url = f"https://github.com/{repo}/compare/{base}...{head}.diff"
    diff = fetch(diff_url, f"{repo.replace('/', '--')}-{base}-{head}.diff").read_bytes()
    if not diff.startswith(b"diff --git "):
        raise ValueError(f"{case_id}: expected a unified Git patch")
    (root / "review.patch").write_bytes(diff)
    findings = json.loads(fetch(f"{REVIEWBENCH}/findings.json", "reviewbench-86b8fd6-findings.json").read_bytes())
    selected = [item for item in findings[f"{repo.replace('/', '_')}_{number}-{head[:8]}"]
                if item["category"] in {"correctness", "reliability"}
                and item["scope"] in {"introduced-by-pr", "exacerbated-by-pr"}]
    gold = [{"id": f"G{i}", "file": item["file"], "start": item["start_line"],
             "end": item["end_line"], "cause": item["message"]} for i, item in enumerate(selected, 1)]
    if not gold:
        raise ValueError(f"{case_id}: selected no functional labels")
    request = {"mode": "pr", "diff": "review.patch", "base": base, "head": head,
               "brief": f"{task['title']}\n\n{task['body']}"}
    return request, gold


def prepare_defects4j(_case_id, root):
    # Defects4J v3.0.1, Lang-1, buggy revision from active-bugs.csv.
    snapshot(root, "apache/commons-lang", "396afc3e4693cfee182efe582455f2d97058c068")
    file = "src/main/java/org/apache/commons/lang3/math/NumberUtils.java"
    request = {"mode": "code", "paths": [file],
               "brief": "Review NumberUtils.createNumber. A valid integer string should return a "
                        "representable Number type. Focus on hexadecimal strings and type selection."}
    gold = [{"id": "G1", "file": file, "start": 467, "end": 474,
             "cause": "Hexadecimal integers are assigned a type using raw digit count alone. For example, "
                      "0x80000000 is eight digits but too large for a signed Integer and must widen to Long. "
                      "The same issue exists at the Long boundary. Defects4J Lang-1 has a trigger test."}]
    return request, gold


def prepare_ccrab(_case_id, root):
    dataset = fetch(CCRAB, "ccrab-856dfa3-preprocess.jsonl")
    with dataset.open(encoding="utf-8") as stream:
        tasks = (json.loads(line) for line in stream)
        task = next(row for row in tasks if row["instance_id"] == "python-telegram-bot__python-telegram-bot-4168@96ca73d")
    base = task["base_commit"]
    head = task["commit_to_review"]["head_commit"]
    snapshot(root, task["repo"], base)
    patch = task["commit_to_review"]["patch_to_review"].encode("utf-8")
    applied = subprocess.run(["git", "apply", "--whitespace=nowarn", "-"], input=patch, cwd=root,
                             capture_output=True, check=False)
    if applied.returncode:
        raise ValueError(f"Cannot reconstruct c-CRAB review head: {applied.stderr.decode('utf-8', errors='replace')}")
    (root / "review.patch").write_bytes(patch)
    request = {"mode": "pr", "diff": "review.patch", "base": base, "head": head,
               "brief": f"{task['title']}\n\n{task['body'] or ''}"}
    gold = [{"id": "G1", "file": "telegram/_update.py", "start": 462, "end": 463,
             "cause": "Update.effective_sender omits the Chat sender for channel posts. A channel post "
                      "with sender_chat returns None instead of that Chat. The c-CRAB held-out behavior test "
                      "constructs an Update with a channel Message and asserts its effective_sender."}]
    return request, gold


PUBLIC = {**dict.fromkeys(AUDITS, prepare_audit), **dict.fromkeys(PRS, prepare_pr),
          "d01": prepare_defects4j, "e01": prepare_ccrab}
