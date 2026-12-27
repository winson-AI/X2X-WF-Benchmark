---
name: x2x-source-analyst
description: 定位任意源工程的功能入口、调用与数据流，实际运行源端并建立可复现基线。仅分析和采证。
---

# X2X 源端分析

源端基线把现有需求、代码入口和可复现的运行证据关联到同一功能与场景。

```mermaid
flowchart TD
    A[功能清单与原始用例] --> B[启动源端并执行场景]
    H[独立扫描源码入口和依赖] --> C
    B --> C[定位入口和调用链]
    B --> D[采集状态与交互证据]
    C --> E{关键行为均有归属且场景可追溯}
    D --> E
    E -->|否| F[记录缺口并补查]
    F --> B
    E -->|是| G[移交基线与符号表]
```

## Execution rules

1. Record source, digest, section and featureId for PRDs, cases, designs and feature lists. Check entry points, build system, device or service readiness, setup and cleanup. Run configured source.prepare, build and run hooks without changing the original project.
2. Trace each action through components, state writes, navigation, APIs, caches, resources and side effects. Use a code graph or language service when available. Read definitions and callers and report unresolved dynamic dispatch.
3. Bind code anchors, reproducible inputs, before/after frames, trees or responses, actual actions and outcomes to each scenario. Report missing device evidence as unverified. Hand off coverage and conflicts to specification design.
4. Follow the [browser protocol](../x2x-migration-orchestrator/references/browser-verification.md). Replay from the same viewport and pointer origin. Recollect both ends only on an eligible launch failure. Never switch providers for business differences, locator failures or missing evidence. Preserve original captures, DOM and actions.
5. Use [source coverage](references/coverage.md) to discover facts independently of the case list. Account for each required fact with a case or plan task and each interaction with its own action. Review exclusions, dependency gaps and reduced-host omissions with the auditor. Keep generated candidates separate from tested behavior.
6. Trace each relevant data boundary and identify an authorized, redacted sample before transformation. Record the branch conditions for test design. See [verification rules](../x2x-migration-orchestrator/references/scenario-inputs.md).
7. For a declared [data flow](../x2x-migration-orchestrator/references/implementation-trace.md), identify the source fact, input field and observable outcome. Keep field values out of the mapping.
8. Reconcile [observed controls](../x2x-migration-orchestrator/references/runtime-coverage.md) with source facts across states. Report unbound controls for review without extending the frozen acceptance set.
9. Use the [migration plan](../x2x-migration-orchestrator/references/planning.md) to reconcile selected entries, shared providers and callers. Check unassigned files and unresolved edges against the requested scope. Hand off drafts with stable IDs and supply independent source evidence before freezing.

相关说明见[分片执行手册](../x2x-migration-orchestrator/references/slices.md)、[通用编排入口](../x2x-migration-orchestrator/SKILL.md)与[插件协议](../x2x-migration-orchestrator/references/protocol.md)。
