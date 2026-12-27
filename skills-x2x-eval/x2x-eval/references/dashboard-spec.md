# x2x-eval · 迁移对齐汇总 Dashboard 报告规范

> 定位：**汇总报告层契约**。规定 `build_report_parity.py --mode summary`（迁移对齐汇总看板）
> 与 `--mode ui`（UI 维度详细报告·兼容旧隔离组件产物布局）产出的自包含 HTML 必须具备的结构、要素与状态编码。
> UI 维度详细报告的**统一入口**为 `build_report_ui.py`（live-capture / static-diagnostic / shell
> 同版式，见 [live-capture-preparation.md](live-capture-preparation.md)），区块与状态编码沿用本规范。
> 与 [诚实交付契约](honest-delivery.md)、[评估方法论](methodology.md)、
> [报告模板与评估模式](report-modes.md)（四套模板 / 四种模式）、
> [功能维度报告规范](functional-report-spec.md) 配套。
>
> 设计目标：**结构清晰、易懂实用**——评审者无需滚动寻找即可看到「指导 / 数据 / 依据 / 匹配对 / 分母 / 状态 / 结论」。
> 汇总报告只抽取 UI / 功能两个维度的核心看板，完整明细分别见 `report-ui.html` 与 `report-functional.html`。

---

## 1. 四区块（顶层信息架构，固定顺序）

| # | 区块 | 回答的问题 | 必含内容 |
|---|---|---|---|
| **§1** | **整体指导 / 执行状态** | 这轮在做什么？做到哪一步？依据是什么？ | 阅读须知、范式说明、执行状态卡（P0–P5）、整体 KPI 条、评估依据总览、根因结论、仓库改动披露 |
| **§2** | **板块 A · UI 评估** | UI 像不像？证据在哪？ | 评分公式、综合分（纯像素 / 像素×状态）、**UI 匹配对**、三粒度（组件/楼层/页面）、逐场景表、A/B 类来源、动态判据、事件处理器全集 |
| **§3** | **板块 B · 功能实现评估** | 功能全不全？分母多大？状态如何？ | 三率（诊断 + 验收分列）、**功能分母全集表**、保留项、codegraph 簇 / 交互路径 / 派生用例 / 埋点三要素、覆盖统计四态 |
| **§4** | **整体结论 / 未解决问题** | 能不能验收？还差什么？ | 诚实结论卡、未解决问题逐项、下一步回填清单、口径与限制、证据链回溯 |

**禁止**：出现「A+B 综合总分」；把证据/口径散落到无导航的长滚动页；用单一漂亮数字代替分列诊断值。

> **汇总报告顶部固定「维度总览 / 明细报告」**：同时给出 UI 维度（#1）与功能维度（#2）的
> 核心 KPI、状态徽章和相对链接；任一维度未运行/未生成时显式 N/A + 原因。
> 四套模板与四种评估模式见 [report-modes.md](report-modes.md)。

---

## 2. 五要素（每个区块都要可回答）

### 2.1 评估数据
- 分母（数值 + 标签「无人工输入·程序分析分母」）、分子、比率、已计分 / N/A 数。
- 三率同时给**诊断值**与**验收值**两列；诊断值带蓝色「诊断」标识，验收值三态徽章。
- 页面层 `S_pixel` 分解（ssim / lpips / psnr / mse 原始值 + 归一化 + 权重）。
- 所有 `null` 渲染为 `N/A`，**不渲染为 0.0**。

### 2.2 评估依据
每个分数旁可回溯：
- 数据源：冻结包 `dataKey` + requests 表（requestId / functionId / byteLength / sha256）。
- 代码依据：codegraph 簇 / 交互路径 / 埋点的 `file:line` 证据。
- 运行时依据：注入回执（源 / 目标 / 事件三分域）、消费证据、目标端 fail-closed 回放回执。
- 图像依据：截图 sha256 / 尺寸 / 非空白实测（std / 颜色数）。
- 报告设「评估依据总览」表集中列出全部证据源及其状态（真实 / 缺失 / 单端）。

### 2.3 UI 匹配对
以「配对」为单位展示，不得只贴单端图：

| 列 | 内容 |
|---|---|
| 配对 ID | scenarioId / floorId / page |
| 源端图 | 真实采集（标注全页 vs 独立组件） |
| 目标端图 | 真实采集；**缺失时必须显式写「缺失 + 原因」**，禁止用源端图或页面裁剪图填充 |
| 四列对比（统一） | ① 源端截图（ground truth）② 目标端截图（转码结果）③ 差异热力图（`\|Δ灰度\|×3` 伪彩，黑=一致）④ 叠加（源端底层、目标端蒙板，纵向黄线**在叠图上直接拖动** 1–99%）；四列同宽同高同坐标系；缺单端时该列诚实 N/A，禁止用单端图补位 |
| 前后变化图 | before/after 四图；未采集时 N/A |
| 分数 | S_pixel / 布局分 / S_state / S_pixel_state |
| 配对状态 | `已配对·已计分` / `源端单端证据` / `目标端缺失·N/A` / `空白·留分母` + 判定徽章 |
| 证据 | 隔离入口、消费回执、非空白实测 |

- 页面层双端全页对照必须明确标注「**全页，不是独立组件渲染效果**」。
- 单端证据逐条列重判结论（真实独立 / 同楼层重复 / 空白）；缺失端一律 N/A + 原因，不用已采端图补位。

### 2.4 功能分母全集
一张表列出**全部**分母项，六列状态：

`分母项 | 来源方法 | 总数(分母) | 已生成 | 双端已触发 / 已验证 | 通过 / 失败 | 状态与 N/A 原因`

必须包含：功能簇、交互路径、派生用例、埋点点位、事件处理器、mock 场景 bundle、
楼层单元、动态场景、静态场景、perf 指标。`generated` 不等于 `verified` 一目了然。

### 2.5 状态
统一状态编码（颜色只作冗余编码，结论必须可由文字读出）：

| 状态 | 徽章 | 含义 |
|---|---|---|
| `DONE` / `已配对·已计分` | 绿 | 真实双端证据齐全，已计分 |
| `PARTIAL` / `源端单端证据` / `诊断` | 黄 / 蓝 | 部分成立或仅诊断层，不冒充验收 |
| `N/A · 留分母` / `目标端缺失` | 红 / 灰 | 证据不足，保留分母待验证 |
| `PENDING` | 灰 | 待实现 / 待回填 |

### 2.6 组件总览画廊（全量与分步报告必备）

每组件一张卡，用**同一份非空（dataState=normal）通用 mock** 呈现双端对比，
评审者不展开千级明细也能逐组件过目：

- **四列对比**：① 源端独立截图 ② 目标端独立截图 ③ 差异热力图 ④ 叠加（源端底层/
  目标端蒙板，黄线可直接拖动）；任一端缺失时只呈已采端原图 + 缺失端诚实 N/A。
- **预览 pair 选择纪律**：强制优先 canonical default + pairVerified（非空 normal
  态）——总览必须看到组件对**真实非空数据**的双端渲染；normal 态未采到时如实回退
  非空态并标注 dataState 与原因；全无则诚实 N/A 占位。绝不用空数据、非 normal 态
  或旧图冒充。
- **分型呈现**：有交互的组件在卡内追加同 mock 双端录屏预览（截图 or 录屏按组件
  分型）；交互录屏未采集时如实标注。
- **机器可读清单**：画廊同时产出 JSON（每组件 mode / previewScenarioId /
  dataState / hasCmp4 / hasOverlay / interactiveHasVideo / reason），供 QA 硬门槛
  （「组件四列齐、预览=非空 normal、交互组件录屏预览」）消费。

### 2.7 分步报告形态（两步走 · 第一步通用 mock 代表轮）

- 独立报告文件与资产清单（文件名参数化，不覆盖全量报告产物），同证据目录零复制引用。
- 聚合按子集如实重计（分母 = 组件数×1 + 派生交互数；means/fixtureMeans/N-A 原因
  重算；指标键集以全轮为底，缺失键显式 N/A）。
- 标题与范围披露必须显式声明：仅覆盖每组件一份通用 mock（normal 一种数据态），
  **不覆盖**边界态与枚举/布尔/阈值/动态性轴系——全字段矩阵属第二步（人工确认后）。
- 轻量 QA（全回执 / 非空验证 / 交互录屏 / 总览画廊 / 自包含 / 源端零改动）与
  全量 QA 分开落盘；第一步报告不得引用全量 QA 的 PASS 冒充全量结论。

### 2.8 标题、四列与叠图交互契约

> 改动面、同源预览与复现性口径见
> [ui-comparison-boundaries.md](ui-comparison-boundaries.md)；本节只固定报告层呈现。

- **标题通用 + 可选运行编号**：报告 `<title>` / `<h1>` 使用**范式级通用基础标题**
  （如「迁移对齐评估汇总报告（UI 对齐 + 功能实现）」），后可接 ` · <run.id>` 作为可选运行编号后缀；
  模板内禁止写死具体轮次。侧栏品牌只写范式名，run id、版本、设备、冻结 dataKey、生成时间只放元数据行。
  同一模板服务任意轮次。
- **四列固定顺序**：① 源端 → ② 目标端 → ③ 差异热力图 → ④ 叠加；四列等宽、图同高、
  同坐标系；不缩半宽并排（压扁后无法与像素指标逐点对照）。
- **叠加层**：底层为源端真实截图（ground truth），上层为目标端截图（蒙板，`clip-path:
  inset(0 0 0 N%)`）；黄线与手柄位于两层之上；拖动热区就是叠图本身（pointerdown/move/up，
  含 touch），位置 clamp 1–99%，不依赖独立 `range` 控件。
- **缺失语义**：任一端截图缺失 → 对应列写 N/A + 原因；不得用页面裁剪、旧图或单端图
  填充双端位；差异热力图/叠加在无双端图时 N/A。
- **体积纪律**：叠加层的前两层可通过前端脚本克隆第①②列的 `src`，避免同一 base64 在
  HTML 中重复内嵌；脚本不可用时只影响叠加层与拖动，不影响四列静态证据。

### 2.9 维度总览 / 明细报告（汇总报告必备）

汇总报告在 KPI 条之后、正文之前固定呈现 `#detail-links`：

| 卡片 | 核心指标 | 链接 |
|---|---|---|
| ① UI 还原度维度 | 组件场景分母、已计分/N/A、S_pixel、S_state、S_pixel_state、页面层 S_pixel | `report-ui.html`（#1） |
| ② 功能实现维度 | featureCoverage、behaviorEquivalence、trackingParity（诊断）、功能分母 | `report-functional.html`（#2） |

- 两张卡都带状态徽章（双端已计分 / 单端诊断 / 未运行 N/A），不用颜色作唯一结论载体。
- 链接按**汇总文件所在目录**计算相对路径；目标不存在时写「未生成 · N/A」+ 原因，禁止死链。
- 明细报告路径可由 `run.reports.{ui,functional,summary}` 覆盖；缺省见
  [report-modes.md](report-modes.md) §3.2。
- 汇总报告**不内嵌**明细报告的千级表格或整页图片；核心看板 + 链接即可，避免体积膨胀。

---

## 3. 布局与交互

```
┌─────────────────────────────────────────────────────────┐
│ HEADER  标题 · run.id · 范式 · 双端版本/设备 · dataKey    │
│         顶部徽章条（分母 / 诊断 / 双板块 / 改动状态）     │
├─────────────────────────────────────────────────────────┤
│ KPI 条  大数字卡 ×N（场景分母 / 已计分 / 三率诊断 /      │
│         源端回执 / 目标端回执）——状态灯一目了然          │
├──────────┬──────────────────────────────────────────────┤
│ SIDEBAR  │  CONTENT                                      │
│ §1 指导  │  §1 整体指导 / 执行状态                        │
│   · 状态 │    卡片网格 + 依据总览表 + 执行状态            │
│   · 依据 │  §2 板块 A · UI 评估                           │
│ §2 板块A │    KPI + 公式 + UI 匹配对 + 三粒度 + 逐场景表  │
│   · 匹配对│  §3 板块 B · 功能实现评估                      │
│   · 逐场景│    三率 + 分母全集表 + 保留项 + 证据表         │
│ §3 板块B │  §4 整体结论 / 未解决问题                      │
│   · 分母  │    结论卡 + 未解决问题 + 口径与限制 + 证据链   │
│ §4 结论  │                                              │
└──────────┴──────────────────────────────────────────────┘
```

- **粘性侧栏导航**：四主区块 + 子锚点，点击平滑滚动；滚动时高亮当前区块。
  UI 详细报告与汇总看板共用同一套 `.app` / `.side` 侧栏结构。
- **右上角跨报告入口**：full 综合评估的四份报告（UI / 功能 / 代码质量 / 汇总）在内容区右上角固定
  `.xlinks` 卡片，高亮超链接跳到其余报告（full 默认含代码质量明细入口）；目标缺失时对应行显示
  「未生成 · N/A」，不留死链。单独评估（ui / functional / code-quality）整块隐藏。
  汇总看板同时保留 `#detail-links` 区块作为明细索引。
- **卡片网格**：KPI 用大数字卡，明细用表格；`scroll` 容器限高，表头 sticky。
- **逐场景表**：内嵌 JSON + 客户端过滤（all / frozen / synthetic / dynamic / SCORED）+ 搜索框 + 行数上限，保持自包含。
- **响应式**：窄屏（<980px）侧栏折叠为顶部横向条，双列网格降为单列。
- **打印友好**：`@media print` 隐藏导航、展开滚动容器。

---

## 4. 自包含与 QA 清单

生成器输出前/交付前逐项核验：

- [ ] 所有图片 / 视频 base64 内嵌，`data:image` 计数与解码校验通过，**0 坏图**、`naturalWidth>0`。
- [ ] 0 外链（`http(s)://` 资源引用为 0）、0 运行时依赖。
- [ ] 模板占位符 0 残留（`{{` / `__XXX__` 未替换项 = 0）；CSS `}}` 合法闭合除外。
- [ ] 内嵌 `<script>` 通过 `node --check`；DOM stub 下 `render()` / tab / 搜索不抛错。
- [ ] 浏览器 `console level=error` 为 0。
- [ ] 四区块、五要素、分母全集表行数、UI 匹配对数量、DATA 行数全部核对。
- [ ] 每个 UI 匹配对为四列（或诚实 N/A）；`cmp4` / 叠图 / 黄线数量 == 匹配对数量；
      黄线可在叠图上拖动（1–99% clamp），无独立 `range` 控件。
- [ ] 报告标题为通用基础标题 + 可选运行编号后缀；模板内无硬编码评估标识，run id 在元数据行。
- [ ] 汇总报告 `#detail-links` 同时含 UI / 功能两个维度卡；每个维度要么可点击明细，要么显式 N/A + 原因。
- [ ] 本轮声明的模式（ui / functional / full）与实际生成的报告文件一致；UI 报告不含功能明细，功能报告不含 UI 四列。
- [ ] 生成器副本与主产物 sha256 一致（summary：`<art>/report.html` ↔ `<outputRoot>/metrics/report.html`；ui：`<art>/report-ui.html` ↔ `<outputRoot>/metrics/report-ui.html`）。
- [ ] 诊断值与验收层 N/A 分列；未解决问题随分数披露；改动状态已披露。

---

## 5. 生成器契约

`scripts/build_report_parity.py --config <eval-config.json> [--mode summary|ui] [--out <file>]`

- `--mode summary`（默认）：生成迁移对齐汇总看板 `report.html`，含 `#detail-links` 跳转到
  `report-ui.html` / `report-functional.html`；复制到 `<outputRoot>/metrics/report.html`。
- `--mode ui`：**旧隔离组件产物布局兼容重出**，默认名 `report-ui.legacy.html`
  （`run.reports.ui-legacy` 可覆盖；模板 `ui_report_template.html`），不含功能三率/FP/TC/TRK
  明细，复制到 `<outputRoot>/metrics/report-ui.legacy.html`，并落
  `receipts/report-ui-legacy.json`（声明版式不属统一契约）。新轮次 UI 详细报告一律
  `build_report_ui.py`（`report-ui.html` + `receipts/report-ui.json`）。
- 输入：`eval-config.json` + `component-map.json` + `mock-set/manifest.json` +
  `eval-run/metrics/ui-scores.json` + `eval-run/functional/coverage.json` +
  `eval-run/functional/{clusters,paths,cases,tracking,events,dynamic}.json` +
  `eval-run/metrics/floor-units.json` + `receipts/*` + `captures/*` + 冻结包。
  严格轨道不写 `functional/coverage.json` 时（只有 `functional/migration-eval.json`），
  汇总卡按内置字段桥接读取三大指标（数值原样搬用、`coverage.json` 专有指标按 N/A），
  并在功能卡下标注「数据来源：migration-eval.json（字段桥接）」。
- 输出：`<art>/report.html`（summary）或 `<art>/report-ui.legacy.html`（ui 兼容）。
- **脚本零硬编码分数**：所有数值从上述真实产物读取；缺文件 → 该区块显示「缺失 + 原因」并 N/A。
- 模板用**占位符替换**（`__PLACEHOLDER__`）而非巨型 f-string，避免 CSS/JS 花括号转义事故。
- 模板主源：
  - `assets/dashboard_template.html`（汇总）：标题/brand 为通用文案（run id 用 `__RUN_ID__`
    只放在元数据行）；UI 对比组件类名 `.cmp4` / `.ov-stage` / `.ov-line`，交互函数 `mdeOv`，
    初始化函数 `initCmp4`（克隆第①②列到叠加层，避免重复内嵌 base64）。
  - `assets/ui_report_template.html`（UI 详细）：浅色主题、左侧粘性导航（`.app` / `.side`）、
    右上角 `.xlinks` 双行跨报告入口、四列对比与同一套 `mdeOv` / `initCmp4`；只装配 UI 维度章节。
- 明细报告路径：`run.reports.{ui,functional,summary}`（相对 `<art>` 或绝对路径），缺省见
  [report-modes.md](report-modes.md)。

---

## 6. 反模式（禁止）

- 把整页截图裁一块标成「独立组件渲染效果」；用源端图填充目标端缺失位。
- 只报诊断分不报验收层，或把两者合并成一个「通过率」。
- 分母表只列有分数的项，隐去大量 N/A 的分母。
- 用「A+B 综合总分」制造虚假精度。
- 长滚动无导航、状态散落、颜色是唯一结论载体。
- 为控制体积而丢证据图、或用占位图冒充。
- 总览画廊预览用空数据/非 normal 态/旧图冒充非空 pairVerified 预览；子集（第一步）
  报告冒充全量矩阵结论，或以全量 QA 的 PASS 背书子集报告。
