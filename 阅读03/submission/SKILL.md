---
name: traceable-paper-translation
description: Translate assigned passages or complete scientific papers into auditable bilingual text. Preserve paragraph and sentence anchors, enforce a case glossary, protect scientific literals and locate missing or uncertain content. Also supports auditing a supplied translation against the original.
---

# 可追溯文献翻译

用原文区块台账保存范围和顺序。Agent 逐段翻译和复核语义，脚本负责术语回填、对齐、断点续译与受保护项检查。默认保留可编辑的双语 Markdown 和 JSON。运行接口见 [FORMAT.md](FORMAT.md)。

## 1. 定范围，读实际材料

- 先读 `/input/case.json`、案例 `task.md`、文件和 `output_contract`。以案例指定的范围、语言、术语、格式和评价字段为准。标注输入文件、材料编号和所需章节，逐项处理要求的标题、正文、图表题注、表头、表注、公式和可见引用。没有目标语言且问题使用中文时译成中文并记下假设。
- PDF 先用可用文字层工具取页文本，核对实际阅读顺序、印刷页码、双栏、图片公式和多列单元格。必要页渲染检查。可用时对扫描页做 OCR，再对照页图核查易混字符、数学符号、数字和单位。跨页或跨栏的同一段合并成一项，保留所有位置。去掉确认为页眉页脚的重复文本和软折行，保留有意义的连字符。图表内容贴近题注位置处理，保留图表、子图和列名。
- 建 `/app/work/inventory.json`，按原文阅读顺序记录区块。简单单栏或已整理的段落文本可先运行 `seed.py` 生成候选台账，再回到原文复核边界与遗漏。定位写文件名加 PDF 页序/印刷页码、节名、段号、图表或表格行。每个可翻译的标题、段落、题注和注释都要列出覆盖完整内容的有序句子锚点；标题或图题等片段按一个锚点记录。逐句对照原文检查锚点边界与顺序，不能仅凭自动切句。按任务预期补齐确实无法读出、缺失或冲突的占位项，说明具体位置和接管办法。
- 先锁定用户术语和原文已有定义，再选会影响理解的核心术语。每个译名写依据，已公布的译法写明来源，按上下文选定的译法说明理由。只把同一个含义下稳定的拼写、复数或短语放入别名。对可能多义的缩写用上下文消歧，避免全篇误锁。

## 2. 批量翻译，逐段留存

```bash
S=/skills/weekly-skill
W=/app/work
O=/app/output
python3 -B "$S/translate.py" prepare "$W/inventory.json" "$W/ledger.json"
python3 -B "$S/translate.py" audit "$W/ledger.json" "$O"
python3 -B "$S/translate.py" batch "$W/ledger.json" --start 1 --count 8
```

- 用当前批的区块 ID 翻译。相邻原文用于消解指代、术语和句间衔接，译文只写本区块。优先复制受保护标记，段内可因目标语言语序移动标记，但数值要跟原对象和条件走，引用紧跟它支持的主张。科研表格维持行序、列序、空单元格与表注。无须翻译的公式、书目信息或原文已是目标语言的行，按案例用 `mode: preserve`。
- 批量保存译文分片，记录同一 `ledger_digest`。表图号等在目标语言的常规译写可以正文直写，脚本核对支持的标记形式。原文使用符号外观区分结论时优先原样保留。无 LaTeX 定界符的已核对公式、非常用单位或引文可添加 `protected_literals`。只在逐句检查以后写 `meaning_checked: true`。
- 语义复核优先核对比较对象和方向、指代对象、定语所指、否定范围、条件和例外、置信语气、因果与相关、观察与推测，以及每个数值和引文所依附的命题。原文的限定条件随各自结论保留。用 `decisions` 记录关键译法和依据。每个 `sentence_anchors` 都必须用且只用一条 `sentence_pairs` 记录对应的确切译文句；审计会把缺失映射标为待核。逐句核对数值、公式、引用、否定和限定条件是否落在对应句，并检查跨句调换或限定语漂移。若有两种合理译法，在该段注明原文短语、所选译法和另一种解释的影响。看不清的符号与缺失区域回到原页，证据有限时在对应段落留空或说明状态。
- 先保存可交付的部分，每完成若干批就重跑审计。可按大小改变批次，避免拆开跨页接续段。发现确凿源文边界错误时重建台账，逐条核实旧稿的源文和位置后迁移到新 ID 和新摘要。保留源文件。

## 3. 对齐审计与实际交付

```bash
python3 -B "$S/translate.py" audit "$W/ledger.json" "$O" "$W"/draft-*.json
```

- 查看 `translation.json` 中的 `audit_issues` 和每个区块状态。先纠正缺段、串段、数值单位、公式、遗漏引文和表格列，再调整译文。脚本能发现其识别范围内的字面改动和计数差异。同句数值对换、限定语漂移、对比顺序变化、阅读顺序错误和 OCR 误识别仍需原文对照。
- `translation.json` 记录每段原文、译文、文件与位置、术语、审计和未明项。 `bilingual.md` 提供顺序一致的易读对照。先逐项摘录实际 `/input/case.json` 中 `output_contract` 的字段名、类型和说明，在工作台建立字段—证据—输出路径核对表；不要把 `translation.json` 当作 `result.json`。然后把真实内容和路径写入 `/app/output/result.json` 的每个原始合同字段，并保留 `case_id`、运行状态、证据、不确定项及实际改动。保存后重新解析 JSON，逐个核对字段、类型、非空要求和路径是否存在。若要求答案、复核清单或特定文档，完成相应内容。需要 Office 成品时同步提供实渲染预览。脚本结果中的区块计数只代表实际输入和处理进度。
- 任一范围仍有来源缺失、未翻、语义未核或待核差异时输出部分结果并指出可接续的 ID。整份材料无可判读内容时说明原因并返回无法判断。工具不可用或脚本失败时记录实际原因，以同一结构提供已核实部分，保留未完成点及定位。
## Final case pass

Reopen `/app/output/result.json` and verify `case_id` plus every field and type required by the original `output_contract`. Compare the requested source scope against the ledger: every in-scope block must be translated or explicitly marked `preserve`, `unreadable`, `missing`, `conflicting`, or another supported state. Check that all sentences in translated prose are represented by ordered source anchors and exactly one corresponding sentence pair; confirm that source anchors resolve to the actual file and location, translated and source blocks remain paired, and protected values retain their meaning. Parse all JSON files again and check that every referenced output path exists under `/app/output`. Report omissions or review items as partial rather than implying complete coverage.
