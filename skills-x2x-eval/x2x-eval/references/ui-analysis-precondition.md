# UI 分析汇总前置（S0 · 默认开工条件）

> 定位：x2x-eval 在跑任何 UI 还原度评估之前，必须先有**源端与目标端的 UI 分析汇总**
> 以及一份**跨端映射**。本文固定这三份产物的最低契约、交互分型判定标准、机器可读摘要
> 与门禁（`scripts/ui_analysis_gate.py`），并说明它们如何决定 mock 分母、采集分型与报告口径。
>
> 配套：[unit-escalation-triggers.md](unit-escalation-triggers.md)（单元粒度升层的
> 触发条件目录：S0 期机械枚举 group 候选与双端触发差对账）、
> [eval-precondition.md](eval-precondition.md)（S1–S9 前置设置链）、
> [mock-matrix.md](mock-matrix.md)（mock 轴系与采集分型）、
> [comparability-gate.md](comparability-gate.md)（可计分性门禁）、
> [honest-delivery.md](honest-delivery.md)（分母与 N/A 纪律）。

## 0. 为什么它是默认前置（不是可选材料）

UI 还原度评估的三个基本量都来自分析汇总，而不是临场判断：

| 评估要素 | 来源 | 没有分析汇总的后果 |
|---|---|---|
| **分母**：要评哪些组件/楼层/页面 | 组件清单 + 组合模式 + 页面模式 | 分母靠印象，漏评/重复评，覆盖率不可审计 |
| **采集分型**：哪些要 before/after 四图，哪些只截静态 | 交互分型（交互 / 无交互 / 透传 / 分发器） | 给静态展示件造交互样本，或把真交互件当静态件 |
| **差异归因**：哪些差异是设计确认的非等价 | 跨端映射 + 非等价清单 | 把已知引擎差异当迁移缺陷，或反过来漂白真实回归 |

因此，分析汇总缺失不是「材料不全」，而是**分母与口径未定**：此时启动采集与评分，
得到的数字无法解释，也不能与后续轮次比较。

## 1. 触发条件（何时必须先做分析汇总）

满足任一条件即适用：

- 第一次对某个源项目 × 目标项目组合做 UI 还原度评估；
- 迁移范围新增/删除了组件、楼层或页面；
- 目标端重构改变了组件目录、路由或事件代理方式；
- 上一轮报告中的分母、交互分型或映射被评审质疑。

已经存在**同一范围、同一代码基线**的分析汇总时可直接复用，但必须核对基线哈希
（源/目标工程 revision 或源码树摘要）；基线变化即重做受影响部分。

## 2. 三份产物（缺一不可）

### 2.1 源端 UI 分析汇总

| 部分 | 最低内容 |
|---|---|
| 组件清单 | 每个组件的 id、类型、交互分型、`file:line` 证据 |
| 组合模式 | 容器/分发器/楼层/横滑/瀑布/浮层等装配方式，附源码证据 |
| 页面模式 | 页面骨架（层栈）、条件分支、数据流、事件链路 |
| 范围账 | 哪些组件在本次评估范围内；范围外组件逐条给原因 |

### 2.2 目标端 UI 分析汇总

与源端**同一套分类法**（组件类型、交互分型、组合/页面模式），便于逐项对照；
额外记录目标容器的能力差异（如不暴露文本节点、无真实播放器、动画通道限制）。
不允许源端按一套标准、目标端按另一套标准，否则跨端对照不成立。

### 2.3 跨端映射

逐源组件给出目标对应物与迁移方式：

| 方式 | 含义 | 评估含义 |
|---|---|---|
| `direct` 直迁 | 同职责重写/平移 | 应逐像素/逐结构对照 |
| `merge` 合并 | 多个源组件收敛为一个（常见 V1/V2 合一） | 目标一个单元对应多个源单元，分母按源组件计 |
| `split` 拆分 | 一个源组件拆成多个目标组件/伴生模块 | 目标多个单元对应一个源单元，需组合后对照 |
| `inline` 内联 | 源组件消解为目标模板分支或 VM 字段 | 按宿主渲染结果对照，并披露内联口径 |
| `dissolve` 消解 | 由原生节点/页面层/其他机制替代 | 无组件对应物；按行为/页面证据评估，不强行组件对照 |
| `rename` 改名 | 同职责不同名 | 正常对照 |
| `missing` 缺失 | 目标端未实现 | 记缺口，留分母，不伪装成 N/A 通过 |

每条映射附 `reason` 与源码证据；**非等价项**（引擎近似、能力缺失、设计确认差异）
单列清单，报告中作为已知差异披露，不计为回归，也不得反过来掩盖真实回归。

## 3. 交互分型判定标准

分型只看**组件自身**是否处理用户输入，不把父级兜底点击算进来。

| 分型 | 判定 | 证据要求 |
|---|---|---|
| `interactive` 交互 | 自身绑定用户事件（tap/touch/scroll/refresh/input/change…）并有处理逻辑；或作为转发容器，把子组件的用户事件 `triggerEvent` 给父级 | 模板事件 + 逻辑 handler 的 `file:line` |
| `display` 无交互 | 纯展示/纯布局，自身无用户事件处理 | 全文件无事件绑定/处理的证据 |
| `passthrough` 透传 | 只声明事件 props，自身零处理；交互取决于调用方 | 声明位置 + 无处理逻辑证据（计入无交互的弱化形态，单独标注） |
| `dispatcher` 分发器 | 仅按数据字段映射子组件，无自身交互 | 分发逻辑 `file:line` |

边界规则（必须按此判定，避免逐轮重掷）：

1. **外层兜底点击不改变内层分型**：纯展示卡被外层容器统一 `tap` 兜底时，卡片仍是
   `display`，但必须在清单中注明兜底路径。
2. **定时器/生命周期驱动的浮层是 `display`**：自动关闭、自动轮播（无手势/点击）不算交互。
3. **事件转发容器是 `interactive`**：转发的事件源是用户输入，即使自身模板无事件绑定。
4. **轮播**：只有自动播放 → `display`；带手势滑动或点击热区 → `interactive`。
5. **WebView/视频类**：有滚动/播放/错误回调等用户或系统事件 → `interactive`，并标注事件子类。

判定必须来自**源码扫描 + 人工复核**：脚本化提取模板事件绑定与 `triggerEvent` 调用，
再逐文件核对 handler 是否真实存在；不允许只凭组件名或文档描述分型。

### 3.0 behaviorClass：交互行为定性分类（interaction-behavior-taxonomy-v1）

`interactivity` 回答「有没有交互」，`behaviorClass` 回答「交互的**效果性质**」，决定取哪些证据通道。
完整定义、可评估性矩阵与「无变化」合法性见
[interaction-behavior-taxonomy.md](interaction-behavior-taxonomy.md)。枚举：

`behaviorClass ∈ {ui-state, data-refresh, navigation, feedback-only, tracking-only, transient, consumed-noop, round-trip}`

- `interactive` 组件**应**标 `behaviorClass`（主行为）；多行为组件用 `behaviors[]` 子清单逐条
  `[{gesture, behaviorClass, effectScope, evidence}]`；
- 缺失不阻断 S0（既有摘要兼容，A3c 记「未分型」披露）；非法值 BLOCK；
- `display`/`passthrough`/`dispatcher` 不标 behaviorClass（无自身交互），dispatcher 注明分发的子行为类别；
- 含 `navigation`/页面手势的行为须同时标 `effectScope=page-context`（§3.1）。

**粒度行为识别**（card/component/floor/group/page 均须识别，证据 `file:line`）：
card（整卡 navigation + 子元素 ui-state/tracking-only）、component（ui-state/feedback-only/consumed-noop）、
floor（data-refresh/ui-state）、group（data-refresh/navigation 聚合）、page（页面手势宿主
onPullDownRefresh/onReachBottom、路由、全局 transient——**必须页面级取证**）。
粒度×行为×取证宿主对照表见 taxonomy §5。

### 3.1 effectScope：交互组件的效果边界（interaction-effect-v1）

`interactive` 组件须进一步给出效果边界，决定**交互取证走组件隔离宿主还是页面上下文**：

| effectScope | 判定（满足其一即 page-context） | 证据要求 |
|---|---|---|
| `component` 组件级 | handler 在组件代码内 ∧ 状态变化在组件自身 state ∧ 源端 after 差异区域 ⊆ 组件 bounds ∧ 数据请求在组件作用域 | handler `file:line` |
| `page-context` 页面上下文 | ① 导航/跳转（navigateTo/redirectTo/switchTab、路由表）；② 页面手势宿主（onPullDownRefresh/onReachBottom、页面 scroll-view）；③ 置顶/回顶/滚动位置（挂页面的 scrollTo/滚动监听）；④ 跨楼层联动（事件总线/store 改多个楼层 state）；⑤ 全屏弹层/分享面板/action sheet（页面级 overlay 挂载）；⑥ 输入聚焦弹键盘（视口调整）；⑦ 吸顶/悬浮跟随滚动（sticky）；⑧ 加载更多（分页 handler 在页面作用域、追加区域在组件外） | 触发/挂载点 `file:line`（`effectEvidence`） |

规则：
1. `page-context` 交互**必须声明在页面级状态**上（走页面启动模板、完整页面录屏三段协议），
   不得只在组件隔离宿主里取证——组件裁剪永远看不到页面级效果；
2. `component` 声明但源端 Δ=0 且 after 差异区域超出组件 bounds → 疑似误分型，
   retake-plan 给「转页面级重测」动作（无效样本根因四分类之一）；
3. 缺失 effectScope 不阻断 S0（既有摘要兼容，A3b 记「未分型按 component 兜底」），
   非法值 BLOCK；`page-context` 缺 `effectEvidence(file:line)` BLOCK。

## 4. 机器可读摘要与门禁

分析报告可以是 markdown/html，但必须同时产出一份**机器可读摘要**供门禁消费。
建议路径由配置声明（默认 `mock-set/ui-analysis-summary.json`）：

```jsonc
{
  "source": {
    "project": "<source-project>",
    "revision": "<commit-or-tree-sha>",
    "report": "docs/analysis/report.html",
    "components": [
      {"id": "CardA", "kind": "card", "interactivity": "interactive",
       "effectScope": "component", "behaviorClass": "ui-state",
       "behaviors": [{"gesture": "tap-like", "behaviorClass": "ui-state", "effectScope": "component", "evidence": "src/cards/CardA/index.tsx:88"}],
       "evidence": ["src/cards/CardA/index.tsx:12", "src/cards/CardA/index.tsx:88"]}
    ],
    "patterns": [{"id": "P1", "name": "data-driven card dispatch",
                  "evidence": ["src/feeds/FeedsItem.tsx:20"]}],
    "pages": [{"id": "page-home", "skeleton": ["header", "content", "overlay"],
               "branches": ["tab=follow", "tab=recommend"],
               "eventChain": ["tap card -> open detail"]}]
  },
  "target": { /* project / revision / report / components / patterns / pages 与 source 同构 */ },
  "mapping": [
    {"source": "CardA", "target": "CardA", "method": "direct",
     "reason": "同名同职责", "nonEquivalent": false}
  ],
  "scope": {
    "inScope": ["CardA"],
    "outOfScope": [{"id": "LegacyWidget", "reason": "已下线，不在迁移范围"}]
  }
}
```

枚举：`kind ∈ {component, card, floor, page, non-component}`；
`interactivity ∈ {interactive, display, passthrough, dispatcher}`；
`effectScope ∈ {component, page-context}`（仅 interactive 组件；缺失按 component 兜底披露）；
`behaviorClass ∈ {ui-state, data-refresh, navigation, feedback-only, tracking-only, transient, consumed-noop, round-trip}`
（仅 interactive 组件主行为；缺失记未分型披露，非法 BLOCK；多行为见 `behaviors[]`）；
`method ∈ {direct, merge, split, inline, dissolve, rename, missing}`。

门禁：

```bash
python3 scripts/ui_analysis_gate.py --config eval-config.json \
    --out receipts/ui-analysis-gate.json
# 退出码 0=PASS / 2=BLOCKED / 1=运行错误
python3 scripts/ui_analysis_gate.py --self-test
```

| 检查 | 判据 |
|---|---|
| A1 | 摘要存在且可解析 |
| A2 | 源/目标各有组件清单（≥ `minComponents`） |
| A3 | 组件 id 唯一；kind/interactivity 合法；证据含 `file:line` |
| A3b | interactive 组件 effectScope 分型账（缺失不阻断，按 component 兜底披露；page-context 缺 effectEvidence BLOCK） |
| A3c | interactive 组件 behaviorClass 分型账（缺失不阻断记未分型；非法值 BLOCK；见 interaction-behavior-taxonomy.md） |
| A4 | 映射非空；source 在源清单、target 在目标清单；method 合法；target=null 仅限 dissolve/missing 且有 reason |
| A5 | 源/目标各有页面模式；每页有 skeleton 与 eventChain |
| A6 | 源/目标各有组合模式（可配置关闭） |
| A7 | `inScope ∪ outOfScope == 源组件全集`；不重叠；范围外须有 reason |
| A8 | 每个 in-scope 源组件都有映射 |
| A9 | （可选）引用的报告文件存在 |

`verdict=BLOCKED` 的语义：**分母/交互分型/映射未定，不得启动采集与评分**。
`enabled:false` 是显式可审计豁免（写清原因），不是「没配就算过」。

## 5. 分析汇总 → 评估实施（映射关系）

1. **组件清单 → fixture 分母**：每个 in-scope 组件至少一个 default 场景；
   分支/边界态由数据契约与源码条件派生（见 [mock-matrix.md](mock-matrix.md)）。
   范围外组件保留在报告分母中，逐条给原因，不静默消失。
2. **交互分型 → 采集协议**：`interactive` 必须 before/after 四图 + 事件回执 + 双树；
   `display` 采静态稳定截图 + 树即可；把静态展示件标成「交互验证样本」属口径错误
   （见 [render-fidelity-and-interaction-sample-gates.md](render-fidelity-and-interaction-sample-gates.md)）。
2b. **behaviorClass → 证据通道**：按行为性质决定最小充分采集集（ui-state→像素+DOM；data-refresh 换数据→像素+DOM、
   幂等→录屏+回执；navigation→目标页对照；tracking-only→埋点日志；transient/round-trip→录屏必需；
   feedback-only/consumed-noop→事件回执+声明）。矩阵见
   [interaction-behavior-taxonomy.md](interaction-behavior-taxonomy.md) §3/§7，采集执行见
   [live-capture-preparation.md](live-capture-preparation.md) §5.3。
3. **组合模式 → 楼层单元**：容器/分发器/楼层模式决定楼层组合与边缘对齐规格。
4. **页面模式 → 页面级状态**：页面骨架、条件分支、数据流决定 page 粒度的状态矩阵。
5. **跨端映射 → 对照与豁免**：`merge/split` 决定多对多组合后对照；`dissolve` 说明为何
   无组件对照；`nonEquivalent` 项进入「已知差异」清单，不参与回归计分。

## 6. 与前置链的关系

- 本文是 [eval-precondition.md](eval-precondition.md) 的 **S0**，位于 S1（设备角色）之前：
  先确定「评什么、怎么分型、差在哪里算已知」，再谈设备/冻结/注入/起点。
- S0 通过 ≠ UI 已还原；它只证明分母与口径有据可查。
- 目标源码门槛（G1–G11+G7b）、起点校准（P0/P0.5）、可计分性门禁各自独立，均不能替代 S0。

## 7. 报告披露要求

- 分母：源/目标组件数、in-scope / out-of-scope 数、映射覆盖率；
- 交互分型分布（交互 / 无交互 / 透传 / 分发器）；
- **行为类别分布**（behaviorClass × 粒度 × 双端）+ expected-no-change 声明清单与回执佐证状态；
- **源端线上采样覆盖**（换数据态 / 幂等态 / 边界态采到与否，合成兜底分列；见 taxonomy §6）；
- 组合模式与页面模式清单（可折叠）；
- 非等价清单与豁免依据；
- 分析基线（源/目标 revision 或源码树摘要）与生成时间。

## 8. 检查清单

- [ ] 源/目标分析使用同一套分类法与分型标准。
- [ ] 每个分型都有 `file:line` 证据，不是凭组件名猜测。
- [ ] 每个 in-scope 源组件都有映射或范围外原因。
- [ ] `merge/split/dissolve` 的对照口径已写明，未强行一对一。
- [ ] 非等价项单列，未混入回归分子/分母。
- [ ] 摘要通过 `ui_analysis_gate.py`（A1–A9），回执已落盘。
- [ ] 基线 revision/树摘要已记录；基线变化时重做受影响部分。
