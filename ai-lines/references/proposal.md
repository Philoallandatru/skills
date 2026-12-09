# 团队 AI 代码统计技术提案

## 要批准的试点

选择一个真实仓库跑两周。由研发平台负责配置采集和归档目录，由数据负责人管理口径、核对入库范围和报表状态。试点同时覆盖原来没有采集的开发者、已经走过 GitHub PR 的提交，以及正在本机开发但尚未提交的任务。

第一周对齐仓库 ID、目标分支、试点周期、源码过滤范围和开发环境。请开发者从本机会话补采并启用日常钩子。第二周用同一批样本核对提交、squash 与 rebase、历史补审、重复证据和跨周期补录。是否扩展取决于入库区间可复算、归因可追溯和数字是否能从报表还原。

## 采集与归因

| 层 | 输入与校验 | 产物 |
| --- | --- | --- |
| 本地会话盘点 | 读取 OpenCode 成功工具调用或 Qwen Code 成功工具结果。按会话、工具调用和文件重放结构化 diff。新建文件需要新建标识或可验证的新文件补丁 | 项目级写入次数、唯一受影响文件、已确认新建文件、源码行增删、证据缺口 |
| Git 提交 | OpenCode 插件在支持的写入前后观察文件。Qwen Code 在写入成功后记录工具结果。Git 提交钩子用暂存区核对 Git diff | commit trailers 中的计数、绑定前后树的快照和文件行号范围 |
| PR 预览 | 获取源分支头和与目标分支的共同祖先，用 Git diff 和逐行凭证回查留存 | PR Description 或本地 Markdown 预览 |
| 主干入库 | 用已合入 PR 对应的目标分支实际更新前后 SHA。必要时保留 PR 源快照以映射 squash 或 rebase 后仍可核验的行 | GitHub 入库快照、逐次合入行数和期间汇总 |
| 历史补审 | 对归档的成功工具记录校验仓库、时间、文件位置和补丁。记录使用同一 Git 坐标校验 | 可移交的逐行证据 JSON 或 CSV |

实时钩子和原始会话解决不同问题。实时记录可以随 commit 推送。会话盘点可回查未提交文件，但反复写入只是累计工作量。正式采纳占比使用同一入库差异的已确认 AI 行除以有效新增。注释和测试源码按文件规则纳入，空行、纯重命名、二进制、常见依赖和生成物排除。例如 PR 中新增 5 行且全有证据，合入时人工改写 1 行，入库报告应是新增 5 行、已确认 4 行。

## 团队数据与去重

GitHub 日常模式从远端读取 commit trailers。合入前后的目标 SHA 固定后，用入库文件中的位置去重。如果随后提交了历史 CSV，同一位置可有两个证据来源，但贡献总数只增加一次。历史 CSV 的位置取决于 `integration_sha`、相对路径和行号。多提交 rebase 时可通过目标提交上的 Git blame 对照仍保留的中间位置。重叠比对仅在同仓库、同目标分支和相同实际入库区间内进行。

实际合入范围无法从可得 Git 历史还原时，输出 PR 编号和原因，汇总状态标为 `partial`。团队查证时保留原源分支 SHA 或平台事件。主干范围由 Git 提供，个人汇总 CSV 缺少足够的逐行信息。GitHub PR 统计覆盖正式 PR，直接推送可单独在远端提交统计中核对。

Bitbucket 工作流沿用开发端成功会话证据和 Git Notes。发布端把回执推到独立 Notes 引用。统计机拉取 Notes 并根据合入事件生成快照，同一次目标分支更新重放时按仓库、分支、前后 SHA 去重。适配时优先保留事件原文、源对象及真实入库时间。

## Agent 调用顺序

| 场景 | 必要输入 | 调用顺序和可交付结果 |
| --- | --- | --- |
| 开发者只想知道本机 AI 做了多少工作 | 当前机器能读的 OpenCode/Qwen Code 会话，可选日期和仓库 | `inventory --all` 或 `inventory --repo` → 解析 stdout JSON → 交付项目下的 HTML 和文件 CSV → 同时报已扫描范围和缺口 |
| 在一个仓库开始采集并发 PR | 工作副本、支持的客户端、用户选定的暂存范围 | `init --agent` → 客户端重启并验证写入 → `commit` → `show-commit --json` → 经授权执行 `push` → `pr` |
| 旧 PR 无 commit 记录 | 原始会话或本机可发现会话、原 PR SHA | `backfill --out` → `show-commit` 或 `pr --preview` 检查 → `landed --evidence-file` 确认实际入库 |
| 团队无会话文件 | GitHub 仓库、日期、可选目标分支 | `team-report` → 核对总行与待复核 PR → 交付 CSV |
| 团队有成员历史明细 | 同一仓库的 `local-evidence.csv`、统一日期和目标分支 | `team-report --history-csv` → 核对重叠计数和未知行 → 保留原合入期间 |
| 要例行归档提交和入库 | 工作副本、日期、固定输出根 | `report --repo --out-root` → 检查 `report.json` → 阅读 HTML，分别使用 `commits.csv` 和 `landed.csv` |
| Bitbucket 团队统计 | Notes 推拉权限、目标分支合入事件、统一过滤口径 | `install` → `record` → `publish --push` → 统计机 `fetch-notes` → `event` → `monthly` |
| 管理者核对提效 | 同周期代码汇总，可选验收任务、工时、投入和实付数据 | 调用 `ai-impact` 的 `report.py all --no-local --code … --tasks …` → 对照范围和各指标的样本 → 输出管理报表 |

stdout 清单和 JSON 文件带 schema 与状态，供 Agent 检查。2 表示有部分产物需复核。其他非零状态按错误正文定位输入或权限问题。已完成的文件记录在清单里，复跑使用新的运行目录。

## 归档、权限与状态

固定根可由使用者指定。项目目录名取 Git remote 的平台、所有者和仓库名，避免把同名叉仓合并。仓库 URL 中的认证信息不参与归档名。未设置网络远端时以公共 Git 目录区分工作副本。每次运行独立存放 CSV、HTML、JSON，JSON 最后写入。归档可放内网共享位置，原始会话及提示词继续留在开发环境，个人文件和逐行凭证按内部权限抽查。

| 能力 | 使用状态和边界 |
| --- | --- |
| OpenCode V1、Qwen Code 的写入证据 | 支持已结构化的工具日志。OpenCode V2 项目实时插件需单独验证，历史导出采用对应 CLI |
| 本机全部可读项目盘点 | 读取当前用户可访问的工具数据和指定导出。其他机器或 WSL 需要在相应环境运行或提供导出 |
| GitHub 日期区间和 team-report | 已有远端仓库验证路径。常规合并可依赖第一父链，squash/rebase 需校验源快照与实际提交 |
| Bitbucket 正式接入 | 已有回执和事件脚本，团队生产环境的 Notes 权限、Webhook、调度及访问策略需按仓库验证 |
| 没有会话也没有 Git 行级回执 | 仍可由 Git 算有效新增，相关 AI 来源未确认 |
| 研发效能判断 | 会话和代码报表提供使用和采纳指标。交付耗时、返工及变更失败率供独立对照 |

试点验收要求至少从报表抽查一条提交、一条入库、一条历史补审，能追到各自的 Git 坐标。重复导出不得增加同一条入库的总数。未提交代码应出现在会话盘点里。检查非默认目录也能生成按仓库命名的完整归档。

[验收矩阵和复现命令](validation.md)

## 依据

- OpenCode 的插件事件与本地会话导出见 [V1 插件说明](https://opencode.ai/v1/docs/plugins/) 和 [CLI 命令](https://opencode.ai/docs/cli/commands/)。
- Qwen Code 采集成功写入事件见 [Hooks](https://qwenlm.github.io/qwen-code-docs/en/users/features/hooks/)。
- 远程合入后的字段和合并方式见 [GitHub PR API](https://docs.github.com/en/rest/pulls/pulls) 和 [GitHub 合并方式](https://docs.github.com/en/pull-requests/how-tos/merge-and-close-pull-requests/merging-a-pull-request)。
- 逐提交的附加说明和跨平台流程见 [Git Notes](https://git-scm.com/docs/git-notes) 和 [Bitbucket 接入](../../ai-code-usage-tracking/references/rollout.md)。
- 更长的领域背景见 [行业实践](https://github.com/Philoallandatru/skills/blob/main/docs/ai-code-lines-industry-research.md)。
