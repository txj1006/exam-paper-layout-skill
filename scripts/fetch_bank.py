# -*- coding: utf-8 -*-
"""组卷排版 · 从飞书在线题库取题

用法：
  python scripts/fetch_bank.py --url "<飞书wiki链接>?sheet=<sheet_id>" --out bank.json
  python scripts/fetch_bank.py --url ... --status-policy approved   # 只取已审核
  python scripts/fetch_bank.py --from-csv "<整表备份.csv>" --out bank.json   # 离线兜底

--from-csv 用于飞书 user token 过期（需扫码）时：直接吃「题库录入」技能导出的整表快照。
快照有滞后，交付时要注明数据截止时间。

飞书直读依赖 lark-cli 的 user 身份，先确认：
  lark-cli auth status  → identities.user.status 必须是 "ready"

默认剔除的业务模块（示例，按题库实际改 EXCLUDED_MODULES）：临时排水户管理、永久排水户管理、行政审批管理
"""
import argparse
import csv
import io
import json
import re
import shutil
import subprocess
import sys
from datetime import datetime

# 题库表固定 20 列，A—T
COLS = ["序号", "业务模块", "子业务标签", "题型", "题干", "选项A", "选项B", "选项C",
        "选项D", "选项E", "答案", "题目来源", "依据条款", "适用对象", "适用岗位",
        "难度", "审核人", "审核日期", "题目状态", "备注"]

EXCLUDED_MODULES = ["临时排水户管理", "永久排水户管理", "行政审批管理"]
DROPPED_STATUS = ["已废除", "勘误"]          # 这两种不进卷
APPROVED_STATUS = ["总值已审核", "业务主管已审核"]
QUESTION_TYPES = ["单选", "多选", "判断", "案例"]

DATA_START_ROW = 2        # 飞书表第1行表头，数据自第2行起（2026-11-24 已删说明行与示例行）
CHUNK = 200               # 一次读多少行


def _norm_header(h):
    """表头归一：去必填星号、去「（规范、制度名称+版本号）」这类括号说明。
    题库表的表头带括号注释，不剥掉就匹配不上 COLS 里的「题目来源」，整列取空。"""
    h = str(h or "").strip().rstrip("*").strip()
    return re.sub(r"[（(][^（()）]*[）)]\s*$", "", h).strip()


def _lark_exe():
    """Windows 上 lark-cli 是 .CMD 包装脚本，CreateProcess 直接调会 WinError 2"""
    p = shutil.which("lark-cli") or shutil.which("lark-cli.cmd")
    if not p:
        raise SystemExit("找不到 lark-cli，先确认已安装并登录：lark-cli auth status")
    return p


def lark_csv(url, sheet_id, a1_range):
    """读单元格值（+cells-get 结构化 JSON，只取 value）。
    2026-12-15 事故：不能用 +csv-get —— annotated_csv 的 [row=N] 行前缀 + 单元格内换行
    会把引号配对切坏，凡含换行的案例题（题干下文 / 答案 / 依据 / 适用对象）整段丢失，
    实测全库 58 道案例里 50 道 answer 为空、audience 为空。改读 cells-get 后正常。"""
    jq = ".data.ranges[0].cells | map(map(.value // \"\"))"
    args = ["sheets", "+cells-get", "--url", url, "--sheet-id", sheet_id,
            "--range", a1_range, "--as", "user", "-q", jq, "--max-chars", "20000000"]
    exe = _lark_exe()
    if exe.lower().endswith((".cmd", ".bat")):
        cmd = subprocess.list2cmdline([exe] + args)
        r = subprocess.run(cmd, capture_output=True, text=True, shell=True,
                           encoding="utf-8", errors="replace", timeout=180)
    else:
        r = subprocess.run([exe] + args, capture_output=True, text=True,
                           encoding="utf-8", errors="replace", timeout=180)
    if r.returncode != 0:
        raise SystemExit("lark-cli 调用失败：\n" + (r.stderr or r.stdout))
    out = r.stdout.strip()
    try:
        rows = json.loads(out)
    except json.JSONDecodeError:
        raise SystemExit("lark-cli 返回不是 JSON：\n" + out[:800])
    if isinstance(rows, dict) and not rows.get("ok", True):
        raise SystemExit("读取失败：" + json.dumps(rows, ensure_ascii=False)[:800])
    return rows or []


def parse_annotated(text):
    """把 [row=N] csv行 拆成 {行号: [单元格,…]}（旧 +csv-get 路径，保留兼容；不要把新代码接到这里）"""
    rows = {}
    for line in text.splitlines():
        m = re.match(r"^\[row=(\d+)\]\s?(.*)$", line)
        if not m:
            continue
        rowno = int(m.group(1))
        body = m.group(2)
        try:
            cells = next(csv.reader(io.StringIO(body)))
        except StopIteration:
            cells = []
        rows[rowno] = cells
    return rows


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--url", default=None, help="飞书表格链接（带 ?sheet=xxx）；用 --from-csv 时可不填")
    ap.add_argument("--from-csv", default=None,
                    help="离线兜底：吃「题库录入」技能导出的整表 CSV 快照，不连飞书")
    ap.add_argument("--sheet-id", default=None, help="不填则从链接里取")
    ap.add_argument("--out", default="bank.json")
    ap.add_argument("--status-policy", choices=["all", "approved"], default="all",
                    help="all=目前测试期全取（默认）；approved=只取已审核")
    ap.add_argument("--max-row", type=int, default=1200)
    args = ap.parse_args()

    if args.from_csv:
        allrows = {}
        with open(args.from_csv, encoding="utf-8-sig") as f:
            rd = csv.reader(f)
            header = [_norm_header(h) for h in next(rd)]
            for i, row in enumerate(rd, start=2):
                if not any(c.strip() for c in row):
                    continue
                allrows[i] = [row[header.index(k)] if k in header and header.index(k) < len(row) else ""
                              for k in COLS]
        items, dropped = _build(allrows, args.status_policy)
        _dump(items, dropped, args.out, args.from_csv, "csv-snapshot", args.status_policy)
        print("⚠ 数据来自本地快照，非线上实时；交付时注明截止时间")
        return

    if not args.url:
        raise SystemExit("要么给 --url 从飞书取，要么给 --from-csv 用本地快照")

    sheet_id = args.sheet_id
    if not sheet_id:
        m = re.search(r"[?&]sheet=([A-Za-z0-9]+)", args.url)
        sheet_id = m.group(1) if m else None
    if not sheet_id:
        raise SystemExit("没拿到 sheet_id，请用 --sheet-id 指定")

    allrows = {}
    start = DATA_START_ROW
    while start <= args.max_row:
        end = min(start + CHUNK - 1, args.max_row)
        rows = lark_csv(args.url, sheet_id, f"A{start}:T{end}")
        if not rows:
            break
        for off, row in enumerate(rows):
            vals = ["" if c is None else (c if isinstance(c, str) else str(c)) for c in row]
            if any(v.strip() for v in vals):
                allrows[start + off] = vals
        if len(rows) < (end - start + 1):
            break
        start = end + 1

    items, dropped = _build(allrows, args.status_policy)
    _dump(items, dropped, args.out, args.url, sheet_id, args.status_policy)


def _build(allrows, status_policy):
    items, dropped = [], {"空题干": 0, "状态剔除": 0, "模块剔除": 0, "未审核": 0, "题型异常": 0}
    for rowno in sorted(allrows):
        cells = allrows[rowno] + [""] * (20 - len(allrows[rowno]))
        rec = dict(zip(COLS, [c.strip() for c in cells[:20]]))
        if rec["序号"] in ("示例", "序号") or not rec["题干"]:
            dropped["空题干"] += 1
            continue
        qtype = rec["题型"]
        if qtype not in QUESTION_TYPES:
            dropped["题型异常"] += 1
            continue
        if rec["题目状态"] in DROPPED_STATUS:
            dropped["状态剔除"] += 1
            continue
        if rec["业务模块"] in EXCLUDED_MODULES:
            dropped["模块剔除"] += 1
            continue
        if status_policy == "approved" and rec["题目状态"] not in APPROVED_STATUS:
            dropped["未审核"] += 1
            continue

        opts = [rec[k] for k in ("选项A", "选项B", "选项C", "选项D", "选项E") if rec[k]]
        items.append({
            "bank_row": rowno,
            "bank_no": rec["序号"],
            "module": rec["业务模块"],
            "subtag": rec["子业务标签"],
            "type": qtype,
            "stem": rec["题干"],
            "options": opts,
            "answer": rec["答案"],
            "source": rec["题目来源"],
            "basis": rec["依据条款"],
            "audience": rec["适用对象"],
            "post": rec["适用岗位"],
            "difficulty": rec["难度"] or "中",
            "status": rec["题目状态"],
            "reviewer": rec["审核人"],
            "remark": rec["备注"],
        })
    return items, dropped


def _dump(items, dropped, out_path, src, sheet_id, status_policy):
    out = {
        "source_url": src,
        "sheet_id": sheet_id,
        "fetched_at": datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
        "status_policy": status_policy,
        "excluded_modules": EXCLUDED_MODULES,
        "total": len(items),
        "dropped": dropped,
        "items": items,
    }
    with open(out_path, "w", encoding="utf-8") as f:
        json.dump(out, f, ensure_ascii=False, indent=1)

    by_type = {}
    by_diff = {}
    by_module = {}
    for it in items:
        by_type[it["type"]] = by_type.get(it["type"], 0) + 1
        by_diff[it["difficulty"]] = by_diff.get(it["difficulty"], 0) + 1
        by_module[it["module"]] = by_module.get(it["module"], 0) + 1
    print(f"取到 {len(items)} 题 → {out_path}")
    print("  题型：", by_type)
    print("  难度：", by_diff)
    print("  模块：", by_module)
    print("  剔除：", dropped)


if __name__ == "__main__":
    main()
