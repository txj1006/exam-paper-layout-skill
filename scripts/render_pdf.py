# -*- coding: utf-8 -*-
"""组卷排版 · HTML → PDF 并校验

用法：
  python scripts/render_pdf.py out/xxx_答案版.html out/xxx_空白卷.html
  python scripts/render_pdf.py --dir out          # 目录下所有 *.html → pdf

校验两条硬指标：页数必须 = 2，纸张必须 A3 横向（420×297±1mm）。不过就退出码非零。
"""
import argparse
import glob
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import paperlib as L


def render(html_path, pdf_path=None, expect_pages=2):
    pdf_path = pdf_path or os.path.splitext(html_path)[0] + ".pdf"
    L.print_pdf(html_path, pdf_path)
    pages = L.count_pages(pdf_path)
    w, h = L.page_size_mm(pdf_path)
    ok = (pages == expect_pages) and (abs(w - 420) <= 1) and (abs(h - 297) <= 1)
    flag = "✓" if ok else "✗"
    print(f"{flag} {os.path.basename(pdf_path)}｜{pages} 页｜{w}×{h}mm")
    return ok, pdf_path, pages


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("html", nargs="*", help="一个或多个 HTML 路径")
    ap.add_argument("--dir", default=None, help="批量转换目录下所有 html")
    ap.add_argument("--pages", type=int, default=2)
    args = ap.parse_args()

    files = list(args.html)
    if args.dir:
        files += sorted(glob.glob(os.path.join(args.dir, "*.html")))
    if not files:
        raise SystemExit("没给 HTML 文件")

    bad = []
    for h in files:
        ok, pdf, pages = render(h, expect_pages=args.pages)
        if not ok:
            bad.append((pdf, pages))
    if bad:
        print("\n⚠ 以下文件不合规：")
        for p, n in bad:
            print(f"   {p}：{n} 页（要求 {args.pages} 页 A3 横向）")
        sys.exit(4)


if __name__ == "__main__":
    main()
