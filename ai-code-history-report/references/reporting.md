# 取数与上报口径

## 会话自动发现和补录

- 脚本从 OpenCode 会话列表和 Qwen Code 的 `sessions list --json` 取会话位置。OpenCode 自动尝试对应 CLI 版本的导出，Qwen Code 会在当前目录和已知工作副本查找项目会话。接受当期合入前的较早写入，以便恢复跨期开发的 PR。归档会话、未列出的子会话或在其他项目子目录启动的会话，可按下一条直接加已有导出。
- 本地 CLI 没有列出相关会话时，OpenCode V1 用 `opencode export <ID>`，V2 用 `opencode session export <ID>`。Qwen Code 可在对应会话用 `/export jsonl`，或使用该项目已保存的原始会话 JSONL。导出到本地临时位置，再用 `--opencode-export <文件>` 或 `--qwen-transcript <文件>`，每个参数可重复。指定某一工具的文件后该工具使用这些输入。两类输入均明确给出时可加 `--exports-only`。
- 会话在 WSL、SSH、容器或旧工作副本中生成时，优先在当时的环境运行。只有确认旧目录与当前同属一个 Bitbucket 仓库时，才用 `--history-root <旧副本的绝对路径>` 绑定历史路径。在独立克隆或换机情况下，可配合手工导出。工具记录只有文件名、缺少原始工作目录时，其来源仍未知。
- 以 Bitbucket 上确认的目标分支为准。如果本地远端跟踪分支过旧，先更新对应跟踪引用。浅克隆需要补齐目标分支历史，或用已有的完整克隆。保留 `target_sha` 方便事后重现。团队可统一下发固定目标 SHA。

## 计数规则

- 起止日期按中国标准时间，含两端日期。以目标分支 first-parent 链上的提交者时间划分入库窗口。普通提交对其父提交，合并提交对第一父提交。仓库重写、回填提交历史和特殊合并方式会影响时间近似，必要时与 Bitbucket PR 记录复核。
- 从 Git 差异取有效新增行，以 Git blame 给出的作者邮箱确定个人范围。多作者 PR 不直接归给 PR 创建人。Squash 抹掉原作者信息、共享账号或合并代理导致身份不清时，报告用当前能核对的邮箱范围，把局限告诉本人。开启 `.mailmap` 的仓库可传入 canonical 邮箱和实际使用过的别名。
- 源文件白名单包含常见源码、脚本和文本配置。空行、纯行尾空白改动、无内容变更的文件重命名、单文件纯重排，以及常见锁文件、依赖、构建和代码生成路径已扣除。物理源码行包含注释。团队如有额外排除路径，统一传 `--exclude`，需要限定源文件时统一传 `--include`，两者均可重复，采用仓库相对路径 glob。`scope_filters` 记录此次自定义范围。
- 归因采用成功的工具结果、同一仓库路径、提交前的工具时间，以及唯一匹配的修改前后上下文。Git 识别出重命名时，也会按原路径查找会话。重复导出不会增加行数。同一落地行命中多个工具仍计一次。保留原样的独立补丁块可恢复，块内被改写、上下文不完整、冲突后对不上、日志缺失和混合编辑留在未知来源中。只出现在聊天里的建议和剪贴板复制无法自动核验。Git 无法识别重命名、OpenCode 覆盖写缺少补丁等情况也会少计。

## 交付字段

| 字段 | 含义 |
|---|---|
| `eligible_added_lines` | 当前个人、日期、目标分支和过滤口径下，有效新增的源码行 |
| `verified_ai_added_lines` | 有实际写入记录且能定位到入库行的已验证数量 |
| `unknown_source_added_lines` | 有效新增中其余没有确认证据的行 |
| `verified_ai_share_pct` | 已验证行占有效新增行的百分比。没有能确认的匹配或没有分母时留空 |
| `status` | `evidence_lower_bound` 有证据，`no_verified_match` 日志有补丁但没有匹配，`no_usable_history` 缺少可用补丁，`no_eligible_lines` 当前范围没有有效新增行 |
| `history_notes` | 未识别、导出失败、截断或混合写入等已发现缺口。会话数指读到的记录，完整历史的覆盖率未知 |

主管可按 `employee + repository + target_ref + start_date + end_date` 汇总与替换同范围的重跑结果。有重叠统计区间或多个目标分支时先确定统一口径。

### 工具文档

- [OpenCode V1 CLI](https://opencode.ai/v1/docs/cli/#export) · [OpenCode V2 CLI](https://opencode.ai/docs/cli/commands/)
- [Qwen Code 会话命令](https://qwenlm.github.io/qwen-code-docs/en/users/features/commands/) · [Qwen Code 会话存储](https://qwenlm.github.io/qwen-code-docs/en/users/features/headless/)
- [Git blame](https://git-scm.com/docs/git-blame) · [Git diff](https://git-scm.com/docs/git-diff)
