# 大公司怎么统计 AI 代码贡献

公开案例覆盖了编辑器采纳、Git 提交和主干合入三个观察点。对 Bitbucket 上报来说，最接近现有 Qwen 流程的是 Meta 的做法。先记录代码来源，等评审和合入完成后，再用最终差异计算有多少 AI 代码留下来。[Meta 研究论文](https://drops.dagstuhl.de/entities/document/10.4230/LIPIcs.ESEM.2026.93)

## 公司内部怎么测

- **Meta 合入归因。** Chattributes 从 IDE 扩展捕捉逐字符的插入、删除、替换及其来源，也跟踪格式化和复制粘贴。系统把归因随提交存成元数据，遇到 rebase 或 amend 时用差异算法迁移归因，再计算进入主干的最终 diff 中有多少修改字节来自 AI。论文还统计含有留存 AI 内容的 diff 块占比。研究的样本来自接入归因的工作流，作者单独说明了编辑器和语言覆盖。[Meta 论文 §2.2–2.3](https://drops.dagstuhl.de/storage/00lipics/lipics-vol394-esem2026/LIPIcs.ESEM.2026.93/LIPIcs.ESEM.2026.93.pdf#page=5)
- **Google 编辑器采纳。** Google Research 对内部行内补全计算 `采纳的 AI 字符 ÷（手动输入字符 + 采纳的 AI 字符）`，分母排除粘贴。2024 年披露的 37% 是建议次数采纳率，50% 是上述字符占比。Alphabet 2025 年财报问答称，超过 30% 的已提交代码涉及采纳 AI 建议。2026 年 Cloud Next 披露 75% 的新增代码由 AI 生成、工程师批准。这两次发言未披露逐行归因规则。[Google Research](https://research.google/blog/ai-in-software-engineering-at-google-progress-and-the-path-ahead/) · [Alphabet 财报电话会](https://abc.xyz/investor/events/event-details/2025/2025-Q1-Earnings-Call/default.aspx) · [Cloud Next 2026](https://blog.google/innovation-and-ai/infrastructure-and-cloud/google-cloud/cloud-next-2026-sundar-pichai/)
- **百度内部测试。** 百度智能云 2023 年披露，Comate 内部测试中，开发者采纳了 30%–50% 的建议代码，Comate 代码占正式新入库代码的 10% 以上。公告未披露入库匹配规则。Comate 企业控制台另有产品口径 `采纳的代码行数 ÷ 代码变更行数`，该页面未定义变更在哪一阶段取数。[百度内部测试公告](https://cloud.baidu.com/news/news_37437e5c-e1fd-4881-bd26-fc4b87214ca5) · [Comate 控制台文档](https://cloud.baidu.com/doc/COMATE/s/Tmjznlabr)

## 企业产品公开了哪些字段

- **腾讯 CodeBuddy。** 文档分别定义 `补全采纳行数 ÷ 补全行数` 和 `工具内 AI 生成行数 ÷ 总新增行数`。总新增行数包括手动编写和 AI 新增，随后删除的行仍算新增，复制或导入超过五行的内容排除在分母之外。[腾讯云研效度量文档](https://www.tencentcloud.com/zh/document/product/1256/80704)
- **Cursor AI Code Tracking。** Cursor 的发布说明介绍了逐提交的企业统计。现行 Grok Build 文档展示了具体机制。客户端保存 AI 行的指纹，在设备上与后续 Git 提交逐行匹配，按提交 SHA 提供 Tab、Agent 的新增和删除行数。格式化可能导致行指纹失配。提交和 PR 上的署名设置与后台统计各自独立。[Cursor 1.4 发布说明](https://prod.cursor.com/changelog/1-4) · [Grok Build 归因文档](https://docs.grok.com/build/agents-window/account/teams/analytics#tracking-ai-code-in-git-commits) · [AI Code Tracking API](https://docs.grok.com/build/agents-window/account/teams/ai-code-tracking-api)
- **GitHub Copilot 和 Amazon Q Developer。** GitHub Copilot 的 `loc_added_sum` 来自 IDE 中采纳、应用或由 agent 写入的行，PR 活动在单独报表中统计。Amazon Q 的功能开发采纳率按 `采纳行数 ÷ 建议行数`，行内补全采纳率按建议次数统计。这些字段能测工具使用和采纳，计算合入量还需要提交或主干的归因证据。[GitHub Copilot 行数口径](https://docs.github.com/en/copilot/reference/copilot-usage-metrics/lines-of-code-metrics) · [GitHub Copilot API 字段](https://docs.github.com/en/enterprise-cloud@latest/copilot/reference/copilot-usage-metrics/metrics-api-fields) · [Amazon Q 仪表盘指标](https://docs.aws.amazon.com/amazonq/latest/qdeveloper-ug/dashboard-metrics-descriptions.html)

## 用在现有 Bitbucket 上报

1. **PR 正文使用当前快照。** 继续标注 PR 最终 diff 中的有效新增总行数、可核实的 AI 新增行和已接入工具。试点的首个版本曾记录 `82 ÷ 789 = 10.4%`，表示当时已确认的 Qwen 新增行占比。其他 707 行未归因，其中包含 Codex 贡献。提交 trailer 提供路径和行号，干净克隆可复算。[试点快照](https://github.com/Philoallandatru/skills/commit/0f4a68f61bc0ae338eb02dff77e56223db361923)
2. **团队月报使用实际合入。** 比较目标分支在这次合入前后的快照，以有效新增行作分母，其中可核验的 AI 行作分子。一次合入内，同一行有多个工具的证据也只计一次。月报将每次合入的分子和分母分别求和后相除。Squash 或 rebase 后，从合入前的 PR 保存并映射归因，匹配不了的行记为来源未确认。[Bitbucket 合入与推送事件](https://support.atlassian.com/bitbucket-cloud/docs/event-payloads/)
3. **评估提效时同时看交付结果。** 可按同类改动观察评审耗时、返工或线上缺陷。Meta 的研究指出，AI 使用集中在哪些模块和变更类型会影响比较结果。Microsoft Research 也指出，把代码行数当生产力目标容易改变开发行为。[Meta 研究论文](https://drops.dagstuhl.de/entities/document/10.4230/LIPIcs.ESEM.2026.93) · [Microsoft Research 2025 报告](https://www.microsoft.com/en-us/research/wp-content/uploads/2025/12/New-Future-Of-Work-Report-2025.pdf#page=62) · [DORA 软件交付指标](https://dora.dev/insights/dora-metrics-history/)
