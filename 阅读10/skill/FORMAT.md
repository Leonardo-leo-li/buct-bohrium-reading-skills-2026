# 笔记字段与最小示例

`evidence_notes.py index` 输出输入文件名、内容 SHA-256、抽取方式、章节及原文块。`S01:P0002:B0003` 代表第一个输入、PDF 物理第 2 页、第 3 块。`T` 表示纯文本或无可靠分页的文件中的文本段。相同输入顺序和抽取方式可重复生成锚点。切换抽取方式时重新审查已有锚点。正文用来源文件及可见位置，锚点可补充定位。

`notes.json` 是工作格式。顶层为 JSON 对象，含 `claims` 数组。条目字段如下。

| 字段 | 含义 |
|---|---|
| `id` | 可检索的唯一条目名，例如 `result-heat-flow`。 |
| `category` | `research_question`、`data`、`method`、`result`、`conclusion`、`limitation`、`other`。 |
| `section_id` | 原章节对应索引 ID，可从 `catalog` 查询。已支持的主张要求有原章节依据。仅供汇总的缺口可省略。 |
| `status` | `supported` 原文明示支持。`not_reported` 已检查范围内未报告。`uncertain` 原文不足、歧义或无法读取。`conflict` 两个可定位来源给出冲突表述。 |
| `text` | 保持原范围的一条主张或一条明确的缺口。字面数值引用原始写法，保留区间、符号、百分号和单位。 |
| `evidence` | 若干 `{ "anchor": "索引块 ID", "quote": "块内连续短摘录" }`。对照位置优先查原文。 |
| `conditions` | 可选数组。每项含条件 `text` 和对应的 `evidence` 数组。 |
| `reason` | 存在缺口、冲突或不确定时填写检查范围、影响和原因。 |

只给 `supported` 主张输出确定性的陈述语气。证据短引有必要保留相关测量对象、条件或比较组，脚本对文本匹配成功无法替代语义核对。`find` 只按关键词筛选候选块，按需查看相邻段落或原图。

## 最小示例

虚构 `demo.md`，仅用于解释格式：

```md
# Results

At 20 °C, panel A conducted 12 W under steady load.
```

运行 `python3 evidence_notes.py index --input demo.md --out index.json`。首段锚点为 `S01:T0001:B0002`，章节为 `S01:H0001`。示意 `notes.json`：

```json
{"claims":[{"id":"panel-A","category":"result","section_id":"S01:H0001","status":"supported","text":"Panel A conducted 12 W under steady load.","evidence":[{"anchor":"S01:T0001:B0002","quote":"panel A conducted 12 W under steady load."}],"conditions":[{"text":"20 °C","evidence":[{"anchor":"S01:T0001:B0002","quote":"At 20 °C, panel A conducted"}]}]}]}
```

运行 `python3 evidence_notes.py audit --index index.json --notes notes.json --report audit.json --markdown notes.md`。示意结果有一条有效结果、两项经匹配证据、以及未覆盖其余类别的提醒。

反例仍使用原锚点和原摘录，但把条目改成 `Panel A conducted 21 W under steady load.`。核验会退出 2，并报告 `panel-A: literal value '21' missing from verified excerpts`。把原摘录改成 `panel A conducted 21 W` 也会被拒绝，因为该句不在所声明的块中。修正结果和引文后再输出笔记。

原文件和笔记手工对应到官方 `output_contract`。使用 `python3 evidence_notes.py check-result --case <case.json> --result <result.json>` 检查它能识别的显式必需项。
