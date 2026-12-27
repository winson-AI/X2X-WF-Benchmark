# 交互类型与取证

Classify behaviors through source inspection and review. Cite `file:line` for each handler, trigger or reporting site.

| behaviorClass | 定义 | 源码判定特征（证据） | 典型实例 |
|---|---|---|---|
| `ui-state` | 交互改组件/页面可见状态 | handler 写 state/setData 且渲染消费该 state | 点赞、展开收起、选中、tab 高亮 |
| `data-refresh` | 交互触发数据请求/刷新，UI 变化取决于返回数据 | handler 发请求/调 refresh；**可能幂等**（同数据→UI 不变） | 下拉刷新、加载更多、重试 |
| `navigation` | 交互触发路由/页面切换 | navigateTo/redirectTo/switchTab/goto/路由表 | 卡片点击进详情、返回 |
| `feedback-only` | 仅触觉/声音反馈，无 UI/数据变化 | performHapticFeedback/vibrate/playSound，无 state 写 | 长按震动、按键触觉 |
| `tracking-only` | 仅埋点/曝光上报，无 UI/业务数据变化 | 上报调用（mta/sendBeacon/track）无 state 写；曝光监听 | 点击埋点、IntersectionObserver 曝光 |
| `transient` | 仅瞬态 UI（自动消失），稳态无变化 | toast/snackbar/ripple/spinner + 定时消失 | 保存成功提示、刷新指示器 |
| `consumed-noop` | 事件被消费/未达阈值/禁用，无效果 | catch 阻断冒泡/onTouch return true/disabled/阈值判断 | 防穿透 catchtouchmove、未达阈值下拉、disabled 点击 |
| `round-trip` | 往返/幂等 toggle，净效果为零 | 同一状态位翻转两次/展开后收起 | 点赞→取消、展开→收起 |

> 一个组件可承载多类行为（如卡片：整卡 `navigation` + 点赞按钮 `ui-state` + 曝光 `tracking-only`）。
Record the primary behavior in `behaviorClass` and each additional behavior in `behaviors[]`.

## 可评估性矩阵（behaviorClass × 证据通道）

每类行为有其**最小充分证据集**；「可评估」指该通道能产出双端可对照的还原度证据：

| behaviorClass | UI 像素 | DOM 结构 | 录屏留痕 | 事件回执 | 埋点日志 | 可评估性 |
|---|---|---|---|---|---|---|
| `ui-state` | ✅ 主 | ✅ 主 | ✅ 辅 | ✅ 必需 | — | ** fully evaluable**（像素+DOM 对照） |
| `data-refresh` | ✅ 条件* | ✅ 条件* | ✅ 主（瞬态 spinner） | ✅ 必需 | — | **条件可评估**：换数据→像素/DOM；幂等→录屏+回执 |
| `navigation` | ✅ 目标页 | ✅ 目标页 | ✅ 主 | ✅ 必需 | — | **可评估**（目标页对照，须页面上下文） |
| `feedback-only` | ❌ | ❌ | ⚠️ 不可见 | ✅ 必需 | — | **仅事件级**（触觉/声音截图不可见，靠回执+声明） |
| `tracking-only` | ❌ | ❌ | ❌ | ✅ 必需 | ✅ 主 | **仅日志级**（TRK 三通道核验，不走 UI 对比） |
| `transient` | ⚠️ 稳态不可见 | ⚠️ 稳态不可见 | ✅ 主 | ✅ 必需 | — | **仅录屏级**（帧能量曲线捕捉出现/消失） |
| `consumed-noop` | ❌ | ❌ | ⚠️ | ✅ 必需 | — | **仅事件级**（验证「确实无效果」是预期，靠回执+声明） |
| `round-trip` | ⚠️ 净零 | ⚠️ 净零 | ✅ 主（过程可见） | ✅ 必需 | — | **录屏+回执**（净零是预期，过程帧可对照） |

\* `data-refresh` 的像素/DOM 可评估性取决于**是否换数据**：源端采样到不同 before/after 数据 → 可像素对照；
幂等（同数据）→ 像素/DOM 无差异是**预期**，改走录屏（spinner 瞬态）+ 事件回执（请求命中）通道。

主通道提供还原度分数，辅助通道提供佐证。必需通道记录因果链的输入侧，不可见通道无法观察该行为。

Reject samples missing required input evidence. Never infer failure from a channel that cannot observe the behavior.

结合[瞬态验证](video-channel-transient-protocol.md)和[可比性](comparability-gate.md)，区分预期无变化与事件未到达。
