# -*- coding: utf-8 -*-
"""组卷排版 · 选题配平

从 bank.json 里按「结构 → 难度 → 答案分布 → 模块覆盖 → 岗位权重」选出一套 40 题，
输出 paper.json 给 build_paper.py 排版。

用法：
  python scripts/plan_paper.py --bank bank.json --out paper.json
  python scripts/plan_paper.py --bank bank.json --out paper.json --post-weights "*=1"
  python scripts/plan_paper.py --bank bank.json --out paper.json --exclude-keywords 排水户,审批,许可,报建

题库不够时：打印缺口清单并以非零码退出，不硬凑。
"""
import argparse
import json
import random
import re
import sys
from collections import Counter
from datetime import date

# ---------------- 月度测试卷结构（2026-12-11 定稿，默认结构） ----------------
# 单选20×2=40 ＋ 多选10×3=30 ＋ 判断10×2=20 ＋ 简答1×10 = 41题 100分
# 难度配平仍按 5 : 3.5 : 1.5 → 易20 / 中15 / 难6
# 判断题题库只有易/中两档（全库难档仅 1 题），所以难档由单选4＋多选1＋简答1 承担。
STRUCT = [
    {"name": "一、单项选择题", "type": "单选", "count": 20, "per": 2,
     "mix": {"易": 7, "中": 9, "难": 4}},
    {"name": "二、多项选择题", "type": "多选", "count": 10, "per": 3,
     "mix": {"易": 5, "中": 4, "难": 1}},
    {"name": "三、判断题", "type": "判断", "count": 10, "per": 2,
     "mix": {"易": 8, "中": 2}},
    # 题库里没有「简答」题型，简答从「案例」里取（案例 = 带 ①②③ 设问的主观题）。
    # bank_type 与 type 分开：卷面类型记为简答，选题时按案例过滤。
    {"name": "四、简答题", "type": "简答", "bank_type": "案例", "count": 1, "per": 10,
     "mix": {"难": 1}},
]
# 注：判断题题库里没有「难」档，全卷难 6 题由单选4＋多选1＋简答1 承担。
# 缺口时按 BORROW_ORDER 就近借调，并在报告中写明实际偏差，不静默降标。
BORROW_ORDER = {"难": ["中", "易"], "中": ["易", "难"], "易": ["中", "难"]}

# 无简答卷结构（2026-12-18 定稿，一线员工设施专项卷用）：不出简答题，
# 40 题 100 分 40 分钟 —— 单选20×2=40 ＋ 多选10×3=30 ＋ 判断10×3=30（判断题单价由 2 分改 3 分）
# 难度按 5 : 3.5 : 1.5 缩到 40 题 → 易20 / 中15 / 难5
STRUCT_NO_CASE = [
    {"name": "一、单项选择题", "type": "单选", "count": 20, "per": 2,
     "mix": {"易": 7, "中": 9, "难": 4}},
    {"name": "二、多项选择题", "type": "多选", "count": 10, "per": 3,
     "mix": {"易": 5, "中": 4, "难": 1}},
    {"name": "三、判断题", "type": "判断", "count": 10, "per": 3,
     "mix": {"易": 8, "中": 2}},
]

# 每节的答题指导语（印在节标题下方）。{count}/{per}/{total} 用实际值填。
# 答题指导语（与节标题同一行）。题数与分值已写在节标题括号里
# （「一、单项选择题（每题2分，共40分）」），这里只留「怎么答」的规则，避免同一行说两遍。
GUIDE = {
    "单选": "每小题只有一个正确答案，请将答案填入题后括号内。",
    "多选": "每小题有两个或两个以上正确答案，错选、多选、少选均不得分。",
    "判断": "正确的填“√”，错误的填“×”，填写在题后括号内。",
    "简答": "请在答题区域内作答，条理清楚、要点完整。",
    "案例": "请在答题区域内作答，条理清楚、要点完整。",
}

SINGLE_ANSWER_QUOTA = {"A": 5, "B": 5, "C": 5, "D": 5}
JUDGE_QUOTA = {"对": 5, "错": 5}

# 双保险：题干/选项里出现这些词一律不进卷（排水户管理、行政审批类）
DEFAULT_EXCLUDE = ["排水户", "行政审批", "排水许可", "接入许可", "报建", "审批表"]


def parse_weights(s):
    """'调度管理岗=0.3,管网管理岗=0.3,*=0.4' → {岗位: 权重}"""
    if not s:
        return {"*": 1.0}
    w = {}
    for part in s.split(","):
        if "=" in part:
            k, v = part.split("=", 1)
            w[k.strip()] = float(v)
    return w or {"*": 1.0}


def weight_of(item, weights):
    post = item.get("post") or ""
    if post and post in weights:
        return weights[post]
    return weights.get("*", 0.5)


def hits(text, words):
    return any(w and w in text for w in words)


def _clean_guide(text):
    """去掉汉字与数字之间的空格：中文卷面写「共20小题，每小题2分」，不写「共 20 小题」。"""
    text = re.sub(r"(?<=[\u4e00-\u9fff])\s+(?=\d)", "", text)
    text = re.sub(r"(?<=\d)\s+(?=[\u4e00-\u9fff])", "", text)
    return text


_SCORE_RE = re.compile(r"[（(]\s*(\d+)\s*分\s*[）)]")


def sub_score_sum(stem, answer=""):
    """题干里各设问「（4分）」的分值合计。简答题要跟本节分值对齐，否则会出现
    「本节共10分，设问加起来15分」的矛盾。
    题干不带分值标记时（2026-12-15 题库改版后设问分值只写在答案里），
    退回读答案里的「（N分）」，让简答优先挑分值合计=10 的题。"""
    s = sum(int(x) for x in _SCORE_RE.findall(str(stem or "")))
    if s:
        return s
    return sum(int(x) for x in _SCORE_RE.findall(str(answer or "")))


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--bank", required=True)
    ap.add_argument("--out", default="paper.json")
    ap.add_argument("--title", default=None, help="卷面标题，默认按年月+期号生成")
    ap.add_argument("--period", default=None, help="期号，如 第2期")
    ap.add_argument("--duration", default="40分钟")
    ap.add_argument("--post-weights", default=None)
    ap.add_argument("--exclude-keywords", default=",".join(DEFAULT_EXCLUDE))
    ap.add_argument("--audience", default=None,
                    help="参考对象过滤：只保留「适用对象」属于下列值的题，逗号分隔；"
                         "以逗号结尾表示含未标受众(空)的题。例：管理人员,通用,")
    ap.add_argument("--exclude-from", default=None,
                    help="避重：给一份已出过的 paper.json，其中出现过的题库序号不再入选")
    ap.add_argument("--module", default=None,
                    help="主题卷用：只保留这些业务模块或子业务标签的题，逗号分隔。"
                         "例：设施接收管理（整模块）、或 诉求管理,路面巡查（模块名与标签名可混写）")
    ap.add_argument("--module-cap", type=int, default=None,
                    help="每模块入选上限（综合卷控均衡用，如 5）。不填则只靠轮转计分")
    ap.add_argument("--structure", choices=["std", "no-case"], default="std",
                    help="std=月度标准卷 41题100分(含简答1×10)；no-case=无简答卷 40题100分(判断改3分)")
    ap.add_argument("--seed", type=int, default=20261201)
    ap.add_argument("--allow-status", default="all",
                    help="all=AI拟题也进卷（当前测试期）；approved=只进已审核")
    args = ap.parse_args()

    random.seed(args.seed)
    bank = json.load(open(args.bank, encoding="utf-8"))
    weights = parse_weights(args.post_weights)
    excl = [w for w in args.exclude_keywords.split(",") if w]

    pool, skipped = [], Counter()
    aud = None if args.audience is None else {w.strip() for w in args.audience.split(",")}
    mods = None if args.module is None else {w.strip() for w in args.module.split(",")}
    used_before = set()
    if args.exclude_from:
        old = json.load(open(args.exclude_from, encoding="utf-8"))
        used_before = {it.get("bank_no") for s in old.get("sections", [])
                       for it in s.get("items", []) if it.get("bank_no")}
    for it in bank["items"]:
        if mods is not None and (it.get("module") or "").strip() not in mods \
                and (it.get("subtag") or "").strip() not in mods:
            skipped["模块不符"] += 1
            continue
        if aud is not None and (it.get("audience") or "").strip() not in aud:
            skipped["受众不符"] += 1
            continue
        if it.get("bank_no") in used_before:
            skipped["避重(上套已用)"] += 1
            continue
        blob = it["stem"] + " " + " ".join(it["options"])
        if hits(blob, excl):
            skipped["含排除关键词"] += 1
            continue
        if args.allow_status == "approved" and it["status"] not in ("总值已审核", "业务主管已审核"):
            skipped["未审核"] += 1
            continue
        if it["type"] in ("单选", "多选") and not it["options"]:
            skipped["无选项"] += 1
            continue
        if it["type"] in ("单选", "多选") and not it["answer"]:
            skipped["无答案"] += 1
            continue
        pool.append(it)

    module_used = Counter()
    answer_used = Counter()
    judge_used = Counter()
    chosen_ids = set()
    module_cap = args.module_cap          # None=不限；给整数则每模块最多入选 N 题（综合卷控均衡用）

    def pick(qtype, diff, prefer=None, ok=None):
        cands = [i for i in pool
                 if i["type"] == qtype and i["difficulty"] == diff
                 and id(i) not in chosen_ids
                 and (ok is None or ok(i))]
        if not cands:
            return None
        if module_cap:
            capped = [i for i in cands if module_used[i["module"]] < module_cap]
            if capped:                     # 只在还有可选时收紧，避免因限额把题选空
                cands = capped

        def score(i):
            s = prefer(i) if prefer else 0.0
            s = s or 0.0
            s -= module_used[i["module"]] * 1           # 模块轮转：用得越少越优先（权重须小于答案配额±15，否则跨模块题会挤掉答案配平）
            s += weight_of(i, weights) * 5              # 岗位权重
            if qtype == "单选":
                a = (i["answer"] or "").strip().upper()
                s += 8 if answer_used[a] < SINGLE_ANSWER_QUOTA.get(a, 0) else -8
            elif qtype == "判断":
                a = "对" if (i["answer"] or "").strip() in ("对", "正确", "√") else "错"
                s += 15 if judge_used[a] < JUDGE_QUOTA.get(a, 0) else -15   # 配额权重须压过模块轮转(10)，否则跨模块题会挤掉答案配平
            elif qtype == "多选":
                s += (len(i["answer"].strip()) - 2) * 0.5   # 正确项数要有变化
            if i["status"] == "AI拟题":
                s -= 0.2                                    # 同分时优先已审核题
            return s

        cands.sort(key=lambda i: (-score(i), i["bank_no"]))
        return cands[0]

    sections, gaps, notes = [], [], []
    no = 0

    def take(sec, it, diff_label):
        """登记一道已选中的题"""
        nonlocal no
        chosen_ids.add(id(it))
        module_used[it["module"]] += 1
        if sec["type"] == "单选":
            answer_used[(it["answer"] or "").strip().upper()] += 1
        if sec["type"] == "判断":
            judge_used["对" if (it["answer"] or "").strip() in ("对", "正确", "√") else "错"] += 1
        no += 1
        return {
            "no": no,
            "bank_row": it["bank_row"],
            "bank_no": it["bank_no"],
            "module": it["module"],
            "subtag": it["subtag"],
            "type": it["type"],
            "difficulty": it["difficulty"],
            "stem": it["stem"],
            "options": it["options"],
            "answer": it["answer"],
            "source": it["source"],
            "basis": it["basis"],
            "post": it["post"],
            "audience": it["audience"],
            "status": it["status"],
            "score": sec["per"],
            "borrowed_from": diff_label,
        }

    struct_use = STRUCT_NO_CASE if args.structure == "no-case" else STRUCT
    for sec in struct_use:
        items = []
        shortage = 0
        btype = sec.get("bank_type", sec["type"])     # 简答从案例题库里取
        # 简答题只选「设问分值合计 = 本节分值」的案例（10 分），避免节标题写「共10分」
        # 而参考答案分值合计 15 分的矛盾；分值对不上的案例直接淘汰（宁可从别档借调）。
        prefer, ok = None, None
        if sec["type"] == "简答":
            per = sec["per"]
            ok = lambda i: sub_score_sum(i["stem"], i.get("answer")) == per
        deficits = []                                 # [(缺的难度档, 缺几题)]
        for diff, n in sec["mix"].items():
            miss = 0
            for _ in range(n):
                it = pick(btype, diff, prefer, ok)
                if it is None:
                    shortage += 1
                    miss += 1
                    continue
                items.append(take(sec, it, None))
            if miss:
                deficits.append((diff, miss))
        # 缺口就近借调：先借中、再借易/难，借到就补，借不到才报缺口
        for diff, miss in deficits:
            order = BORROW_ORDER.get(diff, ["中", "易", "难"])
            for _ in range(miss):
                got = None
                for alt in order:
                    cand = pick(btype, alt, prefer, ok)
                    if cand is not None:
                        got = (cand, alt)
                        break
                if not got:
                    break
                it, alt = got
                items.append(take(sec, it, f"{diff}→{alt}"))
                notes.append(f"{sec['type']}：{diff}档不足，从{alt}档借调 1 题")
                shortage -= 1
        if shortage > 0:
            gaps.append(f"{sec['type']}整类题量不足，还差 {shortage} 题，无法凑满 {sec['count']} 题")

        got_n = len(items)
        score_sum = got_n * sec["per"]
        label = f"{sec['name']}（" + (f"每题{sec['per']}分，共{sec['count'] * sec['per']}分"
                                      if sec["type"] not in ("案例", "简答") else f"共{sec['per']}分") + "）"
        tpl = GUIDE.get(sec["type"], "")
        sec_out = {"name": label, "type": sec["type"], "bank_type": btype,
                   "per": sec["per"], "expect": sec["count"], "items": items,
                   "score_sum": score_sum,
                   "guide": _clean_guide(tpl.format(count=len(items), per=sec["per"],
                                                    total=score_sum)) if tpl else ""}
        if sec["type"] in ("案例", "简答"):
            # 答题区行数：每分 1.2 行，取整后夹在 6—24 行之间（10 分 → 12 行）
            sec_out["answer_lines"] = max(6, min(24, int(round(sec["per"] * 1.2))))
        sections.append(sec_out)

    total_score = sum(s["score_sum"] for s in sections)
    total_count = sum(len(s["items"]) for s in sections)

    if args.period:
        period = args.period
    else:
        period = "第1期"
    title = args.title or f"{date.today().year}年{date.today().month}月业务培训测试题（{period}）"

    paper = {
        "meta": {
            "title": title,
            "period": period,
            "duration": args.duration,
            "total_count": total_count,
            "total_score": total_score,
            "generated_from": bank.get("source_url", ""),
            "bank_fetched_at": bank.get("fetched_at", ""),
            "seed": args.seed,
            "post_weights": weights,
            "exclude_keywords": excl,
        },
        "sections": sections,
        "gaps": gaps,
        "notes": notes,
        "dist": {
            "by_type": dict(Counter(i["type"] for s in sections for i in s["items"])),
            "by_diff": dict(Counter(i["difficulty"] for s in sections for i in s["items"])),
            "by_module": dict(Counter(i["module"] for s in sections for i in s["items"])),
            "single_answer": dict(answer_used),
            "judge_answer": dict(judge_used),
            "status": dict(Counter(i["status"] for s in sections for i in s["items"])),
        },
        "skipped": dict(skipped),
    }
    json.dump(paper, open(args.out, "w", encoding="utf-8"), ensure_ascii=False, indent=1)

    print(f"组卷完成：{total_count} 题 / {total_score} 分 → {args.out}")
    want_diff = dict(sum((Counter({k: v}) for s in struct_use for k, v in s["mix"].items()),
                         Counter()))
    print("  难度：", paper["dist"]["by_diff"],
          " 目标 易%d/中%d/难%d" % (want_diff.get("易", 0), want_diff.get("中", 0),
                                    want_diff.get("难", 0)))
    print("  模块：", paper["dist"]["by_module"])
    print("  单选答案：", paper["dist"]["single_answer"],
          " 目标 " + "/".join(str(SINGLE_ANSWER_QUOTA.get(k, 0)) for k in "ABCD"))
    print("  判断对错：", paper["dist"]["judge_answer"],
          " 目标 %d/%d" % (JUDGE_QUOTA.get("对", 0), JUDGE_QUOTA.get("错", 0)))
    print("  状态：", paper["dist"]["status"])
    if skipped:
        print("  跳过：", dict(skipped))
    if notes:
        print("  借调：", "；".join(notes[:8]))
    if gaps:
        print("\n⚠ 题库不足，缺口：")
        for g in gaps:
            print("   -", g)
        sys.exit(2)


if __name__ == "__main__":
    main()
