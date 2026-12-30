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

## 失败原片与时序诊断

内置 AVD 录屏在转码或校验失败后，若已产生非空普通 WebM 文件，采集器在端目录的 `.failed/<state>.webm` 隔离原片。失败回执的 `failedRecording` 记录相对路径、字节数和 SHA-256。留档异常查看 `archiveError`。只限本地复核，不得提交原片或作为可评分视频。恢复检查会将原片缺失或变动列入 review。原片完好仍须在新目录补采。

同一状态原屏与视频亮度不一致时，保留原始时间线，在另一独立运行对同一弹窗、同一遮挡和同一时相同步取直接截图与系统录屏。核实窗口、键盘、录制后端和实际帧显示区间。双端切换录制后端时一起复采。静止画面与动作中间帧须分列，不能用另一时相的通过值覆盖原始失败。

## 使用内置采集技能

从包根目录将 [capture.example.json](../config/capture.example.json) 复制到评估工作目录，以实际设备、应用入口、物理像素视口和输出目录替换示例值。运行脚本时使用同一个工作目录，建议 `run.outputRoot` 填绝对路径。先在已授权的评估环境中验证一个页面。以下变量沿用操作手册，`SKILL_DIR` 指向 `x2x-eval/`。

```bash
cd "$WORK"
python3 "$SKILL_DIR/scripts/preflight.py" --config "$CFG" --inputs-only --stage capture --json
python3 "$SKILL_DIR/scripts/eval_driver.py" --config "$CFG" --plan
```

以上两条命令只校验输入、列出请求，不启动模拟器、安装应用或调用 Hook。确认设备和操作后执行采集。

```bash
python3 "$SKILL_DIR/scripts/eval_driver.py" --config "$CFG" &&
python3 "$SKILL_DIR/scripts/comparability_gate.py" --config "$CFG" --out "$WORK/receipts/comparability-gate.json" &&
python3 "$SKILL_DIR/scripts/ui_scores.py" --config "$CFG" --no-lpips
```

该示例只计算页面诊断指标。完整验收还需按操作手册核验输入消费、起点、渲染和交互证据。录屏分析使用 `video_metrics.py`。可用 `--ends source` 或 `--states initial,detail` 选择子集。每次执行都会重新准备所选端。安装完成后宜复用应用。已存在同名证据时拒绝覆盖，复采请使用新的工作目录。

### 双端并行与补采

默认串行。只有在源端输入已经冻结、两端能独立复位、设备和输出目录各自独占、Hook 不争用端口或其他共享服务时，才在 `capture` 下设置 `"parallelEnds": true`。两端的 `device` 必须不同，显式 AVD 名称也不得相同。自定义 Hook 须支持并发执行。需要先生成源端数据再供目标消费、同机性能采样或宿主资源紧张时保持串行。

并行模式最多启动两个执行线程，每端按原顺序运行 prepare 和所有状态。两端不保证同时到达同一步，仍按实际回执的动作和时间核对。同一配置只能有一个驱动进程写入。任何一端失败整体返回 2，另一端仍保留原件。并行开关参与请求身份校验。

中断后执行只读检查。使用原配置和原输出目录。此命令不启动 Hook、安装应用、修改文件或重试。

```bash
python3 "$SKILL_DIR/scripts/eval_driver.py" --config "$CFG" --recovery-plan
```

| 字段 | 处理方式 |
|---|---|
| `verifiedPairs` | 完整清单中双端请求和文件校验通过的状态。保留原件，另查应用身份、实测输入和业务状态。 |
| `incompletePairs` | 缺少一端、两端或有采集失败回执。复核权限和预算后，仅在冻结契约允许时对这些状态进行新一轮双端补采。 |
| `review` | 请求已变、摘要冲突、回执损坏或孤立文件。先查原因，禁止自动替换。 |

仅清单全部核验完成返回 0。存在缺证或需复核时返回 2。允许分批复测时用新运行标识和新目录，按 `--states` 指定状态，并先还原必要前置步骤。必须同链采集时重放完整链。视频时长连续不足时先核实静止尾帧、编码与 PTS，必要时按原动作双端切换支持的录制后端，保留原始失败。不得跳过已测低分、拼接不同轮次的两端、减少样本或用检查结果冒充验收。

### 环境和状态

全局 `capture.video.enabled` 和 `capture.dom.enabled` 给出默认通道。每个状态还可单独声明 `capture`。例如，静态页只取默认截图，动态页在对应的 `stateMatrix` 条目中添加 `"capture": {"video": true, "seconds": 3, "dom": true}`，即可额外请求 3 秒录屏与节点树。两端使用相同状态要求。

- `capture.hook` 为 `x2x-capture` 时，使用包内同级技能。设备序列号由 `ends.<side>.device` 显式指定。单端可用 `ends.<side>.captureHook` 覆盖全局 Hook。两端可以使用不同实现。
- `ends.<side>.environment.app` 中指定 `package` 和 `activity`。可用 `activities` 按状态映射入口，或用 `stateExtra` 指定接收状态 ID 的字符串参数名。应用必须实际处理该参数。启动成功仅代表进程响应，需另查输入与状态证据。
- 默认只复用已启动设备和已安装应用。准备已有 AVD 和本地 APK 时，可在**对应端**的 `environment` 中使用下方配置，并将该端的 `device` 设为明确的模拟器序列号，例如 `emulator-5554`。AVD 需已创建，SDK 的 `emulator` 与 `adb` 需可执行。可通过 `avd.emulator` 和配置顶层 `adbPath` 指定绝对路径。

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

- 仅在指定设备未上线且 `autoProvision=true` 时尝试启动指定 AVD，等待开机并核对名称。仅 `install=true` 才安装 APK，路径相对配置文件解析。已有应用需要明确设置 `replace=true` 才允许覆盖安装。不会卸载、清空应用数据、自动授予权限或关闭模拟器。
- `capture.viewport` 或端级 `viewport` 采用实际像素宽高。每个状态均需截图。若 `interactions` 非空，额外请求交互后截图。内置采集器在下发动作前核对实测原屏尺寸。启用 DOM 后默认同步采集后态树，状态配置 `capture.afterDom` 可显式选择是否要求此通道。内置实现支持 `{"action":"tap","args":[120,360]}` 和 `{"action":"swipe","args":[120,800,120,300,450]}`。录屏覆盖默认态就绪后的交互窗口。静态页面也可录制观察窗口。视频需设备端 `screenrecord` 和本机 `ffprobe`。DOM 使用 UIAutomator，采集端输出 XML，评估端转为统一节点格式。
- 需要应用特有的数据注入、启动过程录屏、语义锚点、其他平台或远程设备时，提供定制 Hook。原有隔离组件批采、探针与旧版 `externalInputs.captureProducer` 仍可独立使用。启用 Hook 后不会再串行调用旧采集器。

## 适配自己的环境

将 `capture.hook` 或单端 `captureHook` 设为可信的本地 Python 文件，路径相对配置文件解析。每次调用使用当前 Python 解释器启动独立进程，从标准输入读取一个 JSON 对象。成功时标准输出只写一个 JSON 回执，日志写入标准错误。失败返回非零退出码，单次调用限时 360 秒。请勿在配置和回执中写入密钥。

| 请求 | 约定 |
|---|---|
| 公共 | `protocol=x2x.capture/v1`、`operation`、`requestId`、`runId`、`end`、`device`、`environment`、`configDir`、`adbPath`、`out`。每个请求都有独立临时输出目录 |
| `prepare` | 每端一次。核对环境并执行已声明的准备动作。失败时该端所有状态记为失败 |
| `capture` | 增加 `state`、`stateSpec`、`viewport`、`channels`、`seconds` 和 `routeParams`。按请求获取真实证据并将文件写入 `out` |
| 返回 | 原样回传 `protocol`、`operation`、`requestId`、`runId`、`end`、`device`，采集时还需回传 `state`。提供 `status=OBSERVED` 和可选的 `evidence`，例如实测版本、启动入口、操作或输入消费回执 |

| 通道 | 暂存文件 | 校验 |
|---|---|---|
| `screenshot` | `<state>.png` | PNG 可解码且尺寸匹配 |
| `after` | `<state>#after.png` | 与初始截图采用相同视口 |
| `video` | `<state>.mp4` | MP4 视频流、尺寸匹配，时长与请求相差不超过 0.5 秒 |
| `dom` | `<state>.dom.json` 或 `<state>.xml` | 对应状态 ID、视口和非空节点列表，XML 须为 UIAutomator 格式 |

定制 Hook 同时请求交互和 DOM 时，可用状态级 `capture.afterDom=true` 指定必须提交后态树。沿用旧采集器时可选传，已提供的后态树也会核验、归档。后态文件为 `<state>#after.dom.json` 或 `<state>#after.xml`，树标识为 `<state>#after`。树若直接在内容视口采集，须声明 `coordinateSpace=app-content` 及匹配的内容尺寸，避免重复投影。

校验通过后，文件与 `<state>.capture.json` 写入 `run.outputRoot/<end>/`。回执包含请求摘要、各通道 SHA-256、可选的 `captureSpace`（`mode`、`preCropped`、`rawViewport`、`contentBounds`、`statusBarPx`）和取证结果。`summary.json` 按状态合并。失败时查看 `reason` 和 `receiptError`，退出码为 2。交付复核 R8 会重新比对请求与文件摘要；若需从全屏产物派生 `app-content` 预裁剪产物，应使用 `scripts/sync_app_content.py` 原子同步截图、DOM 坐标与视口、`.capture.json` SHA-256 及 manifest 尺寸，避免手工裁剪破坏摘要一致性。页面诊断见 `ui-scores.json` 的 `pageStates`，页面与组件分开统计。采集成功本身无法证明数据一致、业务行为等价或达到验收阈值。

### 同步与复核 App Content

探针矩形显式标注 `rectFormat` 和 `boundsUnit`。原屏与内容像素使用 px，归一化使用 ratio，逻辑坐标需声明实际视口与 dp、vp、pt、css-px 或 logical。同一探针回执的分片按序号从 1 开始连续发送，各段几何声明必须一致。新起始分片会开启新样本，缺片、乱序、状态不匹配均不能作为点击证据。保留事件名称、顺序和重复次数，布尔值仅用于判断是否发生动作，显式否定值与统计字段不计为触发。适配后冻结树的各节点统一使用所在视口的 XYWH 比例值。

原屏采集先按[配置](../config/eval-config.schema.md)把内置设备动作投影到各端原屏像素，保留原动作参数。采集成功后按各端实测 XYWH 在暂存目录中统一派生。已有回执的原屏文件可单独执行以下命令。

```bash
python3 scripts/sync_app_content.py --end-dir "$WORK/ends/source" --state home \
  --content-bounds 12,96,1056,2240 --status-bar-px 96
python3 scripts/sync_app_content.py --end-dir "$WORK/ends/source" --state home --verify-only
```

首图、交互后图、对应 DOM、交互帧、摘要和清单同步更新。原屏 DOM 按原视口反归一化，减内容区 x、y 后求交，再按新视口归一化。旧像素树建议显式 `--dom-format px-xywh` 或 `px-ltrb`。保存原件用于复核，已裁剪的树禁止二次平移。原始空间和顶层摘要分别保存在 `rawCaptureSpace` 与 `rawCaptures`，派生文件摘要随当前通道更新。空白统计、点击像素变化及交互效果均依据内容区重算。录屏保留原件并绑定 `videoCaptureSpace`，解码后按原屏边界裁帧。复核时重查各通道摘要、视口和派生关系。


## 引导与翻页

在 UI 或 full 轮次显式启用采集 Hook 后，为引导组件单列状态。两端从同一页开始，用相同坐标、方向和节奏录制完整往返。根据实际页数扩展动作并留出动画结束时间，进入下一流程的按钮另设状态。以下条目放入 `stateMatrix`。

```json
{
  "state": "intro-carousel",
  "unit": "page",
  "behaviorClass": "carousel",
  "capture": {"video": true, "seconds": 5},
  "interactions": [
    {"action": "swipe", "args": [900, 900, 150, 900, 300], "atMs": 1000},
    {"action": "swipe", "args": [150, 900, 900, 900, 300], "atMs": 3500}
  ]
}
```

- `swipe` 或 `carousel`、`pager`、`onboarding`、`round-trip`、`transient`、`idempotent-refresh` 在未设开关时自动要求录屏。显式关闭时计划报错，可用状态级 `capture.video: true` 覆盖全局关闭。普通静态页不自动打开视频。内置采集器支持以 `ends.<end>.environment.app.stringExtras` 传递非敏感字符串启动参数。
- 时长 1–180 秒，默认 5 秒。若使用 `atMs`，每个动作都要指定相对主机启动录屏命令的毫秒数。动作前后至少各留 300 ms，另计滑动时长。内置采集无显式时间表时在连续动作间等待 600 ms。自定义 Hook 应在 `evidence.videoTimeline` 回传每步实际的 `index`（从 0 开始）、`action`、`startMs`、`endMs`，有序且不重叠。请求若携带 `stepId`，对应实测事件必须回传同一标识。时间线统一以录屏开始为零点使用毫秒。已声明的动作时间、录屏覆盖范围、文件和回执摘要都要核验。仅录测试数据，避免采集账号、验证码和通知等敏感信息。
- 默认使用设备端 screenrecord，另需本机 ffprobe、ffmpeg。运行 `video_metrics.py --config "$CFG"` 后运行 `ui_scores.py`，按[协议](video-channel-transient-protocol.md)核对 `metrics/video-metrics.json` 和报告 B.3.2。报告内可双端重播、暂停或从某步起播。超出 `report.transientVideo` 内嵌预算时保留原片链接。重采请用新目录。
- 多步分页须在采集前配置标题核对，示例为 `"normalization": {"gestureTitleRegions": {"intro-carousel": {"rectFormat":"xywh","unit":"ratio","bounds":[0.1,0.38,0.8,0.09]}}}`，合并至已有归一化配置。按实际布局选定双端标题区域，使用 macOS Swift Vision。原始步骤帧及文字摘要保存在 `metrics/gesture-frames/<state>/<end>/`。标题区域应只含一个稳定、可区分相邻页的标题，双端语言应相同。v2 中多步分页缺少区域、配置后任一步无法唯一识别或起点不一致时整段留为 N/A。

### 已定位的页面与模拟器录屏

内置 Hook 支持 `ends.<end>.environment.app.reuseForeground=true`，用于从已经核验的当前页开始，采集前和动作前检查前台包名。跨框架同一控件的位置可分别设置，例如 `{"action":"tap","atMs":1200,"argsByEnd":{"source":[210,320],"target":[230,365]}}`。还可通过 `{"action":"text","atMs":2600,"args":["Sample"]}` 输入 1–64 个英文字母或数字。输入值将写入配置，仅限非敏感测试值。

Android screenrecord 对短促切换可能只生成少量帧。可把两端的 `environment.videoBackend` 设为 `avd`，调用本机 adb emu screenrecord，以 24 fps 为请求上限，按实际编码帧计量。保留原始 WebM、摘要和 FFmpeg 转出的 H.264 MP4。转码保留时间戳，不插帧。持续落点变化可声明 `behaviorClass: navigation` 并显式启用视频，按计划动作逐步核对，变化交并比单列。同一对设备使用相同录制方式和操作窗口。保留缺帧原片，在独立目录双端复采，注明切换原因。
