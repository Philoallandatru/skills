# AI 代码行数统计技能

这套技能支持 Qwen Code 和 OpenCode。提交记录本次新增行，PR 标注最终保留的代码，团队报表按实际合入目标分支的记录汇总。已确认 AI 行来自成功写入的工具证据和 Git diff，证据不足的新增行保留为来源未确认。

| 使用场景 | 技能 |
| --- | --- |
| 开发者启用采集，让 commit 和 PR 带行数，或补审单个旧 PR | [qwen-ai-lines](qwen-ai-lines/SKILL.md) |
| 在 Bitbucket 接入合入事件，按仓库和贡献者生成日报、周报、月报或季报 | [ai-code-usage-tracking](ai-code-usage-tracking/SKILL.md) |
| 在开发者本机从已有会话补采某段时间的个人入库数据 | [ai-code-history-report](ai-code-history-report/SKILL.md) |

## 开发者快速开始

需要 Git 和 Python 3.10+。克隆本仓库后，在待采集的目标 Git 工作副本中通过技能目录的绝对路径运行安装脚本。

```sh
python -X utf8 -B "<技能目录>/qwen-ai-lines/scripts/ai_lines.py" install --agent both
git ai-lines show-commit --commit HEAD
git ai-lines pr --base origin/main --head HEAD --body-file pr-body.md
```

安装后重启 Qwen Code 或 OpenCode。PR 目标分支、源提交和正文文件按实际情况替换。旧 PR 可通过 `git ai-lines backfill` 补审会话，合入后可通过 `git ai-lines landed` 复算目标分支实际变化。若作为可发现的 agent 技能安装，按所用客户端的技能目录复制对应文件夹。Bitbucket 团队统计技能依赖相邻的 `ai-code-history-report` 目录。

## 团队周期报表

采集时为每次目标分支更新保存一条实际合入快照。按北京时间的合入日期归期，日报、周报、月报和季报共用同一个日期范围命令。晚到的会话证据回填原合入记录。请从 [Bitbucket 接入与多周期报表](ai-code-usage-tracking/references/rollout.md#bitbucket-和报表) 开始。

团队脚本读取 `ai-code-usage-tracking` 生成的合入快照。`qwen-ai-lines landed --json` 是另一种快照格式，更适合单个 PR 核对或自建汇总。以一个明确的口径生成周期报表，避免同一次合入计入两次。

[行业实践与设计背景](docs/ai-code-lines-industry-research.md)

## 复核式代码审查技能

`review-verify` 面向本地千问 Code 会话，提供并行发现与独立源码复核的代码/PR 审查工作流及配套基准评测套件。

| 内容 | 路径 |
| --- | --- |
| 技能入口（`/review-verify`） | [review-verify/SKILL.md](review-verify/.qwen/skills/review-verify/SKILL.md) |
| 使用说明与题集介绍 | [review-verify/README.md](review-verify/README.md) |
| 方案研究记录 | [review-verify/RESEARCH.md](review-verify/RESEARCH.md) |
| 实测结果记录 | [review-verify/RESULTS.md](review-verify/RESULTS.md) |
