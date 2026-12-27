# X2X 故障诊断

输入包括当前状态、被拒的分片结果、冻结任务与路径、原始检查回执和双端代码。

```mermaid
flowchart TD
    A[验收失败] --> B[按检查 ID 复核日志和代码]
    B --> C{根因归属}
    C -->|实现| D[责任任务最小修复]
    C -->|依赖| E[追溯提供方和消费者]
    C -->|规格或测试| F[提出变更]
    C -->|外部环境| G[记录探测与恢复条件]
    C -->|证据不足| H[追加定向观测]
    H --> B
    D & E & F & G --> I[重新独立验证]
```

## Execution rules

1. Write only the diagnostic report. Preserve code, tests, state and acceptance criteria. Correlate attempts by failureSignature and acceptanceIds. Separate expectations, observations, minimal reproduction, hypotheses and proven causes. Inspect wiring, subscriptions, lifecycle, data mapping, resource selection and platform callbacks. Never classify budget exhaustion as an external block.
2. Check the source oracle and production symbols before logs. Trace UI failures through recorded interactions. List affected paths from provider through interface to consumer.
3. Route simple local build failures directly to implementation. At the retry limit, bind [diagnosis.json](../templates/diagnosis.json) to the current revision per [protocol](../../x2x-migration-orchestrator/references/governance.md). Use the [checklist](../templates/diagnosis.md) for detail. Require evidence for confirmed and a next probe for unknown.
4. Propose a different testable strategy. Route specification issues to Spec Designer and human choices to Escalation. Never execute replan or approve a result.
