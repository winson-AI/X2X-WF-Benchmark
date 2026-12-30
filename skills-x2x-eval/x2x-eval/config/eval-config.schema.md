# 评估配置契约

复制 [eval-config.example.json](eval-config.example.json) 到评估工作目录，以 UTF-8 JSON 保存。示例用于规划，所有路径、阈值和状态均需按任务指定。仅填写实际使用的模块。工具路径的解析见[外部输入](../references/external-inputs.md)。项目、证据和输出路径建议用绝对路径，使各命令在不同工作目录下读取同一份输入。

## 公共字段

| 字段 | 类型与约束 |
|---|---|
| `run.id` | 非空字符串，唯一标识一组配置、证据和报告 |
| `run.outputRoot` | 输出目录。使用 `<工作目录>/ends` 时，采集脚本以其父目录保存 receipts 和 mock-set |
| `run.intent`、`run.evaluationScope` | 用户意图和评估范围。可选 ui、functional、code-quality、full。两项应一致 |
| `run.confirmedScope` | 原话分类为含糊或推定时，记录用户经澄清后选定的范围，必须等于 `run.evaluationScope`。明确的原话与范围冲突时不得用此字段绕过 |
| `run.reports` | 可选对象，键为 `ui`、`functional`、`codeQuality`、`summary`。值为互不重复的 HTML 路径，默认按 `run.outputRoot` 的父目录解析。只改变输出位置，不选择维度 |
| `run.allowExtraDimensions` | 布尔值。默认按指定范围交付，额外维度需明确许可 |
| `ends.source`、`ends.target` | 两个独立对象。`project` 指项目根目录，`label` 为展示名称。角色仅决定分母和比较方向 |
| `externalInputs` | 按阶段声明本地工具文件。路径相对配置目录，也可使用绝对路径。无需外部工具的阶段可省略 |
| `stateMatrix` | UI 状态数组。每项有唯一的 `state`、对应 `page`、`kind`、等待时间 `observeMs` 及有序 `interactions`，需要注入时提供 `inject` |
| `dataContract` | 基线输入、回放和身份约束。`bundle` 为冻结数据路径，`mockSet` 为隔离输入目录，`routeParams` 为入口参数。`failClosed` 要求缺证据时阻断 |

## 目标模块交付物

按模块评估源码时使用 `ends.target.requiredFiles`。取值为非空字符串数组，每项是相对 `ends.target.project` 的文件路径或 glob，支持 `**` 递归。建议使用绝对项目根。此检查将相对项目根按配置文件所在目录解析。

每项至少命中一个项目内的非空普通文件。绝对模式、含 `..` 的模式、指向项目外的符号链接、空目录和空文件均不能满足要求。检查只证实文件存在，可达性与语义一致性仍需独立验证。配置错误或缺失时，已启用的检查返回 R9 阻塞。省略整个字段保留离线复核与旧配置的行为，路由回执会标明未核验交付物。不要用空数组关闭检查。

## 每端独立设置

以下字段分别位于 `ends.source` 与 `ends.target` 下，不要求采用相同格式。

- `componentRoots` 是相对项目根的目录模式列表。`componentExtensions` 是包含点号的扩展名列表。组件键应唯一，语言不受内置解析器支持时补充外部清单。
- `inputKey` 指宿主接收数据的字段。`probeRoot` 和 `framework` 描述隔离宿主。组合入口由 `dataContract.compositionPath` 指定。按需提供 `device` 和 `driver`，设备标识、启动参数和注入命令均由项目声明。
- `receipts` 可提供 `eventMarker`、`fragmentMarker`、`ignoreMarker`、`runId`。只传纯 JSON 行时可省略标记。
- `liveCapture.bindings.<side>` 为独立文件描述，`path` 相对采集工作目录或为绝对路径，`format` 为 json 或 ts，文件不能重合。详见[采集准备](../references/live-capture-preparation.md)。

## 采集与可比性

新增取证可参考 [capture.example.json](capture.example.json)。仅在 `ui` 或 `full` 范围显式设置 `capture.enabled=true` 和 `capture.hook` 后，评估端主动发起截图、交互后截图、录屏和 DOM 请求。值为 `x2x-capture` 或可信 Python 文件路径。每端独立配置 `device`、`environment` 和可选的 `captureHook`。详见[请求、回执与校验规则](../references/capture-hook.md)。

Hook 采集可选 `capture.parallelEnds` 布尔值，默认 false。启用时按端声明独占且不重复的设备标识，两个端的环境不应共享同一 AVD。详见[双端并行与补采](../references/capture-hook.md#双端并行与补采)。

[引导与翻页](../references/capture-hook.md#引导与翻页)使用 `stateMatrix[].behaviorClass`（`carousel`、`pager`、`onboarding`），声明 `interactions[].atMs` 与状态级 `capture.video`、`capture.seconds`。多步分页在采集前配置 `normalization.gestureTitleRegions.<state>`，值为相对评估画面的标题区域，例如 `{"rectFormat":"xywh","unit":"ratio","bounds":[0.1,0.38,0.8,0.09]}`。此配置入口的旧裸数组按左、上、右、下读取。

`capture.enabled` 控制外部采集，`video.enabled` 和 `dom.enabled` 是其下的独立开关。启用时提供 `capture.viewport`、采集器和对应端设备标识。`capture.dom` 下的 `sourceFormat`、`targetFormat` 独立选择格式，`sourceTree`、`targetTree` 均支持带 `{state}` 的文件模板。没有设备时可直接提供两端已采集的状态产物；若上游迁移产物已按统一坐标空间预裁剪，应在 `<state>.capture.json`（或 manifest / evidence）中声明标准 `captureSpace` 对象，确保双端同为 `full-screen` 或同为 `app-content`（模式不一致时门禁判 `CAPTURE_SPACE_MISMATCH`，双端均为预裁剪 `app-content` 时自动跳过 `content_band` 防止与 `pageCrop` 重复裁剪）：

```json
{
  "captureSpace": {
    "mode": "app-content",
    "preCropped": true,
    "rawViewport": [1080, 2400],
    "contentBounds": [0, 96, 1080, 2240],
    "contentViewport": [1080, 2240],
    "artifactViewport": [1080, 2240],
    "coordinateSpace": "app-content",
    "rectFormat": "xywh",
    "unit": "px",
    "statusBarPx": 96
  }
}
```

详见[几何与交付契约](../references/cross-skill-handoff.md)。`capture.viewport` 的设备请求沿用 `宽x高` 字符串。配置 `captureSpace` 时按状态、端、全局采集的顺序取值，可在同一声明中按 `source/target` 分别提供。实拍必须声明原屏尺寸与 `preCropped=false`。

状态级 `capture.afterDom` 控制交互后树。内置采集启用 DOM 且有交互时默认采集首态和后态。自定义 Hook 可显式请求后态，随附的后态树也需通过同一套校验。动作可提供唯一字符串 `stepId`，投影和实测回执均保留此标识。

设备动作 `args` 或双端 `argsByEnd` 二选一。点击为 x、y，滑动为两组坐标和毫秒时长。默认 `raw-screen` 采用整数 px。`app-content` 使用内容区 px，`normalized` 使用内容比例 ratio，`logical` 需给出 `logicalViewport` 和单位 dp、vp、pt、css-px 或 logical。按端映射，允许显式顺时针 `rotation` 为 0、90、180、270 度。原屏设备点不再旋转，越界拒绝执行。第三方 Hook 须自行处理声明的空间。

`dataContract.echoTemplate` 可包含 `function` 和 `parameters`，用于补齐简写的请求，详见[数据契约](../references/data-contract.md)。不得在配置中写入真实密钥。缺少可验证身份时标记不可比。

- `alignment` 按任务选用 `uiAnalysisGate`、`targetSourceGate`、`startOrigin.calibration`，分别对应[分析](../references/ui-analysis-precondition.md)、[源码边界](../references/eval-precondition.md)、[起点校准](../references/start-alignment.md)。
- `comparabilityGate` 约束尺寸、绑定、交互后数据身份和有效内容。可选的 [comparabilityGate.pageChecks](../references/comparability-gate.md#pagechecks) 按基础页面状态指定至少两个必需文字锚点 `anchors` 和可选的排除文字 `exclude`。检查项、证据和阻断结果见[可比性规则](../references/comparability-gate.md)。
- `renderFidelityGate` 和 `interactionSampleGate` 约束结论与有效样本。缺少必要回执时按[声明检查](../references/render-fidelity-and-interaction-sample-gates.md)处理。
- `weights.composite` 指标权重之和为 1。`thresholds` 为各指标阈值，`grayBand` 为待复核区间。预先确定并随报告保存，缺失指标单独说明。`noiseFloor.pairsDir` 和 `whitelist` 按需指定同端重复样本及已审核差异。

## 功能、质量与报告

[零埋点诊断](../references/measurement-contract.md#零埋点诊断)需要同时设置 `functional.migrationEval.measurement` 中的 `mode="diagnostic"`、整数 `expectedTrk=0` 和非空字符串 `emptyTrackingReason`，并保留零字节 TRK 文件。

`functional.migrationEval` 中的 `fp`、`tc`、`trk` 分别指功能点、用例、埋点清单。`scope` 定义展示名称，`phaseEvidence` 指向两端清单和判定方法，`report` 指向输出报告。`measurement` 中的 `lock`、`evidenceSnapshot`、`graphContract`、`enumeration`、`featureContract`、`metricLedger`、`rejudgeDir`、`crosswalk` 和 `multiRun` 分别接入计量契约、证据快照、代码图、枚举、身份、台账、复判、映射和重复测量。启用的 require 开关必须有相应证据。验收规则详见[测量契约](../references/measurement-contract.md)和[严格验收配置](acceptance-strict.json)。

`perf.metrics` 列出可采集的指标，`runs` 为重复次数，`baseline` 为基线证据。记录测量环境、单位和样本数。按[报告模式](../references/report-modes.md)输出，不跨维度补分。

## 设备适配

`ends.<side>.viewport` 可覆盖外部采集器的统一视口。`ends.<side>.driver.transport` 用于选择录屏预检，非 `adb` 通道应提供对应的检查结果。内置设备驱动使用 ADB 命令。实拍批采从 `liveCapture.ends.<side>` 读取 `device`、`launchTemplate` 或 `launchTemplates`，还可独立设置 `boundPattern`、`missPattern`、`readyPattern`、`settleMinSec` 和 `stableTimeoutSec`。详见[设备准备](../references/device-setup.md)。

## 视频计分版本

`"videoScoring": {"version": "video-v2"}` 是默认值。历史复现可显式选择 `video-v1`。其他值阻断计划。分页和 `navigation` 需要动作回执，评分详见[视频协议](../references/video-channel-transient-protocol.md)。离线合并时标题区域按原录屏状态 ID 配置，已指定的区域不能改动。内置采集的两端 `environment.videoBackend` 同为 `screenrecord`（默认）或同为 `avd`。

## 模块 UI 诊断

可选的 `moduleUi.weights` 和 `moduleUi.interactivePages` 在采集前锁定。复核不同轮次取证时，用 `offlineVideo.configs` 和 `offlineVideo.pageToVideo` 逐页关联。详见[评分约定](../references/module-ui.md)。

## 三维指标

- `thresholds.text` 与 `thresholds.textCharF1` 指同一 OCR 文本目标，两者同时声明时值必须一致。关键路径别名 `keyPathPass` 与 `keyPath` 同样检查冲突。关键路径要求所有状态通过，不能将阈值设为 0。比例用 0 到 1 的小数，阈值必须为有限数。拒绝无可达值的严格阈值，例如 `ssim > 1` 或 `lpips < 0`。告警带下界 `pixelmatchWarnRatio` 严格小于失败界 `pixelmatchFailRatio`。
- `weights.composite` 精确列出 ssim、dom、layout、interaction 四项，使用有限非负数且总和为 1。每个状态四项均有观测才产生综合值。灰区只提示复核，不覆盖正式判定。规则、权重或交付快照发生变化时重新测量。
- `weights.pixelOnly` 仅支持 ssim、lpips、psnr、mse 的非负有限相对权重，总和须为正。缺省依次为 0.40、0.30、0.15、0.15。显式配置中省略项不计权重。`normalization` 中的 thr_lpips、psnrRef、mseRef 必须为正，单独用于评分缩放。
- 从交付清单生成的 [metricPlan](../references/metric-plan.md) 绑定源端状态、作用域、阈值和证据。配置由导入脚本生成，变更时从源端计划重新导出。保留诊断范围和正式验收的边界。

交付状态的可选 pageChecks 分别以 screenshot、after 为键，值为 anchors 与可选 exclude。仅对具有双端执行绑定的页面生效，由导入器按状态生成并冻结。初始、动作后和步骤组件的选择方式与检查点证据见[指标选择](../references/metric-plan.md#动作后与步骤选择)。
