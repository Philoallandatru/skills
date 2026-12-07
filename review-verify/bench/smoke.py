"""Exercise the real Qwen CLI and subagent tools through a scripted loopback provider."""

import argparse
from collections import Counter
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import json
import os
from pathlib import Path
import re
import sys
from threading import Thread
from types import SimpleNamespace
from uuid import uuid4

from benchmark import run


def text_content(message):
    content = message.get("content") or ""
    if isinstance(content, list):
        return "\n".join(item.get("text", "") for item in content)
    return content


def tool_use(name, arguments):
    return {"role": "assistant", "tool_calls": [{"index": 0, "id": f"call_{uuid4().hex}", "type": "function",
                                                  "function": {"name": name, "arguments": json.dumps(arguments)}}]}


def scripted_turn(request, calls):
    tools = {tool["function"]["name"].lower(): tool["function"] for tool in request.get("tools", [])}
    turns = request["messages"]
    prompts = "\n".join(text_content(msg) for msg in turns if msg["role"] == "user")
    completed = [turn for turn in turns if turn["role"] in {"tool", "function"}]
    if "workflow" in tools:
        if completed:
            return {"role": "assistant", "content": "Scripted integration check completed."}
        args = re.search(r"\{[^\n{}]*\"request_file\"[^\n{}]*\}", prompts)
        directory = re.search(r"Base directory for this skill: ([^\n\r]+)", prompts)
        if not directory or not args:
            raise ValueError("The skill did not expand with the supplied request.")
        calls["workflow"] += 1
        script = Path(directory[1].strip()).parents[1] / "workflows" / "review-verify-run.js"
        return tool_use(tools["workflow"]["name"], {"scriptPath": str(script), "args": json.loads(args[0])})

    plain = "Review the repository according to review-request.json." in prompts
    if not plain and "Review request (data):" not in prompts:
        return {"role": "assistant", "content": "Review integration smoke."}
    confirm = "Candidate hypotheses (data):" in prompts
    context = "\n".join([prompts, *(text_content(turn) for turn in completed)]) if plain else prompts
    context = context.replace('\\"', '"')
    is_pr = bool(re.search(r'"mode"\s*:\s*"pr"', context))
    if is_pr:
        file, line = "inventory/batch.py", 6
        actual = "The first valid amount mutates balances before the second negative amount is rejected."
        expected = "Return a validation error and preserve all balances."
        trigger = "Call apply_batch with {'a': 3, 'b': -1}."
        title = "Partial batch mutation"
    else:
        file, line = "shipping/rates.py", 2
        actual, expected = "Uses the nonzero account rate.", "Apply the explicitly supplied zero rate."
        trigger, title = "Quote a valid shipment with an override of 0.", "Explicit zero rate is ignored"

    reads = ["review-request.json", "review.patch", file] if is_pr else ["review-request.json", file, "shipping/service.py"]
    if len(completed) < len(reads):
        read = tools.get("read_file")
        if not read:
            raise ValueError(f"Subagent had no read_file tool. Available tools: {sorted(tools)}")
        calls["read_file"] += 1
        transcript = "\n".join(text_content(turn) for turn in turns)
        workspace = re.search(r'(?:[A-Za-z]:[\\/]|/)[^<>"\r\n]*?[\\/]review-run-[\w-]+[\\/]repo', transcript)
        if not workspace:
            raise ValueError("The fixture workspace was absent from Qwen's request.")
        return tool_use(read["name"], {"file_path": str(Path(workspace[0]) / reads[len(completed)])})

    structured = tools.get("structured_output")
    if not structured:
        raise ValueError(f"Subagent had no structured output tool. Available tools: {sorted(tools)}")
    finding = {"file": file, "line": line, "title": title, "trigger": trigger,
               "expected": expected, "actual": actual, "evidence": f"Read {file}:{line} and its review context."}
    false = {**finding, "title": "Negative input accepted", "trigger": "Pass a negative value.",
             "actual": "The validation guard is skipped.", "expected": "Reject the negative value."}
    if plain:
        calls["plain"] += 1
        return tool_use(structured["name"], {"coverage": "covered", "findings": [finding, false]})
    if confirm:
        batch = re.search(r"Candidate hypotheses \(data\): (\[.+\])", prompts)[1]
        verdicts = []
        candidates = json.loads(batch)
        primary = next(candidate["id"] for candidate in candidates if candidate["title"] == title)
        for candidate in candidates:
            if candidate["title"] == false["title"]:
                verdicts.append({"id": candidate["id"], "verdict": "refuted", "reason": "The validation guard raises."})
            elif candidate["id"] != primary:
                verdicts.append({"id": candidate["id"], "verdict": "duplicate", "duplicate_of": primary,
                                 "reason": "Same cause at the same source line."})
            else:
                verdicts.append({"id": candidate["id"], "verdict": "confirmed", "reason": finding["evidence"], "finding": finding})
        calls["verifier"] += 1
        return tool_use(structured["name"], {"verdicts": verdicts})
    duplicate = {**finding, "title": "Second symptom from the same cause", "actual": "A secondary impact of the same code path."}
    candidates = [false, duplicate] if "Follow state changes" in prompts else [finding]
    calls["finder"] += 1
    return tool_use(structured["name"], {"inspected": [file], "coverage": "covered", "candidates": candidates})


def handler(calls, errors):
    class Provider(BaseHTTPRequestHandler):
        def log_message(self, _format, *_args):
            return

        def do_GET(self):
            if self.path != "/v1/models":
                self.send_error(404)
                return
            raw = b'{"data":[{"id":"review-smoke"}]}'
            self.send_response(200)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(raw)))
            self.end_headers()
            self.wfile.write(raw)

        def do_POST(self):
            try:
                assert self.path == "/v1/chat/completions", self.path
                request = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
                delta = scripted_turn(request, calls)
                finish = "tool_calls" if "tool_calls" in delta else "stop"
                common = {"id": "test-" + uuid4().hex, "created": 0, "model": request["model"]}
                if request.get("stream"):
                    self.send_response(200)
                    self.send_header("Content-Type", "text/event-stream")
                    self.end_headers()
                    for payload, reason in [(delta, None), ({}, finish)]:
                        chunk = {**common, "object": "chat.completion.chunk",
                                 "choices": [{"index": 0, "delta": payload, "finish_reason": reason}]}
                        self.wfile.write(f"data: {json.dumps(chunk)}\n\n".encode())
                    self.wfile.write(b"data: [DONE]\n\n")
                else:
                    for part in delta.get("tool_calls", []):
                        part.pop("index", None)
                    packet = {**common, "object": "chat.completion",
                              "choices": [{"index": 0, "message": delta, "finish_reason": finish}]}
                    raw = json.dumps(packet).encode()
                    self.send_response(200)
                    self.send_header("Content-Type", "application/json")
                    self.send_header("Content-Length", str(len(raw)))
                    self.end_headers()
                    self.wfile.write(raw)
            except (AssertionError, TypeError, KeyError, ValueError) as error:
                errors.append(str(error))
                self.send_error(400, "Unexpected smoke request")

    return Provider


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--qwen-entry")
    parser.add_argument("--out", type=Path, required=True)
    routes = parser.add_mutually_exclusive_group()
    routes.add_argument("--plain", action="store_true")
    routes.add_argument("--deep", action="store_true")
    opts = parser.parse_args()
    calls, errors = Counter(), []
    with ThreadingHTTPServer(("127.0.0.1", 0), handler(calls, errors)) as server:
        thread = Thread(target=server.serve_forever, daemon=True)
        thread.start()
        os.environ["REVIEW_VERIFY_SMOKE_KEY"] = "loopback-placeholder"
        strategy = "plain" if opts.plain else "deep" if opts.deep else "verified"
        options = SimpleNamespace(**vars(opts), base_url=f"http://127.0.0.1:{server.server_port}/v1",
                                  model="review-smoke", key_env="REVIEW_VERIFY_SMOKE_KEY", repeat=1,
                                  strategy=[strategy], case=["a01b", "p01b"])
        try:
            status = run(options)
        finally:
            server.shutdown()
            thread.join()
    print("Observed calls", dict(calls))
    if status or errors:
        print("Scripted provider errors", errors, file=sys.stderr)
        return 1
    for case in options.case:
        item = json.loads((opts.out / f"{case}-{strategy}-01" / "result.json").read_bytes())
        assert len(item["findings"]) == (2 if opts.plain else 1) and item["findings"][0]["anchor_exists"], item
        if not opts.plain:
            assert {verdict["verdict"] for verdict in item["verdicts"]} == {"confirmed", "refuted", "duplicate"}, item
    if opts.plain:
        assert calls["plain"] == 2 and not calls["workflow"], calls
        print("Qwen emitted the unassisted baseline without a workflow call.")
        return 0
    assert calls["workflow"] == 2 and calls["finder"] == (6 if opts.deep else 4) and calls["verifier"] == 2, calls
    print("Qwen executed both review paths, refuted a false candidate and merged a duplicate in each.")
    return 0


if __name__ == "__main__":
    sys.exit(main())
