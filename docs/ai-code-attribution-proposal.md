# 团队 AI 代码与工作提效统计方案

> 先选一个团队仓库试点两周。开发者照常提交，统计负责人按周出报表，并抽查数字能不能对回具体改动和验收记录。

## 背景

同事已经在用 OpenCode 和 Qwen Code 写代码。有些改动还在本机，有些已经合入主干，当时没有记录哪些行由 AI 写入。Git 可以查到新增了多少行，再拿当时的工具写入记录来核对，才能知道其中哪些行能确认由 AI 写入。

团队需要回答两个问题。**AI 写的代码最后留下了多少？同类工作交付得更快了吗？** 第一个看实际入库的代码。第二个看验收结果、实际人时、投入费用和返工。

## 两个技能的命令

### `ai-lines` · 记录和统计 AI 代码

在目标仓库使用 `ai-lines <子命令>`。日常开发顺序是 **init → commit → push → pr**，初始化只需在工作副本配置一次。

| 命令 | 功能 |
| --- | --- |
| `init` | 给当前仓库装写入采集和 Git 钩子。用 `--agent both` 同时接 OpenCode 和 Qwen Code。 |
| `commit` | 提交已暂存的改动。可用 `--stage 路径` 先暂存指定文件。提交钩子把已确认的 AI 行写入回执。 |
| `push` | 把当前分支及其提交回执推到远端。 |
| `pr` | 创建或更新 GitHub PR，在描述里写入当前版本的行数。加 `--preview --base origin/main` 可先在本地预览。 |
| `inventory` | 扫描本机会话，按仓库统计写入、文件和增删行。加 `--all` 查看所有可读项目，含未提交的改动。 |
| `show-commit` | 查看一个提交的有效新增、已确认 AI 和来源未确认行。可用 `--commit` 指定提交。 |
| `backfill` | 从旧会话补查指定 PR 的逐行证据，可导出 JSON。原提交记录无需重写。 |
| `landed` | 根据主干合入前后两个提交版本，复算这次实际入库的行数。可附原 PR 或补审证据。 |
| `team-report` | 按日期自动找出已合入的 GitHub PR，合并提交回执和历史逐行 CSV，去重后输出团队 CSV。 |
| `report` | 按仓库归档远端提交和 GitHub 实际入库报表，输出 HTML、CSV 和 JSON。用 `--commits-only` 只看提交。 |

#### 安装、兼容和钩子命令

| 命令 | 功能 |
| --- | --- |
| `install-command` | 首次安装时，从 Python 脚本生成可在终端直接调用的 `ai-lines` 启动器。 |
| `install` | 旧版初始化入口。日常配置使用 `init`。 |
| `capture` | 由客户端插件或钩子调用，记录成功写入的证据。 |
| `stamp` | 由 Git 提交钩子调用，把已核对的行级证据写入提交说明。 |
| `advance` | 由提交后钩子调用，把这次还没提交的写入证据保留给下一次提交。 |

### `ai-impact` · 统计产出、工时和成本

可以请 Agent 使用 `ai-impact`。在技能仓库根目录，也可运行 `python ai-impact/scripts/report.py <子命令>`。

| 命令 | 功能 |
| --- | --- |
| `summary` | 生成管理摘要，简要汇总已有的用量、合入、验收、工时、成本和质量。省略子命令时使用这个入口。 |
| `all` | 生成完整报表，按可用输入展开各工具用量、分场景明细、合入与效能等板块。 |
| `usage` | 从本机 OpenCode 和 Qwen Code 日志读活跃日、会话、模型和 Token，可按工具、日期或模型分组。 |
| `code` | 用 `--repo` 看本地分支提交和合并活动。用 `--code landed.csv` 查看可确认的 AI 入库贡献。 |
| `delivery` | 统计已验收的任务数和 AI 参与量。有实际人时且任务可比时，可算每项人时和每百人时验收量。 |
| `time` | 对照人工基准与实际工时，估算节约人时和工时降幅。 |
| `roi` | 用工时、时薪和 AI 费用核算每项成本、等效收益和投入回报率。已核实的现金节省单列。 |
| `quality` | 从验收记录统计返工、缺陷和对应的已观察样本数。 |
| `scenarios` | 把文档、PPT、网页、代码等任务按交付场景和难度分开，比较各组的产出、工时、成本和质量。 |
| `reuse` | 根据工具上线后实际替代人工的次数、用时、维护工时和运行费用，单列复用收益。 |
| `template` | 生成空白 CSV 表头。用 `--layout tasks`、`scenarios` 或 `reuse` 选填报模板。 |

## 怎么实现

```mermaid
flowchart LR
    A["AI 写文件<br/>本机留记录"] --> B["Git 提交<br/>核对内容并附行号"]
    B --> C["发 PR<br/>展示当前版本的行数"]
    C --> D["合入主干<br/>按实际新增重算"]
    E["成员导出的历史逐行证据"] --> D
    D --> F["同一行只计一次"]
```

1. **写文件时先在本机记一笔。** 仓库启用 `ai-lines` 后，OpenCode 插件和 Qwen Code 钩子记录工具成功写入的改动。
2. **提交时只核对这次交上去的内容。** 能与本机记录对上的文件和行号会写进提交说明，并随提交推送。原始会话留在开发电脑。
3. **发 PR 时展示这一版的数字。** PR 有更新时重新计算，评审中删除的行会从新版数字里扣掉。
4. **合入后按主干重新计算。** 对比主干更新前后的源码，在实际新增的行中查找 AI 证据。空行、文档、常见依赖和生成物按代码统计规则剔除。

**一个例子**　AI 写了 5 行，开 PR 时这 5 行都在。合入前同事重写了 1 行，主干最终还是新增 5 行。报表在这 5 行里能确认 4 行 AI 写入，另外 1 行为来源未确认。

| 看哪一步 | 有效新增 | 已确认 AI | 来源未确认 | 已确认占比 |
| --- | ---: | ---: | ---: | ---: |
| PR 预览 | 5 | 5 | 0 | 100% |
| 实际入库 | 5 | 4 | 1 | 80% |

GitHub 上，统计负责人选好日期范围，工具会自动找已经合入的 PR，把提交凭证和历史逐行 CSV 按实际入库行合并。Bitbucket 上，团队额外同步 Git Notes，也就是挂在提交上的独立凭证。两条路径都按北京时间归期。有晚到的证据就重算原来的周期。网页看汇总，CSV 用来抽查，JSON 供 Agent 读取。 [操作手册](https://github.com/Philoallandatru/skills/blob/1a6817550d03f60ffc976e6d9403b6dd20124b99/ai-lines/references/guide.md) · [Bitbucket 接入说明](https://github.com/Philoallandatru/skills/blob/1a6817550d03f60ffc976e6d9403b6dd20124b99/ai-code-usage-tracking/references/rollout.md)

## 怎么衡量提效

微软参与提出的 SPACE 框架把开发活动、工作产出和效率都纳入观察。Google 的受控实验比较了完成同一编程任务所花的时间。DORA 同时观察交付速度和稳定性。团队可以借鉴这些方法来选指标，试点结果用团队的实际数据计算。 [SPACE 框架](https://www.microsoft.com/en-us/research/publication/the-space-of-developer-productivity-theres-more-to-it-than-you-think/) · [Google 编程实验](https://arxiv.org/abs/2410.12944) · [DORA 交付指标](https://dora.dev/guides/dora-metrics/)

### 调研交付的独立技能 `ai-impact`

这个技能可独立出 Markdown、CSV、JSON 报表。团队也可以把 `ai-lines` 的 `landed.csv` 传给它，把代码贡献与任务结果放在一份报告里。 [研究依据](https://github.com/Philoallandatru/skills/blob/1a6817550d03f60ffc976e6d9403b6dd20124b99/ai-impact/references/evidence.md) · [技能与使用方法](https://github.com/Philoallandatru/skills/tree/1a6817550d03f60ffc976e6d9403b6dd20124b99/ai-impact)

| 想知道什么 | 数据从哪来 | 会产出什么 |
| --- | --- | --- |
| 工具有没有在用 | 本机 OpenCode、Qwen Code 日志及 Git 历史 | 活跃日、会话、模型、Token、分支活动 |
| 做成了多少工作，花了多少时间 | 同一周期的验收记录和实际人时，可选人工基准 | 验收量、单位人时、估算节约人时 |
| 花了多少钱，后来有没有返工 | AI 费用、人工时薪和质量记录 | 单项成本、返工和缺陷。已核实的现金节省单列 |
| 自动化工具上线后持续省了多少 | 真正替代人工的次数、每次用时、维护工时和运行费用 | 工具运行期复用收益 |

它支持九类成果，分别是文档、图表、PPT、网页、Confluence、Jira 分析、日志分析、工具制作和代码实现。补人工基准时，默认用同项目、同场景、同难度且至少 5 条历史纯人工记录的工时中位数。没有可比基准的组保留已知的验收量和成本。 [分场景核算指南](https://github.com/Philoallandatru/skills/blob/1a6817550d03f60ffc976e6d9403b6dd20124b99/ai-impact/references/scenarios.md)

### 报表长什么样

下面是同一份**模拟报表**。90 项验收任务中有 72 项使用 AI 且具备配对工时。人工基准合计 585 人时，实际投入 523 人时，估算少花了 **62 人时（10.6%）**。日志分析多花了 2 人时，图上保留这个结果。 [完整模拟报表](assets/ai-code-attribution/scenarios-demo.md)

![九类场景的模拟节约人时。工具制作节约 16 人时，页面和代码各 12，PPT 8，文档 6，Confluence 和 Jira 各 4，图表 2，日志分析多用 2 人时。](assets/ai-code-attribution/ai-impact-hours-chart.png)

可以直接对 Agent 说「用 `ai-impact` 统计本月文档和代码任务，按验收记录对照工时与返工，并把工具复用单列」。 [填报模板与生成命令](../ai-impact/references/scenarios.md)

## 怎么试点

已用真实 OpenCode V1 和 Qwen Code 客户端验证采集。两个已合入的 GitHub 样本 PR 共新增 3,602 行有效源码，其中 81 行有 AI 写入证据。Bitbucket 的同步和重复通知已在测试环境走通，生产仓库的权限、通知和调度在试点中核验。 [GitHub 实测](https://github.com/Philoallandatru/skills/pull/3) · [验收记录](https://github.com/Philoallandatru/skills/blob/1a6817550d03f60ffc976e6d9403b6dd20124b99/ai-lines/references/validation.md)

1. **第一周**　在一个仓库启用采集，让开发者做一次普通提交和 PR，统计负责人生成第一份周报。
2. **第二周**　抽查改写过的 PR 和历史补录，确认数字能对回提交、同一行只计一次。选一类验收标准相近的工作，用 `ai-impact` 试算单位工时和返工。
