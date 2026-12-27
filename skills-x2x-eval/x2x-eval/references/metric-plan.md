# 源端指标计划与双端对账

迁移侧在交付清单输入的顶层加入 `metricPlan`，与源端用例一起冻结。省略该字段时沿用证据交付流程。空对象启用默认计划。每个显式状态都检查 PixelMatch，源端有树时记录结构匹配率，有时间线时逐步检查可观察效果。目标端缺树、缺录屏或多出节点均不改变计划。派生的交互后态仅作诊断，显式声明的后帧目标单列一次。

以下示例假定清单含 `page` 状态、`open` 步骤、双端截图、冻结树和真实动作回执。区域以去状态栏后的同尺寸 App Content 为基准。

```json
{
  "metricPlan": {
    "thresholds": {"ssim": 0.96, "pixelmatchFailRatio": 0.007},
    "goals": [
      {"state": "page", "metric": "ssim", "operator": ">", "threshold": 0.97},
      {"state": "page", "metric": "changedPixelRatio", "region": [10, 30, 40, 20], "deltaThreshold": 1, "threshold": 0.01},
      {"state": "page", "metric": "maxPositionDelta", "component": "label", "targetComponent": "title", "threshold": 4},
      {"state": "page", "metric": "textDomF1", "threshold": 0.99},
      {"state": "page", "metric": "checkpointDeltaMs", "stepId": "open", "threshold": 80},
      {"state": "page", "metric": "motionDeltaMs", "stepId": "open", "threshold": 100}
    ]
  }
}
```

## 运行与复核

在两个技能各自的 scripts 目录运行对应命令，或设置 M 和 E 分别指向迁移编排器与评估技能的 scripts 目录。WORK 为原件目录，OUT 为独立输出目录。两端无需互相导入代码。

```sh
python3 "$M/eval_handoff.py" --input "$WORK/states.json" --base-dir "$WORK" --out "$OUT/handoff.json"
python3 "$E/handoff_contract.py" --handoff "$OUT/handoff.json" --base-dir "$WORK" --output-root "$OUT/ends" --emit-eval-config "$OUT/config.json"
python3 "$E/metric_reconcile.py" --config "$OUT/config.json" --out "$OUT/metric-result.json"
python3 "$M/metric_review.py" --handoff "$OUT/handoff.json" --base-dir "$WORK" --result "$OUT/metric-result.json"
```

导出时逐文件核对摘要，按运行、夹具、状态、指标、选择器和测量规则绑定计划。导入时一并绑定测量计划、夹具、双端原始文件摘要、同步后的快照文件和测量设置。同名运行也不能交换回执。评估端重新跑可比性门禁并从原件测量。迁移端用原件重建计划，核对指标身份、计数、判定和覆盖，拒绝错轮、漏项、重复项或摘要漂移。命令成功表示完成对账，实际结果看各行 `status` 和 `action`。报告的 `diagnosticOnly` 始终为真。回读对有数值的 RGBA 通道目标、组件位置与尺寸、触发到下一帧的时长使用原始文件复算。原始截图和冻结树使用同一 App Content 裁切范围，已裁切输入不会再次扣除状态栏。迁移端对感知模型、整树匹配和视频分析只核对测量依据、计数与判定，不在本地重跑这些算法。摘要用于一致性检查，不能认证提交者身份。来源不可信时须在受控环境用同一份交付证据重新运行评估。正式验收仍需原生控制器完成源码变更、构建预览、整轮复验和独审。

## 可选评估入口

迁移控制器可以通过独立进程完成能力预检和单轮复测。下列命令使用上一节导出的清单，将导入与复测合成一次调用。每轮使用独立的 `ROUND` 目录。

```sh
python3 "$E/evaluation_adapter.py" --describe
python3 "$E/evaluation_adapter.py" --handoff "$OUT/handoff.json" --base-dir "$WORK" \
  --output-root "$ROUND/ends" --out "$ROUND/metric-result.json"
python3 "$M/metric_review.py" --handoff "$OUT/handoff.json" --base-dir "$WORK" --result "$ROUND/metric-result.json"
```

- 预检只读取本地环境。`ready` 表示 NumPy、Pillow 和 SciPy 可用。调用方还应核对 `protocol`、`diagnosticOnly`、`channels`、`metrics` 及 `unavailable`。脚本目录内各 Python 文件名到文件 SHA-256 的映射按键排序、用紧凑 UTF-8 JSON 编码，再取 SHA-256 得到 `artifactSha256`。执行前后可据此检查工具变化。
- `metricContractSha256` 使用相同的摘要编码，覆盖指标定义、默认阈值与使用原始计数的比率指标名单。调用方可用 `metric_plan.contract_digest()` 预检语义、量纲和阈值是否一致。能力清单不得重复，`metrics` 与 `unavailable` 互斥。预检通过后，仍须核对本轮完整结果。
- 视频指标需要 ffprobe 和 ffmpeg。缺少视频能力时，调用方可保留源端步骤与测量计划，省略视频制品。已交付的视频仍须通过几何校验。LPIPS 仅使用本地已有的依赖和模型。不可用项保留为 N/A，其他指标继续测量。计划中不可删去缺证目标。
- 评估器读取清单与原件，在隔离目录测量，拒绝覆盖已有结果文件。标准输出给出覆盖和结果摘要，完整结果写入 `--out`。按[双端执行身份](cross-skill-handoff.md#双端执行身份)区分交付批次和原生运行。若动作帧含敏感业务数据，生产端可先核对原树，再投影为 `frames[].id/treeSha256`，同时保留步骤 `before/after` 的 `id/sha256`。两处必须一致，随附原树时再核对其实际摘要。
- 结果仅提供诊断。控制器根据源端计划区分证据缺失和可归因的目标差异，修改目标端后重新构建、预览、采集并对账。跨轮比较须保持同一源端基准、测量口径和阈值。不得用诊断结果绕过原生验收或将工具不可用计为达标。

`metricSelectors` 按作用域声明扩展，页面指标使用 `state` 下的 `after`，组件使用 `component` 下的 `after` 或 `stepId`。调用方仅在请求相应范围时检查扩展支持。初始截图、既有区域指标及一般动作步骤仍按基础契约对接。`pageChecks` 和 `videoPresentations` 分别表示页面锚点复核和录屏显示帧重解码能力。

## 动作后与步骤选择

| 目标 | 选择器 | 必需证据 |
|---|---|---|
| 初始页面 | 页面、组件指标省略位置选择器 | 原始截图及指标所需的初始 DOM |
| 动作后页面 | `frame: "after"` | 独立通过可比性核验的动作后截图，结构指标还需要 `afterDom` |
| 指定步骤的组件 | `component` 配合 `stepId` | 双端执行回执、相邻检查点、动作和接收者、动作后树摘要与公开组件布局 |
| 路径可见效果 | `stepEffect` 配合 `stepId` | 真实录屏和实测动作窗口 |
| 检查点耗时差 | `checkpointDeltaMs` 配合 `stepId` | 同一时钟内的实际触发时刻和下一检查点时刻 |

组件选择器不能同时指定 `frame` 和 `stepId`。每个动作后的页面单列 `afterStates`，不重复计入初始页均值。组件按完整可见的唯一标识配对，截断、歧义、缺帧或来源不明的节点不能证明尺寸一致。检查点耗时含采集等待，与按视频运动帧计算的 `motionDeltaMs` 分列。视频可见变化仍须结合真实业务断言。

## 测量边界

| 对象 | 选择器与单位 | 判定 |
|---|---|---|
| 通道误差 | `frame` 取 screenshot 或 after，可选 `region` 为整数 XYWH 像素。以同尺寸原生画布逐点比较 RGBA | `maxDelta` 为最大通道差。超过 `deltaThreshold` 的像素占比为 `changedPixelRatio`，其补数为 `pixelAgreementRatio`。使用整数计数判界 |
| 感知指标 | `pixelmatch.ratio` 按 OKLab HyAB 及抗锯齿规则计算，记录比较画布和实际选框。SSIM 为结构指数，LPIPS 为距离，PSNR 用 dB，MSE 用通道值平方 | 单项 `ssim > 0.95`、`lpips < 0.05`。联合判定中，比例为零通过，达到 0.008 失败，达到 0.005 且低于 0.008 时 SSIM 小于 0.95 失败，否则告警。低于 0.005 通过 |
| 整树 | `boundsMatchRatio` 分母为源节点数，`matchedIoUMean` 仅对同角色 IoU 至少 0.3 的贪心配对求均值，`textDomF1` 区分树文本与 OCR | 记录未匹配数量。无匹配时 IoU 均值缺测。原字段 `boundsIoUMean` 仅作匹配率兼容别名 |
| 组件 | `component` 是源树唯一 ID，`targetComponent` 默认为同名。以同一原生视口将归一化 XYWH 还原为 px | `maxPositionDelta`、`maxSizeDelta` 分别按两轴最大绝对差判定。ID 歧义或画布不一致时须补证 |
| 动作 | `stepId` 对应源端步骤。`stepEffect` 检查可见效果。`motionDeltaMs` 按两端变化帧数差和采样帧率折算 | 源端效果未确认时补证。已确认源端变化且目标未还原时修复。画面一致不能证明业务成功 |
| 检查点 | 双端 captureReceipt 绑定 runId、state 和 side。保留 `actionEvidence.timeUnit="ms"`、按步骤排列的 `steps[].id/executed/triggerAt` 与多一个端点的 `frames[].at` | `checkpointDeltaMs` 取两端触发至下一帧时长之差的绝对值。缺少真实时钟时不从录屏运动或计划时间推算 |

计时回执声明的单位、时钟原点、执行身份、步骤序号和前后帧引用必须彼此一致。存在动作命令或接收者声明时，按该端的绑定检查。无法确认真实触发时机时保留该步并提示补证。视频运动时长和可见效果须指向同一源端步骤、同一采样率与同一覆盖记录。整树指标共享一组源端节点计数和归一化信息。相同帧、区域与通道差阈值的像素一致率和差异率必须互补。

`thresholds` 允许收紧 ssim、lpips、pixelmatch、pixelmatchWarnRatio 和 pixelmatchFailRatio。单项规则可进一步收紧。联合判定保留独立的告警带。拒绝方向冲突或无可达值的目标，例如 `ssim > 1` 和 `lpips < 0`。严格条件在等号处仍然失败，差距为零不能替代通过判定。比例用 0 至 1 存储，百分数只用于显示。没有设置阈值的结构统计、运动时长和参考指标标记为 MEASURED。单个状态、组件、区域、帧或步骤的结果独立保留。任何综合分都不能抵消必选项失败。

`coverage` 按 UI、DOM、Path 分别统计计划数、源端有效数、双端可比数、通过、失败、告警、纯测量和缺失数。FAIL 指向修复，N/A 指向补证，WARN 指向复核。证据不足不能以零分、满分或缩减分母处理。测量口径变化时保留旧证据并重新测量，避免把规则变化记为迁移收益。

组件像素边界逐轴还原。只有整数像素除以原视口尺寸后能精确复现原比例时才按该整数计算。保留真实亚像素差异，严格小于和小于等于分别判定。
