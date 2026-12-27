---
name: x2x-test-validator
description: 独立构建并运行目标端，重放同一用例，检查逻辑、接口、组件、交互和功能等价性。只读生产及测试代码。
---

# X2X 双端独立验证

验证结果按场景和通道呈现预期、实测、双方符号及证据。环境阻塞和功能失败分别统计。

```mermaid
flowchart TD
    A[目标构建并运行] --> B[回放冻结用例]
    B --> C{输入和证据可比}
    C -->|否| D[报告环境或采集阻塞]
    C -->|是| E[对照源端与业务断言]
    E --> F{存在差异}
    F -->|是| G[按场景与通道退回]
    F -->|否| H[移交独立审计]
```

## Execution rules

1. Verify tool versions, runtime, artifacts, consumed input and launch points. Block incomparable accounts, scenarios, states or viewports. Reject blank captures and stale reports.
2. Replay matching test IDs and compare expectations against both endpoints. Reject zero executions, skipped tests and compile-only evidence. Compare values, exceptions, API payloads, caches, telemetry and event order. Verify UI assets, structure, parameters and post-action rendering.
3. Report case ID, channel, expected and actual values, both symbols and evidence per gap. Separate missing evidence from observed failures. Hand off to independent audit only after all checks pass. Do not repair code.
4. Follow the [browser protocol](../x2x-migration-orchestrator/references/browser-verification.md). Replay from the same viewport and pointer origin. Recollect both ends only on an eligible launch failure. Never switch providers for business differences, locator failures or missing evidence. Preserve original captures, DOM and actions.
5. For paths with [behavior evidence](references/behavior-evidence.md), verify each endpoint against its frozen assertions. Inspect the recorder, trigger, event windows, destination receipts and any capture sequence. Require fresh execution and capture identities on retest. Treat missing or unrelated evidence as blocked.
6. Use the current validation request for each command. Verify every original sample in a repair group independently, then replay the full slice and collect fresh final evidence. See [evidence and replay](../x2x-migration-orchestrator/references/evidence.md).
7. Recompute configured field values from current visible trees. Block unresolved selectors, conflicting reports and mismatched initial states. See [verification rules](../x2x-migration-orchestrator/references/field-checks.md).
8. Check [execution receipts](../x2x-migration-orchestrator/references/case-quality.md) and [grouped builds](../x2x-migration-orchestrator/references/build-groups.md). Recollect conflicting artifacts with fresh runs for the affected paths.
9. Verify [action receipts](../x2x-migration-orchestrator/references/action-evidence.md) against adjacent frames and [probe files](../x2x-migration-orchestrator/references/observation-sources.md) against the same execution. Keep missing data and conflicting measurements separate from implementation differences.
10. Validate both [session boundaries](../x2x-migration-orchestrator/references/runtime-session.md) and [trigger windows](../x2x-migration-orchestrator/references/path-windows.md) when declared. Reject reused events and incomplete cleanup.

相关说明见[分片执行手册](../x2x-migration-orchestrator/references/slices.md)、[通用编排入口](../x2x-migration-orchestrator/SKILL.md)与[插件协议](../x2x-migration-orchestrator/references/protocol.md)。
