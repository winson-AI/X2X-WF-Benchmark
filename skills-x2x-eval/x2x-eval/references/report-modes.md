# 报告模板与评估模式（UI / 功能 / 代码质量 / 汇总四套）

综合报告分阶段生成。明细失败时继续运行其他独立生成器，保留每项的状态、错误或摘要。只要有一项明细失败，汇总就不执行。单独执行 `--phase verify` 时，如存在标准位置的 `receipts/eval-intent-report.json`，还会检查生成状态、范围、文件路径和内容摘要。新回执另核对配置摘要。自定义回执位置应另外核验。不能把原目录中的旧 HTML 当成这次生成的明细或汇总。


> 定位：固定 x2x-eval 的**四套报告模板**与**四种评估模式**，避免把 UI、功能、代码质量、汇总
> 混成一张无法追溯的总分表。与 [dashboard-spec.md](dashboard-spec.md)（汇总看板契约）、
> [functional-report-spec.md](functional-report-spec.md)（功能维度契约）、
> [ui-comparison-boundaries.md](ui-comparison-boundaries.md)（UI 对比边界）、
> [honest-delivery.md](honest-delivery.md)（诚实交付）配套。

---

## 1. 四套模板

统一入口为 `python3 scripts/eval_intent_router.py --config eval-config.json --phase report`。先明确意图并准备证据，按 `plan.templates` 选用下表生成器，最后核验模板和实际链接。不可用临时 HTML 代替模板。下文的 `<art>` 为 `run.outputRoot` 的父目录。

| # | 维度 | 模板主源 | 生成器 | 默认产物 | 只回答 |
|---|---|---|---|---|---|
| **#1** | **UI 还原度** | `assets/ui_report_template.html` | `build_report_ui.py`（统一入口：live-capture 实拍轮 / static-diagnostic 诊断轮 / shell 空轮同版式，落 `receipts/report-ui.json`；`build_report_parity.py --mode ui` 仅兼容旧隔离组件产物布局，默认名 **`report-ui.legacy.html`** + `receipts/report-ui-legacy.json`，不与统一版式共名） | `<art>/report-ui.html` | UI 像不像？差异在哪？证据是什么？ |
| **#2** | **功能实现** | `assets/functional_report_template.html` | `functional_migration_eval.py` | `<art>/report-functional.html` | 功能全不全？分母多大？逐项判定是什么？ |
| **#3** | **迁移对齐汇总** | `assets/dashboard_template.html` | `build_report_parity.py --mode summary` | `<art>/report.html` | 各维度的关键结论是什么？去哪里看明细？ |
| **#4** | **代码质量与性能** | `assets/code_quality_report_template.html` | `build_report_code_quality.py`（指标来自 `code_quality_metrics.py` 每端实测回执 + 可选 `perf_baseline.py` 设备侧性能；落 `receipts/report-code-quality.json`） | `<art>/report-code-quality.html` | 代码健康吗？技术债/复杂度/重复/死代码/依赖结构如何？启动与内存表现如何？ |

四套模板共用暗色/浅色同族语义（状态徽章、N/A、诊断/验收分列、未解决问题随分披露），
但**信息架构与主指标不同**：UI 报告以四列截图证据为主，功能报告以 FP/TC/TRK 逐项判定为主，
代码质量报告以双端工具实测指标为主，汇总报告只抽取各维度的核心看板并提供明细跳转。

- **#1 UI 详细报告**：KPI、诚实交付、UI 匹配对、页面/楼层/组件三粒度、四列对比、
  证据总览、口径与限制、未解决问题。**不包含**功能三率明细；功能维度以链接指向 #2。
- **#2 功能详细报告**：三阶段执行状态、三大指标卡、模块/分组分布、FP/TC/TRK 逐项清单、
  缺口清单、口径与限制。**不包含** UI 截图四列；UI 维度以链接指向 #1。
- **#3 汇总报告**：同时明确包含 **UI 对齐** 与 **功能实现** 两个维度的核心看板，
  顶部「维度总览 / 明细报告」给出 #1 / #2 的跳转，代码质量明细（#4）经右上角「其他报告」
  入口跳转；任一维度未运行/未生成时显式 N/A，不用另一维度的分数替代。
- **#4 代码质量与性能报告**：双端静态质量指标（规模/复杂度/重复/死代码/依赖环/lint/安全/覆盖率）
  + 可选设备侧性能（启动/首帧/内存/CPU）+ 阈值裁决与 N-A 披露。**诊断口径、非验收**；
  跨端指标不可直接互比（语言/框架/工具链不同），不构成性能结论的边界如实披露。
  版式与 UI 报告同族（浅色主题、同色板/侧栏/徽章/表格/KPI 卡；右上角跨报告入口复用同款
  固定悬浮高亮按钮样式，full 模式默认出 UI/功能/汇总三份互链）。

### 1.1 UI 详细报告（#1）模板契约

模板主源 `assets/ui_report_template.html`，唯一生成器 `build_report_ui.py`；评估轮**不得**另写
`work/build_report_*.py` 生成 UI 报告。生成器与模板双向机检：
`build_report_ui.PLACEHOLDERS` 里的占位符模板必须全有，填充后模板里的占位符必须全部消失
（多出、缺失、残留任一情况生成失败），`--self-test` 覆盖三种模式。

| 占位符 | 内容 | 来源 |
|---|---|---|
| `__RUN_ID__` / `__RUN_SUFFIX__` | 轮次 id 与标题后缀 | `run.id` |
| `__SRC_LABEL__` / `__TGT_LABEL__` | 双端名称 | `ends.<end>` |
| `__PARADIGM__` / `__EVAL_SCOPE__` / `__DENOM_LABEL__` | 范式、评估范围、分母口径 | `run.paradigm` / `run.evaluationScope` / `run.denominatorLabel` |
| `__DATA_KEY_SHORT__` | 冻结数据标识（短） | 数据契约回执 |
| `__BADGES__` / `__TOP_LINKS__` / `__CROSS_LINKS__` | 模式与门禁徽章、页内导航、跨报告链接（功能 / 代码质量 / 汇总） | 门禁回执 / `run.reports` |
| `__KPI__` | 三行 KPI 卡：① 样本统计（状态分母、fixture、单元分布、可比对、正确 render、合格交互样本、判定分布…）② 像素+DOM 指标（PixelMatch ratio、SSIM、S_pixel、eventUi、S_state、domComposite、videoComposite、OCR 结构层综合分…）③ 粒度分桶（component/card · floor/group · page 三桶紧凑卡，每桶 = **SSIM / PixelMatch ratio / DOM 综合分三指标 + 桶内 PASS/WARN/FAIL 判定分布**，与整体卡同分母口径）；**卡片提示只给含义、不含计算公式**（公式集中在口径图例）；`report.kpi` 可按 id 挑选/排序/覆写（未知 id 出警告卡不中断） | 指标与回执 |
| `__KPI_LEGEND__` | 看板指标口径图例（折叠表：指标 | 计算方式与说明；**仅解释当前看板实际展示的卡片**，与 `report.kpi` 配置搭配——未配置的指标不展示；label/hint 覆写同步生效；**计算公式只出现在此，不进 KPI 卡片**；「未解决问题」卡显示 E 区条目数并链接 `#issues`，无附加符号） | 同上 |
| `__HONEST__` | A · 诚实交付声明（A.1 渲染与交互样本 · A.2 分母与证据边界 · A.3 起点校准与诊断分；子导航 chips；**标题不带 G12/G13 等编号**——编号体系只出现在表格说明列供溯源） | 分母与证据边界 |
| `__UI_BODY__` | B · 匹配比对（B.1 总览与判定分布 · B.2 按类型逐 fixture 四列对比〔含 PixelMatch ratio 与 PASS/WARN/FAIL 判定徽章；**内嵌类型子导航**，固定四桶分类 component→card、floor/floorsub→group、page 独立、其余入「未归类」兜底（四桶合计 = 静态分母，四桶完整覆盖对账；**本轮为 0 的桶仍渲染灰色不可点 chip（0）**，避免被误读为分类缺桶），锚点 `pair-g-<card|group|page|未归类>`；**page 态四列全屏整幅对照**（`normalization.crop.pageCrop=full-screen` 默认——不裁内容带/主体框，状态栏等 OS chrome 如实入图，与像素计分同口径）；**交互 fixture 卡片 = ① 录屏前稳定截图（静态四列，加「录屏前」标注）+ ② 录屏后稳定截图（#after 四列）两组截图对比——录屏视频不内嵌 B.2**，mp4 留档路径随 note 披露〕 · B.3 交互后状态〔交互样本门槛表（含录屏证据列）+ **B.3.1 交互录屏视频成对内嵌**（`report.interactionVideo` 预算受控：enabled / maxPairs / maxPerVideoMb，超预算或超限以 file:// 路径披露并注明原因，不冒充）〕 · B.4 低分筛选〔**筛选指标可配置**：`report.lowScoreFilter.metrics`（支持 ssim / pixelmatch_ratio / s_pixel）+ `thresholds` 覆写默认阈值 + `candidates` 候选数；多指标时出下拉切换，自动按该指标重排并按方向过滤（低于/高于阈值）；**默认条件 = SSIM > 0.85**（大于 0.85 展示、按分值降序，与验收阈值 thresholds.ssim 解耦；阈值可经 `report.lowScoreFilter.thresholds.ssim` 覆写、方向经 `conditions[].op` 覆写）〕；子导航 chips；成对比较的结果/截图/录屏均在本板块） | `ends/`、`metrics/`、`receipts/` |
| `__EVIDENCE__` | C · 评估依据（C.1 冻结数据与截图采样〔含 capture-manifest 双端采样表〕 · C.2 指标计算〔像素/DOM 分开明细 + 合并逐场景可搜索表 + DATA 岛含判定列；无指标数据时整块隐藏〕 · C.3 门禁与回执状态〔**含义（管什么）/影响（对分数意味着什么）两列表**，编号体系只在说明内〕 · C.4 文件指纹；子导航 chips） | 产物 sha256 |
| `__LIMITS__` | D · 口径与限制 | 生成器按本轮口径派生 |
| `__ISSUES__` | E · 未解决问题 | 本轮 N/A 与缺口 |
| `__DATA_JSON__` | 内嵌 DATA 岛（供页内脚本筛选；含逐场景判定 vd 与 PixelMatch ratio pmr） | 同上 |

B.4 低分筛选（组合条件版）：筛选条件是列表，每行 = 指标 + 大于/小于 + 阈值（同一行）；
第 2 行起行首带 且/或 连接符，可增删行。求值 **AND 优先于 OR**（连续「且」为一组、组间「或」），
组合表达式在点击「确定」后回显于首行汇总行并应用过滤；缺某指标数据的候选按该条件不满足计并计入待复核。初始条件由
eval-config `report.lowScoreFilter.conditions` 预置（每项 {metric, op, threshold, connector}，
缺省为单条件、与旧口径一致）；`metrics` 控制可选指标集、`thresholds.<id>` 逐指标默认值（多数指标默认取 thresholds / normalization 同名键；**SSIM 例外——默认条件 SSIM > 0.85（大于 0.85 展示、按分值降序），与验收阈值 thresholds.ssim 解耦**）、
`candidates` 候选数。排序仍按首行指标的最差序。
区块顺序固定：KPI（三行）→ A 诚实交付声明 → B 匹配比对（B.1–B.4）→ C 评估依据 →
D 口径与限制 → E 未解决问题。A/B/C 各带子导航 chips（锚点直达子区块；无数据的子块与
chips 同步隐藏），B.2 内部再按 unit 类型嵌一层子导航（`pair-g-<unit>`）；**无顶部索引网格**。三种模式
（live-capture / static-diagnostic / shell）共用同一模板，只切换措辞与数据；无实拍证据时
像素 / DOM / 四列一律「未采集 · 留分母」；模板文件可直接在浏览器预览（占位符未替换时由
页内脚本注入骨架区块，导航可用、无控制台错误）。
QA 回执 `receipts/report-ui.json` 记录模式、状态计数、占位符残留数、报告 sha256，以及
`template` / `templateSha256` / `generator`。交互录屏内嵌计数（`interactionVideoPairs` /
`interactionVideoEmbedded` / `embeddedVideos`）与截图证据门（`evidenceGate`）同回执落盘。

---

## 2. 四种评估模式

> **意图路由**：四种模式对应用户意图的唯一评估范围 `run.evaluationScope ∈ {ui, functional, full, code-quality}`。
> 开工前先用 `scripts/eval_intent_router.py --intent "<用户原话>"` 分类并声明范围；
> 含糊意图先澄清，泛指「还原度」按 `full` 处理但须确认。范围决定启动哪些阶段与产物，
> 未评估维度显式 N/A，禁止综合总分。完整规则见 [eval-intent-routing.md](eval-intent-routing.md)。

### 2.1 UI-only（只评 UI 还原度 · scope=ui）

适用：只关心视觉/结构/布局/像素/交互后状态，不评估功能迁移完整度。
触发意图示例：「只评 UI 还原度」「看界面像素/布局」「不要功能，只看界面」。

```
P1 源端录制 → 冻结 → mock 集 → 对照
P2 双端隔离宿主渲染（组件/楼层/页面）
P3 ui_scores / honest_delivery
P5 build_report_ui.py → report-ui.html
```

- 产物：#1 `report-ui.html`（必须有）；#2/#3 可不生成。
- 报告中功能维度写「本轮未评估 · N/A」并说明原因；右上角「其他报告」入口**整块隐藏**
  （不生成 #2/#3 的空壳入口），不得把 UI 分写成功能还原率。
- 单项评估不生成汇总报告。

### 2.2 Functional-only（只评功能还原度 · scope=functional）

适用：只关心功能点/用例/埋点/行为等价，不采集 UI 截图。
触发意图示例：「只评功能还原度」「功能点/用例/埋点覆盖」「不评 UI，只评功能」。

```
P1 源端基线 + 功能分母
P2 目标端现状
P3 functional_migration_eval.py → report-functional.html
```

- 产物：#2 `report-functional.html`（必须有）；#1/#3 可不生成。
- 语义级判定不冒充运行时回放；UI 维度未评估时不得用功能分替代 UI 还原度；
  右上角「其他报告」入口整块隐藏（阅读须知写明「功能还原度单独评估 / UI 未评估 N/A」）。

### 2.3 Full（UI + 功能 + 代码质量 + 汇总 · scope=full）

适用：完整迁移效果评估。**代码质量维度默认纳入**，不以声明 `codeQuality` 段为前提。
触发意图示例：「UI 和功能都要」「综合评估」「全面/整体评估迁移效果」。

```
#1 UI 详细报告      → <art>/report-ui.html
#2 功能详细报告     → <art>/report-functional.html
#4 代码质量与性能   → <art>/report-code-quality.html
#3 汇总报告         → <art>/report.html
```

- 生成顺序：先生成 #1、#2、#4，再生成 #3；#3 自动检测明细报告是否存在并生成相对链接。
  注意 #1/#2/#4 的「其他报告」互链**按 `run.reports` 声明生成，不看生成时的文件存在性**——
  满轮四份报告生成时点不同，按存在性渲染会让先出的报告把后出的写成 N/A。
  文件是否齐全由 `eval_intent_router.py --phase verify` 的 R5 核验：缺失即 BLOCKED。
- #3 **不重新计算**明细分母，只读取同一轮产物；不得混入其他批次数据。
- 各维度**独立成章、互不加权**；禁止输出「A+B 综合总分」。
- 任一维度缺失：#3 该维度显示 N/A + 原因，其他维度照常展示；明细链接缺失同样 N/A。
  full 的必需产物含代码质量四件套（双端指标回执 + 报告 + 报告回执），缺失即 R3 BLOCKED。

### 2.4 Code-quality-only（只评代码质量与性能 · scope=code-quality）

适用：只关心技术债/复杂度/重复/死代码/依赖结构/启动与内存，不采集 UI 截图、不评功能。
触发意图示例：「看看代码质量和技术债」「只评代码质量，不看界面」。

```
code_quality_metrics.py（每端各一次）→ 可选 perf_baseline.py → build_report_code_quality.py
```

- 产物：#4 `report-code-quality.html`（必须有）+ 双端指标回执；#1/#2/#3 不生成。
- 单报告范围：右上角「其他报告」入口**整块隐藏**（R5 机检），诊断口径、非验收。

---

## 3. 汇总报告（#3）契约

### 3.1 必备内容

1. **维度总览 / 明细报告**（顶部，固定）：
   - ① UI 还原度：组件场景分母、已计分/N/A、S_pixel、S_state、S_pixel_state、页面层 S_pixel；
     链接到 #1。
   - ② 功能实现：featureCoverage、behaviorEquivalence、trackingParity（诊断值）、功能分母；
     链接到 #2。
   - 两个卡片都必须有状态徽章（双端已计分 / 单端诊断 / 未运行 N/A）。
   - UI 卡片的「已计分 / N/A / 分母」必须消费 `receipts/comparability-gate.json`：
     写明「可比对（计分）X / 不可比（N/A）Y / 状态总数 N」，均值卡注明「分母 = 可比对态」；
     回执缺失时写「未运行可计分门禁」，不得默认全部计分。
2. **核心 KPI 条**：两个维度的关键数字并列，不合并成单一分数。
3. **四区块正文**：执行状态 · UI 评估 · 功能实现 · 结论与未解决问题
   （详见 [dashboard-spec.md](dashboard-spec.md)）。
4. **明细跳转**：`report-ui.html` / `report-functional.html`；文件不存在时写
   「未生成 · N/A」并说明原因，不生成死链（#3 最后生成，检测结果准确）。右上角
   「其他报告」入口按 `run.evaluationScope` 路由：仅 `full` 综合评估渲染（默认含
   UI / 功能 / 代码质量三份明细入口）；`ui` / `functional` / `code-quality` 单独评估
   （含缺省）**整块隐藏**，不生成空壳入口（与各明细报告口径一致）。

### 3.2 明细路径配置

`eval-config.json` 可选：

```jsonc
{
  "run": {
    "reports": {
      "ui": "report-ui.html",                  // 相对 <art> 或绝对路径
      "ui-legacy": "report-ui.legacy.html",    // 可选：兼容模式（--mode ui）产物名
      "functional": "report-functional.html", // 相对 <art> 或绝对路径
      "codeQuality": "report-code-quality.html",  // full 默认纳入；此处只覆写文件名
      "summary": "report.html"                  // 相对 <art> 或绝对路径（--out 优先）
    }
  }
}
```

缺省：`<art>/report-ui.html`、`<art>/report-functional.html`、
`<art>/report-code-quality.html`（full）、`<art>/report.html`。
汇总生成器按**汇总文件所在目录**计算相对链接，保证同目录/子目录部署时可点击。

统一入口按 `run.reports.functional` 决定功能报告路径，默认与其他报告同目录。原有配置若需保留旧位置，请指定 `"functional": "ends/report-functional.html"`。功能指标 JSON 仍位于 `<outputRoot>/functional/`。单独调用功能生成器时可用 `--report-name` 覆盖位置，综合评估应统一在 `run.reports` 配置。

### 3.3 缺失维度语义

| 情况 | 汇总报告写法 | 禁止 |
|---|---|---|
| UI 数据缺失 | ① 卡片「未运行 UI 维度 · N/A」，链接 N/A | 用功能分替代 UI 分 |
| 功能数据缺失 | ② 卡片「未运行功能维度 · N/A」，链接 N/A | 用 UI 分替代功能覆盖率 |
| 数据有、明细报告未生成 | 「数据存在，详细报告未生成 · N/A」+ 生成命令 | 生成指向不存在文件的链接 |
| 明细报告存在 | 相对链接 + 核心指标 | 只给链接不给核心看板 |

### 3.4 结论文案必须由数据派生

- 报告生成器**不得**写死「目标端隔离渲染未成功」「全部场景 N/A」「目标端缺失」等单轮结论；
  这些文案必须由 `receipts/injection-summary.json`、`receipts/comparability-gate.json`、
  `metrics/ui-scores.json` 的**实际计数**条件生成：有回执写「已获得 X 组」，无回执才写「缺失 + 原因」。
- 同一模板必须能同时服务「双端均成功渲染」「目标端缺失」「部分可比」三种事实状态；
  换一批真实产物后重跑报告，措辞与计分口径随之改变。
- 判定顺序：先读可计分回执（`COMPARABLE` / `N/A` / 原因码），再决定每状态是否计分；
  无回执时显式披露「未运行可计分门禁」，不把 `N/A` 渲染成 `0.0`，也不把单端图补成双端。

---

## 4. 标题与元数据

- **基础标题通用**：四套模板的基础标题分别为
  「双端 UI 还原度评估报告」「功能还原度评估报告」「迁移对齐评估汇总报告」
  「代码质量与性能评估报告」；
  模板内**不得**写死具体运行编号、仓库、设备或轮次。
- **运行编号可选后缀**：`<title>` / `<h1>` 可用 ` · <run.id>` 作为可选后缀；
  同一模板服务任意轮次。侧栏品牌只写范式名，不写 run id。
- **元数据行**：run.id、范式、源/目标端、设备、冻结 dataKey、生成时间只放
  header 的元数据行，不散落到正文结论中。

---

## 5. 自包含与跨文件链接

- #1/#2/#4 各自**完全自包含**：图片/视频 base64 内嵌，0 外链、0 运行时依赖，
  可单独归档、单独评审。
- #3 自包含正文，但允许**本地相对链接**指向明细报告（#1/#2/#4）；这些链接是报告组合的一部分，
  不计入「外链资源」。禁止 `http(s)://` 资源引用。
- #3 不内嵌明细报告的整页图片或千级明细，避免体积膨胀；核心看板 + 链接即可。
- 若四份报告需要单文件分发，可另行打包；不得把明细报告的明细塞进 #3 冒充汇总。

---

## 6. QA 清单

- [ ] 本轮声明的模式（ui / functional / full / code-quality）与实际生成的报告文件一致；
      full 默认四份（UI / 功能 / 代码质量 / 汇总）齐备且两两互链。
- [ ] UI 维度统一版式只认 `build_report_ui.py` 产出的 `report-ui.html`
      （伴 `receipts/report-ui.json`）；`report-ui.legacy.html`（伴
      `receipts/report-ui-legacy.json`）仅作旧产物兼容，不得充当新轮次 #1。
- [ ] #3 同时出现「UI 还原度维度」与「功能实现维度」两个核心看板。
- [ ] #3 的 `#detail-links` 中每个链接要么可点击、要么显式 N/A + 原因。
- [ ] #1 只含 UI 维度；#2 只含功能维度；跨维度只给链接，不给混合总分。
- [ ] 四份报告标题为通用基础标题 + 可选运行编号；模板内无硬编码评估标识。
- [ ] 0 `__PLACEHOLDER__` 残留；`<script>` 通过 `node --check`；控制台 0 error。
- [ ] 缺维度时 N/A 保留，不用另一维度分数替代，不编造、不复用其他批次产物。
- [ ] 诊断分与验收层 N/A 分列；未解决问题随分披露。

---

## 7. 与既有文档的关系

| 文档 | 分工 |
|---|---|
| [dashboard-spec.md](dashboard-spec.md) | #3 汇总看板的四区块、五要素、四列、QA 与生成器契约 |
| [functional-report-spec.md](functional-report-spec.md) | #2 功能详细报告的区块、占位符、状态编码、模板双源守卫 |
| [ui-comparison-boundaries.md](ui-comparison-boundaries.md) | #1 UI 对比的改动面、同源预览、同起点/容器、复现性与四列契约 |
| [honest-delivery.md](honest-delivery.md) | 四套报告共同遵守的披露纪律（诊断≠验收、N/A 留分母、未解决随分披露） |
| [methodology.md](methodology.md) | 指标定义与分层判定；报告层不重复公式 |
