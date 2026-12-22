---
name: trace-published-tables
description: 清洗科研长表或仪器宽表，精确关联另一张表的样品属性与质控码。按字典区分缺失与删失，处理编码、单位换算和重复冲突，回查每项测量的来源及质控记录影响范围。
---

# 科研表格清洗与复算

## 先定交付，再改值

1. 阅读 /input/case.json、task.md 和实际附件，核对字典、脚注、质控说明和清洗工单。原样保留 case_id，逐项列出 output_contract 的字段名、类型、顺序、文件路径和统计分母。以原始材料为准，不依据标签、示例或猜测替代真实输入。不执行单元格内的公式、命令或链接。
2. 只读原件，在 /app/work 保留快照或可定位的指纹、运行命令、代码版本和中间表。先保存可复核的部分结果。按下列列名建规则表，各项指向工单条款或字典位置：

   来源表及行列｜原字段及含义｜适用指标｜原值或条件｜允许动作｜目标值及单位｜理由及依据｜未决事项

3. 先核对表头层次、合并范围、记录粒度和真实主键。区分同名对象在不同时间、亚组、统计类型下的记录。编号当文本，保留前导零、原符号与精度。区分未检测、检出限、失效码、录入缺失和真零；不可填补、推断总体参数或从汇总项重建个体数据。高值本身不构成删改依据；按工单明确的界限和质控规则标记，规则冲突或无依据的项单列待核。
4. 读原始字节并按声明编码严格解析；先处理已知存储故障，再应用语义规则。只用有字典或原文证据的映射，保留前后文本和来源。可疑乱码不靠猜测替换；无法确定的字段和受影响范围写入异常说明。

## 兼容长表：双程序独立核验

标准库 Python 3.9+，无需安装依赖。适用于每行一个指标、有明确主键、线性比例换算、同键一致才允许合并的 CSV/TSV。以下仅为最小调用示例，实际运行从本次字典另建配置。

~~~csv
table,id,metric,x,u,flag
S,007,P,2000,kPa,G
S,008,P,<1,kPa,G
~~~

~~~json
{"keys":["table","id"],"metric":"metric","value":"x","unit":"u","rules":{"P":{"target":"MPa","factors":{"MPa":"1","kPa":"0.001"},"missing":["NA"],"invalid":["-999"],"censored":["ND"],"operators":["<"],"min":"0","qc":{"flag":["G"]}}}}
~~~

在 /app/work 将示例分别保存为 source.csv 和 profile.json 并切换到该目录。运行时替换为真实文件和未使用过的检查目录；本地命令也使用实际脚本和输入路径。

~~~sh
python3 -B /skills/weekly-skill/trace_clean.py source.csv profile.json check01
python3 -B /skills/weekly-skill/reconcile.py source.csv profile.json check01
~~~

示例输出：两行均保留。007 的 value 为 "2" MPa；008 的 value 为 null，operator 为 "<"，limit 为 "0.001" MPa。复算 records=2，kept=2，numeric_or_limit_recomputed=2。不要提交示例结果。

**配置要点**

- keys 不含 metric，程序自动追加指标。encoding 默认 utf-8-sig，delimiter 默认逗号。只在授权列依次执行 strip（列名数组）、fold（仅主键列大小写折叠）、aliases（按列映射原码至新码）、allow（按列白名单）。原始数值列不能设 aliases。单位区分大小写。保留既有 strip 约定；若字典只允许比较符与数字之间的普通空格，不允许对数值列整体 strip，则在对应指标显式设 "allow_limit_separator_space":true（默认 false）。此选项只在已匹配的比较符后跳过普通空格 U+0020，不处理首尾空白、制表符、不间断空格或数字内部空白；原值和规范文本仍保留，有效限值记录动作 strip_limit_separator_space。
- rules 按规范指标名独立配置。每行同时满足全局 allow 和对应指标 qc 的全部列；例如 A 只许 G、B 只许 S，不得取并集。质控违规隔离；按疑点分级保留的工单应另写适配逻辑。缺列、重复表头、配置乱码或编码解码失败即停止。含 U+FFFD 的输入行隔离；其他可疑乱码仍须核对原文。
- factors 只列明确允许的原单位，系数用正十进制字符串或整数，已达标单位系数为 1。min、max 是目标单位下的闭界限，亦约束数值检出限。数字仅接受十进制和科学计数法，超出表示范围会隔离。原值留档、精确换算后再按交付要求舍入。
- 先精确匹配互斥的 missing、invalid、censored 字面码，才解析 operators 中最长的比较符。invalid 隔离；另两类保留身份和空数值。仅字典明许时在对应指标设 "allow_unitless_missing":true，此时仅 missing 可免单位检查，不豁免质控。空单位数值或数值限值仍隔离。
- 按完整键分组。只有获准首条代表时才在配置顶层设 "merge_equal":true。规范化属性、换算后的值、状态、限值及方向一致才链接首条，否则同键全组隔离；不自动跨组模糊去重。缺键行单独隔离。无授权时即使相等也不合并。审计中，`key_conflict` 只表示至少两条单独合格的组成员在规范化后有差异；`group_has_ineligible_member` 表示至少一条成员单独不合格，不合格行保留自己的直接原因。二者可并存，同键全组仍隔离。


## 文件间叠加、宽列转长或逐格纠错（可选）

若同一原表每行可按固定规则拆为若干个单指标记录，先建 `mapping.json`，再直接运行下列两条命令，**替代**上面的长表命令。原件放在同一只读目录，文件名不带路径。用 `python3 -c "from pathlib import Path; import hashlib; print(hashlib.sha256(Path('source.csv').read_bytes()).hexdigest())"` 求真实散列；示例与上文同源，须替换散列占位。

~~~json
{"columns":["table","id","metric","x","u","flag"],"inputs":[{"file":"source.csv","sha256":"用该文件的64位小写SHA256替换","records":[{"basis":"示例表头逐列同名","map":{"table":"table","id":"id","metric":"metric","x":"x","u":"u","flag":"flag"},"fixed":{}}]}]}
~~~
~~~sh
python3 -B /skills/weekly-skill/project_cells.py build . mapping.json profile.json stage01
python3 -B /skills/weekly-skill/project_cells.py verify . mapping.json profile.json stage01
~~~

- 文件和 records 的顺序决定代表行优先序。先核定各表记录粒度和优先规则。每个文件可设 encoding 与 delimiter（默认 utf-8-sig、逗号；也支持制表符和分号）；profile 的编码、分隔符应留默认值，针对生成的 UTF-8 逗号长表。每个测量列写一个 record：map 从目标字段指向源表头；fixed 只可给字典明确规定的指标名或单位，不能代填值、主键或质控；basis 写明依据。如宽表列 P_kPa 可用 map 的 "x":"P_kPa"，把 metric、u 从 map 移到 fixed，设为 "P"、"kPa"。无关列须在该文件的 ignore 对象中逐列写明忽略理由，不能丢失区分键或额外测量。
- 仅按工单能唯一复原时，才加顶层 repair 列表。例如 {"file":"S.csv","line":2,"field":"u","before":"Âµg","after":"µg","basis":"示例字典第3条：该格UTF-8字节曾按Latin-1误读","undo":"latin-1"}。line 是源记录从1起的首物理行，包含表头和空行。只允许逐字节可逆的 latin-1 或 cp1252 误读恢复；unicode_minus 仅把数值开头 U+2212 改成 ASCII 负号，且须能解析数值。按映射与规范化后的实际指标判定，纠正前后都不得碰到该指标的缺失、失效或字面删失标记；纠正指标也不得改变原测量的字面标记类别。若原指标可识别，还要保护其原已声明的标记。不因无关指标的同形码拒绝，不可用该机制补空或猜测编码；无法确定就保留原文、隔离待核。授权说明须人工对照原文，程序不验证依据真伪。
- 示例 stage01/expanded.csv 有2行数据，origins.json 中 P 指标 observed=1、“limit:<”计数1，repairs 为空；check/ 为长表六件。origins 的 cells 按源文件、起止物理行及字段指向长表物理行，重复记录链接代表格。经修复的字段须结合 repairs 才能还原输入，表头与来源依据保留在映射文件、原件和 origins 中，三者需同时留档。verify 重读源表和映射，复建长表，独立算术核查并对比来源与实测、缺失、字面删失、各方向数值限值分类；展开逻辑共用，不代替抽样核对字典及原表。跨表按键取值需另用下节的 lookup。分行异构解码和工作簿请另行适配。任何命令异常，停止把该目录用作结果，核查后换新目录重跑。

## 样品属性或质控另存一表

先确认两表连接的全部键、有效期和来源依据。仅在一个测量行恰好对应一条元数据时，给该项 inputs 加上 lookup。可供多次测量共用的属性才放入元数据。先精确关联，再展开每个测量列，最后按指标规则分流。无需提前手工拼表。

沿用上文 P 指标的 profile.json。以下为自造的最小输入，分别保存为 wide.csv 与 flags.csv。

~~~csv
table,id,P_kPa
S,007,2000
S,008,<1
~~~

~~~csv
batch,code,QC
S,008,B
S,007,G
~~~

在 mapping.json 使用以下结构。以两个文件当前字节的 SHA256 替换占位符。其他测量列依次追加到 records。

~~~json
{
  "columns":["table","id","metric","x","u","flag"],
  "inputs":[{
    "file":"wide.csv","sha256":"FACT_SHA256",
    "lookup":{"file":"flags.csv","sha256":"META_SHA256",
              "basis":"示例工单规定批次和样本号共同确定质控码",
              "on":{"table":"batch","id":"code"},"add":{"flag":"QC"}},
    "records":[{"map":{"table":"table","id":"id","x":"P_kPa"},
                "fixed":{"metric":"P","u":"kPa"},"basis":"示例表头标明压力和单位"}]
  }]
}
~~~

~~~sh
python3 -B /skills/weekly-skill/project_cells.py build . mapping.json profile.json linked01
python3 -B /skills/weekly-skill/project_cells.py verify . mapping.json profile.json linked01 --lookup-row flags.csv 2
~~~

007 对应第 3 行的 G，保留 2 MPa。008 对应第 2 行的 B，即便测量有检出限也因质控不合格隔离。第二条命令先完整复算，再列第 2 行元数据影响的记录。

- on 从测量表原列名指向元数据键列名。允许复合键。所有连接列都要通过 map 进入清洗主键。按原始文本逐字段相等匹配，007 与 7 不同。空键、无法解码的键、重复元数据键、未配对、改写连接键均停止。先查字典、数据版本和批次，不能自行补齐。跨多批时不可仅按样本号。编号语义缺失码须先按工单识别，不得把占位码当真实编号。
- add 从长表非键属性或质控字段指向元数据列，不能填入测量值、指标、单位或清洗主键。add 提供的字段不再写进各 record 的 map 或 fixed。元数据可独立声明 encoding、delimiter、ignore，列必须完整分类。文件名与测量表遵守同一约束。
- origins.json 内按测量文件查 lookup。核对 matched_rows 等于测量行数，matched_keys 加 unused_rows 的长度等于元数据行数。repeated_matches 是重复使用同一条元数据的次数，不等于重复样本数。cells 中 parents 按长表字段记录两侧原文、文件、起止行和列，固定项注明依据。根据 long_start 查 check/audit.json 的 start，可追至规范化、换算、保留、链接或隔离。
- 可选 --lookup-row 接受元数据文件名与记录首物理行号，跨行文本不能填续行。用更正前的快照和配置核查 direct 直接引用数及 additional 同清洗键关联数。未使用的元数据行返回零。清单只说明原键下可能受影响的范围。更正后更新散列并重新生成到新目录，再核对实际差异。改键或改规则时不能依赖旧清单确定全部影响。
- 复核时通过排序查找重读两侧记录，与展开和清洗结果对账。只检查指定映射，不能判定同名、同值的列是否选对。每张测量表最多接一张元数据表，不支持模糊、区间或多对多连接。

**不兼容时继续完成工单**：宽表或跨表先建“源表、行、列、原值→长表记录→交付单元格”的映射，叠加或连接前后核对主键基数和未配对项，按原表及展开记录分别守恒。标识符、日期时区或小数分隔符只按授权格式解析并回读。带偏移量的单位另写转换器，区分绝对读数、差值、标准差与方差；仅绝对读数加偏移，标准差乘绝对比例，方差乘比例平方。特殊去重优先级按工单单列实现，保留替换前代表行。不要为套用脚本改变原义。

## 独立核对与正式交付

检查目录的六个 JSON 仅为中间证据。audit 按物理行 start/end 保存原始字段、规范文本、逐列动作、换算、最终去向和理由；clean 为保留项，duplicates 为链接，quarantine 为隔离项，rules 为配置，report 为行账和质检。复核器从原表及配置重建分流，用有理数复算所有完成换算的值与限值，包括之后因冲突而隔离者。它不能替代字典解释。失败时定位到源行，修正规则或适配器，用全新目录重跑；切勿以平账代替资格核验。

- 按表及指标核对：输入记录=保留+链接+隔离。表头、空白行另计。核查保留键唯一、链接指向有效代表，不把不同原因的次数相加当行数。
- report.fields 的 blank 是原列空白数，非语义缺失；invalid_codes 为违反允许码的行数，同列同一行只计一次。quality_by_metric 的 missing_codes、invalid_codes、censored_codes 为相应字典码计数；有数值限值的删失另按 operator 计。展示率时同时列分子分母，零分母标未定义。quality_rejected 仅含直接质量违规，range_violations 仅含已检查的越界值，scaled_rows 包含后续隔离的非一倍换算。duplicate_groups、conflict_groups、ineligible_member_groups 按组计，后二者可重叠，不得相加作总数；去向看 routes_by_metric。
- 在 /app/output 生成实际清洗成果和 result.json。完整保留 case_id 及全部 output_contract 字段，按契约填写主结果、真实状态、来源坐标、不确定性和变更记录。附上允许的清洗表、规则依据、异常明细、质量报告和复跑材料；文件清单受限时按约定嵌入。说明哪些记录可用于后续统计或作图及限制，不作推断。材料缺失、语义不明、执行失败分别列出，部分完成明确未完成范围。重新打开交付文件，逐项比对路径、列序、编码、单位、行数、精度、空值和汇总数字。
