# 科研 PDF 文档解析 Skill（sci-pdf-parser）

把真实科研 PDF 解析为**可核验、可回看原文**的结构化结果，重点解决四个高频难点：

| 难点 | 本 Skill 的机制 |
|-|-|
| 提得全 | 逐字提取正文/题注/脚注/参考文献 + 页眉页脚分离，无文字层页面检测 |
| 排得对 | `parse.py` 按 x 位置聚类分栏，左栏先右栏后、栏内自上而下，通栏元素单独成段 |
| 拆得清 | 章节层级（编号+字号加粗）、表格行列与合并单元格、公式上下标/希腊字母保真 |
| 核得回 | 每个元素带 `page + bbox` 定位，读不出处显式标注，不靠猜补齐 |

## 目录

```
SKILL.md                  Skill 本体（触发、规则、工作流、异常处理）
scripts/parse.py          版面感知解析脚本（PyMuPDF 优先，pdftotext 回退）
templates/result.json     结构化结果模板
README.md                 本文档
```

## 依赖

- Python 3（脚本仅用标准库）。
- PDF 解析：优先 PyMuPDF（`pip install pymupdf`，含表格 find_tables 与字体/坐标信息），无则回退 `pdftotext -layout`（poppler）。
- OCR（仅扫描件）：平台 ocr-tool，或 Tesseract。

## 使用流程（一次完整解析）

```bash
# 1. 读输入：/input/case.json（case_id + output_contract）、/input/task.md、真实 PDF
# 2. 版面感知提取
python3 scripts/parse.py paper.pdf -o /app/work/parsed.json
# 3. 阅读 parsed.json，按 SKILL.md 第 3 步规则修正：阅读顺序 / 页眉页脚 / 章节 / 表格 / 公式
# 4. 汇总结构化结果，写 /app/output/result.json（含所有 output_contract 字段 + case_id）
# 5. 对最终 result.json 做结构审计并修复 errors
python3 /skills/weekly-skill/scripts/audit.py --kind parse --case /input/case.json --result /app/output/result.json --report /app/work/audit.json
# 6. 审计通过后仍须按 SKILL.md 自检清单回看原版面
```

## 输入 / 输出约定

- **输入**：`/input/case.json`、`/input/task.md`、真实 PDF（解析时拿到的是原始 PDF，不含预提取答案层）。
- **输出**（`/app/output`）：
  - `result.json` — 结构化结果，必含 `case_id`、`status`、`output_contract` 全部字段、`elements`、`tables`、`sources`、`evidence`、`uncertainty`、`change_log`；
  - `parsed.json`（工作目录）— 脚本的中间解析结果。

## 元素 kind 约定

`title / authors / abstract / keywords / heading / body / caption / table / formula / reference / footnote / header_footer`；`heading` 带 `level`（1/2/3…）。

## 异常与失败处理

- 加密 PDF → `status=failed` + 提示需密码。
- 无文字层 / 扫描件 → `pdftoppm -r 200` 渲染 → OCR，低置信逐页标 `[[待核]]`。
- 图片型表格 / 公式 → 占位符 `[[图片表格]]/[[图片公式]]`，不臆造数值。
- 乱码 / 缺页 / 页码错乱 → 按实际标注，并在 `uncertainty` 说明。

## 限制

- 图表与公式按结构元素识别，不要求理解其科学含义。
- `parse.py` 的多栏/表格判定是启发式，可能误判；以人工核对为准。
- 正式案例输入、白板与测评分由平台提供，本仓库不预置任何正式案例答案。
