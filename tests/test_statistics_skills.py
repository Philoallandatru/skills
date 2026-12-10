"""Integration tests for personal history, Bitbucket receipts, and impact reports."""

import csv
import json
import os
import sqlite3
import subprocess
import sys
import tempfile
import unittest
from collections import Counter
from datetime import date, datetime
from pathlib import Path
from types import SimpleNamespace

ROOT = Path(__file__).resolve().parents[1]
HISTORY = ROOT / "ai-code-history-report/scripts/report_history.py"
TRACK = ROOT / "ai-code-usage-tracking/scripts/track_usage.py"
IMPACT = ROOT / "ai-impact/scripts/report.py"
sys.path.insert(0, str(IMPACT.parent))
from local_usage import Usage, opencode_events, qwen_events
START = "2026-11-19"
AUTHOR_DATE = START + "T09:00:00+08:00"


class StatisticsSkills(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.tmp = Path(folder.name)
        self.repo = self.tmp / "working repo"
        self.repo.mkdir()
        self.env = {**os.environ, "GIT_CONFIG_NOSYSTEM": "1", "GIT_CONFIG_GLOBAL": os.devnull,
                    "GIT_AUTHOR_DATE": AUTHOR_DATE, "GIT_COMMITTER_DATE": AUTHOR_DATE}
        self.git("init", "-b", "main")
        self.git("config", "user.name", "Tester")
        self.git("config", "user.email", "tester@example.invalid")
        self.git("config", "core.autocrlf", "false")
        self.git("commit", "--allow-empty", "-m", "Base")
        self.base = self.git("rev-parse", "HEAD")

    def cmd(self, *arguments, cwd=None, expected=0):
        result = subprocess.run(arguments, cwd=cwd or self.repo, env=self.env,
                                capture_output=True, encoding="utf-8", errors="replace", timeout=60)
        self.assertEqual(result.returncode, expected, result.stderr + result.stdout)
        return result.stdout.strip(), result.stderr.strip()

    def git(self, *arguments, cwd=None):
        return self.cmd("git", *arguments, cwd=cwd)[0]

    def py(self, script, *arguments, cwd=None, expected=0):
        return self.cmd(sys.executable, "-X", "utf8", "-B", script, *arguments, cwd=cwd, expected=expected)

    def csv(self, file):
        with file.open(encoding="utf-8-sig", newline="") as stream:
            return list(csv.DictReader(stream))

    def mixed_commit(self):
        self.git("switch", "-c", "topic")
        qwen = self.repo / "qwen.py"
        open_file = self.repo / "open.py"
        qwen.write_bytes(b"qwen_a = 1\nqwen_b = 2\n")
        open_file.write_bytes(b"open_a = 3\nopen_b = 4\n")
        (self.repo / "manual.py").write_bytes(b"manual = 5\n")
        self.git("add", ".")
        self.git("commit", "-m", "Two tools and one manual line")
        head = self.git("rev-parse", "HEAD")
        scope = {"cwd": str(self.repo), "sessionId": "qwen-proof", "timestamp": AUTHOR_DATE}
        transcript = self.tmp / "qwen.jsonl"
        transcript.write_text("\n".join(map(json.dumps, [
            {**scope, "type": "assistant", "message": {"parts": [{"functionCall": {
                "id": "qwen-event", "name": "write_file", "args": {"file_path": str(qwen)},
            }}]}},
            {**scope, "type": "tool_result", "toolCallResult": {"callId": "qwen-event", "status": "success",
                "resultDisplay": {"fileDiff": "--- /dev/null\n+++ b/qwen.py\n@@ -0,0 +1,2 @@\n+qwen_a = 1\n+qwen_b = 2"}}},
        ])), encoding="utf-8")
        export = self.tmp / "opencode.json"
        export.write_text(json.dumps({
            "info": {"id": "ses_open", "directory": str(self.repo)},
            "messages": [{"info": {"role": "assistant"}, "parts": [{
                "type": "tool", "tool": "write", "callID": "open-event", "state": {
                    "status": "completed", "time": {"end": AUTHOR_DATE},
                    "input": {"filePath": str(open_file), "content": "open_a = 3\nopen_b = 4\n"},
                    "metadata": {"exists": False},
                },
            }]}],
        }), encoding="utf-8")
        self.git("switch", "main")
        self.git("merge", "--no-ff", "topic", "-m", "Land topic")
        return head, self.git("rev-parse", "HEAD"), transcript, export

    def test_personal_history_cli_reconciles_both_tools_and_emits_line_coordinates(self):
        head, landed, qwen, open_export = self.mixed_commit()
        destination = self.tmp / "personal"
        self.py(HISTORY, "--repo", self.repo, "--target", landed, "--from", START, "--to", START,
                "--repo-id", "TEAM/repo", "--employee", "E001", "--out", destination,
                "--exports-only", "--opencode-export", open_export,
                "--qwen-transcript", qwen, "--qwen-transcript", qwen)
        row, = self.csv(destination / "report.csv")
        self.assertEqual((row["eligible_added_lines"], row["verified_ai_added_lines"],
                          row["unknown_source_added_lines"]), ("5", "4", "1"))
        self.assertEqual((row["opencode_lines"], row["qwen_code_lines"]), ("2", "2"))
        evidence = self.csv(destination / "local-evidence.csv")
        self.assertEqual(len(evidence), 4)
        self.assertEqual({item["integration_sha"] for item in evidence}, {landed})
        self.assertEqual({item["git_author_sha"] for item in evidence}, {head})

    def test_bitbucket_notes_events_and_date_range_report(self):
        head, landed, qwen, open_export = self.mixed_commit()
        bare = self.tmp / "shared.git"
        self.git("init", "--bare", "-b", "main", bare)
        self.git("remote", "add", "origin", bare)
        self.git("push", "origin", "main")
        self.py(TRACK, "--repo", self.repo, "install", "--manual", "--repo-id", "TEAM/repo", "--employee", "E001")
        self.py(TRACK, "--repo", self.repo, "record", "--commit", head, "--exports-only",
                "--qwen-transcript", qwen, "--opencode-export", open_export)
        review = self.tmp / "statistics"
        self.git("clone", bare, review)
        info = ("--repo-id", "TEAM/repo", "--branch", "refs/heads/main")
        out, _ = self.py(TRACK, "--repo", review, "landed", *info, "--before", self.base, "--after", landed,
                         "--source", head, "--at", AUTHOR_DATE)
        self.assertEqual(json.loads(out)["verified_ai_added_lines"], 0)
        self.py(TRACK, "--repo", self.repo, "publish", "--push")
        self.py(TRACK, "--repo", review, "fetch-notes")
        received = self.tmp / "events"
        request = {"id": 17, "fromRef": {"latestCommit": head},
                   "toRef": {"latestCommit": landed, "id": "refs/heads/main"},
                   "properties": {"mergeCommit": {"id": landed}}}
        pr = self.tmp / "pr.json"
        pr.write_text(json.dumps({"eventKey": "pr:merged", "pullRequest": request, "date": AUTHOR_DATE}))
        ref = self.tmp / "ref.json"
        ref.write_text(json.dumps({"eventKey": "repo:refs_changed", "date": AUTHOR_DATE, "changes": [
            {"refId": "refs/heads/main", "fromHash": self.base, "toHash": landed},
        ]}))
        for delivery in (pr, ref, pr):
            self.py(TRACK, "--repo", review, "event", *info, "--payload", delivery, "--directory", received)
        self.assertEqual(len(list(received.glob("landed-*.json"))), 2)
        output = self.tmp / "team.csv"
        self.py(TRACK, "monthly", "--directory", received, "--repo-id", "TEAM/repo",
                "--branch", "refs/heads/main", "--from", START, "--to", START, "--out", output)
        repository, = [row for row in self.csv(output) if row["level"] == "repository"]
        self.assertEqual((repository["landings"], repository["eligible_added_lines"],
                          repository["verified_ai_added_lines"]), ("1", "5", "4"))

    def test_bitbucket_landed_recovers_unchanged_lines_after_rename_and_edit(self):
        head, _, qwen, open_export = self.mixed_commit()
        self.py(TRACK, "--repo", self.repo, "install", "--manual", "--repo-id", "TEAM/repo", "--employee", "E001")
        self.py(TRACK, "--repo", self.repo, "record", "--commit", head, "--exports-only",
                "--qwen-transcript", qwen, "--opencode-export", open_export)
        self.git("switch", "-c", "squash-base", self.base)
        self.git("merge", "--squash", "topic")
        self.git("mv", "qwen.py", "renamed.py")
        (self.repo / "renamed.py").write_bytes(b"qwen_a = 1\nmanual = 9\n")
        (self.repo / "open.py").write_bytes(b"open_a = 13\nopen_b = 4\n")
        self.git("add", "renamed.py", "open.py")
        self.git("commit", "-m", "Squash with edits both before and after a rename")
        landed = self.git("rev-parse", "HEAD")
        self.assertRegex(self.git("diff", "--name-status", "-M", head, landed), r"R\d+\tqwen\.py\trenamed\.py")
        out, _ = self.py(TRACK, "--repo", self.repo, "landed", "--repo-id", "TEAM/repo",
                         "--branch", "refs/heads/main", "--before", self.base, "--after", landed,
                         "--source", head, "--at", AUTHOR_DATE)
        self.assertEqual(json.loads(out), {"eligible_added_lines": 5, "verified_ai_added_lines": 2,
                                           "unknown_source_added_lines": 3})

    def test_impact_cli_combines_real_csv_contracts_and_keeps_cash_separate(self):
        code = self.tmp / "merged.csv"
        code.write_text("level,repository,target_branch,from_date,to_date,status,eligible_added_lines,"
                        "verified_ai_added_lines,unknown_source_added_lines\n"
                        f"total,github.com/example/orders,main,{START},{START},ok,100,40,60\n", encoding="utf-8")
        task = self.tmp / "tasks.csv"
        task.write_text("accepted_date,project,task_id,kind,tool,baseline_hours,actual_hours,reworked,defect\n"
                        f"{START},github.com/example/orders,T1,feature,opencode,8,5,1,0\n"
                        f"{START},github.com/example/orders,T2,test,qwen,6,4,0,0\n", encoding="utf-8")
        flags = ["all", "--no-local", "--from", START, "--to", START, "--code", code, "--tasks", task,
                 "--rate", "100", "--cost", "100", "--cash-saved", "20"]
        output, _ = self.py(IMPACT, *flags, "--format", "json")
        result = json.loads(output)["指标"]
        self.assertEqual(result["合入贡献"]["已验证 AI 行"], 40)
        self.assertEqual(result["验收产出"]["AI 参与任务"], 2)
        self.assertEqual(result["交付质量"]["返工任务率 (%)"], 50)
        self.assertEqual(result["工时估算"]["估算节约 (h)"], 5)
        self.assertEqual(result["成本收益"]["等效 ROI (%)"], 400)
        self.assertEqual(result["成本收益"]["现金净节省 (元)"], -80)
        self.py(IMPACT, *flags, "--out", self.tmp / "impact.md")
        self.py(IMPACT, *flags, "--out", self.tmp / "impact.csv")
        output, _ = self.py(IMPACT, "template")
        self.assertIn("task_id", output)
        for view in ("code", "delivery", "quality", "time", "roi", "summary"):
            content, _ = self.py(IMPACT, view, *flags[1:], "--format", "json")
            self.assertTrue(json.loads(content)["指标"], view)

    def test_impact_usage_readers_handle_both_tools_and_duplicate_logs(self):
        usage_dir = self.tmp / "qwen" / "usage"
        usage_dir.mkdir(parents=True)
        item = {"id": "duplicate", "sessionId": "shared", "timestamp": AUTHOR_DATE,
                "model": "qwen-fixture", "totalTokens": 8}
        (usage_dir / "token-usage-fixture.jsonl").write_text(
            "\n".join(map(json.dumps, [item, item, {**item, "id": "no-token", "totalTokens": None}])),
            encoding="utf-8")
        database = self.tmp / "fixture.db"
        stamp = int(datetime.fromisoformat(AUTHOR_DATE).timestamp() * 1000)
        with sqlite3.connect(database) as conn:
            conn.executescript("""
                CREATE TABLE session (id TEXT, directory TEXT);
                CREATE TABLE message (time_created INTEGER, session_id TEXT, data TEXT);
                INSERT INTO session VALUES ('shared', 'unused');
            """)
            assistant = {"role": "assistant", "time": {"completed": stamp}, "modelID": "open-fixture",
                         "tokens": {"input": 2, "output": 3, "reasoning": 0, "cache": {"read": 1, "write": 0}}}
            conn.execute("INSERT INTO message VALUES (?, 'shared', ?)", (stamp, json.dumps(assistant)))
            conn.execute("INSERT INTO message VALUES (?, 'shared', ?)", (stamp, json.dumps({"role": "user"})))
        conn.close()
        args = SimpleNamespace(start=date.fromisoformat(START), end=date.fromisoformat(START), workspace=None)
        issues = Counter()
        usage = Usage()
        for tool, events in (("qwen", qwen_events(usage_dir.parent, args, issues)),
                             ("opencode", opencode_events(database, args, issues))):
            for day, session, _model, tokens in events:
                usage.add(tool, day, session, tokens)
        self.assertEqual(issues["重复记录已去重"], 1)
        self.assertEqual(usage.metrics(), {"活跃天数": 1, "会话数": 2, "用量记录数": 3,
                                          "已知 Token": 14, "缺 Token 的记录": 1})
        self.env.update(QWEN_HOME=str(usage_dir.parent), OPENCODE_DB=str(database))
        raw, _ = self.py(IMPACT, "usage", "--from", START, "--to", START, "--format", "json")
        self.assertEqual(json.loads(raw)["指标"]["用量 · 本机合计"], usage.metrics())
