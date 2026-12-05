"""Exercise the installed Qwen hook, native Git hooks and portable PR receipts."""

import difflib
import json
import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path


CLI = Path(__file__).resolve().parents[1] / "qwen-ai-lines" / "scripts" / "ai_lines.py"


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


if __name__ == "__main__":
    unittest.main()
