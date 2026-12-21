# -*- coding: utf-8 -*-
"""组卷排版 · 出《命题依据对照表》

一道题一行，带题库序号、依据条款原文、分值、难度、审核状态，满足
「一题一源、答案可溯源、争议可复核」的留痕要求。卷面上不印这些信息。

用法：
  python scripts/export_basis.py --paper paper.json --out "命题依据对照表.xlsx"
"""
import argparse
import json
import os
from collections import Counter

HEADERS = ["卷内题号", "题库序号", "题型", "分值", "难度", "业务模块", "适用岗位",
           "题干", "答案", "题目来源", "依据条款（照抄原文）", "审核状态", "备注"]


def _disp_ans(it):
    """判断题在卷面上是 √ / ×，依据表跟着卷面走，避免两处对不上。"""
    ans = (it.get("answer") or "").strip()
    if it.get("type") == "判断":
        return "√" if ans in ("对", "正确", "√") else "×"
    return ans


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--paper", required=True)
    ap.add_argument("--out", default="命题依据对照表.xlsx")
    ap.add_argument("--blank-answer", action="store_true", help="答案列留空（卷面已给答案时）")
    args = ap.parse_args()

    paper = json.load(open(args.paper, encoding="utf-8"))
    rows = []
    for sec in paper["sections"]:
        for it in sec["items"]:
            rows.append([
                it["no"], it.get("bank_no", ""), it["type"], it["score"], it["difficulty"],
                it.get("module", ""), it.get("post", ""), it["stem"],
                "" if args.blank_answer else _disp_ans(it),
                it.get("source", ""), it.get("basis", ""), it.get("status", ""),
                it.get("remark", "") or (f"难度借调：{it['borrowed_from']}" if it.get("borrowed_from") else ""),
            ])

    from openpyxl import Workbook
    from openpyxl.styles import Alignment, Border, Font, PatternFill, Side

    wb = Workbook()
    ws = wb.active
    ws.title = "命题依据对照表"
    ws.append(HEADERS)
    for r in rows:
        ws.append(r)

    thin = Side(style="thin", color="000000")
    border = Border(left=thin, right=thin, top=thin, bottom=thin)
    head_fill = PatternFill("solid", fgColor="EDEDED")
    widths = [9, 10, 8, 6, 6, 12, 12, 60, 22, 26, 62, 12, 20]
    for i, w in enumerate(widths, start=1):
        ws.column_dimensions[chr(64 + i)].width = w

    for c in ws[1]:
        c.font = Font(bold=True, size=10)
        c.fill = head_fill
        c.alignment = Alignment(horizontal="center", vertical="center", wrap_text=True)
        c.border = border
    for row in ws.iter_rows(min_row=2, max_row=ws.max_row, max_col=len(HEADERS)):
        for c in row:
            c.font = Font(size=10)
            c.alignment = Alignment(vertical="top", wrap_text=True,
                                    horizontal="center" if c.column in (1, 2, 3, 4, 5, 12) else "left")
            c.border = border
    ws.freeze_panes = "A2"
    ws.row_dimensions[1].height = 30

    # 第二张表：分布体检，一眼看出配平是否到位
    ws2 = wb.create_sheet("分布体检")
    d = paper.get("dist", {})
    ws2.append(["项目", "实际", "目标"])
    ws2.append(["题量", paper["meta"]["total_count"], "40"])
    ws2.append(["总分", paper["meta"]["total_score"], "100"])
    for k, v in (d.get("by_diff") or {}).items():
        ws2.append([f"难度-{k}", v, {"易": 20, "中": 14, "难": 6}.get(k, "")])
    for k, v in (d.get("by_type") or {}).items():
        ws2.append([f"题型-{k}", v, ""])
    for k, v in (d.get("by_module") or {}).items():
        ws2.append([f"模块-{k}", v, ""])
    for k, v in (d.get("single_answer") or {}).items():
        ws2.append([f"单选答案-{k}", v, {"A": 4, "B": 4, "C": 4, "D": 3}.get(k, "")])
    for k, v in (d.get("judge_answer") or {}).items():
        ws2.append([f"判断答案-{k}", v, 8])
    for c in ws2[1]:
        c.font = Font(bold=True, size=10)
        c.border = border
    ws2.column_dimensions["A"].width = 20
    ws2.column_dimensions["B"].width = 10
    ws2.column_dimensions["C"].width = 10

    os.makedirs(os.path.dirname(os.path.abspath(args.out)) or ".", exist_ok=True)
    wb.save(args.out)
    print(f"依据表 → {args.out}（{len(rows)} 行）")

    need_review = [r[0] for r in rows if r[11] not in ("总值已审核", "业务主管已审核")]
    if need_review:
        print(f"⚠ 其中 {len(need_review)} 题尚未审核通过（题号 {need_review[:10]}…），印发前须补审。")


if __name__ == "__main__":
    main()
