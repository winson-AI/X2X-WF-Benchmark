# 交互行为分类学与可评估通道（interaction-behavior-taxonomy-v1）

> 定位：本文是 x2x-eval 的**交互行为定性层**——定义什么是交互行为、按效果通道定性分类、
> 给出每类行为的可评估证据通道（UI 像素 / DOM 结构 / 录屏留痕 / 事件回执 / 埋点日志）。
> 录屏通道的完整协议（谁需要录屏、关键帧提取与对齐、toast 重复验证、时序指标与双通道披露）
> 见 [video-channel-transient-protocol.md](video-channel-transient-protocol.md)。
> 并明确「交互前后无变化」哪些是**合法预期**、哪些是**无效样本**。
>
> 与既有契约的分工（不重复、不冲突）：
> - [ui-analysis-precondition.md](ui-analysis-precondition.md) §3 `interactivity`（interactive/display/passthrough/dispatcher）回答「**有没有**交互」；
>   §3.1 `effectScope`（component/page-context）回答「效果**落在哪**（隔离宿主还是页面上下文）」；
> - **本文 `behaviorClass`** 回答「交互的**效果是什么性质**（改 UI / 刷数据 / 纯反馈 / 纯埋点 / 瞬态 / 被消费 / 往返）」，决定**取哪些证据通道**；
> - [render-fidelity-and-interaction-sample-gates.md](render-fidelity-and-interaction-sample-gates.md) §2.8 `interactionEffect`（Δpixel/ΔDOM/Δdata）回答「**实测有没有**可观测变化」，是本文分类的运行时核验。
>
> 三层正交：`interactivity`（有无）× `effectScope`（落点）× `behaviorClass`（性质）→ 采集通道矩阵 → 运行时 `interactionEffect` 核验。

## 1. 交互行为的定义

**交互行为** = 用户输入（手势/按键/语音/系统事件）触发应用响应的一条因果链。响应可落在五个通道，
**不一定改 UI**：

| 响应通道 | 是否改 UI | 是否改业务数据 | 例子 |
|---|---|---|---|
| UI 状态变化（重绘/布局/导航） | ✅ | 可能 | 点赞变红、tab 切换、跳转详情 |
| 数据刷新/写入 | 可能 | ✅ | 下拉刷新拉数据、关注写状态 |
| 纯反馈（触觉/声音） | ❌ | ❌ | 长按震动、键盘按键 haptics |
| 纯观测（埋点/曝光上报） | ❌ | ❌（只写日志） | 点击上报、IntersectionObserver 曝光 |
| 瞬态 UI（自动消失） | ✅→消失 | ❌ | toast/snackbar/ripple/刷新 spinner |

**关键命题**：「交互前后 UI/数据无变化」是**常见且合理**的行为类别，不等于「交互未发生」。
判定交互是否发生靠**事件回执**（因果链的输入侧证据），判定还原度靠**变化类别一致性**（输出侧），
二者不可互相替代（与 honest-delivery「不以『点了』为准」同款纪律）。

## 2. 定性分类（三维）

### 2.1 按手势机制（touch mechanics，参考 Material Design / Apple HIG）

单指点按（tap/double-tap/long-press）、单指移动（drag/swipe/fling/scroll/pan）、
双指（pinch/rotate/two-finger）、复合（long-press-drag/pick-up-and-move）、
非触屏（shake/voice/keyboard/hover/force-touch/predictive-back/edge-swipe）。
机制只描述「手指做了什么」，**不决定可评估性**——同一 tap 可以是导航、点赞、纯埋点或 no-op。

### 2.2 按目的（Material 三分类）

导航类（跳转/切 tab/缩放导航）、动作类（按钮/菜单/列表项操作）、变换类（缩放/旋转/重排）。

### 2.3 按效果通道（`behaviorClass`，本文核心枚举）

源码扫描 + 人工复核定性，每类须给 `file:line` 证据（handler/触发点/上报点）：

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
| `carousel` / `pager` / `onboarding` | 分页交互 | 逐次核对页面变化、顺序与返回位置 | 首次引导、手动轮播 |

> 一个组件可承载多类行为（如卡片：整卡 `navigation` + 点赞按钮 `ui-state` + 曝光 `tracking-only`）。
> S0 清单按**组件主行为**标 `behaviorClass`，多行为在 `behaviors[]` 子清单逐条列（见 §5）。

## 3. 可评估性矩阵（behaviorClass × 证据通道）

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
| `carousel` / `pager` / `onboarding` | 辅 | 辅 | ✅ 必需 | ✅ 必需 | — | **全程录屏 + 动作时间线**，逐步核对标题或其他页面锚点 |

\* `data-refresh` 的像素/DOM 可评估性取决于**是否换数据**：源端采样到不同 before/after 数据 → 可像素对照；
幂等（同数据）→ 像素/DOM 无差异是**预期**，改走录屏（spinner 瞬态）+ 事件回执（请求命中）通道。

**通道分级**：主通道（产出还原度分）/ 辅通道（佐证）/ 必需（因果链输入侧，缺则样本无效）/ 不可见（该通道对此类行为天然无效，不得据此判失败）。

## 4. 「无变化」的合法性：expected vs unexpected

| 情形 | 判定 | 处置 |
|---|---|---|
| **声明的 expected-no-change**（`data-refresh` 幂等 / `feedback-only` / `tracking-only` / `consumed-noop` / `round-trip`）+ 双端事件回执在位 | 合法，变化类别 = no-change | 判 `TRACKING_ONLY`（声明式无变化豁免伞口径），记录 `declaredClass`；不计 UI 变化分，验证触发/参数链路 |
| **未声明的双端无变化** | 无效样本 | `INVALID_NO_OBSERVABLE_CHANGE` 留分母，根因四分类（纯埋点未声明 / mock 不触发 / 点击无处理 / 上下文错位） |
| 源端有变化、目标端无 | 行为缺失缺陷 | `MISSING_INTERACTION_EFFECT`（迁移缺陷，非 N/A） |
| 源端无、目标端有 | 多余/意外行为 | `EXTRA_INTERACTION_EFFECT`（差异披露） |

**声明机制（与 tracking-only 同款，回执 gated）**：mock-set 夹具文档 `interactionEffect` 字段
取值 ∈ {`tracking-only`, `idempotent-refresh`, `feedback-only`, `consumed-noop`, `round-trip`}，
或 config `renderFidelity.g13.trackingOnly` 列表；**须双端事件回执佐证**，无回执的声明拒绝并留痕
（「空白不等于兜底」同款纪律：声明不等于事实）。`idempotent-refresh` 是 `data-refresh` 的幂等子声明。

## 5. 粒度适用与行为识别（card / component / floor / group / page）

S0 读源/目标源码时，按粒度识别行为并标 `behaviorClass`（证据 `file:line`）：

| 粒度 | 典型行为 | 识别要点 | 取证宿主 |
|---|---|---|---|
| **card** 卡片 | navigation（整卡点击）+ ui-state（点赞）+ tracking-only（曝光） | 整卡兜底 tap 不改内层分型；点赞/曝光在子元素 | 隔离宿主（component 级）；navigation 须页面上下文 |
| **component** 组件 | ui-state / feedback-only / consumed-noop | handler 是否写 state；catch 阻断；disabled | 隔离宿主 |
| **floor** 楼层 | data-refresh（楼层刷新）+ ui-state（签到/关注） | 楼层级请求 handler；跨组件 state | 隔离宿主或页面（看 effectScope） |
| **group** 组合 | data-refresh + navigation（组合内跳转） | 分发器 + 子组件行为聚合 | 页面上下文为主 |
| **page** 页面 | data-refresh（下拉/上拉）+ navigation（路由）+ transient（全局 toast） | 页面手势宿主 onPullDownRefresh/onReachBottom；页面 scroll-view；路由表 | **必须页面级**（完整页面录屏三段协议） |

规则：
1. `page-context`（effectScope）的行为**必须声明在页面级状态**，不得只在组件隔离宿主取证；
2. 组件标 `behaviorClass` 时，若含 `navigation`/页面手势 → 同时标 `effectScope=page-context`；
3. 多行为组件用 `behaviors[]` 子清单：`[{gesture, behaviorClass, effectScope, evidence}]`；
4. `display`/`passthrough`/`dispatcher` 组件不标 behaviorClass（无自身交互），但 dispatcher 须注明分发的子行为类别。

## 6. 源端线上数据采样纪律（interactive 组件）

**源端可以使用线上（真实网络）数据**——这是交互组件取证的优先路径（EVAL-06/08：交互前后数据在源端预览时验证并采集，冻结后目标回放同一份）。采样纪律：

1. **真实预览执行手势**：源端隔离宿主/页面用线上数据渲染 → 执行声明手势 → 旁路录制 before/after 两态的真实请求/响应；
2. **双态冻结**：before 态与 after 态各冻结一份 bundle（after 携带交互后真实数据身份）；目标端回放**同一份** before+after，禁异源配对；
3. **采样策略（按 behaviorClass）**：
   - `ui-state`：采样能触发状态翻转的数据（如未点赞态→点赞）；边界态（已点赞→取消）另采；
   - `data-refresh`：**必须采到「换数据」与「幂等」两种返回**——换数据态供像素/DOM 对照，幂等态供 no-change 类别核验；线上若只返回幂等，如实披露「未采到换数据态」，不伪造；
   - `navigation`：采样目标页真实数据（目标页对照）；
   - `tracking-only`/`feedback-only`：采样能触发上报/反馈的交互，录事件回执（无需 UI 换数据）；
   - `transient`：录屏覆盖瞬态出现/消失全过程（静态截图采不到）；
4. **采样不足如实披露**：线上数据无法覆盖的交互分支（如错误态/空态刷新）→ 合成兜底（synthetic 标注）或留 N/A，不缩分母、不冒充已采；
5. **采样代表性**：每类行为至少默认态 + 一个边界态；幂等态须有事件回执佐证「请求确实发出并命中」，否则不得声明 idempotent-refresh。

## 7. 采集通道决策（behaviorClass → 最小充分采集集）

双端预览时按组件交互标识（S0 `behaviorClass` + `effectScope`）决定采集：

| behaviorClass | 静态截图 | DOM 树 | 录屏 | before/after 四图 | 事件回执 | 埋点日志 |
|---|---|---|---|---|---|---|
| ui-state | ✅ | ✅ | 推荐 | ✅ | ✅ | — |
| data-refresh（换数据） | ✅ | ✅ | ✅ | ✅ | ✅ | — |
| data-refresh（幂等） | ✅ | ✅ | ✅ | ✅（预期同图） | ✅ | — |
| navigation | ✅ 目标页 | ✅ 目标页 | ✅ | ✅ | ✅ | — |
| feedback-only | ✅（基线） | ✅ | 推荐 | ✅（预期同图） | ✅ | — |
| tracking-only | ✅（基线） | ✅ | — | — | ✅ | ✅ |
| transient | ✅ 稳态 | ✅ | ✅ **必需** | ✅ | ✅ | — |
| consumed-noop | ✅ | ✅ | 推荐 | ✅（预期同图） | ✅ | — |
| round-trip | ✅ | ✅ | ✅ **必需** | ✅ | ✅ | — |

- 「预期同图」的行：after 与 before 一致是**预期类别**，靠事件回执 + 录屏佐证交互发生，不判 INVALID；
- 录屏必需类（transient/round-trip）：缺录屏 → 该通道 N/A 披露，不冒充已验证；
- 采集协议细节见 [live-capture-preparation.md](live-capture-preparation.md) §5.2/§5.3。

## 8. 报告披露要求

- 行为类别分布（behaviorClass × 粒度 × 双端），含 expected-no-change 声明清单与回执佐证状态；
- 每类行为的可评估通道与实测覆盖（哪些通道采到、哪些 N/A 及根因）；
- no-change 样本须显式区分「声明式合法 no-change」与「未声明无效样本」，不混算；
- 源端线上采样覆盖（换数据态/幂等态/边界态采到与否），合成兜底分列。
