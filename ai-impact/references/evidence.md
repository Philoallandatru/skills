# AI 编程效能指标的研究依据

外部研究帮助选择指标和对照方法。报表中的产出、工时和收益只用本地记录或用户提供的汇总计算。引用研究结果时保留样本、比较对象、计量单位和不确定性。字段和公式见[输入与核算](inputs.md)。

## 如何核实这份报表

| 要检验的结论 | 需要的证据 |
| --- | --- |
| 这些指标值得观察 | 下文的随机实验、观察性研究和测量框架，分别说明指标的作用和局限 |
| 单个技能的确能算对 | [独立复验脚本](../scripts/verify_standalone.py) 在临时目录只复制本技能，用标准库从命令行重算预先给定的样本 |
| 某个团队实际提升了多少 | 团队自己的同口径对照、验收记录、总人时、质量观察和费用凭证 |

运行 `python -X utf8 -B scripts/verify_standalone.py`（在技能目录内）。复验用模拟数据，包含无基准、有基准、部分缺陷记录未观察三种情形。无基准时检查脚本是否仍输出单位成本，同时省略节约工时和等效 ROI。这样可直接检查研究中的百分比有没有被错误地当成默认值。

## 工具使用与分支活动

**活动量的用途**　Forsgren 等提出 SPACE 框架，涵盖满意度与福祉、绩效、活动、沟通与协作、效率与心流。会话数、活跃日、Token 和新增代码行只覆盖部分活动。用它们说明使用规模，结合验收量、投入人时和质量解读变化，避免据此给个人排名。[The SPACE of Developer Productivity: There’s More to It Than You Think，ACM Queue，2021，Activity 节](https://doi.org/10.1145/3454122.3454124) · [作者机构摘要](https://www.microsoft.com/en-us/research/publication/the-space-of-developer-productivity-theres-more-to-it-than-you-think/)

**提交与发布**　Demirer、Musolff 和 Yang 研究了超过 50 万名 GitHub 开发者。主分析按采用工具前的提交活动匹配对照，取对照组早一年的记录，仍可能受跨年环境变化影响。同步编程 Agent 采用后第 21 至 30 周，提交量的估计增幅大于发布指标的增幅。后者统计开发者近 12 周提交过代码、且当周有版本发布的仓库数，无法按个人认领发布成果。[Writing Code vs. Shipping Code: Productivity Effects Across Generations of AI Coding Tools，NBER 工作论文 35275，2026 年 9 月修订，§5.1、表 6、附录 C.4.8](https://www.nber.org/papers/w35275)

本地 Git 只沿指定分支的第一父提交回溯。主线变更次数和活跃日描述这条历史，合并提交数统计其中有至少两个父提交的记录。压缩合并也能以单父提交落地。仅凭这些计数无法确定 PR 数、生产部署次数或 AI 贡献，核算代码来源另需验证记录。[Git 官方手册，git-rev-list 的 --first-parent 与 --merges](https://git-scm.com/docs/git-rev-list) · [git-merge 的 --squash](https://git-scm.com/docs/git-merge)

**命令行 Agent 的使用频率**　Murphy-Hill 等在微软数万名工程师中研究 Claude Code 和 GitHub Copilot CLI。产出分析用未采用者构造对照，观察上线后 115 天，另比较同一人在不同周的使用天数和合并量。结果只计创建后 28 天内合并的 Azure DevOps PR。采用者自选工具，繁忙程度和任务组合也会变化。本机 Qwen Code、OpenCode 活跃日不足以推算交付增量。[Adoption and Impact of Command-Line AI Coding Agents: A Study of Microsoft’s Early 2026 Rollout of Claude Code and GitHub Copilot CLI，2026，企业观察研究，arXiv 预印本 v1，§§5–6](https://arxiv.org/html/2607.01418v1#S5)

## 验收产出、人工耗时与质量

**单位人时产出**　Cui 等分析微软、埃森哲和一家匿名《财富》美国 100 强企业共 4,867 名开发者的随机现场实验。研究随机分配 Copilot 访问资格或开放时间，用分配结果估计实际采用的影响。三项实验合并后，每人每周完成的 PR 数估计增加 26.08%（标准误 10.3 个百分点），各企业估计差异较大。本地按 `project` 和 `task_id` 去重，每百人时验收量 = 同批验收任务数 × 100 ÷ 实际总人时。比较时对齐 `kind`、难度和验收标准，`tool=none` 只标记人工任务，按使用情况分组仍有任务选择偏差。[The Effects of Generative AI on High-Skilled Work: Evidence from Three Field Experiments with Software Developers，Management Science，2026](https://doi.org/10.1287/mnsc.2025.00535) · [作者公开稿，2025，§§2.2–2.3、§4、表 2 的 Pooled W-IV 列](https://economics.mit.edu/sites/default/files/inline-files/draft_copilot_experiments.pdf#page=12)

**节约工时估算**　Paradis 等将 96 名 Google 工程师随机均分为两组，在同一项企业编程任务中启用或停用三项 AI 功能，93 人完成。未调整的对数耗时检验得到 p = 0.038。调整开发者因素后，模型 2 估计耗时缩短约 21%，AI 系数的 95% 置信区间含零（p = 0.086）。本地按可比任务配对 `baseline_hours` 与 `actual_hours`，计入审查、验证和返工，保留耗时增加的记录。历史基准只能用于估算，单项实验比例不能填补缺失工时。[How Much Does AI Impact Development Speed? An Enterprise-Based Randomized Controlled Trial，ICSE-SEIP，2025](https://doi.org/10.1109/ICSE-SEIP66354.2025.00060) · [作者公开稿，2024，§§IV–VI、表 III](https://arxiv.org/pdf/2410.12944#page=8)

**返工与缺陷**　Google Cloud 的 DORA 官方指南建议按应用或服务同时观察交付吞吐量和不稳定性。变更失败率以需要立即干预的部署为分子，部署返工率以生产事故导致的计划外部署为分子，分母均为部署数。本地按 `reworked` 和 `defect` 分别统计返工率和缺陷率，各取该字段为 1 的任务数除以该字段已填 0 或 1 的任务数。比较前统一观察窗口，未知值留空。计算 DORA 指标还需生产部署、故障和恢复记录。[DORA’s Software Delivery Performance Metrics，2026 年 1 月更新，Throughput and instability、Key insights](https://dora.dev/guides/dora-metrics/)

## 单位产出、成本与现金

**劳动投入**　美国劳工统计局将劳动生产率表述为产出量与为此投入的工时之比。本技能以同类已验收任务作为可计数的工作单位，按每百人时显示，便于在验收标准和任务组合稳定时比较。验收项数没有按经济价值加权，不同团队拆单习惯也会影响结果。[BLS Handbook of Methods，Concepts，Labor productivity](https://www.bls.gov/opub/hom/opt/concepts.htm)

**单位成本**　FinOps Foundation 区分资源计价单位与业务结果单位。本技能同时列出每项 AI 投入和含人工的综合成本，分母只取同批 AI 参与的已验收任务。前者需要账单和验收数，后者还需要总人时及综合时薪。这两项都可以在没有历史对照的情况下复算。[FinOps Framework，Unit Economics](https://www.finops.org/framework/capabilities/unit-economics/)

**现金收益**　英国政府效率框架用流程节时举例，人员能处理更多工作时，时间价值可以折算为金额，实际支出却可能维持原水平。技能按本地假设计算等效 ROI，只有用户提供已核实的支出减少额才另算现金净节省。该框架提供分类依据，具体计算见[本技能公式](inputs.md)。[The Government Efficiency Framework，Cash releasing 与 Monetisable non-cash releasing benefits](https://www.gov.uk/government/publications/the-government-efficiency-framework/the-government-efficiency-framework--2)
