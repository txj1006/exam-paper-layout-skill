# -*- coding: utf-8 -*-
"""组卷排版 · 排版引擎

paper.json → 答案版 HTML + 空白卷 HTML（A3 横向双栏、恰好 2 页、四栏齐平）

不靠眼睛调，三步量化：
  1. 每道题按真实栏宽渲染成独立块，用无头 Chrome 量高（选项换行、长题干都算进去）
  2. 按高度装箱到 4 个定高栏：题干+选项同块、节标题与首题绑定，绝不跨栏
  3. 字号 × 行距二维搜索，取第一个满足「全部装下 + 案例题作答区够 + 题间距不超限」的组合
     栏内剩余空间用 space-between 均摊 → 四栏底部自动齐平

用法：
  python scripts/build_paper.py --paper paper.json --outdir out
"""
import argparse
import json
import os
import re
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import paperlib as L

# 答题横线的间距、行数上限已移到 paperlib（ANSWER_LINE_MM / CASE_LINES_*），
# 因为行距与字号搜索耦合，放一处更好改。


def grp(head, body):
    """题组包裹：节标题与首题绑成一个整体，space-between 不会在两者之间插空隙"""
    return f'<div class="grp">{head}{body}</div>'


def disp_w(s: str) -> float:
    """中文按 1、西文数字按 0.55 估算显示宽度"""
    return sum(1.0 if ord(c) > 127 else 0.55 for c in s)


def one_row_max(font_pt):
    """四选项排一行时单个选项的宽度上限（全角字数）"""
    usable_mm = L.COL_W_MM / 4 - 2.0
    return usable_mm / (font_pt * 0.3528)


def split_case_sub(stem: str):
    """案例题干拆成「背景 + ①②③④设问」"""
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


def options_html(opts, font_pt, letters="ABCDE"):
    """ABCD 默认一行四个；排不下折两行；五选项折成 A–C / D–E"""
    if not opts:
        return ""
    n = len(opts)
    if n <= 4 and max(disp_w(o) for o in opts) <= one_row_max(font_pt):
        cell = "25%"
    elif n <= 4:
        cell = "50%"
    else:
        cell = "33.33%"
    spans = "".join(
        f'<span style="flex:0 0 {cell}">{letters[i]}．{L.escape(o)}</span>'
        for i, o in enumerate(opts))
    return f'<div class="opts">{spans}</div>'


# 答案括号里留空的宽度：按题型定死，答案版与空白卷同宽 →
# 两版换行位置完全一致，负字距补偿也只需算一次。
# （2026-12-11 前是 min-width 9mm，多选答案 4 个字母时答案版更宽，两版行数会不一致）
# 宋体西文是半角：字母 A–D 约 0.5em，所以多选留 4 字位 ≈ 2.3em，「对／错」留 1.05em。
BOX_EM = {"判断": 1.05, "单选": 1.05, "多选": 2.3}


def tune_box_width(paper):
    """多选括号宽度按本卷最长答案定：同卷所有多选同宽（不泄露每题答案个数），
    也不会让 5 个字母的答案撑破 2.3em 的框。宋体西文半角，一个字母约 0.5em。"""
    lens = [len((it.get("answer") or "").strip())
            for sec in paper["sections"] for it in sec["items"]
            if it.get("type") == "多选"]
    BOX_EM["多选"] = max(2.3, 0.5 * (max(lens) if lens else 0) + 0.35)


def answer_box(ans, show, em=1.05):
    """括号+答案，整体包在 .abox 里不可拆行；宽度按题型定，两版同宽"""
    txt = L.escape(ans) if show else ""
    return ('<span class="abox">（<span class="ansbox" style="width:%.2fem">%s</span>）</span>'
            % (em, txt))


def item_html(it, show_answer, font_pt, ls=0.0):
    no, t = it["no"], it["type"]
    stem = L.escape(it["stem"]).replace("\n", "<br>")
    if t in ("单选", "多选", "判断"):
        if t == "判断":
            ans = ("√" if (it["answer"] or "").strip() in ("对", "正确", "√") else "×") if show_answer else ""
        else:
            ans = (it["answer"] or "").strip().upper() if show_answer else ""
        body = stem + answer_box(ans, show_answer, BOX_EM.get(t, 1.05))
        # 负字距：把最后一行压一点，让括号留在同一行（测量阶段算出，最多 5%）
        style = ' style="letter-spacing:%.3fpx"' % ls if ls < -0.005 else ""
        opts = options_html(it["options"], font_pt) if t != "判断" else ""
        return f'<div class="item"><div class="stem"{style}>{no}．{body}</div>{opts}</div>'
    return f'<div class="item"><div class="stem">{no}．{stem}</div></div>'


def sec_head(sec, font_pt):
    """节头：标题 + 答题指导语。

    指导语整段（约 40 字）跟标题（约 20 字）拼一行有 60 多字，一栏只装得下 50 字左右，
    硬塞会把句尾挤成孤字（实测「内。」单独一行）。所以按句号拆：
    第一句跟标题同一行，其余句子另起一行、不再缩进。层次靠「黑体加粗 1.02em」对
    「宋体常规 0.9em」区分。
    """
    name = L.escape(sec["name"])
    guide = (sec.get("guide") or "").strip()
    if not guide:
        return f'<div class="sec"><span class="t">{name}</span></div>'
    sents = [x for x in re.findall(r"[^。]*。?", guide) if x.strip()]
    per_line = L.COL_W_MM / (font_pt * 0.3528) * 0.95   # 一行能放多少字（保守估）
    first, rest = sents[0], "".join(sents[1:])
    if disp_w(sec["name"] + first) > per_line:          # 首句也放不下 → 整段另起一行
        return (f'<div class="sec"><span class="t">{name}</span>'
                f'<span class="g2">{L.escape(guide)}</span></div>')
    html = f'<div class="sec"><span class="t">{name}</span><span class="g">{L.escape(first)}</span>'
    if rest:
        html += f'<span class="g2">{L.escape(rest)}</span>'
    return html + "</div>"


def case_html(it, show_answer, n_lines, expect_lines=0):
    head, subs = split_case_sub(it["stem"])
    no = it["no"]
    parts = [f'<div class="item case"><div class="stem">{no}．{L.escape(head)}</div>']
    if head and subs:
        parts.append('<div class="stem">请回答：</div>')
    for s in subs:
        parts.append(f'<div class="sub">{L.escape(s)}</div>')
    if not subs:
        parts.append(f'<div class="sub">（本题{it["score"]}分）</div>')
    exp = f' data-expect="{expect_lines}"' if expect_lines else ""
    parts.append(f'<div class="lines"{exp}>' + '<div class="line"></div>' * n_lines + '</div>')
    if show_answer:
        parts.append(f'<div class="ref">【参考答案】{L.escape(it["answer"]).replace(chr(10), "<br>")}</div>')
    parts.append("</div>")
    return "".join(parts)


def head_html(paper):
    m = paper["meta"]
    # 标题支持换行：meta.title 里的 \n 在卷面转成 <br>（如「公司名\n竞聘试题」两行标题）
    title_html = L.escape(m['title']).replace('\n', '<br>')
    return f"""<div class="head">
  <h1>{title_html}</h1>
  <div class="meta"><span>姓名：____________</span><span>部门/大区：____________</span>
    <span>现岗位：____________</span><span>得分：__________</span></div>
  <div class="note">闭卷　限时{m['duration']}　满分{m['total_score']}分　共{m['total_count']}题</div>
</div>"""


EXTRA_CSS = """
.ansbox { display: inline-block; text-align: center; }
.case .sub { text-indent: 0; margin-top: 0.8mm; }
.lines { margin-top: 2.5mm; }
.ref { font-size: 0.85em; line-height: 1.45; margin-top: 2mm; text-align: justify; font-weight: 400; }
.col.balance { justify-content: space-between; }
/* 题组：节标题 + 其下首题 / 单题，都是 space-between 的最小单位，内部不许被拉开 */
.grp { display: flow-root; }
"""

METRICS_JS = """
<script>
window.addEventListener('load', function () {
  var cols = document.querySelectorAll('.col'), out = [];
  cols.forEach(function (c) {
    var kids = c.children, used = 0, n = 0;
    for (var i = 0; i < kids.length; i++) {
      var s = getComputedStyle(kids[i]);
      used += kids[i].getBoundingClientRect().height
            + parseFloat(s.marginTop) + parseFloat(s.marginBottom);
      n++;
    }
    out.push({cap: Math.round(c.getBoundingClientRect().height * 100) / 100,
              used: Math.round(used * 100) / 100, n: n});
  });
  var d = document.createElement('div'); d.id = '__m'; d.style.display = 'none';
  d.textContent = JSON.stringify({cols: out, pages: document.querySelectorAll('.page').length});
  document.body.appendChild(d);
});
</script>"""


def pages_html(paper, cols_html, font_pt, line_height):
    pages = []
    for p in range(2):
        pages.append(f'<div class="page"><div class="col balance">{cols_html[p * 2]}</div>'
                     f'<div class="col balance">{cols_html[p * 2 + 1]}</div></div>')
    return f"""<!DOCTYPE html><html lang="zh-CN"><head><meta charset="utf-8">
<title>{L.escape(paper['meta']['title']).replace(chr(10), ' ')}</title><style>
{L.base_css(font_pt, line_height)}{EXTRA_CSS}
</style></head><body>
{''.join(pages)}
{METRICS_JS}
</body></html>"""


def measure(blocks, font_pt, lh, path):
    """返回 (各块高度, 各块负字距 px, 各块括号是否仍折行)。

    字距与折行标志都由页面脚本按真实换行算出：字距写进 .stem，折行标志用来
    在选版式时直接淘汰「括号压不下就只能跨行」的候选，而不是交付后再发现。
    """
    warped = "".join(f'<div class="probe">{b}</div>' for b in blocks)
    # 必须带上成品页的附加 CSS：.ansbox / .abox 的占位会挤掉临界行的空间，
    # 漏传就少算一整行（实测 26.4px/题），装箱偏低 → 栏溢出被 overflow 裁掉
    L.probe_html(warped, path, font_pt, lh, extra_css=EXTRA_CSS)
    m = L.read_metrics(path)
    hs = m["heights"]
    lss = m.get("ls") or [0.0] * len(hs)
    wraps = m.get("wrap") or [0] * len(hs)
    return hs, lss, wraps


def pack(heights, cap, head_h, reserve):
    """把客观题按原顺序切成 4 段，四栏余量尽量相等、且都不溢出。

    2026-12-11 第二次改：贪心「填满再换栏」和「按总高÷4 均分」两种启发式，在
    单题高（20—50mm）、题量大（41 题）时每栏会浪费半道题的高度；第 4 栏还要扣
    案例区，直接无解——一套 41 题的卷子只剩 10.5pt 能装，字号被逼小。
    改用「连续分段 DP」：前缀和枚举 3 个切点，最小化 Σ(栏容量−栏高)²，
    等价于四栏齐平，且不会因为贪心错过可行解。

    返回 (四栏题目下标, 四栏余量)。装不下返回 (None, None)。
    """
    n = len(heights)
    if n == 0:
        return None, None
    caps = [cap, cap, cap, cap - reserve]
    if caps[3] <= 0:
        return None, None
    usable = [caps[0] - head_h, caps[1], caps[2], caps[3]]
    if min(usable) <= 0:
        return None, None

    pre = [0.0] * (n + 1)
    for i, h in enumerate(heights):
        pre[i + 1] = pre[i] + h

    INF = float("inf")
    dp = [[INF] * (n + 1) for _ in range(4)]
    cut = [[-1] * (n + 1) for _ in range(4)]
    for i in range(1, n + 1):
        s = pre[i]
        if s <= usable[0]:
            dp[0][i] = (usable[0] - s) ** 2
    for k in range(1, 4):
        for i in range(k + 1, n + 1):
            best, bj = INF, -1
            for j in range(i - 1, k - 1, -1):      # 前 k 栏至少各 1 题
                if dp[k - 1][j] == INF:
                    continue
                s = pre[i] - pre[j]
                if s > usable[k]:
                    continue
                v = dp[k - 1][j] + (usable[k] - s) ** 2
                if v < best:
                    best, bj = v, j
            dp[k][i] = best
            cut[k][i] = bj

    if dp[3][n] == INF:
        return None, None

    cuts = [n]
    i = n
    for k in (3, 2, 1):
        j = cut[k][i]
        if j <= 0:
            return None, None
        cuts.append(j)
        i = j
    cuts.append(0)
    cuts.reverse()                                  # [0, c1, c2, c3, n]

    cols = [list(range(cuts[t], cuts[t + 1])) for t in range(4)]
    spare = []
    for t in range(4):
        used = (head_h if t == 0 else 0) + (pre[cuts[t + 1]] - pre[cuts[t]])
        spare.append(caps[t] - used)
    return cols, spare


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--paper", required=True)
    ap.add_argument("--outdir", default="out")
    ap.add_argument("--tmpdir", default=None)
    ap.add_argument("--case-lines", type=int, default=0,
                    help="强制指定主观题答题行数；不填则按 paper.json 的 answer_lines（每分 1.2 行）")
    ap.add_argument("--no-fill-blank", dest="fill_blank", action="store_false")
    args = ap.parse_args()

    paper = json.load(open(args.paper, encoding="utf-8"))
    tune_box_width(paper)
    os.makedirs(args.outdir, exist_ok=True)
    tmpdir = args.tmpdir or os.path.join(args.outdir, "_tmp")
    os.makedirs(tmpdir, exist_ok=True)
    probe_path = os.path.join(tmpdir, "probe.html")

    objs, case_it, case_sec = [], None, None
    for sec in paper["sections"]:
        for k, it in enumerate(sec["items"]):
            head_sec = sec if k == 0 else None
            if sec["type"] in ("案例", "简答"):   # 简答＝库里取案例题，渲染同案例
                case_it, case_sec = it, head_sec   # 案例题的节标题不能丢
            else:
                objs.append({"item": it, "sec": head_sec})

    cap = L.COL_H_PX - L.SAFE_PX          # 留 3mm 安全边，防止最后一行贴边被 overflow 裁掉
    step = L.ANSWER_LINE_MM * L.MM2PX     # 每条作答横线的高度（8mm，手写用）
    head = head_html(paper)

    # 答题区行数：优先用 paper.json 里按分值算好的（每分 1.2 行），--case-lines 可强制覆盖
    sub_sec = next((x for x in paper["sections"] if x["type"] in ("案例", "简答")), None)
    want_lines = args.case_lines if args.case_lines else int((sub_sec or {}).get("answer_lines") or 6)
    want_lines = max(L.CASE_LINES_MIN, min(L.CASE_LINES_MAX, want_lines))

    # 第一步：把 字号×行距 全网格测一遍（每次一个 Chrome dump），测量结果与答题行数无关
    grid = [(f, lh) for f in L.FONT_CANDIDATES for lh in L.LINE_HEIGHT_CANDIDATES]
    measured = []
    for f, lh in grid:
        for a in objs:
            a["html"] = grp(sec_head(a["sec"], f) if a["sec"] else "",
                            item_html(a["item"], False, f))
        blocks = [head] + [a["html"] for a in objs]
        case_head_f = sec_head(case_sec, f) if case_sec else ""
        if case_it:
            blocks += [grp(case_head_f, case_html(case_it, False, 0)),
                       grp(case_head_f, case_html(case_it, True, 0))]
        hs, lss, wps = measure(blocks, f, lh, probe_path)
        # 指导语必须与节标题同一行：sec_head 放不下时会降级成 .g2（整段另起一行），
        # 这种字号判不合格（铁律16）。否则 11.5pt 会选出一个指导语掉行的版式。
        sec_ok = all('class="g"' in sec_head(a["sec"], f) for a in objs if a["sec"])
        if case_sec and 'class="g"' not in case_head_f:
            sec_ok = False
        measured.append({
            "font": f, "lh": lh, "sec_ok": sec_ok,
            "head_h": hs[0], "oh": hs[1:1 + len(objs)],
            "ls": lss[1:1 + len(objs)],
            "wrap": sum(wps[1:1 + len(objs)]),
            "cb0": hs[1 + len(objs)] if case_it else 0,
            "ca0": hs[2 + len(objs)] if case_it else 0,
        })

    # 第二步：答题区行数从「想要」往下试，第一档装得下就用它——先保答题区，再谈字号。
    trials, lines_used = [], want_lines
    for lines in range(want_lines, L.CASE_LINES_MIN - 1, -1):
        cand = []
        for m in measured:
            case_h = max(m["ca0"], m["cb0"] + lines * step) if case_it else 0
            cols, spare = pack(m["oh"], cap, m["head_h"], case_h)
            if cols is None:
                continue
            max_gap = 0.0
            for ci, idxs in enumerate(cols):
                if len(idxs) > 1:
                    max_gap = max(max_gap, max(0.0, spare[ci]) / (len(idxs) - 1) / L.MM2PX)
            cand.append({**m, "cols": cols, "spare": spare, "case_h": case_h,
                         "lines": lines, "max_gap": max_gap})
        if cand:
            trials, lines_used = cand, lines
            break

    if not trials:
        print("✗ 版式无解：最小字号 + 最少答题行数也装不进 2 页。请减少题量后重试。")
        sys.exit(3)

    # 选版式（2026-12-11 定稿口径）：
    #   1. 淘汰括号压不下的候选（wrap>0）；
    #   2. 要求栏内题间距不超 5mm（余量摊到每题上，超过就是半空栏）；
    #   3. 在这些候选里取字号最大的（好读），同字号取行距最大的（舒展）。
    #   2 的判据用「最大题间距」而不是「四栏余量极差」：DP 已经最优，极差受单题高度
    #    granularity 限制（40 题、单题 7—42mm 时极差 20mm 以上是常态，不代表某栏半空）。
    bal = [t for t in trials if t["wrap"] == 0 and t.get("sec_ok", True) and t["max_gap"] <= L.MAX_ITEM_GAP_MM]
    if not bal:
        bal = [t for t in trials if t["wrap"] == 0 and t.get("sec_ok", True)]
        if bal:
            print("⚠ 没有括号不折行且排布紧凑的候选，已放宽条件取最大字号，交付前请人工看版面")
    if not bal:
        bal = [t for t in trials if t["wrap"] == 0] or trials
        print("⚠ 没有「指导语与节标题同一行」的候选，已放宽（指导语另起一行），交付前请人工看版面")
    best = max(bal, key=lambda t: (t["font"], t["lh"]))
    f, lh = best["font"], best["lh"]

    # 答题区：答案版不印横线；空白卷给足行数（受第 4 栏余量硬约束）
    n_blank = lines_used
    if case_it:
        # 第 4 栏给主观题预留的高度是 case_h（已经扣在 caps[3] 里），
        # 答题区可用高度 = case_h - 题干/设问高度。别拿 spare[3] 算——那是客观题剩下的零头。
        fit_blank = int((best["case_h"] - best["cb0"]) // step)
        n_blank = max(L.CASE_LINES_MIN, min(lines_used, fit_blank))
        while n_blank > L.CASE_LINES_MIN and best["cb0"] + n_blank * step > best["case_h"] + 0.5:
            n_blank -= 1
    if lines_used < want_lines:
        print(f"⚠ 答题区只能给 {lines_used} 行（目标 {want_lines} 行）：题量压满了 2 页，"
              f"再多就装不下。要更宽的答题区得减题量。")

    print(f"版式解：字号 {f}pt｜行距 {lh}｜四栏余量(mm) "
          f"{[round(s / L.MM2PX, 1) for s in best['spare']]}｜最大题间距 {round(best['max_gap'], 1)}mm")
    if case_it:
        subs = len(split_case_sub(case_it["stem"])[1])
        print(f"简答/案例：{subs} 个设问｜答案版无横线（直接跟参考答案）｜"
              f"空白卷 {n_blank} 条横线 × {L.ANSWER_LINE_MM}mm = {round(n_blank * L.ANSWER_LINE_MM)}mm 答题区")
    if best["max_gap"] > L.MAX_ITEM_GAP_MM:
        print(f"⚠ 最大题间距 {round(best['max_gap'], 1)}mm 超限（应 ≤{L.MAX_ITEM_GAP_MM}mm），"
              f"该栏题数偏少，交付前看一眼版面。")

    def assemble(show_answer, n_lines):
        col_html = [head if i == 0 else "" for i in range(4)]
        for ci in range(4):
            for idx in best["cols"][ci]:
                a = objs[idx]
                col_html[ci] += grp(sec_head(a["sec"], f) if a["sec"] else "",
                                    item_html(a["item"], show_answer, f, best["ls"][idx]))
        if case_it:
            col_html[3] += grp(sec_head(case_sec, f) if case_sec else "",
                               case_html(case_it, show_answer, n_lines,
                                         want_lines if not show_answer else 0))
        return pages_html(paper, col_html, f, lh)

    safe = re.sub(r'[\\/:*?"<>|\n\r]', "_", paper["meta"]["title"])
    files = {}
    # 答案版不印作答横线（答案就在下面，横线是废的）；空白卷保留横线供作答
    for tag, show, n in (("答案版", True, 0), ("空白卷", False, n_blank)):
        p = os.path.join(args.outdir, f"{safe}_{tag}.html")
        open(p, "w", encoding="utf-8").write(assemble(show, n))
        files[tag] = p
        print("生成", p)

    json.dump({
        "font_pt": f, "line_height": lh,
        "cols": [[objs[i]["item"]["no"] for i in idxs] for idxs in best["cols"]],
        "spare_mm": [round(s / L.MM2PX, 1) for s in best["spare"]],
        "max_gap_mm": round(best["max_gap"], 1),
        "case_lines": {"answer": 0, "blank": n_blank, "want": want_lines,
                       "line_mm": L.ANSWER_LINE_MM},
        "letter_spacing": {
            "count": sum(1 for v in best["ls"] if v < -0.005),
            "min_px": round(min(best["ls"]), 2) if best["ls"] else 0,
            "items": {objs[i]["item"]["no"]: round(v, 2)
                      for i, v in enumerate(best["ls"]) if v < -0.005},
        },
        "files": files,
        "tried": [{"font": t["font"], "lh": t["lh"],
                   "spare_mm": [round(x / L.MM2PX, 1) for x in t["spare"]],
                   "max_gap_mm": round(t["max_gap"], 1),
                   "wrap": t["wrap"]} for t in trials],
    }, open(os.path.join(args.outdir, "layout_report.json"), "w", encoding="utf-8"),
        ensure_ascii=False, indent=1)
    print("排版报告 →", os.path.join(args.outdir, "layout_report.json"))


if __name__ == "__main__":
    main()
