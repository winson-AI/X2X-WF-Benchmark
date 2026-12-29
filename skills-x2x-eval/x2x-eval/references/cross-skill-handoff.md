# 跨技能交付机器契约（`x2x.handoff/v1`）

用于连接上游迁移技能（如 `x2x-migration`）与独立评估技能（`x2x-eval`），将迁移阶段采集的双端状态产物、坐标空间、状态分桶与交互录屏时间线以机器可验证的 JSON 清单交给 `x2x-eval` 消费，避免手工拼装配置、坐标系二次裁剪、远端动态态污染确定性像素均值或录屏动作窗口错拍。

执行器：`scripts/handoff_contract.py`（校验并可选生成 `eval-config.json`）。

## 迁移必需评估

`scripts/workflow_adapter.py --describe` 声明 `x2x.workflow-evaluation`。从标准输入读取一份 JSON 请求，标准输出返回协议、请求摘要及结果。基础入口只使用 Python 标准库，无需安装迁移包。

1. `plan` 按 `cases` 中的源端标识、规格摘要、取证方式、适用维度、精确通道和目标冻结义务。
2. `evaluate` 接收本轮 `context`、范围内的 `cases` 与逐路径 `pairs`。逐项对账已验证的双端观测摘要、命令退出码、原生失败通道及指标读数。输出 `rows` 的差异、指标判定、修复通道和路由。调用方必须核对计划、样本数、构建、回执与审计后才能交付。
3. 需要对原始媒体做附加测量时，继续使用下面的交付清单与独立测量入口。基础回执不证明已运行全量 HTML 报告或未声明的指标。

### 必评结果的证据边界

- 每个 `paired` 路径至少提供精确通道、指标读数或经过独立核验的检查项。没有观测的空配对不得通过。`assertion` 路径必须提供执行退出码。
- 原生检查的逐项状态存入 `verifiedChecks`。共享命令传入原始进程退出码，按路径区分失败通道和通过项。未核验的重复样本不能补写回执。
- 内置目标按指标目录验证维度、单位、方向、可达阈值与读数范围。仅计数比例可使用分子分母。扩展目标保留源端规划时校验过的提供方摘要。

## 清单结构

示例仅第一项引用实物，另两项演示分桶和时间线声明。仅有状态声明不能证明已执行或已达标。

```json
{
  "protocol": "x2x.handoff/v1",
  "runId": "migration-round-01",
  "producer": "x2x-migration",
  "ends": {
    "source": {"root": "ends/source", "label": "Android"},
    "target": {"root": "ends/target", "label": "HarmonyOS"}
  },
  "states": [
    {
      "state": "home-default",
      "fixtureId": "home-default",
      "unit": "page",
      "kind": "page",
      "stateBucket": "deterministic",
      "captureSpace": {
        "source": {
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
        },
        "target": {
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
      },
      "artifacts": {
        "source": {"screenshot": "home-default.png", "dom": "home-default.dom.json", "captureReceipt": "home-default.capture.json"},
        "target": {"screenshot": "home-default.png", "dom": "home-default.dom.json", "captureReceipt": "home-default.capture.json"}
      },
      "evidence": {
        "source": {"fixtureBound": true},
        "target": {"fixtureBound": true}
      }
    },
    {
      "state": "live-banner",
      "fixtureId": "live-banner",
      "unit": "component",
      "kind": "static",
      "stateBucket": "remote-controlled",
      "bucketReason": "服务端下发实时活动位，未接入本地冻结回放"
    },
    {
      "state": "settings-toggle-flow",
      "fixtureId": "settings-toggle-flow",
      "unit": "page",
      "kind": "page",
      "stateBucket": "deterministic",
      "behaviorClass": "transient",
      "actionTimeline": {
        "mode": "fixed-offset",
        "clockOrigin": "video-start",
        "timeUnit": "ms",
        "durationBasis": "declared",
        "seconds": 6,
        "videoBackend": "screenrecord",
        "vfrObservedFps": 4.2,
        "steps": [
          {"index": 0, "action": "tap", "atMs": 1500, "startMs": 1505, "endMs": 1620, "args": [540, 820]},
          {"index": 1, "action": "tap", "atMs": 3500, "startMs": 3510, "endMs": 3630, "args": [540, 820]}
        ]
      }
    }
  ]
}
```

## 三块核心机器约定

| 模块 | 必填与约束 | `x2x-eval` 消费行为 |
|---|---|---|
| `captureSpace` | 按端提供 `mode`、`preCropped`、`rawViewport`、`contentBounds` | 双端模式不一致阻断。原屏按各端实测边界派生内容区，已裁剪产物不再裁剪 |
| `stateBucket` | `deterministic`、`remote-controlled` 或 `dynamic-external`，后两项须有 `bucketReason` | 未绑定确定性夹具的远端受控态留在分母并披露，不能混入确定性像素均值 |
| `actionTimeline` | `seconds` 为 1–180 的整数，动作及窗口以毫秒为单位，可记录 `videoBackend` 和实测 `vfrObservedFps` | 保留步骤和来源时钟，核对顺序、时长及覆盖。推荐 `fixed-offset`，末步后不足 1500 ms 告警 |

### 空间与量纲

`rawViewport` 为原屏像素宽高。矩形 `contentBounds` 使用原屏左上角为原点的 `[x,y,width,height]`，右边和下边不含在内。两边界由起点加宽高得到。系统状态栏实际高度 `statusBarPx` 不得大于内容起点 y，不能拿它代替内容偏移量。无系统栏使用 0。保留应用自己的导航、标题和留白。设备发生旋转或栏位变化时分段采集。

- `mode=full-screen` 覆盖整屏。`mode=app-content` 表示评估范围。原件使用 `preCropped=false`、`coordinateSpace=raw-screen`，此时 `artifactViewport` 等于原屏。派生截图使用 `preCropped=true`、`coordinateSpace=app-content`，此时 `artifactViewport` 等于 `contentViewport`。后者始终取内容宽高。文件尺寸必须与声明一致。以制品编码方向为准，旋转在适配器投影时完成。
- 交付 DOM 使用适配后的扁平树，含 `version: 1`、`stateId`、`viewport` 和 `nodes`。节点 `bounds` 是相对所在视口的 XYWH，声明 `unit=ratio` 和 `rectFormat=xywh`。原屏和内容视口分别标明 `raw-screen` 与 `app-content`。原屏截图可搭配已投影的内容树，不能对它再次减偏移。保留原始业务树作溯源。后态标识为 `<state>#after`。
- 保留时间线中的 `stepId`、业务目标、接收者和摘要。执行时钟 `execution-start` 和相对时钟 `relative` 不自动转换为录屏时钟。`durationBasis=estimated` 仅表示计划时长，须用录屏核验实际覆盖。声明时长使用 `declared`。仅具备双端几何、录屏时钟 `video-start`、固定偏移和完整 `tap/swipe/text` 参数时生成 `interactions`。执行前、相邻动作间及片尾各预留至少 300 ms。计划动作不能替代实测视频回执。步骤满足 `atMs ≤ startMs < endMs`，窗口不可重叠。声明 `stepId` 时回执必须逐项匹配，实测起止时间由各端独立记录。

### 文件与可信边界

`artifacts` 按端列出相对各自根目录的文件。每端至少一张 `screenshot`，可附 `after`、`dom`、`afterDom`、`video`、`captureReceipt`。声明 `digests` 时两端通道须齐全，值为各文件 SHA-256。命令默认相对清单目录解析端根目录。校验实际 PNG、树和录屏的尺寸、状态、时钟，以及已声明的摘要和回执身份。视频需可用的 ffprobe。

迁移控制器的对象型 `viewport` 及标有 `source=runtime-window` 的数组视口对应冻结内容宽高，普通采集文件的视口对应实际制品宽高，制品尺寸用 `artifactViewport` 验证。同步生成的回执若声明 `rawArtifacts`，再交付时须同时保留 `.raw/<state>/` 及绑定的交互帧。导入会复核原件和派生关系，历史测量空间记录在 `rawCaptureSpace`。

导入时先校验，再复制到隔离目录，按[多通道同步规则](capture-hook.md)处理原屏文件。原录屏字节保留，以 `videoCaptureSpace` 标识逐帧裁剪范围。目标目录非空时另建 `.assessment-*/ends`，后续使用生成配置的 `run.outputRoot`。可比性与评分均复核 `comparabilityGate.handoffSnapshot`，采集文件被替换、移除或新增未绑定评分通道时需重新导入。清单与快照由可信调用方保管，文件摘要用于发现变更。评估结论仍按原有夹具、身份、可比性和阈值规则判定。

### 双端执行身份

顶层 `runId` 标识本次交付批次。双端分别执行时，在对应状态声明 `executionBindings`，保留各端原始身份。每端须有独立的 `captureReceipt` 文件，其中的状态、端和运行标识必须匹配。以下为一个状态的字段示例。

```json
{
  "executionBindings": {
    "source": {"runId": "source-run", "caseId": "open", "verificationId": "baseline"},
    "target": {"runId": "target-run", "caseId": "open", "verificationId": "preview"}
  }
}
```

两端必须同时声明，各端必填 `runId`，可附 `caseId`、`verificationId`、`inputSha256` 和 `buildSha256`。摘要使用 64 位小写十六进制。两端均声明的用例与输入必须相同。验证标识和构建摘要按各端核对。一个运行可覆盖同端多个状态，禁止跨端复用。声明的身份须与回执及其中的步骤、动作命令、帧、录屏事件一致。保留原始回执供追溯，不要把批次号写入原生运行字段。省略绑定时仍按顶层 `runId` 核对已有的运行声明。

对带执行绑定的检查点，逐步核对 `command.action`。计划用 `receiverByEnd` 指定接收组件时，相应端的命令必须带有匹配的 `receiver`。仅有执行标志或相同动作名称不能证明命令已经在指定组件上执行。缺失或替换的命令不产生可用耗时。复验时保留源端命令、检查点树摘要和实测视频窗口，分开判断不同动作及测量条件是否可比。

### 复核与后态诊断

- 双端可产生内容完全一致的截图，须独立留存文件。禁止两端共用同一物理文件，以各自根目录下的规范相对路径交付。回执中的端、状态、夹具、运行标识、通道及文件摘要须与本次交付相符。无法唯一解释的重复 JSON 字段与非有限数值会阻断导入。
- 快照绑定运行标识、状态矩阵、分桶、动作及门禁证据。复评允许设置独立评分参数。重新采集、更换录屏、改变分桶或迁移范围后，重新生成快照。不能用外部清单覆盖其采集记录。
- 可通过 `expectedAfterSha256` 指定交互后业务输入的期望摘要。两端经 `evidence.<end>.afterInputSha256` 提供实测值。缺失或不一致时该后态记 `AFTER_IDENTITY_MISMATCH`，与 PNG 文件完整性分开判定。
- 提供 `afterDom` 时同步交付 `after` 图。独立门禁中的后态树诊断写入 `dom-metrics.json` 的 `afterStates`，不可比态保留原因。明确列入原状态矩阵的后态仍在 `perState`，避免重复计入汇总。原状态无可比树时命令返回非零状态。

## 校验与桥接命令

```bash
# 1. 仅校验跨技能交付清单（逐项核对声明的实物与摘要）
python3 scripts/handoff_contract.py --handoff handoff.json --base-dir "$WORK"

# 2. 校验并生成可直接喂给 comparability_gate.py / ui_scores.py 的 eval-config.json
python3 scripts/handoff_contract.py \
  --handoff handoff.json \
  --base-dir "$WORK" \
  --emit-eval-config "$WORK/eval-config.json" \
  --output-root "$WORK/assessment/ends"
```

## 交付后对账

如清单携带 `metricPlan`，按[源端指标计划](metric-plan.md)核对 `metricPlanSha256`、原件摘要、选择器与实际测量配置，再运行 `metric_reconcile.py`。禁止手工改写生成配置的阈值或采集设置。单项失败、告警和缺证同时保留。结果仅供独立诊断，不能替代功能验收。

## 页面核验与检查点组件

交付状态可包含 `pageChecks`，按 `screenshot` 或 `after` 分别声明 `anchors` 与可选 `exclude`。仅双端具备执行绑定的页面可启用。核对同一状态的截图和 DOM 摘要、可见边缘、结构和至少两条源端文字锚点。两端验证成功的低色彩页面披露为 `LOW_INFO_VERIFIED`。空白、骨架屏、错误状态、缺少一端或更换文件仍不能通过。独立评估缺省规则保持不变。

步骤组件只接收该检查点公开节点的标识与归一化 XYWH，不传递检查点整棵树。检查 `componentLayout` 的步骤、原树摘要、内容视口和单位，与前后帧引用、命令、真实触发和执行身份一致。详见[动作后与步骤选择](metric-plan.md#动作后与步骤选择)。

端与状态分别使用 `side` 或 `end`、`state` 或 `stateId`。同一回执若同时提供两个名称，值必须一致。声明动作后页面锚点时，最终动作的效果、耗时和组件也必须通过该页面的身份门禁。早期步骤仍按各自的执行回执核验。

## 验证可变帧率视频的显示帧

当动作检查点和录屏窗口都显式使用 video-start 与毫秒时，迁移端可将原生定时采样投影为 `captureReceipt.evidence.presentations`。每条记录包含 id、stepId、atMs、videoSha256、rgbaSha256。触发时间要与对应视频窗口开始时间一致，采样位于该步骤的触发与后置检查点之间。只传递真实解码的采样，不用计划时刻推断触发。

评估端从录屏读取按显示顺序排列的时间戳。对采样时刻 t 选择满足 PTS[i] ≤ t < PTS[i+1] 的帧，末帧以录屏结束为右边界。重解码原始视频，按该端内容区裁剪，核对逐行 RGBA 字节的 SHA-256。时钟倒序、时间越界、触发错位、录屏或内容摘要不符均拒绝。独立时钟的检查点只用于同一时钟内的耗时对齐，不能推断视频采样时刻。

即使未抽取单帧，只要动作与录屏都明确使用视频时钟，仍应检查触发对应的动作、顺序、时钟单位和前后采集区间。只有独立时钟的记录按各自时钟核验，不隐式对齐。视频帧的显示区间左闭右开，恰好在切换时刻选择新帧。

## 动态内容与局部效果回执

源端案例在 signals 中冻结动态通道、规则摘要、动作步骤及效果预期。每份配对证据分别给出 source 和 target 的 facts 与 effects。业务值使用规范 JSON 摘要，局部效果按前值、后值顺序提交两个摘要。各端的对象定位、原始截图、动作窗口和采样归属由生产端先核验。

评估入口逐项检查分母和源端预期。local 中的 initial 表示前置状态不一致，outcome 表示后置效果不一致，business 表示业务值不匹配。差异以 local: 或 dynamic: 前缀进入 repairChannels。源端冲突、缺项或错误摘要不能形成正式通过回执。评估器只返回差异，实际源码修改由迁移控制器和已授权的适配器负责。

每个效果规则的 binding 绑定输入、操作、规则选择器及适用的区域和步骤。动态业务值在 facts 中按名称逐项匹配。声明媒体通道时，两端 media 都必须携带相应的原件摘要，精确通道还需与通道观测摘要一致。使用原生容差或语义比较时必须保留对应的核验结果。原件摘要不同不能单独证明视觉不等价。

评估回执的 effects 按每个选择器列出动作步骤、预期变化、实测变化及最终状态。initial 和 outcome 区分初始值与操作结果不一致。unchanged 也是需要实测的约束。业务对象或字段的变化与视频 stepEffect 独立计量，不能把未测视频效果记为通过。每次提交都需要独立冻结请求，后续样本不可改写先前回执。

## 响应时间与采集窗口

signals.timing 冻结逐步 metric、mode 和 limitMs。两端各自提交同一次执行的整数毫秒事件。按端内单调时钟分别计算 businessResponseMs、firstEffectMs 或 settleDurationMs，再按 absolute 或 extra 计算双端差异。缺少指定事件或时间倒序时拒绝出具通过回执。响应中的 timing 同时保留方向性差值和阈值结果。采集和树读取耗时单列，不能抵消业务差异。

captureTiming 用于说明每端实际采集窗口、帧间间隔和图树观测时差。它不是应用响应时间。未采集应用侧事件时不提供业务性能结论。计时失败进入 timing:步骤名 通道，沿用源端基准、分片及多样本复验。

同端不同步骤不得复用触发标识。采集与业务时间可重叠，不能早于本操作的分发时间。captureComparison 独立保留双端帧数、窗口差 windowDeltaMs、累计观测时差之差 skewSumDeltaMs 和业务测量标志 businessMeasured。前两项以毫秒表示目标减源端的差异，仅用于诊断，不替代业务响应指标或原有验收项。

## 内部业务事件链

当 signals.probe 有声明时，独立评估端按逻辑步骤复核两端 probe 里的执行身份、源码位置摘要、事件父子关系、单调时间、原始与插桩构建、观测结果及校准开销。不得重复使用事件 ID、跳过中间状态或将未校准的跟踪当作业务响应证据。结果中的 verifiedSteps 只覆盖相应业务操作，不改变视频、画面、检查点和独立审计门槛。

### 应用内业务采样

可在 probe 计划中声明 sampling，mode 为 cold、warm 或 steady，warmup 为 0 至 16，count 为 2 至 128。业务时延按相同输入和阶段逐对判定。首个正式样本承载原始 trace 与 timing，其余数据放在 trace.samples，顺序为预热、后续正式样本，每项包含 trace 和 timing。每次执行须单独标明 mode、runId 和 verificationId。拒绝重复运行、样本缺失、构建漂移和对照不一致。先校验每条证据链，再排除预热。pairedDeltaMs 最大值作为 value，primaryDeltaMs 保留首个差值。statistics 给出中位数、最大值、MAD 和样本足够时的 P95。配对阈值、检查点与其他强制维度独立生效。

采集助手将从 0 开始的 ordinal 写入额外样本，主样本位于 warmup 对应的序号。带序号的回执须完整且顺序一致。历史无序号回执按原列表顺序核验。worstPair 使用正式样本的从 1 开始的编号，source、target 和 signedDeltaMs 取同一对。absolute 超限若包含源端耗时更高的样本，返回 SOURCE 并保留差异，先核对源端和测量环境。不得自动转入目标源码修复。
