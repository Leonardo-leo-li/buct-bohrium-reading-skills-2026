---
name: unit-contrast
description: 科研统计分析与结果解读。按数据字典分析独立组、配对、预定对照、斜率与秩相关，交付可复算的效应、置信区间、分布图及缺测和单点影响说明。
---

# 差异有多大，结论依赖谁

先读 /input/case.json、task.md、真实材料、字段字典和环境清单。确定原 case_id、output_contract、对象、分母、比较方向、估计目标和交付文件。只有单位、设计和筛选规则有依据才推断。问题超出脚本范围时在工作区写实际分析，仍须回答原问题。原始材料只读，中间文件放 /app/work。尽快保存能核实的结果，留时间核对最后成品。

## 一次生成统计结果与诊断图

Python 3.9+ 标准库。以静态 SQLite 为例，在工作目录按真实路径替换 DB 与 TASK。先看字段。表格来源可用标准库原样读作文本写入工作库，记录来源与逐行键。没有样本键时，只有字典确认每行独立才可用行键兼任样本键。先确认组别、单位和每行含义，避免将列序、文件名或物种标签当成设计。

    S=/skills/weekly-skill
    python -B "$S/handoff.py" inspect /input/case.json TASK
    python -B "$S/run.py" DB

按设计写 plan.json。示意中比较同一对象前后，方向为后减前。组名都使用字符串。行键须唯一，配对依赖同一对象的稳定样本键。

    {"table":"obs","row":"rid","sample":"sid","group":"arm","groups":["Pre","Post"],"value":"reading","unit":"mm","design":"paired","missing":["","NA"],"effect_size":"smd"}

    python -B "$S/study.py" DB plan.json run1
    python -B "$S/study.py" --verify DB plan.json run1

- 独立两组用 independent，Welch 均差。配对用 paired，只对完整配对差值做 t 推断。先读 distribution.svg、核对偏态、尾部、独立性和样本量，连续组还可看 Brown–Forsythe 诊断。小样本严重偏态、聚类或方法不匹配时停用相应推断，按任务采用合适方法并说明原因。图仅作诊断。若任务要求正式检验或特定图，另外实算和绘制。
- 仅确认技术重复时可加 "replicates":"mean"。用 unit_col 核对单位列。min、max 为有依据的清洗边界。额外的 outcome_bounds 只在有独立依据限定所有单位真实结局时使用，例为满分一百且最低零的量表，可写 "outcome_bounds":[0,100]。不能用观察到的极值替代。该范围不筛数据。
- 多组只问预定比较，用 independent，列出全部 groups，再列 "contrasts":[["A","C"],["B","C"]]。主层 p 和 ci 按事前比较家族做 Bonferroni 校正，details 保留单项值。若要独立多组总体与全部两两比较，改用 multi.py 和 "inference":"welch_all"。详见 REFERENCE.md。
- 连续关联用下列计划，按问题选 slope 或 spearman。前者核查散点、残差、混杂、HC3 参考区间与删一影响，后者以平均秩处理并列，固定种子 271828 做 1999 次置换与 1999 次成对自助重采样，少于 8 个对象或退化重采样超过 5% 时只作描述。关联不推出因果，不将连续量任意分组。

    {"table":"obs","row":"rid","sample":"sid","design":"association","x":"age","x_unit":"day","value":"strength","unit":"MPa","method":"slope"}

## 先读结果，再核对成品

1. 从 report.md 和 claims.json 取估计、95% 区间、p、单位、方向和限制。有效 n 见 details.analysed。配对核查两边都无值、只一侧有值和完整对数。available 是可用数据的描述。组间原量纲均差有区间，选填 smd 给合并标准差的 d 或配对差值的 dz 点估计，无标准化区间。区分统计证据和领域阈值，不显著不能证明等效。
2. 查看 sensitivity。删一范围检查结论是否依赖一个对象，保留主分析。缺测界限只针对记录中出现的对象，逐组把无有效读数的对象分别取两端，按比较方向求全员均差可能范围。它不含抽样误差。查 source.json、audit.json、units.json 追溯源行、合并规则和异常。诊断图缺失时检查报告与样本量。
3. 按实际契约在 /app/output 写 result.json 和规定文件。保留 case_id、全部必填项、代码、来源、复算和局限。需要原精度核对时按 claims 中真实 id 映射到最终答案，示意如下。其他文件、类型与验收用 REFERENCE.md 中的交付检查。脚本不会替你确认语义、图表可读性或科学判断。

    {"R示例":{"estimate":["results",0,"effect"],"direction":["results",0,"direction"],"n":["results",0,"counts"],"unit":["results",0,"unit"],"ci":["results",0,"interval"],"p":["results",0,"p"]}}

    python -B "$S/reconcile.py" DB plan.json /app/output/result.json MAP.json
    python -B "$S/handoff.py" check /input/case.json TASK /app/output /app/work/checks.json
