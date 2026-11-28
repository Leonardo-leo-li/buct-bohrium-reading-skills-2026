---
name: evidence-grounded-literature-notes
description: 依据给定科研论文生成与原章节对齐的结构化阅读笔记，并校验结论、方法条件、数据、局限和逐条原文证据。用于文献总结、论文卡片、证据定位和笔记复核。
---

# 可复核的论文结构化笔记

目标是得到可拿来比较的论文笔记，关键发现可以直接查回原文。保留论文的论证顺序和条件。每个结论只表述一个可核对的主张，把作者的讨论、实验观察和读者的推断分开。

## 准备

先完整阅读当前案例的 `/input/case.json` 和提供的 `task.md`，确认案例 ID、材料清单、要求覆盖的章节与字段、`output_contract` 和单位约定。用实际文件判断文档内容，标题标签仅用于导航。对范围外的内容少写。不要读取未提供的案例或自行替换官方材料。

使用 `/skills/weekly-skill/evidence_notes.py`。相对安装布局不同时，从已加载的 Skill 目录定位脚本。脚本使用 Python 3.9+ 标准库，PDF 优先使用环境的 `pdftotext`，其次尝试已安装的 `PyMuPDF`、`pypdf`。查阅 `environment/resources.yaml` 确认当前提供的工具。无需安装依赖或联网请求服务。工作文件写到 `/app/work`。

## 执行

1. **建立原文索引。** 对要求覆盖的原文执行如下命令。多份原文重复 `--input`。PDF 使用物理页次，TXT、Markdown、DOCX 使用文本段编号。保留索引中的抽取警告。

   ```sh
   mkdir -p /app/work /app/output
   TOOL=/skills/weekly-skill/evidence_notes.py
   python3 "$TOOL" index --input /input/<实际论文文件> --out /app/work/evidence-index.json
   python3 "$TOOL" catalog --index /app/work/evidence-index.json
   ```

   查看目录和锚点后，如果原文中有脚本未识别的章节标题，先回到原文核实标题文字与对应锚点，再将确切的 `anchor: title` 写入 `/app/work/heading-map.json`，例如 `{"S01:P0002:B0007":"Study design"}`，并用 `index --heading-map /app/work/heading-map.json` 重新建索引。映射只在所指锚点开始新章节，保留该块全部原文；若锚点块同时含标题和正文，应继续核实其内容与后续边界。索引警告中如有未找到的映射锚点，先修正锚点，不得当作已生效。

2. **按论文顺序查找证据。** 先看章节目录及相关原文片段，再按任务检索。实际章节名称优先，自动切分结果仅供导航。按六类向下补齐或标记缺口：研究问题、数据、方法、结果、结论、局限。将结果中的对照组、测量口径、分析集、条件、变化方向、数值、单位和不确定性放在对应条目内。图表需要核对标题及表头，保留真正支持该结论的行列或图面位置。发现图表位置与文字解释不一致时，查阅原图和说明。逐项检查需求覆盖，无需反复读取整篇论文。

   ```sh
   python3 "$TOOL" find --index /app/work/evidence-index.json --query '具体变量或术语' --limit 8
   ```

3. **生成证据笔记。** 在 `/app/work/notes.json` 使用 `FORMAT.md` 的字段。把每条原文证据写作短而完整的逐字摘录，避免只引用孤立数字。涉及条件的定量结果，应给出条件本身的来源。推断由作者明确提出时归因给作者，额外推断应区分依据与假设。原文没报告、版面读不清、材料冲突分别写出原因。冲突保留双方证据。翻译后的条目也使用原语摘录验证。首先保存可核实的部分，缺失信息按原案例要求标记。

4. **核验再整理成品。** 运行审计并针对错误回查原文。将真实的数字、原始单位和结论适用范围对应到同一证据链。核验器校验锚点、逐字匹配、字面数值、条件和覆盖情况，论断语义、统计解释、图表对齐和跨页阅读顺序仍需人工式回查。正确处理单位警告并保持原单位，除非案例明确要求换算。若要求换算，在笔记保留可审计的原值并在 `result.json` 说明计算与来源。

   ```sh
   python3 "$TOOL" audit --index /app/work/evidence-index.json --notes /app/work/notes.json \
     --report /app/work/audit.json --markdown /app/work/notes.md
   ```

5. **按原合同写结果。** 在 `/app/output/result.json` 使用官方原案例 ID，并按 `output_contract` 原字段名和类型组织主结果、证据、来源和运行状态。若题面允许伴随文件，把实际使用的 `notes.md` 或结构化笔记放在 `/app/output`。如果合同要求单独的证据表或其他文件，按合同生成并检查引用相符。输出只包含当前案例实际结果。保留真实的覆盖限度、异常和修改记录。工具里的 `check-result` 只检查它能识别的显式必需键，仍需查看原合同的类型、嵌套和文件要求。

   ```sh
   python3 "$TOOL" check-result --case /input/case.json --result /app/output/result.json
   ```

## 抽取异常

- PDF 页次从第一页起计数。遇到封面或不同的印刷页码，分别记录物理页与真实印刷页码。双栏串行、表格错位或公式字符不可靠时，打开局部渲染图核对，引用真实列和单位。损坏、未提供或无法访问的部分以原案例状态字段报告。
- 只有在环境确有可用的 PDF 渲染或 OCR 工具且内容已核对时，才使用文本替代。将每个物理页的核对文本按顺序用单个换页符分隔，保留空页占位，传入 `index --input paper.pdf --paged-transcript paper.pdf reviewed-pages.txt ...`。核对扫描识别质量及物理页数，保留抽取方式。读不清的字符和数值直接标为不确定。
- 单页没有正确章节名或章节跨页，使用原文标题和实际位置登记。索引的段编号只作为辅助位置。表格或公式仅视觉可见时，可按输出合同在结果补上经核对的视觉证据位置，并说明自动核验覆盖范围。
- 长文优先查看目录、方法、结果、局限和任务指定位置。跨章节分段运行，将原始论证关系合并后再验收。

`FORMAT.md` 提供字段和一个最小调用示例。示例只用于对齐格式，不能作为实际案例结果。
## Final case pass

Reopen the original case contract and `/app/output/result.json`; verify the original `case_id`, required fields, and field types are preserved. Run the evidence audit on the completed notes and read the audit and Markdown export back. For every supported claim, compare the original passage with the claim's subject/entity, predicate or relation, polarity, comparator and direction, values and units, conditions, scope, and qualifiers such as uncertainty or exceptions. The exact-quote and literal-value audit proves only that the cited text and checked values occur at the anchor; it does not prove that the evidence supports the claim's meaning. Resolve each mismatch against the original, or mark it for review as uncertain/partial; never silently accept an unresolved claim as supported. Confirm every referenced artifact exists under `/app/output`; report any unchecked portion as partial.
