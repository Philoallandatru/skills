# 接入与统计

## 工作副本

- `install` 默认配置最近 30 天的会话查找窗口。`--lookback-days` 可以调整，之前在另一台电脑执行的写入可通过 `record --opencode-export` / `--qwen-transcript` 补核对。工作副本中的 Git 时间和写入时间都可供检查。
- Git 原有钩子继续由当前项目的管理方式运行。有 `core.hooksPath` 或同名文件时，安装命令打印接入命令。把打印的命令加入相应实际钩子。保留 `post-rewrite` 的标准输入，该输入由 Git 提供旧、新 SHA。需同时供多条命令消费时先作为标准输入队列副本分发。钩子无需对每个 worktree 独立配置。 [Git 钩子文档](https://git-scm.com/docs/githooks)
- `enqueue` 写入 `pending` 回执并启动本地后台进程。`record --pending` 可在上报前重试，`record --commit <SHA>` 可以明确补算指定提交。刚写完日志时，等工具保存结果后复算。同一 SHA 的回执以实际 Git 行为单位去重，已被 Git 祖先提交使用的写入凭证也会去重。确认旧回执有误时，用 `record --replace --commit <SHA>` 复核后重新发布。
- 统计证据来自 OpenCode/Qwen Code 已保存的成功写入结果和 Git 中的唯一位置。Shell 写入、IDE 补全、手动粘贴、未落盘记录、冲突重写和不完整上下文可能保留为未知。回执使用文件相对路径、行号和工具名，原始会话留在开发环境。
- `publish` 把回执放到本工作副本独有的 `refs/notes/ai-code-usage/<id>`。`publish --push --remote origin` 显式同步到团队 Bitbucket。统计机用 `fetch-notes --remote origin` 更新它的 Notes 命名空间。上线前在一个仓库实际验证该 refs 路径的推拉权限。 [Git Notes 文档](https://git-scm.com/docs/git-notes)

## Bitbucket 和报表

Bitbucket Server / Data Center 接入需要一个已有的内网 Webhook 接收器或 CI 任务。给它一个能读取代码和 Notes 的 Git 工作副本或镜像。收到事件时先保存事件原文，并同步事件所引用的目标、源分支 Git 对象与 Notes，再运行脚本。PR 源对象要在分支删除前保留。Webhook 接收器按 Bitbucket 的签名和仓库配置验证来源。 [Bitbucket Webhook 事件](https://confluence.atlassian.com/bitbucketserver/event-payload-938025882.html)

| 输入 | 处理及产物 |
|---|---|
| `pr:opened`、`pr:from_ref_updated`、`pr:modified` | 用事件里的目标与源 SHA 算 PR 的 merge-base 到源快照差异，生成 `preview-*.json`，可用于评审 |
| `pr:merged` | 用目标分支实际更新前后的 SHA 生成 `landed-*.json`。标准合并提交可以用第一父提交。Squash 或 rebase 将对应的 `repo:refs_changed` 事件作为 `--ref-event`，或传入准确的 `--before` 和 `--after` |
| `repo:refs_changed` | 生成该目标分支直接推送的入库快照。和 PR 事件源于同一次 ref 更新时，按仓库、目标分支和前后 SHA 合并，PR 对应快照优先 |

收到 PR 合入事件时，转发器可用 `目标仓库 ID + ref + 实际合入 SHA` 找到相应的 `repo:refs_changed`。普通目标分支更新携带 `fromHash` 和 `toHash`。使用事件记录的 SHA 以避开后续并发合入改变分支头的情况。如果单次 push 覆盖了已经以多个 PR 单独入账的区间，接收端先按实际合入区间消除重叠。对同一个目标 commit 出现不同基线时，月报要求先核对事件。

示例命令中的引号和路径按执行环境替换。身份表是团队的 Git 作者邮箱到员工编号的 JSON 映射，可在同一人的多个 Git 邮箱上填写同一编号。两种事件必须使用同一份身份表和过滤口径。`--directory` 是统计机存放快照的目录。

```text
TRACK --repo <镜像> fetch-notes --remote origin
TRACK --repo <镜像> event --repo-id PROJECT/repo --branch refs/heads/main --payload pr-merged.json --ref-event refs-changed.json --identity employees.json --directory snapshots
TRACK monthly --directory snapshots --branch refs/heads/main --from 2026-11-01 --to 2026-11-30 --out ai-usage-2026-11.csv
```

可以重放同一个事件来补晚到的 Notes。`landed` 子命令也可用于已知实际前后 SHA 的一次手工复算。给手工文件用 `landed-` 开头并保存到同一快照目录。

### 多周期汇总

`monthly` 接受任意日期范围，起止日期均包含在内，按合入事件的北京时间归期。可以用同一份明细生成四类报告。以下以 2026 年 12 月 7 日生成已结束的周期为例。

| 报告 | 选定周期 | `--from` | `--to` |
| --- | --- | --- | --- |
| 日报 | 昨天 | `2026-12-06` | `2026-12-06` |
| 周报 | 上周一到周日 | `2026-11-30` | `2026-12-06` |
| 月报 | 上个自然月 | `2026-11-01` | `2026-11-30` |
| 季报 | 上个自然季度 | `2026-07-01` | `2026-09-30` |

每个周期替换示例命令的日期和输出文件名。AI 占比用该周期已验证 AI 入库行总和除以有效新增行总和。补到旧证据时重放原合入事件，按原合入日期重跑受影响的报告。保留已有的合入快照供跨期去重。

### 计数口径

- **有效新增行**取目标差异中的源码 `+` 行，复用历史技能的源码、空行、纯行尾空白、常见锁文件、第三方依赖和生成物规则。替换计新行。团队要增删路径时，在客户端和统计端统一指定 `--include` / `--exclude`。
- **已验证 AI 行**从最终差异用 Git blame 找来源 commit 和行号，对应该 commit 的回执。一个落地行每次合入记一次。Squash 或 rebase 后，可以用 SHA 记录的 PR 源侧归因。当前脚本在最终文件和 PR 源文件的 Git blob 完全相同时恢复源侧行号和作者，冲突或文件内容变化处由有效的目标侧证据继续核对，其余行保留为未知。
- **后续月报**按合入事件的北京时间、仓库、目标分支和 Git 作者汇总。同一写入凭证在同一目标分支只记到首次合入，因此快照目录要保留此前的合入记录。个人身份用统一身份表对齐，多人 PR 按行关联作者。报表可同时看绝对行数、`已验证 AI 行 / 有效新增行`、未知行数和有证据的入库次数。出现来源未知时，占比是证据支持的下界。PR 预览和 commit 回执可用于复核已经汇总的同一批行。

部署验收用一个试点仓库的小 PR 跑完 `commit → 回执 → Notes → PR 预览 → 合入快照 → 月报`。核对删掉的 AI 行不再出现在 PR，squash 后可回查源侧记录，重复 webhook 重放后月报行数一致。
