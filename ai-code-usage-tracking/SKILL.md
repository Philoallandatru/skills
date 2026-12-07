---
name: ai-code-usage-tracking
description: 记录 OpenCode 和 Qwen Code 的 Git commit 归因，核对 Bitbucket PR 与目标分支实际合入行，通过同一份合入明细生成日、周、月和季度统计。
---

# AI 代码提交统计

配套的 `ai-code-history-report` 提供会话解析和源码 diff 口径。把两份技能放在同一个技能根目录。运行 [track_usage.py](scripts/track_usage.py) 使用 Python 3.10+ 和 Git。命令中的 `TRACK` 代表 `python` 加此脚本的绝对路径，`--repo` 放在子命令前。

## 采集和复核

1. **启用采集**。在用户指定的工作副本执行 `TRACK --repo <工作副本> install --repo-id <项目/仓库> --employee <员工编号>`，使用团队统一的源码过滤规则和本人的 Git 邮箱。安装结果如果提示已有钩子或 `core.hooksPath`，按 [接入说明](references/rollout.md) 接入现有钩子。首次启用后用一次正常提交验证回执。
2. **提交后**。`post-commit` 会登记当前 commit SHA，并异步核对本机成功写入记录。`post-rewrite` 会登记改写后的 SHA。用 `TRACK record --pending` 补处理待采集记录，或 `TRACK record --commit <SHA>` 复算指定提交。有导出文件时可传入 `--opencode-export` 或 `--qwen-transcript`。回执在该仓库的 Git 公共目录 `ai-code-usage/commits/`，关联实际保留的行号和工具来源。
3. **提交或更新 PR**。处理待采集记录，用 `TRACK pr --repo-id <项目/仓库> --branch refs/heads/main --base origin/main --head HEAD --out <文件.json>` 核对 PR 当前快照。已有 PR ID 可传 `--pr`。团队使用 Git Notes 汇集回执时，先用 `TRACK publish` 生成 Notes，再在已授权的推送或 PR 工作流中用 `TRACK publish --push` 同步归因。PR 本身沿用团队现有的提交方式。
4. **合入和汇总**。按 [Bitbucket 和报表](references/rollout.md#bitbucket-和报表) 配置事件入口，生成目标分支合入快照。用 `TRACK monthly --from <起始日期> --to <结束日期>` 汇总任意闭区间内的 `landed` 快照，日、周、月和季度共用该命令。

需要写入某个真实仓库、推送 Notes 或发 PR 时，沿用该次请求对相应操作的授权。对照 `eligible_added_lines = verified_ai_added_lines + unknown_source_added_lines` 验收结果。
