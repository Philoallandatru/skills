"""SWE-CARE: real PR review comments for Python repositories."""

import json
from pathlib import Path
import re

from ..diffmap import changed_paths as patch_paths
from ..model import Case, clip, finding
from ..store import CACHE, download, github_diff, materialize


PIN = "3b3a625ef26bd497a3a13485c0dc9ece537f24d0"
DATA = f"https://huggingface.co/datasets/inclusionAI/SWE-CARE/resolve/{PIN}/data/test-00000-of-00001.parquet"
SELECT = CACHE / f"swecare-{PIN[:8]}-select-v5.json"
DOMAINS = {"Bug Fixes", "Security Patches / Vulnerability Fixes"}
SUGGESTION = re.compile(r"```suggestion.*?```", re.DOTALL)
MENTION = re.compile(r"^\s*(?:@[\w.-]+\s*:?\s*)+")
REPLY = re.compile(r"\s*@author\s*:", re.IGNORECASE)
DEFECT_WORDS = ("should", "must", "fail", "crash", "incorrect", "wrong", "missing", "break", "error",
                "exception", "none", "return", "raise", "leak", "race", "bug", "invalid", "overflow",
                "underflow", "empty", "null", "timeout", "deadlock", "undefined", "unexpected", "instead",
                "cannot", "can't", "doesn't", "does not", "don't", "not ")


def _clean(text: str) -> str:
    text = REPLY.split(str(text or ""), maxsplit=1)[0]

    def replacement(match):
        inner = match.group(0)[len("```suggestion"):-3].strip()
        return "Suggested replacement: " + " ".join(inner.split())

    text = SUGGESTION.sub(replacement, text)
    text = MENTION.sub("", text)
    text = re.sub(r"@[\w.-]+\s*:?", " ", text)
    text = re.sub(r"```.*?```", " ", text, flags=re.DOTALL)
    return " ".join(text.split())


def _substantive(text: str) -> bool:
    prose = SUGGESTION.sub(" ", text)
    prose = re.sub(r"```.*?```", " ", prose, flags=re.DOTALL)
    prose = " ".join(prose.split())
    lowered = prose.lower()
    return (len(prose) >= 20 and any(word in lowered for word in DEFECT_WORDS)) or len(prose) >= 140


def _records() -> list[dict]:
    if SELECT.is_file():
        return json.loads(SELECT.read_text(encoding="utf-8"))
    path = download(DATA, f"swecare-{PIN[:8]}.parquet")
    try:
        import pandas
    except ImportError as error:
        raise RuntimeError("SWE-CARE needs pandas and pyarrow in the local Python environment") from error
    frame = pandas.read_parquet(path)
    output = []
    for _, row in frame.iterrows():
        metadata = row["metadata"] if isinstance(row["metadata"], dict) else {}
        domain = str(metadata.get("problem_domain") or "")
        selected = domain in DOMAINS
        comments = []
        for item in (row["reference_review_comments"] if selected else []):
            raw = str(item.get("text") or "")
            text = _clean(raw)
            path_value = str(item.get("path") or "").strip()
            line = item.get("original_line") or item.get("line")
            if (len(text) < 15 or not _substantive(raw) or not path_value
                    or not isinstance(line, (int, float))):
                continue
            start = item.get("original_start_line")
            comments.append({"file": path_value, "line": int(line),
                             "start": int(start) if isinstance(start, (int, float)) else int(line),
                             "text": text[:900]})
        if selected and not comments:
            selected = False
        change = row["commit_to_review"] if isinstance(row["commit_to_review"], dict) else {}
        output.append({
            "instance": str(row["instance_id"]),
            "repo": str(row["repo"]),
            "pr": int(row["pull_number"]),
            "title": str(row["title"] or ""),
            "body": str(row["body"] or ""),
            "problem": str(row["problem_statement"] or ""),
            "base": str(row["base_commit"]),
            "head": str(change.get("head_commit") or ""),
            "patch": str(change.get("patch_to_review") or ""),
            "difficulty": str(metadata.get("difficulty") or "medium"),
            "domain": domain,
            "selected": selected,
            "clean_candidate": domain in DOMAINS and not selected,
            "comments": comments,
        })
    output.sort(key=lambda item: (item["repo"], item["pr"]))
    SELECT.write_text(json.dumps(output, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    return output


def cases():
    output = []
    for position, record in enumerate(_records(), 1):
        if not record["selected"] and not record.get("clean_candidate"):
            continue
        is_clean = not record["selected"]
        gold = [] if is_clean else [
            finding(f"G{index}", item["file"], item["start"], item["line"], item["text"],
                    domain=record["domain"])
            for index, item in enumerate(record["comments"], 1)]
        brief = clip(f"{record['title']}\n\n{record['body']}\n\n{record['problem']}", 4000)
        identifier = f"{'swx' if is_clean else 'swc'}{position:03d}"
        category = "security" if record["domain"].startswith("Security") else "correctness"

        def prepare(root: Path, record=record, gold=gold, brief=brief):
            patch = record["patch"]
            if not patch.startswith("diff --git "):
                patch = github_diff(record["repo"], record["base"], record["head"], pr=record["pr"])
            (root / "review.patch").write_text(patch, encoding="utf-8")
            changed = patch_paths(patch)
            wanted = list(dict.fromkeys([*changed, *(item["file"] for item in gold)]))[:160]
            _, actual = materialize(root, record["repo"], record["head"], wanted, pr=record["pr"],
                                    index={"source": "swcare", "pr": record["pr"], "changed_paths": changed})
            resolved = []
            for item in gold:
                path = root / item["file"]
                if not path.is_file():
                    continue
                lines = len(path.read_text(encoding="utf-8", errors="replace").splitlines())
                item = dict(item)
                item["start"] = max(1, min(item["start"], max(1, lines)))
                item["end"] = max(item["start"], min(item["end"], max(1, lines)))
                resolved.append(item)
            request = {"mode": "pr", "diff": "review.patch", "base": record["base"], "head": actual,
                       "brief": brief, "changed_paths": changed}
            return request, resolved

        output.append(Case(id=identifier, source="swcare", mode="pr", language="Python",
                           category=category, difficulty=record["difficulty"],
                           title=record["title"] or record["instance"], repo=record["repo"],
                           base=record["base"], head=record["head"], pr=record["pr"],
                           prepare=prepare, reference=tuple(gold), scope="pr", clean=is_clean,
                           tags=("real-pr", "human-review", record["domain"].lower().replace(" ", "-"))))
    return output
