# 公开 Code Review / PR Review 题集

这套题集把公开评测数据统一成同一种可执行任务：固定仓库快照、固定 patch、固定题面、参考根因和可选干净对照。`bench/benchmark.py` 用同一入口跑本地模型，`bench/scoring.py` 与 `bench/judge.py` 负责判定和聚合。

## 规模

当前冻结版本共 **1252 题**，其中 **656 道 PR 审查**、**596 道代码审计**，覆盖 16 种语言标注、**6227 条参考发现** 和 **138 道干净对照**。统计以 `bench/corpus/catalog.json` 为准，由 `python bench/build_corpus.py` 重新生成。

| 来源 | 模式 | 题数 | 参考发现 | 干净对照 | 语言 | 上游 |
| --- | --- | ---: | ---: | ---: | --- | --- |
| ReviewBench | PR | 219 | 4465 | 2 | 16 种 + mixed | [review-bench/ReviewBench](https://github.com/review-bench/ReviewBench) |
| AACR-Bench v2 | PR | 155 | 944 | 4 | C, C++, C#, Go, Java, JavaScript, PHP, Python, Rust, TypeScript | [alibaba/aacr-bench](https://github.com/alibaba/aacr-bench) |
| SWE-CARE | PR | 282 | 260 | 92 | Python | [inclusionAI/SWE-CARE](https://huggingface.co/datasets/inclusionAI/SWE-CARE) |
| Codit-Bench | code | 516 | 516 个修复区间 | 0 | C, C++, Go, Java, JavaScript, Python, Rust, TypeScript | [FM-Agent/Codit-Bench](https://huggingface.co/datasets/FM-Agent/Codit-Bench) |
| QuixBugs | code | 80 | 42 | 40 | Python | [jkoppel/QuixBugs](https://github.com/jkoppel/QuixBugs) |

四类题分别补不同短板：

| 能力 | 主要来源 | 观察点 |
| --- | --- | --- |
| 真实 PR 回归 | ReviewBench、AACR-Bench | 多文件上下文、真实评审意见、语义匹配 |
| 大体量仓库审计 | Codit-Bench | 调用图 + 行为规格驱动的定位与根因说明 |
| 单点缺陷识别 | QuixBugs | 一行级算法错误，检查定位精度 |
| 幻觉与无效报告 | QuixBugs 正确版、SWE-CARE 低信号 PR、AACR 负样本 | 空参考集上的误报率 |

## 每个 case 的形态

`bench/corpus/model.py` 定义统一的 `Case`：

| 字段 | 含义 |
| --- | --- |
| `id` | 稳定题号，例如 `rb001`、`ac024`、`swc050`、`cd012`、`qb003` |
| `source` / `mode` / `language` / `category` / `difficulty` | 选择与分组维度 |
| `repo` / `base` / `head` / `pr` | 固定快照和 PR 身份 |
| `clean` | 是否作为干净对照 |
| `reference` | 参考根因，`{id, file, start, end, cause}` |
| `prepare(root)` | 把源码、patch 和请求对象写入临时目录 |

评测时 `prepare` 返回统一请求对象：

```json
{"mode": "pr", "diff": "review.patch", "base": "<sha>", "head": "<sha>", "brief": "...", "changed_paths": ["src/a.py"]}
```

`code` 模式返回 `{"mode": "code", "paths": ["src/a.py"], "brief": "..."}`。答案、参考根因和上游修复信息不会写进被测仓库，评测侧只在 `gold.json` 中保留。

## 仓库物化

大多数 PR 来自中小型仓库，也有 ClickHouse、FreeCAD 这类巨型仓库。整包下载既慢又会在 Windows 上遇到非法路径（文件名含冒号）。本实现使用按 commit 缓存的部分克隆：

1. `git init --bare` + `fetch --depth=1 --filter=blob:none <sha>` 只取提交和树对象。
2. `git ls-tree -r -z` 建立仓库文件索引，写入 `.review-context/index.json`。
3. `git cat-file --batch` 只取本题需要的 blob，逐个写入目标路径。

分叉提交在上游仓库取不到时，自动回退到 `refs/pull/<n>/head`，并在 `.review-context/index.json` 记录实际快照 SHA。这样既不下载无关文件，也不会因仓库里存在非法路径而整体失败。

缓存分布在 `bench/.cache/`：`git/` 放裸仓库、`*.diff` 放 patch、`codit-gold/` 放修复区间、`swecare-*-select-*.json` 放筛选后的元数据、`judge/` 放自动判定结果。

## 选择与运行

先做离线校验，确认快照可取、patch 是 unified diff、参考行号落在实际文件内：

```powershell
python bench/benchmark.py check --suite smoke
python bench/benchmark.py check --suite core --limit 20
python bench/benchmark.py check --case rb001 --case ac024 --case swc050 --case cd012 --case qb003
```

正式评测：

```powershell
python bench/benchmark.py run --suite smoke --out runs/corpus-smoke
python bench/benchmark.py run --suite core --limit 100 --out runs/corpus-core
python bench/benchmark.py run --suite corpus --source quixbugs --out runs/quixbugs-all
python bench/benchmark.py run --case rb001 --case cd012 --strategy plain --strategy deep --out runs/spot
```

可用筛选参数：

| 参数 | 说明 |
| --- | --- |
| `--suite local\|public\|corpus\|core\|smoke\|full` | 本地题、旧公开题、全量、平衡 100 题、每来源一题、本地+公开 |
| `--source` | `reviewbench`、`aacr`、`swcare`、`codit`、`quixbugs` |
| `--language` | 例如 `Python`、`Go`、`TypeScript` |
| `--category` | `correctness`、`security`、`code-audit`、`algorithmic`、`quality` |
| `--difficulty` | 各来源原始难度标签，另有 `easy/medium/hard` |
| `--mode` | `code` 或 `pr` |
| `--clean only\|exclude` | 只跑干净对照，或排除干净对照 |
| `--max-gold N` | 限制参考发现数量，适合快速回归 |
| `--limit N` / `--seed N` | 平衡抽样与可复现随机种子 |

`core` 采用两级平衡：先给每个来源固定配额，再在来源内按语言、难度和干净对照分层抽样。默认 100 题时每个来源 20 题，约 14% 为干净对照。不同来源的金标准风格差异很大，跨来源聚合时建议同时看总分和 `--by source` 分项。

## 评分

```powershell
python bench/scoring.py prepare runs/corpus-core --out runs/corpus-core/judgments.json
python bench/judge.py runs/corpus-core/judgments.json --out runs/corpus-core/judgments-judged.json
python bench/scoring.py score runs/corpus-core --judgments runs/corpus-core/judgments-judged.json
python bench/scoring.py score runs/corpus-core --judgments runs/corpus-core/judgments-judged.json --by source
python bench/scoring.py score runs/corpus-core --judgments runs/corpus-core/judgments-judged.json --by language
```

`bench/judge.py` 只调用本机回环模型，把候选与参考根因按根因语义匹配，输出四类标签：

| 标签 | 条件 |
| --- | --- |
| `gold:<id>` | 与某条参考根因同一根因 |
| `extra` | 有代码证据、但参考集未收录的真实缺陷 |
| `false` | 被代码推翻、空泛或纯风格意见 |
| `unresolved` | 提供的代码片段不足以确认或否定 |

判定时提示词会附上引用位置附近的源码与 patch 片段。`run` 会把每个候选的上下文写入 `context.json`，`scoring.py prepare` 再合并进判分包，因此判定过程可以离线复核。

评分字段：

| 字段 | 含义 |
| --- | --- |
| `known_gold_recall` | 命中参考根因 / 全部参考根因 |
| `recall_at_8` | 在每题最多 8 条报告的预算下计算召回，避免超大 PR 的几十条参考拖低分数 |
| `precision_lower` / `precision_upper` | `unresolved` 全部算错、全部算对两种边界 |
| `clean_false_alarm_lower` / `_upper` | 干净对照上的误报率区间 |
| `valid_candidates_withheld` | 复核阶段误杀的真实候选 |
| `duplicate_candidates_merged` | 复核合并的同根因候选 |

## 已知限制

- 参考集不等于完整缺陷集。ReviewBench 和 SWE-CARE 的评审意见有覆盖缺口，因此 `extra` 表示“参考集未收录但代码支持”，不能直接算作误报。
- SWE-CARE 的 92 道干净对照由“缺陷类 PR 中没有可判定评论”推导，属于低信号对照，不等同于人工确认无缺陷。
- AACR 负样本中只有 4 个 PR 不在 v1 正样本集合内，因此只能贡献少量干净对照。
- ReviewBench 的部分行号与当前快照存在漂移，`prepare` 会把越界行号收敛到文件末尾；改动的文件集合和根因描述仍来自原始金标准。
- Codit-Bench 的参考区间由修复 PR 反向映射得到，跟 `graph_spec` 指向的函数可能存在一对多关系；判定以文件与行区间为主，`cause` 附带被删除的代码片段。
- 语言分布偏 Python（约 60%），主要来自 SWE-CARE 与 Codit-Bench 的 Python 仓库。跨语言结论应使用 `--language` 分项，或使用 `core` 平衡集。

## 复现

所有上游数据都固定在代码中的 commit 或 dataset revision。首次运行会下载到 `bench/.cache/`，之后离线复用。重新生成目录：

```powershell
python bench/build_corpus.py
python bench/benchmark.py check --suite smoke
```

`bench/corpus/catalog.json` 只保存题号、来源、模式、语言、难度、仓库和参考条数，不保存答案正文，方便评审和版本对比。
