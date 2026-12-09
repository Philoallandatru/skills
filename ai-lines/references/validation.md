# AI 代码统计验收记录

## 客户端与技能矩阵

| 被测路径 | 执行环境 | 验收项 |
| --- | --- | --- |
| OpenCode | 本机 OpenCode V1.15.5，独立测试数据库、回环地址的固定模型响应 | 真实 `write`、`edit` 工具执行，安装插件后产生提交回执，数据库盘点，CLI 导出，历史补审，干净克隆复算 squash，远端可见提交归档 |
| Qwen Code | 本机 Qwen Code 0.22.0，独立配置和回环模型 | 真实 `write_file`、成功钩子、commit 回执、JSONL 盘点、个人历史入库导出 |
| `ai-lines` | 临时 Git 仓库、独立 Git 远端和真实 GitHub 仓库只读复算 | 同一测试连续执行 15 次代码提交，另测合并、squash、rebase、原 PR 映射、重复 CSV、日期边界、目录归档 |
| `ai-code-history-report` | 真实 Git 合并与两个客户端的结构化导出样本 | 同一提交 5 行新增中确认 4 行 AI，按 Git 作者核对，输出可回查的入库 SHA、源 SHA、文件、行号 |
| `ai-code-usage-tracking` | 本地 Git Notes 远端和 Bitbucket 两种事件样本 | 客户端生成回执、推送 Notes、统计端拉取、合入复算、重复通知仅合并成一次入库、周期 CSV 一致 |
| `ai-impact` | 同周期代码和任务 CSV、两种用量记录的本地夹具 | JSON、CSV、Markdown、任务模板、分支/贡献数据入口、两种工具 Token 汇总、验收、返工、工时和 ROI |
| 离线 HTML 报表 | Chrome 桌面浏览器打开生成的两种真实归档 | 标题、可读关键指标、内置 CSV/JSON 链接以及横向页面宽度 |

回环模型只提供确定性的工具调用参数。文件修改、会话保存、插件、Git 钩子、Git commit、Git Notes 和复算由真实程序执行。GitHub 测试另对 `Philoallandatru/skills` 读取已合入 PR。Bitbucket 事件接收器使用对应的事件形状，团队生产账户及 Webhook 配置属于部署验收。

## 十五次提交的验收

| 序号 | 提交情况 | 有效新增 | 已确认 AI |
| --- | --- | ---: | ---: |
| 1 | AI 新建源码文件 | 2 | 2 |
| 2 | 人工新增 | 1 | 0 |
| 3 | AI 写入后只暂存一行 | 1 | 1 |
| 4 | 剩余行随后暂存 | 1 | 1 |
| 5 | AI 替换旧行 | 1 | 1 |
| 6 | AI 写入后人工再改 | 1 | 0 |
| 7 | 源码有变更，缺少工具写入证据 | 1 | 0 |
| 8 | Markdown 文档新增 | 0 | 0 |
| 9 | 纯文件重命名 | 0 | 0 |
| 10 | 源码扩展名下的二进制内容 | 0 | 0 |
| 11 | 只有空行 | 0 | 0 |
| 12 | 工具结果包含人工修改 | 1 | 0 |
| 13 | 跳过提交钩子 | 1 | 0 |
| 14 | 写入失败的事件 | 1 | 0 |
| 15 | OpenCode 前后事件形成回执 | 1 | 1 |

之后把同一组提交推到本地远端的两个分支，检查归档只计 15 个唯一 SHA，并和逐次提交的结果核对总数。

## 复验方式

```powershell
$env:AI_LINES_TEST_CLIENTS = 'opencode,qwen'
python -X utf8 -B -m unittest discover -s tests -v
```

省略 `AI_LINES_TEST_CLIENTS` 会跳过需要本机安装两个客户端的测试。复验使用本机安装版本，不要求外部模型密钥。可单独设置 `opencode` 或 `qwen` 复现单客户端。两款客户端都请求测试进程内的回环 API。

实际 GitHub 与本机储存复验可分别运行以下两类命令。

```powershell
ai-lines report --from 2026-12-07 --to 2026-12-07 --out-root D:/TeamReports
ai-lines inventory --all --out-root D:/TeamReports
```

## 验收发现

- 单靠 OpenCode CLI 枚举时，本机返回空列表，而数据库保留了 6 条会话。盘点现在能优先用只读 SQLite 扫到这些会话，CLI 导出留作回退。
- Windows 的短路径和完整路径可能指向同一工作副本。测试和归档按解析后的绝对路径校验归属。
- 批量补采不能依靠个人汇总 CSV 去重。用真实入库位置交叉核对后，Git 回执与历史逐行 CSV 的交集只有一次贡献。
- 夜间合入按北京时间而非 UTC 日期归期。交接跨日时按 PR 的合入时间筛选，提交报表以提交者时间筛选。
