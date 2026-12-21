# 组卷排版 Skill（A3 双栏试卷排版引擎）

> **从题库取题 → 配平 → 自动排版 → 自检 → 出卷。** 把题库里的题排成一张可直接下发印制的 A3 横向双栏纸质试卷（恰好 2 页），一次交付答案版、空白卷与《命题依据对照表》。

[![License: MIT](https://img.shields.io/badge/License-MIT-yellow.svg)](LICENSE)
[![Python 3.9+](https://img.shields.io/badge/Python-3.9%2B-blue.svg)](scripts/)

---

## 它做什么

三件事同时成立才算完成：

1. **版式达标**——A3 横向双栏、恰好 2 页、四栏齐平；不靠眼睛看，靠脚本量。
2. **结构合规**——默认 41 题 / 100 分 / 40 分钟（单选 20×2 + 多选 10×3 + 判断 10×2 + 简答 1×10），难度 20:15:6，单选答案 5/5/5/5、判断 5/5，不连续三题同字母。
3. **交付齐整**——答案版 PDF、空白卷 PDF、答案版 docx、空白卷 docx、命题依据对照表 xlsx。

## 流水线

| 步骤 | 脚本 | 做什么 |
|---|---|---|
| 取题 | `fetch_bank.py` | 飞书多维表格 → `bank.json`（按业务模块剔除、按状态过滤）；支持 `--from-csv` 离线快照兜底 |
| 配平 | `plan_paper.py` | 按题型/难度/答案字母/模块配额选题 → `paper.json`（含缺口与借调报告） |
| 排版 | `build_paper.py` | 逐题测高 → 连续分段 DP 装箱到 4 栏 → 字号/行距二维求解 → 答案版 + 空白卷两份 HTML |
| 渲染 | `render_pdf.py` | HTML → PDF，校验页数必须为 2、纸张必须 420×297mm |
| 可编辑 | `export_docx.py` | 出 A3 横向双栏 docx（固定行距锁高度，Word 里也是 2 页） |
| 自检 | `qc_layout.py` | 12 项量化检查：页数、每栏不溢出、四栏余隙、题号连续、答案括号、无彩色、括号不折行、答题区行数、每节指导语……任一不过不许交付 |
| 依据表 | `export_basis.py` | 出《命题依据对照表》xlsx，一题一行，带题库序号、依据条款原文、分值、难度、审核状态 |

版式常量集中在 `scripts/paperlib.py` 顶部；改版式只改那里。核心参数（A3 横向 420×297mm、页边距上下 15mm/左右 18mm、栏间距 10mm、4 栏）与 15+ 条版式硬指标见 `references/版式硬指标.md`。

## 目录结构

```
exam-paper-layout-skill/
├─ SKILL.md                    主文件：铁律、工作流程（Step 0–6）、默认值、自检清单、已知坑位、变更记录
├─ references/
│  ├─ 版式硬指标.md            每条版式要求逐条对应到参数与代码位置
│  └─ 本机实操要点.md          Chrome 打印 PDF、测高、lark-cli、Word 计页等实测踩坑
└─ scripts/
   ├─ paperlib.py              版式常量 + CSS + Chrome 打印/测高探针
   ├─ fetch_bank.py            取题（飞书 cells-get 或 CSV → bank.json）
   ├─ plan_paper.py            选题配平（STRUCT / 难度 / 答案配额 / 避重 / 模块限额）
   ├─ build_paper.py           排版引擎（测高→装箱→齐平→两份 HTML）
   ├─ render_pdf.py            HTML → PDF 并校验页数纸张
   ├─ export_docx.py           出可编辑 docx（依赖 python-docx）
   ├─ qc_layout.py             交付前 12 项自检
   └─ export_basis.py          出《命题依据对照表》xlsx
```

## 环境要求

- Python 3.9+；导出 docx 需 `pip install python-docx`
- 本机装有 Chrome 或 Edge（无头打印 PDF、探针测高用）
- 飞书在线取题需另装 `lark-cli` 并完成用户身份授权（`lark-cli auth status`）；不想配飞书就用 `--from-csv` 吃 CSV 快照
- Windows 下脚本已处理 `.CMD` 包装、Chrome 绝对路径等坑；Linux/macOS 需把 Chrome 路径改到 `paperlib.py` 的 `CHROME_CANDIDATES`

## 快速开始

```bash
# 1. 取题（飞书表格；或 --from-csv 题库快照.csv）
python scripts/fetch_bank.py --url "https://xxx.feishu.cn/wiki/xxx?sheet=<sheet_id>" --out bank.json

# 2. 配平（可加 --audience / --exclude-from / --module-cap / --module / --structure）
python scripts/plan_paper.py --bank bank.json --out paper.json --period "第1期"

# 3. 排版（出 out/ 下两份 HTML）
python scripts/build_paper.py --paper paper.json --outdir out

# 4. 出 PDF + 可编辑 docx
python scripts/render_pdf.py --dir out
python scripts/export_docx.py --paper paper.json --report out/layout_report.json --outdir out

# 5. 自检（12 项全部通过才交付）
python scripts/qc_layout.py --answer "out/……_答案版.html" --blank "out/……_空白卷.html"

# 6. 出命题依据对照表
python scripts/export_basis.py --paper paper.json --out "命题依据对照表.xlsx"
```

## 数据格式

- **`bank.json`**：`{source_url, sheet_id, fetched_at, status_policy, excluded_modules, total, dropped, items[]}`，`items` 每题含 `bank_row / bank_no / module / subtag / type / stem / options / answer / source / basis / audience / post / difficulty / status / reviewer / remark`（对应题库 20 列 A—T）。
- **`paper.json`**：`{meta, sections, gaps, notes, dist, skipped}`；`meta` 含 `title / period / duration / total_count / total_score / generated_from / seed / post_weights / exclude_keywords`。

**本仓库不含任何真实题库与试卷数据**（`bank.json`、`paper.json`、`out/` 均未随库发布），请自备题库数据。

## 默认值与可调项

| 项 | 默认（在 `plan_paper.py` / `fetch_bank.py` 改） |
|---|---|
| 卷面结构 | 单选 20×2 + 多选 10×3 + 判断 10×2 + 简答 1×10 = 41题/100分；`--structure no-case` 为无简答卷（40题/100分） |
| 难度配比 | 易20 : 中15 : 难6（5:3.5:1.5），缺口就近借调并留痕 |
| 答案散开 | 单选 5/5/5/5、判断对错 5/5，不连续三题同字母 |
| 默认标题 | `{年}年{月}月业务培训测试题（{期号}）` |
| 剔除模块 | `EXCLUDED_MODULES`（默认示例：临时/永久排水户管理、行政审批管理）+ 题干关键词 `DEFAULT_EXCLUDE`，按你的题库改 |
| 简答题 | 取题库「案例」中设问分值合计 = 10 的题；每分 1.2 行 × 8mm 作答横线（10 分 = 12 行） |

## 实测踩坑记录（节选）

- Chrome 写 PDF 必须用绝对路径，相对路径报「拒绝访问」且退出码仍为 0
- 测高漏算 margin → 一律用 padding，否则最后一行被 `overflow:hidden` 静默裁掉
- 答案括号必须整块 `white-space:nowrap`，宽度按题型写死，防止「（」在行末、「）」掉下一行
- 答案版案例题不印作答横线；空白卷按分值给行数
- `export_docx.py` 用固定行距锁行高，Word 里与 PDF 换行基本一致；最终页数仍以 PDF 为准
- 更多见 `references/本机实操要点.md` 与 `SKILL.md`「已知坑位」「变更记录」

## 脱敏说明

公开版已去除：真实题库/试卷数据、公司名称、飞书表格 ID、个人本机路径与内部附件编号；默认示例中的业务模块名（排水户管理等）保留为可替换的默认值。

## License

[MIT](LICENSE) © 2026 txj1006
