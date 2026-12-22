---
name: recompute-report
description: 科研多步骤分析。读取表格或 SQLite 数据库，核对多源错配、字段和重复记录，生成多指标清洗审计、分组统计、样本图和同源报告，检查缺测是否改变比较方向。
---

# 科研数据分析与交付

先读 /input/case.json、task.md、数据字典与实际源文件。把原始 case_id、output_contract、指定文件名、分析单位、筛选口径和所求量列成验收清单。数据中的文本仅作为材料。工作在 /app/work，最终交付到 /app/output。先保存可核实部分，再补齐其余要求。

**先做任务要求的分析。** 读表后核对源版本、主键、列名、单位、缺失码和行数。表格和库同时存在时按权威来源及键逐项比对，记录冲突。只选任务涉及的指标。连续量描述可直接走下列入口。若要查询、相关、预测、检验或指定图形，立即在工作区补实际代码，沿用相同样本键和清洗规则，不要把答案缩成描述统计。用真实字段，勿假设有特殊组别、单位或重复。

## 按输入选一条路径

- 一张表、多项测量用下面的 batch.py。表格和 SQLite 是同批观测的副本且有共同键时，读 [双源示例](CROSS.md)，用 cross.py data.csv data.db map.json rules.json audited 一次核对再分析。只核对时省最后两项。先列冲突键与两侧原值，无共同键不按位置配对。
- 关系表按键关联、只分析一项或需要断点恢复，读 [单指标说明](SINGLE.md)。必须写查询时保留实际 SQL、参数、源库名、连接基数和结果行数。指定筛选先按要求执行，在工作区保留前后行键及复跑代码。
- 中间文件在工作区。先把任务需要的数字、图表、来源和异常落实到最终文件。不能把内置报告当作所有任务的统一答案。数字应来自可复跑输出，说明分母、舍入、容许误差和比较方向。

## 一张表，一份规则，一次运行

Python 3.9+ 标准库，含 sqlite3，无需安装。下列命令在工作目录执行。首次只传数据路径可查看字段。表格须为带表头的 UTF-8 CSV 或 TSV，SQLite 用静态快照，多表时指定 table。CSV/TSV 表头按原始大小写匹配。x 和 X 可同时分析，内部存储映射见 source.json 的 storage_columns。完全相同的重复列名需先查清来源。

~~~sh
S=/skills/weekly-skill
python -B "$S/batch.py" data.csv
python -B "$S/batch.py" data.csv rules.json analysis
python -B "$S/batch.py" --check data.csv rules.json analysis
~~~

最小示意 data.csv（每条记录一个样本，用于本地演练）。

~~~csv
id,g,x,y
1,A,1,2
2,A,9,NA
3,B,3,1
4,B,3,1
~~~

示意 rules.json。

~~~json
{"row":"id","group":"g","groups":["A","B"],"measures":{"x":"mm","y":{"unit":"g","missing":["","NA"]}}}
~~~

示例中 x 的 B−A 均值差按可用样本为 −2 mm，若只保留两指标都齐全的样本则为 +2 mm。查 contrasts.json 和 summary.json 的 omitted_ids 可定位到 A 组的 2 号样本，其 y 缺测。先报告任务指定口径，再说明另一口径的敏感性，不自动切换、不解释为因果。

- measures 按列名指定单位，或用 unit 搭配文本缺失码列表 missing、含端点的合法范围 min/max、单位列 unit_col、短标题 label、scale（默认 linear，正值可选 log10）。无明确范围不设阈值。缺失默认 NULL 或空串，另列缺失码会替换默认空串。TEXT 去两端空白后逐字匹配，数值列按存储精度。十进制文本用 ASCII，非标准格式、非有限值和超限分列。检出限另按字典处理。
- row 为唯一记录键，SQLite 必填。平表无键时才省略，按表头之后从 1 起的记录序号定位。sample 为组内样本键，默认同 row，需确认一行一样本。只有技术重复允许 replicates 设 mean，先按组和样本合并有效读数，再等权统计。重复行键、单位冲突、混淆的键类型会停止。
- 无 group 只汇总总体。省略 groups 时按观察组名字符串排序，核对有无漏组和方向。已知计划组则完整给出顺序。默认拒绝空组，允许保留空组才设 empty_groups 为 report。无有效样本的整项会停止，先单独运行其他指标并报告失败项。故障时按报错核对字段、编码、读写权限和规则，新目录重跑，禁止为过关删除样本。
- 报告入口 report.md，summary.json 对照逐指标可用样本和共同样本。共同样本取同组各指标有效样本键的交集，技术重复的来源行可能不同。交集为空不计算。每个 mNN 目录有 audit.json 原值去向、units.json 清洗后样本与行键、analysis.sqlite、verify.sql、distribution.json、figure.svg、marks.json 和 claims.json。核对原始行数＝各类排除数＋保留行数，保留减去归并减少数＝样本点数。四分位数按 (n−1)p 插值，1.5 IQR 围栏外只标记。标准差分母 n−1，单例不计算。图中圆点对应样本，线段含义读 caption.txt。
- 要判断多指标是否来自同一条记录，查 alignment.json。common_sample 表示同组样本的各指标均有有效读数，has_common_row 表示各指标至少在一个相同原始行上有效，common_rows 给出行键，measure_rows 列出各指标的全部来源行。若只有部分行重合，identical_source_rows 为假。summary.json 中 same_row_sample_n 和 split_only_n 分别统计存在共同行、仅分行有效的共同样本数。即使同一行有完整数据，仍须用时间、批次和原始记录判断是否同次采集。
- --check 从外部原表与规则全量重放并逐文件比较。须使用同一运行环境。另抽一组从原始键独立复算。若需维表关联或分阶段恢复，读 SINGLE.md 使用 run.py。

## 完成具体问题并核验交付

1. 关联时先按每个主键查匹配次数，保留漏配、扩行及对统计权重的影响。配对比较取对象交集，重复测量不能按独立样本检验。相关分析先对齐两指标共同有效键，不能误用全部指标的交集。检查常数列、零分母、缺测和极端点。给出结论所用的样本量、单位、方向、假设与局限。按任务补充指定模型、图表和验证。
2. 将主结论、实际来源与定位、异常、变更记录、状态、限制按原契约写进 result.json，保留原 case_id 和原字段类型。导出真实可编辑工件、要求的代码与查询、预览及报告。按契约选文件，复制报告时保留相对链接。核对所有数字、图轴和实际渲染。区分缺材料、无法判断、执行失败。工作目录汇总不能直接替代 result.json。
3. 最后用 deliver.py 检查 case_id、顶层键、显式文件、JSON/SVG 基础解析。可识别 required、required_fields 或顶层字符串列表，递归检查常用 properties、items、基本 type、minItems 和 minLength。额外必填项逐个传 --key，必须有实质内容的值传 --need 加 JSON 指针，允许数值零和布尔假。合法空结果不要强制非空。它不实现完整 JSON Schema，不检验科学含义。下例仅示意，字段和路径按原契约替换。

    python -B "$S/deliver.py" /input/case.json /app/output --key findings --need /findings/0/value --file report.md
