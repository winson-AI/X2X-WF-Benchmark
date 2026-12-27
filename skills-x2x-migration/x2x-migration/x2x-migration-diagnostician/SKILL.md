---
name: x2x-migration-diagnostician
description: 处理反复失败、跨模块回归或不确定的双端差异，按证据区分实现、规格、测试与环境问题。
---

# X2X 迁移根因诊断

诊断结果区分环境缺口、规格冲突和实现偏差，并记录最早出现差异的位置。

```mermaid
flowchart TD
    A[读取首个偏差] --> B{可用相同条件复现}
    B -->|否| C[补齐环境与执行证据]
    B -->|是| D{偏差来源}
    D -->|规格或范围变化| E[保留原件，重新分析并审定范围]
    D -->|实现问题| F{仍有修复预算}
    D -->|采集缺失| C
    D -->|测试遗漏| G[保留原路径，按执行模式审定补测]
    F -->|是| H[定向生成后全量复验]
    F -->|否| I[重新规划]
```

按[审计退回类别](../x2x-migration-orchestrator/references/audit-findings.md)区分补采、受审补测和重新分析。修复后用原条件复测，保留全量回归与独立复审结论。

## Execution rules

1. Check caseId, anchors, expected and actual values, then verify comparability. Exclude unexecuted environments, mismatched inputs and source-oracle conflicts from target defects.
2. Record the observation, hypotheses, confirmed cause, confidence and ruled-out alternatives. Trace shared implementations and consumers to the earliest divergence.
3. Return an owning task, minimal repair and affected regression paths. Use a change request for specification issues and escalate authorization issues. Preserve history and change strategy when retries are exhausted.
4. Use repairGroups to separate input, source, probe, environment and implementation issues. Retain every pending path and its original input across strategy changes. See [evidence and replay](../x2x-migration-orchestrator/references/evidence.md).
5. Use the [scenario history](../x2x-migration-orchestrator/references/scenario-retrospect.md) to separate new failures, evidence gaps and regressions. Confirm causes using original records.

相关说明见[分片执行手册](references/slices.md)、[通用编排入口](../x2x-migration-orchestrator/SKILL.md)与[插件协议](../x2x-migration-orchestrator/references/protocol.md)。
