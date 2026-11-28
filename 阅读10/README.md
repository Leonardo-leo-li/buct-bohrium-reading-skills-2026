# 可复核的论文结构化笔记

**Evidence-grounded literature notes**

把论文整理成按原章节排列的证据笔记。结论保留实验条件和原文位置，缺失、冲突和抽取失败分别记录。下方的可运行示例用同一份资料核对两个数字。原文支持 5.0 W，误写成 50 W 会被拦截。

Turn a paper into structured notes with links back to the actual source. Keep each result attached to the conditions that make it true. Use the bundled checks to catch citation drift and literal number errors before exporting the notes.

| Review step | What the tool returns |
|---|---|
| Index | Source hash, document sections, physical PDF pages or text blocks, and extraction warnings |
| Find | Candidate source passages with stable anchors |
| Audit | Quote and anchor checks, numeric checks, claim status, conditions, and coverage warnings |
| Export | Markdown notes grouped by original section, with evidence and unresolved items |

The Skill and helper are in `skill/`. The example uses a fictional comparison of two test boards. It contains a supported statement and a variant with one altered number. Both use the same source and anchors.

```sh
python3 skill/evidence_notes.py index --input examples/boards.md --out local/index.json
python3 skill/evidence_notes.py audit --index local/index.json --notes examples/board-notes.json --report local/audit.json --markdown local/notes.md
python3 skill/evidence_notes.py audit --index local/index.json --notes examples/board-notes-wrong.json --report local/rejected.json
```

The first audit should exit successfully. The second should exit with status 2 and identify the unsupported number. Read the full paper to judge whether a source actually entails the claim. Literal checks also leave unit conversions, statistical interpretation, figures and reading order to source review. The tests here are functionality examples. The contest evaluation uses its own cases.

