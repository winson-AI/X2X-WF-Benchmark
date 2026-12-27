# x2x-eval · 双端还原度评估方法论 v2

> 指标公式、适用条件与证据要求。任务参数由评估配置提供。

## 1. 评估设计三原则

| 原则 | 内容 |
|---|---|
| **可重演性** | 口径（状态集/维度/阈值/公式）先文档化冻结，采集与指标脚本分离；任何一轮都能脱离既有产物全量重跑 |
| **可比性** | 双端同数据源、同请求身份、同交互序列、同测量通道；评估单元 = 页面 × 状态 |
| **可归因** | 差异必须能定位到因子（数据契约 / 视口形态 / 布局标尺 / 图片资源 / 动效时点）；轮间对照是归因的第一手段 |
| **二分定位** | 故障先二分其所在层（数据契约 / 注入通道 / 驱动 / 度量通道），每轮只改一个因子再复测；禁止多因子同改后凭感觉归因 |

## 2. 数据回放契约（评估的地基）

1. 源端录制冻结数据（状态 × 请求记录 × payload），sha256 全验通过后作唯一数据源。
2. requestId = sha256(canonical({kind, function, parameters}))，**两端同构**——这是"同请求"的形式化。
3. **fail-closed**：冻结集外请求一律返回错误，绝不落真实网络；miss 是证据不是故障。
4. **回执即证据**：每状态留 hits/misses/tabsOk 回执；交互点击以期望回执哈希校验。
5. **已知屏障披露**：冻结集外恒 miss 的请求（结构性不可重放，如含时间戳的参数）列入
   `knownBarrierMisses`，在口径声明中披露，不计入端间差异。
6. **参数敏感性验证**：统一双端公共参数前，逐参数做单参数增量冒烟 + 冻结命中对照；
   任一端请求身份漂移即从公共参数集剔除并披露（见 pitfalls：路由参数透传不对称）。

## 3. UI 一致性指标（四层比对）

### 3.1 分层判定框架

```
L1 控件结构  → DOM 一致率、文本一致率（元素集合比对）
L2 布局样式  → 布局一致率（位置+尺寸）、样式一致率（字形/颜色/字号）
L3 像素感知  → SSIM、LPIPS、MSE、PSNR、PixelMatch（差异像素比 + 逐状态判定，§3.11）
L4 交互后状态 → 交互一致率、关键路径
```

规则判定优先：每层按阈值判 PASS/FAIL/中间档；中间档（阈值邻域，带宽可配）触发视觉模型
复核（截图 + 理由留证），视觉模型不覆盖规则判定。

### 3.2 公平性：同法测量

跨引擎比较时，一端树有文本、另一端渲染层不暴露文本是常态。因此结构类指标全部用
**同一测量通道**（同一 OCR 引擎、同一语言包、同一坐标系换算）测两端截图；
树仅用于宿主身份与系统界面补充。

### 3.3 指标定义速查

| 层 | 指标 | 定义 | 阈值方向 |
|---|---|---|---|
| L1 | DOM 一致率 | OCR 文本元素（归一化串）匹配 F1；同串多元素按中心最近贪心配对 | ≥99% |
| L1 | 文本一致率 | 字符 bigram 多重集 F1（对 OCR 断字鲁棒）；辅：元素串 F1 | ≥99% |
| L2 | 布局（严格） | 匹配元素中心距 ≤40px ∧ 宽比 ∈[0.6,1.67] | ≥98% |
| L2 | 布局（对齐后） | 先去全局中位偏移再测——归因口径，区分平移差 vs 结构差 | 参考 |
| L2 | 样式 | 字形紧采样色差 ΔRGB≤60 ∧ 字高比 ∈[0.7,1.43] | ≥98% |
| L3 | SSIM | 灰度均值，Gaussian σ1.5，半径 6，13×13 窗口，裁去 6 px 边缘 | >0.95 |
| L3 | LPIPS | 深度特征感知距离（alex）；依赖不可用时记 N/A 并披露 | <0.05 |
| L3 | MSE / PSNR | 逐像素差平方均值 / 10·log10(255²/MSE) | 参考 |
| L3 | PixelMatch ratio | 差异像素比：OKLab HyAB 色差（|ΔLr|+√(Δa²+Δb²)）> threshold(默认0.1) 判差异像素，Vysniauskas 2009 抗锯齿邻域探测豁免 AA 像素（aaIgnored 披露）；输出 diffPixels/ratio/aaIgnored，逐状态另产 PASS/WARN/FAIL 判定（§3.11）。优于 MSE/PSNR：感知加权 + 阈值天然吸收边缘 1~2 灰阶抖动，MSE 等权放大该噪声 | 判定规则 §3.11 |
| L4 | 交互一致率 | tab 点击结果一致性（双成功/双失败均计一致）∧ requestId 命中集 Jaccard 均值 | ≥97% |
| L4 | 关键路径 | 每状态"boot ∧ 基础记录命中 ≥4"，全状态两端全过 = 100% | 100% |
| — | 综合分 | 0.3×SSIM + 0.25×DOM + 0.25×布局(严格) + 0.2×交互（权重可配） | — |

### 指标判定与测量范围

表中的单项 SSIM 与 LPIPS 使用严格边界。逐状态 PixelMatch 采用 §3.11 的联合规则，SSIM 等于仲裁值时属于告警侧。差异比例以实际计数比较，原始数值用于聚合、投票和回放，仅显示时舍入。报告低分筛选、复核灰区和归一化参考值不参与正式阈值判断。多候选区域分别记录每框测量值及判定。PixelMatch 所在行沿用最低 SSIM 框，像素综合分沿用最低 S_pixel 框。先核对 selection、画布和 XYWH 区域，再比较数值。

冻结树按角色贪心匹配。boundsMatchRatio 取满足 IoU ≥ 0.3 的源端节点比例，原 boundsIoUMean 继续按该定义兼容读取。matchedIoUMean 仅平均已配对节点的实际 IoU。无配对时记 N/A。结构综合分保持原有权重，文本、未匹配节点、业务身份和局部位置误差单列。OCR 文本 F1、树文本 F1 与结构匹配率分别记录证据来源。

按 [源端指标计划](metric-plan.md) 对账时，指标身份包含算法、量纲、方向、选择范围和采集依据。相同单位不代表可以共用阈值。UI 通道误差与感知比例独立，检查点耗时与录屏运动时长独立。关键路径要求双端分别提供启动布尔回执或对应状态的 `.boot` 事件，并达到命中门槛。按状态归属统计，按请求 ID 去重。提供命中明细时，计数须与明细一致。不能由命中次数推断启动成功。未观测的状态保留在计划分母中。显式启动失败仍判失败。交互结果仅在双端都有明确布尔值时判断是否相符。缺步骤不能与显式失败配对。请求集合为空时不添加满分，源端完全没有行为证据时保留 N/A。

### 3.4 指标退化防范

- **采样背景主导**：截图大面积纯色/背景区域会稀释差异，使相似类指标虚高——
  相似分高不等于一致，必须结合 DOM/文本层共同判定。
- **OCR 噪声**：断字/乱码方向随机，单元素指标噪声大——用 bigram/多重集口径摊薄，
  必要时以噪声底标定该指标的固有噪声。
- **宽松窗口虚高**：位置类阈值放宽（更大中心距/更宽容宽比窗口）只会抬分不增信息；
  主口径宁严勿宽，宽松口径仅作归因参考并显式标注。
- **符号抵消**：见 §3.5 偏移画像——反向偏移源相消是位置类指标最隐蔽的退化模式。

交互后的截图与树须对应同一状态、视口和采集区域。独立通过门禁的后态树可提供诊断明细，原计划外的后态不追加到既有指标分母。实测后态业务输入不匹配时保留不可比原因。

### 3.5 偏移分布画像（位置类指标的强制附件）

位置类指标必须附带偏移画像，禁止只报中位数：

- `offsetMedian`：全局中位偏移 (dx,dy)
- `vScaleSlope`：纵向位移 × 深度线性拟合斜率（纵向标尺差）
- `vScaleResidual`：拟合残差（区分系统标尺差 vs 局部乱序）
- `centerDistMean`：匹配元素中心距均值
- **符号构成与单调性**：正向/负向偏移元素占比、偏移方向是否随深度单调。匹配不足三项、深度变化不足或纵向偏移恒定时，`depthCorrelation` 输出 `null`，报告显示 N/A。布局命中率和阈值判定保持原口径。

理由见 pitfalls「反向偏移相消假象」：方向相反的偏移源会使中位过零、位置类指标虚高，
画像 exposes 这类假象。

### 3.6 评估单元：页面 × 状态矩阵

状态矩阵必须覆盖（`stateMatrix[].kind`）：

| kind | 构造方式 |
|---|---|
| default | 冻结数据正常回放 |
| loading | 骨架期时序采样（渲染完成前截屏） |
| empty | 数据侧构造空列表 payload |
| error | fail-closed miss 注入（选择核心请求置 miss） |
| long-text | 数据侧构造超长文案 payload |
| interaction | 交互序列后末态（tab 切换/滚动/下拉） |

### 3.7 聚合：均值 + 投票 + 加权

- **典型场景聚合**（Root/tab 等）：维度内状态均值 + 达标多数决（投票）+ 维度间加权综合。
- **卡片/楼层加权**：同类卡型取均值、不同类按权重（`dimensions.byCardType`），
  需要卡型对齐映射作底料。
- 报告同时呈现：均值口径（对阈值）与投票口径（达标状态数占比），两者分歧时以投票口径
  判定"整体还原"，均值口径定位短板。
- **N/A 不冒充 0 分**：某维度 composite 因指标缺失（如单态预览轮 interaction 无输入）
  不可计算时，该维度不入加权分母，`weightedComposite` 输出 null 并在
  `unscoredDimensions` 列出缺失维度；禁止以 0.0 冒充。

### 3.8 噪声底（先测底，再定阈值）

1. 取**人工确认合格**的页面对（可以是同端两次采集：端自比对，或设计确认的双端合格对）。
2. 用与正式评估完全相同的口径测每指标，得噪声分布（mean/std/p95）。
3. 阈值 = 噪声底 + margin；margin 与阈值写入 config 并在报告口径声明中列明。
4. 无噪声底时使用验收阈值，但必须在报告中披露"未标定噪声底"。
5. **像素指标的比较区域必须与计分一致**（`normalization.crop`，默认各端自身主体框对齐交集）；
   `noise_floor.py` 按 `eval_lib.score_candidates` 取同一区域，回执 `scoringBasis` 与
   `scoringBasisExpected` 不一致（`basisConsistent=false`）时建议阈值不可用。整图标定的噪声底
   不能套用到裁剪口径的分数上。
6. **重复截图口径**（`noiseFloor.repeatRuns`：同一 mock-set 用只改 `run.id` / `run.outputRoot` 的配置
   副本采集两遍）只量采集噪声，不含跨端渲染差异；重复截图几乎逐位一致时，建议阈值 ≈ 1 − margin
   的含义是「低于阈值不是采集噪声」，不代表跨端可达到。需要含跨端渲染差异的阈值时，另用人工
   确认还原合格的**双端对**（`noiseFloor.pairsDir`）标定，并在报告里写明用的是哪一种。
7. 默认 `thresholds.lpips = 0.05` 来自重复截图口径的标定（93 对有效对，p95 = 0，+ margin 0.05）；
   `thresholds.ssim = 0.95` 同理（p95 = 1，− margin）。换设备、宿主或比较区域（`crop.scoreAlign`）后须重标，
   重标前报告沿用默认值并披露。

### 3.9 白名单（设计确认的平台允许差异）

- 白名单规则：`{scope, match:{text|region|state}, reason, confirmed_by}`。
- 命中元素/状态从 DOM/文本/布局/样式分母中剔除并重算（`metrics-adjusted.json`）。
- 报告单列"豁免清单"：每条豁免的理由、确认人与影响量。白名单不豁免像素层（像素层
  差异最终应由其他层差异解释）。

### 3.10 视口对齐参数

宿主视口存在差异时按[起点校准](start-alignment.md)测量。披露参数、调整范围、残差和请求身份验证结果。

SSIM 比较区每条边扣除 6 px 后必须仍有可用窗口。原尺寸 App Content 或比较区域短边不足 13 px 时，记录 `NO_VALID_SSIM_WINDOW`，留分母，不生成无效数值。

## 3.11 PixelMatch 差异像素比与逐状态判定（L3 判定项）

`pixel_metrics.py` 的 `pixelmatch_metrics`（mapbox/pixelmatch main 分支口径的 numpy 移植，
`OKLab HyAB` 色差）：

- **色差**：sRGB→线性→LMS→OKLab。8 位通道值先除以 255，暗部线性段与幂函数段均以 0–1 为输入。HyAB 距离 = |ΔLr| + √(Δa²+Δb²)（Lr 为 toe-corrected
  亮度，黑白 = 0..1）；`threshold`（默认 0.1，`thresholds.pixelmatch`）即最大可接受 HyAB
  距离，超阈值记为候选差异像素。
- **抗锯齿探测**（Vysniauskas 2009 邻域亮度分析）：候选像素 3×3 邻域内 gamma 空间
  Rec.601 luma 的 ramp 判定（等值兄弟 ≤2 且同时存在更暗/更亮邻居）+ 双端 hasManySiblings
  校验；被判 AA 的像素不计数、单独披露 `aaIgnored`。截图为不透明 RGB，透明混合通道不适用。
- **输出**：`diffPixels` / `checkedPixels` / `ratio = diffPixels/checkedPixels`（核心判定项，
  越小越一致）/ `aaIgnored`。与 pixelmatch v5.0.2 及更早的 YIQ 平方差口径**数值不可互比**；
  不进 S_pixel 预注册公式（S_pixel 仍为 0.40·ssim+0.30·nLPIPS+0.15·nPSNR+0.15·nMSE）。

**逐状态判定规则（P1–P5，按优先级）**：

| 优先级 | 条件 | 判定 |
|---|---|---|
| 1 | ratio == 0 | PASS（感知层面无差异，SSIM 不再一票否决） |
| 2 | ratio ≥ 0.8% | FAIL |
| 3 | 0.5% ≤ ratio < 0.8% 且 SSIM < 0.95 | FAIL（伴随结构异常） |
| 4 | 0.5% ≤ ratio < 0.8% 且 SSIM ≥ 0.95 | WARN |
| 5 | 0 < ratio < 0.5% | PASS（阈值内噪声） |

- 判定写入 `pixel-metrics.json` 逐状态行（`verdict`/`verdictRule`）与 summary
  （`verdictCounts`）；N/A 态不判定、留分母（「未判定」单列披露）。
- 阈值可配置：`thresholds.pixelmatch`（色差阈，默认 0.1）/ `pixelmatchWarnRatio`
  （默认 0.005，仲裁带下界）/ `pixelmatchFailRatio`（默认 0.008，硬失败界）/
  `thresholds.ssim`（默认 0.95，P3/P4 仲裁阈）。报告展示（判定分布卡图例）引用
  配置实际值渲染，不硬编码阈值文案。
- 报告呈现：KPI「样本统计」行判定分布卡 + 「像素+DOM 指标」行 PixelMatch ratio 均值卡；
  B.1 匹配对总览判定规则表；逐 fixture 卡片判定徽章与 ratio（`build_report_ui.py`）。

## 4. 功能还原度（跨框架跨语言）

| 项 | 定义 | 分母 | 构造方式 |
|---|---|---|---|
| 迁移清单完整度 | 已迁移的页面/路由/接口数 | **源端实际总数** | 脚本抽取双端清单（pages/路由/functionId）+ 人工确认；表明整体完整度 |
| 功能覆盖率 | 目标端已实现**且可达**的功能点数 | 功能点总数 | 功能点清单（复用 checklist/交互文档）+ 驱动回执证明可达性 |
| 行为等价率 | 双端结果一致的用例数 | 完成测试用例数 | 用例库（交互序列+断言）双端执行；对应功能点的覆盖状态提供该项阈值 |
| 埋点一致率 | 双端一致的事件（key/参数/时机）数 | 存量抽取+人工输入的事件总数 | 源码抽取埋点清单双端 diff；作为行为等价的一类 |

语义边界：完整度看"迁没迁"，覆盖率看"能不能用"，行为等价看"用起来一致吗"——
三者分母不同，禁止互相混算。逐点判定的作业流程与状态模型（功能点五态 / 用例
gating / 埋点三维度）见 §4e 三阶段对齐范式。

**程序分析分母来源（functional_inventory.py）**：无人工输入时以静态抽取提供
分母全集合（路由/网络接口/事件处理器/埋点调用四类，含逐条 file 证据）；
人工输入（manual.json）可增删改，remove 必须给理由。代码级"目标存在"仅是
implemented 的必要条件，可达性仍由回执证明——口径不因库存来源放宽。
跨引擎命名不可直接对齐的类别（事件处理器命名/埋点函数名）需人工对齐表，
未对齐项保持 miss 不漂白。

## 4b. 评估粒度（三层单元）

| 粒度 | 发现 | 数据 | 区域 |
|---|---|---|---|
| component | 源工程抽取 ∪ 人工（盲区补充） | 所在页面状态冻结数据 | anchor/region；不虚构区域，未解析计入分母 |
| floor | config 声明 | 按楼层设计的回放录制状态 | region/anchor |
| page | stateMatrix 聚合 | 页面维度回放录制 | 缺省全幅 |

分母 = 抽取 ∪ 人工（不缩水）；卡型加权用 weights.byCardType。
**region 语义契约：归一化 [x, y, w, h]（宽高制）**——全链路（config 声明、discover_units、
units_metrics、pair_compare_extract、build_report 裁剪）统一此口径；按角点 [x0,y0,x1,y1]
解析会导致宽高错误或裁剪为空。

## 4c. 多通道冻结形态

通过 `externalInputs.captureProducer` 指定采集器，`eval_driver.py` 根据 `capture` 配置逐状态触发。采集器保留原始数据及失败原因。缺少通道时不得伪造视频或树。

- **短视频**：统一采集窗口、手势与时间锚点。核对时长、帧数和时序覆盖。
  帧数<4 判 STATIC_FRAME_DEGRADATION 如实披露。关键帧 = 均匀采样 ∪ 场景切换
  top-K；帧对按时间最近邻配对（吸收起录偏斜），帧级像素口径与静态态同实现。
  ffmpeg 缺失走 macOS AVFoundation 抽帧回退。
- **DOM 冻结**：通过 `dom_adapter.py` 统一角色词表、坐标与能力声明。按各自视口归一化至 [0,1]。缺失文本能力时 textDomF1 记 N/A，可单独报告 OCR 结果。

## 4d. 功能资产盘点（源码分析强调 code graph）

functional_inventory.py 无人工输入时四类资产（路由/接口/事件/埋点）走程序分析
分母全集合；`--provider homegraph --strict-graph` 时真正使用 code graph CLI：
status 索引规模（去千分位逗号）/ init 生命周期 + 对双端**实跑** query/files 符号
枚举（graphEvidence：symbol→file:line 来自图输出，非正则造证）+ callers/callees
调用链 grounding。functionId 键大小写兼容（re.I，避免目标端 network=0 缺口）。
CLI 不可达/索引失败才回退 static 并显式披露；--strict-graph 下回退非零退出，
杜绝"声明 homegraph 实跑 static"的静默冒充。静态分母口径不随 provider 改变
（公平性：分母不因 provider 而变），图只做证据增强与归因。

## 4e. 三阶段对齐范式（功能迁移评估 · migration-alignment）

完整口径见 [migration-parity.md](migration-parity.md)；执行器
`functional_migration_eval.py`。流程：**P1 存量项目理解**（源端冻结分母基线：
功能点/用例/埋点三清单）→ **P2 目标项目现状**（逐点语义核验：目标端 file:line
证据 + 迁移状态）→ **P3 迁移进度对齐后评估**（fail-closed 校验 + 指标 + dashboard
报告）。逐点判定模型：

- **功能点五态**：full 完全 / part 部分（子能力缺失、未接线或口径偏差）/ none 功能缺口 /
  none-platform 平台特例 / none-dissolved 场景消解——后两类保留分母、单列披露，
  另给「排除平台口径」参考值（主口径不剔除）。
- **判定单元与证据**：FP 由 `functional_semantics.py` 从源码结构与代码图谱重建，分
  `page/page-capability/component/hook/request/util/common`；`full` 必须同时满足
  「目标端存在语义等价声明 + 已真实接线（import/JSX/`usingComponents`/同页调用）」，
  目录同构不算接线。事件名等行为锚只在无符号命中时用于发现改名实现（记 `part`）。
- **用例 gating**：显式 result 优先；缺省按关联功能点状态自动判定（none→不一致、
  平台特例→阻塞不计分母、全 full→通过、含 part→pending 披露桶）——功能点完成
  状态为行为等价率提供执行阈值。
- **埋点三维度**：调用发生 + 标识一致（eventId/SPM）+ 参数一致（键集+取值来源）
  → 一致 / 部分一致 / 缺失；作为行为等价的一类。
- 指标附加口径：覆盖率宽松（部分×0.5）与排除平台参考值；等价率分母=完成用例
  （blocked/pending 单列）；埋点宽松（部分一致×0.5）。

## 5. 迁码性能（线上基线）

| 指标 | 采集 | 基线 |
|---|---|---|
| 冷启动首帧时延 | `am start -W` totalTime + 首帧检测，N 次取分布 | 线上宿主实测（人工提供）或双端对照 |
| 内存 | `dumpsys meminfo <pkg>` PSS/RSS（冷启后/稳态/峰值） | 同上 |
| 资源利用率 | `dumpsys cpuinfo` / top 采样 | 同上 |

性能数据与功能/UI 评估同轮采集（同设备同温机条件），避免跨轮不可比。

## 6. 报告 spec（自包含 HTML）

```
#hero    三大评分卡（UI 一致性 / 功能还原度 / 迁码性能）：值 + 阈值 + 三态徽章 + 噪声底对照列
#vid     短视频帧一致性卡 + 双端录屏内嵌可播放（poster/filmstrip/双源，见 §6b）
#dom     DOM 结构一致性卡（统一 schema 树通道）
#units   评估粒度拆分表（component/floor/page：综合 + 已测/分母 + N/A 原因）
#pair    三粒度配对对比（pair compare，见 §6a）：page 全屏 / floor 边缘对齐 / component 代码层抽取
#na      N/A 原因汇总表（不留裸 N/A，逐项给原因）
#fn      功能还原度卡 + 功能资产库存表
#perf    迁码性能卡
#dims    分维度聚合表（均值 + 投票列 + 加权综合），红黄绿着色
#exempt  白名单豁免清单（理由/确认人/影响量）
#states  逐状态卡片：四列对比（①源端 ②目标端 ③差异热力图 ④叠加/黄线可拖）+ 指标 chips + 偏移画像 + 回执明细
#method  口径与限制声明：数据契约、参数口径、噪声底状态、白名单、N/A、结构性限制
```

证据链要求：报告内每个数值可回溯到证据包（截图/树/回执/请求 diff）。

组件规则（防反模式）：
- **对比四列防压扁**：①源端 ②目标端 ③差异热力图 ④叠加（源端底层/目标端蒙板，
  黄线在叠图上直接拖动 1–99%）；四列同宽同高、同坐标系，禁止缩到半宽并排——
  压扁后的截图无法对照像素级指标，也放大了"看起来差不多"的错觉。
- **三态徽章**：达标/接近/未达标 + N/A，颜色只作冗余编码，结论必须可由文字读出。

### 6a. 三粒度配对对比

每个单元依次展示基线预览、共享输入及绑定证据、待评预览、评估结果。按粒度选择裁剪口径。

| 粒度 | 裁剪口径 | 实现 |
|---|---|---|
| page | 全屏整幅（region [0,0,1,1]，高分辨率） | build_report 直取整幅 |
| floor | **边缘对齐**：像素行能量安静带吸附（行 std<10、连续≥4 行、±0.05 窗口）；声明 region 与对齐 region 双披露 | pair_compare_extract.py |
| component | **代码层卡片抽取**：三方证据链（组件源码字段引用 × 冻结响应值 × dom 文本命中）按 functionId→楼层收敛，y 跨度守卫防跨楼层错配 | pair_compare_extract.py |

- component 预览层（region + previewSsim）**不入 units 计分口径**——计分口径的 STATE_UNBOUND
  等如实保留；预览只作证据展示，未定界单元 N/A 给原因不虚构区域。
- 组合数据：冻结响应按 functionId→楼层映射（config pairCompare.functionFloorMap 声明）
  抽取内容文本，展示"回放数据驱动渲染"的证据链。
- 输入契约：`metrics/pair-compare.json`（floors/components/notes），缺文件时 build_report
  自动回退到 units-metrics 的计分口径呈现（component 聚合 N/A 卡）。

### 6b. 录屏展现要求

- **首帧预览**：为 `<video>` 提供 poster，便于加载前核对内容。
- **filmstrip 抽帧带**：每端 N 帧静态并排（ffmpeg tile），供无播放环境下的逐帧分析；
- **双源**：内嵌 base64 主源（自包含）+ 相对路径回退源（`../<end>/<state>.mp4`）；
  mp4 文件保留在 source/target/ 供外部工具直接分析；
- 录屏口径声明：双端同手势滚动中录制（静止画面容器退化见坑类总表 B）。

## 7. N/A 政策

- 在依赖 OCR 的综合评估中，缺图或任一端 OCR 元素少于 3 个时，像素、DOM、布局、文本及样式记为 N/A。交互仍按实际回执独立统计。独立截图、冻结树与录屏测量各自检查证据，保留可用结果。
- 以源端状态清单为分母，逐项披露计划、可比、通过与缺测数。只在同一状态的 SSIM、DOM、严格布局和交互齐全时计算综合分，不得用不同状态的单项均值拼算。重复状态须先消歧。白名单应用后重新计算受影响的测量结果及覆盖。
- DOM 采用 OCR 回填时按字符二元组计算文本 F1，原生树文本按元素多重集计算。两种模式分别披露，不跨模式比较改善。录屏按源端计划逐步核对动作、窗口、时钟与采样率，变化帧数折算的运动时长不能代替真实触发到检查点的耗时。
- LPIPS 依赖不可用 → N/A + 披露。
- 结构性不可重放（时间戳参数等）→ knownBarrierMisses + 披露，不计端间差异。
- N/A 占比 >20% 的维度判定为"证据不足"，不给出达标结论。
- **不留裸 N/A（报告硬要求）**：报告任何 N/A 必须附原因——
  units 层带原因码（STATE_UNBOUND/REGION_UNRESOLVED…）并配人读解释；
  功能层带 na 字段（如 cases 未提供）；报告设 N/A 原因汇总表集中呈现。

---

## 8. 隔离组件 mock 注入范式口径（UI/功能双板块）

> 本章为「组件 / 楼层 / 页面三粒度 + 双板块」范式的评估学补充；完整纪律见
> [诚实交付契约](honest-delivery.md)，报告形态见 [Dashboard 报告规范](dashboard-spec.md)。
> 与 §3 的「页面 × 状态矩阵」v2 口径**并列**，不互相取代、不混算。

### 8.0 组件对齐执行策略（card/group/page 由小到大）

> 评估对象 card→group→page 由小到大；同一份 mock 数据 + 同一组件
> （with attributes，props 按真实接口接线）+ 双端同起点（alignPad design px 标定）；
> **分诊原则：组件只应有细节差异，大面不一致先归因框架/容器/数据三选一再评分**
> （不得在框架性偏差上计算逐像素分）。完整契约见
> [component-parity-strategy.md](component-parity-strategy.md)。

## 8.1 三粒度与隔离宿主

| 粒度 | 渲染要求 | 数据 | 禁止 |
|---|---|---|---|
| component | 双端各自隔离宿主**单独渲染真实组件** | 同类组件同一份数据、同一 hash、直接注入 | 整页截图裁剪冒充；旧全页图改标 |
| floor | 完整楼层/组件组合数据 + 楼层完整截图**边缘对齐** | `frozen:<requestId>#<jsonPath>` 组合切片 | 裁剪页面图代替组合渲染 |
| page | 全屏双端真实对照（明确标注**非**独立组件渲染） | 同一冻结包 fail-closed 回放 | 把页面分当作组件分 |

楼层对齐规格：双端宿主楼层上/下边缘同 y 起点对齐、scroll 归零后比较；视口/设计宽度/状态栏占位逐项披露。

### 8.2 UI 公式（纯像素 + 像素×状态两路并列）

```
S_pixel        = 0.40·ssim + 0.30·nLPIPS + 0.15·nPSNR + 0.15·nMSE
nLPIPS/nPSNR/nMSE = clamp 归一化（阈值/参考值由 config.normalization 提供）
eventUi        = 0.5·afterSsim + 0.25·deltaMagParity + 0.25·deltaMapSsim
S_state        = mean(eventUi over 有效事件)          （刷新 / 下拉 / scroll 前后四图四树）
S_pixel_state  = S_pixel × S_state                    （乘积；无有效事件 N/A，不默认 1.0）
S_static       = 静态单元 S_pixel 参考均值             （另一路纯静态口径，并列披露）
videoComposite = 0.7·frameSsim + 0.3·motionParity  （仅旧版 caps/video 组件短片）
```

Hook 与离线回执录屏依 `videoScoring.version` 计分，见[视频协议](video-channel-transient-protocol.md)第 4 节。

**「涉及交互的不用」仅指 UI 公式不掺功能命中分**；UI 自身状态变化仍做 event 前后对比。
事件分母 = 源码事件处理器全集合，必含刷新/下拉/scroll 子集；事件结果数据来自保留 mock（fail-closed）。
状态层规格：`before_a / after_a / before_b / after_b` 四图四树 + `eventTriggered` 回执。

### 8.3 功能三率方法与分母全集

| 方法 | 产出 |
|---|---|
| `codegraph-node-clustering` | 功能簇分母（homegraph 真实 query/files 符号枚举 + 调用链 grounding） |
| `code-analysis-restoration` | 代码级还原诊断值（真实源码 `file:line`，逐簇/逐点/逐步骤） |
| `interaction-path-analysis` | 交互路径 + 自动派生用例（触发→functionId/参数→分支→状态→返回→渲染→埋点） |

三率分母互不相同、禁止混算；每率同时给**诊断层**（`ratioCodeLevel` / `ratioCodeAnalysis`）
与**验收层**（`ratioFull` / `ratio`）两列。代码级存在 ≠ 可达；接地 ≠ 等价；还原 ≠ 命中。
分母全集（报告逐项列状态）：功能簇 / 交互路径 / 派生用例 / 埋点点位 / 事件处理器 /
mock 场景 bundle / 楼层单元 / 动态场景 / 静态场景 / perf 指标。
保留项 `interaction(命中 Jaccard) / keyPath / hits-misses / featureCoverage /
behaviorEquivalence / trackingParity / perf/*` 一个不删，证据不足者 N/A + 原因。
分母统一标注「**无人工输入·程序分析分母**」。

### 8.4 mock 两类来源与覆盖统计四态

- **A · frozen**：`frozen:<requestId>#<jsonPath>` 冻结包真实响应切片；
  **B · synthetic**：`synthetic:<file>:<branch>` 源码合成（不可见组件强制 `synthetic·不可见`）。
  真实切片结论与合成结论**分开统计**，缺独立渲染截图时两类均 N/A。
- 每组件至少含 `default` 场景并覆盖全有效分支与必要组合；页面冻结数据可复用为组件/楼层输入，
  按「组件 → 楼层/组合 → 页面」复用，不为三层各造一套 mock。
- 派生场景必须源端真实运行并采集截图/树/消费证据，再目标端同数据回放；不能沿用原数据截图。
- 覆盖统计四态分别统计：`已生成 / 双端已触发 / 已验证 / 通过·失败`（`pending` 单列）；
  **JSON 有效 ≠ 全覆盖**，缺输入/能力/环境的有效分支继续留在分母。

### 8.5 非空白判据（评分守门）

`max(std) > 8 且 distinctColors > 1000`（PIL `ImageStat` / `getcolors`）。
只检查 PNG 头和尺寸可能误计空白宿主，须结合内容判定。
三类判定：`GENUINE_INDEPENDENT_COMPONENT_RENDER` / `DUPLICATE_FLOOR_RENDER`（同楼层重复，
两两 `meanAbsDiff` 极小，不计独立子卡）/ `BLANK_RENDER`（留分母 + 诊断）。
实现统一收敛到 `scripts/honest_delivery.py:nonblank_metrics()`，`ui_scores.py` 与采集脚本复用同一口径。

### 8.6 诊断层 / 验收层分列与 N/A 政策

| 层 | 允许数据 | 报告标识 | 禁止 |
|---|---|---|---|
| 诊断 | 真实源码 file:line / code graph / 真实注入回执（含单端）/ 真实像素截图 | `ratioCodeLevel` / `ratioCodeAnalysis` / 页面层 `S_pixel` + 「诊断」徽章 | 冒充验收、编造命中、与验收值合并 |
| 验收 | 双端运行时回执 + before/after 四图四树 + 2-5s 视频 | `ratioFull` / `ratio` + 三态徽章 | 无证据给数字；缺证据一律 `null / N/A` |

页面层 `S_pixel` 为**全页粒度诊断值**（采集时序与宿主校准差异可能影响分数），
不代表隔离组件还原度、不冒充验收。源端单端注入回执**不计入跨引擎命中分子**。
所有缺证据的有效分支保留在分母，N/A 不冒充 0 分，逐项附人读原因。

### 8.7 自适应、动态与埋点

- 不为强行对齐丢失源组件自适应能力：保留真实布局规则，回归容器宽度/内容/字体条件。
- 源码动态判据（animation / transition / Animated / requestAnimationFrame / scroll-view /
  onPullDownRefresh / skeleton / swiper-autoplay …）必须带 `file:line`；命中单元补 2-5s 视频。
- 埋点三要素（触发点 / 参数来源实参表达式 / 源码位置）以 `file:line` 静态还原；
  正则误匹配与注释行示例标注 `suspectFalsePositive` 并**仍留分母**，不漂白、不静默剔除。

### 8.8 报告形态

`build_report_parity.py` 产出**四区块 dashboard**：
§1 整体指导/执行状态 · §2 板块 A UI 评估 · §3 板块 B 功能实现评估 · §4 整体结论与未解决问题；
每区块给「评估数据 / 评估依据 / UI 匹配对 / 功能分母全集 / 状态」五要素。
**双板块互不加权，禁止「A+B 综合总分」**。详见 [dashboard-spec.md](dashboard-spec.md)。

### 8.9 全量 mock 矩阵（轴系构造与场景身份）

> 完整纪律见 [mock-matrix.md](mock-matrix.md)；此处定口径要点。

- **轴系来自证据**：数据/视觉自变量从组件数据契约与源码分支盘点产出（不拍脑袋枚举）；
  `dataState`（normal/empty/null/fail/hidden）为必有轴——边界态通常占矩阵大头，
  缺轴 = 分母结构性缩水。
- **默认全笛卡尔，例外须声明**：跨乘全组合保证「每个 mock 都执行」；仅对源码证明的
  互斥/无效组合显式剔除并留覆盖统计。禁止以组合爆炸为由抽样，禁止制造无效组合。
- **场景唯一身份**：`fixtureId + rawDto + itemSha256` 三元组；交互派生场景
  （`__ev_<event>` 后缀）是**独立分母**（派生态证据单独成账，不并入静态层）。
- **数据来源优先级**：线上冻结切片 > schema-faithful 合成（AI 生成数据允许，
  但 AI 只造数据不造证据；合成 DTO 须过 schema 契约校验 + 引用资产逐 URL 可达验证，
  provenance 必标且与冻结结论分开统计）> 粒度间复用切片（组件→楼层→页面，
  不为三层各造一套 mock）。
- **静态绑定证明**：执行前逐场景核验源端 fixture 内联数据与目标端页面内联数据
  hash 全等（N/N 才放行）；这是「mock 是唯一自变量」的矩阵级形式化。
- **分步走（staged rollout，人工门控）**：矩阵达千级时推荐先跑「通用 mock 代表轮」
  （每组件 1 份 canonical default 非空 mock，分型采集不降级），出独立子集报告 +
  轻量 QA，**经人工确认后**再启动全字段矩阵——通用数据冒烟通过后，字段矩阵的
  失败才有归因意义；第一步回执直接并入第二步分母（零浪费）。实施细节与报告
  形态见 [mock-matrix §0/§5](mock-matrix.md) 与 [dashboard-spec §2.6/§2.7](dashboard-spec.md)。
- **target-missing**：目标端未实现/不可达类别，源端执行留证 + 目标端诚实
  SOURCE_ONLY，仅披露不补实现不评分（§8.6 分母语义）。

### 8.10 空态与边界态渲染政策（评分语义）

边界态（dataState != normal）下，稳定空白可能是正确的空态行为。根据输入契约、注入回执和渲染证据区分合法空态与加载故障。

**合法空态 CAPTURE 判据**（全部满足）：
1. settle 帧序列尾部 ≥3 帧逐字节全等（确定性渲染）；
2. 注入回执干净：probeInput≥1 ∧ probeMount≥1 ∧ renderShellErr==0 ∧ replayHit==0；
3. 同管线下 normal 态场景渲染正常（通道健康对照）。

**评分语义**：空态 pair 正常评分——blank-vs-blank 为一致（行为等价）；
blank-vs-content 为**真实迁移分歧**，如实计低分并归因，不丢弃、不白名单豁免。
normal 态空白仍按非空白判据守门判故障。回执以 `emptyStatePolicy` 块披露
dataState/双端 blankLegit/尺寸收敛量测是否跳过（空白端无卡片可量）。
