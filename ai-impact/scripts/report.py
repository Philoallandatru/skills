"""AI 研发效能报表。默认汇总本月截至今日的数据，日期均按北京时间。"""
import argparse
import csv
import io
import json
import re
import sys
from datetime import date, datetime, timedelta
from decimal import Decimal, ROUND_HALF_UP
from html import escape
from pathlib import Path

from local_usage import TOOLS, TZ, git_activity, local_usage
from outcomes import TASK_FIELDS, accepted_tasks, amount, benefits, code_metrics, delivery, quality
import scenarios

VIEWS = {"summary": "管理摘要", "usage": "工具用量", "code": "分支活动与合入贡献", "delivery": "验收产出",
         "time": "工时估算", "roi": "成本收益", "quality": "交付质量", "all": "完整报告", "template": "任务模板",
         "scenarios": "分场景核算", "reuse": "工具运行期复用"}

LAYOUTS = {"tasks": TASK_FIELDS, "scenarios": scenarios.SCENARIO_FIELDS, "reuse": scenarios.REUSE_FIELDS}


def dates(period, today):
    if period == "today":
        return today, today
    if period == "yesterday":
        yesterday = today - timedelta(days=1)
        return yesterday, yesterday
    monday = today - timedelta(days=today.weekday())
    if period == "week":
        return monday, today
    if period == "last-week":
        return monday - timedelta(days=7), monday - timedelta(days=1)
    first = today.replace(day=1)
    if period == "month":
        return first, today
    if period == "last-month":
        last = first - timedelta(days=1)
        return last.replace(day=1), last
    if re.fullmatch(r"[1-9]\d{0,3}d", period):
        return today - timedelta(days=int(period[:-1])-1), today
    raise ValueError("周期可用 today、yesterday、week、last-week、month、last-month 或 7d、30d 等。")


def options():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("view", choices=VIEWS, nargs="?", default="summary", help="选择报表或生成空白任务模板")
    parser.add_argument("--period", help="today / yesterday / week / last-week / month / last-month / Nd")
    parser.add_argument("--from", dest="start", type=date.fromisoformat, help="开始日期 YYYY-MM-DD")
    parser.add_argument("--to", dest="end", type=date.fromisoformat, help="结束日期 YYYY-MM-DD")
    parser.add_argument("--tool", choices=["all", *TOOLS], default="all", help="工具筛选，单选仅计独立归因")
    parser.add_argument("--by", choices=["tool", "day", "model"], default="tool", help="本机用量分组")
    parser.add_argument("--workspace", type=Path, help="本机用量按工作目录及其子目录筛选")
    parser.add_argument("--repo", type=Path, help="直接读取本机 Git 仓库的首父链活动")
    parser.add_argument("--ref", help="本地分支或提交，默认 HEAD")
    parser.add_argument("--project", help="筛选 CSV 中的项目或仓库 ID")
    parser.add_argument("--no-local", action="store_true", help="团队报告跳过本机用量")
    parser.add_argument("--include-mock", action="store_true", help="包含 workflow-mock 测试用量")
    parser.add_argument("--code", type=Path, help="同周期 Git 合入汇总 CSV")
    parser.add_argument("--scenario", type=scenarios.scenario_name, help="筛选或指定主交付场景，如 ppt、文档撰写、jira")
    parser.add_argument("--baseline-tasks", type=Path, help="从期前同项目、场景、难度的纯人工验收表补缺失基准")
    parser.add_argument("--min-samples", type=int, help="历史人工基准最少样本数，默认 5")
    parser.add_argument("--layout", choices=LAYOUTS, help="template 使用的表头，默认 tasks")
    parser.add_argument("--reuse", type=Path, help="工具运行期复用记录 CSV，独立于开发收益")
    inputs = parser.add_mutually_exclusive_group()
    inputs.add_argument("--tasks", type=Path, help="逐项验收记录 CSV")
    inputs.add_argument("--hours", type=amount, nargs=2, metavar=("BASE", "ACTUAL"), help="基准和实际人工总工时")
    inputs.add_argument("--actual-hours", type=amount, help="仅有实际人时，配合 --accepted 核算单位产出")
    parser.add_argument("--accepted", type=int, help="同范围已验收的 AI 任务总数，和 --tasks 二选一")
    parser.add_argument("--rate", type=amount, help="综合时薪，元/小时")
    parser.add_argument("--cost", type=amount, help="匹配范围内 AI 总投入，元")
    parser.add_argument("--cash-saved", type=amount, help="经确认的现金节省额，元，搭配 --cost")
    parser.add_argument("--format", choices=("md", "csv", "json"), help="默认根据文件扩展名推断，终端默认 Markdown")
    parser.add_argument("--out", type=Path, help="新文件路径，默认输出到终端")
    args = parser.parse_args()
    if args.start or args.end:
        if args.period or not (args.start and args.end) or args.start > args.end:
            parser.error("自定义日期须成对、起始不晚于结束，且不能同时指定 --period。")
    else:
        args.start, args.end = dates(args.period or "month", datetime.now(TZ).date())
    if args.cash_saved is not None and args.cost is None and not args.tasks:
        parser.error("--cash-saved 需搭配 --cost 或逐项费用。")
    if args.layout and args.view != "template":
        parser.error("--layout 仅用于 template。")
    if args.min_samples is not None and (not args.baseline_tasks or args.min_samples < 1):
        parser.error("--min-samples 需与 --baseline-tasks 一起使用且为正整数。")
    args.min_samples = args.min_samples or 5
    if args.baseline_tasks and (not args.tasks or args.start == date.min):
        parser.error("--baseline-tasks 需要 --tasks 和有效的期前日期范围。")
    if args.view == "reuse":
        if not args.reuse:
            parser.error("reuse 需要 --reuse 运行记录.csv。")
        if args.cost is not None or args.tasks or args.hours or args.accepted is not None:
            parser.error("reuse 的运行费用填入 running_cost。要同时汇总制作与运行数据，请用 scenarios 或 all。")
    if args.reuse and args.view not in ("reuse", "summary", "scenarios", "all"):
        parser.error("--reuse 可用于 reuse、summary、scenarios 或 all。")
    if args.reuse and (args.tool != "all" or args.scenario):
        parser.error("运行期复用按项目和日期统计，请单独查询按编码工具或交付场景筛选的记录。")
    if args.scenario and (args.view in ("code", "usage", "template") or args.repo or args.ref or args.code):
        parser.error("--scenario 用于验收记录或汇总数字，无法从工具用量或 Git 提交判定。")
    if args.view == "scenarios" and not args.tasks and not (args.scenario and args.accepted is not None):
        parser.error("请提供 --tasks 验收表，或单一场景的 --scenario 名称 --accepted 数量。")
    if args.no_local and args.view == "usage":
        parser.error("usage 需要本机用量，请移除 --no-local。")
    if args.accepted is not None and (args.tasks or args.accepted < 0):
        parser.error("--accepted 应为非负整数，且与 --tasks 二选一。")
    if args.actual_hours is not None and args.accepted is None:
        parser.error("--actual-hours 请配合 --accepted 使用。")
    if args.repo or args.ref or (args.view == "code" and not args.code):
        if args.view not in ("code", "all", "summary"):
            parser.error("--repo 和 --ref 用于 code、all 或 summary。筛选工具用量请用 --workspace。")
        args.repo = (args.repo or args.workspace or Path.cwd()).expanduser().resolve()
        args.ref = args.ref or "HEAD"
        args.workspace = args.workspace or args.repo
    if args.workspace:
        args.workspace = args.workspace.expanduser().absolute()
    ext = args.out.suffix.lower().lstrip(".") if args.out else ""
    if args.view == "template":
        if args.format not in (None, "csv"):
            parser.error("模板仅支持 CSV。")
        args.format = "csv"
    args.format = args.format or ext or "md"
    if args.format not in ("md", "csv", "json") or (ext and args.format != ext):
        parser.error("请使用与格式一致的 .md、.csv 或 .json 文件名。")
    return args


def build(args):
    sections, notes = {}, []
    rows, groups = [], {}
    full = args.view in ("summary", "all")
    local = (full or args.view == "usage") and not args.no_local and not args.scenario
    if local:
        for group, metrics in local_usage(args, notes).items():
            if args.view != "summary" or args.by != "tool" or group == "本机合计":
                sections[f"用量 · {group}"] = metrics
    if args.repo:
        sections["Git 分支活动"] = git_activity(args.repo, args.ref, args.start, args.end, notes)
    if args.code and (full or args.view == "code"):
        sections["合入贡献"] = code_metrics(args, notes)
    elif args.view == "all" and not args.repo:
        notes.append("可用 --repo 直接读取 Git 分支活动。核算已验证 AI 行需同周期的 --code 归因表。")
    if args.reuse:
        sections["工具运行期复用"] = scenarios.reuse_metrics(args, notes)
    combined = full or args.view == "scenarios"
    if combined or args.view in ("time", "delivery", "quality", "roi"):
        tasks = scenarios.select_tasks(accepted_tasks(args, notes), args, notes)
        if args.baseline_tasks and tasks:
            scenarios.apply_history(tasks, args, notes)
        groups = scenarios.group_tasks(tasks, args)
        if combined and (args.view == "scenarios" or args.scenario or
                         any(row["scenario"] != "未分类" for row in tasks)):
            rows = scenarios.breakdown(groups, args, notes)
        if combined or args.view in ("delivery", "quality"):
            if not args.tasks and args.accepted is None:
                notes.append("验收产出与质量待补任务表（--tasks），可用 template 生成表头。")
            elif not args.tasks and args.view in ("all", "quality"):
                notes.append("验收数量来自汇总输入。计算返工率和缺陷率还需要逐项观察记录。")
            if combined or args.view == "delivery":
                sections["验收产出"] = delivery(tasks, args)
                if len(groups) > 1:
                    sections["验收产出"].pop("每项验收人时", None)
                    sections["验收产出"].pop("每百人时验收量 (项)", None)
                    notes.append("跨场景或跨难度仅合计验收记录数、工时和金额。整体降幅按配对工时合计计算。")
                elif "每百人时验收量 (项)" in sections["验收产出"]:
                    notes.append("每百人时验收量按同批已验收任务及其总人时计算。比较时需对齐任务难度和验收标准。")
                elif tasks:
                    notes.append("部分任务缺实际人时，仅汇总验收数量和工时覆盖数。")
            if combined or args.view == "quality":
                sections["交付质量"] = quality(tasks)
        if (combined or args.view in ("time", "roi")) and (tasks or not args.tasks):
            hours, money = benefits(tasks, args, notes, combined or args.view == "roi")
            if len(groups) > 1:
                money.pop("每项验收的 AI 投入 (元)", None)
                money.pop("每项 AI 验收成本 (元)", None)
            sections["工时估算"] = hours
            sections["成本收益"] = money
    if args.view == "summary" or rows:
        sections["验收产出"] = {k: v for k, v in sections["验收产出"].items() if not k.startswith("验收 · ")}
    if args.workspace and not args.project and (args.tasks or args.code):
        notes.append("目录只筛选本机用量，CSV 按全部项目统计。")
    directory = str(args.workspace) if args.workspace else "全部"
    if args.project and not args.workspace:
        local = False
    scope = {"起始日": str(args.start), "结束日": str(args.end), "工具": TOOLS.get(args.tool, "全部"),
             "项目": args.project or "全部", "本机目录": directory if local else "未采集"}
    if args.scenario:
        scope["场景"] = args.scenario
    metrics = {k: v for k, v in sections.items() if v}
    names = {name for name, level in groups if name != "未分类"}
    if args.scenario:
        names.add(args.scenario)
    refs = sources(metrics, names)
    refs.update(scenarios.references(names, args.reuse))
    report = {"报表": VIEWS[args.view], "范围": scope, "指标": metrics,
              "说明": list(dict.fromkeys(notes)), "方法依据": refs}
    if rows:
        report["场景明细"] = rows
    return report


def sources(metrics, names):
    """Select relevant first-party references locally. No published effect enters any formula."""
    refs = {}
    if "用量 · 本机合计" in metrics or "合入贡献" in metrics or "Git 分支活动" in metrics:
        refs["SPACE（2021）· 活动量只反映研发工作的一部分"] = (
            "https://www.microsoft.com/en-us/research/publication/the-space-of-developer-productivity-theres-more-to-it-than-you-think/")
    if "用量 · 本机合计" in metrics:
        refs["微软 CLI 观察研究（2026 预印本）· 使用频率和已合并 PR 分别测量"] = "https://arxiv.org/html/2607.01418v1#S5"
    if "Git 分支活动" in metrics or "合入贡献" in metrics:
        refs["NBER 工作论文 35275 · 提交、发布和使用是不同阶段"] = "https://www.nber.org/papers/w35275"
    if "验收产出" in metrics and not names:
        refs["Cui 等（Management Science，2026）· 比较完成量需有可比的对照"] = "https://doi.org/10.1287/mnsc.2025.00535"
        if "每百人时验收量 (项)" in metrics["验收产出"]:
            refs["美国劳工统计局 · 单位工时产出的定义"] = "https://www.bls.gov/opub/hom/opt/concepts.htm"
    if "交付质量" in metrics and (not names or "代码实现" in names):
        refs["DORA · 同时观察交付和稳定性，本表按任务计数，DORA 按部署计数"] = "https://dora.dev/guides/dora-metrics/"
    if "估算节约 (h)" in metrics.get("工时估算", {}) and (not names or "代码实现" in names):
        refs["Google 随机实验（ICSE SEIP，2025）· 在可比任务上观察人工耗时"] = "https://arxiv.org/abs/2410.12944"
    if "成本收益" in metrics:
        refs["FinOps Foundation · 按业务产出归集成本"] = "https://www.finops.org/framework/capabilities/unit-economics/"
        refs["英国政府效率框架 · 区分可货币化的工时价值与现金节省"] = (
            "https://www.gov.uk/government/publications/the-government-efficiency-framework/the-government-efficiency-framework--2")
    return refs


def rounded(value):
    if isinstance(value, Decimal):
        return float(value.quantize(Decimal("0.01"), rounding=ROUND_HALF_UP))
    return value


def safe_cell(value):
    if isinstance(value, str) and value.lstrip().startswith(("=", "+", "-", "@")):
        return "'" + value
    return value


def md(value):
    return escape(str(value)).replace("|", r"\|").replace("\n", " ").replace("\r", " ")


def scenario_tables(rows):
    identity = ["场景", "难度"]
    tables = [
        ("验收产出", ["单位", "验收数", "AI 参与", "实际总人时", "每单位人时", "每百人时产出"]),
        ("AI 任务工时", ["已配对", "配对基准人时", "配对实际人时", "节约人时", "降幅 (%)"]),
        ("AI 任务成本", ["AI 投入 (元)", "AI 单位综合成本 (元)", "等效净收益 (元)", "等效 ROI (%)"]),
        ("质量与凭证", ["返工已观察", "返工率 (%)", "缺陷已观察", "缺陷率 (%)", "有验收凭证索引", "有基准出处的配对"]),
    ]
    lines = []
    for title, fields in tables:
        if all(row[key] is None for row in rows for key in fields):
            continue
        keys = identity + fields
        lines.extend([f"## {title}", "", "| " + " | ".join(keys) + " |",
                      "| --- | --- |" + " ---: |" * len(fields)])
        for row in rows:
            cells = ["—" if row[key] is None else md(rounded(row[key])) for key in keys]
            lines.append("| " + " | ".join(cells) + " |")
        lines.append("")
    return lines


def render(report, fmt):
    if fmt == "json":
        return json.dumps(report, default=rounded, ensure_ascii=False, indent=2) + "\n"
    scope, sections, notes = report["范围"], report["指标"], report["说明"]
    rows = report.get("场景明细", [])
    if fmt == "csv":
        stream = io.StringIO(newline="")
        writer = csv.writer(stream, lineterminator="\n")
        writer.writerow([*scope, "板块", "指标", "数值"])
        prefix = [safe_cell(v) for v in scope.values()]
        for section, metrics in sections.items():
            for label, value in metrics.items():
                writer.writerow([*prefix, safe_cell(section), safe_cell(label), rounded(value)])
        for row in rows:
            group = f"场景 · {row['场景']} · {row['难度']}（{row['单位']}）"
            for label, value in row.items():
                if label not in ("场景", "难度", "单位"):
                    writer.writerow([*prefix, group, label, rounded(value)])
        for note in notes:
            writer.writerow([*prefix, "说明", safe_cell(note), None])
        for title, url in report["方法依据"].items():
            writer.writerow([*prefix, "方法依据", title, url])
        return stream.getvalue()
    period = f"{scope['起始日']} 至 {scope['结束日']}（北京时间）"
    title = "AI 工作效能" if rows or "工具运行期复用" in sections else "AI 研发效能"
    lines = [f"# {title} · {report['报表']}", "", period, "",
             f"工具 {md(scope['工具'])}　项目 {md(scope['项目'])}　用量目录 {md(scope['本机目录'])}", ""]
    if "场景" in scope:
        lines.extend([f"主交付场景　{md(scope['场景'])}", ""])
    if rows:
        lines.extend(scenario_tables(rows))
        lines.extend(["## 范围合计", ""])
    usage = {k: v for k, v in sections.items() if k.startswith("用量 · ")}
    if usage:
        headings = next(iter(usage.values())).keys()
        lines.extend(["| 用量 | " + " | ".join(headings) + " |", "| --- |" + " ---: |"*len(headings)])
        for key, values in usage.items():
            cells = ["—" if value is None else f"{value:,}" for value in values.values()]
            lines.append(f"| {md(key.removeprefix('用量 · '))} | " + " | ".join(cells) + " |")
    if len(sections) > len(usage):
        if usage:
            lines.append("")
        lines.extend(["| 板块 | 指标 | 数值 |", "| --- | --- | ---: |"])
        for section, metrics in sections.items():
            if section in usage:
                continue
            for label, value in metrics.items():
                number = "—" if value is None else f"{rounded(value):,}"
                lines.append(f"| {md(section)} | {md(label)} | {number} |")
    elif not sections:
        lines.append("所选范围暂无可汇总的指标。")
    if notes:
        lines.extend(["", "## 数据说明", "", *(f"- {md(note)}" for note in notes)])
    if report["方法依据"]:
        lines.extend(["", "## 方法依据", "", "下列资料解释指标选择。计算只使用本次输入和本地记录。", ""])
        lines.extend(f"- [{title}]({url})" for title, url in report["方法依据"].items())
    return "\n".join(lines) + "\n"


def main():
    args = options()
    if args.view == "template":
        text = ",".join(LAYOUTS[args.layout or "tasks"]) + "\n"
    else:
        text = render(build(args), args.format)
    if not args.out:
        sys.stdout.write(text)
        return
    args.out.parent.mkdir(parents=True, exist_ok=True)
    encoding = "utf-8-sig" if args.format == "csv" else "utf-8"
    with args.out.open("x", encoding=encoding, newline="") as output:
        output.write(text)
    print(args.out.resolve())


if __name__ == "__main__":
    try:
        main()
    except FileExistsError as error:
        sys.exit(f"输出已存在，请换用新文件名：{error.filename}")
    except (ValueError, OSError, csv.Error, ArithmeticError) as error:
        sys.exit(f"报表生成失败：{error}")
