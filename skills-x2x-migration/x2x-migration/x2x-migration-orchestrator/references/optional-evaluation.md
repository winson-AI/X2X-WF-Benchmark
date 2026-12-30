# 必需评估与迁移复验

在单次运行和分片初始化时，控制器查找 x2x-eval，核验技能身份及共享计量规则，调用 `scripts/workflow_adapter.py` 冻结源端用例与指标。可用 `routing.skillPaths.x2x-eval` 明确位置。依赖缺失、身份冲突、协议不兼容或已冻结文件变化均阻断正式迁移。源端探索和独立评估可以单独执行。旧档案缺少必评计划时须重新规划和取证。

- **业务逻辑**按冻结输入对账实际通道的类型和值摘要。布尔值、整数、浮点数不可互换。纯断言分片核对绑定的命令、日志和退出码，只证明所执行的断言，不推断未观测的业务输出。
- **界面和交互**保留原生媒体、结构、动作、采样及构建校验。原生比较器处理约定的裁剪和容差。独立评估器复核精确通道及已声明的指标读数，像素比例按分子分母核验。无界面路径无需补造截图。
- **修复**按返回的路径与失败通道定位本地证据。实现差异进入诊断和目标源码修复，再构建、预览并回放。源端不稳、证据不足或环境阻塞先处理对应原因。原生失败、必评失败、附加硬目标失败、独立审计未闭合都不能交付。

单次查看 `workflow-plan.json`、每轮和每次追加采样的 `workflow-feedback.json`、`result.json` 的 `requiredEvaluation`。分片查看状态中的 `workflowPlan`、`workflowFeedback` 与工作包中的 `requiredEvaluation`。终验必须使用本轮样本，交付复核离线重算回执。中断或提前失败时只保留已核验证据，不能把未运行的样本算作通过。

### 分片归因与复验

同一命令覆盖多条路径时，先检查进程原始退出码，再按每条路径的实际结果对账。某条路径的断言失败可能改变命令的汇总退出码，其他路径仍保留自己的判定。整体验收仍须所有路径通过。工作包的 `requiredEvaluation.pending` 只列入当前范围内待处理的路径。

多次采样途中遇到失败，`receipts` 只记录已完成原生核验的样本，`context.count` 保留计划总数。优先对照失败样本的 `verifiedChecks` 和 `repairChannels` 修复。再次验证必须取得完整的新样本序列。

必评进程中断时，单次运行保留已核实的原生差异并阻断交付。排除环境问题后重新执行。交付复核从冻结用例及验收策略还原范围和样本数，并将回执与源端观测、目标文件清单及逐项结果对账。显式指定的评估技能路径不得为空。

## 附加测量

`policy.evaluation` 只控制下列附加项。自定义命令不能替换必需入口。

| 模式 | 适用情形 | 约束 |
|---|---|---|
| 省略或 `disabled` | 仅执行必评 | 继续核验源端范围和已声明的原生验收目标 |
| `advisory` | 先了解差异或评估环境不完整 | 无 goals 时选择具备截图通道的路径，列出排除原因。缺依赖、超时、缺证或差异只记入评估报告 |
| `optimize` | 按已批准的补充目标迭代 | 必须配置显式 goals 并具备双端原生构建与执行绑定。仅这些目标追加约束。自动展开项保留诊断，不能覆盖原生失败、审计退回或未测范围 |

## 配置与预检

下例假定源端用例 `checkout` 已声明截图、组件树和动作检查点 `confirm`。区域采用去除状态栏后的内容区 XYWH 像素。组件标识对应两端初始树中的唯一节点。

```json
{
  "routing": {"skillPaths": {"x2x-eval": "/opt/skills/x2x-eval"}},
  "policy": {
    "evaluation": {
      "mode": "optimize",
      "skill": "x2x-eval",
      "timeoutSeconds": 180,
      "goals": [
        {"caseId": "checkout", "metric": "changedPixelRatio", "region": [8, 16, 96, 32], "threshold": 0.01, "minImprovement": 0.001},
        {"caseId": "checkout", "metric": "maxPositionDelta", "component": "total", "targetComponent": "amount", "threshold": 2},
        {"caseId": "checkout", "metric": "checkpointDeltaMs", "stepId": "confirm", "threshold": 80}
      ]
    }
  }
}
```

`skill` 默认使用 x2x-eval，按[技能路径](skill-routing.md)查找入口。独立解释器或其他兼容评估器可以用 `"command": ["{python}", "{base}/approved-adapter.py"]` 代替 skill。只配置已审核的本地命令，参数逐项传递，工作目录独立。自定义适配器需自行固定其依赖。预检不安装依赖，也不启动应用。

```sh
python3 -B "$ENTRY/scripts/x2x.py" preflight "$PROFILE"
python3 -B "$ENTRY/scripts/x2x.py" preflight "$PROFILE" --plan "$PLAN"
```

第一条检查单次用例，第二条检查分片路径。先看 `requiredEvaluation`，再看附加测量的 `evaluation`。控制器向入口传入 `--describe`，核对交付协议、诊断标记、可用指标和采集通道。保留实现摘要、缺失依赖与每条源端路径的计划。优化模式缺少显式目标所需的原生通道、构建归属或评估能力时，在迁码前停止。用 `thresholds` 收紧联合规则，指标单位、方向、严格边界和区域选择见[指标计划](metric-plan.md)。同一选择器不能重复配置。页面规则与状态选择见[三维覆盖与可见页面](#三维覆盖与可见页面)。分片可以按路径 ID 或 plannedCaseId 选择，后者覆盖所有关联路径。

预检以当前运行方式实际核验的通道为准。单次运行从 `observations` 读取已声明的媒体，忽略响应顶层的同名文件。分片运行从验证命令绑定的文件引用取证，业务字段同名也不能替代文件。动作检查可提供前后结构树与检查点回执。显式目标必须有对应的采集能力，实测仍需逐样本核验。

内置入口用 `metricContractSha256` 声明指标契约。兼容的独立入口可省略此字段，提供时必须一致。优化模式要求支持 `captureReceipt`。同时声明可用和不可用的指标、重复通道或不兼容的测量规则都不能通过预检。先看 `errorRoute` 区分用例或计划错误（`TEST`）和评估环境问题（`ENVIRONMENT`）。

`metricContractSha256` 只描述基础指标语义、量纲与默认阈值。`metricSelectors` 单独列出扩展选择器，`state` 支持 `after`，`component` 支持 `after` 和 `stepId`。基础截图区域和步骤指标不依赖这些扩展。未声明扩展能力时，原生组件检查继续执行，无法转换的项写入 `nativeOnlyGoals`。显式优化目标不允许静默降级。`pageChecks` 和 `videoPresentations` 分别标识页面锚点和录屏显示帧的复核能力。

## 三维覆盖与可见页面

若每个源端用例都要求三维验收，在 `policy.evaluation` 加入 `"requiredDimensions": ["UI", "DOM", "Path"]`。每个用例需要相应的显式指标，每个源端动作还要有对应的 Path 指标。缺少动作的静态页面可单独按 UI、DOM 规划。省略该选项时仍按原有目标选取用例。检查 `coverage` 里的 `steps`、`uncoveredSteps`、`missingDimensions` 和 `nativeOnlyGoals`。规则逐项列出所需通道和缺失的原生或评估能力。预检通过只说明计划可以执行。

例如已有 `checkout` 的初始页面和 `confirm` 动作。以下字段放在 `evaluation` 内。两个端的采集器都要从实际可见树导出标题、按钮及各自范围。名称不同的组件通过原生布局映射或显式目标标识对应。

```json
{
  "mode": "optimize",
  "requiredDimensions": ["UI", "DOM", "Path"],
  "pageChecks": {"checkout": {"screenshot": {"anchors": ["Order summary", "Confirm"]}}},
  "goals": [
    {"id": "receipt-pixels", "caseId": "checkout", "metric": "changedPixelRatio", "frame": "after", "threshold": 0.02, "minImprovement": 0.002},
    {"caseId": "checkout", "metric": "maxSizeDelta", "component": "receipt", "stepId": "confirm", "threshold": 2},
    {"caseId": "checkout", "metric": "stepEffect", "stepId": "confirm"}
  ]
}
```

`pageChecks` 按具体用例 ID 声明初始页 `screenshot` 或动作后的 `after`。在采集前由源端页面确定锚点，两个端按相同文字和排除项核验。每页至少两个不同的可见文字锚点，每个长度至少两个字符。可选 `exclude` 用于排除加载中或错误页。仅当双端均通过原有页面结构、可见文字与绑定检查时，才可按页面规则判定低色彩页面。保留标准差及其他可比性检查。没有声明时沿用原门禁。不要把敏感账号内容写入锚点或公共树。

## 自动交付与对账

1. 每个用例的每次目标采样单独交付。保留双端独立的 runId、verificationId、输入和构建摘要，以交付 runId 关联本轮。对齐状态栏、截图、录屏、树和动作时钟。缺少实测视频窗口时不能从计划时间补造。
2. 入口接收 `--handoff FILE --base-dir DIR --output-root DIR --out FILE`。控制器校验原件摘要、结果身份、指标覆盖、计数和判定，可从原件复算的 RGBA、组件几何和检查点时差还须逐项一致。重读已完成的同一请求只校验证据，拒绝错轮缓存。
3. 默认计划保留截图、源端树和各动作。原生可映射目标加入诊断。单一组件的动作后布局绑定最终树，指定步骤绑定该次动作的后置树。组合组件、指定视频采样帧和自定义测量等无法无损转换的目标仍走原生检查，详见交付状态的 `evidence.source.nativeOnlyGoals`。目标缺失不能缩小分母。外评的可见效果不能证明业务成功。
4. 可信的显式失败按 UI、DOM、Path 分别指向视觉、布局、行为修复。缺失证据按源端或测试侧补采，环境不可用先恢复环境，警告和不可信结果转复核。原生失败优先保留。已有修复范围、生产文件限制、独立审计和尝试预算保持生效。

## 源端稳定性预检

分片探针已有两次或更多独立源端截图观测时，在启动耗时的目标回放前运行下列只读诊断。使用同一证据根下的相对路径。可以给出两份覆盖同一小组风险状态的观测文件，未检查的状态仍待验证。不要为省时把同一次运行复制成两份。

```bash
python3 -B "$SCRIPTS/source_stability.py" --root "$R" \
  --observations first/observations.json second/observations.json
```

每份文件按用例 ID 提供 `source` 对象。需要独立的运行标识、`stable=true`、输入与构建摘要、构建原件、含设备与实装摘要的 `executionReceipt`、视口及截图引用。可选 `after` 单独比较。应用内容模式必须有原屏与实测窗口回执，按正式计量的 RGBA 摘要检查。全屏模式沿用文件摘要。

- `STABLE` 返回 0。原件变动但应用内容相同的通道见 `rawOnly`。仍须正式验证输入、DOM、动作、视频及目标构建。
- `REVIEW` 返回 2。`changed` 给出跨次漂移的用例和通道。先查源端同一状态的时间、键盘、焦点、窗口与可见内容，保留所有原件。跨轮基准不可比时交回复核，避免无依据地循环修改目标。
- `BLOCKED` 返回 2。先核实原件、身份、输入、设备、覆盖或测量条件。该脚本不读目标评分，不写控制器，不替代终审，也不会自动豁免阈值或放宽原有复测要求。

需要定位漂移时给同一命令加 `--drift-details`。每个变化通道的 `driftDetails[].pairs` 比较全部独立源端样本对，记录运行 ID、任一 RGBA 分量不同的像素数与占比、最大分量差和包围矩形。坐标按 `coordinateSpace` 和 `viewport` 解读，单位为像素，矩形为 XYWH。内容完全一致时矩形为 null。此开关增加两两解码开销，不影响原状态和退出码。像素差占比没有颜色容差和抗锯齿过滤，不是 Pixelmatch。

滚动后先对照集合业务标识、顺序、首尾可见高度、焦点和实际动作回执。双端错位时复测同一端，保留全部结果。漂移不能作为移动截图、选择最佳帧或放宽阈值的依据。弹窗另核遮挡层下是否仍暴露可点击或聚焦的控件，并用真实点击与遍历验证拦截情况。

## 复验与交付

单次运行查看 `evaluation-plan.json`、每轮的 `evaluation-summary.json` 和 `repair-tasks.json`。样本目录下的 `evaluation/<caseId>/` 保存交付清单、原件副本、评估结果和记录。分片运行查看工作包中的 `evaluation.pending` 与状态报告中的 `evaluation.paths`。最终复验失败会重新打开受影响的验收项，局部通过后还要再次执行整体复验。

同构建重复采样须完整且各次均达标，按指标方向选择最差样本。源端基准、执行输入、测量条件和实现可比时，逐个选择器比较历史。失败后需确认目标源码和构建都已改变再认定修复。每次已测失败的源码与构建摘要都保留，包括重复采样中断前的失败。回用其中任何一项不能确认修复。低于最小改善量、退化、不可比或未证实修复时复核，不能用平均分抵消。跨轮次延续已核验历史和剩余预算，沿用原有验收策略，重新运行目标、采集和审计。源端画面或动作基准发生漂移时先核实源端。

动作指标按步骤核对源端实测基准。录屏比较使用源端视频摘要及该动作的毫秒窗口，检查点耗时使用源端动作命令、时钟、前后树摘要和实测耗时。窗口变化只影响相应的录屏指标，检查点树变化会使该检查点的历史不可比。运行 ID 只用于核对归属。目标端修复后必须用新执行证据对照同一源端基准。

部分样本中断时查看 `recovery.json` 中的 `pending`。已确认的视觉、布局、行为差异与待补采、待复核项可以并存。补采后仍须重新执行全部必选目标，未完成的采样不能证明修复。独立审计退回的问题始终按[原条件复审](audit-findings.md)，外评通过不能代替销项。

联合评估在 `engineering.evaluation` 分列可选结果、差异、样本数与趋势。按[交付复核](delivery-review.md)检查证据时效。历史结果通过后，若必选评估的任一样本被改写，必须重新复验。

## 从指标回到源码

单次 CLI 运行可给显式优化目标一个用例内唯一的 `id`。它不能与原生目标重名。追踪目标构建时，可以在 `policy.metricRepairs` 中引用这个名字。下例针对已映射文件中的唯一一段原文，只适用于源端和差异证据均支持这次调整的场景。

```json
{
  "traceBuilds": ["source", "target"],
  "metricRepairs": [
    {"caseId": "checkout", "goalId": "receipt-pixels", "file": "ui/Receipt.kt", "before": "val rowGap = 8.dp", "after": "val rowGap = 12.dp"}
  ]
}
```

控制器只对补证和复核均已排除、采样完整的实测失败应用已批准规则。修改限定在冻结映射内的目标文件，每轮至多一条。核对 `metric-edit.json`、构建与安装回执、同路径动作记录和 `metric-feedback.json`。用 `measured` 中同一个目标的样本序列和最差值检查进展。构建、目标源码、源端依据或采样数不能证明因果关系时，不计有效收益。达标项失守、重复候选或退化仍需处理。

优化模式下，已测出的实现差异不会提前结束同一构建的复采。`sample-gaps.json` 留存每次原生失败，按指标和状态取最差读数形成复验任务。相同样本内的歧义仍须复核。采集中断保留已知问题，整组不能计为达标。每个样本都须满足目标，所有原生范围、独立审计和交付复核仍需通过。

### 定位真实失败样本

重复预览按目标与选择器确定最差样本。`targetSamples` 按执行顺序保留对应回执、摘要、运行标识和构建。`measured` 与 `trend` 的 `sampleIndex` 从 1 开始。按此索引打开该轮的初次执行目录或相应 `sample-NN` 子目录。选择源码修复前，确认 `metric-edit.json` 中目标观测仍对应这次失败。不同指标的最差样本可以不同，不允许用末次通过的截图替代之前的失败。

中断前的失败仅保留重放限制，不能作为数值改善基线。完整复采后再建立最差值。`improvement` 表示本次目标的改善量，`effective` 同时受原生退化与外评联合判定约束。即使某个目标数值变好，也要检查 `reviewRoute` 和 `regressions`。

### 分开核对字段和视频

报告中的 `stepResults` 按触发步骤和样本列出两端动作后字段断言、字段数和录屏效果。它只记录断言状态和树摘要，不转发检查点中的业务值。业务集合、因果关系与真实动作仍由原生检查独立判定。录屏没有可见变化时保留缺证原因，不能据此认定输入无效或业务通过。参见[覆盖与停机原因](assessment.md#检查覆盖与停机原因)。
