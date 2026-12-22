# 平表与库表逐记录核对

仅用于两个静态快照声称包含同一批观测、具备可解释的共同键时。先读两侧字典，核对版本、粒度、过滤和单位。不要把行次、排序或另加的流水号当作共同样本键。未声明键可比较逐列频数和成组重复计数，说明不能确认每条样本对应关系。权威源明确时可单独分析它并标注争议，不能隐瞒另一份文件的不同。

从工作目录运行。前两项为 CSV 或 TSV 和静态 SQLite，第 3 项是映射。仅用前三项时，完整核对证据以一份 JSON 写到标准输出。追加规则与新目录时，一次完成核对和分析。加 --check 从两个输入重做后比较输出全目录。

    S=/skills/weekly-skill
    python -B "$S/cross.py" data.csv data.db map.json > check.json
    python -B "$S/cross.py" data.csv data.db map.json rules.json audited
    python -B "$S/cross.py" --check data.csv data.db map.json rules.json audited

## 可复跑的微型示例

在新目录中用 Python 创建演示数据和映射。仅供接口演示。

~~~python
import sqlite3, json
from pathlib import Path
Path("data.csv").write_text("id,g,x\n001,A,1.1\n002,A,2.2\n",encoding="utf8")
with sqlite3.connect("data.db") as db:
    db.execute("CREATE TABLE lab(pos INTEGER PRIMARY KEY, code TEXT, arm TEXT, value TEXT)")
    db.executemany("INSERT INTO lab VALUES(?,?,?,?)",[(10,"002","A","2.20"),(11,"001","A","1.1")])
db.close()
m={"table":"lab","locator":"pos","keys":[{"csv":"id","sql":"code"}],
   "fields":[{"csv":"g","sql":"arm","kind":"text"},{"csv":"x","sql":"value","kind":"decimal"}]}
Path("map.json").write_text(json.dumps(m),encoding="utf8")
Path("rules.json").write_text(json.dumps({"row":"id","group":"g","measures":{"x":"mm"}}),encoding="utf8")
~~~

预期示意为 MATCH，2 个键，A 组均值 1.65 mm。把库表内两项 value 对调并换新输出目录，尽管均值不变，核对会给出两个 changed_decimal，分别定位到平表第 2、3 行和库表 pos 11、10。

- table 指普通表，locator 为能唯一定位库记录的非空整数或文本列，可与键相同。keys 支持多对列，默认按文本逐字匹配。两边键均为规范整数时可在对应键对设 type 为 integer，拒绝前导零。每侧列名只映射一次。
- fields 中 kind 取 text 逐字、decimal 精确十进制文本或整数、unit 两侧均须符合 expected、real 仅当库中确以 REAL 储存。real 比较转换到双精度的存储值，不代表原始十进制逐位相等。例如 0.10000000000000001 与 0.1 可落在同一个浮点值。不要为消除报错切换精度。missing_csv 与 missing_sql 各为附加缺失字符串列表，空串和 NULL 总视为缺测。
- 仅核对映射范围。联合运行要求指标、分组、单位列及声明的行和样本键都纳入映射。通过后只分析平表一次，禁止两源拼接加倍计数。无独立单位列时，仍要核实字典中的固定单位。
- 退出 0 代表所映射的观测一致，查 audited/reconciliation.json 和 audited/analysis/report.md。退出 1 为冲突。退出 2 须复查类型、双侧缺失、配置或执行问题。可比较但存在冲突或疑点时，保留 reconciliation.json 和前几项定位，不生成合并结论。输入或执行失败看终端 error。按键、原表记录结束行、库定位值、原值和原因回查。重放冲突仍返回 1，另查 replay 标记。
