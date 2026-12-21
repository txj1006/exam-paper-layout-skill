# -*- coding: utf-8 -*-
"""组卷排版 · 公共库
Chrome 无头打印、DOM 探针、版式常量、CSS 生成。

所有脚本共用本模块，改版式参数只改这里。
"""
import json
import os
import re
import subprocess
from pathlib import Path

# ---------------- 版式常量（改这里就是改全卷版式） ----------------
MM2PX = 96 / 25.4                      # 1mm = 3.7795px（Chrome 96dpi）

PAGE_W_MM, PAGE_H_MM = 420, 297         # A3 横向
MARGIN_TB_MM = 15                       # 上下页边距
MARGIN_LR_MM = 18                       # 左右页边距
GAP_MM = 10                             # 栏间距
COL_W_MM = (PAGE_W_MM - 2 * MARGIN_LR_MM - GAP_MM) / 2      # 187mm
CONTENT_H_MM = PAGE_H_MM - 2 * MARGIN_TB_MM                 # 267mm
COL_W_PX = COL_W_MM * MM2PX
COL_H_PX = CONTENT_H_MM * MM2PX         # 1009.13px

FONT_SIZE_PT = 12.0                     # 小四。A3 双栏用五号会满篇留白，实测小四最贴
FONT_STACK = '"宋体", SimSun, "Songti SC", serif'
FONT_STACK_TITLE = '"黑体", SimHei, "Microsoft YaHei", sans-serif'

# 版式求解候选：字号优先大（好读），其次行距大（舒展）。
# 41 题（含 1 道 10 分简答 + 约 12 行答题区）实测落在 10.5pt / 1.5–1.7。
FONT_CANDIDATES = [12.5, 12, 11.5, 11, 10.5]
# 行距只留 1.5–1.8 这一档规范值：2.0/1.9 会把版面拉松、把答题区挤掉，
# 而且同一份卷子在不同题量下跳来跳去，不成规范（2026-12-11 收窄）。
LINE_HEIGHT_CANDIDATES = [1.8, 1.7, 1.6, 1.5]

# 四栏底部齐平：栏内题间距上限，超过说明该栏太空（单位 mm）
MAX_ITEM_GAP_MM = 5

CASE_MIN_MM = 150        # 第4栏必须给案例题留出的最小高度
# 主观题答题区：横线间距 8mm（手写 7mm 偏挤），行数按分值给，每分 1.2 行。
# 10 分简答 = 12 行 × 8mm = 96mm 答题区，够写 300 字上下。
ANSWER_LINE_MM = 8
ANSWER_LINES_PER_SCORE = 1.2
CASE_LINES_MIN, CASE_LINES_MAX = 6, 24

SAFE_PX = 3 * MM2PX      # 装箱安全边：每栏少用 3mm，防最后一行贴边被裁

CHROME_CANDIDATES = [
    r"C:\Program Files (x86)\Google\Chrome\Application\chrome.exe",
    r"C:\Program Files\Google\Chrome\Application\chrome.exe",
    r"C:\Program Files (x86)\Microsoft\Edge\Application\msedge.exe",
    r"C:\Program Files\Microsoft\Edge\Application\msedge.exe",
]


def chrome_exe() -> str:
    for p in CHROME_CANDIDATES:
        if os.path.exists(p):
            return p
    raise SystemExit("找不到 Chrome/Edge，请修改 scripts/paperlib.py 里的 CHROME_CANDIDATES")


# ---------------- Chrome 调用 ----------------
def _uri(path) -> str:
    return Path(path).absolute().as_uri()


def dump_dom(html_path, timeout=120) -> str:
    """渲染页面并取回 DOM（脚本已执行完），用于读取测量值"""
    cmd = [chrome_exe(), "--headless=new", "--disable-gpu", "--no-sandbox",
           "--allow-file-access-from-files", "--virtual-time-budget=15000",
           "--window-size=1600,2400", "--dump-dom", _uri(html_path)]
    r = subprocess.run(cmd, capture_output=True, text=True,
                       encoding="utf-8", errors="replace", timeout=timeout)
    return r.stdout or ""


def print_pdf(html_path, pdf_path, timeout=180) -> str:
    """HTML 打印成 PDF。pdf_path 必须是绝对路径——相对路径 Chrome 报「拒绝访问」"""
    pdf_path = os.path.abspath(str(pdf_path))
    os.makedirs(os.path.dirname(pdf_path), exist_ok=True)
    cmd = [chrome_exe(), "--headless=new", "--disable-gpu", "--no-sandbox",
           "--allow-file-access-from-files", "--virtual-time-budget=20000",
           "--no-pdf-header-footer",                     # 剔除页眉页脚
           f"--print-to-pdf={pdf_path}", _uri(html_path)]
    r = subprocess.run(cmd, capture_output=True, text=True,
                       encoding="utf-8", errors="replace", timeout=timeout)
    if not os.path.exists(pdf_path):
        raise SystemExit("PDF 未生成：\n" + (r.stdout or "") + (r.stderr or ""))
    return pdf_path


def read_metrics(html_path) -> dict:
    """读取页面里 id="__m" 的 JSON 测量结果"""
    dom = dump_dom(html_path)
    m = re.search(r'id="__m"[^>]*>(.*?)</div>', dom, re.S)
    if not m:
        raise SystemExit("未读到测量结果，页面脚本可能未执行完成：" + str(html_path))
    raw = m.group(1).strip()
    raw = raw.replace("&quot;", '"').replace("&amp;", "&").replace("&lt;", "<").replace("&gt;", ">")
    return json.loads(raw)


def count_pages(pdf_path) -> int:
    from pypdf import PdfReader
    return len(PdfReader(os.path.abspath(str(pdf_path))).pages)


def page_size_mm(pdf_path):
    from pypdf import PdfReader
    b = PdfReader(os.path.abspath(str(pdf_path))).pages[0].mediabox
    return round(float(b.width) / 72 * 25.4, 1), round(float(b.height) / 72 * 25.4, 1)


# ---------------- CSS ----------------
def base_css(font_pt=FONT_SIZE_PT, line_height=1.7) -> str:
    """卷面基础样式。无页眉页脚、无页码、全黑、A3 横向双栏。字号与行距由求解器给"""
    f = font_pt
    return f"""
@page {{ size: A3 landscape; margin: 0; }}
* {{ margin: 0; padding: 0; box-sizing: border-box; }}
html, body {{ background: #fff; color: #000; }}
body {{ font-family: {FONT_STACK}; font-size: {f}pt;
        line-height: {line_height}; color: #000; -webkit-print-color-adjust: exact; }}

/* 一页 = 两个定高栏，内容装不下会被裁掉，靠装箱算法保证不裁 */
.page {{ width: {PAGE_W_MM}mm; height: {PAGE_H_MM}mm;
         padding: {MARGIN_TB_MM}mm {MARGIN_LR_MM}mm;
         display: flex; gap: {GAP_MM}mm;
         page-break-after: always; break-after: page; overflow: hidden; }}
.page:last-child {{ page-break-after: auto; break-after: auto; }}

.col {{ width: {COL_W_MM}mm; height: {CONTENT_H_MM}mm;
        display: flex; flex-direction: column; overflow: hidden; }}

/* 卷头：无边框，一行排布 */
.head {{ margin-bottom: 3.5mm; }}
.head h1 {{ font-family: {FONT_STACK_TITLE}; font-size: {round(f * 1.35, 1)}pt;
            font-weight: 700; text-align: center; line-height: 1.3;
            margin-bottom: 2mm; letter-spacing: 0.5pt; }}
.head .meta {{ display: flex; justify-content: space-between;
               font-size: {round(f * 0.88, 1)}pt; line-height: 1.4; }}
.head .note {{ text-align: center; font-size: {round(f * 0.82, 1)}pt; margin-top: 0.8mm; }}

/* 节标题：不许单独落在栏底，靠装箱时与下一题绑定。
   间距一律用 padding 不用 margin —— padding 计入元素自身高度，测高不会漏算。
   2026-12-11：答题指导语并到标题同一行，字号比标题小一号、字体回宋体，层次靠字重和字体区分 */
.sec {{ padding: 2mm 0 1.2mm; }}
.sec .t {{ font-family: {FONT_STACK_TITLE}; font-size: {round(f * 1.02, 1)}pt; font-weight: 700; }}
.sec .g {{ font-size: {round(f * 0.9, 1)}pt; font-weight: 400; margin-left: 0.6em; }}
.sec .g2 {{ display: block; font-size: {round(f * 0.9, 1)}pt; font-weight: 400; }}

/* 题目：整题不可拆 */
.item {{ padding-bottom: 1.2mm; }}
.stem {{ text-align: justify; }}
.opts {{ display: flex; flex-wrap: wrap; }}
.opts span {{ flex: 0 0 25%; padding-right: 2mm; }}

/* 答案括号：整体不可拆行（2026-12-11 修「（」在行末、「）」掉到下一行） */
.abox {{ display: inline-block; white-space: nowrap; margin-left: 1.2mm; }}
.ansbox {{ display: inline-block; text-align: center; }}

/* 答案：黑色加粗，不用任何彩色 */
.ans {{ font-weight: 700; }}
.blank {{ display: inline-block; min-width: 5mm; }}

/* 主观题答题区：每条横线占满 ANSWER_LINE_MM 的盒高（含 0.4pt 下边框），
   这样「行数 × 8mm」与实际高度严格相等，测高与装箱才对得上 */
.sub {{ margin-top: 1mm; }}
.line {{ height: {ANSWER_LINE_MM}mm; border-bottom: 0.4pt solid #000; margin: 0; }}
"""


def escape(s) -> str:
    return (str(s or "").replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;"))


def probe_html(blocks_html, out_path, font_pt=FONT_SIZE_PT, line_height=1.7,
               extra_css=""):
    """把若干待测块渲染成一列固定宽度，注入测量脚本，写盘等 dump_dom 读

    测的是「块高 + 上下外边距」——装箱必须按含 margin 的高度算，
    否则每栏会少算 题目数×margin，最后一行被 overflow:hidden 静默裁掉。
    flow-root 阻止父子 margin 折叠，否则量出来的数会偏小。

    extra_css 必须传入与成品页完全相同的附加规则（.ansbox 9mm 占位、.ref 字号、
    .line 横线间距）。漏传会让临界换行的题少算一整行，装箱预估偏低 → 栏溢出被裁。
    """
    js = """
<script>
/* 括号自适应：让「（　）」留在题干最后一行，而不是整个折到下一行或被拆成两行。
   做法＝按最后一行还差多少宽度，给该题的 .stem 加一点负字距（最多压缩 5%），
   最多迭代 5 轮。压到上限仍放不下就让它整块折行（绝不拆「（」和「）」）。 */
function __lastLineRects(host, abox) {
  var r = document.createRange(), out = [];
  try { r.setStart(host, 0); r.setEndBefore(abox); } catch (e) { return out; }
  var list = r.getClientRects();
  for (var i = 0; i < list.length; i++) if (list[i].width > 0.5) out.push(list[i]);
  return out;
}
function __fitBracket(host, abox) {
  var ls = 0, cs = getComputedStyle(host);
  var fs = parseFloat(cs.fontSize) || 16;
  var maxLs = -fs * 0.05;
  var hostRight = host.getBoundingClientRect().right - (parseFloat(cs.paddingRight) || 0);
  var ml = parseFloat(getComputedStyle(abox).marginLeft) || 0;
  window.__need = 0;
  for (var it = 0; it < 5; it++) {
    var rects = __lastLineRects(host, abox);
    if (!rects.length) break;
    var last = rects[rects.length - 1];
    var need = (last.right + ml + abox.getBoundingClientRect().width) - hostRight;
    window.__need = need;
    if (need <= 0.5) break;
    var chars = Math.max(6, Math.round(last.width / fs));
    var next = Math.max(maxLs, ls - need / chars);
    if (next > ls - 0.01) { ls = next; host.style.letterSpacing = ls + 'px'; break; }
    ls = next;
    host.style.letterSpacing = ls + 'px';
  }
  return ls;
}
window.addEventListener('load', function () {
  var out = [], lss = [], wraps = [];
  document.querySelectorAll('.probe').forEach(function (el) {
    var abox = el.querySelector('.abox');
    var ls = 0, still = 0;
    if (abox) {
      ls = __fitBracket(abox.parentElement, abox);
      still = window.__need > 0.5 ? 1 : 0;     // 压到上限仍放不下 → 该题括号会折行
    }
    lss.push(Math.round(ls * 1000) / 1000);
    wraps.push(still);
    var h = 0;
    Array.prototype.forEach.call(el.children, function (k) {
      var s = getComputedStyle(k);
      h += k.getBoundingClientRect().height
         + parseFloat(s.marginTop || 0) + parseFloat(s.marginBottom || 0);
    });
    out.push(Math.round(h * 100) / 100);
  });
  var d = document.createElement('div');
  d.id = '__m';
  d.style.display = 'none';
  d.textContent = JSON.stringify({heights: out, ls: lss, wrap: wraps});
  document.body.appendChild(d);
});
</script>"""
    html = f"""<!DOCTYPE html><html><head><meta charset="utf-8"><style>
{base_css(font_pt, line_height)}{extra_css}
body {{ width: {COL_W_MM}mm; }}
.probe {{ width: {COL_W_MM}mm; display: flow-root; }}
</style></head><body>
{blocks_html}
{js}
</body></html>"""
    Path(out_path).write_text(html, encoding="utf-8")
    return str(out_path)
