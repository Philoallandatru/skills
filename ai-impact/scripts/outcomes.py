"""Validate landed-line summaries and accepted work. All amounts are CNY."""
import csv
from collections import Counter
from datetime import date
from decimal import Decimal, InvalidOperation

from local_usage import TOOLS

TASK_FIELDS = ("accepted_date", "project", "task_id", "kind", "tool",
               "baseline_hours", "actual_hours", "reworked", "defect")
LINE_FIELDS = ("eligible_added_lines", "verified_ai_added_lines", "unknown_source_added_lines")


def amount(value):
    try:
        result = Decimal(value)
    except (InvalidOperation, ValueError, TypeError):
        raise ValueError("金额和工时应为有效数字。") from None
    if not result.is_finite() or result < 0 or result > Decimal("1e15"):
        raise ValueError("请核实金额和工时，需为有限非负数且不超过 10^15。")
    return result


def percent(part, total):
    return Decimal(part) * 100 / total if total else None


def read_rows(path, fields):
    with path.open(encoding="utf-8-sig", newline="") as stream:
        reader = csv.DictReader(stream, strict=True)
        header = reader.fieldnames or []
        missing = set(fields) - set(header)
        if missing or len(header) != len(set(header)):
            raise ValueError(f"{path.name} 表头重复或缺少字段 {', '.join(sorted(missing))}")
        for row in reader:
            if None in row or None in row.values():
                raise ValueError(f"{path.name} 第 {reader.line_num} 行列数不符。")
            yield {key: value.strip() for key, value in row.items()}


def code_metrics(args, notes):
    added = verified = unknown = shared = 0
    seen = set()
    scopes = set()
    repo_scopes = {}
    for row in read_rows(args.code, (*LINE_FIELDS, "repository")):
        level = row.get("level", "personal")
        if level not in ("personal", "repository", "total"):
            continue
        repo = row["repository"]
        if args.project and repo != args.project:
            continue
        dates = (row.get("start_date") or row.get("from_date"), row.get("end_date") or row.get("to_date"))
        if dates != (args.start.isoformat(), args.end.isoformat()):
            raise ValueError("代码汇总日期与查询区间不同，请按相同起止日重新生成汇总。")
        branch = row.get("target_ref") or row.get("target_branch")
        if not repo or not branch or row.get("date_timezone", "Asia/Shanghai") != "Asia/Shanghai":
            raise ValueError("代码汇总缺少仓库或分支，或时区与北京时间不符。")
        if level == "personal" and not row.get("employee"):
            raise ValueError("个人代码汇总需提供 employee。")
        scope = (branch, row.get("scope_filters", ""), row.get("target_sha", ""))
        if repo_scopes.setdefault(repo, scope) != scope:
            raise ValueError("同仓库代码汇总使用了不同目标分支、快照或过滤口径。")
        key = (repo, row.get("employee", ""))
        if key in seen or (scopes and level not in scopes):
            raise ValueError("代码汇总存在重复仓库/人员、多分支或汇总层级混用，请先去重。")
        seen.add(key)
        scopes.add(level)
        n, ai, other = (int(row[name]) for name in LINE_FIELDS)
        if min(n, ai, other) < 0 or ai + other != n:
            raise ValueError("代码行校验失败，已验证 AI 行加未知行应等于有效新增行。")
        if args.tool != "all":
            if not all(k in row for k in ("opencode_lines", "qwen_code_lines", "multiple_tools_lines")):
                notes.append("此代码汇总未拆分工具，请选全部工具或使用个人历史汇总。")
                return {}
            op, qw, both = (int(row[k]) for k in ("opencode_lines", "qwen_code_lines", "multiple_tools_lines"))
            if min(op, qw, both) < 0 or op + qw + both != ai:
                raise ValueError("工具分项与已验证 AI 行不一致。")
            ai = op if args.tool == "opencode" else qw
            shared += both
        added += n
        verified += ai
        unknown += other
        status = row.get("status", "")
        if status and status not in ("ok", "evidence_lower_bound", "no_eligible_lines"):
            notes.append(f"{repo} 代码来源状态 {status}，结果仅覆盖可核实部分。")
        if row.get("history_notes"):
            notes.append(f"{repo} 历史采集存在缺口，详见源表 history_notes。")
    if not seen:
        notes.append("代码汇总中没有匹配的汇总行。")
        return {}
    notes.append("代码占比按合入的有效新增行加权，未知来源保留为未知。")
    result = {"有效新增行": added, "来源未知行": unknown}
    if args.tool == "all":
        result.update({"已验证 AI 行": verified, "已验证占比 (%)": percent(verified, added)})
    else:
        result.update({"该工具独立验证行": verified, "独立占全部新增 (%)": percent(verified, added),
                       "多工具共同验证行（另列）": shared})
    return result


def accepted_tasks(args, notes):
    if not args.tasks:
        return []
    selected, seen = [], set()
    required = ("accepted_date", "project", "task_id", "tool")
    for number, row in enumerate(read_rows(args.tasks, required), 2):
        for field in TASK_FIELDS:
            row.setdefault(field, "")
        if not args.start <= date.fromisoformat(row["accepted_date"]) <= args.end:
            continue
        if args.project and row["project"] != args.project:
            continue
        key = row["project"], row["task_id"]
        if not all(key) or key in seen:
            raise ValueError(f"任务表第 {number} 行项目或任务编号缺失或重复。")
        seen.add(key)
        tool = row["tool"].lower()
        if tool not in (*TOOLS, "both", "none"):
            raise ValueError(f"任务表第 {number} 行工具应为 opencode、qwen、both 或 none。")
        if args.tool != "all" and tool != args.tool:
            continue
        for name in ("baseline_hours", "actual_hours", "ai_cost"):
            row[name] = amount(row[name]) if row.get(name) else None
        if tool == "none" and row["ai_cost"]:
            raise ValueError(f"任务表第 {number} 行纯人工任务含 AI 费用，请核对。")
        for name in ("reworked", "defect"):
            if row[name] not in ("", "0", "1"):
                raise ValueError(f"任务表第 {number} 行 {name} 仅允许 0、1 或空白。")
        row["tool"] = tool
        selected.append(row)
    if not selected:
        notes.append("任务表中没有匹配的已验收任务。")
    if args.tool != "all":
        notes.append("单工具任务只含该工具独立参与的记录，排除多工具和纯人工任务。")
    return selected


def delivery(tasks, args):
    if args.accepted is not None:
        result = {"AI 参与任务": args.accepted}
        actual = args.hours[1] if args.hours else args.actual_hours
        if actual is not None:
            result.update(productivity(args.accepted, actual))
        return result
    if not tasks:
        return {}
    kinds = Counter(row["kind"] or "未分类" for row in tasks)
    ai = sum(row["tool"] != "none" for row in tasks)
    result = {"已验收任务": len(tasks), "AI 参与任务": ai}
    if args.tool == "all":
        result["AI 参与率 (%)"] = percent(ai, len(tasks))
    recorded = [row["actual_hours"] for row in tasks if row["actual_hours"] is not None]
    result["有实际工时的任务"] = len(recorded)
    if len(recorded) == len(tasks):
        result.update(productivity(len(tasks), sum(recorded)))
    result.update({f"验收 · {kind}": count for kind, count in sorted(kinds.items())})
    return result


def productivity(count, hours):
    return {"验收任务实际总人时": hours,
            "每项验收人时": hours / count if count else None,
            "每百人时验收量 (项)": Decimal(count) * 100 / hours if hours else None}


def quality(tasks):
    if not tasks:
        return {}
    result = {}
    for field, label in (("reworked", "返工"), ("defect", "缺陷")):
        known = [row[field] for row in tasks if row[field]]
        result[f"{label}已观察任务"] = len(known)
        result[f"{label}任务数"] = known.count("1") if known else None
        result[f"{label}任务率 (%)"] = percent(known.count("1"), len(known))
    return result


def task_cost(ai, supplied, notes):
    costs = [row["ai_cost"] for row in ai if row["ai_cost"] is not None]
    if not costs:
        return supplied
    if supplied is not None:
        raise ValueError("已填写逐项 ai_cost，请移除 --cost，避免同一费用记两次。")
    if len(costs) < len(ai):
        notes.append(f"AI 费用仅覆盖 {len(costs)}/{len(ai)} 项，缺失费用不按零计算。")
        return None
    return sum(costs)


def benefits(tasks, args, notes, show_roi):
    ai = [row for row in tasks if row["tool"] != "none"]
    matched = [row for row in ai if row["baseline_hours"] is not None and row["actual_hours"] is not None]
    time, money = {}, {}
    complete = bool(ai) and len(matched) == len(ai)
    ai_count = args.accepted if args.accepted is not None else len(ai)
    actual_total = args.actual_hours
    if ai and all(row["actual_hours"] is not None for row in ai):
        actual_total = sum(row["actual_hours"] for row in ai)
    if args.hours:
        baseline, actual = args.hours
        actual_total = actual
        complete = True
        notes.append("工时来自输入的同范围汇总，按人工基准估算。")
    else:
        baseline = sum(row["baseline_hours"] for row in matched)
        actual = sum(row["actual_hours"] for row in matched)
        if ai:
            time.update({"AI 任务数": len(ai), "工时配对任务数": len(matched)})
        if not complete:
            notes.append("节约工时待补配对的人工基准与实际人时。部分配对时，工时差仅覆盖已配对任务。")
        if actual_total is not None and not complete:
            time["全部 AI 任务实际人时"] = actual_total
    saved = baseline - actual
    if matched or args.hours:
        time.update({"基准人工工时 (h)": baseline, "实际人工工时 (h)": actual,
                     "估算节约 (h)": saved, "工时降幅 (%)": percent(saved, baseline)})
    if not show_roi:
        return time, money
    if args.rate is not None:
        money["综合时薪 (元/h)"] = args.rate
        if complete:
            money["释放人力价值 (元)"] = saved * args.rate
    cost = task_cost(ai, args.cost, notes)
    if cost is not None:
        money["AI 投入 (元)"] = cost
        if ai_count:
            money["AI 验收任务数"] = ai_count
            money["每项验收的 AI 投入 (元)"] = cost / ai_count
            if actual_total is not None and args.rate is not None:
                money["每项 AI 验收成本 (元)"] = (actual_total * args.rate + cost) / ai_count
        if args.cash_saved is not None:
            money["已确认现金节省 (元)"] = args.cash_saved
            money["现金净节省 (元)"] = args.cash_saved - cost
    elif args.cash_saved is not None:
        raise ValueError("--cash-saved 需要同口径的 --cost 或完整的逐项 ai_cost。")
    if cost is None or args.rate is None or not complete:
        notes.append("等效 ROI 需要完整的配对工时、综合时薪和同范围 AI 投入。")
    else:
        net = saved * args.rate - cost
        money.update({"等效净收益 (元)": net, "等效 ROI (%)": percent(net, cost)})
        if not cost:
            notes.append("AI 投入为零，ROI 无定义。")
    if "释放人力价值 (元)" in money or args.cash_saved is not None:
        notes.append("人力价值按工时折算，现金节省按已确认的实际支出减少额另计。")
    return time, money
