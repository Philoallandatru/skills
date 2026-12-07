# 千问 Code 复核式代码审查

`/review-verify` 支持审现有代码和审 PR。两种模式共用同一套证据要求，入口分别确定模块范围和 PR 比较基线。审查结果返回到当前会话。

## 调用

跨项目调用时，在目标仓库根目录用下面的启动器打开独立千问 Code 会话。启动器默认读取 Basalt `http://127.0.0.1:8080/v1/models`，自动选择唯一模型。审查和评测只接受本机回环接口，主 Agent 和子 Agent 均通过该接口推理。

```powershell
python "$env:USERPROFILE/.qwen/skills/review-verify/scripts/local_runtime.py"
```

```text
/review-verify code src/billing
/review-verify pr origin/main HEAD
/review-verify pr https://github.com/OWNER/REPO/pull/123
/review-verify code src/billing --spec docs/billing.md --deep
/review-verify pr origin/main HEAD --spec docs/migration.md --deep
```

- 审 code 时可给文件、目录和行为要求。发现阶段读取范围内的实现，也可追到相关调用方和测试。
- 审 PR 时在 HEAD 对应 PR 源提交的干净 checkout 内运行。脚本固定 `merge-base` 和 head，保留一份临时 diff，并建立改动文本文件清单。GitHub PR 编号或 URL 还需要 `gh` 和本地对应提交。Bitbucket 等平台可直接用本地 base/head refs。
- `--spec` 指定当前仓库里的需求、接口契约或适用规则。`--deep` 增派独立 Agent，沿代码或变更找边界、回归反例和既有数据兼容问题。
- 千问可能提示批准 Workflow。核对路径是 `workflows/review-verify-run.js`。子 Agent 继承主会话的本机模型，可用读取、搜索和文件匹配工具。
- 启动器使用兼容的 Qwen Code 0.22.0 和 Node.js 22.15 或更新版本。它只在独立进程内关闭总审查、子 Agent、无进展和模型响应的时钟上限，继续支持 `Ctrl+C`。Qwen Code 安装文件保持原样。

## 工作方式

1. 两个独立搜索分别检查行为契约、边界和状态、集成路径。深审增加一次独立反例搜索。每个搜索角色最多给四条候选，附带输入或状态、实际结果、预期结果与代码位置。
2. 有候选时，Workflow 把候选按至多三条一组交给新上下文中的复核 Agent，并优先把同一文件附近的候选放在同一组。复核者反查守卫、调用方、测试和 PR diff，逐条给出裁决并合并同根因候选。证据不足保留在裁决记录中，工具故障和关键资料缺失会记为覆盖缺口。
3. 原生 Workflow 按候选 ID 汇总，只把有完整证据的确认项列为正式发现。`incomplete` 保留已经确认的发现并说明其余覆盖缺口。每个发现视角记录已审路径，PR 对照清单列出未读的改动文本文件。

## 题集

题集分成三层：

| 层 | 规模 | 内容 |
| --- | ---: | --- |
| 本地配对题 | 12 | 6 组同一模块的缺陷版与干净版，带私有行为探针 |
| 旧公开样本 | 6 | Codit-Bench、Defects4J、ReviewBench、c-CRAB 的定点样本 |
| 公开综合题集 | 1252 | ReviewBench、AACR-Bench、SWE-CARE、Codit-Bench、QuixBugs |

公开综合题集有 656 道 PR 审查、596 道代码审计、16 种语言标注、6227 条参考发现和 138 道干净对照。每个 case 固定仓库 SHA、patch、题面、参考根因和干净标记。

| 来源 | 模式 | 题数 | 参考发现 | 干净对照 |
| --- | --- | ---: | ---: | ---: |
| ReviewBench | PR | 219 | 4465 | 2 |
| AACR-Bench v2 | PR | 155 | 944 | 4 |
| SWE-CARE | PR | 282 | 260 | 92 |
| Codit-Bench | code | 516 | 516 个修复区间 | 0 |
| QuixBugs | code | 80 | 42 | 40 |

本地每组的两版一起进入开发集或留出集。`dev` 有 8 题，`holdout` 有 4 题。源码快照和题面进入每次新会话，探针、答案和 Git 历史留在评测侧。公开样本按固定版本下载，容易受训练数据记忆影响。详细数据来源、物化方式、筛选规则和限制见 [公开题集说明](bench/corpus/README.md)。

```powershell
python bench/benchmark.py check
python bench/benchmark.py check --suite public
python bench/benchmark.py check --suite smoke
python bench/benchmark.py run --suite core --limit 100 --out runs/corpus-core
python bench/smoke.py --out runs/cli-smoke
```

`check` 实际执行本地题的私有探针并核对公开题源码和参考位置。`smoke` 通过本地脚本化接口验证真实千问 CLI 的子 Agent 调用和筛选逻辑。

公开题集支持按来源、语言、类别、难度、模式和干净对照筛选：

```powershell
python bench/benchmark.py run --suite corpus --source quixbugs --out runs/quixbugs-all
python bench/benchmark.py run --suite corpus --mode pr --language Go --clean exclude --out runs/go-pr
python bench/benchmark.py run --case rb001 --case cd012 --strategy plain --strategy deep --out runs/spot
python bench/build_corpus.py
```

## 跑目标模型

默认评测使用 Basalt 交接中的 `http://127.0.0.1:8080/v1`。服务公开多个模型时用 `--model` 指定 ID。其它本机端口用 `--base-url`，需要授权的本机服务用 `--key-env` 指定密钥变量名。评测等待审查完成并记录实际耗时。仓库无需安装 Python 依赖，建议 Python 3.11 或更高版本。

```powershell
python bench/benchmark.py run --split dev --out runs/model-dev-v1
python bench/scoring.py prepare runs/model-dev-v1 --out runs/model-dev-v1/judgments.json
python bench/scoring.py score runs/model-dev-v1 --judgments runs/model-dev-v1/judgments.json
python bench/scoring.py compare runs/model-dev-v1 runs/model-dev-v1 --before-judgments runs/model-dev-v1/judgments.json --after-judgments runs/model-dev-v1/judgments.json
```

默认每题跑四条路径。

- `plain` 用同一千问模型和题面直接审查，给定相同的只读源码工具和报告字段。
- `single` 只有一条搜索路径。
- `discover` 增加第二条独立搜索路径。
- `verified` 在双搜索后增加逐条复核。

可额外指定 `--strategy deep` 比较增加反例搜索的效果。

可用 `--case a01b --case p01b --strategy verified` 做接入测试。用 `--repeat 3` 观察波动，用 `--split holdout` 查看留出题，用 `--suite public` 运行公开样本。每次需指定新输出目录。记录包含 CLI 版本、本机模型接口、Skill 和评测器文件哈希、工具事件、候选、复核裁决、正式发现和耗时。启动器会找本机兼容的 Qwen Code 安装，也可用 `--qwen-entry` 指定该版本 `cli-entry.js`。

### 判分

`prepare` 输出不显示策略的逐条判分文件。审判者可复查题目源码与 diff，按根因、触发条件和影响核对定位。给同一缺陷的重复报告使用同一标签。

公开题集可以用本机模型自动判定，判定时附上引用位置附近的源码和 patch 片段：

```powershell
python bench/scoring.py prepare runs/corpus-core --out runs/corpus-core/judgments.json
python bench/judge.py runs/corpus-core/judgments.json --out runs/corpus-core/judgments-judged.json
python bench/scoring.py score runs/corpus-core --judgments runs/corpus-core/judgments-judged.json --by source
```

| `label` | 条件 |
| --- | --- |
| `gold:G1` | 命中指定编号的参考根因 |
| `extra:short-id` | 有独立证据的额外真实问题，`short-id` 在同一题中标识根因 |
| `false` | 代码或行为契约推翻该报告 |
| `unresolved` | 证据不足，保留待判 |

`score` 按 code/PR、来源、语言、难度和策略分别给出已知根因召回率、`recall_at_8`、精确率区间、干净题误报率区间和中位耗时。重复报告单独统计并计入报告噪声。无效源码位置直接计为误报，未完成的调用计入完成率和召回分母。`--stage candidates` 可查看候选层，诊断真缺陷发生在搜索漏报还是复核误杀。`--by source|language|difficulty` 用于分项。详细选型见 [研究记录](RESEARCH.md)。

本机模型的对照数据和逐题发现见 [实测记录](RESULTS.md)。
