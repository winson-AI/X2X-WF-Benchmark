# 真实工程执行、源端复采与业务复验

宿主适配器负责平台命令、设备复位、安装、预览、原始树及事件规范化。知识库提供技术栈相关的能力选择和字段映射。控制器使用同一套单次与分片核验逻辑，源端运行结果决定业务预期。目标端已有实现与源端不一致时须更新目标。以下字段按需加入原用例，原有门禁继续生效。

## 安排验证顺序

1. 按冻结计划区分每轮必测、缺陷复现、可选诊断和最终验收。登记每端设备占用、构建和输入身份。先用已有源端观测做[稳定性预检](optional-evaluation.md#源端稳定性预检)。与业务有关的变化进入源端复核。
2. 对独立诊断，优先复现场景中最早的失败步骤及其必要前置条件。涉及键盘和系统返回时同时记录焦点、可见性和内容。按住、滑动等临界行为记录实际分派、文本或业务回调及画面时间。先量同端波动，再归因双端差异。保留预先登记的所有样本。
3. 把允许独立恢复的长清单按可复位边界分批，事先登记顺序、稳定 ID 和重叠核对规则。每批结束即落盘，记录首尾状态、实际输入和执行回执。中断后复核已完成批次，重跑缺失批次及前置步骤。不能拆开的完整路径仍须整链复测。
4. 同一设备一次只交给一个执行者。可在设备继续采集下一批时，对已封存的前一批只读计算和校验。性能采样应隔离高负荷任务。出现可稳定复现的阻断时，先处理原因，再启动依赖该结果的可选长任务。每轮强制评估、完整复验、退化检查和独立审计照常执行。

## 设备和构建

为已有 visualChecks 与 layoutChecks 的场景配置独立执行身份。设备可以是模拟器、浏览器上下文或其他可追溯的运行环境。

```json
{
  "executionChecks": {"source": "source-device", "target": "target-device"}
}
```

采集请求的 executionDevice 给出当前端身份。单次运行的默认构建必须由 run 回传同一个 buildSha256，构建组仍按原清单核对。分片从原始 build 文件取摘要。宿主读取实际安装产物并返回 executionReceipt 文件引用（path 和 sha256）。独立 JSON 原件须包含以下字段。

- caseId、verificationId、side、inputSha256、buildSha256 与控制器上下文相同。runId 与当前观测相同。device 与冻结配置相同。installedSha256 来自本次部署后读取的产物。
- captures 按实际提交的 screenshot、tree、after、video 逐项绑定 SHA256。单次内联 tree 取规范 JSON 摘要，其余文件取原始字节摘要。截图、树必需。录屏抽帧沿用原始录屏、动作及采样点校验。
- events 按 launch、每个 action、capture 排列。kind 表示类型，atMs 为同一时间轴严格递增的非负整数毫秒。action 需带 step、actionSha256 和 treeSha256，分别绑定 actionChecks 的步骤 ID、冻结动作和对应后帧树。已有 triggerAt 必须在同一时钟上数值相等。若动作帧声明 at，还会核对启动 ≤ 前帧 ≤ 触发 < 后帧 ≤ 采集结束。采集适配器负责统一时钟原点。无动作时只证明启动与采集，不能据此声称完成了交互路径。
- 摘要算法为 governance.digest 或 governance.sha。原件不得跨执行复用。绑定检查不能证明不可信插件没有编造记录，应另留编译、安装、输入日志与原始媒体供审计。

## 源端稳定性

默认仍要求源端多次复采内容一致。先固定数据、权限、输入法与动画稳定点。仅在可解释的非业务局部渲染变化反复出现后，经复核显式配置 visualChecks.sourceNoise，并冻结 viewport、layoutChecks、executionChecks 及至少三次 policy.sourceSamples。

```json
{"rectFormat":"xywh","unit":"px","bounds":[960,0,40,60],"maxPixels":120,"maxDelta":6,"reason":"经独立复采确认的工具栏装饰动画"}
```

bounds 为剔除状态栏后内容坐标的起点、宽度和高度，右下不含，面积最多占内容 2%。所有独立样本两两比较，变化必须同时满足位置、变化像素数量、最大通道差上限。阈值均为整数，maxPixels 从 1 到区域面积，maxDelta 从 0 到 255。用于源端 screenshot 和 after 的轮内稳定性检查。跨轮继承还需保留原预算并对照首次源图，目标端容差不能放行区域外漂移。原本要求完全一致的指标仍逐像素核查。越界、业务树变化、输入、构建、语义、动作、录屏帧等冲突仍阻断。样本报告保留差异范围与实测值。目标对比仍用未遮盖的源图，沿用原视觉、区域和历史基准门禁。不得据失败结果扩展区域来遮蔽真实业务差异。

## 业务集合和返回行为

将以下规则加入 layoutChecks.collections。原有 components 继续验证几何。角色可按端指定，适配器把跨框架字段映射为同一业务含义。

```json
[{"id":"results","source":"row","target":"item","fields":["label","code"],"timeline":true}]
```

宿主收到 collections 的角色、字段和时序要求。如果页面同时存在多个同角色列表，可在集合规则中声明 `"containers":{"source":"source-list","target":"target-list"}`。两端分别以唯一可见容器 ID 限定后代范围，容器自身不计为结果。容器不可见表示该帧没有可见项，重复容器 ID 阻断核验。按显示顺序提交完整可见列表，使用稳定、非敏感且唯一的 itemKey。字段支持非空字符串、布尔与数值。源端所有检查点均为空、身份重复或必需字段缺失时无法建立可验证的结果。timeline 默认关闭，只核对最终树。开启时必须声明 actionChecks，核对初始帧和每步后帧，允许中途集合为空。对输入法、返回栈等状态可将实际运行时状态建模为具备恒定身份的状态节点并逐步核验。未采集的分页和隐藏条目不能推断为通过。

差异列出 missingKeys、extraKeys、changedKeys 和 reordered。可通过 factRef 关联已有源事实和目标实现。像素达标不能抵消漏项。诊断时先查看 preview.attribution 中目标引用、前后代码跨度、文件摘要及构建关系。只有同路径跨度与文件内容均变化，且新构建满足历史验证条件，才标记 verified。此标志不代表修复成功，应结合 repairReview、effects 及实际指标复查。无定位证据时不推断函数级归因。候选决策逐项核对业务身份与状态。即使缺失数相同，修复一项又丢失另一项也会记录退化并阻止自动回退。候选决策保护已恢复的业务项，保留可比较的完整构建，禁止拼接各轮最佳值。历史候选只用于诊断，不豁免当前构建复验和独立审计。

使用 App Content 时，原图摘要证明文件未被修改，内容区的 RGBA 摘要用于跨轮截图比对。状态栏变化不会改变内容区的历史依据。屏幕几何、声明的内容区、源端业务画面或测量条件发生变化时，仍需独立检查。录屏依据同时绑定原视频和步骤窗口。

## 多端时钟与复采

先确定设备、构建、真实窗口和输入。每次预览验证设备上的安装产物、前台应用与本次构建一致。保持原始截图、录屏和 DOM。仅在双方各自的 App Content 空间计量，移除状态栏后同步转换节点与操作位置。执行回执的 `captures` 绑定原始通道，窗口回执的 `captures` 还需绑定每个命名视频帧。

录屏时用设备时钟和帧呈现时间核对原点。可变帧率视频应解码采样时刻处于显示区间的帧，保留帧序号、区间、观测时刻和摘要。缺少可靠映射时补采。不能拿计划延迟、上一轮录屏或未来帧代替。达到 `maxFrames` 仍未稳定时，采集器应完整交回窗口及最后原件。检查 `captureWindow.changes` 中的就绪、结构、像素和噪声超限次数。窗口完整但源端持续变化时，先补采源端。窗口缺失、提前中断或末帧不匹配时先修复采集链。单独采集的诊断图不能用于放行。

多次源端采集中，显式启用的检查点耗时需逐步稳定。未要求的计时抖动不应替换或放宽其他验收依据。

原生适配器可使用 `handoff_rules.presentation_indices(pts_ms, duration_ms, observations_ms)` 定位当前显示帧。传入同一录屏零点下的真实时间戳序列、时长和采样时刻，单位都为毫秒。只有检查点、触发和解码帧本来就共用视频时钟时才声明 actionEvidence.clockOrigin 为 video-start。评估端对照原始录屏重新解码核验，单独记录字段与可见效果。

即使未抽取单帧，只要动作与录屏都明确使用视频时钟，仍应检查触发对应的动作、顺序、时钟单位和前后采集区间。只有独立时钟的记录按各自时钟核验，不隐式对齐。视频帧的显示区间左闭右开，恰好在切换时刻选择新帧。

## 动态基准与状态就绪

在源端用例上声明 `dynamicContent`。每条规则需要唯一的 `id`、已采集的 `channel`、`kind` 和经复核的 `reason`。规划时从源端源码、重复采集与业务知识确认类别。不得根据目标端分数自动扩大容差。动态规则只追加约束，原始数据、原有通道和验收阈值仍完整保留。

| 类别 | 必需证据 |
|---|---|
| `deterministic` | 确定性通道沿用原生核验 |
| `replayable` | `fixtureSha256` 绑定 `governance.digest(case["input"])`，外部数据仍须通过输入绑定或执行证据证明实际消费 |
| `semantic-dynamic` | `path` 选择可复现的业务值，至少两次源端采样。原始通道若仍有不可解释的漂移，应先固定数据 |
| `transient` | 使用 video 与已声明的录屏检查点。保留原始视频和帧时间戳 |
| `render-noise` | 只用于已批准的 screenshot 或 after 局部 sourceNoise，至少三次源端采样 |
| `uncontrolled` | 无法建立基准，先处理数据与采集条件 |

业务值路径使用字符串键和非负整数下标。保留类型，不将 false、0、空值互换。源端复采报告中的 `sourceDriftDetails` 标出漂移的业务项与效果标识。

在已有 `liveExecution` 内可增加以下字段。

```json
{
  "conditions": {
    "source": [{"id":"loading","count":0},{"id":"list","attribute":"loaded","equals":true}],
    "target": [{"id":"spinner","count":0},{"id":"results","attribute":"loaded","equals":true}]
  },
  "retryFrames": 2
}
```

每帧必须同时满足原 ready 节点、可见节点数量和声明的属性。可选 itemKey 限定业务对象。计数默认 1。条件丢失后重新累计连续帧和静默时间。采集端读取下发的 maxFrames 总上限。初始窗口未稳定时，允许在原超时内追加有限帧，总数不超过 128，不重新触发动作或增加修复预算。记录完整时间线。耗尽预算时检查 `captureWindow.motionBounds` 和 `retryFramesUsed`。变化范围是内容区 XYWH 像素诊断，不自动生成遮罩。

控制器按两帧间实际变化像素汇总 `motionBounds`。当变化之间有连续空行或空列时，另按 `motionRegions` 列出至多 16 个矩形。每个矩形记录内容区 XYWH 像素坐标、累计发生过变化的像素数 `pixels` 及单个像素的最大变化次数 `peakTransitions`。它们只用于定位变化，不推断光标、时钟或业务动画的来源。先对照源端源码、DOM 和时间轴，再决定如何固定数据或调整复采时机。

`conditions` 可以用 `within` 限定可见容器，用 `itemKey` 绑定业务行。不能从遮挡、不透明绘制区域或受保护的匹配节点推断加载已结束。声明了能力清单的适配器应提供相应节点与属性。已知不支持时在预检阶段处理。声明互相矛盾的计数或属性会阻断预检。

## 局部效果与源码复验

`localEffects` 逐项声明动作前后应发生变化（change）或禁止变化（unchanged）。以下为三种独立的选择方式，按用例能力采用。

```json
[
  {"id":"selection","kind":"node","step":"tap","source":{"id":"star","itemKey":"A"},"target":{"id":"favorite","itemKey":"A"},"attribute":"selected","expect":"change"},
  {"id":"icon","kind":"region","step":"tap","region":"starArea","expect":"change"},
  {"id":"count","kind":"value","channel":"logic","before":["old"],"after":["new"],"expect":"change"}
]
```

- node 读取同一次 actionChecks 动作绑定的前后树。两端可映射不同组件 ID，业务 itemKey 必须相同。使用 `$exists` 表达节点出现或消失。普通属性需要两帧都存在唯一可见对象。控制器下发 `actionChecks[].observeEffects`，只含当前端选择器和属性。节点通过原生动作回执绑定到相邻帧，按冻结视口裁剪可见范围，并核对父级禁用状态、业务行和容器。不能用同名的另一行证明效果。
- region 在单动作场景读取 screenshot 和 after，复用 visualChecks.regions 中的区域与状态栏转换。该项为精确像素约束，保留原有区域容差指标。多步场景按步骤树及视频检查点验证，不把整段录屏归属到其中一次操作。
- value 读取已声明通道里的前后业务值。纯逻辑用例无需浏览器和图片。状态值须来自同一冻结输入的实际执行，调用因果或业务写入还须配置对应的轨迹与副作用核验。

先核对源端实测变化与预期，再分别核对双端前值和后值。源端矛盾、对象歧义和缺证先补查，不凭最终相似度推断效果。查看单次运行的 `effect-decisions.json` 与修复任务的 `effectRepairs`，分片查看 `workflowFeedback` 及工作包。结合源端位置、目标文件、失败样本和关联用例，按 initial-state、rendering、state-transition 或 business-effect 定位问题。

### 如何阅读效果回执

查看每份 workflow-feedback.json 或分片回执内的 effects。按步骤核对预期、实际变化和判定。即使两端都变化，也要验证前值和后值。例如，输入后应出现结果节点，空提交后应保留已选业务值。录屏无法分辨细微操作时保留视频指标 N/A，另列节点或字段核验，不相互补分。

动态媒体使用原始文件摘要和原生画面或视频比较结果。若只有动态媒体，查看媒体通道判定，不产生独立的业务恢复结论。分片中的业务值须使用规划路径及源端实测基准。无双端观测的命令断言不能作为业务值或媒体效果证据。

### 如何决定下一轮

| 判定 | 后续动作 |
|---|---|
| REPAIR、IMPROVED | 按失败选择器、具体样本回执和目标源码映射修复。重新构建、部署、预览和回放 |
| RECOLLECT | 样本不完整。保留实测失败、未解决项和此前已通过项，取得完整新序列后再确认恢复 |
| RECHECK_SOURCE | 源端状态、选择器或业务证据已变化，先复核基准 |
| RECHECK_EXECUTION | 对应代码或构建曾失败，不能用它证明同一问题已修复 |
| REGRESSED | 已通过项再次失败，保留退化记录并转入诊断 |
| SWITCH_STRATEGY | 仍有相同差异，检查定位和执行条件，沿用原有预算与停滞判定 |
| MET | 仅当前局部效果和业务项满足要求，仍须核验原生通道、显式目标、工程回归和独立审计 |

首样失败且末样成功时，effectRepairs 中的 observations 仍指向失败样本。重试、中断或补采不能清除失败候选。修改无关文件不能证明已映射代码改变。

## 动态区域的源端归因

采集窗口用尽后，控制器按源端每一帧的内容区坐标寻找唯一且最小的公开可见包围节点。只有所有帧中的节点、业务身份、角色和焦点一致，才列为 CANDIDATE。并列、缺失或跨帧变化保持 UNRESOLVED。候选只用于排查，不能修改基准、屏蔽像素或直接触发目标源码修复。

可以通过用例 motionBindings 提供按源节点 ID 索引的知识。每项包含 kind 和 symbol，分别表示来源明确的行为假设和源码符号。由项目适配器结合框架知识生成，交由操作者核实。未注入时仅提示焦点动画、重复绘制或瞬态变化等候选。sourceAnchor 指向源端用例位置，空间重合本身不证明绘制原因。

同一区域有多个同名且业务身份相同的可见对象，或变化区域与不可观察内容重叠时，不推断唯一归属。知识库绑定只作为声明的假设，不证明符号就是动态绘制的根因。

需要更密集的原始节点时，在 source 窗口的每帧附加 motionEvidence 文件引用。JSON 原件必须带 caseId、side、verificationId、buildSha256、runId、imageSha256、treeAtMs、original 和 tree。original 是同帧宿主树的文件引用，tree 是规范化后的公开树。补充树必须完整覆盖整个窗口，不能将两种来源的帧拼在一起。补充树只参与诊断，无法替换原有就绪树。证据不一致时记录 UNVERIFIED。

## 分开测量应用响应与采集开销

既有 checkpointDeltaMs 继续按触发到检查点判定。motionDeltaMs 表示运动帧时长差。两者均不能代替业务响应读数。liveExecution 回执额外列出采集窗口 wall time、每帧采样间隔及截图和结构树观测的时间偏差。时差只用于诊断，不能从原检查点指标中直接扣除。

需要独立的应用侧计时时，在用例中增加 responseTiming。每个动作步骤可选择一项硬约束，无动作检查点的业务调用使用 operation。

```json
{
  "responseTiming": {
    "operation": {"metric":"businessResponseMs","mode":"extra","limitMs":80}
  }
}
```

适配器根据 collection.timingMetrics 采集。响应的 timingEvidence 须回传完整 evidenceContext、runId、unit 为 ms、clock 为 monotonic 以及 steps。每步必须提交与动作回执相同的 triggerId，operation 用本次 runId。时间戳均为该端同一单调时钟上的非负整数毫秒。宿主负责时钟映射，不能映射时应阻断该项。

| 读数 | 端内时间区间 | 用途 |
|---|---|---|
| businessResponseMs | receivedAt 到 businessCompletedAt | 业务完成 |
| firstEffectMs | dispatchAt 到 firstEffectAt，同时提交 receivedAt | 首次可见效果 |
| settleDurationMs | receivedAt 到 settledAt | 状态稳定 |
| dispatchLatencyMs | dispatchAt 到 receivedAt | 分发诊断 |
| captureCostMs | captureStartedAt 到 captureCompletedAt | 采集诊断 |
| treeCollectionMs | treeStartedAt 到 treeCompletedAt | 树采集诊断 |

先在端内计算时长。absolute 比较双端时长差的绝对值，extra 只约束目标端额外耗时，读数不超过 limitMs 才通过。后面三项不独立驱动源码调整。源端复采时只用业务读数检查一致性，原有执行身份、视频时钟、样本数、退化保护及审计继续生效。

所有步骤必须与动作回执的顺序一致，不能串用触发标识或带入上一次操作的采集。采集允许与业务重叠，但不早于本次动作分发。无分发时间时，以接收时间为观测起点。captureComparison 单列目标减源端的窗口差和图树时差累计差，正负号都保留。没有业务完成探针时，businessMeasured 为 false。

按步骤取完整序列的最差值。仍然超限且比历史有效最优值更差时转审，部分样本不能替换历史最优值。确有改善仍需核对源码及构建变化，原有检查点阈值和修复预算继续生效。

## 由评估结果生成受控补丁

单次运行在 repair-plan.json 中列出可定位的失败项、根因假设、源端与目标端锚点、证据和关联回放范围。分片工作包传递定位与生产文件范围，仍由对应实现者修改和独立验证。

单次运行可以配置可信宿主的 plugins.propose 命令及 policy.proposalFiles 允许修改的相对路径清单。该方式与预置 metricRepairs 互斥。沿用 generate 做首次生成。下一轮向提案方提供独立 target 副本、findings、repairTasks 和 diagnosis。宿主根据证据及知识库提出修改，不能直接修改副本或真实工程。仅使用已审核的本地插件，文件范围校验不提供进程级沙箱。

返回 ok 和 patch。每个补丁一次只改一处。finding 取自本轮 findings 的键。file 和 sha256 须与该任务允许的文件及当前摘要一致。before 为唯一匹配的源码原文，after 为替换文本，reason 解释修改依据。无法可靠定位时返回 ok 为 true 且不提交 patch，控制器停止并要求重新规划。

控制器校验写入范围及候选身份，保留修改前快照，重新构建并完整回放。优先看 candidateReview 与评估记录。仅有检查点耗时差时先复核测量环境。引入新失败、选中问题未解决且无已确认改善、复用构建或验收中断时，恢复可核对的上一候选并标记 RESTORED_REPLAY_REQUIRED。恢复只证明文件内容一致，下一次正式验收仍须重新执行。未通过的候选不得交付。

## 源端绘制与应用事件

将入口、动作、状态、绘制和副作用分别定位。源端用例的 anchor 只证明入口，不能用来代替发生变化的函数。来源绑定 motionBindings 的每个节点可追加 site，包含相对源码路径 file、完整文件 sha256、从 1 开始的 line、symbol 和 role（render、state 或 effect）。预检在已声明的源码范围内核对符号与摘要。

可在源端 executionReceipt 附加 motionTrace 文件引用。原件绑定 caseId、side、verificationId、runId、inputSha256、buildSha256 和 clock 为 execution-ms。events 逐项给出 id、node、可选 itemKey、实例 instance、site 的规范 JSON 摘要、atMs、frame 路径及 imageSha256。控制器以真实像素重新核验事件后的局部变化。归属有四种结论。

| 等级 | 证据边界 |
|---|---|
| UNRESOLVED | 节点无法唯一匹配或不可观察 |
| CANDIDATE | 几何或先验匹配，尚未证明执行 |
| CORROBORATED | 同一实例和源码位置在至少两段不同的真实变化帧之间有执行事件 |
| VERIFIED | 另有已批准、同条件的开启、关闭、恢复三组受控实验，关闭后区域稳定，恢复后再次变化 |

受控实验须在 motionBindings 对应条目中声明 intervention。motionTrace.controls 按节点 ID 引用独立文件，绑定 source 侧、设备、构建、输入、用例、baseRun、site 摘要、节点 node、itemKey 和 intervention。runs 必须分别有独立 runId，phase 依次为 on、off、on。各组至少三帧，frames 逐帧记录 atMs、tree 和 image 原件引用，采样间隔相同。仅在受信任的适配器确实切换了指定因素时采用。任何等级都不能自动屏蔽区域、放宽阈值或覆盖原生失败。

## 应用内部探针契约

有应用探针时，在 responseTiming 之外声明 applicationProbe。maxOverheadMs 为预先批准的探针开销上限。source 和 target 按同一逻辑步骤分别声明有序的源码位置数组。每个位置包含 file、line、symbol、sha256 及 role。动作起点为 action，末端为 state、effect 或 render，中间可记录入口、跨线程交接和状态。无界面的调用使用 operation。两端路径、符号和语言可不同。预检和实际执行时重新核对原始源码，源文件变化后应重新审查绑定。

采集器从 collection.probeSites 获取本端计划。宿主使用隔离构建和已授权的插桩机制，保留原始构建及其功能对照，结束后移除临时探针。applicationTrace 与 timingEvidence 共享执行身份，包含原版与探针版构建摘要 controlBuild、probeBuild、原版及探针版实际 logic 结果摘要 controlOutcome、probeOutcome、至少三次 overheadMs 及每步 events。首事件 parent 等于 triggerId，后续 parent 指向上一事件的唯一 id。每项 site 为冻结位置摘要，atMs 为应用内单调毫秒。首尾时刻须与 receivedAt、businessCompletedAt 相符。时间倒序、错用执行身份、构建相同、结果改变或校准超限均不可通过。

先核实两端业务边界是否可比。探针写日志的开销不能代表完整插桩扰动，不可将其从原检查点指标中扣除。原始画面与性能验收仍需使用规定的构建。探针事件按实际运行收集，不上传原始业务载荷或账号信息。

## 多文件候选与策略搜索

保留单处 patch 返回方式。宿主也可返回 candidates 数组（最多 16 个）。每项必须针对当前 findings 的一个键，使用请求中的 baseDigest，并给出 reason 和 changes。每个变更只声明一次文件。示意结构如下。

```json
{
  "ok": true,
  "candidates": [{
    "finding": "当前失败项键",
    "baseDigest": "本轮完整源码摘要",
    "reason": "根据源端状态逻辑与布局调整关联实现",
    "changes": [
      {"file":"view","sha256":"当前文件摘要","edits":[{"before":"原片段","after":"新片段"}]},
      {"file":"model","sha256":"当前文件摘要","edits":[{"start":0,"end":3,"before":"old","after":"new"}]}
    ]
  }]
}
```

start 和 end 是原始 UTF-8 字节位置，左闭右开。省略位置时要求原文唯一。区间不可重叠，所有编辑基于同一个原文件。所有文件必须在 proposalFiles 和本次失败任务授权范围内。可用 policy.proposalLinks 显式关联额外的已映射生产文件，每项指定 caseId、file、symbol。新增文件还需在 policy.proposalCreates 按用例声明精确路径，使用 sha256 为 null 和 create 文本，不能覆盖已有文件。语言或 AST 适配器应先把编辑投影到这些可复核区间。

先过滤无效方案及已试内容，再按影响范围、文件数、变更后文件规模和内容身份确定执行顺序。候选在私有目录中完整构造，全部校验成功才切换；失败则整体恢复。候选集内仍有替代项且剩余轮次足够时，先重建、复验恢复的版本，重新核对授权及基准后再尝试其余候选。出现基准漂移、独立评审阻塞或预算不足时停止。交付时离线重放候选和恢复证据。排序只决定试验顺序，不能用成本抵消验收失败。

可在单次提案模式的 policy.searchBudget 中设置正整数上限 candidates、builds、deployments、sourceSamples、targetSamples、wallSeconds。与原有 maxAttempts、单次命令超时和无进展判定共同约束。恢复回放同样计费，已验证的前序运行继承消耗。时间预算在调度边界核验，进行中的命令仍受原超时限制。分片继续通过工作包和原有实现者执行，不会绕过文件所有权及终审。

## 受控实验与状态复验

先确认源端普通构建的业务输出、路径和采集条件，保留原始帧。实验在独立副本执行，控制器只下发已声明的单因素实验。项目适配器负责实际切换和读取生效状态。没有安全开关或独立证据时停在关联阶段。

- 当源端运动区域与运行事件相互印证且已声明 intervention 时，归因项生成 controlTask。将它传给采集包的 probe_session.intervene，switch 接收因素与阶段并返回实测阶段，capture 返回 phase、独立 runId、binding 和 frames。binding 是完整任务的规范 JSON SHA-256，任务中的 trace 只计算未附加 controls 的原始轨迹。实验成功后把原件引用放回 motionTrace.controls，复核器核对恢复确认、区域、事件、等距对照时序、节点、结构和区域外画面集合。区域外不一致、关闭时仍变化或恢复后不再变化均不能确认因果。实验结论只用于诊断，源端普通构建必须重新采集，原有动态预算仍需单独审核。
- 非 UI 的 dynamicContent 可在 semantic-dynamic 的 logic 路径上声明 intervention。源端 valueControls 按条目 ID 提交，任务在采集请求同名项上补入 id、context 和 baseRun。每个实验帧含 atMs 和完整 value。只有所选字段可以变化，其他业务输出须与普通执行一致，正式对账仍使用原始输出。
- liveExecution.runtimeState 由源端观测确认后冻结，双端使用同一个 expect 和可选的 protect 节点列表。每一帧的 runtimeState 包含 facts、occlusions 和空的 extraActions，状态与该帧截图和树一同保存。平台适配器将原生焦点转换为业务身份。丢失焦点信息时应报告缺证。键盘请求与实际显示分开测量，imeVisible 需与 kind 为 ime 的遮挡一致，bounds 使用 App Content XYWH 整数像素。遮挡受保护节点、焦点变化或状态不符会重置连续窗口。不得用返回键、点击或裁剪消除差异。非 UI 适配器可用 runtime_readiness.poll 等待队列、事务或异步结果，保留 observations，等待超限停止采集。

示例中的预期由该路径的源端行为决定。

```json
{
  "runtimeState": {
    "expect": {"foreground": true, "focus": "recipient", "imeVisible": false},
    "protect": ["confirm"]
  }
}
```

## 应用采样与策略选择

应用内探针可设置 applicationProbe.sampling，包含 mode（cold、warm 或 steady）、warmup（0 至 16）和 count（2 至 128），只用于 businessResponseMs。两端遵循相同重置和输入协议。每个样本独立运行并提交运行身份、验证身份、单调时钟事件链、构建摘要、对照结果和校准数据。采集器将 mode 写入 applicationTrace 后按时间顺序调用 probe_session.series。首个正式样本仍绑定外层执行，samples 依次保留预热和其余正式运行。缺样、重复、混样、结果漂移或校准超限均停止判定。预热不进入统计，全部执行消耗预算。默认不启用额外采样。

按序号逐对计算原契约的绝对差或额外耗时，最差差值参与失败路由和跨轮次退化保护。中位数、最大值、MAD 以及至少 20 个样本时的 P95 仅供诊断。业务完成、首个可见反馈、稳定点和采集耗时各自保留，禁止相互替代。

需要重新生成策略时，在 policy.strategySearch 中按优先级声明至多 16 个策略名。提案服务从 strategySearch.available 对应 finding 的列表中选择 strategy，读取 history 中的候选、基线、作用文件、outcome 与决策，并根据当前源端证据和差异生成修改。对相同父候选和问题排除已试策略，其他基线上参考历史结果排序。同策略仍按影响范围和变更规模择优。恢复后须重新运行父候选并重新授权，原候选池不能代替重新取证。仅在实现问题、证据充分、预算足够时继续。评估复核、源端变化和硬指标退化沿用原有阻断规则。未配置时保持原有候选池行为。

### 复核与恢复边界

- 使用独立副本实施开关实验。设备、原始事件、归一化结构、内容区大小与指定位置构成同一实验条件。实验不得复用基线或其他阶段的执行身份。某区域对照失败时保留该区域已有的轨迹佐证，单独标记 controlStatus 为 UNVERIFIED，不得影响其他区域的独立判定。
- 业务计时的 worstPair 从 1 开始，source、target 和 signedDeltaMs 都指向该对，方向为目标减源端。absolute 模式下任意一对源端更慢且超过限值时，触发 SOURCE 补证，保留超限和其他失败项。暂停该路径的目标修复，检查环境负载、业务结果与源端基准，再按冻结计划完整重采。禁止剔除离群点或拼接不同批次。历史沿用须匹配输入、构建和全部正式源端读数。
- 等待期间，受保护节点的实际位置变化会重置安静窗口，部分离开视口也不能作为可操作证据。平台提供的业务焦点不能覆盖公开树中的反向证据。自绘控件缺少原生焦点时，需通过框架内部探针取得业务焦点证据。键盘隐藏或后续可输入都不能单独证明焦点。
- 当 strategySearch 已开启且完整测量显示退化或进展不足，若剩余预算允许，控制器恢复父版本并在下一轮执行一次独立构建、部署和同路径复验。保留原有 REVIEW 和拒绝原因，即使父版本通过也停止自动提案。缺证、不可比或预算不足时只报告已有证据，不以恢复动作冒充复测。复核明细见 candidateReview.review，只有 replayAttempt、replayCandidate 和完整样本记录齐全时才能确认已复验。
