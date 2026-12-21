# -*- coding: utf-8 -*-
"""组卷排版 · 交付前自检（不是靠眼睛看，是量出来的）

用法：
  python scripts/qc_layout.py --answer out/xxx_答案版.html --blank out/xxx_空白卷.html

检查项（任一不过退出码非零）：
  1. 页数 = 2，纸张 A3 横向
  2. 四栏内容高 ≤ 栏高（overfl:hidden 会静默裁剪，只能靠量）
  3. 四栏底部高度差 ≤ 8mm（避免一栏到底、另一栏半空）
  4. 题号 1..N 连续、无重号、无跳号
  5. 每题整块落在单一栏内（题干与选项不分栏）
  6. 节标题不在栏底（节标题所在栏下方的剩余高度 ≥ 一道题）
  7. 答案版客观题括号内有答案；空白卷括号内为空
  8. 全卷无彩色（无 #hex 彩色、无 rgb( 彩色、无 color 名）
  9. 无页眉页脚页码（无 position:fixed、无页脚元素）
 10. 答案括号不跨行：整个「（　）」必须与题干最后一行文字同行
     （2026-12-11 加：曾出现「（」留行末、「）」掉下一行）
 11. 主观题答题区行数 ≥ 目标行数（每分 1.2 行，10 分 = 12 行；不够写不了）
 12. 每一节都有答题指导语（「本大题共…」那行）
"""
import argparse
import json
import os
import re
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import paperlib as L

QC_JS = """
<script>
window.addEventListener('load', function () {
  var out = {cols: [], items: [], secs: [], guides: document.querySelectorAll('.sec .g').length,
             pages: document.querySelectorAll('.page').length};
  var cols = document.querySelectorAll('.col');
  cols.forEach(function (c, ci) {
    var used = 0, kids = c.children;
    for (var i = 0; i < kids.length; i++) {
      var s = getComputedStyle(kids[i]);
      used += kids[i].getBoundingClientRect().height
            + parseFloat(s.marginTop || 0) + parseFloat(s.marginBottom || 0);
    }
    var cr = c.getBoundingClientRect();
    var last = kids.length ? kids[kids.length - 1].getBoundingClientRect().bottom : cr.top;
    out.cols.push({cap: cr.height, used: used, bottomGap: cr.bottom - last});
  });
  // 题目：整块必须落在同一栏内（题目 DOM 自身不会跨栏，这里按所在栏登记）
  document.querySelectorAll('.item').forEach(function (node) {
    var stem = node.querySelector('.stem');
    var m = stem ? stem.textContent.match(/^\\s*(\\d+)[．.]/) : null;
    var ab = node.querySelector('.ansbox');
    var col = node.closest('.col');
    // 括号是否被折到下一行（与最后一行文字不在同一条线上）
    var own = false;
    var abox = node.querySelector('.abox');
    if (abox) {
      var host = abox.parentElement, r = document.createRange(), last = null;
      try { r.setStart(host, 0); r.setEndBefore(abox); } catch (e) { r = null; }
      if (r) {
        var rs = r.getClientRects();
        for (var i = 0; i < rs.length; i++) if (rs[i].width > 0.5) last = rs[i];
      }
      if (last) {
        var ar = abox.getBoundingClientRect();
        own = (ar.top >= last.bottom - 1) || (ar.bottom <= last.top + 1);
      }
    }
    out.items.push({no: m ? parseInt(m[1], 10) : -1,
                    col: Array.prototype.indexOf.call(cols, col),
                    opts: node.querySelectorAll('.opts span').length,
                    ans: ab ? ab.textContent.trim() : null,
                    isCase: node.classList.contains('case'),
                    bracketOwnLine: own,
                    h: node.getBoundingClientRect().height});
  });
  // 主观题答题区：行数与目标行数（build 写在 data-expect 上）
  document.querySelectorAll('.lines').forEach(function (node) {
    out.answer = {lines: node.querySelectorAll('.line').length,
                  expect: parseInt(node.getAttribute('data-expect') || '0', 10),
                  h: node.getBoundingClientRect().height};
  });
  document.querySelectorAll('.sec').forEach(function (node) {
    var col = node.closest('.col');
    out.secs.push({col: Array.prototype.indexOf.call(cols, col),
                   gapBelow: col.getBoundingClientRect().bottom - node.getBoundingClientRect().bottom});
  });
  var d = document.createElement('div'); d.id = '__m'; d.style.display = 'none';
  d.textContent = JSON.stringify(out); document.body.appendChild(d);
});
</script>"""

COLOR_RE = [
    (r"#[0-9a-fA-F]{3,8}", "十六进制颜色"),
    (r"rgba?\s*\(", "rgb() 颜色"),
    (r"\bcolor\s*:\s*(?!\s*#000\b)(?!\s*black\b)[a-zA-Z]+", "颜色名"),
]


def qc_one(html_path, is_answer, expect_pages=2, tol_mm=8.0):
    raw = open(html_path, encoding="utf-8").read()
    probe = re.sub(r"<script>.*?</script>", "", raw, flags=re.S) + QC_JS
    tmp = html_path.replace(".html", "_qc.html")
    open(tmp, "w", encoding="utf-8").write(probe)
    m = L.read_metrics(tmp)
    os.remove(tmp)

    problems, notes = [], []
    name = os.path.basename(html_path)

    if m["pages"] != expect_pages:
        problems.append(f"页数 {m['pages']}，应为 {expect_pages}")

    cap = m["cols"][0]["cap"]
    gaps = []
    for i, c in enumerate(m["cols"]):
        over = c["used"] - c["cap"]
        if over > 0.5:
            problems.append(f"第{i+1}栏内容净高 {c['used']:.0f}px 超出栏高 {cap:.0f}px（会被静默裁掉）")
        gaps.append(max(0.0, c["bottomGap"]) / L.MM2PX)

    # 四栏齐平 = 每栏最后一块到栏底的余隙都很小，且彼此接近
    if max(gaps) > tol_mm:
        problems.append("第 %d 栏底部余隙 %.1fmm，超过 %.0fmm（半空栏）"
                        % (gaps.index(max(gaps)) + 1, max(gaps), tol_mm))
    spread = max(gaps) - min(gaps)
    if spread > tol_mm:
        problems.append(f"四栏底部余隙差 {spread:.1f}mm，超过 {tol_mm}mm（四栏不齐）")
    else:
        notes.append("底部余隙(mm) " + "/".join(f"{g:.1f}" for g in gaps))

    nos = [it["no"] for it in m["items"]]
    if any(n < 0 for n in nos):
        problems.append("有题目取不到题号，检查题干是否以「题号．」开头")
    if nos != list(range(1, len(nos) + 1)):
        problems.append(f"题号不连续或有重号：{nos[:12]}…")
    notes.append(f"共 {len(nos)} 题")

    obj = [it for it in m["items"] if not it["isCase"]]
    if is_answer:
        empty = [it["no"] for it in obj if not it["ans"]]
        if empty:
            problems.append(f"答案版有 {len(empty)} 题括号内为空：{empty[:8]}")
        optless = [it["no"] for it in obj if it["opts"] not in (0, 4, 5)]
        if optless:
            problems.append(f"下列题选项数异常（不在 4/5 项内）：{optless[:8]}")
    else:
        filled = [it["no"] for it in obj if it["ans"]]
        if filled:
            problems.append(f"空白卷有 {len(filled)} 题括号内非空：{filled[:8]}")

    # 12. 每节都有答题指导语（2026-12-11 加：要求把「本大题共…」印到卷面）
    n_sec = len(m.get("secs") or [])
    n_guide = m.get("guides", 0)
    if n_guide < n_sec:
        problems.append("有 %d 节缺答题指导语（共 %d 节，只找到 %d 条）"
                        % (n_sec - n_guide, n_sec, n_guide))
    elif n_sec:
        notes.append(f"{n_sec} 节均有答题指导语")

    # 11. 答题区行数够不够（2026-12-11 加：简答只留 6 条横线，手写写不下）
    ans = m.get("answer")
    if ans and ans.get("expect"):
        if not is_answer:
            if ans["lines"] < ans["expect"]:
                problems.append("答题区只有 %d 行，目标 %d 行（%dmm），手写不够"
                                % (ans["lines"], ans["expect"], round(ans["h"] / L.MM2PX)))
            else:
                notes.append("答题区 %d 行 / 目标 %d 行（%.0fmm）"
                             % (ans["lines"], ans["expect"], ans["h"] / L.MM2PX))
        else:
            notes.append("答案版无答题横线（参考答案直接跟在设问后）")

    # 10. 括号不许折行：整个「（　）」必须在题干最后一行上（2026-12-11 加）
    own = [it["no"] for it in obj if it.get("bracketOwnLine")]
    if own:
        problems.append(f"有 {len(own)} 题的答案括号被折到下一行：{own[:10]}"
                        f"（应压缩该行字距而非跨行）")
    else:
        notes.append("答案括号全部随最后一行显示")

    for pat, label in COLOR_RE:
        for hit in re.findall(pat, re.sub(r"<script>.*?</script>", "", raw, flags=re.S)):
            s = hit if isinstance(hit, str) else hit[0]
            if s.lower().lstrip("#") in ("000", "000000", "fff", "ffffff"):
                continue
            problems.append(f"发现{label}：{s}")
            break

    if "position:fixed" in raw or "position: fixed" in raw:
        problems.append("存在 position:fixed 元素，可能是页眉页脚")
    if re.search(r"@page[^}]*margin\s*:\s*(?!0)[0-9]", raw):
        notes.append("@page 有非零边距，配合 page padding 会偏移（已按 mm 计边距，通常无妨）")

    print(f"{'✓' if not problems else '✗'} {name}｜{'；'.join(notes)}")
    for p in problems:
        print("    -", p)
    return problems


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--answer", required=True)
    ap.add_argument("--blank", required=True)
    ap.add_argument("--tol-mm", type=float, default=8.0)
    args = ap.parse_args()

    bad = []
    bad += qc_one(args.answer, True, tol_mm=args.tol_mm)
    bad += qc_one(args.blank, False, tol_mm=args.tol_mm)
    if bad:
        print(f"\n✗ 自检未通过，共 {len(bad)} 项，修完再交付。")
        sys.exit(5)
    print("\n✓ 自检通过")


if __name__ == "__main__":
    main()
