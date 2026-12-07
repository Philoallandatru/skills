"""ReviewBench: 219 real pull requests with curated golden findings."""

import json
from pathlib import Path
from zipfile import ZipFile

from ..diffmap import changed_paths as patch_paths
from ..language import from_paths
from ..model import Case, clip, finding
from ..store import download, github_diff, materialize


PIN = "86b8fd643e7bbcf41d1cdddd54cc450a420075d1"
ZIP = f"https://codeload.github.com/review-bench/ReviewBench/zip/{PIN}"
CACHE_NAME = f"reviewbench-{PIN[:8]}-corpus.zip"


def _corpus():
    archive = download(ZIP, CACHE_NAME)
    with ZipFile(archive) as contents:
        root = contents.namelist()[0].split("/", 1)[0]
        manifest = json.loads(contents.read(f"{root}/corpus/manifest.json"))
        golden = {}
        for name in contents.namelist():
            if name.startswith(f"{root}/golden/") and name.endswith(".json"):
                payload = json.loads(contents.read(name))
                golden[payload["pr_key"]] = payload
    return manifest, golden


def _gold(key, payload):
    output = []
    seen = set()
    for index, item in enumerate(payload.get("findings") or [], 1):
        file = str(item.get("file") or "").strip()
        start = item.get("start_line")
        if not file or not isinstance(start, int) or start < 1:
            continue
        end = item.get("end_line") or start
        if (file, start, end) in seen:
            continue
        seen.add((file, start, end))
        output.append(finding(f"G{index}", file, start, item.get("end_line") or start,
                              clip(item.get("message") or item.get("comment") or "ReviewBench finding", 600),
                              category=item.get("category", ""), scope=item.get("scope", "")))
    return output


def cases():
    manifest, golden = _corpus()
    ordered = sorted(manifest, key=lambda item: (item["repo"], int(item["pr_number"])))
    output = []
    for position, entry in enumerate(ordered, 1):
        repo = entry["repo"].removeprefix("https://github.com/").removesuffix(".git")
        number = int(entry["pr_number"])
        key = f"{repo.replace('/', '_')}_{number}-{entry['head'][:8]}"
        gold = _gold(key, golden.get(key) or {})
        clean = not gold
        identifier = f"rb{position:03d}"
        brief = clip(f"{entry.get('title', '')}\n\n{entry.get('body', '')}", 4000)

        def prepare(root: Path, entry=entry, repo=repo, gold=gold, brief=brief):
            patch = github_diff(repo, entry["base"], entry["head"], pr=int(entry["pr_number"]))
            (root / "review.patch").write_text(patch, encoding="utf-8")
            changed = patch_paths(patch)
            wanted = list(dict.fromkeys([*changed, *(item["file"] for item in gold)]))[:160]
            index = {"source": "reviewbench", "pr": int(entry["pr_number"]), "title": entry.get("title", ""),
                     "changed_paths": changed}
            _, actual = materialize(root, repo, entry["head"], wanted, index=index,
                                    pr=int(entry["pr_number"]))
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
            request = {"mode": "pr", "diff": "review.patch", "base": entry["base"], "head": actual,
                       "brief": brief, "changed_paths": changed}
            return request, resolved

        language = from_paths(item["file"] for item in gold) if gold else "mixed"
        output.append(Case(id=identifier, source="reviewbench", mode="pr", language=language,
                           category="correctness", difficulty="hard", title=entry.get("title", ""),
                           repo=repo, base=entry["base"], head=entry["head"], pr=number,
                           prepare=prepare, reference=tuple(gold), scope="pr", clean=clean,
                           tags=("real-pr", "curated")))
    return output
