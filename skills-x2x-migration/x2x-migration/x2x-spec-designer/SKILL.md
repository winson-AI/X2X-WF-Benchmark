---
name: x2x-spec-designer
description: 将源端证据和存量需求编译为 OpenSpec、任务及可回溯的差异提案。
---

# X2X 规格设计

规格按功能聚合场景。每项需求都能追溯到证据、源符号和预期业务结果。

```mermaid
flowchart TD
    A[原始需求] --> C{行为是否吻合}
    B[源端实测] --> C
    C -->|冲突| D[保留双份证据并等待决策]
    C -->|吻合| E[建立规格与依赖任务]
    E --> F{测试覆盖全部需求}
    F -->|否| G[补充验收场景]
    G --> F
    F -->|是| H[冻结 OpenSpec 与用例]
```

## Execution rules

1. Never infer requirements from the target implementation. Distinguish source defects, approved deltas, unknowns and platform limits. Stop or request a decision on conflicts as configured.
2. Produce proposal, specs/<capability>/spec, design and tasks. Treat status and checklist as host views. Slice vertically. Identify source, target, owners, boundaries, write sets and dependencies across UI, logic, integration and resources. Split headless services by interfaces and data responsibilities.
3. Freeze after Test Designer adds assertions. Require a justified change request with before/after hashes, affected closure, retest conditions and rollback. Start a new run for a new baseline. Never reuse old PASS results.
4. Declare [build groups](../x2x-migration-orchestrator/references/build-groups.md) for paths sharing a release artifact. Scope them per endpoint and keep independently deployed modules separate.
5. Use the [migration plan](../x2x-migration-orchestrator/references/planning.md) to trace each requirement to cases and ordered slices. Keep explicit human intent and observed behavior separate when they disagree. Return uncovered requirements and unresolved target decisions for review.

相关说明见[分片执行手册](references/slices.md)、[通用编排入口](../x2x-migration-orchestrator/SKILL.md)与[插件协议](../x2x-migration-orchestrator/references/protocol.md)。
