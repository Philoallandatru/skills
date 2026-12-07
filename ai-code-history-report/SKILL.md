---
name: ai-code-history-report
description: 在员工本机补采 OpenCode 和 Qwen Code 历史 AI 写入，核对 Bitbucket 目标分支的 Git 变更并生成个人上报 CSV。用于历史 AI 代码行数、自助补采或提交证据复核。
---

# AI 历史代码统计

用 Git 和已保存的结构化工具记录生成每人每仓库一行的 `report.csv`。`local-evidence.csv` 供本人复核到 commit、文件和行号。

## 执行

1. 确定组织统一的起止日期、Bitbucket 目标分支和仓库 ID，并取得员工编号或企业账号。已给出的参数直接用。默认在当前 Git 仓库工作，用已同步的远端跟踪引用和当前仓库的 `user.email`。同事用过多个 Git 邮箱时，传入其本人使用的全部邮箱。缺少日期或目标分支且无法从上下文确定时，问完必要信息再统计。
2. 在当时运行编码工具的开发环境里执行 [report_history.py](scripts/report_history.py)。使用 Python 3.10+ 和 Git，无需额外 Python 包。传入脚本的绝对路径，另选一个新输出目录。示例中的日期、账号和分支为占位值。

   ```text
   python <skill-directory>/scripts/report_history.py --repo . --target origin/main --from 2026-11-01 --to 2026-11-28 --employee E123 --repo-id PROJECT/repo --out <new-output-directory>
   ```

3. 查看 `report.csv` 的状态和行数。统计以合入后的 Git 新增行为准，工具的实际写入和 Git 变更上下文能够对应才计入已验证 AI 行。其余符合口径的行保留为来源未知。出现浅克隆、会话目录不匹配、采集不全或要用已有导出文件时，按[取数与上报口径](references/reporting.md)处理。
4. 核对 `已验证 AI + 来源未知 = 有效新增`，再把 `report.csv` 的路径交给本人。存在已验证行时，抽查 `local-evidence.csv` 里的一到两个落地位置。向本人说明会话缺失、未匹配或仓库范围变更对结果的影响。报告由员工复核后自行上报。

原始会话由脚本在本地读取。默认上报文件包含计数、统计范围和采集状态。本地明细用于核对，聊天中只需提供汇总与文件路径。
