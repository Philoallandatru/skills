# 分场景核算指南

一行对应一个已验收的独立成果。主场景由验收人最终要拿到的东西决定。使用 OpenCode、千问、Jira 或 Confluence 的次数仅用于追溯。先写清交付范围、难度、验收条件和质量观察期，再比较工时。

## 九类成果如何入账

| 场景与取值 | 验收单位 | 可复核的证据和质量问题 | 对照时应对齐的工作量 |
| --- | --- | --- | --- |
| 文档撰写 `doc` | 一份定稿 | 评审通过的版本。错引、关键事实或要求遗漏记缺陷 | 新写或改写、来源数量、领域、评审深度 |
| 图表制作 `chart` | 一张独立交付的图 | 数据快照、计算口径与图稿。数值、单位、轴和图例可复算 | 数据清洗、来源数、图形类型、交互要求 |
| PPT 制作 `ppt` | 一套演示稿 | 验收版及评审意见。论证、引用、可读性和播放检查 | 现成材料排版或从零研究、受众、图表密度、页数区间 |
| 页面创建 `web` | 一个可验收页面 | 预览地址或构建号。核心操作、错误态、不同尺寸、键盘可用性 | 静态展示或表单、交互状态、接口数、复用组件程度 |
| Confluence `confluence` | 一篇独立知识页 | 页面 ID、验收版本、读者权限。链接失效、内容过期或关键流程缺失 | 新建或实质更新、依赖页面、协作与权限范围 |
| Jira 分析 `jira` | 一份采纳的分析结论 | 查询条件、时间截点、工单范围和被采纳的处置建议。漏项、错分或数据错误 | 同类分析、有效工单量级、字段和跨项目关联难度 |
| Log 分析 `log` | 一个经复核的排障结论 | 事件号、时间窗、证据链和验证结果。误判、遗漏关键证据或结论被推翻 | 服务数量、事件严重度、已知故障或首次排查 |
| 工具制作 `tool` | 一个验收工具或独立版本 | 版本、测试样例和使用者验收。结果错误、异常处理失败 | 输入输出、集成数量、异常分支、部署维护范围 |
| 代码实现 `code` | 一项验收变更 | 需求或缺陷编号、测试和交付记录。回归或验收后发现的功能问题 | 同类功能或修复、风险、依赖、测试范围 |

以上为本技能的默认管理口径。自定义场景在 `scenario` 填同一名称，单位为“项”。需要拆开初稿与改写、静态与交互页面等工作时，可用不同 `complexity` 标签（如“新写-标准”“改写-标准”），或分表比较。标签只分组，没有固定倍数。

### 混合成果处理

- 一份 PPT 内 8 张图、导出 PDF、发布到 Confluence，评审只验收演示稿时计 1 套 PPT，所有制图和发布人时计入该套。
- 一次 Jira 分析读取 200 张工单，形成一份被采纳的优先级建议时计 1 份分析结论。工单数保留在证据里作为规模信息。读日志、写工单和发布总结共同服务同一次排障时，计 1 个排障结论。
- 若两个成果分别验收，使用不同任务编号，按实耗拆分共享工作。两条记录的工时、基准与费用合计应与原始记录相符。同项目同任务编号重复时脚本报错。不同编号指向同一成果时，填报者先按验收凭证合并。
- 验收前多轮改稿仍计一次，返工时间并入实际人时。已知失败、废弃方案和重试成本归入相关交付。没有对应验收项的工作量另记期间开销，避免把已验收样本外推到整个人员或部门。

## 录入与自动核算

```text
REPORT template --layout scenarios --out tasks.csv
REPORT scenarios --period last-month --tasks tasks.csv --rate 150 --out scenarios.md
REPORT scenarios --period last-month --tasks tasks.csv --scenario jira --baseline-tasks prior.csv --rate 150
REPORT scenarios --scenario ppt --accepted 10 --hours 50 45 --rate 150 --cost 600
```

`REPORT` 是 [技能入口](../SKILL.md) 中的 Python 命令。具体统计区间按用户要求传入。只有汇总数时，`--accepted` 是同类 AI 参与且已验收的成果数量，`--hours` 输入该批基准和实际总人时。没有基准可用 `--actual-hours`。示例数字仅演示输入方式。

沿用[验收表原有字段](inputs.md)，场景模板新增以下可选列。

| 字段 | 填法 |
| --- | --- |
| `scenario` | 上表简码或中文名称。留空时匹配原 `kind`，未识别的类型按原名分组 |
| `complexity` | 团队事先定义的作业类型和难度。空白显示“未分级”，跳过自动匹配 |
| `ai_cost` | 分摊到本任务的实际 AI 投入（元）。明确免费填 0，未知留空。与整期 `--cost` 二选一 |
| `evidence` | 本地凭证索引，如评审号、版本、事件号或验收单号。报表只计已填数量 |
| `baseline_source` | 对照记录编号、历史样本批次或估算来源。脚本仅统计已填写索引，正式上报前复核 |

**工时。** 实际人时合计所有参与者的澄清、提示、编辑、复核、验收、返工和阻塞等待。多人并行按每个人投入计时。工具后台运行期间人员可处理其他工作的时间不计入。单独记录可比基准的人时，缺失留空。估算与实测数据应在来源中标明。

**历史基准。** 可选 `--baseline-tasks` 使用相同格式，取统计期起始日前、项目与主场景和难度一致、`tool=none` 且有实际工时的记录，排除本次任务编号。用中位数补齐缺失基准，保留已有基准。默认 5 条是可调整的操作阈值（`--min-samples`），不代表统计显著性。历史表应预先限定相同口径和可比时期。多组对照仅按项目、场景、难度匹配，`kind` 只在场景留空时用于识别场景。历史差值属于估算，不能据此断言 AI 的因果效果。

**质量。** `reworked=1` 指因未达到约定标准而返修，`defect=1` 指在统一观察期内发现质量问题。正常需求变更不自动算返工。0 为已观察且未发生，空白为未知。报告同时列出各自的已观察数。只登记 AI 任务时，参与率仅描述样本。

**汇总。** 每单位人时与每百人时产出只在同场景同难度、实际人时齐全时计算。工具筛选前默认包含纯人工验收项。AI 单位综合成本只含 AI 任务的实际人工成本及对应 AI 费用。AI 工时降幅 = 已配对 AI 任务的总节约人时 ÷ 对应基准总人时；跨组汇总直接加总分子分母，保留负值。多组只有总账单时仅算整体收益。逐项费用缺失或工时配对不完整时，停止计算对应范围的等效 ROI。单位成本在实际人时、综合时薪和费用齐全时仍可算。统计口径见[核算公式](inputs.md)。

## 工具上线后的重复使用

```text
REPORT template --layout reuse --out runs.csv
REPORT reuse --period last-month --reuse runs.csv --rate 150
REPORT scenarios --period last-month --tasks tasks.csv --reuse runs.csv --rate 150
```

`date,project,tool_id` 每日每项目每工具一行。同一工具重复上报当天数据会报错。记录当日确实替代人工的成功次数 `successful_runs`，原人工与现人工平均分钟数 `manual_minutes,assisted_minutes`，当日维护、失败及异常处理总人时 `maintenance_hours`，运行费用元 `running_cost`。无维护或无费用填 0。未核实的运行费用留空。调用、重试、演示和未使用结果不能直接折算为人工替代次数。

运行净节约人时 = Σ[成功次数 × (原人工分钟 − 现人工分钟) ÷ 60 − 当日维护人时]。运行等效净收益 = 运行净节约人时 × 综合时薪 − 运行费用合计。示例中，120 次有效替代、原来每次 6 分钟、现在 2 分钟、维护 2 人时，运行净节约 6 人时。

工具制作按开发阶段的基准与实际人时计一次。运行收益属于自动化复用价值，其中可能包含非 AI 因素。该项单列，不并入 AI 制作 ROI。若下游日志分析任务已记录相同的节约时间，避免再次累加。评估整个工具的回本情况还需要初始开发、部署及其他一次性投入。

## 依据与适用范围

- Noy 和 Zhang 在 453 名专业人士的随机写作实验中同时观察任务耗时和作品质量。Dell’Acqua 等在 758 名顾问参与的研究中观察到 AI 在不同任务上的表现有差异。本技能据此分别核算和观察质量，九种单位与阈值由本地管理口径定义。[Science 写作研究](https://pubmed.ncbi.nlm.nih.gov/37440646/) · [哈佛商学院研究说明](https://aiinstitute.hbs.edu/navigating-the-jagged-technological-frontier/)
- 图表的来源和可读性、演示稿的阅读顺序、网页的键盘操作可作为验收检查项。[英国政府图表清单](https://analysisfunction.civilservice.gov.uk/policy-store/charts-a-checklist/) · [Microsoft PowerPoint 指南](https://support.microsoft.com/en-us/accessibility/powerpoint/make-your-powerpoint-presentations-accessible-to-people-with-disabilities) · [W3C WAI 初查](https://www.w3.org/WAI/test-evaluate/preliminary/)
- 页面版本、工单历史能追溯变化。是否验收、实际人工投入和建议是否被采纳需要独立凭证。技能读取提供的记录，未连接企业站点。[Confluence 页面历史](https://support.atlassian.com/confluence-cloud/docs/view-a-page/) · [Jira 工单活动](https://support.atlassian.com/jira-software-cloud/docs/what-are-the-different-types-of-activity-on-an-issue/)
- 排障按事件、影响、根因和后续行动核对。自动化复用按重复劳动和维护投入核对。[Google SRE 事故复盘](https://sre.google/sre-book/postmortem-culture/) · [Google SRE 消减重复劳动](https://sre.google/workbook/eliminating-toil/) · [代码和经济收益研究依据](evidence.md)
