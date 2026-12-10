"""Standalone accounting by accepted outcome, with a separate ledger for recurring use."""
from collections import defaultdict
from copy import copy
from datetime import date, timedelta
from decimal import Decimal
from statistics import median

from outcomes import TASK_FIELDS, accepted_tasks, amount, benefits, delivery, quality, read_rows

SCENARIO_FIELDS = TASK_FIELDS + ("scenario", "complexity", "ai_cost", "evidence", "baseline_source")
REUSE_FIELDS = ("date", "project", "tool_id", "successful_runs", "manual_minutes",
                "assisted_minutes", "maintenance_hours", "running_cost")
# An outcome is counted once even when it passes through multiple tools.
SCENARIOS = {
    "文档撰写": ("份", "doc", "document", "writing", "文档", "报告", "技术文档"),
    "图表制作": ("张", "chart", "diagram", "图表", "绘图", "架构图"),
    "PPT 制作": ("套", "ppt", "pptx", "slides", "演示稿", "演示文稿", "幻灯片"),
    "页面创建": ("页", "web", "page", "webpage", "页面", "页面制作", "网页", "网页创建", "前端页面"),
    "Confluence": ("知识页", "confluence页面", "confluence文档", "知识库"),
    "Jira 分析": ("分析结论", "jira", "jira工单分析", "jiraanalysis", "工单分析"),
    "Log 分析": ("排障结论", "log", "logs", "日志分析", "loganalysis", "排障"),
    "工具制作": ("工具", "tool", "automation", "工具", "工具开发", "脚本制作", "自动化工具"),
    "代码实现": ("变更", "code", "feature", "开发", "代码", "编码", "需求开发", "功能实现", "bug修复", "缺陷修复"),
}


def normalized(text):
    return "".join(text.split()).casefold()


ALIASES = {normalized(alias): name for name, (_, *aliases) in SCENARIOS.items() for alias in (name, *aliases)}


def scenario_name(text):
    return ALIASES.get(normalized(text), text.strip() or "未分类")


def select_tasks(tasks, args, notes):
    selected = []
    for row in tasks:
        name = scenario_name(row.get("scenario") or row["kind"])
        if args.scenario and name != args.scenario:
            continue
        row["scenario"] = name
        row["complexity"] = row.get("complexity") or "未分级"
        selected.append(row)
    if tasks and not selected:
        notes.append("没有匹配所选场景的验收记录。")
    return selected


def group_tasks(tasks, args):
    groups = defaultdict(list)
    for row in tasks:
        groups[row["scenario"], row["complexity"]].append(row)
    if not args.tasks and args.accepted is not None and args.scenario:
        groups[args.scenario, "汇总"] = []
    return groups


def apply_history(tasks, args, notes):
    """Use earlier manual work only. Preserve explicit baselines and negative savings."""
    history = copy(args)
    history.tasks = args.baseline_tasks
    history.start, history.end = date.min, args.start - timedelta(days=1)
    history.tool = "all"
    prior = select_tasks(accepted_tasks(history, []), history, [])
    current = {(row["project"], row["task_id"]) for row in tasks}
    samples = defaultdict(list)
    for row in prior:
        if row["tool"] != "none" or row["actual_hours"] is None:
            continue
        if (row["project"], row["task_id"]) not in current:
            key = (row["project"], row["scenario"], row["complexity"])
            samples[key].append(row["actual_hours"])

    used = {}
    missing = 0
    for row in tasks:
        if row["tool"] == "none" or row["baseline_hours"] is not None or row["actual_hours"] is None:
            continue
        key = (row["project"], row["scenario"], row["complexity"])
        values = samples[key]
        if row["complexity"] == "未分级" or row["scenario"] == "未分类" or len(values) < args.min_samples:
            missing += 1
            continue
        if key not in used:
            used[key] = median(values)
        row["baseline_hours"] = used[key]
        row["baseline_source"] = "历史纯人工中位数"
    for key, value in sorted(used.items()):
        notes.append(f"{' / '.join(key)} 采用期前纯人工样本 {len(samples[key])} 项，中位数 {value} 人时。")
    if missing:
        notes.append(f"{missing} 项缺少明确场景、难度或不足 {args.min_samples} 条同组人工记录，基准留空。")


def breakdown(groups, args, notes):
    if not groups:
        return []
    options = copy(args)
    options.cash_saved = None
    if len(groups) > 1 and args.cost is not None:
        options.cost = None
        notes.append("总账单只计入合计。各组单位成本和收益需要逐项 ai_cost。")
    rows = []
    for (name, level), tasks in sorted(groups.items()):
        output = delivery(tasks, options)
        hours, money = benefits(tasks, options, [], True)
        checks = quality(tasks)
        ai = output["AI 参与任务"]
        pairs = hours.get("工时配对任务数")
        if not tasks and options.hours:
            pairs = ai
        rows.append({
            "场景": name, "难度": level, "单位": SCENARIOS.get(name, ("项",))[0],
            "验收数": output.get("已验收任务", ai), "AI 参与": ai,
            "实际总人时": output.get("验收任务实际总人时"),
            "每单位人时": output.get("每项验收人时"),
            "每百人时产出": output.get("每百人时验收量 (项)"),
            "已配对": pairs, "配对基准人时": hours.get("基准人工工时 (h)"),
            "配对实际人时": hours.get("实际人工工时 (h)"),
            "节约人时": hours.get("估算节约 (h)"), "降幅 (%)": hours.get("工时降幅 (%)"),
            "AI 投入 (元)": money.get("AI 投入 (元)"),
            "AI 单位综合成本 (元)": money.get("每项 AI 验收成本 (元)"),
            "等效净收益 (元)": money.get("等效净收益 (元)"), "等效 ROI (%)": money.get("等效 ROI (%)"),
            "返工已观察": checks.get("返工已观察任务"), "返工率 (%)": checks.get("返工任务率 (%)"),
            "缺陷已观察": checks.get("缺陷已观察任务"), "缺陷率 (%)": checks.get("缺陷任务率 (%)"),
            "有验收凭证索引": sum(bool(row.get("evidence")) for row in tasks) if tasks else None,
            "有基准出处的配对": sum(
                row["tool"] != "none" and row["actual_hours"] is not None
                and row["baseline_hours"] is not None and bool(row.get("baseline_source"))
                for row in tasks
            ) if tasks else None,
        })
    if args.tasks:
        notes.append("按主交付物和难度分组。产出与质量涵盖组内全部验收记录，工时差、投入和收益只看 AI 参与项。")
        notes.append("工时差只覆盖已配对样本。凭证计数代表填有索引，内容需由验收人复核。")
        if args.tool == "all" and all(row["AI 参与"] == row["验收数"] for row in rows):
            notes.append("所选记录全部为 AI 参与项，参与率仅代表这批样本。")
    return rows


def reuse_metrics(args, notes):
    seen = set()
    runs = 0
    displaced_minutes = Decimal(0)
    maintenance = Decimal(0)
    expenses = []
    for number, row in enumerate(read_rows(args.reuse, REUSE_FIELDS), 2):
        day = date.fromisoformat(row["date"])
        if not args.start <= day <= args.end or (args.project and row["project"] != args.project):
            continue
        key = (day, row["project"], row["tool_id"])
        if not all(key) or key in seen:
            raise ValueError(f"复用表第 {number} 行缺少项目或工具编号，或同一工具当天重复填报。")
        seen.add(key)
        count = int(row["successful_runs"])
        if count < 0:
            raise ValueError(f"复用表第 {number} 行成功次数应为非负整数。")
        runs += count
        displaced_minutes += count * (amount(row["manual_minutes"]) - amount(row["assisted_minutes"]))
        maintenance += amount(row["maintenance_hours"])
        if row["running_cost"]:
            expenses.append(amount(row["running_cost"]))
    if not seen:
        notes.append("复用表中没有匹配的工具运行记录。")
        return {}
    saved = displaced_minutes / 60 - maintenance
    result = {"成功替代人工次数": runs, "运行前后人时差": displaced_minutes / 60,
              "维护及异常处理人时": maintenance, "运行净节约人时": saved}
    if len(expenses) == len(seen):
        result["运行费用 (元)"] = sum(expenses)
        if args.rate is not None:
            result["运行等效净收益 (元)"] = saved * args.rate - sum(expenses)
    else:
        notes.append("复用记录缺运行费用，仅核算运行人时。")
    notes.append("复用只看工具运行期，单列于开发交付。若运行节时已计入下游任务，请勿累加。")
    return result


def references(names, reuse):
    refs = {}
    if names:
        refs["哈佛商学院与 BCG · 任务类型影响 AI 的效果，按场景比较质量和耗时"] = (
            "https://aiinstitute.hbs.edu/navigating-the-jagged-technological-frontier/")
        refs["美国劳工统计局 · 产出与劳动工时的口径"] = "https://www.bls.gov/opub/hom/opt/concepts.htm"
    specific = {
        "文档撰写": ("Science 写作实验 · 同时考察用时和质量", "https://pubmed.ncbi.nlm.nih.gov/37440646/"),
        "图表制作": ("英国政府分析职能部门 · 图表核查清单", "https://analysisfunction.civilservice.gov.uk/policy-store/charts-a-checklist/"),
        "PPT 制作": ("Microsoft · 演示稿阅读顺序与可访问性", "https://support.microsoft.com/en-us/accessibility/powerpoint/make-your-powerpoint-presentations-accessible-to-people-with-disabilities"),
        "页面创建": ("W3C WAI · 页面可访问性初查", "https://www.w3.org/WAI/test-evaluate/preliminary/"),
        "Confluence": ("Atlassian · 页面发布与更新记录", "https://support.atlassian.com/confluence-cloud/docs/view-a-page/"),
        "Jira 分析": ("Atlassian · 工单历史、评论与工作记录", "https://support.atlassian.com/jira-software-cloud/docs/what-are-the-different-types-of-activity-on-an-issue/"),
        "Log 分析": ("Google SRE · 故障复盘与根因证据", "https://sre.google/sre-book/postmortem-culture/"),
        "代码实现": ("Management Science · 研发交付的对照实验", "https://doi.org/10.1287/mnsc.2025.00535"),
    }
    for name in sorted(names):
        if name in specific:
            title, link = specific[name]
            refs[title] = link
    if "工具制作" in names or reuse:
        refs["Google SRE · 评估自动化投入和重复劳动"] = "https://sre.google/workbook/eliminating-toil/"
    return refs
