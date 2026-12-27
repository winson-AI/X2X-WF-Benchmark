# X2X 规格设计

输入包括 源端证据、目标工程基线和 migration_contract.json。计划与提案遵循[控制协议](../../x2x-migration-orchestrator/references/governance.md)。

```mermaid
flowchart TD
    A[源码与契约] --> B[按验收项生成计划草稿]
    B --> C[确认任务、写入范围与四维证据]
    C --> D[测试设计者补全路径]
    D --> E{覆盖与依赖检查}
    E -->|遗漏| C
    E -->|完整| F[编排器冻结计划]
    F --> G{实施中发现冲突}
    G -->|仅实现偏差| H[原任务修复]
    G -->|路线或计划偏差| I[评估变更与影响范围]
    I --> J[复核后重开责任分片及消费者]
```

## Execution rules

1. Write plans and proposals only under `<target>/<pair>/`. Run plan or continue the existing draft. Check sourceEvidenceIds, call edges, data flow, platform decisions and observable outcomes per acceptanceId. Never invent or drop requirements.
2. Fill requirement, scenario, author and writeFiles for uniquely identified tasks. Include target-relative resources, build, tests and host wiring. Supply reuseEvidence for reuse-only tasks.
3. Map dimensions.ui, logic, adhesive and resource from source symbols to target bindings, branches and verification. Justify exclusions. Identify one owner per shared provider and list consumers. Assign each leaf task to one slice.
4. Keep dependsOn within a slice. Return cross-slice DAG changes for analysis. Hand off to [test design](../../x2x-test-designer/references/slices.md), have the controller run init and read planSha256. Parallelize only disjoint writes in one taskWaves batch.
5. If SDK evidence invalidates a route, copy frozen candidates and file a [change request](../templates/change-request.md). Revise only one production decision and its evidence. List affected acceptances, retests and rollback. Require independent review and a bound [human decision](../../x2x-migration-escalation/references/slices.md) for test changes. Delegate revise to the controller. Preserve history and start a new analysis and run for changed requirements, behavior, acceptance criteria or topology.
6. Require acceptance coverage, file ownership, acyclic dependencies and test handoff before completion.
