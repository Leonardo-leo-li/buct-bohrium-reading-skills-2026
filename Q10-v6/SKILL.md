---
name: evidence-slides
description: 把真实论文和指定 PPT 模板做成可编辑学术汇报，按主张编排讲稿，在母版槽位放入原图、原生图表和表格，按对象核对实际导出。
---

# 从论文到真实模板

先读 /input/case.json、task.md、output_contract 和实际材料。记录 case_id、受众、语言、时间、页数、禁改项、交付路径。原件只读，禁用宏和外链。在 /app/work 工作，先按合同建立 result.json 草稿，保留全部原字段。以真实输入为准。

**先选入口。** 起始稿指定保留时，先 scan，再读取目标 slots，优先用后文的 move.py 迁移。仅有论文与目标模板时用 fit.py。先确认编辑权限、语言、固定页数与不可移动的内容。两条路径均须实际导出并复查。Python 3.10+，python-pptx 和 PyMuPDF，图片核查用 NumPy。依赖、版本和复杂页处置见 GUIDE.md。

1. 按听众要做的判断组织证据。首页问一个具体问题。方法页说明比较对象、分母和测量窗口。结果页用带条件的发现作标题，图中明确比较方向、单位、误差和图号。结尾给最强可支持结论与不能外推的边界。按任务调整页数和顺序。在备注写过渡、图的读法与未决点，计时并检查全程。缺测、阴性、不确定分开。
2. 论文 PDF + 可复用 PPTX 模板可直接执行下面命令。先看版式，再写 plan.json。柱图仅取单页简单表格的同列数值，组名按原文逐行核对。自动核对不适用时用原生工具并保留每项所在行列。每页填写主张、证据和原生槽位，不必先做一份源稿。若提供起始稿，先按下方迁移步骤读取并对照原稿。扫描件、多来源或特殊模板看 [操作细节](GUIDE.md)，保留原有编辑能力。
3. 首次生成后立刻检查最密页，再完成全册导出。根据实际预览改计划、换版式或在允许时拆页，保留图例、边界条件和证据编号，禁止压小到不可读。用新目录重建并复验。

    S=/skills/weekly-skill/fit.py
    python "$S" slots template.pptx
    python "$S" build template.pptx paper.pdf plan.json run1
    python "$S" render run1

最后一步用本机 LibreOffice。也可在 PowerPoint 从 run1/talk.pptx 新导出 PDF 后运行下式。

    python "$S" verify run1 run1/talk.pdf

**最小示意**　假设原文物理第 2 页确有下列短句且模板版式 1 的槽 0、1 为标题和正文，plan.json 可写为

    [{"layout":1,"role":"限制","claim":"仅为一次测量","page":2,"locator":"方法第 3 段","quote":"one measurement per sample","slots":{"0":"单次测量限制了推断","1":"各样本测量一次\n无法估计样本内重复性"},"note":"区分样本数和技术重复数。下一页说明适用范围。"}]

示意输出为一页可编辑 talk.pptx、evidence.json，实际导出后有 talk.pdf、逐页 PNG 和 render.json。只有实际打开、逐页看过才记录目检。检查失败先看具体页、对象和警报。别把旧 PDF、脚本零退出或空警报当作完成。

## 有起始稿时

先以 scan 保存原稿逐页对象、备注和建议映射，再运行 fit.py slots 查看目标。把 move.json 每页 layout 改为目标版式号，slots 的键是目标槽 idx，值是原稿形状 ID。按原文补 locator。目标为空模板、页数和顺序不变时可直接迁移。

    M=/skills/weekly-skill/move.py
    python "$M" scan original.pptx move.json
    python "$M" build template.pptx original.pptx move.json run2
    python "$S" render run2

检查 changes.json 的 loss，回查丢失或改动的对象。若按任务原生编辑或重排，仍可运行 python "$M" compare original.pptx final.pptx changes.json，按新旧页对应表解释差异并复查。详见 GUIDE.md。

## 从导出结果修正

逐页核对标题、原文和图号、数据、注释与模板保护区。render.json 的 alerts 指向缺字、疑似被盖文字、缺图或内容异常。用页号和 S页号-槽号-类型 回查 evidence.json 及实际导出的 PNG。图片会比较嵌入内容与可见区域。任何警报都要查原件并记录结论。
- 字多先去重复。允许改写时把解释移到备注，保留条件、数字、否定与单位。固定页数时优先换同母版双栏版式或将有序条目转成原生表格，核对顺序。要求逐字保留且无法放下时，保存可编辑版本、溢出页和冲突原因，标部分完成。不要暗删或自行突破页数。
- 没有合适槽位先换同模板的真实版式。若只许原版式，按 GUIDE.md 在副本原生编辑，明确标注新增框的几何和继承偏差。没有渲染器、字体缺失或无法核对原文时标明范围。
- 每页至少记一行。记录页码、该页回答的问题、源页及表图号、对象与数值、版式和母版、字体替代、异常、处理及复验结论。无变更页也核对。页数、演讲计时与措辞以本次受众和原文证据为准。

**交付**　按合同把成品、预览、证据和版本记录存到 /app/output，在 result.json 保留 case_id 及全部 output_contract 字段并核对路径。每页补充原文范围、解释依据、容许差异、待核项、图表映射、备注及目检结论。记录模板、字体、软件版本、修改前后与原因。材料缺失、无法判断、运行失败分别写明。工作中间件保留在工作目录，按合同交付可复跑计划、成品和必要证据，复查实际文件路径、大小及可打开性。900 秒内尽早保存第一版，留出整册复查和重导时间。
