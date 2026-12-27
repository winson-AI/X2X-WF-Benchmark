# 单元升层触发条件（unit escalation triggers）

> 定位：S0 UI 分析期决定**验证单元粒度**（component → group → floor → page）的机械判据。
> "隔离探针渲染空白/低信息"往往不是组件坏了，而是它的**渲染前提在父上下文里**——
> 本目录把"什么时候必须升层"从经验变成可枚举的代码信号。
> 配套：[interaction-behavior-taxonomy.md](interaction-behavior-taxonomy.md)（effectScope/behaviorClass 分型）、
> [video-channel-transient-protocol.md](video-channel-transient-protocol.md) §6（group 原则与实现注记）、
> [ui-analysis-precondition.md](ui-analysis-precondition.md)（S0 分型账）、
> [comparability-gate.md](comparability-gate.md)（group 态门禁口径，unitFactor 0.8）。

## 0. 适用范围

组件依赖父容器、兄弟节点或宿主状态时，先确认能否独立还原上下文，再决定使用组合或页面取证。

## 1. 触发条件目录（T1–T7）

| # | 触发条件 | 代码信号（检测模式） | 升层动作 | 证据要求 |
|---|---|---|---|---|
| **T1 父 store 依赖** | 组件读业务字段但隔离宿主的默认 store 为空 | `props.store` 数据流 + 业务字段读取（组件读 `store.<field>`，而隔离宿主只给 Default 值） | component → **group**（真实父容器渲染）；无法组合时隔离注入 + 披露「模拟父上下文」 | 注入须列字段清单与来源；group 级不需要注入 |
| **T2 KV 副作用（频控/一次性）** | 可见性/频率由本地存储控制 | `KVStore.getString/putString/removeItem` / `setStorageSync/getStorageSync/removeStorageSync`，键值带日期或一次性标记 | 隔离级：探针宿主启动时**预清 KV**（每次冷触发归零）；组合级让频控真实发生 | KV 键名 + 语义（每日限次/一次性）记录在 fixture note |
| **T3 自隐藏/动画定时器** | 瞬态生命周期（出现→定时消失）或循环动画 | `setTimeout(() => set*Visible(false), ms)` / `setInterval` / lottie `autoPlay loop` | **双通道**：静态 freeze/定时器拉长 + 录屏通道生产典型值（`__videoMode=1` 双模式，见 video 协议 §3） | 录屏窗 ≥ 生命周期 2 倍；`TRANSIENT_*` 判定入 B.3.2 |
| **T4 模块级一次性标志** | 模块加载后首访标记 | 模块级 `let flag = false` 且组件内赋 true | N 段录屏/采集用**冷触发**（force-stop 宿主，模块重载） | 每段独立（标志归零在段协议里，非可选项） |
| **T5 父/兄弟布局锚定** | 定位由父元素测量或页面层布局计算驱动 | `onLayoutChildViews` / 父元素 ref 测量 / 页面层 popover 布局计算（`xxxPopLayout()` 在页面文件） | component → **group**（父容器提供锚定）；探针近似定位须披露偏移来源 | group 级布局来自真实父元素；隔离级记录近似偏移量 |
| **T6 effectScope 超界** | 交互效果超出组件渲染区（taxonomy §5） | 交互 handler 触发页面级行为（路由/页面手势/跨楼层联动/全屏弹层） | → **page**（完整页面录屏三段协议） | S0 交互分型带 effectScope；A3b 机检 |
| **T7 兄弟联动** | 可见性由兄弟组件状态驱动 | 父组件把兄弟 state 作为 props 传入（如 `visible={dropdownVisible()}` 来自父交互态） | component → **group**（兄弟组合渲染） | 组合态覆盖联动分支；隔离级单测各分支 |

## 2. 升层路径与两档证据

```
component ──T1/T5/T7──▶ group（父容器 ⊕ 依赖子组件，生产同款组合）
           ──T6──────▶ page（effectScope 页面级）
           ──T2/T3/T4▶ 保留 component + 采集协议适配（KV 预清 / 双模式定时器 / 冷触发）
group ──────更粗粒度──▶ floor / page（组合本身是楼层或页面形态时）
```

**两档证据并留（group 的核心纪律）**：隔离级 N/A/低信息 ≠ 失败——升 group 级重测，
group 级可比则披露"组合态可比、隔离态留 N/A（依赖注入不可比）"。
**归因粒度换覆盖**的权衡须在报告明示（B 区静态通道对账列）。

实现注记：mock-set fixture `unit='group'`；两端探针宿主 `unit === 'group'` 分支
渲染生产同款组合；主体框门 unitFactor group=0.8；报告单元四桶已有 group 桶。

## 3. 双端触发差对账（本身就是 parity 发现）

**同一触发条件扫描在双端的命中差异 = 行为差异清单**，S0 期产出、随分数披露：

| 对账形态 | 语义 | 处置 |
|---|---|---|
| 源端命中 T2/T3/T4、目标端**零命中** | 频控/一次性/瞬态生命周期**未迁移**（目标端组件退化为纯展示） | 录屏通道 `TRANSIENT_ONE_SIDED` 核验；功能/行为差异清单披露；不因目标端"能渲染"判等价 |
| 双端命中但参数不同（定时器时长/频控阈值） | 行为参数漂移 | 录屏 `TRANSIENT_DURATION_MISMATCH` / Δduration 定位 |
| 双端同命中 | 前提对齐，按 T1–T7 动作升层后正常评估 | — |

## 4. 检测配方（S0 机检枚举）

S0 分析期对两端组件目录跑同一组模式（code graph 查询或等价 grep），
产出「升层候选清单 + 双端触发差对账表」并入 ui-analysis 汇总：

```
T1: 组件文件内 store 业务字段读取 − 隔离宿主注入清单      → 注入缺口
T2: KV API 调用点（get/put/remove + 键名）              → 频控/一次性位点
T3: setTimeout(hide)/setInterval/lottie autoPlay         → 瞬态/动画位点
T4: 模块级可变 let + 组件内赋值                          → 一次性标志
T5: onLayoutChildViews / 页面层 *PopLayout 计算           → 布局锚定位点
T6: 交互 handler → 页面 API（路由/滚动/手势宿主）          → effectScope 超界
T7: 父组件传入的兄弟 state props                        → 联动位点
```

每条命中记录：组件 / 触发号 / 证据行（文件:行）/ 建议动作（升层 or 协议适配）。
清单进入 mock 分型（group fixture 候选）与采集计划（瞬态录屏候选），
**不落地为清单的命中不构成覆盖**（分母纪律同 EVAL-14）。

## 5. 与既有契约的分工

- **taxonomy**：行为分类（behaviorClass）决定证据通道；本目录决定**单元粒度**——
  两者正交（transient 组件可以是 component 粒度 + 录屏通道；也可以升 group）。
- **video-channel-transient-protocol §6**：group 原则与双通道披露的实现细节。
- **comparability-gate**：group 态的门禁口径（unitFactor/主体框）与 N/A 纪律。
- **不可比项**：先检查 T1–T7，再决定升层、适配或披露阻塞。
