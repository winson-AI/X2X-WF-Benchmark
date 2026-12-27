---
name: x2x-migration-escalation
description: 处理源端文档与实测冲突、授权变更和无法自动判断的差异。已有明确输入时自动推进。
---

# X2X 用户决策与阻塞恢复

决策记录包含争议内容、适用的契约与计划、用户答复与证据。批准范围和验证结果相互独立。

```mermaid
flowchart TD
    A[核对文档、实测与已有决定] --> B{关键问题仍未解决}
    B -->|否| C[按已确认规则继续]
    B -->|是| D{配置允许询问}
    D -->|否| E[保留冲突与恢复条件]
    D -->|是| F[提交最小决策项]
    F --> G{获得适用决定}
    G -->|否| E
    G -->|是| H[绑定派发记录并重新验证]
```

## Execution rules

1. Consult the PRD, tests, designs, feature inventory, source observations and prior decisions first. Use configured defaults for minor preferences. Escalate only acceptance changes, missing authorization or unresolved ambiguity.
2. In block mode, return structured conflicts and pause the affected scope. In ask mode, show a minimal reproduction, impact and options. Silence never grants approval. Send technical errors to diagnosis.
3. Bind each decision to the revision, issue digest, response and evidence. Refreeze and retest changed specifications. Approval clears only the corresponding blocker and cannot establish PASS.

相关说明见[分片执行手册](references/slices.md)、[通用编排入口](../x2x-migration-orchestrator/SKILL.md)与[插件协议](../x2x-migration-orchestrator/references/protocol.md)。
