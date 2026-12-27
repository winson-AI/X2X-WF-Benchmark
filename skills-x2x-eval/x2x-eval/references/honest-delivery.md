# x2x-eval · 诚实交付契约（Honest Delivery Contract）

> 定位：**抽象层评估纪律**。固化「证据不足时如何诚实交付」的可复用口径与评估纪律：
> 五条铁律、证据纪律、诊断/验收分列、N/A 政策与披露清单。
> 数量与指标从实际产物计算。
>
> 兄弟文档：[评估方法论](methodology.md) · [坑类总表](pitfalls.md) · [Dashboard 报告规范](dashboard-spec.md) · [配置契约](../config/eval-config.schema.md)

---

## 1. 五条铁律（违反即报告作废）

1. **不编造**：任何分数必须能回溯到真实输入（真实截图/树/回执/源码 file:line）。缺证据一律 N/A，**不以 0.0 冒充、不以占位图冒充、不以旧轮分数冒充**。
2. **不页面裁剪替代**：组件/楼层对齐必须是隔离宿主独立渲染的**完整组件/完整组合**。禁止把整页截图裁一块改标为「独立组件渲染效果」；禁止用旧全页图改标。
3. **诊断分不冒充验收**：代码分析/静态还原/单端回执产出的分数一律标注「诊断」，与验收层比率**分列两行/两列**，不得合并成单一「通过率」。
4. **源端单端不冒充双端命中**：源端注入/渲染回执只证明源端单端可达；跨引擎命中类指标（Jaccard、行为等价、埋点一致、hits/misses）必须双端回执齐全才算分子。
5. **未解决问题随分披露**：每个综合分旁必须紧邻「分母口径」+「未解决问题」+「诊断非验收声明」，不允许只报一个漂亮数字。

---

## 2. 范式：isolated-component-mock-injection（流程）

```
P0 侦察 / Go-No-Go       双端隔离宿主可行性、设备/版本/字节码包核验、探针存活验证
   │
P1 分析与冻结           源端真实请求录制 → freeze-input（含 normalizations）→ frozen bundle（seal + dataKey）
   │                    → component-map（源↔目标对应）→ mock-set（A frozen / B synthetic）
   │                    → codegraph 聚类 / 交互路径 / 自动派生用例 / 三率分母
   │
P2 隔离宿主渲染          双端各自独立宿主，同类组件同一份数据同一 hash 直接注入
   │                    → 源/目标独立图 + 布局树 + 注入回执 + 消费证据
   │                    → 楼层：完整组合数据 + 边缘对齐；页面：全屏对照（明确非组件）
   │                    → 事件：before/after 四图四树 + eventTriggered
   │                    → 动态单元：2-5s 视频 + 一致性指标
   │
P3 评分                  ui_scores（纯像素 / 像素×状态 / 视频层）
   │                    functional_rates（三率诊断 + 验收分列 + 保留项）
   │                    honest_delivery（非空白重判 + 分母/N/A 回填 + 诊断披露）
   │
P4 收口                  cases/manifest/floor-units/events 回填真实可观测值；缺证据保持 null + 状态
   │
P5 报告                  build_report_parity.py → dashboard 自包含 HTML（见 dashboard-spec.md）
```

**P0 Go/No-Go 规则**：任一关键能力（隔离宿主渲染 / 注入回执 / 事件派发 / 视频采集）未打通，
即按 No-Go 处理——**保留完整分母、逐项 N/A、附根因诊断**，不得降级为「页面裁剪对比」或「少报几项」。
根因一旦定位（能力/契约问题），须区分「已定位的根因」与「未解的环境差异」，前者写入结论、不再试探性重试。

---

## 3. 双板块与评分公式

### 3.1 双板块并列、互不加权

| 板块 | 内容 | 与另一板块的关系 |
|---|---|---|
| **A · UI 评估** | 组件 / 楼层 / 页面三粒度；纯像素分、静态参考、状态等价、像素×状态、视频层 | 独立成章，不掺功能命中分 |
| **B · 功能实现评估** | 三率 + interaction / keyPath / hits-misses / perf | 独立成章，不与 UI 分数加权求总分 |

**报告不得给出「A+B 综合总分」**——两板块量纲与证据域不同，加权会制造虚假精度。

### 3.2 UI 公式（config 驱动，纯像素与像素×状态两路并列）

```
S_pixel        = 0.40·ssim + 0.30·nLPIPS + 0.15·nPSNR + 0.15·nMSE     （纯像素分）
nLPIPS         = clamp(1 − lpips/thr_lpips, 0, 1)
nPSNR          = clamp(psnr/psnrRef, 0, 1)
nMSE           = clamp(1 − mse/mseRef, 0, 1)
eventUi        = 0.5·afterSsim + 0.25·deltaMagParity + 0.25·deltaMapSsim
S_state        = mean(eventUi over 有效事件)                              （事件视觉等价）
S_pixel_state  = S_pixel × S_state                                       （像素×状态，乘积）
S_static       = 静态单元 S_pixel 参考均值                                 （另一路纯静态口径）
videoComposite = 0.7·frameSsim + 0.3·motionParity  （仅旧版 caps/video 组件短片）
```

上式给出默认像素权重。配置 `weights.pixelOnly` 后按指定的相对权重计算，未列项权重为零。缺项按可用权重重分配，记录 effectiveWeights。可用项总权重为零时记 N/A。报告须使用同一测量记录的权重、归一化参考值和阈值，配置变化后重新测量。

Hook 与离线回执录屏依 `videoScoring.version` 计分，见[视频协议](video-channel-transient-protocol.md)第 4 节。

- 「涉及交互的不用」**仅**指 UI 公式不掺功能命中分；UI 自身状态改变仍做 event 前后对比。
- 无有效事件 → `S_state` / `S_pixel_state` 如实 N/A，**不默认 1.0**。
- 状态层采集规格：`before_a / after_a / before_b / after_b` 四图四树 + `eventTriggered` 回执。

### 3.3 自适应与动态约束

- 不为强行对齐丢失源组件自适应能力：保留真实布局规则，回归受影响的**容器宽度 / 内容 / 字体**条件。
- 源码动态判据（css animation / transition / Animated / requestAnimationFrame / scroll-view /
  onPullDownRefresh / skeleton / swiper-autoplay …）必须带 `file:line` 证据。
- 无动态命中 → 仅静态截图 + 树；有命中 → 必须补 2-5s 视频 + 一致性指标，否则该单元 N/A。

---

## 4. 功能三率与分母全集

### 4.1 三种方法（缺一不可）

| 方法 | 产出 | 证据 |
|---|---|---|
| `codegraph-node-clustering` | 功能簇分母 | homegraph 真实 query/files 符号枚举 + callers/callees grounding |
| `code-analysis-restoration` | 代码级还原诊断值 | 真实源码 `file:line`，逐簇/逐点/逐步骤 |
| `interaction-path-analysis` | 交互路径 + 自动派生用例 | 触发→functionId/参数→分支→状态→返回→渲染→埋点 |

### 4.2 三率口径（分母不同，禁止互相混算）

| 率 | 分母 | 诊断层分子（代码分析） | 验收层分子（运行时） |
|---|---|---|---|
| featureCoverage | 功能簇全集 | 已实现（代码还原）∧ 目标符号对应 | 已实现 ∧ **可达（目标端注入回执）** |
| behaviorEquivalence | 对齐交互路径全集（×步骤数） | 步骤代码级接地数 | 双端逐步骤对齐一致的路径数 |
| trackingParity | 埋点点位全集 | 三要素代码级还原点数 | 双端触发一致 ∧ 参数一致的点数 |

**代码级存在 ≠ 可达；接地 ≠ 等价；还原 ≠ 命中。** 三者诊断值可与验收层 N/A 并列展示，绝不合并。

### 4.3 分母全集（报告必须逐项列出状态）

功能分母全集 = 功能簇 / 交互路径 / 自动派生用例 / 埋点点位 / 事件处理器 / mock 场景 bundle /
楼层单元 / 动态场景 / 静态场景 / perf 指标。
**每一项都要给「已生成 / 双端已触发 / 已验证 / 通过 / 失败 / N-A 原因」六列**，不允许只展示有分数的那几项。
分母标注统一为「**无人工输入·程序分析分母**」；不提供 `functional-manual.json` / `units-manual.json` 时显式声明。

### 4.4 保留项一个不删

`interaction(命中 Jaccard)` / `keyPath` / `hits-misses` / `featureCoverage` / `behaviorEquivalence` /
`trackingParity` / `perf/*` 全部保留在报告中；证据不足者写 N/A + 原因，**不删板块、不静默省略**。
`perf/*` 因 `am start -W` 权限受阻（SecurityException）时保留 N/A 并披露，板块不删。

---

## 5. 证据纪律

### 5.1 三段式与 fail-closed

源端真实请求录制 → 冻结 replay bundle（seal + dataKey + normalizations）→ 目标端**同数据** fail-closed 回放。
`miss` 本身即 fail-closed 的证据（`NO_FROZEN_RESPONSE`），绝不回落实时网关。
评分前核验：page/state、构建版本、数据及资源身份、回放消费回执、状态就绪证据。
冻结/录制/回放受阻 → 保留完整状态分母并报告待验证。

### 5.2 mock 两类来源（分列，不混算）

| 类 | provenance | 说明 |
|---|---|---|
| **A · frozen** | `frozen:<requestId>#<jsonPath>` | 冻结包真实响应切片（真实数据） |
| **B · synthetic** | `synthetic:<file>:<branch>` | 无真实数据时按组件代码合成；不可见组件强制标 `synthetic·不可见` |

- 每个组件至少含 `default` 场景，覆盖全有效分支与必要组合（空/错/兜底/隐藏/自适应/交互前提）；不制造无效组合。
- 页面冻结数据可复用为组件/楼层输入；按「组件 → 楼层/组合 → 页面」复用，不为三层各造一套 mock。
- 派生 mock 场景**必须源端真实运行并采集截图/树/消费证据，再目标端同数据回放**；不能沿用原数据截图冒充新场景。
- 真实切片结论与合成结论**分开统计**，缺独立渲染截图时两类结论均为 N/A。
- 事件结果数据来自保留 mock（fail-closed），绝不打实时网关。

### 5.3 隔离宿主渲染契约

- 双端各自隔离宿主（源 `ComponentProbeRoot` / 目标 `pages/component-probe`），同类组件**同一份数据、同一 hash**直接注入。
- 楼层 = 一个完整的楼层/组件组合数据 + 楼层完整截图边缘对齐；**不是页面截图裁剪**。
- 有效独立组件源证据可复用；**旧全页图不可改标为独立组件图**。
- 无法单独渲染时 → 留待验证 + 诊断，**不通过页面裁剪替代通过**。

### 5.4 证据域迁移（隔离组件范式）

命中类指标证据源由「回放回执」迁移为「**注入/触发回执**」（`injectionReceipt` / `eventTriggered`）。
回执分域计：`源端注入 / 目标端注入 / 事件触发` 三个计数独立；**只有目标端注入与事件回执齐全，双端命中类指标才进入分子**。
`contractAligned=true` 只保证同构同 hash，**不保证 props 语义对齐**（见 §9 / pitfalls）。

---

## 6. 非空白判据与重判（实测校准）

**判据**：`max(std) > 8 且 distinctColors > 1000`（PIL `ImageStat` / `getcolors`）。

- PNG 头和尺寸只能证明文件可读。结合内容、相似度和挂载回执识别重复渲染，重复项不得计为独立子卡。
- 三类判定：`GENUINE_INDEPENDENT_COMPONENT_RENDER` / `DUPLICATE_FLOOR_RENDER` / `BLANK_RENDER`（留分母 + 诊断）。
- 判定实现统一收敛到 `scripts/honest_delivery.py:nonblank_metrics()`；`ui_scores.py` / 采集脚本复用同一口径，禁止多处各写一份。

**两层判据不可混用**：

| 层 | 判据 | 回答的问题 | 不成立的后果 |
|---|---|---|---|
| 采集非空白 | `max(std) > 8 且 distinctColors > 1000` | 这幅图是不是「有画面」（不是宿主空白壳） | 空白 → 采集无效，不得计分 |
| **可计分资格** | 双端 nonBlank + `distinctColors ≥ minColors` + 绑定回执 + 尺寸一致 + after 身份对账 | 这一对能不能作为**迁移差异**的评分证据 | 不满足 → `N/A` 留分母、不进均值 |

启用 [pageChecks](comparability-gate.md#pagechecks) 时，双端页面可见结构和文字证据可替代颜色数量条件。报告单列低色彩核验结果，组件及交互样本仍按原条件判定。

非空白通过**不等于**可计分：低信息量（如纯色块、骨架条、极小图标）即使有画面，
像素分对噪声/压缩极敏感，不能证明还原或回归；缺绑定、尺寸不一致、after 身份不符也一样。
可计分判定由 `scripts/comparability_gate.py` 执行，见 [comparability-gate.md](comparability-gate.md)。
**禁止**用「采集非空白」直接冒充「可计分」，也禁止把不可比态当 0 分拉低均值。

---

## 7. 诊断层 vs 验收层（分列规则）

| 层 | 允许的数据 | 报告标识 | 禁止 |
|---|---|---|---|
| **诊断层** | 真实源码 file:line、code graph、真实注入回执（含单端）、真实像素截图 | `ratioCodeLevel` / `ratioCodeAnalysis` / `页面层 S_pixel` + 蓝色「诊断」徽章 | 冒充验收、编造命中、与验收值合并 |
| **验收层** | 双端运行时回执 + before/after 四图四树 + 2-5s 视频 | `ratioFull` / `ratio` + 三态徽章 | 无证据时给数字；缺证据一律 `null / N/A` |

页面层 `S_pixel` 是**全页粒度诊断值**（采集时序与宿主校准差异可能影响分数），
不代表隔离组件还原度，也不冒充验收——须在分数旁逐条披露。

---

## 8. N/A 政策与覆盖统计四态

- 缺截图 / 缺树 / 缺回执 / 缺输入 / 缺能力 / 缺环境的**有效分支一律保留在分母**，N/A 不冒充 0 分。
- **兜底 / 空态特赦不冒充还原**：声明为兜底或空态的状态在双端同为空白时按一致披露（不计分、不进均值）；
  声明之外的双端空白、以及单端空白，仍按 N/A 或真实分歧处理。空白画面没有可判信息，「一致」只说明
  两端都没有画出内容，不说明兜底逻辑等价。
- **不能用「JSON 有效」代表「全覆盖」**：`generated` 只说明产物存在，不等于 `bothEndsTriggered / verified / pass`。
- 覆盖统计四态（分别统计，不合并）：`已生成 → 双端已触发 → 已验证 → 通过/失败`；`pending` 单列。
- 每个 N/A 必须附**人读原因**（原因码 + 解释），报告设「未解决问题」集中表逐项披露。
- 源端单端事实（注入回执、非空白渲染）在报告中单列「源端单端证据」区块，**不计入双端分子**。
- **可计分门禁的 N/A 与上面同权**：空白 / 低信息量 / 未绑定 / 尺寸不一致 / after 身份不符
  也一律留分母、不进 SSIM/LPIPS/DOM 均值，并逐条给原因码；分母不缩、均值只基于 `COMPARABLE`。
- 报告并列「可比对（计分）X / 不可比（N/A）Y / 状态总数 N」，不得只报漂亮均值或删除 N/A 后算覆盖率。

---

## 9. 根因定位与 P0 Go/No-Go

- 目标端隔离宿主渲染失败时，先二分定位层：数据契约 / 注入通道 / 驱动 / 度量通道 / **props 语义契约**。
- 根因一旦定位，须区分「已定位的能力/契约问题」与「未解的环境差异」：前者写入结论、
  **不再当未解环境差异反复试探**；`contractAligned=true` 仅保证同构同 hash、不保证 props 语义对齐。
  根因细节以 `receipts/injection-summary.json` 的 `targetRootCause` 为准，不在技能文档中固化具体实例。
- 处置：完整分子、验收比率、命中类指标全部如实 N/A；分母保留待验证；**不页面裁剪替代、不编造分数**。
- 网关「详情网络请求失败」类噪声在成功全页回放也出现时，判为非阻断噪声，停止追冷启差异。

---

## 10. 埋点三要素与误匹配

- 三要素 = **触发点 + 参数来源（实参表达式）+ 源码位置（file:line）**；缺一不算命中。
- 逐点静态还原时给出 `triggerKind`（guard / named-handler / lifecycle / jsx-callback /
  mount-expo-callback / function / object-callback / method / …）与 `callLine` 证据。
- 上游正则过宽（如 `log\w{2,40}` 命中非埋点调用）或注释行示例，
  如实标注 `suspectFalsePositive` 并**仍保留在分母**，不漂白、不静默剔除，留待运行时回执/人工复核。
- 双端触发一致 / 参数一致率需运行时回执 → 验收层 N/A，**不把代码级还原当作命中**。

---

## 11. 报告披露清单（dashboard 必须含）

1. 顶部「无人工输入·程序分析分母」+「诊断评分·不冒充正式验收」+「双板块并列」+ 改动状态徽章。
2. **整体指导 / 执行状态**：阅读须知、P0–P5 状态卡、评估依据总览（冻结包 / 回执 / code graph / 源码 / 截图 / 树）、根因结论。
3. **板块 A · UI 评估**：评分公式、综合分（纯像素 + 像素×状态）、**UI 匹配对**（统一四列：
   ①源端 ②目标端 ③差异热力图 ④叠加/黄线可拖 + 配对状态；单端缺失 N/A）、
   三粒度、逐场景可过滤表、A/B 类来源分列、动态判据、事件处理器全集。
4. **板块 B · 功能实现评估**：三率（诊断 + 验收分列）、**功能分母全集表（六列状态）**、保留项一个不删、
   codegraph 簇 / 交互路径 / 派生用例 / 埋点三要素、覆盖统计四态。
5. **整体结论与未解决问题**：诚实结论（非「通过」）、未解决问题逐项 + 下一步回填清单、
   口径与限制（含仓库改动状态披露）、证据链回溯说明。
6. 自包含：图片/视频 base64 内嵌、0 外链、0 坏图、每个数值可回溯证据包。
7. **本轮改动面盘点**：binding 数据 / 评估宿主 / 构建配置各改了什么；业务页面/组件零改动证据；
   若宿主或路由有变化，单列「评估脚手架变更」及对可比性的影响（边界见
   [ui-comparison-boundaries.md](ui-comparison-boundaries.md)）。
8. **复现性边界与噪声底状态**：数据身份可复现、像素指标同输入确定、截图/DOM 不保证跨环境
   bit-identical；噪声底已标定（路径）或「未标定噪声底」+ 所用阈值；重采例外逐条披露。

## 9. DOM 角色与文本能力

两端树通道可能提供不同粒度的节点、角色和文本。先核验通道能力，避免把标注差异计为结构差异。

**归一（`dom_adapter.py`，两端同规则，`normalize_dom` 内自动执行，回执 `dom.json.normalization`）**：

| 步骤 | 规则 | 目的 |
|---|---|---|
| 语义角色 | 有文本 → `text`；可滚动 → `scrollable`；ImageView → `image`；其余 → `container`。引擎角色保留在 `rawRole` | roleParity 只表达用户可感知的类别 |
| 透明包装折叠 | 容器仅一个子节点且边界重合（IoU≥0.9）、自身无文本/不可点/不可滚 → 子节点顶替 | 引擎多包一层 View 不再虚增节点数与深度 |
| 空文本归容器 | 无文本的 TextView 记 `container` | 避免角色虚增 |
| 叶子像素推断 | OCR 之后仍无文本的叶子节点，截图区域去重色数 ≥ `minColors`(800) 且边长 ≥ 40px → `image`（`imageInferred=pixel`） | 目标端裸 View 的图片有对应角色 |
| OCR 文本回填 | 该端树零文本节点时，对截图 OCR（仅宿主内容带内），框与叶子节点重叠则补 `text`，否则新增节点（`origin=ocr`） | 目标端有文本节点可参与 textDomF1 |
| 交互元素回执回补（可选，`normalization.interactivityReceipt` 开启） | 该端树里没有任何可点击标记时，用页面脚本导出的「带点击处理的元素」回执（`[INTERACTIVITY_RECEIPT]` 日志行）按矩形 IoU 命中节点，命中节点记 `clickable=true`、`clickableOrigin='receipt'`；回执另存 `<state>.interactivity.json` | 自行分发点击的渲染运行时不向系统层级暴露可点击性，交互元素指标才有目标端输入 |

**如实披露**：`capabilities.text` 按实况记录——树有文本 `true`、无 `false`、来自 OCR 回填
`'ocr'`（`dom.json.textSource='ocr'`）。回填后的 textDomF1 用字符 bigram 多重集 F1（OCR 的断句/
合并粒度与树不同，逐串精确匹配会把粒度算成差异），行内 `textDomMode=char-bigram(ocr)`。
OCR 不可用（非 macOS / 无权限）时回执记 `error`，textDomF1 回到 N/A，文本一致性由像素通道承担。

`capabilities.clickable` 同样按实况记录：树里有节点被标可点击 `true`；一个都没有 `'none-flagged'`
（可能是页面确实没有交互元素，也可能是渲染运行时自己分发点击、不向系统层级暴露——单凭树无法
区分，交互元素指标据此记 N/A，不按 0 计）；由回执回补 `'receipt'`（`dom.json.interactivitySource`
给出回执来源与命中 / 未命中数）。回执只补 before 树，不补 `#after` 树。导出片段见
`assets/interactivity_receipt.js`。宿主提供节点读取接口。接入时抽查点击绑定数量与矩形坐标，未核对前禁用回补。回执须自带视口。页面与截图的
坐标系可能差一个系统性偏移（宿主内容带 / alignPad），回补时先按整体 IoU 最优做小范围平移
对齐再匹配，偏移量记入 `interactivitySource.pageOffsetApplied` 披露；宿主会把每条日志另记进
监控通道，回补只认原始回执行。

**旧 dom.json 兼容**：未归一的既有树行内 `semanticRoles=false`，均值旁注 `roleNote`。
`dom_metrics.py` 在全部状态无可比行时退出码 2（n=0 不是结果），并对散落在指标目录外的
metrics 文件告警。

报告披露归一化策略、可比维度和原始通道能力，避免把采集方式造成的变化归因于实现质量。
