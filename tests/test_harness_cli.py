"""Run installed coding clients against a loopback OpenAI-compatible fixture."""

import csv
import json
import os
import shutil
import subprocess
import sys
import tempfile
import threading
import unittest
from contextlib import contextmanager
from datetime import datetime, timedelta, timezone
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

CLI = Path(__file__).resolve().parents[1] / "ai-lines" / "scripts" / "ai_lines.py"
PERSONAL = CLI.parents[2] / "ai-code-history-report" / "scripts" / "report_history.py"
SHANGHAI = timezone(timedelta(hours=8))


class FixtureServer(ThreadingHTTPServer):
    def __init__(self, tool, arguments):
        self.tool = tool
        self.arguments = arguments
        self.calls = 0
        super().__init__(("127.0.0.1", 0), FixtureHandler)


class FixtureHandler(BaseHTTPRequestHandler):
    def log_message(self, *args):
        pass

    def do_POST(self):
        body = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
        tools = {tool.get("function", {}).get("name") for tool in body.get("tools", [])}
        had_result = any(message.get("role") == "tool" for message in body.get("messages", []))
        invoke = self.server.tool in tools and not had_result
        if invoke:
            self.server.calls += 1
            function = {"name": self.server.tool, "arguments": json.dumps(self.server.arguments)}
            tool = {"id": "call_fixture", "type": "function", "function": function}
            delta = {"role": "assistant", "tool_calls": [{"index": 0, **tool}]}
            final = {"role": "assistant", "content": None, "tool_calls": [tool]}
        else:
            final = delta = {"role": "assistant", "content": "Fixture complete."}
        common = {"id": "chatcmpl-fixture", "created": 1, "model": body.get("model", "fixture-model")}
        reason = "tool_calls" if invoke else "stop"
        usage = {"prompt_tokens": 3, "completion_tokens": 2, "total_tokens": 5}
        if body.get("stream"):
            common["object"] = "chat.completion.chunk"
            chunks = [
                {**common, "choices": [{"index": 0, "delta": delta, "finish_reason": None}]},
                {**common, "choices": [{"index": 0, "delta": {}, "finish_reason": reason}], "usage": usage},
            ]
            payload = ("".join(f"data: {json.dumps(chunk)}\n\n" for chunk in chunks) + "data: [DONE]\n\n").encode()
            self.send_response(200)
            self.send_header("Content-Type", "text/event-stream")
        else:
            payload = json.dumps({**common, "object": "chat.completion",
                                  "choices": [{"index": 0, "message": final, "finish_reason": reason}],
                                  "usage": usage}).encode()
            self.send_response(200)
            self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(payload)))
        self.end_headers()
        self.wfile.write(payload)


@contextmanager
def fixture(tool, arguments):
    with FixtureServer(tool, arguments) as server:
        worker = threading.Thread(target=server.serve_forever, daemon=True)
        worker.start()
        try:
            yield server, f"http://127.0.0.1:{server.server_port}/v1"
        finally:
            server.shutdown()
            worker.join()


class ClientRoundTrip(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name).resolve()
        self.repo = self.root / "work"
        self.repo.mkdir()
        self.env = {**os.environ, "GIT_CONFIG_NOSYSTEM": "1", "GIT_CONFIG_GLOBAL": os.devnull}
        self.git("init", "-b", "main")
        self.git("config", "user.name", "Client fixture")
        self.git("config", "user.email", "fixture@example.invalid")
        self.git("config", "core.autocrlf", "false")
        self.git("commit", "--allow-empty", "-m", "Fixture base")
        self.base = self.git("rev-parse", "HEAD").strip()

    def cmd(self, *command, cwd=None):
        result = subprocess.run(command, cwd=cwd or self.repo, env=self.env, stdin=subprocess.DEVNULL,
                                capture_output=True, encoding="utf-8", errors="replace", timeout=75)
        self.assertEqual(result.returncode, 0, result.stderr[-3500:] + result.stdout[-3500:])
        return result.stdout

    def git(self, *arguments):
        return self.cmd("git", *arguments)

    def cli(self, *arguments):
        return self.cmd(sys.executable, "-X", "utf8", "-B", CLI, *arguments)

    def required(self, name):
        requested = set(os.environ.get("AI_LINES_TEST_CLIENTS", "").split(","))
        if name not in requested:
            self.skipTest(f"启用真实客户端测试需要 AI_LINES_TEST_CLIENTS={name}")
        location = shutil.which(name)
        self.assertIsNotNone(location, f"未找到 {name} CLI")
        return location

    def verify_commit(self, file, agent, count):
        self.cli("commit", "--stage", file, "-m", "Client writes source")
        proof = json.loads(self.cli("show-commit", "--json"))
        self.assertEqual(proof["verified_ai_added_lines"], count)
        self.assertEqual(proof["by_agent"], {agent: count})

    def test_opencode_cli_write_edit_export_and_team_reconciliation(self):
        binary = self.required("opencode")
        self.cli("init", "--agent", "opencode")
        database = self.root / "opencode.db"
        config_directory = self.root / "opencode-config"
        config_directory.mkdir()
        self.env.update(OPENCODE_DB=str(database), OPENCODE_CONFIG_DIR=str(config_directory),
                        OPENCODE_DISABLE_MODELS_FETCH="1", OPENCODE_DISABLE_AUTOUPDATE="1",
                        OPENCODE_DISABLE_EXTERNAL_SKILLS="1")
        file = "native.py"
        path = self.repo / file
        for tool, parameters, lines in [
            ("write", {"filePath": str(path), "content": "amount = 1\nprice = 2\n"}, 2),
            ("edit", {"filePath": str(path), "oldString": "amount = 1", "newString": "amount = 10"}, 1),
        ]:
            with fixture(tool, parameters) as (server, endpoint):
                config = {"model": "fixture/fixture-model", "small_model": "fixture/fixture-model",
                          "enabled_providers": ["fixture"],
                          "permission": {"*": "deny", "write": "allow", "edit": "allow", "read": "allow",
                                         "external_directory": "allow"},
                          "provider": {"fixture": {"npm": "@ai-sdk/openai-compatible", "name": "Fixture",
                                                     "options": {"baseURL": endpoint, "apiKey": "fixture"},
                                                     "models": {"fixture-model": {"name": "Fixture",
                                                         "tool_call": True,
                                                         "limit": {"context": 32000, "output": 2048}}}}}}
                (self.repo / "opencode.json").write_text(json.dumps(config), encoding="utf-8")
                output = self.cmd(binary, "run", "--format", "json", "Run the deterministic file fixture.")
                self.assertEqual(server.calls, 1, output[-3500:])
                events = [json.loads(line) for line in output.splitlines() if line.startswith("{")]
                self.assertTrue(any(item.get("type") == "tool_use" for item in events), output[-3500:])
                self.assertTrue(path.is_file(), output[-3500:])
            self.verify_commit(file, "opencode", lines)
        inventory = json.loads(self.cli("inventory", "--all", "--exports-only", "--opencode-db", database,
                                        "--out-root", self.root / "reports"))
        self.assertEqual(inventory["sessions_read"]["opencode"], 2)
        self.assertEqual(inventory["reports"][0]["metrics"]["source_added_lines"], 3)
        last = next(item["sessionID"] for item in events if item.get("sessionID"))
        exported = self.root / "native-export.json"
        exported.write_text(self.cmd(binary, "--pure", "export", last), encoding="utf-8")
        original = self.git("rev-parse", "HEAD").strip()
        target = self.git("rev-parse", "HEAD^").strip()
        result = json.loads(self.cli("backfill", "--base", target, "--head", original, "--exports-only",
                                     "--opencode-export", exported, "--out", self.root / "evidence.json"))
        self.assertEqual(result["matched_commit_lines"], 1)
        native = json.loads(self.cli("backfill", "--base", target, "--head", original, "--exports-only",
                                     "--opencode-db", database, "--out", self.root / "db-evidence.json"))
        self.assertEqual(native["matched_commit_lines"], 1)
        bare = self.root / "shared.git"
        self.git("init", "--bare", "-b", "main", bare)
        self.git("push", bare, f"{self.base}:refs/heads/main", f"{original}:refs/heads/topic")
        reviewer = self.root / "statistics"
        self.git("clone", bare, reviewer)
        self.git("-C", reviewer, "config", "user.name", "Statistics fixture")
        self.git("-C", reviewer, "config", "user.email", "reviewer@example.invalid")
        self.git("-C", reviewer, "merge", "--squash", "origin/topic")
        self.git("-C", reviewer, "commit", "-m", "Land fixture PR")
        landed = json.loads(self.cmd(sys.executable, "-X", "utf8", "-B", CLI, "landed",
                                     "--before", self.base, "--after", "HEAD",
                                     "--base", self.base, "--head", "origin/topic", "--json", cwd=reviewer))
        self.assertEqual(landed["eligible_added_lines"], 2)
        self.assertEqual(landed["verified_ai_added_lines"], 2)
        report = json.loads(self.cmd(sys.executable, "-X", "utf8", "-B", CLI, "report", "--commits-only",
                                     "--repo", reviewer, "--from", "2000-01-01", "--to", "2099-12-31",
                                     "--out-root", self.root / "archive"))
        self.assertEqual(report["stages"][0]["verified_ai_added_lines"], 3)
        self.assertEqual(report["stages"][0]["units"], 3)

    def test_qwen_cli_write_hook_and_personal_history(self):
        binary = self.required("qwen")
        self.cli("init", "--agent", "qwen")
        qwen_home = self.root / "qwen-home"
        qwen_home.mkdir()
        self.env.update(QWEN_HOME=str(qwen_home), OPENAI_API_KEY="fixture", QWEN_DISABLE_AUTO_UPDATE="true")
        path = self.repo / "qwen_native.py"
        with fixture("write_file", {"file_path": str(path), "content": "one = 1\ntwo = 2\n"}) as (server, endpoint):
            self.env["OPENAI_BASE_URL"] = endpoint
            settings = self.repo / ".qwen" / "settings.json"
            config = json.loads(settings.read_text(encoding="utf-8"))
            config.update({"security": {"auth": {"selectedType": "openai"}}, "telemetry": {"enabled": False}})
            settings.write_text(json.dumps(config), encoding="utf-8")
            output = self.cmd(binary, "--auth-type", "openai", "--model", "fixture-model",
                              "--approval-mode", "auto-edit", "--output-format", "stream-json",
                              "--prompt", "Run the deterministic write fixture.")
            self.assertEqual(server.calls, 1, output[-3500:])
        self.verify_commit(path.name, "qwen", 2)
        transcripts = list(qwen_home.glob("projects/*/chats/**/*.jsonl"))
        self.assertTrue(transcripts)
        native = json.loads(self.cli("backfill", "--base", self.base, "--exports-only", "--qwen-home", qwen_home))
        self.assertEqual(native["matched_commit_lines"], 2)
        inventory = json.loads(self.cli("inventory", "--all", "--exports-only", "--qwen-transcript",
                                        transcripts[0], "--out-root", self.root / "reports"))
        self.assertEqual(inventory["reports"][0]["metrics"]["source_added_lines"], 2)
        date = datetime.fromtimestamp(int(self.git("show", "-s", "--format=%ct").strip()), SHANGHAI).date()
        personal = self.root / "personal"
        self.cmd(sys.executable, "-X", "utf8", "-B", PERSONAL, "--target", "HEAD",
                 "--from", str(date), "--to", str(date), "--employee", "E100", "--repo-id", "FIXTURE/source",
                 "--exports-only", "--qwen-transcript", transcripts[0], "--out", personal)
        with (personal / "report.csv").open(encoding="utf-8-sig", newline="") as handle:
            row, = csv.DictReader(handle)
        self.assertEqual(row["verified_ai_added_lines"], "2")
