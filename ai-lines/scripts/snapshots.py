"""Resolve line provenance in a commit, a PR or the actual landing interval."""

import json
from collections import Counter, defaultdict
from functools import lru_cache

from evidence import AGENTS, project
from git_lines import additions, blob_at, origins, rename_sources, revision, value
from receipts import parent_tree, parse_line_map, receipt
from session_audit import AUDIT_REVISION, audit_dir


def pr_range(repo, base, head):
    base, head = revision(repo, base), revision(repo, head)
    return value(repo, "merge-base", base, head), head


class Proofs:
    def __init__(self, repo, evidence_files, *, local_audits=True, receipts=True):
        self.repo = repo
        self.receipts = receipts
        self.directory = audit_dir(repo) if local_audits else None
        self.external = defaultdict(list)
        for path in dict.fromkeys(evidence_files):
            data = json.loads(path.read_text(encoding="utf-8-sig"))
            if data.get("schema") != "ai-line-audit/v1":
                raise ValueError(f"无法识别会话补审文件 {path}")
            for sha, proof in data["commits"].items():
                self.external[sha].append(proof)

    @lru_cache(maxsize=512)
    def for_commit(self, sha):
        direct = receipt(self.repo, sha) if self.receipts else None
        audits = list(self.external.get(sha, []))
        if self.directory is not None:
            for saved in sorted((self.directory / sha).glob("*.json")):
                audits.append(json.loads(saved.read_text(encoding="utf-8-sig")))
        claims = [] if direct is None else [(direct, False)]
        excluded = defaultdict(list)
        # A live receipt takes precedence on the specific lines it corroborates.
        if audits:
            snapshot = [parent_tree(self.repo, sha), value(self.repo, "rev-parse", sha + "^{tree}")]
            for candidate in audits:
                if candidate.get("snapshot") != snapshot:
                    continue
                legacy = candidate.get("audit_revision") != AUDIT_REVISION
                claims.append((parse_line_map(candidate["lines"]), legacy))
                if not legacy:
                    for path, (blob, agents) in parse_line_map(candidate.get("legacy_exclusions", {})).items():
                        if blob_at(self.repo, sha, path) == blob:
                            for agent, numbers in agents.items():
                                excluded[path, agent].extend(numbers)
        return direct, claims, excluded

    def agents(self, sha, path, number):
        direct, claims, excluded = self.for_commit(sha)
        found = set()
        for item, legacy in claims:
            if path not in item:
                continue
            blob, by_agent = item[path]
            if blob_at(self.repo, sha, path) != blob:
                continue
            matched = {agent for agent, ranges in by_agent.items() if any(a <= number <= b for a, b in ranges)
                       and (not legacy or not any(a <= number <= b for a, b in excluded.get((path, agent), ())))}
            if item is direct and matched:
                return matched, True
            found.update(matched)
        return found, direct is not None or bool(found)


def line_origins(repo, head, change):
    return {n: (sha, path, number) for n, sha, path, number in origins(repo, head, change)}


def source_proof(source_change, change, locations, proofs):
    tagged = defaultdict(set)
    known = set()
    for number, location in locations.items():
        agents, covered = proofs.agents(*location)
        if covered:
            known.add(number)
        for agent in agents:
            tagged[agent].add(number)
    projected = defaultdict(set)
    for agent, positions in tagged.items():
        for number in project(source_change.tokens, change.tokens, positions):
            projected[number].add(agent)
    return projected, project(source_change.tokens, change.tokens, known)


def snapshot(repo, mode, before, after, evidence_files, source=None, *, sources=(), history=None, intermediate=()):
    if history is None:
        proofs, audit_proofs = Proofs(repo, evidence_files), None
    else:
        proofs = Proofs(repo, (), local_audits=False)
        audit_proofs = Proofs(repo, evidence_files, receipts=False)
    source_changes = [
        (head, {change.path: change for change in additions(repo, base, head)}, rename_sources(repo, head, after))
        for base, head in ((source,) if source else sources)
    ]
    counts = Counter()
    evidence_counts = Counter()
    total = missing = 0
    final_history = history.get(after, {}) if history else {}
    earlier_history = {sha: history[sha] for sha in intermediate if history and sha in history}
    for change in additions(repo, before, after):
        total += len(change.numbers)
        locations = ({n: (after, change.path, n) for n in change.numbers} if mode == "commit"
                     else line_origins(repo, after, change))
        native = {n: proofs.agents(*location) for n, location in locations.items()}
        pr_agents, pr_known = defaultdict(set), set()
        pr_audits = defaultdict(set)
        for head, changes, renames in source_changes:
            source_path = renames.get(change.path, change.path)
            source_change = changes.get(source_path)
            if source_change is None:
                continue
            source_locations = line_origins(repo, head, source_change)
            projected, known = source_proof(source_change, change, source_locations, proofs)
            for number, tags in projected.items():
                pr_agents[number].update(tags)
            pr_known.update(known)
            if audit_proofs is not None:
                projected_audit, _ = source_proof(source_change, change, source_locations, audit_proofs)
                for number, tags in projected_audit.items():
                    pr_audits[number].update(tags)
        for number in change.numbers:
            agents, known = native.get(number, (set(), False))
            agents = agents or pr_agents.get(number)
            history_agents = final_history.get((change.path, number), set())
            if earlier_history and number in locations:
                sha, path, original = locations[number]
                history_agents = history_agents | earlier_history.get(sha, {}).get((path, original), set())
            if audit_proofs is not None:
                history_agents = history_agents | pr_audits.get(number, set())
                if number in locations:
                    local_agents, _ = audit_proofs.agents(*locations[number])
                    history_agents |= local_agents
                evidence_counts["git_ai_added_lines"] += bool(agents)
                evidence_counts["history_ai_added_lines"] += bool(history_agents)
                evidence_counts["overlap_ai_added_lines"] += bool(agents and history_agents)
            agents = agents or history_agents
            if agents:
                counts[next(iter(agents)) if len(agents) == 1 else "multiple"] += 1
            elif not known and number not in pr_known:
                missing += 1
    confirmed = sum(counts.values())
    report = {
        "kind": mode, "before": before, "after": after, "source": source,
        "eligible_added_lines": total, "verified_ai_added_lines": confirmed,
        "unknown_source_added_lines": total - confirmed, "missing_receipt_added_lines": missing,
        "by_agent": dict(sorted(counts.items())),
    }
    if history is not None:
        report.update({field: evidence_counts[field] for field in (
            "git_ai_added_lines", "history_ai_added_lines", "overlap_ai_added_lines",
        )})
    return report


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
