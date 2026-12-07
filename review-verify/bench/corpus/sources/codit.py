"""Codit-Bench: 516 repository-scoped code-audit tasks."""

import json
from pathlib import Path

from ..diffmap import old_side_anchors
from ..language import from_paths
from ..model import Case, clip, finding
from ..store import CACHE, download, github_diff, materialize


PIN = "d1bfc3ccb2c3f241aefd14622840401e695f8683"
DATA = f"https://huggingface.co/datasets/FM-Agent/Codit-Bench/resolve/{PIN}/data/test.jsonl"
GOLD_CACHE = CACHE / "codit-gold"


def _rows():
    path = download(DATA, "codit-d1bfc3c.jsonl")
    with path.open(encoding="utf-8") as stream:
        return [json.loads(line) for line in stream if line.strip()]


def _files(row) -> list[str]:
    output = []
    for node in (row.get("call_graph") or {}).get("nodes") or []:
        identifier = str(node.get("id") or "")
        path = identifier.split("::", 1)[0] if "::" in identifier else ""
        if path and path not in output:
            output.append(path)
    return output[:40]


def _derived_gold(row, files, patch):
    anchors = old_side_anchors(patch)
    removed = {}
    current = ""
    for line in patch.splitlines():
        if line.startswith("+++ "):
            target = line[4:].strip()
            current = target[2:] if target.startswith("b/") else target
        elif line.startswith("-") and not line.startswith("---") and current:
            removed.setdefault(current, []).append(line[1:].strip())
    output = []
    for file in files:
        for index, (start, end) in enumerate(anchors.get(file, []), 1):
            code = " / ".join(item for item in removed.get(file, [])[:4] if item)
            cause = f"Reference fix in the solving pull request rewrites this region. {code}".strip()
            output.append(finding(f"G{len(output) + 1}", file, start, end, cause, origin="fix-patch"))
    return output


def cases():
    rows = sorted(_rows(), key=lambda row: (row["repo"], str(row["bug_issue"])))
    output = []
    for position, row in enumerate(rows, 1):
        files = _files(row)
        if not files:
            continue
        spec = clip(row.get("graph_spec") or "", 5000)
        functions = ", ".join(
            str(node.get("id", "")).split("::", 1)[-1]
            for node in (row.get("call_graph") or {}).get("nodes") or [])[:1500]
        brief = f"{spec}\n\nFocus on these functions: {functions}."
        repo = str(row["repo"])
        commit = str(row["buggy_commit"])
        number = int(row["solve_pr"])
        identifier = f"cd{position:03d}"
        placeholder = (finding("G1", files[0], 1, 1,
                               f"Location derived from the fixing pull request #{number}.", derived=True),)

        def prepare(root: Path, row=row, files=files, repo=repo, commit=commit,
                    number=number, brief=brief):
            GOLD_CACHE.mkdir(parents=True, exist_ok=True)
            cached = GOLD_CACHE / f"{row['repo'].replace('/', '--')}-{row['bug_issue']}.json"
            if cached.is_file():
                gold = json.loads(cached.read_text(encoding="utf-8"))
            else:
                patch = github_diff(repo, "", "", pr=number)
                gold = _derived_gold(row, files, patch)
                tmp = cached.with_suffix(".tmp")
                tmp.write_text(json.dumps(gold, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
                tmp.replace(cached)
            materialize(root, repo, commit, files,
                        index={"source": "codit", "issue": row["bug_issue"], "solve_pr": number})
            request = {"mode": "code", "paths": files, "brief": brief}
            return request, [dict(item) for item in gold]

        output.append(Case(id=identifier, source="codit", mode="code", language=from_paths(files),
                           category="code-audit", difficulty="hard" if len(files) > 6 else "medium",
                           title=f"{repo} issue {row['bug_issue']}", repo=repo, head=commit,
                           pr=number, prepare=prepare, reference=placeholder, scope="module",
                           tags=("real-fix", "call-graph", "behavioral-spec")))
    return output
