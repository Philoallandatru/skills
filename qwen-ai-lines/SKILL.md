---
name: qwen-ai-lines
description: 统计 Qwen Code 和 OpenCode 的已确认 AI 新增源码行，分别记录 Git 提交、PR 当前版本和主干实际合入，也可用本地会话补审缺少记录的旧 PR。
---

# AI 代码行数归因

| 统计时点 | 实际比较范围 | 命令 |
| --- | --- | --- |
| 单个提交 | 第一父提交到该提交 | `git ai-lines show-commit --commit <SHA>` |
| PR 当前版本 | PR 共同祖先到源分支头 | `git ai-lines pr --base <目标引用> --head <源 SHA>` |
| 主干实际入库 | 目标分支本次合入前后的 SHA | `git ai-lines landed --before <合入前 SHA> --after <合入后 SHA>` |

## 在开发者的工作副本启用

在目标仓库运行 `python -X utf8 -B "<技能目录>/scripts/ai_lines.py" install --agent both`。需要 Python 3.10+ 和 Git。只接入一个工具时传 `--agent qwen` 或 `--agent opencode`。默认安装 Qwen。以后更新本技能时可重新运行安装命令更新项目插件。

安装器为 Qwen Code 合并 `.qwen/settings.json` 中的 `PostToolUse`，为 OpenCode 安装工作副本内的写入插件，并配置本地 Git 别名 `ai-lines`、`commit-msg` 和 `post-commit`。已有钩子管理器或带注释的 Qwen 配置时，按安装输出接入片段。重启所用工具。Qwen 用 `/hooks` 核对项目钩子状态，OpenCode 需在加载项目插件的模式下运行。旧 PR 补审和干净克隆复算可直接调用 Python 脚本，无需安装采集钩子。[Qwen Code 钩子](https://qwenlm.github.io/qwen-code-docs/en/users/features/hooks/) · [OpenCode 插件文档](https://opencode.ai/docs/plugins/) · [Git 钩子](https://git-scm.com/docs/githooks)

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

使用 PR 的实际目标分支和待推送的 head，确保本地目标引用已更新。先写好业务说明，在创建 PR 前执行下面的统计命令。已有描述文件会保留统计区块以外的内容。只看预览时省略 `--body-file`。

```sh
git ai-lines pr --base origin/main --head HEAD --body-file pr-body.md
gh pr create --base main --head my-feature --title "实现订单金额校验" --body-file pr-body.md
```

更新已有 PR 时，先取回最新正文，再重新生成区块并提交更新。在 Git Bash 或其他 UTF-8 shell 可运行以下命令。在 Windows PowerShell 5.1 中将输出显式保存为 UTF-8 文件。Bitbucket 或 GitLab 可把同一 Markdown 文件作为 PR 或 MR 正文。把临时正文放在工作树之外可以避免误暂存。

```sh
gh pr view 42 --json body --jq .body > pr-body.md
git ai-lines pr --base origin/main --head HEAD --body-file pr-body.md
gh pr edit 42 --body-file pr-body.md
```

在 CI 或干净克隆，保留完整 Git 历史后可直接运行 `python -X utf8 -B "<技能目录>/scripts/ai_lines.py" pr ...`。PR 新增行从最终差异回查，提交中的中途改写自然退出统计。`pr`、`landed` 和 `show-commit` 都支持 `--json`。

## 合入后复算

从合入事件对应的目标分支更新取得合入前后两个 SHA。普通合并提交的合入前 SHA 通常是该合并提交的第一父提交。快进合入多条提交时，使用 ref 更新事件给出的旧 SHA 和新 SHA。保留原 PR 的目标 SHA 和源 SHA，特别是使用 squash 或 rebase 时。不要用之后已经前移的目标分支头代替事件值。[Bitbucket 事件载荷](https://support.atlassian.com/bitbucket-cloud/docs/event-payloads/) · [GitHub Webhook 载荷](https://docs.github.com/en/webhooks/webhook-events-and-payloads)

```sh
git ai-lines landed --before <实际合入前SHA> --after <实际合入后SHA> \
  --base <原PR目标SHA> --head <原PR源SHA> --body-file pr-body.md
```

合入报告仅以目标分支这次实际新增为准。对 squash/rebase 后的行，脚本在给出原 PR 源快照时匹配仍保留的相对路径和行内容。无法唯一对应的行保留为来源未确认。使用同一正文文件时，`landed` 更新「实际入库」区块，PR 当前版本区块还可用于追溯过程。团队月报按合入事件去重，分别累加实际新增总行数与已确认 AI 行数后相除。

## 从旧会话补审

在当时使用 Qwen Code/OpenCode 的工作副本运行，优先使用 PR 的历史目标 SHA 和原始源 SHA。自动发现会话需要两个工具的 CLI。若原工作副本已迁移，可直接传 Qwen 的原始 JSONL 会话及 OpenCode 的 JSON 导出。跨机器时用 `--session-root <会话里的原仓库绝对路径>` 映射路径。[Qwen 会话记录设置](https://qwenlm.github.io/qwen-code-docs/en/users/configuration/settings/) · [OpenCode 会话导出](https://opencode.ai/docs/cli/commands/)

```sh
git ai-lines backfill --base <原PR目标SHA> --head <原PR源SHA>
git ai-lines pr --base <原PR目标SHA> --head <原PR源SHA> --body-file pr-body.md
```

只处理指定会话时，在 `backfill` 增加 `--exports-only --qwen-transcript <session.jsonl> --opencode-export <session.json>`。OpenCode 1.x 用 `opencode export <session-id>`，支持分组命令的新版本用 `opencode session export <session-id>`。用 UTF-8 保存原始 JSON。

默认把补审证据写入本仓库 Git 公共目录。跨工作副本可增加 `backfill --out evidence.json`，再给 `show-commit`、`pr` 或 `landed` 传 `--evidence-file evidence.json`。该文件绑定原始 Git 快照，仅保存可匹配的工具、文件路径、blob 和行号范围，旧 commit 本身无需改写。若日志只有聊天文字、工具写入失败、日志缺失或截断、由 shell 写入，或改动无法与 Git 内容可靠对应，则相关行留在来源未确认。原始会话留在本机。

## 统计口径

- 计 Git 差异里新增的非空源码行。替换计新行，包含源码内注释和测试。忽略纯行尾空白、二进制、文档、依赖、锁文件及常见生成物。文件筛选规则在 [source_scope.py](scripts/source_scope.py)。
- 每次写入按观察到的工具和原文、新文核对。实时记录位于 worktree 的 Git 目录，只存事件标识、相对路径、行指纹和位置。
- 共享指标为「已确认 AI 新增行 ÷ 同一快照的有效新增源码行」。即使同一行有多个工具的证据，也只计一次。人工、其他工具及证据缺失的新增都保留在来源未确认。分母为零时，占比显示为 `—`。
