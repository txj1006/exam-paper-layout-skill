# -*- coding: utf-8 -*-
"""组卷排版 · 出可编辑版（.docx）

A3 横向、双栏、宋体 11pt（字号行距跟 PDF 版一致），行距用「固定值」锁死，
保证 Word 里的换行位置和 PDF 基本相同，页数也接近 2 页。
答案版案例题不带作答横线；空白卷带。

用法：
  python scripts/export_docx.py --paper paper.json --report out/layout_report.json --outdir out
"""
import argparse
import json
import os
import re

from docx import Document
from docx.enum.section import WD_ORIENT
from docx.enum.text import WD_ALIGN_PARAGRAPH, WD_LINE_SPACING, WD_TAB_ALIGNMENT
from docx.oxml import OxmlElement
from docx.oxml.ns import qn
from docx.shared import Mm, Pt

COL_W_MM = 187          # 与 PDF 版一致
GAP_MM = 10


def set_cn_font(run, name="宋体", size_pt=11, bold=False):
    run.font.name = name
    run.font.size = Pt(size_pt)
    run.bold = bold
    run.font.color.rgb = None
    rpr = run._element.get_or_add_rPr()
    rf = rpr.find(qn("w:rFonts"))
    if rf is None:
        rf = OxmlElement("w:rFonts")
        rpr.append(rf)
    for attr in ("w:ascii", "w:hAnsi", "w:eastAsia", "w:cs"):
        rf.set(qn(attr), name)
    # 全黑
    color = OxmlElement("w:color")
    color.set(qn("w:val"), "000000")
    rpr.append(color)


def setup_section(doc):
    s = doc.sections[0]
    s.orientation = WD_ORIENT.LANDSCAPE
    s.page_width = Mm(420)
    s.page_height = Mm(297)
    s.top_margin = Mm(15)
    s.bottom_margin = Mm(15)
    s.left_margin = Mm(18)
    s.right_margin = Mm(18)
    s.header_distance = Mm(0)
    s.footer_distance = Mm(0)
    # 双栏：w:space 单位 twips，10mm ≈ 567
    sectPr = s._sectPr
    cols = sectPr.find(qn("w:cols"))
    if cols is None:
        cols = OxmlElement("w:cols")
        sectPr.append(cols)
    cols.set(qn("w:num"), "2")
    cols.set(qn("w:space"), "567")
    cols.set(qn("w:equalWidth"), "1")
    return s


def para(doc, line_pt, space_before_mm=0.0, space_after_mm=0.0,
         align=WD_ALIGN_PARAGRAPH.JUSTIFY, first_indent=0):
    p = doc.add_paragraph()
    pf = p.paragraph_format
    pf.line_spacing_rule = WD_LINE_SPACING.EXACTLY
    pf.line_spacing = Pt(line_pt)
    pf.space_before = Mm(space_before_mm)
    pf.space_after = Mm(space_after_mm)
    pf.first_line_indent = Mm(first_indent)
    p.alignment = align
    return p


LINE_STEP_PT = 19.84       # 7mm，与 PDF 版每条横线的步进一致


def add_horizontal_line(doc, line_pt=None, before_mm=0.0):
    """用段落下边框画一条作答横线，行高固定 7mm，条数与 PDF 版对齐"""
    p = para(doc, LINE_STEP_PT, space_before_mm=before_mm, space_after_mm=0)
    pPr = p._element.get_or_add_pPr()
    pBdr = OxmlElement("w:pBdr")
    bottom = OxmlElement("w:bottom")
    bottom.set(qn("w:val"), "single")
    bottom.set(qn("w:sz"), "4")
    bottom.set(qn("w:space"), "1")
    bottom.set(qn("w:color"), "000000")
    pBdr.append(bottom)
    pPr.append(pBdr)
    return p


def add_head(doc, meta, line_pt, font_pt):
    p = para(doc, round(font_pt * 1.35 * 1.2, 1), space_after_mm=2,
             align=WD_ALIGN_PARAGRAPH.CENTER)
    # 标题支持换行：meta.title 里的 \n 在 docx 里用 run.add_break() 断行
    tlines = str(meta["title"]).split("\n")
    set_cn_font(p.add_run(tlines[0]), "黑体", round(font_pt * 1.35, 1), True)
    for ln in tlines[1:]:
        p.add_run().add_break()
        set_cn_font(p.add_run(ln), "黑体", round(font_pt * 1.35, 1), True)

    p = para(doc, round(font_pt * 0.88 * 1.2, 1), space_after_mm=0.8)
    p.paragraph_format.tab_stops.add_tab_stop(Mm(50), WD_TAB_ALIGNMENT.LEFT)
    p.paragraph_format.tab_stops.add_tab_stop(Mm(108), WD_TAB_ALIGNMENT.LEFT)
    p.paragraph_format.tab_stops.add_tab_stop(Mm(158), WD_TAB_ALIGNMENT.LEFT)
    set_cn_font(p.add_run("姓名：____________\t部门/大区：____________\t"
                          "现岗位：____________\t得分：__________"),
                "宋体", round(font_pt * 0.88, 1))

    p = para(doc, round(font_pt * 0.82 * 1.2, 1), space_after_mm=2,
             align=WD_ALIGN_PARAGRAPH.CENTER)
    set_cn_font(p.add_run(f"闭卷　限时{meta['duration']}　满分{meta['total_score']}分　"
                          f"共{meta['total_count']}题"), "宋体", round(font_pt * 0.82, 1))


def add_sec(doc, name, line_pt, font_pt, guide=""):
    """节标题 + 答题指导语：首句跟标题同一行（字号小一号），其余句子另起一行顶格。"""
    p = para(doc, round(font_pt * 1.02 * 1.2, 1), space_before_mm=2, space_after_mm=1.2)
    set_cn_font(p.add_run(name), "黑体", round(font_pt * 1.02, 1), True)
    if not guide:
        return
    sents = [x for x in re.split(r"(?<=。)", guide) if x.strip()]
    set_cn_font(p.add_run("　" + sents[0]), "宋体", round(font_pt * 0.9, 1))
    for s in sents[1:]:
        q = para(doc, line_pt, space_after_mm=0)
        set_cn_font(q.add_run(s), "宋体", round(font_pt * 0.9, 1))


def disp_w(s):
    return sum(1.0 if ord(c) > 127 else 0.55 for c in s)


def add_options(doc, opts, line_pt, font_pt):
    if not opts:
        return
    n = len(opts)
    one_max = (COL_W_MM / 4 - 2.0) / (font_pt * 0.3528)
    if n <= 4 and max(disp_w(o) for o in opts) <= one_max:
        step, per_line = COL_W_MM / 4, 4
    elif n <= 4:
        step, per_line = COL_W_MM / 2, 2
    else:
        step, per_line = COL_W_MM / 3, 3
    p = para(doc, line_pt, space_after_mm=0)
    for i in range(1, per_line):
        p.paragraph_format.tab_stops.add_tab_stop(Mm(step * i), WD_TAB_ALIGNMENT.LEFT)
    letters = "ABCDE"
    chunks = []
    for i, o in enumerate(opts):
        chunks.append(f"{letters[i]}．{o}")
    set_cn_font(p.add_run("\t".join(chunks[:per_line])), "宋体", font_pt)
    rest = chunks[per_line:]
    while rest:
        p2 = para(doc, line_pt, space_after_mm=0)
        for i in range(1, per_line):
            p2.paragraph_format.tab_stops.add_tab_stop(Mm(step * i), WD_TAB_ALIGNMENT.LEFT)
        set_cn_font(p2.add_run("\t".join(rest[:per_line])), "宋体", font_pt)
        rest = rest[per_line:]


def split_case_sub(stem):
    m = re.search(r"(请回答[:：]?)", stem)
    if m:
        head, tail = stem[:m.start()], stem[m.end():]
        subs = [s.strip() for s in re.split(r"(?=[①②③④⑤⑥])", tail) if s.strip()]
        if subs:
            return head.strip(), subs
    subs = [s.strip() for s in re.split(r"(?=[①②③④⑤⑥])", stem) if s.strip()]
    if len(subs) > 1:
        return "", subs
    return stem.strip(), []


def build(paper, out_path, show_answer, case_lines, font_pt, line_pt):
    doc = Document()
    setup_section(doc)
    st = doc.styles["Normal"]
    st.font.name = "宋体"
    st.font.size = Pt(font_pt)
    st.element.rPr.rFonts.set(qn("w:eastAsia"), "宋体")

    add_head(doc, paper["meta"], line_pt, font_pt)

    for sec in paper["sections"]:
        add_sec(doc, sec["name"], line_pt, font_pt, sec.get("guide") or "")
        for it in sec["items"]:
            if sec["type"] in ("案例", "简答"):
                head, subs = split_case_sub(it["stem"])
                p = para(doc, line_pt, space_after_mm=0)
                set_cn_font(p.add_run(f'{it["no"]}．{head}'), "宋体", font_pt)
                if head and subs:
                    p = para(doc, line_pt, space_after_mm=0)
                    set_cn_font(p.add_run("请回答："), "宋体", font_pt)
                for s in subs:
                    p = para(doc, line_pt, space_after_mm=0)
                    set_cn_font(p.add_run(s), "宋体", font_pt)
                if show_answer:
                    p = para(doc, line_pt, space_before_mm=1.5, space_after_mm=1)
                    set_cn_font(p.add_run(f'【参考答案】{it["answer"]}'),
                                "宋体", round(font_pt * 0.85, 1))
                else:
                    for _ in range(case_lines):
                        add_horizontal_line(doc, line_pt)
                continue

            stem = it["stem"]
            if it["type"] == "判断":
                ans = ("√" if (it["answer"] or "").strip() in ("对", "正确", "√") else "×") \
                    if show_answer else ""
            else:
                ans = (it["answer"] or "").strip().upper() if show_answer else ""
            p = para(doc, line_pt, space_after_mm=0)
            set_cn_font(p.add_run(f'{it["no"]}．{stem}　（{ans}）'), "宋体", font_pt)
            if it["options"]:
                add_options(doc, it["options"], line_pt, font_pt)
            # 题间距：给下一段留 1.2mm
            p.paragraph_format.space_after = Mm(1.2)

    os.makedirs(os.path.dirname(os.path.abspath(out_path)) or ".", exist_ok=True)
    doc.save(out_path)
    return out_path


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--paper", required=True)
    ap.add_argument("--report", default=None, help="layout_report.json，取字号与行距保持一致")
    ap.add_argument("--outdir", default="out")
    ap.add_argument("--case-lines", type=int, default=0,
                    help="答题横线条数；不填则用 paper.json 的 answer_lines（每分 1.2 行）")
    args = ap.parse_args()

    paper = json.load(open(args.paper, encoding="utf-8"))
    font_pt, lh = 11.0, 1.7
    if args.report and os.path.exists(args.report):
        r = json.load(open(args.report, encoding="utf-8"))
        font_pt = r.get("font_pt", font_pt)
        lh = r.get("line_height", lh)
    line_pt = round(font_pt * lh, 1)      # 固定行距，锁定每行高度，换行位置才和 PDF 一致

    # 答题行数：优先命令行，其次 paper.json 按分值算的 answer_lines（与 PDF 版一致）
    case_lines = args.case_lines
    has_sub = any(x["type"] in ("案例", "简答") for x in paper["sections"])
    if not case_lines:
        sub = next((x for x in paper["sections"] if x["type"] in ("案例", "简答")), None)
        case_lines = int((sub or {}).get("answer_lines") or 6)

    base = re.sub(r'[\\/:*?"<>|\n\r]', "_", paper["meta"]["title"])
    outs = []
    for tag, show in (("答案版", True), ("空白卷", False)):
        p = os.path.join(args.outdir, f"{base}_{tag}.docx")
        build(paper, p, show, case_lines, font_pt, line_pt)
        outs.append(p)
        print("生成", p)
    tail = f"答题区 {case_lines} 条横线（与 PDF 版一致）" if has_sub else "无主观题（无答题区）"
    print(f"字号 {font_pt}pt｜固定行距 {line_pt}pt｜{tail}")
    print("提示：Word 渲染受本机字体影响，页数以 PDF 版为准；docx 用于改字。")


if __name__ == "__main__":
    main()
