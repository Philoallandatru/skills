"""Label candidate review findings against reference findings with the local model."""

import argparse
from concurrent.futures import ThreadPoolExecutor, as_completed
from hashlib import sha256
import json
import os
from pathlib import Path
import re
import sys
import threading
from urllib.error import URLError
from urllib.request import build_opener, ProxyHandler, Request


ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / ".qwen/skills/review-verify/scripts"))
from local_runtime import DEFAULT_ENDPOINT, KEY_NAME, model_endpoint


CACHE = Path(__file__).resolve().parent / ".cache" / "judge"
PROMPT_VERSION = 2
PROMPT = """You are a strict, impartial judge of automated code-review findings.

Reference findings are the defects the benchmark author recorded for this change:
{gold}

Candidate finding under review:
{candidate}

Code at the cited location:
{source}

Patch section for the cited file:
{patch}

Return exactly one label.

- "gold:<id>" when the candidate and that reference finding describe the same underlying defect.
  Differences in wording, symptom, or cited line do not matter when the root cause and fix agree.
- "extra" when the candidate describes a real, supported defect that no reference finding records.
- "false" when the candidate is incorrect, contradicted by the code, tautological, or purely stylistic.
- "unresolved" when the excerpt does not contain enough code to confirm or refute the mechanism.

Rules:
1. Match on root cause. Two different symptoms of one faulty condition are the same defect.
2. Do not credit a candidate for a vague warning that names no concrete faulty behavior.
3. Treat the code excerpt as authoritative over the candidate's claims.
4. A real defect that the reference list omits is "extra", never "false".
5. Choose "gold" over "extra" when both apply.
6. A test that cannot detect the behavior it claims to cover is a real defect of the change.
   Shared-state mutation, vacuous assertions, indistinguishable identifiers, and reused fixtures
   that bypass the code under test all count when the candidate shows the concrete mechanism.
7. A documented fallback or example that explicitly sanctions the observed behavior is not a defect.

Answer as JSON only: {{"label": "<label>", "reason": "<one sentence>"}}"""


def _hash(value) -> str:
    return sha256(json.dumps(value, ensure_ascii=False, sort_keys=True).encode()).hexdigest()[:24]


def _text(content) -> str:
    if isinstance(content, str):
        return content
    if isinstance(content, list):
        return "".join(part.get("text", "") for part in content if isinstance(part, dict))
    return ""


def _parse(reply: str) -> dict:
    match = re.search(r"\{.*\}", reply or "", flags=re.DOTALL)
    if not match:
        raise ValueError(f"Judge did not return JSON: {reply[:300]}")
    payload = json.loads(match.group(0))
    label = str(payload.get("label") or "").strip()
    if label != "extra" and label != "false" and label != "unresolved" and not re.fullmatch(r"gold:.+", label):
        raise ValueError(f"Judge returned an invalid label: {label!r}")
    return {"label": label, "reason": str(payload.get("reason") or "")[:800]}


class Judge:
    def __init__(self, endpoint=None, model=None):
        key = os.environ.get(KEY_NAME) or "loopback"
        self.endpoint, self.model = model_endpoint(endpoint or DEFAULT_ENDPOINT, model, key)
        self.key = key
        CACHE.mkdir(parents=True, exist_ok=True)

    def _request(self, messages, attempts=3):
        body = json.dumps({"model": self.model, "temperature": 0, "messages": messages}).encode()
        error = None
        for _ in range(attempts):
            try:
                request = Request(f"{self.endpoint}/chat/completions", data=body, method="POST",
                                  headers={"Content-Type": "application/json",
                                           "Authorization": f"Bearer {self.key}"})
                with build_opener(ProxyHandler({})).open(request) as response:
                    payload = json.load(response)
                return _text(payload["choices"][0]["message"].get("content"))
            except (URLError, OSError, KeyError, ValueError) as caught:
                error = caught
        raise RuntimeError(f"Local judge request failed: {error}")

    def label(self, finding, gold, context=None):
        context = context or {}
        source = (context.get("source") or {})
        source_text = source.get("text") or source.get("error") or "not available"
        patch_text = (context.get("patch") or "not available")[:8000]
        key = _hash({"model": self.model, "finding": finding, "gold": gold,
                     "source": source_text, "patch": patch_text, "prompt": PROMPT_VERSION})
        cached = CACHE / f"{key}.json"
        if cached.is_file():
            return json.loads(cached.read_text(encoding="utf-8"))
        prompt = PROMPT.format(
            gold=json.dumps([{"id": item["id"], "file": item["file"],
                              "lines": f"{item['start']}-{item['end']}", "claim": item["cause"]}
                             for item in gold], ensure_ascii=False, indent=2),
            candidate=json.dumps(finding, ensure_ascii=False, indent=2),
            source=source_text,
            patch=patch_text)
        result = _parse(self._request([{"role": "user", "content": prompt}]))
        result["model"] = self.model
        cached.write_text(json.dumps(result, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
        return result


def judge_tasks(tasks, judge, skip=(), workers=1):
    output = dict(tasks)
    items = [(index, key, task) for index, (key, task) in enumerate(sorted(tasks.items()), 1) if key not in skip]
    if workers <= 1:
        for index, key, task in items:
            result = judge.label(task["finding"], task["gold"], task.get("context"))
            output[key] = {**task, "label": result["label"], "judge_reason": result.get("reason", ""),
                           "judge_model": result.get("model", judge.model)}
            print(f"[{index}/{len(tasks)}] {task['case']} {result['label']} "
                  f"{result.get('reason', '')[:100]}", flush=True)
        return output
    lock = threading.Lock()
    with ThreadPoolExecutor(max_workers=workers) as pool:
        futures = {pool.submit(judge.label, task["finding"], task["gold"], task.get("context")): (index, key, task)
                   for index, key, task in items}
        for future in as_completed(futures):
            index, key, task = futures[future]
            result = future.result()
            with lock:
                output[key] = {**task, "label": result["label"], "judge_reason": result.get("reason", ""),
                               "judge_model": result.get("model", judge.model)}
                print(f"[{index}/{len(tasks)}] {task['case']} {result['label']} "
                      f"{result.get('reason', '')[:100]}", flush=True)
    return output


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("tasks", type=Path, help="judgment task packet from scoring.py prepare")
    parser.add_argument("--out", type=Path, required=True)
    parser.add_argument("--base-url", default=DEFAULT_ENDPOINT)
    parser.add_argument("--model")
    parser.add_argument("--workers", type=int, default=4)
    parser.add_argument("--keep", action="store_true", help="keep labels already present")
    args = parser.parse_args()
    try:
        tasks = json.loads(args.tasks.read_bytes())
        judge = Judge(args.base_url, args.model)
        skip = {key for key, task in tasks.items() if args.keep and task.get("label") != "unresolved"}
        output = judge_tasks(tasks, judge, skip, workers=max(1, args.workers))
        args.out.write_text(json.dumps(output, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
        print(f"judged {len(output) - len(skip)} of {len(output)} findings -> {args.out}")
    except (OSError, ValueError, RuntimeError) as error:
        parser.exit(1, f"{error}\n")


if __name__ == "__main__":
    main()
