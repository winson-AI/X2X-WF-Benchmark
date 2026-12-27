# 由评估任务发起采集

当已有证据满足要求时，保持 `capture.enabled=false` 并直接复核。需要新增截图、交互后截图、录屏或 DOM 时，由评估端从状态清单生成取证请求。设备与应用环境可以按端独立替换。

```mermaid
flowchart TD
    A["确定状态、视口、操作与通道"] --> B{"已有同版本同输入证据？"}
    B -->|是| G["核对数据身份和可比性"]
    B -->|否| C["预览逐端逐状态请求"]
    C --> D["每端调用一次 prepare"]
    D --> E["按状态调用 capture"]
    E --> F{"回执和文件校验通过？"}
    F -->|是| G
    F -->|否| H["记录失败原因并阻断交付"]
    G --> I{"证据可比？"}
    I -->|是| J["对适用维度计分"]
    I -->|否| K["保留分母并披露未测原因"]
```

## 使用本包采集入口

本包的 `python3 scripts/capture.py < request.json` 入口通过 ADB 访问已授权的 Android 设备，每次处理一个请求。

Run prepare before capture for each state sequence. Create an empty output directory, verify results and retain originals and hashes. Reuse installed apps and running devices. Obtain explicit approval before installing, starting an emulator or changing device state. Use the project device runner for Harmony.

以下字段供宿主将状态清单转为本目录的采集请求，结果由独立验证角色核对。

### 环境和状态

全局 `capture.video.enabled` 和 `capture.dom.enabled` 给出默认通道。每个状态还可单独声明 `capture`。例如，静态页只取默认截图，动态页在对应的 `stateMatrix` 条目中添加 `"capture": {"video": true, "seconds": 3, "dom": true}`，即可额外请求 3 秒录屏与节点树。两端使用相同状态要求。

- For `capture.hook=x2x-capture`, bind the local capture script. Set `ends.<side>.device` explicitly. Override per side with `ends.<side>.captureHook` where necessary.
- Set `package` and `activity` in `ends.<side>.environment.app`. Optionally map states via `activities` or use `stateExtra` for the state ID parameter. Verify actual app handling, input consumption and state independently of launch success.
- Reuse running devices and installed apps by default. For authorized local setup, configure `environment` per side and specify the emulator serial, e.g. `emulator-5554`. Require an existing AVD and executable emulator and adb. Use `avd.emulator` and top-level `adbPath` for absolute paths.

```json
{
  "avd": {"name": "Review_Device", "autoProvision": true},
  "app": {
    "package": "com.example.review",
    "activity": ".MainActivity",
    "apk": "build/review.apk",
    "install": true,
    "replace": false
  }
}
```

- Start the named AVD only if offline and autoProvision=true. Verify boot and name. Require install=true for a profile-relative APK and replace=true to overwrite an installed application. Never uninstall, clear data, grant permissions automatically or shut down the emulator.
- Set capture.viewport or the endpoint viewport in actual pixels. Capture every state and an additional after image for nonempty interactions. Support `{"action":"tap","args":[120,360]}` and `{"action":"swipe","args":[120,800,120,300,450]}`. Record the interaction or static window after readiness. Require device screenrecord and local ffprobe for video. Capture UIAutomator XML and normalize it during evaluation.
- 需要应用特有的数据注入、启动过程录屏、语义锚点、其他平台或远程设备时，提供定制 Hook。隔离组件批采、探针与 `externalInputs.captureProducer` 可独立使用。启用 Hook 后不会串行调用其他采集器。

## 适配自己的环境

Bind capture.hook or a per-side captureHook to a trusted local Python file relative to the profile. Launch a fresh process with the current interpreter per JSON stdin request. Write one JSON receipt to stdout and logs to stderr. Return nonzero on failure. Limit each call to 360 seconds. Keep secrets out of configuration and receipts.

| 请求 | 约定 |
|---|---|
| 公共 | `protocol=x2x.capture/v1`、`operation`、`requestId`、`runId`、`end`、`device`、`environment`、`configDir`、`adbPath`、`out`。每个请求都有独立临时输出目录 |
| `prepare` | Verify the environment and perform declared preparation once per endpoint. Fail all states on that side if preparation fails. |
| `capture` | Include state, stateSpec, viewport, channels, seconds and routeParams. Write requested observations to out. |
| 返回 | Echo protocol, operation, requestId, runId, end, device and the captured state. Return status=OBSERVED and optional evidence for version, entry, actions or input consumption. |

| 通道 | 暂存文件 | 校验 |
|---|---|---|
| `screenshot` | `<state>.png` | PNG 可解码且尺寸匹配 |
| `after` | `<state>#after.png` | 与初始截图采用相同视口 |
| `video` | `<state>.mp4` | MP4 视频流、尺寸匹配，时长与请求相差不超过 0.5 秒 |
| `dom` | `<state>.dom.json` 或 `<state>.xml` | 对应状态 ID、视口和非空节点列表，XML 须为 UIAutomator 格式 |

由外部评估驱动校验通过后，文件与 `<state>.capture.json` 写入 `run.outputRoot/<end>/`。回执包含请求摘要、各通道 SHA-256 和取证结果。`summary.json` 按状态合并。失败时查看 `reason` 和 `receiptError`，退出码为 2。交付复核 R8 会重新比对请求与文件摘要。页面诊断见 `ui-scores.json` 的 `pageStates`，页面与组件分开统计。采集成功本身无法证明数据一致、业务行为等价或达到验收阈值。
