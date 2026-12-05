---
name: qwen-ai-lines
description: 在使用 Qwen Code 的 Git 仓库启用逐行归因，将已确认的 AI 新增源码行写入 commit trailers，并在创建或更新 PR 时标注最终保留的 AI 行数与占比。
---

# Qwen Code 提交与 PR 行数

## 在开发者的工作副本启用

在目标仓库运行 `python -X utf8 -B "<技能目录>/scripts/ai_lines.py" install`。需要 Python 3.10+、Git 和支持 `PostToolUse` 的 Qwen Code。本机技能目录应保持在固定位置。团队成员可以将技能目录复制到自己的 `~/.qwen/skills/` 后，分别在工作副本运行安装命令。

安装器在仓库的 `.qwen/settings.json` 合并一个写入事件，并配置本地 Git 别名 `ai-lines`、`commit-msg` 和 `post-commit` 钩子。若现有设置含 JSON 注释，或仓库使用 Husky、pre-commit 等钩子管理器，安装输出会给出需要接入的片段。重启 Qwen，在 `/hooks` 确认 `git ai-lines capture` 已启用。项目钩子如需批准，按当前 Qwen 版本的提示处理。[Qwen Code 钩子](https://qwenlm.github.io/qwen-code-docs/en/users/features/hooks/) · [Git 钩子](https://git-scm.com/docs/githooks)

## 提交

让 Qwen 使用 `write_file` 或 `edit` 写源码。照常暂存和提交，钩子读取 Git 为本次提交提供的索引。可按以下步骤查看提交回执。

```sh
git add -p
git commit -m "实现订单金额校验"
git log -1 --format="%(trailers:only)"
```

`AI-Added-Lines` 是本次提交已确认的 Qwen 新增源码行，`Code-Added-Lines` 是符合口径的新增总行数。`AI-Line-Map` 保存相对路径、Git blob 和行号范围，供其他克隆复算。`AI-Snapshot` 绑定基线树和结果树。使用 `git ai-lines commit --amend ...` 修改提交，用 `git ai-lines commit -C <commit> ...` 复用旧消息，以便钩子选对父提交。跳过 `commit-msg` 的操作会缺少当前快照的回执。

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

在 CI 或其他干净克隆，检出完整的 PR 历史后，可以直接运行 `python -X utf8 -B "<技能目录>/scripts/ai_lines.py" pr --base <目标引用> --head <源提交>`。按共同祖先到源提交的 Git 差异逐行回查回执，后续删除或改写的旧行自动退出统计。

## 统计口径

- 计 Git 差异里新增的非空源码行。替换计新行，包含源码内注释和测试。忽略纯行尾空白、二进制、文档、依赖、锁文件及常见生成物。文件筛选规则在 [source_scope.py](scripts/source_scope.py)。
- Qwen 成功写入后的原文、新文用于在本机计算行指纹。持久化的工作副本记录位于该 worktree 的 Git 目录，只存事件标识、相对路径、行指纹和位置。提示词、会话原文和源码正文均无需上传。
- 共享指标为「已确认 Qwen 行数 ÷ 最终新增源码行数」。Shell 写文件、其他 agent、手工粘贴、确认框中的混合编辑和不能唯一定位的重复文本归入来源未确认。有旧提交、跳过钩子或变基后快照失效时，PR 单列缺少有效回执的行数。分母为零时占比显示为 `—`。该比例衡量代码采纳，节省的工时需要另行采集。
