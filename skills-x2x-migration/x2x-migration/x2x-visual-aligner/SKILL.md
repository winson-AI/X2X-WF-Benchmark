---
name: x2x-visual-aligner
description: 对有界面的双端工程采集可比的截图、录屏、结构树、交互与资源证据，定位界面差异。
---

# X2X 界面与资源对齐

页面、状态、视口和滚动区域共同标识一次取证。先核实[系统状态栏和内容区域](../x2x-migration-orchestrator/references/fidelity-checks.md)，使用应用内容坐标。图像、结构树与交互记录可以相互印证。

```mermaid
flowchart TD
    A[双端复现同一场景] --> B{状态与视口一致}
    B -->|否| C[修正采集环境]
    C --> A
    B -->|是| D[剔除已验证的系统状态栏，比较应用内容截图与录屏关键帧]
    B -->|是| E[比对语义树与组件参数，查找遗漏交互]
    B -->|是| F[核对资源引用与摘要]
    D --> G[按业务节点归因]
    E --> G
    F --> G
```

## Execution rules

1. Match data, language, typography, density, theme and animation time. Capture stable before/after frames and transient transitions without changing production timing. Drive paired interactive recordings with a fixed absolute-offset timeline so variable-frame-rate capture does not skew action pacing or scene-change alignment.
2. Preserve raw DOM, accessibility, semantic or render trees. When deriving app-content captures from full-screen frames, atomically synchronize the cropped image, status-bar-adjusted tree coordinates and viewport, refreshed capture-receipt SHA-256 digests, and manifest dimensions. Align business IDs, roles, hierarchy, visibility, bounds, parameters and events. Verify icons, images, fonts, scaling, cropping, colors and spacing. Compare byte digests for copied assets and conversion records plus rendering for transformed assets.
3. Use exact image comparison by default and an agreed comparator across engines. Compare video events and timing. Report asset, component, layout and data differences. Only the implementer may change code during repair.
4. Follow the [browser protocol](../x2x-migration-orchestrator/references/browser-verification.md). Replay from the same viewport and pointer origin. Recollect both ends only on an eligible launch failure. Never switch providers for business differences, locator failures or missing evidence. Preserve original captures, DOM and actions.
5. For [interaction coverage](references/evidence.md), inspect every visible interaction host in the paired trees, including controls outside the declared actions. Use stable item keys in lists. Distinguish an observed loss from a missing property or ambiguous match. Verify callbacks and navigation through actual actions.
6. During implementation, use [component previews](references/visual-preview.md) for local diagnosis. Refresh the candidate frame, inspect adjacent layout and all controls, then rebuild and repeat formal validation with fresh evidence.
7. Apply frozen [visual and layout checks](../x2x-migration-orchestrator/references/fidelity-checks.md) independently. Compare whole screens, regions and timed frames against raw evidence. Verify the recording and the component mapping.

相关说明见[分片执行手册](references/evidence.md)、[通用编排入口](../x2x-migration-orchestrator/SKILL.md)与[插件协议](../x2x-migration-orchestrator/references/protocol.md)。
