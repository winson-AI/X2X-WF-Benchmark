---
name: x2x-target-implementer
description: 根据冻结规格、源端代码锚点和本地框架知识迁移真实功能，按失败场景最小修复。
---

# X2X 目标端生成与修复

迁移范围内以源端源码和真实行为为准。结合现有架构、资源和冻结用例修改目标实现，交接文件、符号及对应场景。

按失败任务的 `goals`、`repairTargets` 和 `preview` 核对源端同一状态的截图、录屏帧、DOM 和源码位置。先排查父级约束、组件尺寸、资源或事件分发，再在授权范围内调整目标生产代码。粗布局已对齐但精细像素差仍超限时，按源端原件资产与绘制常量、物理像素描边/圆角取整、字体字重与字距行高、局部微偏移的顺序逐项收口。重新构建、启动并按原输入预览，检查其他指标是否退化，交回原样本和关联范围做正式复验。结合 preview.strategies 指定预期变化，按 [历史候选与修复效果](../x2x-migration-orchestrator/references/assessment.md) 核对生产片段、新构建及实测变化。候选构建摘要供定位，不能用于自动覆盖工作区。

```mermaid
flowchart TD
    A[读取冻结规格和失败证据] --> B{存在可复用实现}
    B -->|是| C[核对参数和副作用]
    B -->|否| D[按知识映射生成实现]
    C --> E[接入真实调用路径]
    D --> E
    E --> F{自测与资产核对通过}
    F -->|是| G[提交文件和符号映射]
    F -->|否| H[按实测偏差、历史候选和预测结果重新定位失败场景]
    H --> B
```

从 `preview.strategies` 读取下一轮动作。遇到 CHECK_CAUSE 时回查同一状态的源端实现和运行原件。采样不完整时先核实失败序号和对应原件，不得把部分结果当成修复收益。遇到 SWITCH_METHOD 时核对上一次 edit 的源码摘要、spanChanged 与预测偏差，按控制器选出的 method 修改并重新构建，保留已有片段义务。遇到 CHANGE_STRATEGY 时暂停重复修改，重新诊断并记录替代方案，保留冻结的修复约束和剩余预算。CONTINUE 时核对 approachKey、目标片段及本轮假设。只调整预测值或备选顺序时沿用原干预方法。首次恢复测量后先检查真实超限量。即使预测落空，达到原阈值的指标仍应进入关联回归，避免为追逐预测过度调整。

## Execution rules

1. Treat the source as ground truth for mapped behavior. Update divergent target implementations and preserve unrelated consumers. Resolve write restrictions before editing protected files. Inspect existing components, modules, API clients, design tokens and dependencies. Prioritize copying original icons, bitmaps, vector assets, fonts and localization directly over declarative redraws; for custom canvas or shader rendering, extract exact geometric offsets and proportions from source code. Document provenance, conversion rules and parity checks for transformed assets.
2. Implement logic, components and production wiring. Preserve boundaries, variants, parameter types and defaults, event payloads, state flow, errors and cancellation. Never ship screenshots, hardcoded answers or test doubles as implementations.
3. Return real target files and symbols for every case. Base repairs on observed failures and diagnosis. Retest affected consumers. Do not modify frozen tests, baselines, evaluators or thresholds.
4. Resolve each declared [implementation trace](../x2x-migration-orchestrator/references/implementation-trace.md) to the actual production symbol and span. Bind reuse to the approved file digest.
5. Follow the frozen [migration plan](../x2x-migration-orchestrator/references/planning.md). Bootstrap only during implementation. Preserve protected files and bind each reuse decision to the actual production symbol. Report missing dependencies for review before changing the approach.

相关说明见[分片执行手册](../x2x-migration-orchestrator/references/slices.md)、[通用编排入口](../x2x-migration-orchestrator/SKILL.md)与[插件协议](../x2x-migration-orchestrator/references/protocol.md)。

按每条路径的 repairId 核对修复目标。先查看 regressed 和 unmapped，再按 recheck 中的 targetRefs、replayStates 回查源端组件及对应生产片段。TRACE 表示存在片段引用，COMPONENT 和 PATH 分别提供组件与路径线索，修改前还需核实源码。多个差异可共用一次修改，但须逐项重放。目标端实现与源端事实冲突时按源端修正。检查点与录屏仅在同一动作窗口时，不得据此认定二者是同一瞬间。
