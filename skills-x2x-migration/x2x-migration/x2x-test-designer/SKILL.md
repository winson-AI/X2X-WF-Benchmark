---
name: x2x-test-designer
description: 从存量测试和源端行为设计独立、可重放的逻辑测试、接口测试与 UI 场景，先于生成冻结预期。
---

# X2X 测试设计

测试清单区分用户已有断言与根据源行为推导的断言，覆盖正常、边界和失败路径。

```mermaid
flowchart TD
    A[按功能盘点原有用例] --> B{覆盖关键路径}
    B -->|否| C[补充边界和失败用例]
    B -->|是| D[绑定输入与断言]
    C --> D
    D --> E[源端执行]
    E --> F{预期与实测吻合}
    F -->|否| G[提交冲突]
    F -->|是| H[冻结独立预期]
```

## Execution rules

1. Reuse existing tests and oracles. Mark derived cases and cite source behavior. Fix seeds, clocks, locale, account role, network responses and initial state. Never derive answers from the target under test.
2. Cover applicable success, boundary and error branches. Check defaults, nulls, enums, serialization, pagination, concurrency, retry, cancellation, lifecycle and side-effect order. Bind media and component identity to state.
3. Provide independent expectations, inputs, actions and evidence channels for every scenario. Run the source first and retain both sides of a conflict. Allow an initial pass before implementation. Keep author checks separate from independent verification.
4. Reconcile source candidates with covered actions. Freeze distinct inputs, recorder windows and independent business expectations for applicable paths. Keep a separate ID for each test strategy. See [evidence and replay](../x2x-migration-orchestrator/references/evidence.md).
5. Bind reviewed samples to exact inputs and preflight both endpoints. Review boundary suggestions separately. Freeze before and after field assertions independently of the target. See [verification rules](../x2x-migration-orchestrator/references/scenario-inputs.md).
6. Review [assertion sources and duplicate cases](../x2x-migration-orchestrator/references/case-quality.md) before freezing. Resolve unverified expectations and preserve independent replay paths.
7. Freeze [step checks](../x2x-migration-orchestrator/references/action-evidence.md) for stateful paths and [probe ownership](../x2x-migration-orchestrator/references/observation-sources.md) for independent measurements. Declare equivalence only for deterministic business observations.
8. Complete the [migration plan](../x2x-migration-orchestrator/references/planning.md) with independent expectations and inputs. Exercise all affected consumers. Keep projected checks bound to their original cases and verify each path independently even when steps share a command.

相关说明见[分片执行手册](references/slices.md)、[通用编排入口](../x2x-migration-orchestrator/SKILL.md)与[插件协议](../x2x-migration-orchestrator/references/protocol.md)。
