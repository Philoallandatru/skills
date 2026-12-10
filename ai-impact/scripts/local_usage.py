"""Read only local usage metadata. A usage entry is not a delivered task."""
import json
import os
import sqlite3
import subprocess
from collections import Counter, defaultdict
from datetime import datetime, timedelta, timezone
from pathlib import Path

TZ = timezone(timedelta(hours=8))
TOOLS = {"opencode": "OpenCode", "qwen": "Qwen Code"}


def git_activity(repo, ref, start, end, notes):
    """Count each first-parent commit once, including merges. Never fetch or read messages."""
    def git(*params):
        try:
            return subprocess.check_output(
                ["git", "--no-replace-objects", "-C", str(repo), *params],
                encoding="ascii", stderr=subprocess.PIPE, env={**os.environ, "GIT_NO_LAZY_FETCH": "1"},
            ).strip()
        except FileNotFoundError:
            raise ValueError("未找到 Git。仅本地分支模式需要 git 命令。") from None
        except subprocess.CalledProcessError:
            raise ValueError("无法读取本地 Git 历史，请检查 --repo 和 --ref 及本地对象是否完整。") from None

    tip = git("rev-parse", "--verify", "--end-of-options", ref + "^{commit}")
    if git("rev-parse", "--is-shallow-repository") == "true":
        notes.append("浅克隆只覆盖本地可见的历史，边界处可能缺失提交或父节点。")
    commits = merges = 0
    days = set()
    for row in git("rev-list", "--first-parent", "--timestamp", "--parents", tip, "--").splitlines():
        stamp, _sha, *parents = row.split()
        day = datetime.fromtimestamp(int(stamp), TZ).date()
        if start <= day <= end:
            days.add(day)
            commits += 1
            merges += int(len(parents) > 1)
    notes.append(f"本地仓库 {repo.name}，引用 {ref}，快照 {tip}。首父链按提交者日期统计，含所有作者及工具。")
    notes.append("合并提交包含在首父提交中。提交时间可能早于合入，提交数无法确定 PR 数、部署次数或 AI 归因。")
    return {"首父提交数": commits, "其中合并提交数": merges, "有提交的天数": len(days)}


def in_workspace(cwd, workspace):
    if workspace is None:
        return True
    if not cwd or not Path(cwd).is_absolute():
        return None
    return Path(os.path.abspath(cwd)).is_relative_to(workspace)


def qwen_directories(root):
    directories = {}
    for file in (root / "projects").glob("*/chats/**/*.jsonl"):
        try:
            with file.open(encoding="utf-8-sig") as stream:
                for line in stream:
                    item = json.loads(line)
                    if item.get("sessionId") and item.get("cwd"):
                        sid = item["sessionId"]
                        if directories.setdefault(sid, item["cwd"]) != item["cwd"]:
                            directories[sid] = None
                        break
        except (OSError, ValueError, AttributeError):
            continue
    return directories


def qwen_events(root, args, issues):
    files = sorted((root / "usage").glob("token-usage-*.jsonl"))
    if not files:
        raise FileNotFoundError("未找到 token-usage 日志")
    directories = qwen_directories(root) if args.workspace else {}
    seen = set()
    for file in files:
        with file.open("rb") as stream:
            for line in stream:
                try:
                    item = json.loads(line)
                    stamp = datetime.fromisoformat(item["timestamp"].replace("Z", "+00:00"))
                    if not stamp.tzinfo:
                        raise ValueError
                    day = stamp.astimezone(TZ).date()
                    if not args.start <= day <= args.end:
                        continue
                    sid, uid = item["sessionId"], item["id"]
                    if not sid or not uid:
                        raise ValueError
                    if uid in seen:
                        issues["重复记录已去重"] += 1
                        continue
                    seen.add(uid)
                    matched = in_workspace(directories.get(sid), args.workspace)
                    if matched is None:
                        issues["无法定位工作目录，已跳过"] += 1
                    if matched:
                        yield day, sid, item.get("model"), item.get("totalTokens")
                except (KeyError, ValueError, TypeError, AttributeError):
                    issues["日志无法解析，已跳过"] += 1


def opencode_events(path, args, issues):
    if not path.is_file():
        raise FileNotFoundError("未找到 opencode.db")
    start = datetime.combine(args.start, datetime.min.time(), TZ)
    stop = datetime.combine(args.end, datetime.min.time(), TZ) + timedelta(days=1)
    query = """
        SELECT m.time_created, m.session_id, s.directory, m.data
        FROM message m LEFT JOIN session s ON s.id=m.session_id
        WHERE m.time_created >= ? AND m.time_created < ?
    """
    db = sqlite3.connect(path.resolve().as_uri() + "?mode=ro", uri=True)
    try:
        for ms, sid, cwd, raw in db.execute(query, (int(start.timestamp()*1000), int(stop.timestamp()*1000))):
            try:
                item = json.loads(raw)
                if item["role"] != "assistant":
                    continue
                matched = in_workspace(cwd, args.workspace)
                if matched is None:
                    issues["无法定位工作目录，已跳过"] += 1
                if not matched:
                    continue
                if item.get("error") or not (item.get("time") or {}).get("completed"):
                    issues["失败或未结束的助手记录，已跳过"] += 1
                    continue
                tokens = item.get("tokens") or {}
                total = tokens.get("total")
                if total is None and "input" in tokens and "output" in tokens:
                    cache = tokens.get("cache") or {}
                    total = (tokens["input"] + tokens["output"] + tokens.get("reasoning", 0)
                             + cache.get("read", 0) + cache.get("write", 0))
                yield datetime.fromtimestamp(ms/1000, TZ).date(), sid, item.get("modelID"), total
            except (TypeError, KeyError, AttributeError, ValueError):
                issues["日志无法解析，已跳过"] += 1
    finally:
        db.close()


class Usage:
    def __init__(self):
        self.days = set()
        self.sessions = set()
        self.count = self.tokens = self.missing = 0

    def add(self, tool, day, sid, tokens):
        self.days.add(day)
        self.sessions.add((tool, sid))
        self.count += 1
        if type(tokens) is int and tokens >= 0:
            self.tokens += tokens
        else:
            self.missing += 1

    def metrics(self):
        return {"活跃天数": len(self.days), "会话数": len(self.sessions), "用量记录数": self.count,
                "已知 Token": self.tokens if self.count > self.missing else None,
                "缺 Token 的记录": self.missing}


def local_usage(args, notes):
    if args.project and not args.workspace:
        notes.append("项目用量待补 --workspace 本机工作目录，项目 ID 仅用于筛选报表和任务。")
        return {}
    opencode_dir = Path(os.environ.get("XDG_DATA_HOME") or Path.home() / ".local/share") / "opencode"
    sources = {
        "qwen": (qwen_events, Path(os.environ.get("QWEN_HOME") or Path.home() / ".qwen")),
        "opencode": (opencode_events, opencode_dir / (os.environ.get("OPENCODE_DB") or "opencode.db")),
    }
    groups = defaultdict(Usage)
    total = Usage()
    for tool, label in TOOLS.items():
        if args.tool not in ("all", tool):
            continue
        issues = Counter()
        reader, path = sources[tool]
        try:
            for day, sid, model, tokens in reader(path, args, issues):
                if model == "workflow-mock" and not args.include_mock:
                    issues["workflow-mock 测试记录，已跳过"] += 1
                    continue
                total.add(tool, day, sid, tokens)
                groups[label].add(tool, day, sid, tokens)
                if args.by != "tool":
                    part = day.isoformat() if args.by == "day" else str(model or "未知模型")
                    groups[f"{label} / {part}"].add(tool, day, sid, tokens)
            if label not in groups:
                notes.append(f"{label} 在所选范围内未找到有效用量记录。")
        except (OSError, sqlite3.Error) as error:
            notes.append(f"{label} 本机采集不完整（{error}）。")
        for reason, count in issues.items():
            notes.append(f"{label} {reason} {count} 条。")
    if total.count:
        notes.append("用量限本机已保存记录，含后台调用。跨日或跨模型会话在合计中去重。")
        if total.missing:
            notes.append("部分记录缺少 Token 数，汇总仅含已知值。")
        return {"本机合计": total.metrics(), **{key: groups[key].metrics() for key in sorted(groups)}}
    return {}
