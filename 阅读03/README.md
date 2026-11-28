# 可核验的逐段文献翻译

翻译段落时保留原文位置、章节次序和学科术语。交付双语对照与审计记录，逐句检查数字、单位、公式和引文，并按单元格核对表格中的关键值。

- `submission/SKILL.md` 说明如何读取原始论文、准备原文台账、分批翻译和验收。
- `submission/FORMAT.md` 提供从原文到译文报告的可运行最小示例。
- `verification/test_translate.py` 使用合成材料重现跨句数值调换、逐格错位、引文漂移和源文缺失。

```sh
python3 -B verification/test_translate.py
```

以上测试验证格式、事实字面量和来源链接。译文语义、概念指向和 PDF 阅读顺序仍需对照原文。
