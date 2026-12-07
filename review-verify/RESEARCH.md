# 设计与题集依据

## 热门 Code Review Skill 的功能取舍

2026-12-06 查阅 skills.sh 和 GitHub。表中的安装计数来自单项 Skill 页面，GitHub 星标属于整个仓库。计数可反映采用情况，效果以同模型对照衡量。

| 参考 | 公开采用信号 | 集成到本地 Skill 的功能 |
| --- | --- | --- |
| Matt Pocock `code-review` | skills.sh 约 976.5K 安装 | 独立检查需求符合度和仓库规则。`--spec` 让 Agent 读取真实需求或规则，并在报告里写清实际违背的行为。仓库规则有具体影响时才进入功能审查。 [安装页](https://www.skills.sh/mattpocock/skills/code-review) · [源码](https://github.com/mattpocock/skills/blob/main/skills/engineering/code-review/SKILL.md) |
| Superpowers `requesting-code-review` | skills.sh 约 303.3K 安装 | 固定 base/head，将 diff、范围和行为约定一并传给新上下文中的审查者。 [安装页](https://www.skills.sh/obra/superpowers/requesting-code-review) · [源码](https://github.com/obra/superpowers/blob/main/skills/requesting-code-review/SKILL.md) |
| Addy Osmani `code-review-and-quality` | skills.sh 约 101.6K 安装 | 采用不同审查视角和发布前质量关卡。将正确性拆解为行为契约、跨模块状态、既有数据兼容和可验证反例，关注可观察结果。 [安装与说明](https://www.skills.sh/addyosmani/agent-skills/code-review-and-quality) |
| wshobson `code-review-excellence` | skills.sh 约 31.9K 安装 | 开源审查清单强调先看背景，再核对正确性、边界、异常和测试。这里把清单改成要求 Agent 具体走一遍输入和代码路径，并用测试缺口定位可能的回归。 [安装与说明](https://www.skills.sh/wshobson/agents/code-review-excellence) |
| Anthropic 官方 `/code-review` | 插件仓库约 49.2K GitHub stars | 并行找问题后交给独立 Agent 逐条复核。工作流根据源码证据和裁决决定发布，协议保留证据不足、重复和驳回。 [官方插件](https://github.com/anthropics/claude-plugins-official/tree/main/plugins/code-review) |
| gstack `/review` | 仓库约 142.6K GitHub stars，单项 skills.sh 约 554 安装 | 采用风险加审和覆盖记录。`--deep` 增加独立反例检查，结果可见每个搜索角色和 PR 已读、未读路径。 [安装页](https://www.skills.sh/garrytan/gstack/review) · [官方说明](https://github.com/garrytan/gstack/blob/main/docs/skills.md#second-model-review-and-red-team) |
| CodeRabbit `code-review` | skills.sh 约 17.7K 安装 | 参考其明确选择审查目标和版本的入口。当前本机 Skill 直接使用用户配置的千问模型。 [安装页](https://www.skills.sh/coderabbitai/skills/code-review) · [维护方说明](https://github.com/coderabbitai/skills#readme) |

这些能力集中在同一个千问原生 Workflow。默认两条发现路径，深审增加第三名独立搜索者。复核前按文件聚合近邻候选，再按根因和单一修复去重。现有 code 与 PR 保留各自的归因规则。当前实现使用同模型的新上下文来交叉检查，覆盖统计以 Agent 实际声明已读的路径为依据，评测保留工具记录以备核对。

## 千问 Code 接入

- 千问 Code 的项目和用户 Skill 支持以斜杠显式调用。项目和用户子 Agent 都可写工具白名单，省略或指定 `model: inherit` 时继承当前会话模型。 [Agent Skills](https://qwenlm.github.io/qwen-code-docs/en/users/features/skills/) · [Subagents](https://qwenlm.github.io/qwen-code-docs/en/users/features/sub-agents/)
- 本机 `0.22.0` 已安装，`workflow` 在启用 `QWEN_CODE_ENABLE_WORKFLOWS=1` 后可用。实测该版本需要 `scriptPath` 位于受信的 `.qwen/workflows` 或用户 workflows 目录。评测从 `stream-json` 的工具回包读取结果，能发现父 Agent 跳过 Workflow 或改写题面。 [Workflow 发布记录](https://qwenlm.github.io/qwen-code-docs/en/blog/updates/weekly-update-2026-06-25/) · [Headless 文档](https://qwenlm.github.io/qwen-code-docs/en/users/features/headless/)
- 本机已有的 mattpocock `code-review` 以固定比较点和相互独立的上下文为基础。千问自带 `/review` 还将 PR diff 切块、锚点校验和证据合并交给 CLI。此处将这两个思路用在两种审查入口上，把发起复核、按 ID 消费裁决和候选上限写入 Workflow 脚本。 [mattpocock Code Review](https://github.com/mattpocock/skills) · [千问 Code Review](https://qwenlm.github.io/qwen-code-docs/en/users/features/code-review/)
- Claude Code Review 使用并行寻找、依据代码复核、去重排序。Chain-of-Verification 的实验显示独立验证在事实问答和生成任务上有价值，弱模型对代码审查的改善幅度单独实测。Kodus 的公开评测提供按搜索 Agent 数比较同一复核流程的参考。 [Claude Code Review](https://code.claude.com/docs/en/code-review) · [CoVe](https://arxiv.org/abs/2309.11495) · [Kodus CodeReviewBench](https://www.codereviewbench.com/)

## 审现有 code

Codit-Bench 有 516 题，来自 39 个开源仓库。题面提供原始缺陷提交、限定的函数调用范围和行为规约。公开 JSONL 包含定位源码快照和工单的信息，原始判分端的根因标注需要维护方提供。本包从 `d1bfc3ccb2c3f241aefd14622840401e695f8683` 取题，使用 Django #30363 和 #30543。两条本地参考答案逐一对照修复差异后记录。 [论文](https://arxiv.org/html/2612.01110v1) · [数据集](https://huggingface.co/datasets/FM-Agent/Codit-Bench) · [#30363 修复](https://github.com/django/django/pull/11206/files) · [#30543 修复](https://github.com/django/django/pull/11551/files)

## 审 PR

GitHub ReviewBench 提供 219 个真实 PR，官方试跑目录含 25 题。当前固定 `86b8fd643e7bbcf41d1cdddd54cc450a420075d1`，选 Kotlin 项目 `jadx-collaboration` 的第 3 号 PR 和 Python 项目 `gimmes` 的第 468 号 PR，按 `correctness`、`reliability` 和 PR 相关范围过滤标注。参考集未穷尽可发现的问题，新增报告经过独立判读后才计作额外真问题或误报。 [GitHub ReviewBench](https://github.com/review-bench/ReviewBench) · [判分方法](https://github.com/review-bench/ReviewBench/blob/main/docs/METHODOLOGY.md#7-scoring)

SWE-PRBench 提供 350 组人工标注的历史 PR 评论，适合检查真实反馈覆盖。其附带研究显示一味增加预输入上下文可能稀释关注点。当前设计用短题面起步，让子 Agent 围绕具体假设按需读调用方。 [SWE-PRBench](https://arxiv.org/abs/2603.26130)

## 补充公开题库

| 题库 | 能力判据 | 采用方式 |
| --- | --- | --- |
| [Defects4J v3.0.1](https://github.com/rjust/defects4j/tree/6d54320e0db5a357f9ab38a8e4d2e5aead7e1c09) | 开发者编写的 Java 缺陷触发测试，官方 `buggy` / `fixed` 两版 | 已接入 `d01`，审旧版 `Lang-1` 的十六进制类型边界。官方可执行验证需 Java 11 和指定时区。 |
| [c-CRAB](https://github.com/c-CRAB-Benchmark/dataset/tree/856dfa3102b8996d168c4f195217b7603e1d1bc6) | 410 个真实 PR 实例。部分标注可通过行为测试验证 | 已接入 `e01`，从 base 和公开补丁重建 Telegram Bot PR。对应测试直接验证 `Update.effective_sender`。扩样时记录判据是运行行为还是检查源码形状。 |
| [SWE-PRBench](https://huggingface.co/datasets/foundry-ai/swe-prbench) | 人工审查意见、不同上下文配置，适合估计对历史审查的覆盖 | 扩展真实 PR 面板。比较上下文配置时保持模型与范围一致。 |
| [KyleSau/reviewbench](https://github.com/KyleSau/reviewbench/tree/71104b4a30010e05dd71cabcf724e006f52408e3/datasets/v1/cases) | 25 份较小的标注 diff，包括 6 份干净 diff | 适合比较短 diff 的误报。需要源码调用链的评估使用完整仓库样本。 |

## 衡量 Skill 的能力增益

1. 给无 Skill 的千问与复核版同一本机模型、源码、题面和只读上下文权限。等待各自返回结果并记录实际耗时。使用 `plain` 对照完整 Skill，使用 `single`、`discover` 和 `verified` 追查增益来自搜索分工还是验证。 [`--json-schema` 接口](https://qwenlm.github.io/qwen-code-docs/en/users/features/structured-output/)
2. 对每条报告按根因、位置、可达输入和可观察后果盲审。源码位置机械校验。优先使用真实触发测试、合入前后差异和明确契约；缺证据的意见保留待定。同一根因只命中一次，较强的额外发现记录为 `extra`。
3. 用 `compare` 在同题同轮上找出新增和丢失的真问题、误报与未决项、覆盖状态及耗时变化。用 `score` 看已知根因召回、精确率区间、干净题误报及完成率。公开标签有覆盖边界，真实额外问题也计入比较。
4. 从逐条记录定位改进点。发现层漏掉已知问题时改搜索视角或上下文，真候选被挡下时查复核证据要求，重复报告优先修同根因合并。每轮记录改动和前后工具轨迹，再复跑原题验证改动。
5. 稳定增益用独立的留出题再检验。小样本按题报告；扩样后按仓库或案例组配对抽样给出区间。观察 code 和 PR 的新命中、丢失、误报和未完成率。把重复试跑的同一题保留在同一组。
