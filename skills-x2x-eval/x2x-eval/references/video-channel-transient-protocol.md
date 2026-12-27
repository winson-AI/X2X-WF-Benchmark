# 录屏通道与瞬态协议（video-channel transient protocol）

> 本文是 x2x-eval 录屏通道的权威契约：哪些单元必须录屏、关键帧如何提取与对齐、
> 视频还原度怎么算、toast/短瞬态如何重复验证、以及静态与录屏双通道的披露关系。
> 采集实现见 `scripts/live_capture_batch.py`（交互三段协议）与瞬态采集脚本；
> 指标实现见 `scripts/video_metrics.py`（本文 §4 与其 docstring 一一对应）。
> 行为分类学（behaviorClass 语义与证据矩阵）见
> [interaction-behavior-taxonomy.md](interaction-behavior-taxonomy.md)；
> 宿主回执 token 协议见 [live-capture-preparation.md](live-capture-preparation.md) §7。

## 1. 哪些单元需要录屏（判定矩阵）

**依据 = 行为分类学的"最小充分证据集"，不是单元层级。** 录屏的必要条件：
该状态在稳态截图中**不可见或不可全**。

| 行为类（taxonomy §3） | 静态截图 | 录屏 | 典型 |
|---|---|---|---|
| `ui-state` / `data-refresh` 换数据 | ✅ 主 | 辅 | 普通状态切换 |
| `data-refresh` 幂等 | 预期同图 | ✅ 主（spinner 瞬态） | 下拉刷新回同数据 |
| `transient`（自动消失） | ⚠️ 稳态不可见 | ✅ **必需**（帧能量曲线捕捉出现/消失） | toast / 定时消失弹窗 / 加载指示器 |
| `round-trip` | 净零 | ✅ 主（过程可见） | 点赞→取消 |
| `carousel` / `pager` / `onboarding` | 起止对照 | ✅ 必需 | [逐页往返](capture-hook.md#引导与翻页) |
| `tracking-only` | ❌ | ❌（事件回执 + 埋点即可） | 纯埋点点击 |
| 持续动画（渲染态非行为） | freeze 后可静态 | 行为还原度需录屏 | 轮播 / 循环动画 |

按单元层级的落点（taxonomy §5）：
- **component / card**：瞬态类组件录屏必需；稳态类截图+树为主、录屏为辅。
- **floor / group**：data-refresh（换数据时 spinner/骨架闪现）录屏。
- **page**：页面手势宿主（onPullDownRefresh / onReachBottom）与全局 toast
  **必须页面级完整录屏三段协议**。

可操作判定式：

```
需要录屏 ⟺ behaviorClass ∈ {transient, idempotent-refresh, round-trip, carousel, pager, onboarding}
         ∨ 包含 swipe 或计划测量 navigation 转场
         ∨ 存在周期 < 稳定窗口的动画
         ∨ 静态门不可比但双端有渲染证据（低信息量计量边界）
```

静态门的含义：静态通道的色数/对比度门是**计量边界**，不是还原度边界——
扁平色小 UI（半透明深底气泡 + 白字）的混合色板上限可能低于面积缩放阈值。
此时静态 N/A 如实保留，录屏通道提供行为还原度证据（§5 双通道披露）。

## 2. 关键帧提取与对齐

### 2.1 三层关键帧（并集、去重、保序）

1. **均匀采样** N 帧（默认 8）——覆盖稳态；
2. **场景切换帧**（帧间差 top-K）——内容变迁；
3. **变迁帧** = 帧差峰值组之后的首个回落帧——状态生灭边界。
   均匀采样与 top-K 都会错过 2s 级瞬态的边界帧；变迁帧与静态四图协议的
   after 帧同构（"变迁后的稳定态"）。

锚在位时另加**锚帧邻域**（±1）——锚时刻的双端画面是首要对照位。

### 2.2 事件锚对齐（时间轴基准）

**双端墙钟不可比**（宿主启动时延不同），对齐基准必须是**回执时间戳**：
`EVAL_INPUT`（fixture 绑定）/ `EVAL_READY`（渲染就绪）/
`[EVAL_ANIM]`（冻结确认）。锚与录屏起点标记（logcat tag）同钟域，
免设备-主机钟同步。

- 同 label 锚的帧索引差 `af_b - af_a` = 时间轴平移量（shift）；
  关键帧配对在平移后的时间轴上最近邻匹配——吸收起录偏斜。
- **READY 锚定瞬态窗口**：appear 组 = READY 前最后一个峰值组（页面渲染即
  瞬态出现——冷启动过渡组在更早处，跳过）；disappear = 其后首组。
- appear 的**绝对帧随冷启动时延漂移**，行为语义在 appear 相对 READY 的位置。

### 2.3 裁剪口径

**瞬态能量曲线与关键帧对比在主体框（ownBox）内计算**，与静态通道同口径
（comparability-gate 回执的 `row.<end>.ownBox`）。组件级生灭在全帧均值下被
稀释：小气泡生灭的帧差均值远低于阈值。page 态无 ownBox（full-screen 口径），
回执缺失时回退全帧并在行内披露。

## 3. toast / 快速弹窗的重复验证（N 段协议）

一次性瞬态（KV 频控、模块级一次性标志）的重复验证协议：

1. **N 段重复（默认 3）**，每段独立冷触发：
   - `am force-stop` 宿主（模块级一次性标志归零）；
   - 探针宿主启动时**预清 KV**（频控键）——两个一次性来源都要归零，
     这是 toast/弹窗类可重复验证的前提；
   - 每段独立录屏（固定时长窗，须 ≥ 瞬态生命周期的 2 倍）+ 独立锚。
2. **收敛判据**：
   - 段结构一致（闭合形态相同；**目标端三段都"永不消失"也是收敛**——
     缺失瞬态生命周期这一发现本身可复现，不因窗口不闭合而判不收敛）；
   - appear 的 READY 相对位置差 ≤ 2 帧（绝对帧随冷启动漂移不作判据）；
   - 闭合段 duration 极差 ≤ 1 抽帧行。
3. **证据保留**：主段（r1）留 `<state>.mp4`，r2/r3 以 `#r2`/`#r3` 留证；
   收敛统计写入 `<state>.video-anchors.json`。全片按 B.3.1 预算保留
   （超限 file:// 路径 + 原因披露）——**不因预算丢弃行为证据本身**。

### 瞬态定时器的双模式

隔离探针宿主对瞬态组件的隐藏定时器提供两种模式（launch 参数）：
- **静态模式**（默认）：定时器拉长（如 secondsNum → 300s）供稳态截图——
  freeze 与录屏互补而非替代；
- **瞬态模式**（`__videoMode=1`）：定时器切**生产典型值**（如 3s），
  让生灭周期落在录屏窗内。录屏窗须 ≥ 该值 2 倍。

## 4. 视频还原度评估维度（video_metrics.py 口径）

### 4.1 先查录制质量，再算视觉分

`videoScoring.version` 默认 `video-v2`。每段记录版本、行为类型、实际权重和 N/A 原因。时长比和编码帧数比取较小值除以较大值。可变帧率、设备负载和录制方式都会改变它们。两者只用于检查录制质量，不能据此推断应用帧率。Android `screenrecord` 在界面静止段常见 VFR 降帧（等效帧率可低至 2–8 fps），当任端 `frameCount / durationSec < 10` 时，`video_metrics.py` 会在行内披露 `vfrLowFpsWarning`（不影响 `video-v2` 计分，防止把静止降帧误读为掉帧或交互无响应）。多步交互录屏编排建议按**固定绝对偏移时间线**（如 `t = 1.5s, 3.5s, 6.0s`）驱动双端手势，并将录屏总时长锁定为最后一步动作后留足 1.5–2s 稳态，保持 `durationRatio` 接近 1.0。以 4 fps 抽取关键帧，按原始抽帧序号对齐，锚平移后容忍 3 帧偏差。无配对帧、任端不足 4 帧或动作窗口不完整均不计分；解码器异常导致 0 帧输出时记 `VIDEO_DECODE_FAILED`（区别于视频过短的 `INSUFFICIENT_VIDEO_FRAMES`）。

| v2 录屏类别 | 视频综合分 |
|---|---|
| carousel、pager、onboarding、navigation | 40% 配对关键帧 SSIM 均值 + 30% 对应步骤末帧 SSIM 均值 + 30% 步骤一致率 |
| 其他录屏 | 70% 配对关键帧 SSIM 均值 + 30% 场景变化一致度 |

各项限制在 0–1。旧 `video-v1` 仅用于复现历史结果，按时长比 15%、编码帧数比 15%、关键帧 SSIM 50%、场景变化一致度 20% 计算。旧回执未标版本时按 v1 处理。切换版本必须重跑指标和报告。采用同一原片做规则对照，另录片段只作独立复验。禁止按得分挑选样本。

### 4.2 逐步核对

跨技能导入录屏在评估快照上重新生成视频指标。步骤身份按交付计划核对，分窗分别使用两端回执 `evidence.videoTimeline` 的实测毫秒时刻。只有计划 `atMs` 或仅一端有回执时，导航和分页不计步骤分。不可比状态保留原因，不得复用其他轮次的录屏分数。

分页引导和已声明的 navigation 页面转场单独按步骤计算场景变化一致度，分子为双端同时变化步数，分母为任一端变化步数，分母为零时不计分。其他录屏沿用场景切换次数比。逐步指标在每端按实际命令起点前两帧切窗，最后一步截至片尾。采样为 12 fps、216×480 灰度图。声明 App Content 时先按各端录屏空间裁至实际内容区，再缩放。已裁剪画面直接缩放。仅旧采样路径沿用上下各去 20 像素的处理。标题区域按参与评估的画面定位。窗口首尾灰度差至少 24 的像素达到 1% 记为变化。另列两端末帧 SSIM，运动时长为相邻帧达到相同变化阈值的次数除以采样率，报告各步时长绝对差均值。时钟来自主机，可能有录制起点偏差。背景动画也可能触发阈值。该指标仅描述画面运动，不能证明事件消费、触控延迟或翻页成功。

1. 多步翻页预设 `normalization.gestureTitleRegions.<录屏状态>`。在原尺寸首帧和每步末帧识别唯一标题，折叠空白、忽略大小写。起点单验，不计作步骤。没有可区分标题的多步分页保留视觉明细，记 `PAGE_SEQUENCE_UNVERIFIED`。已配置区域但无法识别、空白、多行歧义或起点不一致时记 N/A，禁止退回仅看变化。
2. 先检查源端。分页中任一步未观察到切换或标题与上一步相同，记 `SOURCE_PAGE_MISSED`。核对原片、标题框、方向及动作间隔，复采完整双端序列。导航若源端全程无变化，同样不计分。
3. 每步需双端画面均变化。配置了标题区域还需两端对应标题一致，分页还要排除重复停留。步骤一致率等于通过步数除以全部计划步数。同一步目标端未切换又标题错位，只扣一次。无标题的单步翻页与导航标明 `change-only`，不能据此宣称落点正确。
4. 在报告 B.3.2 核对 `stepCheck` 的漏翻、错位和不可读序号。若画面均变化但标题次序错位，检查两端页面列表及对应动作，区分真实顺序差异与一次漏翻导致的后续错位。可疑片段另录复验。运动时长与功能验收独立披露。

| 维度组 | 指标 | 判定语义 |
|---|---|---|
| 规模 | durationRatio / frameCountRatio | 片段完整性 |
| 视觉 | keyframeSsim{Mean,Min}（锚对齐配对） | 出现时刻画面等价 |
| 变化 | sceneChangeParity | 转场变化步骤交并比或场景切换次数比 |
| 逐步 | settledSsimMean / stepAgreement | 末帧相似度与计划步骤一致率 |
| **时序**（瞬态窗口，帧能量曲线） | transientDurationSec / deltaDurationSec / anchorDeltaSec | 出现得早晚、持续多久 |

时序判定（容差带 `thresholds.video.*`，默认 Δt ≤ 0.2s / Δduration ≤ 0.5s）：

- `TRANSIENT_PARITY`：双端闭合且 duration 差在容差内；
- `TRANSIENT_DURATION_MISMATCH`：双端闭合但时长差超容差（定时器精度/驱动机制差异）；
- `TRANSIENT_ONE_SIDED`：**一端闭合、另一端同窗内无消失**——窗已覆盖对端完整
  周期，无消失即真缺瞬态生命周期（迁移缺陷，非采集缺陷）；
- `TRANSIENT_UNCLOSED`：双端均未闭合（窗不足以裁决——延长录屏窗重采）。

时序组单独披露，**不进 videoComposite**。
**视频判定不搬静态色数门**——扁平色 UI 的色数上限是静态计量的边界，
不是视觉还原度边界；视频通道有自己的判定体系。

## 5. 双通道披露原则（freeze / 录屏互补）

- **freeze 管稳态截图**（banner 停播、瞬态拉长供截图），**录屏管瞬态行为**
  （不冻结、让生灭自然发生）。同一态两通道结论**分列披露**。
- **不得用录屏结果"洗白"静态 N/A**：静态 N/A（计量边界）+ 录屏行为分
  （如 TRANSIENT_ONE_SIDED）是两条各自可查的证据链。
- 修复轮纪律：先修静态可比性（根因 → 重采）；实在不可比（计量边界）才走
  录屏通道补行为证据并披露。

## 6. 父子依赖与群组升层（group 验证）

**验证单元 = 数据/布局依赖的最小封闭集（closure）。**

- **升层判据**：组件的可见性/定位/数据来自父 store、兄弟布局或 KV 副作用
  （锚定气泡、NavBar 内浮层、卡片内引言轮）→ 隔离探针的注入是模拟父上下文；
  扩大到真实父容器让依赖自然满足。
- **升层路径**：component → group（父容器 ⊕ 依赖子组件组合）→ floor → page。
  group fixture = 父 DTO ⊕ 子 DTO 组合注入（binding 同字节约束不变）。
- **两档证据并留**：隔离级 N/A/低信息 ≠ 失败——升 group 级重测，group 级可比
  则披露"组合态可比、隔离态留 N/A（依赖注入不可比）"。**归因粒度换覆盖**
  的权衡须在报告明示。
- 深色 scrim 锚（y0=0 探针借父容器上下文定锚）是本原则的特例；
  group 是它的正式化。

**实现注记**（技能管线接入点）：
- mock-set fixture `unit='group'`（kind 自定，如 `navZhongcao`）；manifest byUnit
  含 group 桶。
- 两端探针宿主的 `unit === 'group'` 分支渲染**生产同款组合**（父容器 +
  兄弟锚定子组件，非拼接截图）；子组件依赖（store/KV/布局）由真实父上下文满足。
- 主体框门 unitFactor：group = 0.8（组合态，与 floor 同档）。
- 报告 B 区单元四桶已有 group 桶（floor/floorsub 归并）——`unit='group'`
  直接入桶。
- **升层候选的机械枚举**（哪些组件该升 group）：触发条件目录见
  [unit-escalation-triggers.md](unit-escalation-triggers.md)（T1–T7 代码信号 +
  双端触发差对账——源端命中 KV/定时器而目标端零命中 = 瞬态生命周期未迁移的
  系统性形态）。

## 7. 产物契约

```
ends/<end>/<state>.mp4                 主录屏段
ends/<end>/<state>#r2.mp4|#r3.mp4      重复段（toast 协议留证）
ends/<end>/<state>.video-anchors.json  {"videoStartMs", "anchors": [{label, tsMs}],
                                        "repeats": [...], "convergence": {...}}
metrics/video-metrics.json             perState 行（含 transient 组）+ summary
```

- 锚文件在位 → 锚对齐 + Δt 指标；缺失 → 帧序号最近邻回退（行内披露）。
- `videoStartMs` 取录屏起点标记（logcat tag，与锚同钟域）。
- 瞬态采集脚本（N 段协议）与批量采集（交互三段协议）共用
  `video-anchors.json` 契约。

### 源端步骤与时长

`stepCoverage` 逐步保留 stepId、planned、sourceValid、comparable、matched 及未覆盖原因。按场景核对页面顺序和目标效果，源端未产生预期转场时先补证。两端均静止不能计为一次成功转场。运动时长差 `motionDeltaMs` 按变化帧数之差的绝对值乘 1000 除以 sampleFps 计算。保留采样率及帧数，不能与触发至相邻检查点的时差合并。
