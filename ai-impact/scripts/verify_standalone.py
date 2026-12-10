"""Replay documented examples from a temporary copy with only the Python standard library."""
import csv
import json
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path


def run(root, *args):
    command = [
        sys.executable, "-E", "-S", "-s", "-B", "-X", "utf8", "ai-impact/scripts/report.py",
        "all", "--from", "2026-11-01", "--to", "2026-11-30", "--no-local", "--format", "json", *args,
    ]
    data = json.loads(subprocess.check_output(command, cwd=root, encoding="utf-8"))
    if not data["方法依据"]:
        raise RuntimeError("报表缺少方法依据")
    return data["指标"]


def check(actual, expected):
    if actual != expected:
        raise RuntimeError(f"复核失败，核算值 {actual!r}，预期值 {expected!r}")


def verify_scenarios(root):
    form = "accepted_date,project,task_id,scenario,complexity,tool,baseline_hours,actual_hours,ai_cost\n"
    (root / "mixed.csv").write_text(
        form + "2026-11-01,P,A,ppt,标准,both,,8,60\n"
               "2026-11-02,P,B,日志分析,复杂,qwen,2,3,40\n"
               "2026-11-03,P,C,文档撰写,标准,none,,4,\n", encoding="utf-8")
    prior = [f"2026-10-01,P,T{i},PPT 制作,标准,none,,{hours},\n"
             for i, hours in enumerate((8, 9, 10, 11, 25))]
    prior.extend(["2026-10-01,P,D,ppt,复杂,none,,1,\n",
                  "2026-10-01,X,E,ppt,标准,none,,1,\n",
                  "2026-11-05,P,F,ppt,标准,none,,1,\n",
                  "2026-10-01,P,G,ppt,标准,qwen,,1,\n"])
    (root / "prior.csv").write_text(form + "".join(prior), encoding="utf-8")
    (root / "runs.csv").write_text(
        "date,project,tool_id,successful_runs,manual_minutes,assisted_minutes,maintenance_hours,running_cost\n"
        "2026-11-14,P,tool1,120,6,2,2,100\n", encoding="utf-8")
    opts = ("--tasks", "mixed.csv", "--baseline-tasks", "prior.csv", "--rate", "150")
    results = run(root, *opts, "--reuse", "runs.csv")
    check(results["工时估算"]["基准人工工时 (h)"], 12)
    check(results["工时估算"]["工时降幅 (%)"], 8.33)
    check(results["成本收益"]["等效净收益 (元)"], 50)
    check(results["工具运行期复用"]["运行净节约人时"], 6)
    check(results["工具运行期复用"]["运行等效净收益 (元)"], 800)
    check("每百人时验收量 (项)" in results["验收产出"], False)
    check(run(root, *opts, "--scenario", "log")["工时估算"]["估算节约 (h)"], -1)
    short = run(root, *opts, "--min-samples", "6")
    check(short["工时估算"]["工时配对任务数"], 1)
    check("等效 ROI (%)" in short["成本收益"], False)
    print("通过 · 同类历史中位数、负节约、跨组加权、工具复用单列、样本不足时暂停整体收益。")


def verify(root):
    skill = Path(__file__).resolve().parents[1]
    shutil.copytree(skill, root / "ai-impact", ignore=shutil.ignore_patterns("__pycache__", ".git"))
    choices = ("--accepted", "48", "--rate", "150", "--cost", "4800")
    observed = run(root, *choices, "--actual-hours", "360")
    check(observed["验收产出"]["每百人时验收量 (项)"], 13.33)
    check(observed["验收产出"]["每项验收人时"], 7.5)
    check(observed["成本收益"]["每项验收的 AI 投入 (元)"], 100)
    check(observed["成本收益"]["每项 AI 验收成本 (元)"], 1225)
    check("等效 ROI (%)" in observed["成本收益"], False)
    check("估算节约 (h)" in observed["工时估算"], False)
    print("通过 · 无基准时可算单位产出与成本，节约工时和 ROI 留空。")

    paired = run(root, *choices, "--hours", "400", "360")
    check(paired["工时估算"]["估算节约 (h)"], 40)
    check(paired["工时估算"]["工时降幅 (%)"], 10)
    check(paired["成本收益"]["等效净收益 (元)"], 1200)
    check(paired["成本收益"]["等效 ROI (%)"], 25)
    check("现金净节省 (元)" in paired["成本收益"], False)
    print("通过 · 配对基准下工时与等效 ROI 正确，未虚构现金收益。")

    with (root / "tasks.csv").open("w", encoding="utf-8", newline="") as file:
        writer = csv.writer(file)
        writer.writerow(["accepted_date", "project", "task_id", "tool", "actual_hours", "defect", "reworked"])
        for index in range(60):
            tool = ("qwen", "opencode", "both")[index % 3] if index < 48 else "none"
            defect = int(index < 2) if index < 50 else ""
            writer.writerow(["2026-11-16", "demo", index, tool, 7.5, defect, int(index < 6)])
    tasks = run(root, "--tasks", "tasks.csv", "--rate", "150", "--cost", "4800")
    check(tasks["验收产出"]["AI 参与率 (%)"], 80)
    check(tasks["成本收益"]["每项 AI 验收成本 (元)"], 1225)
    check(tasks["交付质量"]["缺陷已观察任务"], 50)
    check(tasks["交付质量"]["缺陷任务率 (%)"], 4)
    check(tasks["交付质量"]["返工任务率 (%)"], 10)
    print("通过 · 60 项合成记录，按任务去重计入多工具使用，缺陷率以 50 项有观察记录的任务为分母。")
    verify_scenarios(root)


if __name__ == "__main__":
    with tempfile.TemporaryDirectory(prefix="ai-impact-") as directory:
        verify(Path(directory))
    print("独立核算复验通过。全部使用模拟输入，未读取个人日志或其他技能。")
