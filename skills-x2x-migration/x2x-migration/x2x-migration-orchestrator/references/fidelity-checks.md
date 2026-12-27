# 画面、时间轴与语义布局

在用例或验收路径冻结前选择需要的检查。双端使用同一输入、动作与视口。原始树、精确通道、独立预期、媒体比较、逐步断言及审计继续生效。各项分别给出结论，其中任意失败均需处理。视觉评分及局部预览只帮助定位。

启用任一检查都需要双端实际构建。单次采集建议在回执顶层回传 `evidenceContext` 的各个字段与唯一 `runId`。缺少动作、字段、业务、会话、构建组或独立探针的执行绑定时，必须完整回传这些字段。分片按[取证协议](evidence.md)提交构建和原件引用。源端对照画面、布局树、布局视口或所选步骤树发生变化时，复盘按新的参照核算修复效果。

策略、用例、`interactionCoverage` 与采集回执中的 `viewport` 采用 `[width,height]`，宽高必须为一致的正整数。单次运行、分片、浏览器适配器和局部预览都可接收已有的 `{width,height}`。只转换宽高的表示形式，密度等额外冻结属性仍需一致。即使只比较布局，也要保证两端使用相同的裁剪边界。若没有冻结尺寸，且双端均未报告视口，则仅按树中导出的边界比较，无法确认屏幕外的裁剪。

跨框架时先约定可比的树表示并留存各端原件。单次运行和规划分片对声明的 `tree` 通道仍执行精确比对。`layoutChecks` 的组件映射、容差以及媒体比较器均不会豁免该检查。若映射一致而树不同，仍要检查原始差异与导出方式。

截图先核对文件完整性、图像数据和已冻结的视口尺寸，再按摘要核对内容。普通钩子输出 PNG，宿主浏览器可提交 PNG 或 JPEG。普通非交错 PNG 可用标准库校验，JPEG、交错 PNG 和像素比较需要 Pillow。PNG 压缩流须完整并与图像尺寸一致。逐像素检查和局部预览需要方向已校正的单帧图像，PNG 每通道最多 8 位，避免降位或隐式旋转掩盖差异。无法解码时先处理采集或环境问题。录屏文件须非空，内容与取帧关系由媒体比较器和独立审计核实。需要验证像素、区域或动画状态时显式配置 `visualChecks`，由适配器保留录屏、取帧位置和原始帧。浏览器采集的中间截图与树需要相应的冻结检查才能作为判定依据。

## 先声明组件及等价关系

```json
{
  "layoutChecks": {
    "tolerancePx": 0,
    "components": [
      {
        "id": "goods",
        "source": [{"id": "list", "role": "list"}],
        "target": [{"id": "catalog", "role": "column"}],
        "attributes": ["scrollOffset"]
      },
      {
        "id": "purchase",
        "source": [{"id": "buy", "role": "button", "itemKey": "book"}],
        "target": [
          {"id": "host", "role": "row", "itemKey": "book"},
          {"id": "caption", "role": "text", "itemKey": "book"}
        ],
        "attributes": ["fontSize"]
      }
    ]
  }
}
```

- 在 `tree` 中导出可见节点的 `id`、`role` 或 `type`、`bounds` 及状态。位置采用 XYWH，左上角为原点，向右、向下为正，右边及下边不含在区域内。各端角色按声明逐个核对，忽略角色名大小写。分组可以一对一、一对多或多对一。首项承担交互及属性核对，附属节点不能另接操作。控件改名要与 `interactionCoverage.idMap` 一致。列表需匹配继承的 `itemKey`，不能依赖出现顺序。
- 每组对比最近的已映射祖先、整体边界、视口内可见范围，以及同一帧各组的相对位置、间距和重叠。位置容差 `tolerancePx` 默认零。即便在容差内，相邻区域从边缘相接变为重叠也算差异。交互宿主另按其可见边界比较操作区域，不能用附属文字或图标的范围补足。
- 禁用、选中、勾选、点击、长按、输入、滚动等按实际导出值核对。按钮等交互角色需导出对应的操作能力，如 `clickable`。可勾选控件需导出 `checked`。附属节点若具有独立交互角色，需拆成单独的组件。目标组件消失或隐藏视为差异。需要断言不可见时另用带可见容器的 [字段断言](field-checks.md)。缺少源端参照、节点歧义、私密或不透明区域均无法完成比较。
- 用 `attributes` 逐项核对宿主的规范化属性。可在采集端导出固定或比例约束、滚动偏移、可见范围、固定区域、字体、图片标识、行数、裁剪与遮挡等属性。要求双端均有实测值，严格比较类型及内容。报告只记录不一致的属性名。
- 默认使用本次传入的树。组件可用 `step` 绑定 `actionChecks` 中某步结束时的树。滚动前后、弹窗出现与消失等状态分别声明。组件和视觉区域可用 `factRef` 指向当前用例 `factRefs` 中的源码事实，结合用例锚点与实现映射回查两端代码。

### 树和区域的坐标声明

新采集的树在根节点属性声明 `"rectFormat":"xywh"`，子节点继承，也可按节点显式覆盖。以 `bounds:[20,40,160,40]` 为例，表示左上角 (20,40)，宽 160、高 40，右边为 180，下边为 80。保留原始树，应用裁剪前的完整边界与裁剪后的可见、命中区域分别参与验收。

| coordinateSpace | unit | 约束 |
|---|---|---|
| `app-content` | `px` 或 `ratio` | 直接使用内容像素，比例值以内容视口为基准 |
| `raw-screen` | `px` 或 `ratio` | 比例值以原屏为基准。附 `rawViewport` 与 XYWH `contentBounds`，先扣减内容原点，旋转后尺寸必须与冻结视口一致 |
| `logical` | `dp`、`vp`、`pt`、`css-px` 或 `logical` | 附实测 `logicalViewport`，按本端内容视口投影 |
| `normalized` | `ratio` | 以单位视口投影到内容像素 |

从其他空间投影时，`rotation` 表示顺时针角度，只允许 0、90、180、270。使用 `boundsUnit` 可单独声明坐标量纲。同一声明不能给出相互冲突的单位。使用原屏树并绑定应用内容截图时，每帧树投影后的原屏尺寸及内容原点、宽高都必须与截图一致。历史树、视觉区域和源端波动区域未标注格式时按原 LTRB 读取，转换时不依据四元组数值猜测。图像裁剪和四边容差计算使用派生边界。差异报告 `diffBounds`、波动区域实测及预览 `region` 输出 XYWH 像素。

## 整屏、区域与动态帧

```json
{
  "visualChecks": {
    "deltaThreshold": 4,
    "maxChangedPixelRatio": 0.01,
    "regions": [
      {"id": "price", "rectFormat": "xywh", "unit": "px", "bounds": [20, 40, 160, 40], "maxChangedPixelRatio": 0},
      {"id": "neighbor", "rectFormat": "xywh", "unit": "px", "bounds": [180, 40, 80, 40]}
    ],
    "frames": [
      {"id": "loading", "step": "submit", "offsetMs": 120},
      {"id": "notice", "step": "submit", "offsetMs": 400}
    ],
    "timeToleranceMs": 15
  }
}
```

比较视口始终检查 `screenshot`，有动作还检查 `after`。每次都对整个比较视口及所有声明区域独立复算，包括邻近组件和中间帧。区域按像素声明，右、下不包含在内，禁止越界或缩放。启用视觉检查时使用 Pillow 校验并解码单帧 PNG 或 JPEG，计算每个像素的 RGBA 最大通道绝对差。超过整数 `deltaThreshold` 的像素占比高于 `maxChangedPixelRatio` 时失败。两项默认零，区域可以分别覆盖整屏阈值。图像损坏时重新采集，缺少解码能力时需要补齐环境再复验。

不需要录屏时可省略 `frames` 和 `timeToleranceMs`。声明动态采样时同时提交原始 `video` 和[逐步动作证据](action-evidence.md)。采集请求的 `visualFrames` 仅列采样计划。两端以本次录屏开始为零点，按动作和偏移递增采样。每步在 `actionEvidence.steps` 提供 `triggerAt`，相邻的 `actionEvidence.frames` 提供 `at`，单位为毫秒。与[业务窗口](path-windows.md)共用时间轴及触发标识。每份回执顶层的 `visualFrames` 按计划逐项填写，单项形状如下。

```json
{
  "id": "loading", "step": "submit", "triggerId": "实际触发标识",
  "runId": "本次运行标识", "verificationId": "本轮验证标识", "at": 340,
  "videoSha256": "原始录屏摘要",
  "image": {"path": "frames/loading.png", "sha256": "帧文件摘要"}
}
```

帧文件路径相对单次采集输出目录或分片控制根目录。核对原件摘要、运行、触发、时间顺序和动作区间。采样时间必须落在触发至动作完成之间，距触发时刻的偏移与计划之差不得超过 `timeToleranceMs`，默认零。编排器复算采集端提交的帧图像，帧与视频内容是否相符还需通过原录屏的媒体比较和独立复核确认。无法取得可验证的帧时应补证。修复后按同一计划重跑完整路径，复查整屏、关键区域、相邻组件及各时点。

## 逐帧核对组件状态

在已有 `layoutChecks.components` 和 `actionChecks` 的用例中，可追加 `layoutChecks.transitions`。以下片段放在 `layoutChecks` 内。

```json
{"transitions":[{"id":"fee-note","source":[{"id":"fee","role":"text"}],"target":[{"id":"amount","role":"label"}],"attributes":["text"]}]}
```

沿用组件选择器与拆合规则，省略 `step`。对起始树和每个动作后的树逐帧核对出现、消失、选中、启用、交互归属、边界、可见区、组间布局及指定属性。相邻两帧均存在时还要按原像素容差核对边界位移。仅在目标端出现或全程未在源端观测到的声明不能通过。若中途提示缺失，终态一致也会记录对应动作差异。继续为每个必要步骤配置原有布局检查，状态跟踪不会替代检查点、原始树、视觉比较及业务断言。

业务文本和数值应明确声明属性或字段断言。分组的属性检查作用于首个节点。时间上未采样到的短暂状态需要增加采集点或使用录屏帧补证。

同一节点同时参与单帧与跨帧检查时，双端宿主、角色、行键及成员集合必须一致。普通组件保留步骤归属，跨帧问题按 phase 区分初始帧 before 和动作后 transition，后者同时记录 step。源端清单按验收视口裁剪。补测必须覆盖原路径、状态和对应帧的源节点。

## 组合组件语义字段

按两端知识和源端实测，在 components 或 transitions 的组件内增加 semanticFields。每个业务字段指定双端组内成员 id 和实际属性。例如源端按钮 buy 的 label 对应目标组内 caption 的 text。

```json
{"semanticFields":{"title":{"source":{"member":"buy","attribute":"label"},"target":{"member":"caption","attribute":"text"}}}}
```

只比较标量。交互和状态标志沿用可见树的布尔及继承语义。保留原有宿主属性、状态、点击归属、角色和布局验收。缺失、跨组引用、字段重名或不可观测时不能通过。补测可以追加字段，已冻结的映射和测量值保持不变。同一组件在单帧和跨帧规则中使用相同业务字段名时，两端的成员与属性绑定须一致。同一对成员属性只能核验一次，给已有宿主属性换名不构成补测进展。

## 跨状态业务身份

在 transitions 组件的 semanticFields 中分别映射源端和目标端的业务主键，例如 sku 与 productId 映射成同一个 product 字段，再设置 `"identityFields":["product"]`。复合主键列出所有字段。跨组件复验按同名字段逐对关联，列表顺序不影响结果。交换一端的字段绑定会改变核验内容。值须为非空字符串或整数，类型参与比较。渲染序号不能替代业务主键。sourceIdentity 仅报告出现、保持、替换、消失及返回等事件，不输出键值。节点在源端被复用时，目标端须在对应动作边界呈现相同对象。

在 layoutChecks 中可添加以下约束，要求初始行与打开详情后的对象相同。两个组件均须声明相同的身份字段名。省略 step 表示初始帧，终点必须晚于起点。

```json
{"identityLinks":[{"from":{"component":"row"},"to":{"component":"detail","step":"open"}}]}
```

源端实测不支持该关联时先复核样本和规则。目标端对象错位时保留 business-identity 或 identity-link 差异。继续独立核验交互结果和业务副作用。

## 截图和录屏统一比较 App Content

先用各端窗口接口测量系统状态栏。若它独占顶部横带，在 `visualChecks` 中冻结例如 `"statusBarPx":{"source":96,"target":72}`。分片路径必须冻结内容视口。两端 `viewport` 均填可比的应用内容像素宽高，DOM、点击区域、组件和视觉区域坐标都以应用内容左上角为原点。适配器负责坐标转换，不缩放画面。无系统状态栏、已按应用窗口截取或应用绘制延伸到栏下时使用 0，不可把应用标题栏、安全区留白、标签、弹窗或底部导航一起裁去。无法确认的混合覆盖场景应重新取证。未配置时沿用完整画面检查。已有全画面义务的样本不得在补测时改成裁剪模式。

采集请求含 `captureSpace=app-content`。实际回执顶层返回下面的 `captureSpace`，示例内容视口为 1080 × 2304，替换摘要占位符。每端独立实测，整段录屏需保持同一窗口几何。旋转、状态栏动态显隐等变化需分段重新采集。

```json
{
  "captureSpace": {
    "source": "runtime-window",
    "stable": true,
    "mode": "app-content",
    "coordinateSpace": "raw-screen",
    "rectFormat": "xywh",
    "unit": "px",
    "preCropped": false,
    "statusBarPx": 96,
    "rawViewport": [1080, 2400],
    "artifactViewport": [1080, 2400],
    "contentBounds": [0, 96, 1080, 2304],
    "contentViewport": [1080, 2304],
    "captures": {"screenshot": "<原始截图摘要>", "after": "<操作后截图摘要>", "video": "<原始录屏摘要>", "loading": "<采样帧摘要>"}
  }
}
```

`captures` 精确列出本路径采集的静态画面、录屏及每个取帧 ID 对应的原件 SHA-256。录屏必须冻结取帧计划，帧 ID 不得使用 `video`。控制器校验原件尺寸、摘要、稳定性和边界，随后对首图、操作后画面及每个采样帧剔除系统横带，按原阈值复算整个应用内容及各区域。缺证或边界冲突阻塞。保留原文件、显式预期和独立解码校验。未使用媒体比较器的精确截图通道仍要求内容像素完全相同。

单次 `compare` 请求按用例提供 `captureSpaces[id]`。每条媒体决定的 `captureSpaces` 必须带上对应的 `source` 和 `target`，每端携带以上几何字段，不含 `source`、`stable` 与 `captures`。控制器读取全屏原件，在内存中裁剪，原件保持 `preCropped=false`。分片比较器从两端回执读取同样的边界。媒体决定与其证据中的区域声明必须一致。比较器应按这些范围核对录屏全程和截图，保留原件与解码取帧关系。控制器复算冻结帧，不推断未采样时段。独审复查窗口证据和录像。跨轮次仍与最初的源端参照比较。

从完整设备截图派生应用内容区证据时，必须由同一转换步骤原子同步四类产物：裁剪后的图像、按 `contentBounds` 的 x、y 扣减原点并按宽高重新投影的结构树坐标与视口、绑定裁剪图新 SHA-256 的采集回执以及更新后的清单尺寸与统计字段。禁止只裁剪截图而沿用旧坐标系或旧文件摘要，避免下游门禁将元数据脱节误判为画面空白或尺寸不符。

交互录屏须防范设备侧变帧率（VFR）静止降帧导致的时序漂移。双端应按冻结的绝对时间偏移脚本编排手势与输入，在每个动作前后保留固定稳定窗口，避免按异步命令返回速度推进导致两端时长、场景切换峰位与事件锚点错拍；若设备录屏在静止段降帧明显，应在回执中如实披露编码帧率特征，不将编码器省帧误判为交互无响应。

## 验收指标与阈值

原生 Path 检查点按毫秒计算。原生记录未显式声明时沿用执行开始计时。一次执行内，记录、步骤与相邻帧的单位和时钟原点必须一致。冲突记录不能用于达标判定或继承为源端基准。按原始时间戳计算两端时长差，若写入报告后的精度会反转阈值判定则阻止验收。跨技能交付须显式提供毫秒时钟，原始凭证和回读范围见[指标计划](metric-plan.md)。

按人工验收要求和项目知识选定目标，冻结到用例或分片路径的 `acceptanceGoals`。规划生成分片时沿用原用例。每条目标绑定一处实测值，收集器只接收采样要求。以下片段假设已配置视觉区域、录屏帧、布局组件和动作检查，数值仅作示例。

```json
{
  "acceptanceGoals": [
    {"id":"cover","dimension":"UI","metric":"changedPixelRatio","frame":"screenshot","region":"hero","threshold":0.01,"minImprovement":0.002},
    {"id":"loading","dimension":"UI","metric":"maxDelta","frame":"loading-frame","threshold":8},
    {"id":"position","dimension":"DOM","metric":"maxPositionDelta","component":"purchase","threshold":2},
    {"id":"size","dimension":"DOM","metric":"maxSizeDelta","component":"purchase","threshold":1},
    {"id":"response","dimension":"Path","metric":"checkpointDeltaMs","step":"submit","threshold":80}
  ]
}
```

- 指标 ID 在路径内唯一。相同指标和选择范围只声明一次。所有目标必需，误差目标默认 `<=`，可收紧为 `<`。像素一致率 `pixelAgreementRatio` 默认 `>=`，可收紧为 `>`。严格边界相等仍失败。阈值和可选的最小有效改善量须为非负有限数。缺证、未绑定、未知指标、错误单位或可选门禁均不能通过。原有检查继续独立生效。跨轮次核对源端时，所选区域的内容像素、指定的布局位置或尺寸、检查点时长分别保持原基准。目标容差不能用于移动源端基准。
- UI 指定 `screenshot`、有动作时的 `after` 或录屏取帧 ID。可选 `region` 绑定已声明区域。按同一应用内容空间计算。像素差异率用原区域通道差阈值，单位为 `ratio`，范围 0 至 1。一致率为未超过同一通道差阈值的像素数除以总像素数。比例目标的 `ratioSamples` 逐次保留分子与分母，按精确分数判定。计算最小进展量、退化与修复效果时也使用原始计数，避免显示精度改变收敛结论。最大通道差取原始 RGBA 差的最大值，单位为 `channel`，范围 0 至 255。
- DOM 按组件 ID 和原有可选 `step` 配对。位置取左上角两轴最大绝对偏差，尺寸取宽、高最大绝对偏差，单位为 `px`。诊断中的 dx、dy、dw、dh 均按目标减源端计算。目标组件缺失时保留失败，不能用零代替缺测。
- Path 使用原 `actionChecks` 步骤。探针需支持 `eventTiming`，按 `timedCheckpoints` 在每端同一时钟上采集相邻动作帧 at 和步骤 triggerAt。计算触发至后帧的时长，再取双端时长差的绝对值，单位为 `ms`。这项测量不推断首个可见响应时间。源端基准时长须可复现，波动时先核查采样条件。业务结果仍按原断言逐项核实。

详见[目标代码修复与趋势复核](assessment.md)。

## 工程策略与指标注入

在项目配置顶层添加 `metricPolicy`，先展开覆盖全部用例的规则，再应用指定 `caseIds` 的规则，最后读取用例自己的 `acceptanceGoals`。同一层的单条规则内 ID 必须唯一。跨规则沿用同一 ID 时保留完整定义，只能保持或收紧原判定范围。范围按规划前的用例 ID 选择，分片继承展开后的目标。没有对应组件或检查点的任务不能套用该规则。

以下为可选的本地指标定义文件 layout-metrics.json。示例在同一组件、同一状态内汇总位置和尺寸的最大偏差。

```json
{
  "boxDeviation": {
    "unit": "px",
    "weights": {"maxPositionDelta": 1, "maxSizeDelta": 1}
  }
}
```

在项目知识目录放好文件，以原始字节的 SHA-256 替换下例占位符。文件路径相对项目配置目录，必须在目录内，不能是符号链接。

```json
{
  "policy": {"sourceSamples": 3},
  "metricPolicy": {
    "providers": [{"path": "knowledge/layout-metrics.json", "sha256": "<文件的 SHA-256>"}],
    "rules": [{
      "caseIds": ["checkout"],
      "goals": [{
        "id": "button-box",
        "dimension": "DOM",
        "metric": "boxDeviation",
        "component": "purchase",
        "threshold": 2,
        "repair": {"hypothesis": "核对父容器左右内边距", "reduction": 1}
      }]
    }]
  }
}
```

控制器对同一实测样本中同维度、同方向、同单位的指标做正权重求和。输入必须齐全，输出保留原单位。ratio 和 channel 的原始权重总和不得超过 1。不同量纲需显式归一化。例如 `{"unit":"score","weights":{"changedPixelRatio":1,"maxDelta":1},"normalization":{"changedPixelRatio":0.01,"maxDelta":8}}` 将两项误差各除以正参考值后取加权平均，结果可超过 1。禁止混合维度、混合方向或覆盖内置名称及其别名（包括 `text` 和 `keyPathPass`）。按权重和归一化基数检查收益型目标的可达范围。例如唯一输入为像素一致率、权重为 0.5 时，未归一化的最大输出为 0.5，允许 `>= 0.5`，拒绝 `> 0.5`。加载时检查整份指标文件，包括当前未引用的定义。派生值溢出、正值下溢为零，或舍入会改变阈值判定时停止评估，须先核对单位与权重。定义和文件摘要随目标冻结。无需执行知识文件中的代码，采集端不能回填得分。既有验收条件、原始证据及独立审计继续生效。

接续运行可以新增目标，或对完全相同的目标收紧 threshold 或改为严格比较。不得更换量纲、权重、选择范围、最小进展量或原修复片段绑定。新增目标覆盖旧原件时须先通过[源端基准核对](planning.md)。阈值变化重建整组候选，单项按新界限重算历史超限量，不算补测进展，不能刷新重试预算。已运行的原分片、已失败路径的重放仍遵守冻结计划和审批约束。

### 从源端展开工程指标

单次运行和规划分片可在 rules 前展开 coverage。手工分片在路径上直接写 acceptanceGoals。示例要求工程内每个界面用例均已配置视觉与布局检查，操作用例均有对应的 actionChecks。

```json
{
  "metricPolicy": {
    "coverage": [
      {"id": "paint", "metric": "changedPixelRatio", "threshold": 0.01, "select": {"dimension": "UI", "scope": "all"}},
      {"id": "controls", "metric": "maxPositionDelta", "threshold": 2, "select": {"interactive": true}},
      {"id": "response", "metric": "checkpointDeltaMs", "threshold": 80}
    ]
  },
  "policy": {"sourceSamples": 2, "targetSamples": 2, "finalSamples": 3}
}
```

可用 select.caseIds 限定源用例。接续规划可扩大范围，原本覆盖全工程的规则仍须覆盖新增用例。维度由内置指标或已核验的派生指标确定。全局规则也检查未设置 ui 但声明了相应通道的用例。截图和录屏通道需要视觉检查，录屏还需指定采样帧。树通道和交互覆盖需要匹配的布局组件。UI 展开初始截图、有动作时的结束截图和已声明的录屏帧。局部区域可另外指定。DOM 展开所有组件及所绑定步骤，并对每个 transitions 组件生成时间轴指标。interactive 额外核对源端动作前、每个动作后及最终树的可见交互节点。缺失映射、节点标识与业务键组合不唯一或树不透明时先补充源端采集和组件映射。Path 逐动作展开计时检查。规则无匹配、显式范围为空或缺少必要检查时停止。规则 ID 与选择位置生成稳定目标 ID，重复绑定同一指标与位置会被拒绝。可从评估行的 coverage.rule 追溯规则。未声明的业务路径仍需通过源端行为盘点发现。

### 跨状态控件对账

对只在中间步骤出现的确认控件，可在 layoutChecks.transitions 中声明双端选择器。工程 DOM 覆盖会自动展开，也可在未使用该规则时手工绑定单项目标。例如下列目标要求该控件在每个源端可见状态下的位置偏差都不超过一个像素。

```json
{"id":"confirm-position","dimension":"DOM","component":"confirm","phase":"timeline","metric":"maxPositionDelta","threshold":1}
```

时间轴指标不再指定 step。测量基准保留源端选择器、事实引用和各可见检查点的几何及状态。最后一步与最终树完全相同时，可共用这两处的组件映射。较早的相同树仍需独立覆盖。先逐状态计算实际偏差或派生指标，再选最差状态。目标缺失时保留可见性失败和缺测结论，目标多出的控件仍由原有结构检查判定。动作时间轴需包含动作前的树及每步结束的树，未采集的瞬间需要新增检查点或录屏采样。

出现 sourceMetricGaps 时，按 caseId、phase、step、treePath 回查源端原件。REVIEW_MAPPING 要求补齐组件或消除重复定位，COLLECT_SOURCE 要求先恢复不透明子树的采集能力。补测沿用冻结义务和审批流程，重新采集并对账。禁止根据目标端现有实现推导源端预期。

### 给可见状态追加阈值

在时间轴目标之外，可对同一 transitions 组件的初始状态或指定动作后的状态加严验收。下例要求初始位置和打开提示框后的尺寸都与源端一致。

```json
[
  {"id":"initial-position","dimension":"DOM","component":"confirm","phase":"before","metric":"maxPositionDelta","threshold":0},
  {"id":"opened-size","dimension":"DOM","component":"confirm","phase":"transition","step":"open","metric":"maxSizeDelta","threshold":0}
]
```

before 不指定 step，transition 必须指定已冻结的 actionChecks 步骤。若源端只在打开后才出现该组件，应只声明第二项。源端在指定位置不可见时停止并核对映射，不能拿其他状态或目标端画面补齐。保留原有时间轴目标以及可见性、层级、动作和业务身份检查。每个目标都必须独立通过。

stateSamples 按 before 和 step 辨识源端可见的检查点，逐次记录偏差。每次运行先取各状态最大值，再取同构建各次运行的最大值。相同峰值也要核对每个检查点对应的原始采样顺序。

### 从差异定位状态

时间轴仍按最差读数验收。每个超限或目标缺失的源端可见状态分别生成差异。按 checkpoint 对照源端原件，查看 stateValue、stateExcess 和 geometry 的方向，缺测时不推算偏差。比较截图和录屏仍遵循应用内容区域规则。

同一动作窗口内的录屏帧可能处在动画中途。inspect.relatedGoals 记录同一检查点的关联指标，windowGoals 记录同一动作窗口内其他检查点的线索。evidenceFrames 给出帧和相对触发时间，FRAME 指当前帧，ACTION_WINDOW 仅表明窗口相关。回查对应动作、录屏帧、前后 DOM 和源端组件事实后再确认原因。缺少对应瞬间的证据时，应补充检查点。

真实设备的安装摘要、动作回执、局部渲染波动、业务集合与修复决策见[真实工程复验](live-verification.md)。
