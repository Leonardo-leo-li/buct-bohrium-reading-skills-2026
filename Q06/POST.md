# 实际字宽与白底文字框

## 先量再决定是否换行

仅在有可信指定字体、水平文字和整数像素安全框时执行。用 Pillow 9.2+，可用时优先现有依赖。没有合适工具就在实际渲染软件里量。以下均为格式示例。框写绝对像素 [左,上,右,下]，右、下不含。

~~~sh
S=/skills/weekly-skill
python -B -X utf8 "$S/fit.py" size.json
~~~

~~~json
{"font":"regular.ttf","index":0,"px":23,"min_px":18,"align":"center","pad":2,"gap":6,
 "groups":[{"id":"g1","box":[10,10,442,84],"rows":["约 −0.30 μm","About −0.30 μm"],"baselines":[34,68]},
           {"id":"g2","box":[10,90,187,154],"rows":["Mean distance (only at 1 h)"],"breaks":[14]}]}
~~~

每次使用一个字体文件及字面，路径相对计划，确认字重和实际字体覆盖。普通 TTF、TTC、OTF，检查 Unicode cmap 4 或 12。按实际授权给出一个或两个原文行。可选 baselines 指定绝对基线。仅单行且获准拆分时，breaks 为允许的语义断点，按断点左边的 Unicode 码点数从优先到次要填写。不要拆开数值单位、上下标、科学限定词和固定搭配。指定基线与可选断点互斥。禁止缩字时令 min_px 等于 px。

先尝试整行，再试给出的断点，两者均失败才试小一号。全组使用能放入的最大共同字号。align 取 left、center 或 right。检查 xy 基线锚点、bbox 边界和 gap_px 行间净空。保留所有字及空格。这个检查仅供预排，不能解除 labels.py 等工具的约束，真实渲染时也可能字体替换。遇保守估计与实测不一致，在任务允许的原生编辑器中按实测布局制作，再回读实际成图。退出 2 查输入、缺字或空间，不能删字凑宽度。

## 模型写对了字，但移动了非目标对象

仅在题面明确允许混合编辑、且能依据原图确认每块为完整的白底深字独占区时适用。若工单要求直接返回模型原件，必须回到指定模型局部重试。复杂底色、色字、水印、旋转、线条穿字、文字框中有应保留内容、旧字分散或取字区上下连字时放弃该工具。只支持等宽高、单帧、8 位 RGB、无透明和 ICC、无方向标记的 PNG，最多 1600 万像素。不要改图或扩大授权范围来适配工具。

1. 看原图圈定能容下完整新旧字的授权框。按原始工单逐行写审定表，保留原字、批准来源和非目标清单。下面示例将原图的单个英文标签改为先中文后英文。
2. 实际按要求调用模型，保存未处理的返回件。放大目读每一行，记录实见文字、中心点、版本、文件摘要与不确定项。发现错字、漏字、歧义或不确定时停止该路径。工具不做 OCR。不要用审定表代替目读。三个 JSON 文件都不含注释，使用真实值替换示例及摘要。可用 sha256sum 或 Python 的 hashlib.sha256 对原文件字节计算。
3. 先查原图授权位置，再在模型返回件中逐行圈定真实取字区。两个坐标分开，不用移动后的图形重定原图可改范围。整行必须带完整字形、标点和四周留白。禁带其他内容。取字框允许不同于目标行框，须对应同一位置且有交集。每个原图授权框要完整包含待替换旧字，不能用一小块空白冒充。分行没有足够留白就请模型重排。

approved.json 仅列本次允许复合的各行，完整审定表另存。box 为原图中每行可安放区域。

~~~json
{"size":[960,540],"version":"zh-en","rows":[
 {"id":"z","text":"对照组","source":"任务词表第1项","box":[235,25,445,76]},
 {"id":"e","text":"Control","source":"任务词表第1项","box":[235,76,445,127]}]}
~~~

observed.json 只抄模型返回件中的对应实见行。位置是返回图上的文字中心，非原稿的位置。

~~~json
{"version":"zh-en","sha256":"模型返回件文件摘要","complete":true,"observed":[
 {"text":"对照组","anchor":[337,48],"certain":true},
 {"text":"Control","anchor":[337,101],"certain":true}]}
~~~

placement.json 的 permission 是对工单授权的记录，不能自行授予。box 为原图整组独占区。take 为返回件中各行的取字框，按 ids 顺序从上到下。align 取 center、left 或 keep，前两项会按行框安放，keep 保持模型行的坐标。gap 为最小行间净空。

~~~json
{"original_sha256":"原始底图文件摘要","permission":"allow-model-lines-on-white",
 "groups":[{"ids":["z","e"],"box":[218,18,459,136],
 "take":[[222,18,456,75],[222,75,456,137]],"align":"center","gap":6}]}
~~~

~~~sh
node "$S/compose.js" make approved.json source.png returned.png observed.json placement.json v1
node "$S/compose.js" verify approved.json source.png returned.png observed.json placement.json v1
~~~

使用 Node、sharp 和 Python 3.9+。本机实测 Node 24 与 sharp 0.35.5。PYTHON 可设为实际解释器路径。若允许安装且缺包，在工作目录安装 npm install sharp 并将 NODE_PATH 设为该目录的 node_modules。否则转用案例允许的编辑器。新目录中得到 figure.png 和 evidence.json。verify 以同一组原材料重新计算，按实际文件字节检查。非零退出须核实输入或另作处理，残留稿不可交付。

程序检查边缘留白和深色笔画，原图仅在旧字外框加两像素处用边缘中位白值清理，再把返回件真实字行连同余量作整数平移。无缩放、无字形重绘。复验行块和保护范围。每个框都必须只含指定字，对框内同色线、相邻文字、错误但自洽的实见记录、字体替代、相似字符或很淡的边缘无法保证识别。成功仍是 REVIEW_RENDER。实看接缝、行距、最小字、图例文字对应和字形。另为最终成图逐行重新取证，不得复用旧图的实见表。ink.py 的框外指其逐行框之外，compose.js 的框外指所有原图整组授权框之外，当旧字跨行时二者统计范围不同。

## 双行净空复查

对白底深字、上下两行各有独立安全区的普通 RGB PNG，可按 CHECKS.md 独立填写终稿实见表。运行 python -B -X utf8 "$S/ink.py" approved.json final.png final-read.json --pair z e --gap 6，成对 ID 和允许净空按工单更换。可重复 --pair。Pillow 加 NumPy。此前若已指定 locked 须加 --original source.png。只测原尺寸深色核心和已列文字，横向邻字、字重、字码、真实关系与其余标注须按原图复核。compose.js 对取字边缘的横向检查只在有限距离内寻找相邻深色痕迹，遇带色对象会停止。白缝处误切或淡字等仍可能漏报，须逐行与实际图稿核对。
