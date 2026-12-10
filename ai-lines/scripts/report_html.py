"""Render standalone, readable reports with HTML-escaped user data."""

from html import escape

CSS = """
:root{color-scheme:light;--ink:#142d32;--muted:#496165;--line:#cddbd8;--paper:#fff;
  font-family:"Microsoft YaHei UI","PingFang SC","Noto Sans CJK SC",sans-serif;
  color:var(--ink);background:#eef4f1}
*{box-sizing:border-box} body{margin:0;line-height:1.6}
header{background:#123a3a;color:#f6fffa;padding:44px 0 38px}
.wrap{width:min(calc(100% - 32px),1040px);margin-inline:auto}
h1{font:700 clamp(2rem,5vw,3rem)/1.25 Cambria,"Songti SC",SimSun,serif;margin:0 0 .45em}
h2{margin:0 0 .5em;font-size:1.3rem} p{margin:0 0 .75em}
header p{color:#c3e4dc;margin:0;overflow-wrap:anywhere}
main{padding-block:24px}
section{margin-bottom:18px;background:var(--paper);border:1px solid var(--line);
  border-radius:10px;padding:22px}
.metrics{margin:0;display:grid;grid-template-columns:repeat(auto-fit,minmax(min(100%,160px),1fr));gap:12px}
.metrics div{background:#e7f2ee;border-radius:6px;padding:12px 16px}
.metrics dt{color:#355356;font-size:.9rem}
.metrics dd{margin:2px 0 0;font-size:1.5rem;font-weight:700;font-variant-numeric:tabular-nums}
.note{color:var(--muted);font-size:.9rem}
.table-wrap{overflow-x:auto}
table{width:100%;border-collapse:collapse;font-size:.9rem}
th,td{padding:10px 12px;border-bottom:1px solid var(--line);text-align:left;vertical-align:top}
th{background:#e7f2ee} tr:nth-child(even) td{background:#f5f9f7}
td{overflow-wrap:anywhere} td.num{font-variant-numeric:tabular-nums;white-space:nowrap}
a{color:#125b50;text-underline-offset:.2em}
.downloads{display:flex;flex-wrap:wrap;gap:.45rem 1.25rem;margin:0 0 18px}
"""


def cell(item):
    if item is None or item == "":
        return "—"
    if isinstance(item, bool):
        return "是" if item else "—"
    if isinstance(item, int):
        return f"{item:,}"
    return escape(str(item))


def html_document(title, meta, sections):
    body = "".join(sections)
    return (f'<!doctype html><html lang="zh-CN"><head><meta charset="utf-8">'
            f'<meta name="viewport" content="width=device-width, initial-scale=1">'
            f'<link rel="icon" href="data:,"><title>{escape(title)}</title><style>{CSS}</style></head>'
            f'<body><header><div class="wrap"><h1>{escape(title)}</h1><p>{escape(meta)}</p></div></header>'
            f'<main class="wrap">{body}</main></body></html>').encode("utf-8")


def section(title, content, note=""):
    description = f'<p class="note">{escape(note)}</p>' if note else ""
    return f"<section><h2>{escape(title)}</h2>{description}{content}</section>"


def downloads(files):
    links = "".join(f'<a href="{escape(path, quote=True)}">{escape(label)}</a>' for path, label in files)
    return f'<nav class="downloads" aria-label="下载明细">{links}</nav>'


def metrics(values):
    return '<dl class="metrics">' + "".join(
        f"<div><dt>{escape(label)}</dt><dd>{cell(number)}</dd></div>" for label, number in values
    ) + "</dl>"


def table(columns, rows):
    header = "".join(f'<th scope="col">{escape(label)}</th>' for _, label in columns)
    body = []
    for row in rows:
        columns_html = []
        for key, _ in columns:
            item = row.get(key)
            number = ' class="num"' if isinstance(item, int) else ""
            columns_html.append(f"<td{number}>{cell(item)}</td>")
        body.append(f"<tr>{''.join(columns_html)}</tr>")
    if not body:
        return '<p class="note">当前范围没有匹配记录。</p>'
    return (f'<div class="table-wrap"><table><thead><tr>{header}</tr></thead>'
            f'<tbody>{"".join(body)}</tbody></table></div>')


def inventory_html(data, rows):
    labels = (
        ("sessions_read", "已读会话"), ("sessions_with_writes", "有写入的会话"),
        ("write_events", "成功写入次数"), ("unmeasured_write_events", "缺少逐行内容的写入"),
        ("files_touched", "涉及文件"),
        ("files_created", "确认新建文件"), ("source_files_touched", "涉及源码文件"),
        ("source_files_created", "确认新建源码文件"),
        ("source_added_lines", "累计新增源码行"), ("source_removed_lines", "累计删除源码行"),
    )
    sections = [downloads([("files.csv", "文件 CSV"), ("report.json", "JSON 清单")]),
        section("会话写入概况", metrics((label, data["metrics"][key]) for key, label in labels),
                "行数按成功写入事件累积，覆盖尚未提交的改动。重复编辑同一行会产生多次写入。"),
        section("文件明细", table([("file", "文件"), ("confirmed_created", "确认新建"), ("is_source", "源码"),
                                   ("write_events", "写入"), ("added_lines", "新增"),
                                   ("removed_lines", "删除"), ("tools", "工具")], rows)),
    ]
    if data["gaps"]:
        sections.append(section("扫描发现的证据缺口", table([("issue", "状态"), ("count", "次数")],
                                [{"issue": key, "count": count} for key, count in sorted(data["gaps"].items())]),
                                "缺口为本次扫描整体结果，部分记录可能没有可统计的逐行证据。"))
    return html_document("本地 AI 写入盘点", f'{data["repository"]} · {data["period"]}', sections)


def outcome_html(data, commits, landings):
    summary_note = "同一行可先出现在提交中再出现在入库中，各阶段分别解读。"
    if data["status"] == "partial":
        summary_note += "入库数据为可复算的部分，待核对 PR 见下方明细。"
    data_files = [("commits.csv", "提交 CSV"), ("report.json", "JSON 清单")]
    if data["landing_status"] != "not_requested":
        data_files.insert(1, ("landed.csv", "入库 CSV"))
    sections = [downloads(data_files),
        section("各阶段的代码量", table(
            [("scope", "统计阶段"), ("units", "记录数"), ("eligible_added_lines", "有效新增"),
             ("verified_ai_added_lines", "已确认 AI"), ("unknown_source_added_lines", "来源未确认"),
             ("share", "已确认占比")], data["stages"]),
            summary_note),
        section("Git 提交明细", table([("sha", "提交"), ("committed_at", "提交时间"),
                                    ("eligible_added_lines", "有效新增"),
                                    ("verified_ai_added_lines", "已确认 AI")], commits),
                "统计配置远端可见的非合并提交，每个提交 SHA 计一次。"),
    ]
    if data["landing_status"] != "not_requested":
        tracked = [row for row in landings if row["level"] != "total"]
        sections.append(section("主干入库明细", table(
            [("pr_numbers", "PR"), ("merged_at", "合入时间"), ("eligible_added_lines", "有效新增"),
             ("verified_ai_added_lines", "已确认 AI"), ("overlap_ai_added_lines", "重复证据"),
             ("status", "状态"), ("detail", "说明")], tracked),
            "以实际合入区间为准。待核对的 PR 保留在明细中。"))
    return html_document("AI 代码提交与入库报表", f'{data["repository"]} · {data["period"]}', sections)
