---
name: ai-lines
description: 盘点本机 Qwen Code/OpenCode 会话中的未提交写入，配置 Git 采集，提交并标注 GitHub PR，补审历史和复算实际入库，按仓库归档提交与团队报表。
---

# AI 代码行数归因

## 场景入口

- 本机历史与尚未提交的写入用 `ai-lines inventory --all` 或 `inventory --repo <工作副本>`。查看 JSON 清单中的网页报表、文件明细和证据缺口。
- 同时查看某远端的提交量和 PR 实际入库量，用 `ai-lines report --repo <工作副本> --from <日期> --to <日期> --out-root <固定根目录>`。只统计提交时加 `--commits-only`。
- 各场景的执行顺序、权限和状态处理见[使用手册](references/guide.md)。口径和团队试点见[技术提案](references/proposal.md)。

盘点和归档命令在 stdout 返回 JSON，产物放在 Git 远端命名的项目目录。状态为 `partial` 时也可读取已生成的清单和明细。

## 统一命令

用 `$ai-lines init`、`$ai-lines commit`、`$ai-lines push` 或 `$ai-lines pr` 调用此技能时，执行对应的命令。`commit` 使用用户选定的改动，有已暂存改动时按 Git 的暂存结果提交。`pr` 使用已推送的源分支，已有 PR 时只更新统计区块。用户明确提供标题时可一并更新标题。

```sh
ai-lines init
ai-lines commit --stage src/order.py -m "实现订单金额校验"
ai-lines push
ai-lines pr
```

`init` 默认合并 Qwen Code 的项目设置并配置 Git。`init --agent both` 同时启用 OpenCode。`commit` 接受普通 Git 提交参数，`--stage PATH` 可以放在最前面并重复指定。已有暂存内容时直接运行 `commit -m "…"` 即可。`push` 推送当前分支，首次会设置 upstream。`pr` 需要已登录的 GitHub CLI，沿用当前分支已有 PR 的目标，或使用仓库默认分支，新建时用提交主题生成描述。要指定其他分支，用 `ai-lines pr --publish --base release`。

| 统计时点 | 实际比较范围 | 命令 |
| --- | --- | --- |
| 单个提交 | 第一父提交到该提交 | `git ai-lines show-commit --commit <SHA>` |
| PR 当前版本 | PR 共同祖先到源分支头 | `git ai-lines pr --base <目标引用> --head <源 SHA>` |
| 主干实际入库 | 目标分支本次合入前后的 SHA | `git ai-lines landed --before <合入前 SHA> --after <合入后 SHA>` |
| 团队周期报表 | 日期范围内目标分支的 GitHub 已合入 PR | `ai-lines team-report --from <起始日期> --to <结束日期>` |

## 在开发者的工作副本启用

需要 Python 3.10+ 和 Git。首次安装终端命令时运行 `python -X utf8 -B "<技能目录>/scripts/ai_lines.py" install-command --bin-dir "<PATH 内的目录>"`。Windows 生成 PowerShell 启动器，其他平台生成可执行的 shell 启动器。也可在仓库直接调用 `python -X utf8 -B "<技能目录>/scripts/ai_lines.py" init`，以后使用 `git ai-lines` 这个同等入口。旧的 `install` 命令继续可用。

已有项目可以重新运行 `ai-lines init` 更新本地入口。原有提交回执和会话补审证据会继续读取，已有 PR 的统计标记在更新正文时迁移。

初始化为 Qwen Code 合并 `.qwen/settings.json` 中的 `PostToolUse`，为 OpenCode 安装工作副本内的写入插件，并配置本地 Git 别名 `ai-lines`、`commit-msg` 和 `post-commit`。设置中的 JSONC 注释会保留。检测到已有 Git 钩子时，支持配置式钩子的 Git 会一并运行两种钩子，旧版本按命令输出接入。重启所用工具。Qwen 首次提示项目钩子时按界面批准，用 `/hooks` 核对状态。OpenCode 需在加载项目插件的模式下运行。旧 PR 补审和干净克隆复算可直接调用 Python 脚本。[Qwen Code 钩子](https://qwenlm.github.io/qwen-code-docs/en/users/features/hooks/) · [OpenCode 插件文档](https://opencode.ai/docs/plugins/) · [Git 钩子](https://git-scm.com/docs/git-hook)

## 提交

实时采集支持 Qwen Code 的 `write_file`、`edit` 以及 OpenCode 的 `write`、`edit`。照常暂存和提交，钩子读取 Git 为本次提交提供的索引。

```sh
git add -p
git commit -m "实现订单金额校验"
git log -1 --format="%(trailers:only)"
git ai-lines show-commit --commit HEAD
```

`AI-Added-Lines` 是本次提交已确认的 AI 新增源码行，`Code-Added-Lines` 是符合口径的新增总行数。`AI-Line-Map` 保存相对路径、Git blob 和每种工具的行号范围。`AI-Snapshot` 绑定基线树和结果树。历史 Qwen-only trailer 可继续读取。使用 `git ai-lines commit --amend ...` 修改提交，或用 `git ai-lines commit -C <commit> ...` 复用旧消息，以便选对父提交。跳过 `commit-msg` 的提交可用会话补审。

## 创建或更新 PR

在 GitHub 仓库执行 `ai-lines push` 后，直接用 `ai-lines pr` 创建或更新。它会从远端核实源和目标的 SHA，把有效新增、已确认 AI 行和占比写入 Description。重复运行会更新同一个统计区块。可以加 `--title "标题"` 或在新建时加 `--draft`。[GitHub CLI](https://cli.github.com/manual/gh_pr_create)

在 Bitbucket、GitLab 或只想本地预览时，通过 `--preview` 生成统计区块。指定 `--body-file` 会把区块写入已有的业务说明文件。

```sh
ai-lines pr --preview --base origin/main --body-file pr-body.md
```

原有的 `pr --base <目标引用> --head <源SHA>` 预览用法继续有效。在 CI 或干净克隆保留完整 Git 历史即可复算。PR 新增行从最终差异回查。`pr`、`landed` 和 `show-commit` 都支持 `--json`。

## 合入后复算

从合入事件对应的目标分支更新取得合入前后两个 SHA。普通合并提交的合入前 SHA 通常是该合并提交的第一父提交。快进合入多条提交时，使用 ref 更新事件给出的旧 SHA 和新 SHA。保留原 PR 的目标 SHA 和源 SHA，特别是使用 squash 或 rebase 时。不要用之后已经前移的目标分支头代替事件值。[Bitbucket 事件载荷](https://support.atlassian.com/bitbucket-cloud/docs/event-payloads/) · [GitHub Webhook 载荷](https://docs.github.com/en/webhooks/webhook-events-and-payloads)

```sh
git ai-lines landed --before <实际合入前SHA> --after <实际合入后SHA> \
  --base <原PR目标SHA> --head <原PR源SHA> --body-file pr-body.md
```

合入报告仅以目标分支这次实际新增为准。提供原 PR 源快照时，脚本会沿 Git 识别出的重命名追踪路径，并核对 squash 或 rebase 后仍保留的内容。已改写或无法唯一对应的行保留为来源未确认。使用同一正文文件时，`landed` 更新「实际入库」区块，PR 当前版本区块还可用于追溯过程。团队月报按合入事件去重，分别累加实际新增总行数与已确认 AI 行数后相除。

## GitHub 团队报表

在一个非浅克隆的工作副本，用已登录的 GitHub CLI 运行。日期按北京时间、含首尾两天。默认统计 `origin` 的 GitHub 默认分支，可用 `--remote` 和 `--branch` 指定。自动查找已合入 PR 并获取相关 Git 对象。

```sh
ai-lines team-report --from 2026-12-01 --to 2026-12-10 --history-csv ./history --evidence-file evidence.json --out ./team-report.csv
```

`team-report` 和 `report` 自动读取当前仓库的 `backfill` 证据，也可重复传入 `--evidence-file` 读取成员导出的 JSON。`--history-csv` 支持逐行 CSV 或递归包含 `local-evidence.csv` 的目录。逐行 CSV 至少需有 `integration_sha`、`file`、`line`、`tool`，来自同一仓库目标分支的历史报告。只有汇总数字的 `report.csv` 无法用于去重。命令按实际入库快照、文件和行号合并 Git 回执、补审 JSON 和 CSV，每行计一次。报表包含汇总、每次入库和重叠行数。无法验证的 PR 单列，报表标为 `partial`，命令退出码为 2。该命令的范围是经 GitHub PR 合入的代码。

## 从旧会话补审

在当时使用 Qwen Code/OpenCode 的工作副本运行，优先使用 PR 的历史目标 SHA 和原始源 SHA。补审会读取本机 Qwen 会话目录、OpenCode 数据库或工具支持的会话导出。默认搜索提交前所有可读取的记录。需要缩小范围时，传 `--lookback-days <天数>`，从最早待补审提交向前回看。跨机器时用 `--session-root <会话里的原仓库绝对路径>` 映射路径。[Qwen 会话记录设置](https://qwenlm.github.io/qwen-code-docs/en/users/configuration/settings/) · [OpenCode 会话导出](https://opencode.ai/docs/cli/commands/)

```sh
git ai-lines backfill --base <原PR目标SHA> --head <原PR源SHA>
git ai-lines pr --base <原PR目标SHA> --head <原PR源SHA> --body-file pr-body.md
```

用 `--qwen-home`、`--qwen-transcript`、`--opencode-db` 或 `--opencode-export` 增加会话来源。加上 `--exports-only` 时只读取显式提供的来源。OpenCode 1.x 用 `opencode export <session-id>`，支持分组命令的新版本用 `opencode session export <session-id>`。用 UTF-8 保存原始 JSON。

`backfill` 会按工具记录重放同一文件的连续编辑。一次写入分批提交、夹杂人工编辑或代码块调换顺序时，脚本按 Git 差异确认仍可对应的行。Git 或工具记录能证明重命名时，脚本也查找旧路径。如果审计员另行核实了旧名和新名，可以传 `--rename <旧相对路径> <新相对路径>`。报告会记录该映射，两份文件都存在时按独立文件处理。

默认把补审证据写入本仓库 Git 公共目录。跨工作副本可增加 `backfill --out evidence.json`，再给报表命令传 `--evidence-file evidence.json`。证据绑定原始 Git 快照，保存工具、文件路径、blob、行号范围及显式提供的重命名，旧 commit 本身无需改写。`unmatched_commit_lines` 是这次补审没有确认的新增源码行，`unmatched_write_hunks` 是有候选写入但整块都没有匹配到提交的补丁数，`gaps` 记录会话读取或证据格式的问题。缺少有效写入记录、文本已被改写、重复位置无法消除歧义时，相关行保留为来源未确认。原始会话留在本机。

删除文件再以同名创建时，删除前的会话写入会从该路径的新归因中排除，`stale_write_hunks` 显示排除的补丁数。旧版已补审过的区间可用原会话重跑。报表会按本次核对结果撤销过期写入对应的旧归因行。团队使用导出的证据时，重跑 `backfill --out evidence.json` 重新生成文件。

## 统计口径

- 计 Git 差异里新增的非空源码行。替换计新行，包含源码内注释和测试。忽略纯行尾空白、二进制、文档、依赖、锁文件及常见生成物。文件筛选规则在 [source_scope.py](scripts/source_scope.py)。
- 每次写入按观察到的工具和原文、新文核对。实时记录位于 worktree 的 Git 目录，只存事件标识、相对路径、行指纹和位置。
- 共享指标为「已确认 AI 新增行 ÷ 同一快照的有效新增源码行」。即使同一行有多个工具的证据，也只计一次。人工、其他工具及证据缺失的新增都保留在来源未确认。分母为零时，占比显示为 `—`。
