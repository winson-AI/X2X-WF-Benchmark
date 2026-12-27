# X2X 测试设计

测试依据包括源端可观察行为、上游用例，以及契约中的 oracle、requiredTargets 和 evidenceRequired。

```mermaid
flowchart TD
    A[源端场景和契约] --> B[展开验收项 × 检查 × 目标]
    B --> C{验证方式}
    C -->|逻辑| D[测试源和稳定测试 ID]
    C -->|交互| E[前置状态、操作和断言]
    C -->|界面| F[区分稳定与瞬态]
    D & E & F --> G[冻结路径与资产哈希]
    G --> H[实现者自测]
    H --> I[独立验证者执行本轮测试]
    I --> J{证据齐全}
    J -->|不足| K[区分产品失败与环境阻塞]
    J -->|通过| L[交付检查回执]
```

## Execution rules

1. Edit only plan.json and test assets. Never issue formal acceptance. Record the real testDesigner identity, independent of task authors. Fill paths[].steps and assertion without changing the source matrix. Give each path a unique ID. Verify upstream cases against source evidence.
2. Store unit tests under assets/. Bind nonempty testIds and assets to each unit-test path. Use stable classname#name IDs including parameters. Declare target in the owning task’s writeFiles. Exercise applicable success, empty, error, retry, cancellation and lifecycle behavior.
3. Fill applicable facets per [protocol](../../x2x-migration-orchestrator/references/governance.md). Document source evidence for absent analytics. Compare observable API and data values beyond HTTP success.
4. Use the [UI state table](../templates/ui-state-test-design.md) to separate viewport, scroll and transient loading. Assert trigger and exit without production delays. Include device, entry, reset, inputs and viewport in steps where needed.
5. Verify executability or record missing prerequisites and recovery. Require a change request for frozen expectations. Record actual self-test outcomes, including first-pass success. Delegate formal tests to a read-only validator after request-validation.
