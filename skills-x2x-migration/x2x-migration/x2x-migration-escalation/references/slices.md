# X2X 阻塞与人工决策

问题单记录需要用户决定的事项，决定记录关联派发序号与提案。

```mermaid
flowchart TD
    A[判断阻塞原因] --> B{需要语义选择}
    B -->|否| C[收集外部探测或技术修复证据]
    B -->|是| D[说明影响、备选方案和推荐理由]
    D --> E{取得明确答复}
    E -->|否| F[保持 pending]
    E -->|是| G[绑定派发序号和提案摘要]
    G --> H{派发记录仍有效}
    H -->|否| D
    H -->|是| I[交编排器审核修订]
    I & C --> J[恢复后重新验证]
```

## Execution rules

1. Separate defects, external blockers and semantic decisions. Reuse a genuine decision only for the same revision and proposal. Route technical coordination to the responsible role.
2. Ask one question per [request](../templates/escalation.md). Include attempts, impact, evidence, consequences of inaction and rationale. Continue unrelated ready work. Never count silence, timeout or examples as consent.
3. Record questionId, verbatim humanReply and replyEvidence in the [decision](../templates/decision.json). Bind revision, planSha256, contractSha256 and the proposal digest excluding decision. Insert it into the proposal. Require host verification of the reply source. Scripts validate structure and digests only.
4. Request resume-external only after verified recovery. Reanalyze changes in requirements, acceptance scope or topology. Never edit state or tests to force success. Follow the [protocol](../../x2x-migration-orchestrator/references/governance.md).
