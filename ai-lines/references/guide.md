# AI 代码统计使用手册

## 按目的选命令

| 目的 | 入口 | 结果 |
| --- | --- | --- |
| 看本机 AI 做过多少次写入、改过多少文件 | `ai-lines inventory` | 会话写入盘点，包含尚未提交的工作 |
| 开始记录接下来的修改 | `ai-lines init` | 在目标工作副本装采集插件和 Git 钩子 |
| 提交、推送、更新 GitHub PR | `ai-lines commit` → `ai-lines push` → `ai-lines pr` | commit 带逐行证据，PR 描述带预览数字 |
| 核对一个已有提交或者一个 PR | `show-commit`、`pr --preview`、`landed` | 指定 Git 快照的逐阶段数字 |
| 从会话补一个历史 PR | `ai-lines backfill` | 旧提交逐行证据 JSON，可再次用于复算 |
| 收集成员某段时间的历史入库归因 | `ai-code-history-report` | 个人汇总 CSV 和逐行证据 CSV |
| 统计多个已合入 GitHub PR | `ai-lines team-report` | 按日期生成团队 CSV |
| 同一份报表看远端提交和 PR 入库，并归档 | `ai-lines report` | 提交 CSV、入库 CSV、网页报表和 JSON 清单 |
| 接入 Bitbucket 的持续报表 | `ai-code-usage-tracking` | Git Notes 回执、合入快照、日期区间汇总 |
| 把代码贡献与工时、验收、成本一起呈现 | `ai-impact` | 从同周期汇总 CSV 和任务数据生成管理报表 |

## 安装与权限

机器需有 Git、Python 3.10+。访问 GitHub PR 的命令需要已登录的 `gh` 和仓库读取权限。提交、推送、创建 PR 沿用仓库本身的权限和团队流程。

```powershell
python -X utf8 -B "<技能目录>/ai-lines/scripts/ai_lines.py" install-command --bin-dir "<PATH 中的目录>"
```

安装终端命令后可在目标仓库运行 `ai-lines`。也可以用上述 Python 入口直接执行任意子命令。本机会话盘点仅读取相应工具保存的日志，用不到 GitHub 登录。

## 1. 找回本机尚未提交的 AI 工作

全机可见项目盘点和指定仓库盘点分别使用下面两个命令。输出根目录可以设成固定的本地目录，也可以用 `AI_LINES_REPORT_ROOT` 统一配置。

```powershell
ai-lines inventory --all --out-root D:/TeamReports
ai-lines inventory --repo D:/Code/orders --from 2026-12-01 --to 2026-12-07 --out-root D:/TeamReports
```

1. `--all` 枚举当前系统用户和工具配置可访问的 OpenCode 会话与 Qwen Code 日志。只盘点一个工作副本时用 `--repo`，或在该仓库运行命令。
2. OpenCode 优先只读扫描本地数据库，覆盖仍保存在库里的会话。数据库不可用时改用 CLI 枚举和导出。可用 `--opencode-db` 指定其他本地副本。Qwen Code 默认读取 `~/.qwen/projects/*/chats/` 下的 JSONL。自定义 Qwen 数据目录用 `--qwen-home`，换机、WSL、容器、其他用户环境中的会话可在原环境运行，或用 `--qwen-transcript` 和 `--opencode-export` 提供本地导出。只读指定文件时加 `--exports-only`。
3. 报表分项目列出已读会话、有写入的会话、写入次数、涉及和确认新建的文件、源码增删行以及缺少补丁的写入。一份会话重复导出只计一次。同一文件先写 10 行、后来改写 4 行，累计写入量可以超过最终文件行数。
4. 审核时打开各项目的 `report.html` 和 `files.csv`。原始会话留在本机。没有保留受支持会话的代码只能从 Git 确认代码量，AI 来源留在未确认。

## 2. 新代码的采集、提交、推送和评审

1. 在相应工作副本运行 `ai-lines init --agent opencode`、`--agent qwen` 或 `--agent both`，重启工具让配置生效。OpenCode 实时插件以 V1 为已验证版本。Qwen Code 触发成功写入后的钩子。
2. 用 AI 写文件后，按任务选择暂存范围。普通 `git add` 和 `git commit` 也会经过已安装的钩子。下面显式指定仅暂存一个文件。
3. 推送后再打开或更新 PR。合入后由审核人或团队任务复算目标分支。每一步可以单独运行。

```powershell
ai-lines init --agent both
ai-lines commit --stage src/order.py -m "实现订单规则"
ai-lines show-commit --commit HEAD --json
ai-lines push
ai-lines pr
```

在其他 Git 平台可生成 PR 正文区块，例如 `ai-lines pr --preview --base origin/main --body-file pr-body.md`。检查 PR 时，以共同祖先到源分支头的差异为准。检查实际入库时，以目标分支更新前后为准。

## 3. 现有 PR 和旧提交补证据

对单个 PR，在原环境用原目标和源 SHA 补审。然后在有原 Git 对象的任意工作副本复算。一个报告可重复传入多个 `--evidence-file`。

```powershell
ai-lines backfill --base $prBase --head $prHead --out ./evidence.json
ai-lines landed --before $before --after $after --base $prBase --head $prHead --evidence-file ./evidence.json --json
```

批量个人补采时用 [ai-code-history-report](../../ai-code-history-report/SKILL.md)。它输出个人 `report.csv` 和 `local-evidence.csv`。前者可供个人复核。传给团队命令的应是后者，文件中有 `integration_sha`、`file`、`line` 和 `tool`，可定位到实际入库位置。迁移过目录或工具版本时，按[历史补录规则](../../ai-code-history-report/references/reporting.md)传路径映射和显式导出。

## 4. 团队集中复算和固定目录

```powershell
ai-lines team-report --from 2026-12-01 --to 2026-12-07 --history-csv ./history --out ./team.csv
ai-lines report --repo D:/Code/orders --from 2026-12-01 --to 2026-12-07 --out-root D:/TeamReports
```

所有日期按北京时间，包含起止两天。没有历史明细时省略 `--history-csv`，命令直接使用 Git commit 中的记录。目录中的多个 `local-evidence.csv` 可递归发现，或者重复传入文件参数。选定一个仓库和目标分支后，同一入库行的 Git 凭证和历史证据取并集。

- `team-report` 生成一份 CSV，范围是 GitHub 目标分支上的已合入 PR。默认选 `origin` 和 GitHub 默认分支。
- `report` 同时生成远端可见非合并 Git 提交和 GitHub PR 入库的两套数字。各 commit SHA 在提交统计中计一次。目标分支参数用于入库范围，提交量看配置远端可见分支。只统计远端 Git 提交时用 `--commits-only`，该模式可用于其他 Git 平台。
- Bitbucket 的正式入库统计由 [ai-code-usage-tracking](../../ai-code-usage-tracking/references/rollout.md) 处理。开发端记录回执并发布 Notes，统计机拉 Notes、复算合入快照，再按日期汇总。晚到证据用原合入日期重算。
- 需要团队效能报告时，将 `landed.csv` 传给 [ai-impact](../../ai-impact/SKILL.md) 的 `--code`，同时传同范围任务表 `--tasks`。管理场景用 `--no-local`，个人工具用量可单独查。工时、成本和现金节省来自各自的输入。

```text
D:/TeamReports/github.com--owner--repo/
  inventory/all/<运行目录>/
    files.csv
    report.html
    report.json
  outcomes/2026-12-01_to_2026-12-07/<运行目录>/
    commits.csv
    landed.csv
    report.html
    report.json
```

GitHub 仓库通过 Git remote 得到平台、所有者和仓库名。同仓库的工作副本进入同一目录。没有网络远端的 Git 工作副本以 Git 公共目录标识区分，普通目录用项目标识归档。每次运行保留独立输出，Agent 读取 stdout 的 JSON 清单即可取得绝对路径。固定根优先级为 `--out-root`、`AI_LINES_REPORT_ROOT`、`~/.ai-lines/reports`。

## 5. 机器可读结果和失败恢复

| 状态 | Agent 动作 |
| --- | --- |
| 退出码 0 | 读取 `report.json` 或指定 CSV ，呈现统计范围和结果 |
| 退出码 2，清单或报表为 `partial` | 保留已生成文件，列出缺口或待复核的 PR，有证据的范围可以继续使用 |
| 其他非零退出码 | 从错误信息定位权限、浅克隆、参数或文件问题，修复后重跑 |

术语统一为「会话写入」「提交新增」「PR 当前新增」「实际入库新增」。有效新增规则以[各统计口径](../SKILL.md#统计口径)为准。未确认行由有效新增减去已确认 AI 行得到。AI 改动量可支持采纳分析，研发提效需结合交付时间、返工和质量。
