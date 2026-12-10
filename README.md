# AI 代码行数统计技能

这套技能支持 Qwen Code 和 OpenCode。提交记录本次新增行，PR 标注最终保留的代码，团队报表按实际合入目标分支的记录汇总。已确认 AI 行来自成功写入的工具证据和 Git diff，证据不足的新增行保留为来源未确认。

[使用手册](ai-lines/references/guide.md) · [图文提案与命令表（Markdown）](docs/ai-code-attribution-proposal.md) · [网页版（下载后打开）](docs/ai-code-attribution-proposal.html) · [技术提案](ai-lines/references/proposal.md)

| 使用场景 | 技能 |
| --- | --- |
| 盘点本机会话，让 commit 和 PR 带行数，补审旧 PR，或按仓库归档报表 | [ai-lines](ai-lines/SKILL.md) |
| 在 Bitbucket 接入合入事件，按仓库和贡献者生成日报、周报、月报或季报 | [ai-code-usage-tracking](ai-code-usage-tracking/SKILL.md) |
| 在开发者本机从已有会话补采某段时间的个人入库数据 | [ai-code-history-report](ai-code-history-report/SKILL.md) |
| 将合入数字与任务验收、使用量、工时和投入放进效能报表 | [ai-impact](ai-impact/SKILL.md) |

## 开发者快速开始

需要 Git 和 Python 3.10+。在目标 Git 工作副本初始化后，用同一个入口提交、推送和创建 GitHub PR。

```sh
python -X utf8 -B "<技能目录>/ai-lines/scripts/ai_lines.py" init --agent both
git ai-lines commit --stage src/order.py -m "实现订单金额校验"
git ai-lines push
git ai-lines pr
```

初始化后重启 Qwen Code 或 OpenCode。GitHub PR 需要已登录的 `gh`，已有 PR 会更新 Description 中的统计区块。安装独立终端命令后，也可直接运行 `ai-lines init/commit/push/pr`。旧 PR 用 `backfill` 补审，合入后用 `landed` 复算。Bitbucket 团队统计技能依赖相邻的 `ai-code-history-report` 目录。[安装独立命令与完整参数](ai-lines/SKILL.md)

## 团队周期报表

GitHub 仓库可直接按北京时间的日期范围汇总。命令自动查找已合入 PR，并把 commit 凭证和历史逐行 CSV 映射到主干入库行后去重。

```sh
ai-lines team-report --from 2026-12-01 --to 2026-12-10 --history-csv ./history --out ./team-report.csv
```

Bitbucket 仓库可用 `ai-code-usage-tracking` 在每次目标分支更新后生成入库快照，共用日期范围命令生成各周期报表。晚到的会话证据回填原合入记录。 [GitHub 报表参数](ai-lines/SKILL.md#github-团队报表) · [Bitbucket 接入与多周期报表](ai-code-usage-tracking/references/rollout.md#bitbucket-和报表)

[行业实践与设计背景](docs/ai-code-lines-industry-research.md)

## 复核式代码审查技能

`review-verify` 面向本地千问 Code 会话，提供并行发现与独立源码复核的代码/PR 审查工作流及配套基准评测套件。

| 内容 | 路径 |
| --- | --- |
| 技能入口（`/review-verify`） | [review-verify/SKILL.md](review-verify/.qwen/skills/review-verify/SKILL.md) |
| 使用说明与题集介绍 | [review-verify/README.md](review-verify/README.md) |
| 方案研究记录 | [review-verify/RESEARCH.md](review-verify/RESEARCH.md) |
| 实测结果记录 | [review-verify/RESULTS.md](review-verify/RESULTS.md) |
