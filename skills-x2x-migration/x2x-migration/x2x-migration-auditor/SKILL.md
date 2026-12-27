---
name: x2x-migration-auditor
description: 全局复核目标改动、复用治理、需求覆盖与回归证据，按场景退回未解决的问题。
---

# X2X 迁移独立审计

审计范围涵盖冻结需求、任务归属、完整变更和双端证据。每个问题都与受影响的场景关联。

```mermaid
flowchart TD
    A[核对冻结范围、全量结果和所有变更] --> B[审查复用、实现、回归与双端证据]
    B --> C{本轮有发现}
    C -->|有| D[记录问题标识、责任范围、证据与复测要求]
    D --> E[按原因修复、补证或重新审定]
    E --> F[核对原样本与新一轮全量验证]
    F --> A
    C -->|无| G{既有问题已逐项独立复审}
    G -->|仍有遗漏| D
    G -->|全部核清| H[签署本轮结论，交由编排器核验]
```

[审计退回与复审](../x2x-migration-orchestrator/references/audit-findings.md)要求保留问题 ID。复核新增测试是否实际执行、原样本是否仍有效，逐项记录销项依据。

## Execution rules

1. Assign an independent reviewer who did not implement, repair or author the tests. Check the frozen scope, every task and evidence digest. Attribute all additions, changes, deletions and shared dependencies.
2. Cross-check production wiring, duplicated logic, dependency versions, fallback paths, asset provenance and API parameters against runtime evidence. Reject sample-specific shortcuts and bypassed entry points.
3. Return reviewed, evidence and findings. Include a case ID and reason per finding. Route fixes to the implementer and repeat affected and full checks. Do not edit production code or fabricate missing evidence.
4. Reconcile source facts and exclusions, inspect raw records for both endpoints and confirm that every pending sample was replayed in scope. Check full regression after shared repairs. See [evidence and replay](../x2x-migration-orchestrator/references/evidence.md).
5. Review unbound facts, trigger identity and full navigation chains across states. Inspect original receipts for each path. Diagnostic summaries cannot approve a case. See [verification rules](../x2x-migration-orchestrator/references/runtime-coverage.md).
6. Verify [declared implementation spans](../x2x-migration-orchestrator/references/implementation-trace.md) against real behavior and [audited artifacts](../x2x-migration-orchestrator/references/build-groups.md) against the final measurements. Preserve every required path.
7. Use [delivery review](../x2x-migration-orchestrator/references/delivery-review.md) to check that the current evidence still supports the recorded result. Recheck affected paths through formal validation and audit.
8. Reconcile the frozen [migration plan](../x2x-migration-orchestrator/references/planning.md) with the full inventory, observed behavior, consumer regression paths and actual target decisions. Trace unassigned files and unexplained reuse independently. Return discrepancies to the responsible cases.
9. Verify [each returned finding](../x2x-migration-orchestrator/references/audit-findings.md) against its original conditions and the new full regression. Report [scope and evidence](../x2x-migration-orchestrator/references/assessment.md) separately.

相关说明见[分片执行手册](references/slices.md)、[通用编排入口](../x2x-migration-orchestrator/SKILL.md)与[插件协议](../x2x-migration-orchestrator/references/protocol.md)。
