# 输入、输出与复核

版本 1。使用 Python 3.9+ 标准库，运行上传目录内的文件即可。`source_facts.py` 是参赛工作中原创的共享字面检查模块，本目录包含运行副本。术语表随案例编制，依据来自用户指定术语、原文定义或可核查的参考。脚本只处理 Agent 整理的 UTF-8 原文和译文。

## 源文台账

- 顶层字段为 `case_id`、`scope`、`target_language`、`blocks`，可选 `glossary` 和 `scope_notes`。来源完全不可用时，`blocks` 可以为空，同时给出具体范围说明。
- 每项至少填 `source_id`、`locators`、`kind`。可用类型为 `title`、`heading`、`paragraph`、`caption`、`table_header`、`table_row`、`equation`、`reference`、`note` 和 `other`。文件名要能区分多个附件。跨页同一段的每个位置都填入 `locators`。
- `state` 默认 `ready`，需提供 `source`。原文不可读用 `unreadable`，材料缺失用 `missing`，原文实际未报告用 `not_reported`，来源冲突用 `conflicting`。上述问题均需提供 `notes` 数组说明核实范围和具体问题，可附仍可看清的片段。相邻独立可读块照常翻译。占位只对应案例指定或在原文中可确认应有的位置。
- `mode` 默认 `translate`。`preserve` 会逐字回填该区块，适合案例允许保持原样的公式、原语引文和书目信息。表格的表头和每一行独立建项，用 JSON 的 `\t` 分隔单元格，两端的空单元格照录。脚本还会逐格核验识别出的数字等字面项。
- `sentence_anchors` 应完整覆盖每个可翻译叙述区块的全部句子，并按原文顺序逐字填写。脚本验证片段存在、检查锚点间没有未覆盖的非空白源文，并分配形如 `B0001.S1` 的定位；审计要求每个已列锚点恰有一条有效 `sentence_pairs` 译文映射。覆盖检测不能判断语义分句是否正确，因此仍须回到原文核对边界、句序和遗漏。`protected_literals` 用于保护识别规则未覆盖的公式、稀有单位或引文。每个片段须确实存在，彼此不能重叠。建议只填实际需要保护的核心部分。
- 每个术语含 `source`、`target`、`basis`，可选 `aliases` 和 `case_sensitive`。默认匹配大小写变体，易混缩写可用 `case_sensitive: true` 并显式提供采用同义的变体。把会发生歧义的形式排除在锁定表外，按段说明判断。调整术语或原文区块后，重新生成台账摘要。

已按清晰段落整理的 UTF-8 导出可通过下列命令预填，以空行分段，按换页字符保留 PDF 页序。若只导出了 PDF 的第 4 页开始的范围，传 `--first-page 4`。复杂双栏、行距断段、跨页接续、表格和扫描件需以原始页面复核并编辑候选清单。

```bash
python3 -B "$S/seed.py" "$W/extract.txt" "$W/inventory.json" \
  --source-id paper.pdf --case-id "$CASE_ID" --scope '指定页的 Results' \
  --target-language zh-CN --first-page 4
```

## 译文分片与检查结果

按 `batch` 提供的 ID 和摘要写分片，每个 ID 在参加审计的分片中出现一次。分片需匹配当前台账摘要。一个区块可直接提供译文或夹带标记，标记在结果中会回填为原始事实或稳定译名。原文图号 `Fig. 2` 对应 `图2` 属于可比较形式。数量的正负号、精度及单位语义保留。文内引文优先原样使用。对用户提供的已有译文，可按来源匹配后直接写分片，保留待审译文。

区块译文可附 `decisions` 字符串数组，记录该段依赖的句子、术语来源或具体译法依据。对每个 `sentence_anchors` 都必须在 `sentence_pairs` 中提供且只提供一条对应译文，形如 `{"anchor_id":"B0001.S1", "target":"译文中的确切片段"}`，顺序与原文锚点一致。脚本检查片段实际存在且互不重叠，并比较各对照句的受保护项，可在数值、引文等跨句调换时定位差异。

`translation.json` 保留源文与译文、位置、句子定位、句子锚点覆盖标记、术语出处、块级状态和差异。文本区块的 `anchor_coverage_complete` 为 false 时，审计生成 `sentence_anchor_coverage` 并将区块标为 `needs_review`；`reviewed` 意味着提交译文的 Agent 已复核语义，且脚本在检查范围内未发现差异。`preserved` 是按案例原样保留，`source_issue` 标记来源问题，`pending` 标记尚未翻译。退出码 `2` 表示命令或输入结构错误。退出码 `0` 表示文件已生成，覆盖及复核完成情况见报告 `status`。

字面检查覆盖常见数值、单位、区间和不确定度、部分统计表达式、引用、图表号、显式分隔的 LaTeX、DOI 等标识符和人工指定的文字。格式归一仅为比较。非常用单位、无界定符的数学记号、语义和排版须直接对照原文。例如两个值在同一句内互换时，仍需核对每个数值和引用所对应的对象。若条目同时有人工锁定和机器词法歧义，结合原文定位说明，保留审计发现。

## 最小调用示例

下面是合成文本，用于展示接口。将其保存为 `inventory.json`。

```json
{
  "case_id": "synthetic-example",
  "scope": "Example one-sentence result",
  "target_language": "zh-CN",
  "glossary": [
    {"source":"reading speed","target":"阅读速度","basis":"本例指标名称"}
  ],
  "blocks": [
    {
      "source_id":"demo.txt", "locators":["Results, paragraph 1"], "kind":"paragraph",
      "source":"In Fig. 2, reading speed rose by 5% [3].",
      "sentence_anchors":["In Fig. 2, reading speed rose by 5% [3]."]
    }
  ]
}
```

以下命令在当前目录运行，令 `S` 指向含有 `SKILL.md` 的目录。

```bash
python3 -B "$S/translate.py" prepare inventory.json ledger.json
python3 -B "$S/translate.py" batch ledger.json --start 1 --count 1
python3 - <<'PY'
import json
from pathlib import Path

ledger = json.loads(Path("ledger.json").read_text(encoding="utf-8"))
shard = {
    "ledger_digest": ledger["ledger_digest"],
    "translations": [{
        "id": "B0001",
        "text": "图2显示，⟦B0001-T01⟧提高了⟦B0001-F02⟧⟦B0001-F03⟧。",
        "meaning_checked": True,
        "uncertainties": [],
        "sentence_pairs": [
            {"anchor_id": "B0001.S1", "target": "图2显示，阅读速度提高了5%[3]。"}
        ]
    }]
}
Path("draft.json").write_text(json.dumps(shard, ensure_ascii=False), encoding="utf-8")
PY
python3 -B "$S/translate.py" audit ledger.json output draft.json
```

示意输出为 `status: success`，一段已复核。双语对照中 B0001 对应 `demo.txt` 的 Results 第 1 段，译文为“图2显示，阅读速度提高了5%[3]。”。术语依据和句子锚点可在 `translation.json` 中核实。
