# 外部输入

按评估任务主动获取截图和录屏时，优先使用[采集 Hook](capture-hook.md)。启用后，预检会按端解析 `capture.hook` 或 `ends.<side>.captureHook`，无需再提供下表的 `captureProducer`。其他阶段不变。若上游迁移技能（如 `x2x-migration`）已按[跨技能交付契约](cross-skill-handoff.md)产出 `x2x.handoff/v1` 清单，可用 `scripts/handoff_contract.py` 直接校验并桥接为 `eval-config.json`。

每次评估在配置中声明需要使用的工具。路径可以是绝对路径，也可以相对于配置文件所在目录。直接传给命令行的相对路径从当前目录解析。仅运行可信工具，工具自身的导入与资源由提供方配齐。

| 阶段 | `externalInputs` 字段 | 使用方 |
|---|---|---|
| `offline` | 无 | 离线计分与报告使用已有产物 |
| `identity` | `replayBundle` | `cross_end_identity.py`、`target_replay_preflight.py` 加载 Python 模块，调用 `validate_normalizations`、`apply_normalizations` 和 `request_identity` |
| `freeze` | `sourceRequestRecord`、`replayBundle` | `freeze_recording.py` 分别调用 Node 的 decode、freeze-input 和 Python 的 freeze、verify |
| `capture` | `captureProducer` | `eval_driver.py` 启用视频或 DOM 时调用外部 Python 采集器 |
| `adapters` | `adapterFiles` | 按需提供项目适配器、启动器或探针的文件路径列表。只检查文件，不执行或部署 |

```bash
python3 scripts/preflight.py --config eval-config.json --inputs-only --stage freeze --stage identity --json
python3 scripts/cross_end_identity.py --config eval-config.json --self-test
```

阶段可重复指定。省略阶段时按评估范围与视频、DOM 开关推断是否检查采集器。缺项在 `missingRequired` 和 `results[].detail` 中返回。路径检查不证明函数签名、设备连通性或证据有效性。环境检测使用 `preflight.py --config eval-config.json`。

`--replay-bundle` 与 `--source-request-record` 可覆盖配置。采集器也可通过 `capture.producer` 提供，优先使用 `externalInputs.captureProducer`。

## 采集与分片协议

采集器接收 `--device --state --out --end --seconds --adb --viewport --dom-adapter`，按需接受 `--no-video`、`--no-dom`、`--dom-format`、`--tree`。产出每状态的 .capture.json 和开启通道的 .mp4、.dom.json。两端均可使用 `uiautomator` 或 `runtime-tree` 格式的树，其他格式由适配器转成统一节点结构。

`ends.<side>.receipts` 可指定 `eventMarker`、`fragmentMarker`、`ignoreMarker`、`runId`。默认识别 JSON 行、`[REPLAY_EVT]` 和 `[REPLAY_PART]`。事件包含 phase、stateId、requestId，分片按 runId 和 seq 分组，part 从 0 开始，count 固定。依次拼接 chunk，esc 为 1 时先还原字符串。重复片去重，冲突、缺片、坏行计入异常。使用 `receipts_summary.py` 生成逐状态回执。

可选的 [回放适配器](../assets/replay_adapter.js) 通过 channel 与 functionLabel 绑定调用方接口。宿主确认就绪后调用 ready()。[交互探针](../assets/interactivity_receipt.js) 接收独立的读取接口，宿主负责将节点尺寸与视口统一到相同坐标系。

## 接入回放与交互

`replay_adapter.js` 是函数表达式。宿主将其作为函数调用并传入配置，然后调用 `globalThis.__x2xReplay.install()`。配置的 `channel` 指向宿主允许替换的可写函数，`functionLabel` 与冻结请求中的函数名一致。`records` 每项包含 `request`、`requestId`、`sha256`、`byteLength`、`payload`、`callbackKind`。提供 `runId`、`stateId`、`normalizations` 和日志输出函数 `send`。使用自定义 `fragmentMarker` 时，解析端须声明同一标记。该适配器只接管指定的 SDK 回调接口，其余协议需自行接入。

`interactivity_receipt.js` 提供 `emitInteractivityReceipt(stateId, adapter)`。通过 `root`、`children(node)`、`rect(node)`、`handlers(node)`、`viewport` 和 `send(line)` 提供节点数据与输出。可用 `handlerNames` 指定需要采集的交互事件名。
