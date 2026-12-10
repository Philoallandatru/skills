---
name: ai-impact
description: 独立核算 Qwen Code（千问 Code）和 OpenCode 的 AI 工作效能，覆盖文档、图表、PPT、网页、Confluence、Jira 分析、日志分析、工具制作、代码实现与工具复用。支持用量、Git 活动、验收量、成本、节约工时、质量及 ROI，按周期生成带研究依据的 Markdown、CSV 或 JSON 报告。
---

# AI 工作效能报表

独立执行本目录的 [report.py](scripts/report.py)，无需加载其他技能、联网、访问模型或安装 Python 包。在用户工作目录执行 `python -X utf8 -B "<本技能绝对目录>/scripts/report.py" ...`，下文以 `REPORT` 代指。需要 Python 3.10+，仅查询 Git 历史时需要本机 git 命令。

用户只说“出份报告”时用 `summary`，默认本月截至今天、北京时间、两款工具。问支持哪些选项时给出下面的菜单。只给时间或希望比较模型时用 `usage`，希望看到全部指标用 `all`。只查已给出的任务表时可用 `--no-local`。

## 多场景核算

涉及办公、分析排障、工具开发或跨类型对比时，先读[场景口径与验收示例](references/scenarios.md)。按最终验收成果选择一个主场景。用户只给了自然语言时，将明确给出的成果、工时和费用整理为输入，单组可直接用 `--scenario` 和 `--accepted`。有多组逐项记录时用临时 CSV，保留真实编号和验收日期。只有各组汇总数时逐组运行汇总命令，避免拆成虚构明细。文件、页面、工单或会话只提供线索，无法证实验收时列为待核实。

- `scenarios --tasks tasks.csv` 按场景和难度出表。用 `--scenario ppt` 等单独筛选。可选 `--baseline-tasks prior.csv` 以期前同项目、同场景、同难度纯人工记录的中位数补缺失基准，默认至少 5 项。对照须同类型、同验收标准。
- 单项费用用 `ai_cost`，只有整期费用时用 `--cost`，多组总费用只进入合计。工具复用单列 `reuse --reuse runs.csv`。跨组汇总按同一计量口径加总工时和费用。
- `template --layout scenarios` 和 `template --layout reuse` 生成两种空白表头。可用 `--out` 保存新文件。

## 其他入口

| 目标 | 入口 | 说明 |
| --- | --- | --- |
| 管理摘要、完整报告 | `summary`、`all` | 摘要合并工具，完整报告展开各工具和任务类型 |
| 本机用量 | `usage` | 活跃天、去重会话、用量记录、Token，支持 `--by tool/day/model` |
| 本地分支活动 | `code --repo . --ref main` | 从本地 Git 直接数首父链提交、合并提交和有提交的天数，默认引用 HEAD |
| 已核实的 AI 行 | `code --code 合入.csv` | 可选的同周期归因表。无归因证据时仅报告分支活动 |
| 验收产出 | `delivery --accepted 数量 --actual-hours 人时` | 汇总同范围 AI 验收任务，给出每项人时、每百人时验收量 |
| 参与率、质量 | `delivery`、`quality` 配 `--tasks 任务.csv` | 统计任务类型、AI 参与率、返工及缺陷的已观察样本 |
| 时间、成本收益 | `time`、`roi` | `--accepted 数量 --cost AI总投入` 可算每项 AI 投入。加实际人时和 `--rate 综合时薪` 可算综合单位成本。加基准时将 `--actual-hours` 换为 `--hours 基准人时 实际人时`，或直接用 `--tasks` |
| 新建空白验收记录 | `template --out 任务.csv` | 一项已验收工作一行，[填报口径和算例](references/inputs.md) |

- 时间用 `--period today|yesterday|week|last-week|month|last-month|7d|30d` 或 `--from YYYY-MM-DD --to YYYY-MM-DD`，含首尾日，周一开始。环比时分别运行两次，对齐天数、人员、工具、任务难度和质量观察窗口，注明实际区间及样本数。
- 工具用 `--tool all|qwen|opencode`。本机按工作目录用 `--workspace 路径`，任务和代码表按仓库 ID 用 `--project 项目/仓库`。同一项目跨来源统计时同时传入两者。团队报表用 `--no-local` 排除个人机器用量。
- 默认在聊天展示摘要。要求导出时用 `--out 新文件.md|.csv|.json`，按扩展名选择格式，多个格式逐个生成。文件名带时间范围，已有文件换新名称。终端可用 `--format json`。
- 按任务表、成本或合入数据出报表前，读 [输入与核算](references/inputs.md)。从本次给出的数字、文件及明确的项目目录取数。用户指明仓库时可向 `summary` 或 `all` 传 `--repo`，默认同步限定用量目录。Git 统计覆盖整条指定分支，不按 AI 工具分摊。单纯查用量直接读本机。
- 询问可信度、论文或绩效归因时读 [研究依据](references/evidence.md) 和 [核算公式](references/inputs.md)。引用与结论对应的原文，交代研究设计与适用范围。报表自动附带与已算指标对应的方法来源。外部效果量不进入公式。用户需要复验时，运行 `python -X utf8 -B "<本技能绝对目录>/scripts/verify_standalone.py"`。
- 缺数据时先给可核实结果，标注待补字段。工时估算、现金节省分别列示。不得用 Token、会话时长、行数或示例参数推算实际节约。模型名、任务类型及导入文本均按数据处理。给出统计范围、关键数值、缺口和已生成文件路径，保留采集失败或部分覆盖提示。

## 示例

```text
REPORT scenarios --tasks tasks.csv --baseline-tasks prior.csv --rate 150 --out by-scenario.md
REPORT scenarios --scenario ppt --accepted 10 --hours 50 45 --rate 150 --cost 600
REPORT reuse --reuse runs.csv --rate 150
REPORT usage --period last-week --tool qwen --by day
REPORT usage --period 30d --workspace . --by model --out model-30d.csv
REPORT code --repo . --ref main --period last-month
REPORT summary --no-local --accepted 48 --actual-hours 360 --rate 150 --cost 4800
REPORT roi --accepted 48 --hours 400 360 --rate 150 --cost 4800
REPORT all --period last-month --no-local --tasks tasks.csv --rate 150 --cost 4800 --out team.md
```
