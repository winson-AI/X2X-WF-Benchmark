# 双端环境与采集契约

供源端分析、测试设计、目标生成和独立验证共用。两端可以独立使用不同语言、框架、设备类型及执行工具。每个插件按[调用协议](protocol.md)从 ends 选择本端参数。设备、浏览器、进程由运行宿主分配和回收。

## 从环境到可比证据

```mermaid
flowchart TD
    A[按端检查工具、权限和必需通道] --> B{满足运行条件}
    B -->|否| C[保留阻塞原因，补齐后重新验证]
    B -->|是| D[按端构建、准备运行环境]
    D --> E{场景声明运行会话}
    E -->|是| F[打开会话、准备初态并核对就绪探针]
    F -->|就绪| G[执行冻结输入与操作，记录观测]
    F -->|失败| H[尝试清理并记录回执]
    G -->|成功或异常| H
    H --> I{本端采集与清理证据完整}
    E -->|否| J[按项目协议执行场景并保留证据]
    J --> I
    I -->|否| C
    I -->|是| K[保留本端基线或回放结果]
    K --> L{两端输入、状态和视口可比}
    L -->|否| C
    L -->|是| M[按冻结检查归因，必要时重新执行]
```

上图按端、按场景阅读。单次运行先实测源端，核准预期并冻结后再生成和验证目标端。配置[运行会话](runtime-session.md)时由运行器调用项目钩子，已打开的会话在异常时也要清理。分片由项目检查命令管理实际会话、回放与清理，控制器核对请求和回执。宿主保留设备、部署、复位及释放依据，缺少必需观测时先补证。

## 端侧运行与采集

浏览器场景支持[宿主采集与自动降级](browser-verification.md)。真机、模拟器、桌面、浏览器和服务各有独立的环境配置。静态预览用于辅助定位，真实设备和视频驱动来自项目适配器。

## Runtime rules

| Phase | Adapter contract |
|---|---|
| prepare | Resolve tool versions, device identity, permissions, storage, service dependencies and accounts. Bind each device by ID. |
| build | Verify lockfiles. Compile or package the application, or syntax-check interpreted code. Store temporary output, artifact digests, version and exit status. |
| run | Deploy and start the selected build. Verify process, entry, window, route or health response. |
| observe | Isolate data per case. Capture initial state, replay actions, record actual inputs, event order and final state, then reset. |
| analyze | Cross-check runtime entry against code graphs, AST, definitions, asset consumers and call chains. Mark unresolved dynamic dispatch. |

Run each configured prepare hook once before the source build. Hooks execute in separate processes. Keep persistent services in a host-managed session or restart the same artifact in observe. Read build evidence from the corresponding output directory. Stop recording, release leases and remove transient test data in finally, including failure and timeout paths.

## Evidence rules

- For devices and emulators bind device.id, device.kind, sdk and launch arguments. Exercise real routes, screens, semantic trees and actions. Align font scale, density, locale, theme, orientation, account and seed. Compare recordings by event and keyframe.
- For desktop and browser cases isolate sessions and match runtime, viewport, fonts and fixtures. Capture real rendering, DOM or accessibility trees, component parameters and before/after states. On fallback replay both ends through the same host.
- For services, libraries and CLI cases bind the actual runtime, tests, database and network fixtures. Compare requests, return values, errors, ordering, persistence and side effects.
- Require video and compare for recording-based decisions. Keep original media, timeline, thresholds and exceptional frames. Block missing evidence.

## 配置片段

以下字段可合入完整 profile。设备字段由对应插件解释。requiredChannels 约束所有用例，部分场景独有的通道写在场景的 channels 中。

```json
{
  "policy": {
    "viewport": [390, 844],
    "locale": "zh-CN",
    "seed": 42,
    "requiredChannels": ["logic", "api", "resources"]
  },
  "onConflict": "block",
  "maxAttempts": 3,
  "timeoutSeconds": 120
}
```

## Resource and API rules

Track source ID, variant, digest, target reference and consumer for every resource. Verify byte identity or retain a conversion manifest and visual evidence. Map components by business role, layout units, defaults, states and events. Match API contracts and preserve redacted request and response samples. Put normalized values in observations. Keep paths and debug details in output.
