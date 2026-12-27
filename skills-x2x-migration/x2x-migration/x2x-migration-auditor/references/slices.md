# X2X 独立审计

输入包括 final_validating 对应的候选基线、全项目结果、事件、冻结计划与源端证据。

```mermaid
flowchart TD
    A[核对全部改动与任务] --> B[共享能力、依赖与架构复核]
    B --> C[检查受影响路径及本轮证据]
    C --> D{存在未结问题}
    D -->|有| E[按验收项退回问题]
    E --> F[责任分片及依赖方复验]
    F --> I[合并后重新全量验证，逐项复审原问题]
    I --> A
    D -->|无| G[绑定最终结果与审计证据]
    G --> H[编排器核验并收尾]
```

发生过退回时，按[销项协议](../../x2x-migration-orchestrator/references/audit-findings.md)逐项提供 `resolvedFindings` 和原件摘要。仅清空本轮发现列表无法证明旧问题已解决。

## Execution rules

1. Assign an auditor independent of implementation, repairs and test authorship. Leave review pending if independence is unavailable. Check the [change inventory](../templates/audit-change-inventory.md), including additions, deletions, renames, untracked and shared files. Isolate pre-existing edits. Trace every change to a taskId, acceptance item and source behavior. Block unowned changes.
2. Inspect versions, duplicate components, DI, production wiring, fake implementations and open degradations. Trace provider changes to every consumer. Verify a common diagnosis, repair and validation baseline. Commission fresh independent tests if needed. Never substitute author self-tests.
3. For remaining defects, submit openFindings with id, acceptanceIds, evidence and regression through return-findings. Clarify ambiguous scope before assigning ownership.
4. After a full PASS, bind [audit.json](../templates/audit.json) to the revision, all taskIds, actual result SHA-256 and three nonempty evidence categories in the working directory. Follow the [protocol](../../x2x-migration-orchestrator/references/governance.md). Only the controller may submit COMPLETE.
