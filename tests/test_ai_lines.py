"""Exercise the installed Qwen hook, native Git hooks and portable PR receipts."""

import csv
import difflib
import json
import os
import shutil
import sqlite3
import subprocess
import sys
import tempfile
import unittest
from contextlib import redirect_stdout
from datetime import date, datetime, timezone
from io import StringIO
from pathlib import Path
from unittest.mock import patch


CLI = Path(__file__).resolve().parents[1] / "ai-lines" / "scripts" / "ai_lines.py"
sys.path.insert(0, str(CLI.parent))

from ai_lines import main, supports_config_hooks
from qwen_settings import json_view
from team_report import Pull, read_history, report_rows


class Integration(unittest.TestCase):
    def setUp(self):
        self.command_env = {}
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.repo = Path(self.temp.name) / "project with spaces"
        self.repo.mkdir()
        self.git("init", "-b", "main")
        self.git("config", "user.name", "Example")
        self.git("config", "user.email", "example@example.invalid")
        self.git("config", "core.autocrlf", "false")
        self.git("config", "commit.gpgSign", "false")
        self.git("commit", "--allow-empty", "-m", "Base")
        self.git("switch", "-c", "topic")
        self.cmd(sys.executable, "-X", "utf8", "-B", CLI, "install")
        self.calls = 0

    def cmd(self, *args, data=None, cwd=None):
        env = {**os.environ, "GIT_CONFIG_NOSYSTEM": "1", "GIT_CONFIG_GLOBAL": os.devnull, **self.command_env}
        out = subprocess.run(args, cwd=cwd or self.repo, input=data, capture_output=True, env=env)
        self.assertEqual(out.returncode, 0, out.stderr.decode("utf-8", "replace"))
        return out.stdout.decode("utf-8")

    def git(self, *args, **kwargs):
        return self.cmd("git", *args, **kwargs)

    def edit(self, name, new, *, mixed=False, event="PostToolUse"):
        path = self.repo / name
        old = path.read_text(encoding="utf-8") if path.exists() else None
        path.write_bytes(new.encode("utf-8"))
        self.calls += 1
        patch = "\n".join(difflib.unified_diff((old or "").splitlines(), new.splitlines(), lineterm=""))
        payload = {
            "cwd": str(self.repo), "session_id": "test-session", "tool_use_id": f"write-{self.calls}",
            "hook_event_name": event, "tool_name": "edit" if old is not None else "write_file",
            "tool_input": {"file_path": str(path), "modified_by_user": mixed},
            "tool_response": {"returnDisplay": {"originalContent": old, "newContent": new, "fileDiff": patch}},
        }
        data = json.dumps(payload).encode()
        self.git("ai-lines", "capture", data=data)
        self.git("ai-lines", "capture", data=data)  # Redelivery of the same event.

    def commit(self, *args):
        self.git("commit", *args)
        return self.git("log", "-1", "--format=%B")

    def test_fifteen_real_code_commits_and_remote_archive(self):
        stamp = "2025-12-10T02:00:00+08:00"
        scenarios = []

        def checked(label, total, ai, *extra):
            self.commit(*extra, "-m", label)
            result = json.loads(self.git("ai-lines", "show-commit", "--json"))
            pair = result["eligible_added_lines"], result["verified_ai_added_lines"]
            self.assertEqual(pair, (total, ai), label)
            scenarios.append((label, total, ai))

        def stage(name, content):
            (self.repo / name).write_bytes(content)
            self.git("add", "--", name)

        with patch.dict(self.command_env, {"GIT_AUTHOR_DATE": stamp, "GIT_COMMITTER_DATE": stamp}):
            self.edit("order.py", "amount = 1\nprice = 2\n")
            self.git("add", "order.py")
            checked("01 AI writes new file", 2, 2)
            stage("manual.py", b"manual = True\n")
            checked("02 human only", 1, 0)
            self.edit("partial.py", "staged = 1\nleft = 2\n")
            stage("partial.py", b"staged = 1\n")
            (self.repo / "partial.py").write_bytes(b"staged = 1\nleft = 2\n")
            checked("03 partially staged", 1, 1)
            self.git("add", "partial.py")
            checked("04 remaining staged later", 1, 1)
            self.edit("order.py", "amount = 5\nprice = 2\n")
            self.git("add", "order.py")
            checked("05 AI replaces a line", 1, 1)
            self.edit("order.py", "amount = 10\nprice = 2\n")
            stage("order.py", b"amount = 12\nprice = 2\n")
            checked("06 manually overwritten", 1, 0)
            stage("shell.py", b"shell_result = 1\n")
            checked("07 no captured shell tool", 1, 0)
            stage("README.md", b"# Document\n")
            checked("08 document excluded", 0, 0)
            self.git("mv", "manual.py", "renamed.py")
            checked("09 rename excluded", 0, 0)
            stage("binary.py", b"binary\x00data\n")
            checked("10 binary excluded", 0, 0)
            stage("blank.py", b"\n")
            checked("11 blank-only excluded", 0, 0)
            self.edit("mixed.py", "mixed = 1\n", mixed=True)
            self.git("add", "mixed.py")
            checked("12 mixed tool result excluded", 1, 0)
            self.edit("bypass.py", "bypass = 1\n")
            self.git("add", "bypass.py")
            checked("13 skipped commit hook", 1, 0, "--no-verify")
            self.edit("cancelled.py", "cancelled = 0\n", event="PostToolUseFailure")
            self.git("add", "cancelled.py")
            checked("14 failed write supplies no proof", 1, 0)
            node = shutil.which("node")
            if node:
                self.git("ai-lines", "install", "--agent", "both")
                runner = Path(self.temp.name) / "invoke.mjs"
                runner.write_text("""
import { writeFile } from "node:fs/promises";
import { pathToFileURL } from "node:url";
import { resolve } from "node:path";
const directory = process.cwd();
const { aiLines } = await import(pathToFileURL(resolve(".opencode/plugins/ai-lines.js")));
const hooks = await aiLines({directory});
const event = {tool: "write", sessionID: "opencode-sample", callID: "call-create"};
const output = {args: {filePath: "opencode.py", content: "opencode = 1\\n"}};
await hooks["tool.execute.before"](event, output);
await writeFile(output.args.filePath, output.args.content);
await hooks["tool.execute.after"](event, {metadata: {}});
""", encoding="utf-8")
                self.cmd(node, runner)
                self.git("add", "opencode.py")
                checked("15 OpenCode before and after hooks", 1, 1)
            else:
                self.edit("final.py", "final = 1\n")
                self.git("add", "final.py")
                checked("15 final AI write", 1, 1)

        bare = Path(self.temp.name) / "remote.git"
        self.git("init", "--bare", "-b", "main", str(bare))
        self.git("remote", "add", "origin", str(bare))
        self.git("push", "origin", "topic:main", "topic:also-visible")
        root = Path(self.temp.name) / "reports"
        report = json.loads(self.git("ai-lines", "report", "--commits-only", "--from", "2025-12-10",
                                     "--to", "2025-12-10", "--out-root", str(root)))
        with Path(report["files"]["commits_csv"]).open(encoding="utf-8-sig", newline="") as stream:
            rows = list(csv.DictReader(stream))
        self.assertEqual(len({row["sha"] for row in rows}), len(scenarios))
        self.assertEqual(report["stages"][0]["units"], 15)
        self.assertEqual(report["stages"][0]["eligible_added_lines"], sum(total for _, total, _ in scenarios))
        self.assertEqual(report["stages"][0]["verified_ai_added_lines"], sum(ai for _, _, ai in scenarios))
        self.assertIn("AI 代码提交与入库报表", Path(report["files"]["html"]).read_text(encoding="utf-8"))

    def test_inventory_archives_uncommitted_writes_without_exposing_content(self):
        self.git("remote", "add", "origin", "https://fixture-user@github.com/Example/Orders.git")
        data = Path(self.temp.name) / "fixture"
        data.mkdir()
        before = self.git("rev-parse", "HEAD").strip()
        destination = self.repo / "draft.py"
        destination.write_bytes(b"private_fixture = 1\n")
        qwen_path = self.repo / "qwen.py"
        qwen_path.write_bytes(b"qwen_draft = 2\n")
        transcript = data / "qwen.jsonl"
        stamp = "2026-12-10T02:00:00+08:00"
        scope = {"sessionId": "qwen-123", "cwd": str(self.repo), "timestamp": stamp}
        transcript.write_text("\n".join(map(json.dumps, [
            {**scope, "type": "assistant", "message": {"parts": [{"functionCall": {
                "id": "qwen-tool", "name": "write_file", "args": {"file_path": str(qwen_path)},
            }}]}},
            {**scope, "type": "tool_result", "toolCallResult": {"callId": "qwen-tool", "status": "success",
                "resultDisplay": {"fileDiff": "--- /dev/null\n+++ b/qwen.py\n@@ -0,0 +1 @@\n+qwen_draft = 2"}}},
        ])), encoding="utf-8")
        database = data / "opencode.db"
        with sqlite3.connect(database) as db:
            db.executescript("""
            CREATE TABLE session (id TEXT, directory TEXT);
            CREATE TABLE message (id TEXT, time_created INTEGER, data TEXT);
            CREATE TABLE part (id TEXT, message_id TEXT, session_id TEXT, time_created INTEGER, data TEXT);
            """)
            db.execute("INSERT INTO session VALUES (?,?)", ("ses-fixture", str(self.repo)))
            db.execute("INSERT INTO message VALUES ('m', 1, ?)", ('{"role":"assistant"}',))
            part = {"type": "tool", "tool": "write", "callID": "oc-tool", "state": {
                "status": "completed", "time": {"end": stamp},
                "input": {"filePath": str(destination), "content": "private_fixture = 1\n"},
                "metadata": {"exists": False},
            }}
            db.execute("INSERT INTO part VALUES ('p', 'm', 'ses-fixture', 2, ?)", (json.dumps(part),))
        db.close()
        root = Path(self.temp.name) / "reports"
        command = ("ai-lines", "inventory", "--all", "--exports-only", "--out-root", str(root),
                   "--qwen-transcript", str(transcript), "--qwen-transcript", str(transcript),
                   "--opencode-db", str(database), "--from", "2026-12-10", "--to", "2026-12-10")
        result = json.loads(self.git(*command))
        self.assertEqual(result["sessions_read"], {"opencode": 1, "qwen": 1})
        report, = result["reports"]
        self.assertEqual(report["repository"], "github.com/example/orders")
        self.assertEqual((report["metrics"]["write_events"], report["metrics"]["source_added_lines"],
                          report["metrics"]["files_created"]), (2, 2, 2))
        for file in report["files"].values():
            self.assertIn("github.com--example--orders", Path(file).relative_to(root.resolve()).parts)
            text = Path(file).read_text(encoding="utf-8-sig")
            self.assertNotIn("private_fixture", text)
            self.assertNotIn("fixture-user", text)
        self.assertEqual(self.git("rev-parse", "HEAD").strip(), before)
        self.assertIn("?? draft.py", self.git("status", "--porcelain"))

    def test_team_report_cli_merges_git_and_repeated_csv_line_evidence(self):
        tip = self.git("rev-parse", "main").strip()
        self.edit("amount.py", "unit_cost = 1\nquantity = 2\n")
        self.git("add", "amount.py")
        self.commit("-m", "Add amounts")
        (self.repo / "other.py").write_bytes(b"value = 3\nunknown = 4\n")
        self.git("add", "other.py")
        self.commit("-m", "Add other values")
        original = self.git("rev-parse", "HEAD").strip()
        stamp = int(self.git("show", "-s", "--format=%ct").strip())
        delta = "@@ -0,0 +1,2 @@\n+value = 3\n+unknown = 4"
        transcript = self.qwen_history(self.repo / "other.py", [(stamp, {"fileDiff": delta})])
        evidence = self.repo.parent / "backfill.json"
        backfill = ("ai-lines", "backfill", "--base", tip, "--head", original, "--exports-only",
                    "--qwen-transcript", transcript)
        self.git(*backfill, "--out", evidence)
        self.git("switch", "main")
        self.git("merge", "--squash", original)
        self.commit("-m", "Squash PR #16")
        after = self.git("rev-parse", "HEAD").strip()
        self.git("remote", "add", "origin", "https://github.com/example/repo")
        history = Path(self.temp.name) / "history"
        history.mkdir()
        rows = (
            "integration_sha,git_author_sha,file,line,tool,evidence\n"
            f"{after},{after},amount.py,1,qwen,qwen/test\n"
            f"{after},{after},other.py,1,opencode,opencode/test\n"
            f"{after},{after},other.py,99,qwen,qwen/invalid-line\n"
        )
        (history / "local-evidence.csv").write_text(rows, encoding="utf-8-sig")
        (history / "duplicate.csv").write_text(rows, encoding="utf-8-sig")
        out = Path(self.temp.name) / "team.csv"

        def github(repo, repository, *args):
            self.assertEqual(repository, "github.com/example/repo")
            if args[:2] == ("repo", "view"):
                return '{"defaultBranchRef":{"name":"main"}}'
            self.assertEqual(args[0], "api")
            self.assertIn("base=main", args[1])
            self.assertIn("--paginate", args)
            item = {"number": 16, "head_sha": original, "merge_commit_sha": after,
                    "merged_at": "2026-12-09T16:01:00Z"}
            return "\n".join(map(json.dumps, [item, {**item, "number": 17, "merged_at": "2026-12-09T15:59:59Z"}]))

        cwd = Path.cwd()
        try:
            os.chdir(self.repo)
            with patch("team_report.gh", side_effect=github), \
                    patch("team_report.fetch_target", return_value=after), redirect_stdout(StringIO()):
                status = main(["team-report", "--from", "2026-12-10", "--to", "2026-12-10",
                               "--history-csv", str(history), "--history-csv", str(history / "duplicate.csv"),
                               "--evidence-file", str(evidence), "--evidence-file", str(evidence),
                               "--out", str(out)])
        finally:
            os.chdir(cwd)
        self.assertEqual(status, 0)
        with out.open(encoding="utf-8-sig", newline="") as stream:
            summary, landing = list(csv.DictReader(stream))
        self.assertEqual((landing["pr_numbers"], landing["before"], landing["after"]), ("16", tip, after))
        self.assertEqual((summary["eligible_added_lines"], summary["verified_ai_added_lines"],
                          summary["unknown_source_added_lines"]), ("4", "4", "0"))
        self.assertEqual((summary["git_ai_added_lines"], summary["history_ai_added_lines"],
                          summary["overlap_ai_added_lines"]), ("2", "3", "1"))
        self.git(*backfill)
        local, _ = report_rows(self.repo, "origin", "github.com/example/repo", "main", after,
                               [Pull(16, datetime.fromisoformat("2026-12-10T00:01:00+08:00"), original, after)],
                               {}, date(2026, 12, 10), date(2026, 12, 10))
        self.assertEqual((local["verified_ai_added_lines"], local["history_ai_added_lines"]), (4, 2))

    def test_team_report_rebase_uses_whole_update_and_deduplicates_shared_landings(self):
        (self.repo / "historical.py").write_bytes(b"rate = 1\n")
        self.git("add", "historical.py")
        self.commit("-m", "First PR commit")
        first = self.git("rev-parse", "HEAD").strip()
        self.edit("attributed.py", "tax = 2\n")
        self.git("add", "attributed.py")
        self.commit("-m", "Second PR commit")
        head = self.git("rev-parse", "HEAD").strip()
        self.git("switch", "main")
        (self.repo / "unrelated.py").write_bytes(b"unrelated = True\n")
        self.git("add", "unrelated.py")
        self.commit("-m", "Advance main")
        before = self.git("rev-parse", "HEAD").strip()
        self.git("cherry-pick", first, head)
        after = self.git("rev-parse", "HEAD").strip()
        intermediate = self.git("rev-parse", "HEAD^").strip()
        self.assertNotEqual(intermediate, first)
        path = Path(self.temp.name) / "history.csv"
        path.write_text("integration_sha,file,line,tool\n" f"{intermediate},historical.py,1,opencode\n",
                        encoding="utf-8")
        stamp = datetime(2026, 12, 10, tzinfo=timezone.utc)
        rows = report_rows(self.repo, "origin", "github.com/example/repo", "main", after, [
            Pull(7, stamp, head, after), Pull(8, stamp, head, after),
            Pull(9, stamp, head, "1" * 40),
        ], read_history([path]), date(2026, 12, 10), date(2026, 12, 10))
        summary, landing, unresolved = rows
        self.assertEqual((landing["pr_numbers"], landing["before"], landing["after"]), ("7 8", before, after))
        self.assertEqual((summary["status"], summary["eligible_added_lines"], summary["verified_ai_added_lines"]),
                         ("partial", 2, 2))
        self.assertEqual((summary["git_ai_added_lines"], summary["history_ai_added_lines"]), (1, 1))
        self.assertEqual((unresolved["pr_numbers"], unresolved["status"]), (9, "unresolved"))

    def test_partial_staging_rewrite_and_clean_clone(self):
        filename = "含 空格.py"
        self.edit(filename, "alpha = 1\nbeta = 2\n")
        path = self.repo / filename
        path.write_bytes(b"alpha = 1\nmanual = 0\n")
        self.git("add", "--", filename)
        path.write_bytes(b"alpha = 1\nbeta = 2\nmanual = 0\n")
        first = self.commit("-m", "First", "-m", "Signed-off-by: Example <example@example.invalid>")
        self.assertIn("AI-Added-Lines: 1\n", first)
        self.assertIn("Code-Added-Lines: 2\n", first)
        self.assertIn("Signed-off-by: Example", first)
        self.git("add", "--", filename)
        self.assertIn("AI-Added-Lines: 1\n", self.commit("-m", "Stage the remaining line"))
        self.edit(filename, "alpha = 1\nbeta = 3\nmanual = 0\n")
        self.git("add", "--", filename)
        self.assertIn("AI-Added-Lines: 1\n", self.commit("-m", "Update beta"))
        path.write_bytes(b"beta = 3\nmanual = 0\n")
        self.git("add", "--", filename)
        self.assertIn("Code-Added-Lines: 0\n", self.commit("-m", "Drop alpha"))
        clone = Path(self.temp.name) / "review clone"
        self.git("clone", "--quiet", "--no-local", str(self.repo), str(clone))
        body = clone / "body.md"
        surrounding = b"review intro\r\n\r\n<!-- qwen-ai-lines:start -->\r\nold\r\n<!-- qwen-ai-lines:end -->\r\nend note\r\n"
        body.write_bytes(surrounding)
        args = (sys.executable, "-X", "utf8", "-B", CLI, "pr", "--base", "origin/main", "--body-file", body)
        self.cmd(*args, cwd=clone)
        rendered = body.read_bytes()
        self.assertIn("Qwen Code 已确认新增 | 1 |".encode(), rendered)
        self.assertIn("PR 最终新增源码 | 2 |".encode(), rendered)
        self.assertIn(b"50.0%", rendered)
        self.assertTrue(rendered.startswith(b"review intro\r\n\r\n"))
        self.assertTrue(rendered.endswith(b"\r\nend note\r\n"))
        self.assertEqual(rendered.count(b"<!-- ai-lines:start -->"), 1)
        self.assertNotIn(b"<!-- qwen-ai-lines:start -->", rendered)
        self.cmd(*args, cwd=clone)
        self.assertEqual(rendered, body.read_bytes())

    def test_amend_failed_mixed_and_uninstrumented_commit(self):
        self.edit("code.py", "keep = 1\nchange = 2\n")
        self.git("add", "code.py")
        self.commit("-m", "First")
        (self.repo / "code.py").write_bytes(b"keep = 1\nchange = 9\n")
        self.git("ai-lines", "commit", "--amend", "-am", "Revised")
        msg = self.git("log", "-1", "--format=%B")
        self.assertIn("AI-Added-Lines: 1\n", msg)
        self.assertIn("Code-Added-Lines: 2\n", msg)
        self.assertEqual(msg.count("AI-Line-Map:"), 1)
        self.assertIn("AI-Added-Lines: 1\n", self.commit("--amend", "--no-edit"))
        self.edit("mixed.py", "from_editor = True\n", mixed=True)
        self.edit("failed.py", "unverified = True\n", event="PostToolUseFailure")
        self.edit("notes.md", "not source\n")
        self.git("add", "mixed.py", "failed.py", "notes.md")
        msg = self.commit("-m", "Mixed sources")
        self.assertIn("AI-Added-Lines: 0\n", msg)
        self.assertIn("Code-Added-Lines: 2\n", msg)
        (self.repo / "legacy.py").write_bytes(b"old = True\n")
        self.git("add", "legacy.py")
        self.commit("--no-verify", "-m", "Legacy")
        preview = self.git("ai-lines", "pr", "--base", "main")
        self.assertIn("Qwen Code 已确认新增 | 1 |", preview)
        self.assertIn("PR 最终新增源码 | 5 |", preview)
        self.assertIn("1 行来自缺少有效统计记录", preview)

    def test_landed_follows_rename_and_recovers_only_surviving_lines(self):
        lines = [
            "order_subtotal = item_price * item_quantity",
            "shipping_amount = shipping_rate * shipment_weight",
            "tax_amount = order_subtotal * regional_tax_rate",
            "discount_amount = order_subtotal * customer_discount",
            "amount_due = order_subtotal + shipping_amount + tax_amount - discount_amount",
        ]
        self.edit("order.py", "\n".join(lines) + "\n")
        self.git("add", "order.py")
        self.commit("-m", "Write order totals")
        source = self.git("rev-parse", "HEAD").strip()
        self.git("switch", "main")
        before = self.git("rev-parse", "HEAD").strip()
        self.git("merge", "--squash", "topic")
        self.git("mv", "order.py", "billing.py")
        lines[2] = "tax_amount = calculate_tax(order_subtotal)"
        (self.repo / "billing.py").write_bytes(("\n".join(lines) + "\n").encode())
        self.git("add", "billing.py")
        self.commit("-m", "Squash with a rename and one human edit")
        self.assertRegex(self.git("diff", "--name-status", "-M", source, "HEAD"), r"R\d+\torder\.py\tbilling\.py")
        report = json.loads(self.git("ai-lines", "landed", "--before", before, "--after", "HEAD",
                                     "--base", before, "--head", source, "--json"))
        self.assertEqual(report["eligible_added_lines"], 5)
        self.assertEqual(report["verified_ai_added_lines"], 4)
        self.assertEqual(report["by_agent"], {"qwen": 4})

        self.git("switch", "-c", "copy-landing", before)
        self.git("merge", "--squash", "topic")
        shutil.copyfile(self.repo / "order.py", self.repo / "order_copy.py")
        self.git("add", "order_copy.py")
        self.commit("-m", "Add a manual copy while keeping the original file")
        report = json.loads(self.git("ai-lines", "landed", "--before", before, "--after", "HEAD",
                                     "--base", before, "--head", source, "--json"))
        self.assertEqual(report["eligible_added_lines"], 10)
        self.assertEqual(report["verified_ai_added_lines"], 5)

    def test_commit_follows_tracked_rename_after_an_ai_edit(self):
        lines = [
            "keep_this_long_config_line = existing_configuration",
            "keep_another_long_config_line = other_configuration",
            "retain_a_third_long_config_line = named_configuration",
        ]
        (self.repo / "config.py").write_bytes(("\n".join(lines) + "\n").encode())
        self.git("add", "config.py")
        self.commit("-m", "Add existing configuration")
        self.edit("config.py", "\n".join([*lines, "ai_one = 1", "ai_two = 2", "pending = 3"]) + "\n")
        self.git("mv", "config.py", "settings.py")
        staged = ("\n".join([*lines, "ai_one = 1", "human_two = 3"]) + "\n").encode()
        path = self.repo / "settings.py"
        path.write_bytes(staged)
        self.git("add", "settings.py")
        path.write_bytes(staged + b"pending = 3\n")
        self.commit("-m", "Rename configuration and update one line")
        report = json.loads(self.git("ai-lines", "show-commit", "--json"))
        self.assertEqual(report["eligible_added_lines"], 2)
        self.assertEqual(report["verified_ai_added_lines"], 1)

        self.git("add", "settings.py")
        self.commit("-m", "Include the previously unstaged line")
        report = json.loads(self.git("ai-lines", "show-commit", "--json"))
        self.assertEqual(report["eligible_added_lines"], 1)
        self.assertEqual(report["verified_ai_added_lines"], 1)

    def test_rename_diverged_base_and_empty_pr(self):
        self.edit("original.py", "def total():\n    return 4\n")
        self.git("add", "original.py")
        self.commit("-m", "New function")
        self.git("mv", "original.py", "结算 total.py")
        self.assertIn("Code-Added-Lines: 0\n", self.commit("-m", "Rename"))
        self.git("switch", "main")
        (self.repo / "target.py").write_bytes(b"only_on_base = 1\n")
        self.git("add", "target.py")
        self.commit("-m", "Diverge")
        preview = self.git("ai-lines", "pr", "--base", "main", "--head", "topic")
        self.assertIn("Qwen Code 已确认新增 | 2 |", preview)
        self.assertIn("PR 最终新增源码 | 2 |", preview)
        self.assertIn("100.0%", preview)
        empty = self.git("ai-lines", "pr", "--base", "main")
        self.assertIn("PR 最终新增源码 | 0 |", empty)
        self.assertIn("**—**", empty)

    def test_root_commit_and_scope(self):
        self.git("switch", "--orphan", "fresh")
        self.edit("Order.vue", "<template>pay</template>\n\n")
        self.edit("pnpm-lock.yaml", "lockfileVersion: 9\n")
        (self.repo / "binary.py").write_bytes(b"a\0b\n")
        self.git("add", "--", "Order.vue", "pnpm-lock.yaml", "binary.py")
        root = self.commit("-m", "Initial code")
        self.assertIn("AI-Added-Lines: 1\n", root)
        self.assertIn("Code-Added-Lines: 1\n", root)

    def test_duplicate_code_at_a_known_edit_position(self):
        path = self.repo / "payments.py"
        path.write_bytes(b"def amount():\n    return 0\n\ndef count():\n    pass\n")
        self.git("add", "payments.py")
        self.commit("-m", "Two functions")
        self.edit("payments.py", "def amount():\n    return 0\n\ndef count():\n    return 0\n")
        self.git("add", "payments.py")
        self.assertIn("AI-Added-Lines: 1\n", self.commit("-m", "Implement count"))

    def test_install_preserves_existing_hooks_and_settings(self):
        custom = self.repo / "company-hooks"
        custom.mkdir()
        policy = custom / "commit-msg"
        policy.write_bytes(b"#!/bin/sh\n# company hook\n")
        policy.chmod(0o755)
        self.git("config", "core.hooksPath", str(custom))
        settings = self.repo / ".qwen" / "settings.json"
        config = json.loads(settings.read_bytes())
        config["hooks"]["SessionStart"] = [{"hooks": [{"type": "command", "command": "echo ok"}]}]
        settings.write_text(json.dumps(config), encoding="utf-8")
        output = self.git("ai-lines", "install")
        self.assertIn('git ai-lines stamp "$1"', output)
        self.assertEqual(policy.read_bytes(), b"#!/bin/sh\n# company hook\n")
        self.assertFalse((custom / "post-commit").exists())
        self.assertEqual(json.loads(settings.read_bytes()), config)

    def test_backfill_two_sessions_then_recount_squash(self):
        def patch(lines):
            return "\n".join(difflib.unified_diff([], lines, lineterm=""))

        qwen_lines = ["def qwen_price(n):", "    cost = n * 3", "    return cost"]
        open_lines = ["def open_price(n):", "    return n * 7"]
        qwen_path = self.repo / "qwen.py"
        open_path = self.repo / "open.py"
        qwen_path.write_text("\n".join(qwen_lines) + "\n", encoding="utf-8")
        open_path.write_text("\n".join(open_lines) + "\n", encoding="utf-8")
        self.git("add", "qwen.py", "open.py")
        self.commit("--no-verify", "-m", "First version had no receipt")
        original_head = self.git("rev-parse", "HEAD").strip()
        committed_at = int(self.git("show", "-s", "--format=%ct").strip())
        prefix = {"sessionId": "sample", "cwd": str(self.repo), "timestamp": committed_at}
        request = {"type": "assistant", "message": {"parts": [{"functionCall": {
            "id": "tool_qwen", "name": "write_file", "args": {"file_path": str(qwen_path)},
        }}]}, **prefix}
        result = {"type": "tool_result", "toolCallResult": {
            "callId": "tool_qwen", "status": "success", "resultDisplay": {"fileDiff": patch(qwen_lines)},
        }, **prefix}
        qwen = Path(self.temp.name) / "qwen.jsonl"
        qwen.write_text("\n".join(map(json.dumps, (request, result))), encoding="utf-8")
        open_export = Path(self.temp.name) / "open.json"
        open_export.write_text(json.dumps({
            "info": {"id": "ses_open", "directory": str(self.repo)},
            "messages": [{"info": {"role": "assistant"}, "parts": [{
                "type": "tool", "tool": "write", "callID": "tool_open",
                "state": {"status": "completed", "time": {"end": committed_at},
                          "input": {"filePath": str(open_path), "content": "\n".join(open_lines) + "\n"},
                          "metadata": {"exists": False}},
            }]}],
        }), encoding="utf-8")

        before_audit = json.loads(self.git("ai-lines", "pr", "--base", "main", "--json"))
        self.assertEqual(before_audit["verified_ai_added_lines"], 0)
        proof = Path(self.temp.name) / "line-evidence.json"
        audit = json.loads(self.git("ai-lines", "backfill", "--base", "main", "--exports-only",
                                    "--qwen-transcript", str(qwen), "--opencode-export", str(open_export),
                                    "--out", str(proof)))
        self.assertEqual(audit["matched_commit_lines"], 5)
        self.assertEqual(self.git("rev-parse", "HEAD").strip(), original_head)
        commit = json.loads(self.git("ai-lines", "show-commit", "--evidence-file", str(proof), "--json"))
        self.assertEqual(commit["by_agent"], {"qwen": 3, "opencode": 2})

        self.git("switch", "main")
        (self.repo / "outside.py").write_text("unrelated = True\n", encoding="utf-8")
        self.git("add", "outside.py")
        self.commit("-m", "An unrelated target commit between open and merge")
        before = self.git("rev-parse", "HEAD").strip()
        self.git("merge", "--squash", "topic")
        qwen_path.write_text("def qwen_price(n):\n    cost = n * 4\n    return cost\n", encoding="utf-8")
        self.git("add", "qwen.py")
        self.commit("-m", "Squash with a human adjustment")

        body = Path(self.temp.name) / "body.md"
        self.git("ai-lines", "pr", "--base", before, "--head", original_head,
                 "--evidence-file", str(proof), "--body-file", str(body))
        arguments = ("ai-lines", "landed", "--before", before, "--after", "HEAD",
                     "--base", before, "--head", original_head, "--evidence-file", str(proof))
        landed = json.loads(self.git(*arguments, "--json"))
        self.assertEqual(landed["eligible_added_lines"], 5)
        self.assertEqual(landed["verified_ai_added_lines"], 4)
        self.assertEqual(landed["by_agent"], {"qwen": 2, "opencode": 2})
        self.assertEqual(landed["unknown_source_added_lines"], 1)
        self.git(*arguments, "--body-file", str(body))
        self.git(*arguments, "--body-file", str(body))
        text = body.read_text(encoding="utf-8")
        self.assertIn("| PR 最终新增源码 | 5 |", text)
        self.assertIn("| 主干实际新增源码 | 5 |", text)
        self.assertIn("| 已确认 AI 新增 | 4 |", text)
        self.assertEqual(text.count("<!-- ai-lines-landed:start -->"), 1)

    def test_backfill_matches_a_write_under_the_original_name(self):
        path = self.repo / "before.py"
        lines = [f"existing_configuration_{n} = load_configuration({n})" for n in range(9)]
        path.write_bytes(("\n".join(lines) + "\n").encode())
        self.git("add", path.name)
        self.commit("-m", "Existing configuration")
        base = self.git("rev-parse", "HEAD").strip()
        added = ["ai_configuration = apply_defaults()", *lines]
        patch = "\n".join(difflib.unified_diff(lines, added, lineterm=""))
        self.git("mv", path.name, "after.py")
        added[-1] = "manual_configuration = read_user_settings()"
        (self.repo / "after.py").write_bytes(("\n".join(added) + "\n").encode())
        self.git("add", "after.py")
        self.commit("--no-verify", "-m", "Historical rename with two separated edits")
        prefix = {"sessionId": "rename", "cwd": str(self.repo),
                  "timestamp": int(self.git("show", "-s", "--format=%ct").strip())}
        transcript = Path(self.temp.name) / "qwen.jsonl"
        transcript.write_text("\n".join(map(json.dumps, (
            {**prefix, "type": "assistant", "message": {"parts": [{"functionCall": {
                "id": "edit-old-path", "name": "edit", "args": {"file_path": str(path)},
            }}]}},
            {**prefix, "type": "tool_result", "toolCallResult": {
                "callId": "edit-old-path", "status": "success", "resultDisplay": {"fileDiff": patch},
            }},
        ))), encoding="utf-8")
        audit = json.loads(self.git("ai-lines", "backfill", "--base", base, "--exports-only",
                                    "--qwen-transcript", str(transcript)))
        self.assertEqual(audit["matched_commit_lines"], 1)
        report = json.loads(self.git("ai-lines", "show-commit", "--json"))
        self.assertEqual(report["eligible_added_lines"], 2)
        self.assertEqual(report["verified_ai_added_lines"], 1)

        root = CLI.parents[2]
        exports = ("--exports-only", "--qwen-transcript", transcript)
        history = root / "ai-code-history-report" / "scripts" / "report_history.py"
        destination = Path(self.temp.name) / "personal"
        self.cmd(sys.executable, "-X", "utf8", "-B", history, "--target", "HEAD", "--repo-id", "TEAM/repo",
                 "--from", "2000-01-01", "--to", "2099-12-31", "--employee", "E001", "--out", destination, *exports)
        with (destination / "local-evidence.csv").open(encoding="utf-8-sig", newline="") as stream:
            line, = csv.DictReader(stream)
        self.assertEqual((line["file"], line["line"]), ("after.py", "1"))

        tracking = root / "ai-code-usage-tracking" / "scripts" / "track_usage.py"
        python = (sys.executable, "-X", "utf8", "-B", tracking)
        self.cmd(*python, "install", "--manual", "--repo-id", "TEAM/repo", "--employee", "E001")
        receipt = self.cmd(*python, "record", *exports)
        self.assertEqual(json.loads(receipt.split(maxsplit=1)[1])["verified_ai_added_lines"], 1)

    def qwen_history(self, path, events):
        transcript = Path(self.temp.name) / "qwen.jsonl"
        entries = []
        for number, (stamp, display) in enumerate(events, 1):
            info = {"cwd": str(self.repo), "sessionId": "historical-edits", "timestamp": stamp}
            call_id = f"call-{number}"
            entries.extend([
                {**info, "type": "assistant", "message": {"parts": [{"functionCall": {
                    "id": call_id, "name": "edit", "args": {"file_path": str(path)},
                }}]}},
                {**info, "type": "tool_result", "toolCallResult": {
                    "callId": call_id, "status": "success", "resultDisplay": display,
                }},
            ])
        transcript.write_text("\n".join(map(json.dumps, entries)), encoding="utf-8")
        return transcript

    def historical_commit(self, path, lines):
        path.write_bytes(("\n".join(lines) + "\n").encode())
        self.git("add", path.name)
        self.commit("--no-verify", "-m", "Historical change")
        return self.git("rev-parse", "HEAD").strip()

    def test_backfill_blocks_reuse_after_deletion_and_supersedes_stale_local_evidence(self):
        def at(day):
            stamp = f"2026-{day}T12:00:00+08:00"
            self.command_env.update(GIT_AUTHOR_DATE=stamp, GIT_COMMITTER_DATE=stamp)

        path = self.repo / "flags.py"
        original = ["enabled = True", "use_cache = True"]
        at("08-03")
        self.historical_commit(path, original)
        at("08-04")
        self.git("rm", path.name)
        self.commit("--no-verify", "-m", "Remove earlier AI file")
        base = self.git("rev-parse", "HEAD").strip()
        at("10-10")
        unrelated = self.repo / "other.py"
        unrelated.write_bytes(b"separate = accepted()\n")
        self.git("add", unrelated.name)
        latest = self.historical_commit(path, [*original, "fresh = build_settings()"])
        patch = "@@ -0,0 +1,2 @@\n+enabled = True\n+use_cache = True"
        transcript = self.qwen_history(path, [("2026-08-02T12:00:00+08:00", {
            "fileDiff": patch,
        })])
        saved = self.repo / ".git" / "ai-lines" / "audit" / latest / "prior-audit.json"
        saved.parent.mkdir(parents=True, exist_ok=True)
        saved.write_text(json.dumps({
            "snapshot": [self.git("rev-parse", rev).strip() for rev in ("HEAD^1^{tree}", "HEAD^{tree}")],
            "lines": {name: [self.git("rev-parse", f"HEAD:{name}").strip(), {tool: line_range}]
                      for name, tool, line_range in ((path.name, "qwen", "1-3"), (unrelated.name, "opencode", "1"))},
        }), encoding="utf-8")
        audit = json.loads(self.git("ai-lines", "backfill", "--base", base, "--exports-only",
                                    "--qwen-transcript", transcript))
        self.assertEqual(audit["matched_commit_lines"], 0)
        self.assertEqual(audit["stale_write_hunks"], 1)
        proof = json.loads(self.git("ai-lines", "show-commit", "--json"))
        self.assertEqual(proof["by_agent"], {"opencode": 1, "qwen": 1})
        self.assertEqual(proof["unknown_source_added_lines"], 2)
        new_transcript = self.qwen_history(path, [("2026-10-09T12:00:00+08:00", {
            "fileDiff": patch,
        })])
        audit = json.loads(self.git("ai-lines", "backfill", "--base", base, "--exports-only",
                                    "--qwen-transcript", new_transcript))
        self.assertEqual(audit["matched_commit_lines"], 2)
        proof = json.loads(self.git("ai-lines", "show-commit", "--json"))
        self.assertEqual(proof["by_agent"], {"opencode": 1, "qwen": 3})

    def test_backfill_recovers_one_ai_write_staged_across_two_commits(self):
        path = self.repo / "reports.py"
        base = self.git("rev-parse", "HEAD").strip()
        stamp = int(self.git("show", "-s", "--format=%ct").strip())
        rows = [f"report_section_{i} = verified_data({i})" for i in range(1, 5)]
        transcript = self.qwen_history(path, [(stamp, {"fileDiff": "\n".join(
            difflib.unified_diff([], rows, lineterm=""))})])
        first = self.historical_commit(path, rows[:2])
        self.historical_commit(path, rows)
        args = ("ai-lines", "backfill", "--exports-only", "--qwen-transcript", transcript)
        whole = json.loads(self.git(*args, "--base", base))
        self.assertEqual(whole["matched_commit_lines"], 4)
        later_only = json.loads(self.git(*args, "--base", first))
        self.assertEqual(later_only["matched_commit_lines"], 2)
        proof = json.loads(self.git("ai-lines", "show-commit", "--json"))
        self.assertEqual(proof["verified_ai_added_lines"], 2)

    def test_backfill_recovers_surviving_rows_between_human_edits(self):
        path = self.repo / "options.py"
        base = self.historical_commit(path, ["header = open_config()", "style = choose_default()", "footer = finish()"])
        stamp = int(self.git("show", "-s", "--format=%ct").strip())
        original = ["header = open_config()", "style = choose_custom()", "footer = finish()"]
        generated = [*original[:2], *[f"option_{i} = verify_option({i})" for i in range(1, 6)], original[-1]]
        transcript = self.qwen_history(path, [(stamp, {"fileDiff": "\n".join(
            difflib.unified_diff(original, generated, lineterm=""))})])
        generated[4] = "option_3 = configure_by_hand()"
        self.historical_commit(path, generated)
        audit = json.loads(self.git("ai-lines", "backfill", "--base", base, "--exports-only",
                                    "--qwen-transcript", transcript))
        self.assertEqual((audit["matched_commit_lines"], audit["unmatched_commit_lines"]), (4, 2))

    def test_backfill_counts_reordered_lines_once_and_leaves_ambiguous_copies_unknown(self):
        path = self.repo / "checks.py"
        base = self.git("rev-parse", "HEAD").strip()
        stamp = int(self.git("show", "-s", "--format=%ct").strip())
        rows = [f"check_{i} = register({i})" for i in range(1, 5)]
        transcript = self.qwen_history(path, [(stamp, {"fileDiff": "\n".join(
            difflib.unified_diff([], rows, lineterm=""))})])
        args = ("ai-lines", "backfill", "--base", base, "--exports-only", "--qwen-transcript", transcript)
        self.historical_commit(path, rows[2:] + rows[:2])
        audit = json.loads(self.git(*args))
        self.assertEqual(audit["matched_commit_lines"], 4)
        self.git("switch", "-c", "with-a-copy", base)
        self.historical_commit(path, [*rows[2:], *rows[:2], rows[0]])
        audit = json.loads(self.git(*args))
        self.assertEqual((audit["matched_commit_lines"], audit["unmatched_commit_lines"]), (3, 2))

    def test_backfill_recovers_survivors_of_a_partially_rewritten_hunk(self):
        path = self.repo / "settings.py"
        before = ["header = read_settings()", "footer = close_settings()"]
        written = [before[0], *[f"settings_{i} = configure({i})" for i in range(1, 6)], before[-1]]
        path.write_bytes(("\n".join(before) + "\n").encode())
        self.git("add", path.name)
        self.commit("-m", "Existing file")
        base = self.git("rev-parse", "HEAD").strip()
        stamp = int(self.git("show", "-s", "--format=%ct").strip())
        patch = "\n".join(difflib.unified_diff(before, written, lineterm=""))
        transcript = self.qwen_history(path, [(stamp, {"fileDiff": patch})])
        written[3] = "settings_3 = configure_by_hand()"
        path.write_bytes(("\n".join(written) + "\n").encode())
        self.git("add", path.name)
        self.commit("--no-verify", "-m", "Save AI and human changes in the same patch")
        audit = json.loads(self.git("ai-lines", "backfill", "--base", base, "--exports-only",
                                    "--qwen-transcript", transcript))
        self.assertEqual(audit["matched_commit_lines"], 4)
        self.assertEqual(audit["unmatched_commit_lines"], 1)
        self.assertEqual(audit["unmatched_write_hunks"], 0)
        report = json.loads(self.git("ai-lines", "show-commit", "--json"))
        self.assertEqual(report["eligible_added_lines"], 5)
        self.assertEqual(report["verified_ai_added_lines"], 4)

        transcript = self.qwen_history(path, [(stamp, {
            "fileDiffTruncated": True, "originalContent": "\n".join(before) + "\n",
            "newContent": "\n".join([*written[:3], "settings_3 = configure(3)", *written[4:]]) + "\n",
        })])
        transcript.write_bytes(b"\xff\n" + transcript.read_bytes())
        audit = json.loads(self.git("ai-lines", "backfill", "--base", base, "--exports-only",
                                    "--qwen-transcript", transcript))
        self.assertEqual(audit["matched_commit_lines"], 4)
        self.assertEqual(audit["gaps"]["qwen_invalid_record"], 1)

    def test_backfill_replays_old_and_sequential_writes_without_reviving_deleted_lines(self):
        path = self.repo / "history.py"
        self.command_env.update(GIT_AUTHOR_DATE="2026-09-03T01:00:00Z", GIT_COMMITTER_DATE="2026-09-03T01:00:00Z")
        old = ["header = initialize()", "footer = finalize()"]
        initial = [old[0], "alpha = use_first()", "beta = use_second()", "retired = legacy()", old[-1]]
        edited = [old[0], "alpha = use_first()", "beta = use_latest()", old[-1]]
        path.write_bytes(("\n".join(old) + "\n").encode())
        self.git("add", path.name)
        self.commit("-m", "Existing file")
        base = self.git("rev-parse", "HEAD").strip()
        events = [(stamp, {"fileDiff": "\n".join(difflib.unified_diff(before, after, lineterm=""))})
                  for stamp, before, after in [("2026-09-03T08:00:00Z", old, initial),
                                               ("2026-09-03T08:00:00Z", initial, edited)]]
        transcript = self.qwen_history(path, events)
        edited.insert(-1, "retired = legacy()")
        path.write_bytes(("\n".join(edited) + "\n").encode())
        self.git("add", path.name)
        self.command_env.update(GIT_AUTHOR_DATE="2026-12-03T01:00:00Z", GIT_COMMITTER_DATE="2026-12-03T01:00:00Z")
        self.commit("--no-verify", "-m", "Land old work with a manual re-addition")
        args = ("ai-lines", "backfill", "--base", base, "--exports-only", "--qwen-transcript", transcript)
        limited = json.loads(self.git(*args, "--lookback-days", "30"))
        self.assertEqual(limited["matched_commit_lines"], 0)
        audit = json.loads(self.git(*args, "--qwen-transcript", transcript))
        self.assertEqual(audit["matched_commit_lines"], 2)
        proof = json.loads(self.git("ai-lines", "show-commit", "--json"))
        self.assertEqual(proof["eligible_added_lines"], 3)
        self.assertEqual(proof["verified_ai_added_lines"], 2)

    def test_backfill_recovers_a_logged_move_before_the_first_git_snapshot(self):
        archived = self.repo.parent / "archived checkout"
        original = archived / "draft.py"
        final = self.repo / "final.py"
        base = self.git("rev-parse", "HEAD").strip()
        stamp = int(self.git("show", "-s", "--format=%ct").strip())
        before = ["method_a = load_users()", "method_b = load_orders()", "method_c = load_events()"]
        after = [*before[:2], "method_c = load_by_hand()"]
        final.write_bytes(("\n".join(after) + "\n").encode())
        (self.repo / "copied.py").write_bytes(final.read_bytes())
        self.git("add", "final.py", "copied.py")
        self.commit("--no-verify", "-m", "Commit moved file and a manual copy")
        export = Path(self.temp.name) / "open.json"
        session = {
            "info": {"id": "ses_moved", "directory": str(archived)},
            "messages": [{"info": {"role": "assistant"}, "parts": [
                {"type": "tool", "tool": "write", "callID": "create", "state": {
                    "status": "completed", "time": {"end": stamp}, "metadata": {"exists": False},
                    "input": {"filePath": str(original), "content": "\n".join(before) + "\n"},
                }},
                {"type": "tool", "tool": "apply_patch", "callID": "move", "state": {
                    "status": "completed", "time": {"end": stamp},
                    "metadata": {"files": [{"filePath": str(original), "movePath": str(archived / final.name),
                                             "type": "move"}]},
                }},
            ]}],
        }
        export.write_text(json.dumps(session), encoding="utf-8")
        args = ("ai-lines", "backfill", "--base", base, "--exports-only", "--opencode-export", export,
                "--session-root", archived)
        audit = json.loads(self.git(*args))
        self.assertEqual(audit["matched_commit_lines"], 2)
        proof = json.loads(self.git("ai-lines", "show-commit", "--json"))
        self.assertEqual(proof["eligible_added_lines"], 6)
        self.assertEqual(proof["by_agent"], {"opencode": 2})

        session["messages"][0]["parts"].pop()
        export.write_text(json.dumps(session), encoding="utf-8")
        evidence = self.repo.parent / "audited.json"
        unmapped = json.loads(self.git(*args, "--out", evidence))
        self.assertEqual(unmapped["matched_commit_lines"], 0)
        mapped = json.loads(self.git(*args, "--out", evidence, "--rename", "draft.py", "final.py"))
        self.assertEqual(mapped["matched_commit_lines"], 2)
        self.assertEqual(mapped["declared_renames"], {"final.py": "draft.py"})
        self.assertEqual(json.loads(evidence.read_text(encoding="utf-8"))["declared_renames"],
                         mapped["declared_renames"])

    def test_both_agents_can_stamp_a_single_commit(self):
        self.git("ai-lines", "install", "--agent", "both")
        self.assertTrue((self.repo / ".opencode/plugins/ai-lines.js").is_file())
        self.edit("qwen.py", "paid = True\n")
        path = self.repo / "open.py"
        path.write_bytes(b"refund = True\n")
        event = {"cwd": str(self.repo), "sessionID": "ses_a", "callID": "tool_a",
                 "filePath": str(path), "originalContent": "", "newContent": "refund = True\n"}
        self.git("ai-lines", "capture", "--agent", "opencode", data=json.dumps(event).encode())
        self.git("add", "qwen.py", "open.py")
        message = self.commit("-m", "Two agents")
        self.assertIn("AI-Added-Lines: 2\n", message)
        report = json.loads(self.git("ai-lines", "show-commit", "--json"))
        self.assertEqual(report["by_agent"], {"qwen": 1, "opencode": 1})

    def test_init_preserves_qwen_comments_and_custom_hooks(self):
        settings = self.repo / ".qwen" / "settings.json"
        original = (
            '{\r\n  // Keep the project settings\r\n  "hooks": {\r\n'
            '    "PostToolUse": [\r\n      /* Existing hook */\r\n'
            '      {"matcher":"read_file", "hooks":[{"type":"command","command":"echo ok"}]},\r\n'
            '    ],\r\n  },\r\n  "proxy": "https://example.invalid/path",\r\n}\r\n'
        ).encode()
        settings.write_bytes(original)
        custom = self.repo / "company-hooks"
        custom.mkdir()
        policy = custom / "commit-msg"
        policy.write_bytes(b"#!/bin/sh\nprintf ran > company-hook-ran\n")
        policy.chmod(0o755)
        self.git("config", "core.hooksPath", str(custom))
        self.git("ai-lines", "init")
        updated = settings.read_bytes()
        self.git("ai-lines", "init")
        self.assertEqual(updated, settings.read_bytes())
        self.assertIn(b"// Keep the project settings\r\n", updated)
        self.assertIn(b"/* Existing hook */\r\n", updated)
        config = json.loads(json_view(updated.decode()))
        self.assertEqual({entry["matcher"] for entry in config["hooks"]["PostToolUse"]},
                         {"read_file", "^(edit|replace|write_file)$"})
        self.assertEqual(config["proxy"], "https://example.invalid/path")
        self.assertEqual(policy.read_bytes(), b"#!/bin/sh\nprintf ran > company-hook-ran\n")

        if supports_config_hooks(self.repo):
            self.edit("price.py", "rate = 3\n")
            self.git("ai-lines", "commit", "--stage", "price.py", "-m", "Add a rate")
            self.assertIn("AI-Added-Lines: 1\n", self.git("log", "-1", "--format=%B"))
            self.assertTrue((self.repo / "company-hook-ran").exists())

    def test_push_and_publish_updates_github_description(self):
        remote = Path(self.temp.name) / "remote.git"
        self.git("init", "--bare", str(remote))
        self.git("remote", "add", "origin", str(remote))
        self.git("push", "origin", "refs/heads/main")
        self.edit("price.py", "rate = 3\n")
        self.git("ai-lines", "commit", "--stage", "price.py", "-m", "Add an order rate")
        self.git("ai-lines", "push")
        self.assertEqual(self.git("rev-parse", "--symbolic-full-name", "@{upstream}").strip(),
                         "refs/remotes/origin/topic")

        published = {}
        writes = []
        url = "https://github.com/example/repo/pull/2"

        def fake_github(repo, repository, *args):
            self.assertEqual(repository, "github.com/example/repo")
            if args[:2] == ("pr", "list"):
                return json.dumps([{"number": 1, "baseRefName": "main", "isCrossRepository": True},
                                   *([{"number": 2, "baseRefName": "main", "isCrossRepository": False}]
                                     if published else [])])
            if args[:2] == ("repo", "view"):
                return '{"defaultBranchRef":{"name":"main"}}'
            if args[:2] == ("pr", "view"):
                sha = self.git("ls-remote", "origin", "refs/heads/topic").split()[0]
                return json.dumps({"body": published["body"], "url": url, "headRefOid": sha, "baseRefName": "main"})
            writes.append(args[:2])
            published["body"] = Path(args[args.index("--body-file") + 1]).read_text(encoding="utf-8")
            return url

        original_directory = Path.cwd()
        self.addCleanup(os.chdir, original_directory)
        os.chdir(self.repo)
        with patch("workflow.github_repository", return_value="github.com/example/repo"), \
                patch("workflow.gh", side_effect=fake_github), redirect_stdout(StringIO()):
            main(["pr"])
            self.assertIn("- Add an order rate", published["body"])
            self.assertIn("| 已确认 AI 新增 | 1 |", published["body"])
            main(["pr"])
            self.assertEqual(writes, [("pr", "create")])

            published["body"] = "Review context\n\n" + published["body"]
            self.edit("shipping.py", "fixed_fee = 9\n")
            self.git("ai-lines", "commit", "--stage", "shipping.py", "-m", "Add a shipping fee")
            with self.assertRaisesRegex(ValueError, "本地 HEAD"):
                main(["pr"])
            self.git("ai-lines", "push")
            main(["pr"])
            self.assertEqual(writes, [("pr", "create"), ("pr", "edit")])
            self.assertTrue(published["body"].startswith("Review context\n\n"))
            self.assertIn("| 已确认 AI 新增 | 2 |", published["body"])
            self.assertEqual(published["body"].count("<!-- ai-lines:start -->"), 1)

    def test_init_migrates_alias_and_plugin_and_reads_legacy_evidence(self):
        self.git("ai-lines", "init", "--agent", "both")
        plugin = self.repo / ".opencode" / "plugins" / "ai-lines.js"
        legacy_plugin = plugin.with_name("qwen-ai-lines.js")
        plugin.rename(legacy_plugin)
        self.edit("rate.py", "rate = 3\n")
        state = self.repo / ".git" / "ai-lines"
        legacy_state = state.with_name("qwen-ai-lines")
        state.rename(legacy_state)
        self.git("config", "alias.ai-lines", "!python -X utf8 -B old/qwen-ai-lines/scripts/ai_lines.py")
        self.cmd(sys.executable, "-X", "utf8", "-B", CLI, "init", "--agent", "both")
        self.assertTrue(plugin.is_file())
        self.assertFalse(legacy_plugin.exists())
        self.git("ai-lines", "commit", "--stage", "rate.py", "-m", "Keep captured evidence")
        self.assertIn("AI-Added-Lines: 1\n", self.git("log", "-1", "--format=%B"))
        self.assertTrue((legacy_state / "writes.sqlite3").is_file())


if __name__ == "__main__":
    unittest.main()
