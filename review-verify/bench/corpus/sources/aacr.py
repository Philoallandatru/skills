"""AACR-Bench v2: 151 PRs from 42 projects across 10 languages."""

from pathlib import Path
import re

from ..diffmap import changed_paths as patch_paths, map_anchor
from ..model import Case, clip, finding
from ..store import github_diff, load_json, materialize


PIN = "f9d7b048b15fb3c9b063333e0141c350bd885fe0"
SAMPLES = (f"https://raw.githubusercontent.com/alibaba/aacr-bench/{PIN}/dataset/v2/positive_samples.json",
           "aacr-v2-positive.json")
NEGATIVE = (f"https://raw.githubusercontent.com/alibaba/aacr-bench/{PIN}/dataset/v1/negative_samples.json",
            "aacr-v1-negative.json")
POSITIVE_V1 = (f"https://raw.githubusercontent.com/alibaba/aacr-bench/{PIN}/dataset/v1/positive_samples.json",
               "aacr-v1-positive.json")
PR_URL = re.compile(r"https://github\.com/(?P<repo>[^/]+/[^/]+)/pull/(?P<number>\d+)")


def _difficulty(lines: int) -> str:
    if lines <= 50:
        return "easy"
    return "medium" if lines <= 220 else "hard"


def _category(comments) -> str:
    labels = {str(item.get("category", "")).lower() for item in comments}
    if any("security" in label for label in labels):
        return "security"
    if any("defect" in label or "bug" in label for label in labels):
        return "correctness"
    return "quality"


def _gold(samples) -> list[dict]:
    output = []
    for index, item in enumerate(samples, 1):
        note = " ".join(str(item.get("note") or "").split())
        file = str(item.get("path") or "").strip()
        line = item.get("from_line")
        if not note or not file or not isinstance(line, int) or line < 1:
            continue
        output.append(finding(f"G{index}", file, line, item.get("to_line") or line, note,
                              side=str(item.get("side") or "right"),
                              category=str(item.get("category") or ""),
                              context=str(item.get("context") or ""),
                              origin="ai" if item.get("is_ai_comment") else "human"))
    return output


def cases():
    dataset = load_json(*SAMPLES)
    negatives = load_json(*NEGATIVE)
    positive_urls = {entry.get("githubPrUrl") for entry in dataset}
    positive_urls.update(entry.get("githubPrUrl") for entry in load_json(*POSITIVE_V1))
    records = [(entry, False, f"ac{position:03d}") for position, entry in enumerate(dataset, 1)]
    clean = [entry for entry in negatives if entry.get("githubPrUrl") not in positive_urls]
    records += [(entry, True, f"ac-clean-{position:03d}") for position, entry in enumerate(clean, 1)]
    output = []
    for entry, is_clean, identifier in records:
        match = PR_URL.match(str(entry.get("githubPrUrl") or ""))
        if not match:
            continue
        gold = [] if is_clean else _gold(entry.get("comments") or [])
        if not gold and not is_clean:
            continue
        repo = match["repo"]
        number = int(match["number"])
        base = entry.get("source_commit") or ""
        head = entry.get("target_commit") or ""
        if not base or not head:
            continue
        brief = clip(f"Pull request: {entry.get('githubPrUrl', '')}\n"
                     f"Change category: {entry.get('category', '')}", 1200)
        language = str(entry.get("project_main_language") or "mixed")
        category = _category(entry.get("comments") or [])
        difficulty = _difficulty(int(entry.get("change_line_count") or 0))

        def prepare(root: Path, repo=repo, number=number, base=base, head=head, gold=gold, brief=brief):
            patch = github_diff(repo, base, head, pr=number)
            (root / "review.patch").write_text(patch, encoding="utf-8")
            changed = patch_paths(patch)
            wanted = list(dict.fromkeys([*changed, *(item["file"] for item in gold)]))[:160]
            _, actual = materialize(root, repo, head, wanted, pr=number,
                                    index={"source": "aacr", "pr": number, "changed_paths": changed})
            resolved = []
            for item in gold:
                path = root / item["file"]
                if not path.is_file():
                    continue
                lines = len(path.read_text(encoding="utf-8", errors="replace").splitlines())
                start = map_anchor(patch, item["file"], item["start"], item["side"], lines)
                end = map_anchor(patch, item["file"], item["end"], item["side"], lines)
                updated = dict(item)
                updated["start"], updated["end"] = min(start, end), max(start, end)
                resolved.append(updated)
            request = {"mode": "pr", "diff": "review.patch", "base": base, "head": actual,
                       "brief": brief, "changed_paths": changed}
            return request, resolved

        output.append(Case(id=identifier, source="aacr", mode="pr", language=language,
                           category=category, difficulty=difficulty,
                           title=f"{repo} #{number}", repo=repo, base=base, head=head, pr=number,
                           prepare=prepare, reference=tuple(gold), scope="pr", clean=is_clean,
                           tags=("real-pr", "human-review", "ai-review")))
    return output
