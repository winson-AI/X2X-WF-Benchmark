---
name: x2x-knowledge-query
description: 根据迁移两端的技术栈、场景、API、依赖和验证阶段定位可用的本地或授权外部资料。
---

# X2X 知识查询

查询结果包含两端技术栈、命中的资料、证据缺口和可用工具。工具是否可用与业务验证结果分别记录。

```mermaid
flowchart TD
    A[场景与双端信息] --> B[匹配语言和框架]
    B --> C[匹配运行时和方向]
    C --> D{本地证据充分}
    D -->|是| E[核对项目版本]
    D -->|否| F{已授权补查}
    F -->|是| G[获取引用及快照]
    G --> E
    F -->|否| H[列出待核实能力]
    E --> I[交给能力映射]
```

## Execution rules

1. Preview the profile with [route](../x2x-migration-orchestrator/scripts/x2x.py). Inspect normalized endpoints and warnings. Resolve indexes through [installed skill paths](../x2x-migration-orchestrator/references/skill-routing.md). On NEEDS_INSTALL, pause, request consent and reroute after installation.
2. Read only documents for the current endpoint, role and stage. Narrow the query by symbol, dependency coordinate and scenario. Verify devices, channels, permissions and the target SDK.
3. Send matches, rejected candidates and missing terms to [the mapper](../x2x-capability-mapper/SKILL.md). Preview new symbols with route, then add approved topics to a new run. Never replace frozen evidence.

相关说明见[分片执行手册](../x2x-migration-orchestrator/references/slices.md)、[通用编排入口](../x2x-migration-orchestrator/SKILL.md)与[插件协议](../x2x-migration-orchestrator/references/protocol.md)。
