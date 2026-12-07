"""Evaluate the review-verify skill through Qwen Code headless mode."""

import argparse
from concurrent.futures import ThreadPoolExecutor, as_completed
from hashlib import sha256
import json
import os
from pathlib import Path
import re
import shutil
import subprocess
import sys
from tempfile import TemporaryDirectory
import threading
from time import monotonic

from local_cases import FAMILIES, check_probe, inputs, source, write_files
from public_cases import PUBLIC


ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / ".qwen/skills/review-verify/scripts"))
from local_runtime import DEFAULT_ENDPOINT, KEY_NAME, model_endpoint, profile, qwen_command

WORKFLOW = Path("workflows/review-verify-run.js")
STRATEGIES = ("plain", "single", "discover", "verified", "deep")
LOCAL = {f"{family.name}{suffix}": (family, faulty)
         for family in FAMILIES for suffix, faulty in [("a", False), ("b", True)]}
LEGACY = {**LOCAL, **PUBLIC}
_CORPUS = None
READ_TOOLS = "read_file,glob,grep_search"
FINDING_FIELDS = {
    "file": {"type": "string", "minLength": 1},
    "line": {"type": "integer", "minimum": 1},
    **{key: {"type": "string", "minLength": 1}
       for key in ("title", "trigger", "expected", "actual", "evidence")},
}
PLAIN_SCHEMA = {
    "type": "object", "additionalProperties": False,
    "properties": {
        "coverage": {"type": "string", "enum": ["covered", "blocked"]},
        "gap": {"type": "string"},
        "findings": {"type": "array", "items": {"type": "object", "additionalProperties": False,
                                                     "properties": FINDING_FIELDS, "required": list(FINDING_FIELDS)}},
    },
    "required": ["coverage", "findings"],
}


def dump(path, data):
    path.write_text(json.dumps(data, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")


def corpus_cases():
    """Load the public corpus only when a corpus case is actually requested."""
    global _CORPUS
    if _CORPUS is None:
        from corpus import catalog
        _CORPUS = catalog()
    return _CORPUS


def prepare(case, root):
    corpus = corpus_cases()
    if case in corpus:
        return corpus[case].prepare(root)
    if case in PUBLIC:
        return PUBLIC[case](case, root)
    family, faulty = LOCAL[case]
    files, request, gold = inputs(family, faulty)
    write_files(root, files)
    return request, gold


def selected_cases(options):
    if options.case:
        known = corpus_cases()
        missing = [case for case in options.case if case not in LEGACY and case not in known]
        if missing:
            raise ValueError(f"Unknown cases: {', '.join(missing)}")
        return list(dict.fromkeys(options.case))
    if options.suite == "public":
        return list(PUBLIC)
    if options.suite == "local":
        return [case for case, (family, _) in LOCAL.items() if options.split in {"all", family.split}]
    if options.suite in {"corpus", "core", "smoke", "full"}:
        from corpus import filter_cases, suite
        cases = filter_cases(
            corpus_cases().values(),
            sources=options.source or (),
            languages=options.language or (),
            categories=options.category or (),
            difficulties=options.difficulty or (),
            modes=options.mode or (),
            clean=options.clean,
            max_gold=options.max_gold,
        )
        selected = suite("full" if options.suite in {"corpus", "full"} else options.suite,
                         cases, limit=options.limit, seed=options.seed)
        if not selected and options.suite != "full":
            raise ValueError("No corpus case matches the requested filters.")
        if options.suite == "full":
            return [*LEGACY, *(case.id for case in selected)]
        return [case.id for case in selected]
    raise ValueError(f"Unknown suite {options.suite!r}")


def check(options):
    for case in selected_cases(options):
        with TemporaryDirectory(prefix="review-check-") as tmp:
            root = Path(tmp)
            request, gold = prepare(case, root)
            for finding in gold:
                path = root / finding["file"]
                if not 0 < finding["start"] <= finding["end"] <= len(path.read_bytes().splitlines()):
                    raise ValueError(f"{case}: invalid reference anchor at {path.name}")
            if case in LOCAL:
                family, faulty = LOCAL[case]
                check_probe(root, family, not faulty)
                if family.base:
                    write_files(root, {family.path: source(family.base)})
                    check_probe(root, family, True)
            print(f"{case} {request['mode']} OK ({len(gold)} reference defects)", flush=True)


def events_from(stdout):
    for line in stdout.splitlines():
        try:
            event = json.loads(line)
        except json.JSONDecodeError:
            continue
        if isinstance(event, dict):
            yield event


def workflow_result(events, expected_script, expected_args):
    calls = {}
    replies = {}
    for event in events:
        for block in event.get("message", {}).get("content", []):
            if not isinstance(block, dict):
                continue
            if block.get("type") == "tool_use" and str(block.get("name")).lower() == "workflow":
                calls[block["id"]] = block.get("input", {})
            if block.get("type") == "tool_result":
                replies[block.get("tool_use_id")] = block
    if len(calls) != 1:
        raise ValueError(f"Expected one native workflow call, observed {len(calls)}.")
    identifier, params = next(iter(calls.items()))
    supplied = params.get("args")
    script = params.get("scriptPath")
    if ("script" in params or not isinstance(script, str) or Path(script).resolve() != expected_script.resolve()
            or not isinstance(supplied, dict) or any(supplied.get(k) != v for k, v in expected_args.items())):
        raise ValueError("Qwen called the workflow with a different script or review request.")
    reply = replies.get(identifier, {})
    if not reply or reply.get("is_error"):
        raise ValueError(f"Qwen did not complete the native workflow call. {str(reply.get('content', ''))[:300]}")
    content = reply.get("content")
    if isinstance(content, list):
        content = "\n".join(item.get("text", "") for item in content if isinstance(item, dict))
    fenced = re.search(r"^```json\s*\n(.*?)\n```\s*$", content or "", flags=re.MULTILINE | re.DOTALL)
    envelope = json.loads(fenced[1] if fenced else (content or "null"))
    result = envelope.get("result", envelope) if isinstance(envelope, dict) else None
    if not isinstance(result, dict) or result.get("protocol") != "review-verify.v1":
        raise ValueError("Qwen did not return the review-verify workflow object.")
    if any(result.get(key) != expected_args[key] for key in ("mode", "strategy")):
        raise ValueError("Workflow result identifies a different mode or strategy.")
    return result, envelope.get("tokens")


def plain_result(final):
    structured = final.get("structured_result")
    if not isinstance(structured, dict) or not isinstance(structured.get("findings"), list):
        raise ValueError("Qwen did not emit the baseline's structured review.")
    findings = [{"id": f"C{i}", **finding} for i, finding in enumerate(structured["findings"], 1)]
    blocked = structured["coverage"] == "blocked"
    return {"status": "incomplete" if blocked else "complete", "findings": findings,
            "candidates": findings, "verdicts": [],
            "gaps": [structured.get("gap") or "The reviewer reported blocked coverage."] if blocked else []}


def anchor_exists(root, finding):
    file = (root / finding["file"]).resolve()
    if not file.is_relative_to(root.resolve()) or not file.is_file():
        return False
    finding["file"] = file.relative_to(root.resolve()).as_posix()
    with file.open("rb") as stream:
        return any(line >= finding["line"] for line, _ in enumerate(stream, 1))


def source_context(root, finding, span=45):
    """Persist the code a judge needs to audit one reported finding offline."""
    file = (root / finding["file"]).resolve()
    if not file.is_relative_to(root.resolve()) or not file.is_file():
        return {"file": finding["file"], "error": "not materialized"}
    lines = file.read_text(encoding="utf-8", errors="replace").splitlines()
    line = max(1, min(int(finding["line"]), max(1, len(lines))))
    start = max(1, line - span)
    end = min(len(lines), line + span)
    return {"file": finding["file"], "start": start, "end": end,
            "text": "\n".join(f"{number:>5} {lines[number - 1]}" for number in range(start, end + 1))[:12000]}


def patch_context(root, request, finding, limit=8000):
    """Extract the file section of a prepared patch for the cited file."""
    patch = root / str(request.get("diff") or "")
    if not patch.is_file():
        return ""
    text = patch.read_text(encoding="utf-8", errors="replace")
    marker = f"diff --git a/{finding['file']} b/{finding['file']}"
    start = text.find(marker)
    if start < 0:
        return ""
    end = text.find("\ndiff --git ", start + 1)
    return text[start:end if end >= 0 else len(text)][:limit]


def run_case(options, command, case, strategy, target, bundle):
    if target.exists():
        shutil.rmtree(target)
    target.mkdir(parents=True, exist_ok=False)
    with TemporaryDirectory(prefix="review-run-") as temp:
        home = Path(temp) / "profile"
        repo = Path(temp) / "repo"
        repo.mkdir()
        request, gold = prepare(case, repo)
        dump(target / "gold.json", gold)
        dump(repo / "review-request.json", request)
        descriptor = corpus_cases().get(case)
        if descriptor is not None:
            dump(target / "case.json", descriptor.descriptor())
        env = profile(home, options.base_url, options.model, options.key, project_skill=True)
        args = {"mode": request["mode"], "strategy": strategy, "request_file": "review-request.json"}
        if request.get("changed_paths"):
            args["changed_paths"] = request["changed_paths"][:200]
        script = repo / ".qwen" / WORKFLOW
        flags = ["--auth-type", "openai", "--model", options.model, "--approval-mode", "default",
                 "--output-format", "stream-json"]
        if strategy == "plain":
            schema = home / "baseline-schema.json"
            dump(schema, PLAIN_SCHEMA)
            env["QWEN_CODE_ENABLE_WORKFLOWS"] = "0"
            prompt = ("Review the repository according to review-request.json. Use its scope, behavior brief, "
                      "and diff when provided. Report concrete functional defects with source location, trigger, "
                      "expected and actual behavior, and evidence. Submit the review through structured_output.")
            flags.extend(["--core-tools", READ_TOOLS,
                          "--allowed-tools", READ_TOOLS, "--exclude-tools", "agent,workflow,skill",
                          "--json-schema", f"@{schema}"])
        else:
            shutil.copytree(bundle, repo / ".qwen")
            prompt = f"/review-verify Evaluation mode. Use this prepared request unchanged: {json.dumps(args)}"
            flags.extend(["--core-tools", f"workflow,{READ_TOOLS}",
                          "--allowed-tools", f"workflow,{READ_TOOLS}"])
        started = monotonic()
        print(f"{target.name}: started on the local model", flush=True)
        proc = subprocess.run(command + flags, input=prompt.encode(), cwd=repo, env=env,
                              capture_output=True, check=False)
        stdout = proc.stdout.decode("utf-8", errors="replace")
        stderr = proc.stderr.decode("utf-8", errors="replace")
        rc = proc.returncode
        seconds = round(monotonic() - started, 2)
        (target / "qwen.jsonl").write_text(stdout, encoding="utf-8")
        (target / "stderr.log").write_text(stderr, encoding="utf-8")
        projects = home / "projects"
        traces = [*projects.glob("*/subagents/*/*.jsonl"), *projects.glob("*/workflows/*/journal.jsonl")]
        for trace in traces:
            destination = target / "traces" / trace.relative_to(projects)
            destination.parent.mkdir(parents=True, exist_ok=True)
            shutil.copyfile(trace, destination)
        events = list(events_from(stdout))
        qwen_result = next((event for event in reversed(events) if event.get("type") == "result"), {})
        workflow_tokens = None
        try:
            if strategy == "plain":
                verification = plain_result(qwen_result)
            else:
                verification, workflow_tokens = workflow_result(events, script, args)
        except ValueError as error:
            verification = {"status": "incomplete", "gaps": [str(error)], "findings": [], "candidates": [], "verdicts": []}
        for finding in verification["findings"] + verification["candidates"]:
            finding["anchor_exists"] = anchor_exists(repo, finding)
        contexts = {}
        for finding in verification["findings"] + verification["candidates"]:
            contexts[finding["id"]] = {
                "source": source_context(repo, finding),
                "patch": patch_context(repo, request, finding),
            }
        dump(target / "context.json", contexts)
        if rc or qwen_result.get("is_error"):
            verification["status"] = "incomplete"
            verification["gaps"].append(f"Qwen exit {rc}. See stderr.log and qwen.jsonl.")
        dump(target / "result.json", {**verification, "mode": request["mode"], "strategy": strategy,
                                     "case": case,
                                     "clean_control": (descriptor.clean if descriptor is not None
                                                       else case in LOCAL and not gold),
                                     "source": descriptor.source if descriptor is not None else "local",
                                     "language": descriptor.language if descriptor is not None else "Python",
                                     "difficulty": descriptor.difficulty if descriptor is not None else "",
                                     "seconds": seconds, "qwen_usage": qwen_result.get("usage"),
                                     "workflow_tokens": workflow_tokens,
                                     "model": options.model})
        print(f"{target.name}: {verification['status']}, {len(verification['findings'])} findings, {seconds:g}s", flush=True)
        return verification["status"] == "complete"


def run(options):
    options.key = os.environ.get(options.key_env) or "loopback"
    options.base_url, options.model = model_endpoint(options.base_url, options.model, options.key)
    command = qwen_command(options.qwen_entry)
    output = options.out.resolve()
    if options.resume:
        output.mkdir(parents=True, exist_ok=True)
    else:
        output.mkdir(parents=True, exist_ok=False)
    env = {**os.environ, "REVIEW_VERIFY_ENDPOINT": options.base_url, "REVIEW_VERIFY_MODEL": options.model}
    version = subprocess.check_output(command + ["--version"], text=True, env=env).strip()
    completed = []
    with TemporaryDirectory(prefix="review-bundle-") as bundle_root:
        bundle = Path(bundle_root) / ".qwen"
        shutil.copytree(ROOT / ".qwen", bundle, ignore=shutil.ignore_patterns("__pycache__"))
        hashes = {file.relative_to(bundle.parent).as_posix(): sha256(file.read_bytes()).hexdigest()
                  for file in sorted(bundle.rglob("*")) if file.is_file()}
        hashes.update({file.relative_to(ROOT).as_posix(): sha256(file.read_bytes()).hexdigest()
                       for file in sorted(ROOT.glob("bench/*.py"))})
        chosen = selected_cases(options)
        corpus = corpus_cases()
        metadata = {case: corpus[case].descriptor() for case in chosen if case in corpus}
        run_manifest = {"model": options.model, "qwen_version": version,
                        "strategies": options.strategy, "sources": hashes, "cases": chosen,
                        "case_metadata": metadata, "repeats": options.repeat,
                        "base_url": options.base_url, "review_deadline": None}
        manifest_path = output / "run.json"
        if options.resume and manifest_path.is_file():
            existing = json.loads(manifest_path.read_bytes())
            for field in ("model", "strategies", "cases", "repeats"):
                if existing.get(field) != run_manifest[field]:
                    raise ValueError(f"Cannot resume {output}: existing {field} differs.")
        else:
            dump(manifest_path, run_manifest)
        loader = (bundle / "skills/review-verify/scripts/local-runtime.mjs").as_uri()
        command[command.index("--import") + 1] = loader
        jobs = []
        for case in chosen:
            for strategy in options.strategy:
                for repeat in range(1, options.repeat + 1):
                    target = output / f"{case}-{strategy}-{repeat:02d}"
                    result_file = target / "result.json"
                    if options.resume and result_file.is_file():
                        recorded = json.loads(result_file.read_bytes())
                        completed.append(recorded.get("status") == "complete")
                        continue
                    jobs.append((case, strategy, target))
        if options.workers <= 1:
            for case, strategy, target in jobs:
                completed.append(run_case(options, command, case, strategy, target, bundle))
        else:
            with ThreadPoolExecutor(max_workers=options.workers) as pool:
                futures = [pool.submit(run_case, options, list(command), case, strategy, target, bundle)
                           for case, strategy, target in jobs]
                for future in as_completed(futures):
                    completed.append(future.result())
    return 0 if all(completed) else 1


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    commands = parser.add_subparsers(dest="command", required=True)
    for name, handler in [("check", check), ("run", run)]:
        sub = commands.add_parser(name)
        sub.set_defaults(handler=handler)
        sub.add_argument("--suite", choices=["local", "public", "corpus", "core", "smoke", "full"],
                         default="local")
        sub.add_argument("--split", choices=["all", "dev", "holdout"], default="all")
        sub.add_argument("--case", action="append")
        sub.add_argument("--source", action="append")
        sub.add_argument("--language", action="append")
        sub.add_argument("--category", action="append")
        sub.add_argument("--difficulty", action="append")
        sub.add_argument("--mode", choices=["code", "pr"], action="append")
        sub.add_argument("--clean", choices=["only", "exclude"])
        sub.add_argument("--max-gold", type=int)
        sub.add_argument("--limit", type=int)
        sub.add_argument("--seed", type=int, default=20261206)
    launch = commands.choices["run"]
    launch.add_argument("--qwen-entry")
    launch.add_argument("--model")
    launch.add_argument("--base-url", default=DEFAULT_ENDPOINT)
    launch.add_argument("--key-env", default=KEY_NAME)
    launch.add_argument("--strategy", choices=STRATEGIES, action="append")
    launch.add_argument("--repeat", type=int, default=1)
    launch.add_argument("--workers", type=int, default=1)
    launch.add_argument("--resume", action="store_true")
    launch.add_argument("--out", type=Path, required=True)
    arguments = parser.parse_args()
    arguments.clean = {"only": True, "exclude": False}.get(arguments.clean)
    if arguments.command == "run":
        arguments.strategy = arguments.strategy or list(STRATEGIES[:-1])
        if (arguments.repeat < 1 or arguments.workers < 1 or (arguments.limit is not None and arguments.limit < 1) or
                len(set(arguments.strategy)) != len(arguments.strategy) or
                len(set(selected_cases(arguments))) != len(selected_cases(arguments))):
            parser.error("Use a positive repeat count and unique strategies and cases.")
    try:
        return arguments.handler(arguments)
    except (ValueError, OSError, subprocess.SubprocessError) as error:
        parser.exit(1, f"{error}\n")


if __name__ == "__main__":
    sys.exit(main())
