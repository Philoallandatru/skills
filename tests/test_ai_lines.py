"""Exercise the installed Qwen hook, native Git hooks and portable PR receipts."""

import difflib
import json
import os
import subprocess
import sys
import tempfile
import unittest
from contextlib import redirect_stdout
from io import StringIO
from pathlib import Path
from unittest.mock import patch


CLI = Path(__file__).resolve().parents[1] / "ai-lines" / "scripts" / "ai_lines.py"
sys.path.insert(0, str(CLI.parent))

from ai_lines import main, supports_config_hooks
from qwen_settings import json_view


class Integration(unittest.TestCase):
    def setUp(self):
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
        env = {**os.environ, "GIT_CONFIG_NOSYSTEM": "1", "GIT_CONFIG_GLOBAL": os.devnull}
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
