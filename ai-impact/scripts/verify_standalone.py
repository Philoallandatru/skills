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


if __name__ == "__main__":
    with tempfile.TemporaryDirectory(prefix="ai-impact-") as directory:
        verify(Path(directory))
    print("独立核算复验通过。全部使用模拟输入，未读取个人日志或其他技能。")
