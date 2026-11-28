---
name: pdf-reading-evidence
description: 恢复科研 PDF 的单栏、双栏与跨栏阅读顺序，为文字、章节、题注、表格和公式保留物理页与区域定位。用于论文解析、逐项提取和需要原文依据的问答与核验，含扫描页和乱码的接管流程。
---

# 科研 PDF 阅读与证据定位

## 先锁定交付要求

1. 读取 `/input/case.json`、实际给出的 `task.md` 和材料清单。以原件辨认文档、版本和待答问题。记录原 `case_id`、`output_contract` 的字段名、类型与指定产物。查看 `environment/resources.yaml` 确认本次环境可用的工具。
2. 对每份相关 PDF 分别建立索引。全篇解析先覆盖全部物理页，定向问答先按问题定位，收录术语、别名、量词和可能出现的图表编号，再看所定位页面前后是否有接续或限定条件。

## 建立页证据索引

```bash
mkdir -p /app/work /app/output
python3 /skills/weekly-skill/pdf_evidence.py "$PDF" \
  --json /app/work/paper.index.json --markdown /app/work/paper.reading.md
```

`$PDF` 指实际材料的路径。多个输入各用独立输出名。脚本随本 Skill 提供，使用 Python 3.9+。默认尝试环境已有的 Poppler `pdftotext -bbox-layout`、PyMuPDF、pdfplumber，依次选取提供文字框的可用后端。可选 `--backend poppler|pymupdf|pdfplumber`，可用 `--pages 1,3-6` 控制写出的物理页范围。检测重复页眉时使用整份文档。运行无需网络、密钥或外部服务。独立部署时可使用系统的 Poppler 工具包，也可在 Python 环境安装 PyMuPDF 或 pdfplumber。索引记录实际后端及版本。

- JSON 中 `pages[].lines` 按页面几何顺序保存每个词框集合的行片段、文本及 `bbox`。`body_order` 给出建议阅读顺序，`regions` 为区域与片段索引，`margin_candidates` 可恢复所有页边候选文字。脚本检查每个行片段恰好归入正文顺序或页边候选。坐标单位为 PDF 点，原点在页面左上角，物理页从 1 开始。印刷页码只有核对画面后才另记。
- 栏缝由左右行的垂直配对和空白共同支持。有证据的跨栏行切分区域，区域内先左后右。页眉页脚候选需要页边位置和跨页重复，页边单独数字为页码候选。保留原行末断字符、特殊字符和换行。词间空白来自重建，版面中的字距、上下标和跨行连字符须核对原图。
- `review_pages` 提示无文字层、列序冲突、疑似表格或异常字符等情况。非零退出时仍查看写出的 JSON 内的 `backend_attempts` 或 `error`。`extracted` 表示脚本完成索引，重点证据仍须回看对应原页。
- 示例（接口示意）将 `$PDF` 设为自己的双栏 PDF 后运行上方命令。假设物理第 2 页左栏第三个片段为 “2. Methods”，条目可为 `{"line_id":"p0002-l0005","bbox":[54.8,120.2,115.0,132.1],"text":"2. Methods","hint":"heading_candidate"}`。使用时从实际索引取编号、坐标和文字。

## 用原页核对结构与关键词

- 以 `paper.reading.md` 浏览，按 `physical_page`、`line_id` 查 JSON。对每个支撑关键结论的片段核对实际页；正文写清章节或图表编号，表格写清行列及单位，公式写清编号和符号。运行环境有渲染工具时，可把目标页转为图片并检查，如 `pdftoppm -cropbox -f 2 -l 2 -r 180 -png "$PDF" /app/work/page`。坐标裁切需按渲染分辨率从点换算到像素，先确认工具使用的页面裁切框与索引一致。
- 逐页检查标题、作者和单位、摘要、章节、题注、脚注和参考文献这些与任务相关的结构。题注和浮动对象按原页独立定位。段落接续前核查两页或两栏的缩进、语句与段落边界。保留未确认的换行及断字符。参考文献只支持该项引文在论文中出现。
- 判读表格时先标出表头各层、行标签、单位、跨行跨列与脚注符号，再逐单元格提取。续表需核对表头及行号，目视确认表格行列对齐。保留空白、破折号、0 和未报告各自的原始表示。长表可交付带页码和行列标签的 CSV 或 JSON，关键行另加来源定位。公式转录时按原图比对上下标、希腊字母、上下限、负号和式号，无法辨认的符号记录其所在位置。
- 空白或稀疏文字页先渲染，区分确实无内容、图像型页面和文字解析异常。图片型表格、无文字页或乱码片段，使用环境声明的 OCR 工具处理相关区域，保留物理页、识别工具、复核后的关键数字及未读字符。OCR 输出的顺序和数值与图像逐项比对。遇到加密、文件损坏、工具缺失或不可辨认时保留已验证页面，注明原因、页或区域和人工接管步骤。
- 多于两栏、竖排、从右向左或跨栏图表附近的阅读顺序依原图确认。对相互矛盾的正文、表格、脚注或材料版本分别引用位置与原值，解释哪一项仍待确定。

## 按原契约写出结果

- `/app/output/result.json` 保留原 `case_id` 及 `output_contract` 的全部字段、位置和类型。逐项完成案例要求的实际答案或解析产物；页索引、抽取日志、方法说明和待办计划只能作为依据或补充，不能代替答案。按契约写入每项主结果、实际输入标识、来源定位、运行状态和不确定性。若契约允许独立的文件型产物，写入 `/app/output` 并在结果中按约定引用。可另交与任务相关的可检索页索引，包含物理页、章节/图表号、原文与片段坐标。把处理步骤及人工更正记入契约规定的运行记录或说明。
- 对每个关键答案给出足以复核的依据链：定位到物理页和具体区域、文本行或表格单元；简述如何从该处得到答案。若有计算，列出源值、公式、单位与结果；若为直接提取或判断，指出对应原文及必要限定条件。不要把解析器的页序建议、OCR 结果或关键词命中单独当成已核实的结论。
- 对照原题逐项验收，分别标记材料缺失、材料内未报告、局部无法辨认、材料冲突和工具失败。答复中的计算值带输入依据、公式和单位；科学判断写明出处与原文条件。先保存已有证据和部分结果，修复或补核后更新同一份交付。
- 本流程验证的是输入 PDF、几何顺序与证据定位。正式案例及与基线的增益使用平台实际记录。
## Final case pass

Before finishing, reopen `/input/case.json`, `/app/output/result.json`, and every file named by the result. Preserve `case_id` and every field in `output_contract` at the contract-defined location and type. Confirm each cited PDF page is a physical page and each line ID or coordinate exists in the actual index; verify high-impact passages against the rendered page. Keep final deliverables under `/app/output`. If parsing or visual review is incomplete, mark the result partial and name the affected pages and reason.
