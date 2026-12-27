---
name: x2x-capability-mapper
description: 将源端行为、资源和接口映射到目标能力，按项目版本和运行证据选择复用、适配或报告缺口。
---

# X2X 能力映射

能力记录把源符号、资源和业务行为与目标实现关联起来，证据等级反映当前验证进度。

```mermaid
flowchart TD
    A[源行为、输入与目标盘点] --> P{建项与复用条件明确}
    P -->|否| Q[补齐建项方案、候选或保护范围]
    Q --> A
    P -->|是| B{目标已有等价能力}
    B -->|是| C[复用并绑定测试]
    B -->|否| D{候选接口可核验}
    D -->|是| E[适配差异并加边界用例]
    D -->|否| F{可按约束新增实现}
    F -->|是| J[明确生产写集、依赖与回归]
    J --> G
    F -->|否| K[记录能力缺口并请求决策]
    C --> G[双端回放]
    E --> G
    G --> H{逻辑和可见结果一致}
    H -->|否| D
    H -->|是| I[独立审计]
```

## Execution rules

1. Map every case to source symbols, original assets, existing target implementations and evidence using the routed contract. Distinguish a documented candidate, a verified SDK signature, a build, a runtime observation and verified parity.
2. Compare units, defaults, disabled states, callback order, accessibility and gestures. Trace images and icons to their variants. Verify API fields, authentication, errors, cancellation and retries.
3. Record the result in the implementation ledger and audit evidence. Escalate unresolved capabilities to [the decision owner](../x2x-migration-escalation/SKILL.md). Never close gaps with placeholders, empty implementations or simulated success.
4. Before generation, check the [migration plan](../x2x-migration-orchestrator/references/planning.md) against the actual target. Record the bootstrap approach for an empty workspace, distinguish scaffolding from existing production features, and verify proposed reuse with symbol, consumer and regression evidence.

相关说明见[分片执行手册](../x2x-migration-orchestrator/references/slices.md)、[通用编排入口](../x2x-migration-orchestrator/SKILL.md)与[插件协议](../x2x-migration-orchestrator/references/protocol.md)。
