"""Resolve line provenance in a commit, a PR or the actual landing interval."""

import json
from collections import Counter, defaultdict
from functools import lru_cache

from evidence import AGENTS, project
from git_lines import additions, blob_at, origins, revision, value
from receipts import parent_tree, parse_line_map, receipt
from session_audit import audit_dir


def pr_range(repo, base, head):
    base, head = revision(repo, base), revision(repo, head)
    return value(repo, "merge-base", base, head), head


class Proofs:
    def __init__(self, repo, evidence_files):
        self.repo = repo
        self.directory = audit_dir(repo)
        self.external = defaultdict(list)
        for path in evidence_files:
            data = json.loads(path.read_text(encoding="utf-8-sig"))
            if data.get("schema") != "ai-line-audit/v1":
                raise ValueError(f"无法识别会话补审文件 {path}")
            for sha, proof in data["commits"].items():
                self.external[sha].append(proof)

    @lru_cache(maxsize=512)
    def for_commit(self, sha):
        direct = receipt(self.repo, sha)
        audits = list(self.external.get(sha, []))
        for saved in sorted((self.directory / sha).glob("*.json")):
            audits.append(json.loads(saved.read_text(encoding="utf-8-sig")))
        claims = [] if direct is None else [direct]
        # A live receipt takes precedence on the specific lines it corroborates.
        if audits:
            snapshot = [parent_tree(self.repo, sha), value(self.repo, "rev-parse", sha + "^{tree}")]
            for candidate in audits:
                if candidate.get("snapshot") == snapshot:
                    claims.append(parse_line_map(candidate["lines"]))
        return direct, claims

    def agents(self, sha, path, number):
        direct, claims = self.for_commit(sha)
        found = set()
        for item in claims:
            if path not in item:
                continue
            blob, by_agent = item[path]
            if blob_at(self.repo, sha, path) != blob:
                continue
            matched = {agent for agent, ranges in by_agent.items() if any(a <= number <= b for a, b in ranges)}
            if item is direct and matched:
                return matched, True
            found.update(matched)
        return found, direct is not None or bool(found)


def attribution(repo, head, change, proofs, *, commit_only=False):
    if commit_only:
        return {n: proofs.agents(head, change.path, n) for n in change.numbers}
    return {n: proofs.agents(sha, path, number) for n, sha, path, number in origins(repo, head, change)}


def source_proof(repo, source_head, source_change, change, proofs):
    if source_change is None:
        return {}, set()
    tagged = defaultdict(set)
    known = set()
    for number, (agents, covered) in attribution(repo, source_head, source_change, proofs).items():
        if covered:
            known.add(number)
        for agent in agents:
            tagged[agent].add(number)
    projected = defaultdict(set)
    for agent, positions in tagged.items():
        for number in project(source_change.tokens, change.tokens, positions):
            projected[number].add(agent)
    return projected, project(source_change.tokens, change.tokens, known)


def snapshot(repo, mode, before, after, evidence_files, source=None):
    proofs = Proofs(repo, tuple(evidence_files))
    source_head = None
    source_changes = {}
    if source:
        source_base, source_head = source
        source_changes = {change.path: change for change in additions(repo, source_base, source_head)}
    counts = Counter()
    total = missing = 0
    for change in additions(repo, before, after):
        total += len(change.numbers)
        native = attribution(repo, after, change, proofs, commit_only=mode == "commit")
        pr_agents, pr_known = source_proof(repo, source_head, source_changes.get(change.path), change, proofs)
        for number in change.numbers:
            agents, known = native.get(number, (set(), False))
            agents = agents or pr_agents.get(number)
            if agents:
                counts[next(iter(agents)) if len(agents) == 1 else "multiple"] += 1
            elif not known and number not in pr_known:
                missing += 1
    confirmed = sum(counts.values())
    return {
        "kind": mode, "before": before, "after": after, "source": source,
        "eligible_added_lines": total, "verified_ai_added_lines": confirmed,
        "unknown_source_added_lines": total - confirmed, "missing_receipt_added_lines": missing,
        "by_agent": dict(sorted(counts.items())),
    }


def markdown(report):
    mode = report["kind"]
    heading, label, scope = {
        "commit": ("提交的 AI 代码行数", "提交新增源码", "第一父提交或空树到本次提交"),
        "pr": ("AI 代码行数 · PR 当前版本", "PR 最终新增源码", "共同祖先到 PR 头提交"),
        "landed": ("AI 代码行数 · 实际入库", "主干实际新增源码", "目标分支合入前到合入后"),
    }[mode]
    total = report["eligible_added_lines"]
    verified = report["verified_ai_added_lines"]
    ratio = f"{100 * verified / total:.1f}%" if total else "—"
    rows = [
        f"### {heading}", "", "| 指标 | 行数 |", "| --- | ---: |",
        f"| {label} | {total} |", f"| 已确认 AI 新增 | {verified} |",
    ]
    for tool, count in report["by_agent"].items():
        name = AGENTS.get(tool, "多个工具")
        rows.append(f"| {name} 已确认新增 | {count} |")
    rows.extend([
        f"| 来源未确认 | {report['unknown_source_added_lines']} |", "",
        f"已确认 AI 占比 **{ratio}**。来源未确认的行中，有 {report['missing_receipt_added_lines']} 行来自缺少有效统计记录的提交。",
        "", f"比较范围 `{report['before'][:12]}...{report['after'][:12]}`（{scope}）。",
    ])
    if report["source"]:
        rows.append(f"PR 来源范围 `{report['source'][0][:12]}...{report['source'][1][:12]}`。")
    return "\n".join(rows)
