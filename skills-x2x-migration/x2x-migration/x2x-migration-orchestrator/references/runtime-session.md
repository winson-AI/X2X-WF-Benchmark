# 双端运行会话与状态复位

当路径依赖登录态、设备、预览窗口、服务进程或共享数据时，在用例或分片路径上冻结 `runtimeSession`。未声明的路径仍执行[原运行协议](runtime.md)。平台命令、凭据、数据恢复和观测由已审核的项目适配器负责。请勿把密钥、个人数据或可直接使用的凭据写入证据。

```json
{
  "runtimeSession": {
    "entry": {"source": "detail", "target": "detail-route"},
    "initialState": "clean-cart",
    "capabilities": ["preview"]
  }
}
```

`entry` 是各端可实测的入口，`initialState` 是跨端能复核的场景标识。适配器须在装载输入后读取状态，并在释放前再次读取。能力列表仅声明额外要求，控制器合并实际观测通道、声明的业务探针和导航能力、启动 `launch`、复位 `reset` 和有动作时的 `dispatch`。环境发现与实际探测分开记录。只配置设备名称或命令路径不能证明已成功探测。存在动作和业务窗口时，按[连续路径协议](path-windows.md)核对触发步骤与记录区间。

## 单次运行

沿用两端的环境准备、构建、运行和采集钩子。构建返回实测 `buildSha256` 或[分组产物](build-groups.md)。为两端分别配置 `source.session` 与 `target.session`，命令格式同[插件协议](protocol.md)。使用 `operation` 区分打开与清理。每次采集都分配独立的 `runId`。会话命令收到 `session`、`runtimeSession` 和 `input`。其中 `session` 含当前 `side、caseId、verificationId、inputSha256、buildSha256、runId`。

1. `open` 探测所需能力，部署并确认实际构建，启动和核对入口，装载输入并恢复初态。任一必需探测缺失时终止派发。
2. `observe` 收到 `evidenceContext` 以及 `collection.runtimeSession` 中的执行标识和检查点，沿用同一进程或设备。返回 `runId` 与 `captureSession`，保留通常的输入、动作和观测。
3. `close` 释放会话并复位。打开或采集发生异常时控制器也会尝试清理。适配器应按执行标识幂等清理并处理宿主进程意外退出的情况。目录 `sessions/<用例 ID>/open` 和 `close` 保存独立回执，采集材料在原用例目录。

## 分片命令

验证请求的 `paths[].runtimeSession.entry` 含两端入口。命令分别建立独立执行标识，按同一协议在适配器内执行打开、采集和清理。每端观测行的 `runtimeSession` 对象包含 `open` 和 `close` 两份回执，`captureSession` 与它同级。命令应在异常路径也调用清理。控制器按[同一次实测](observation-sources.md)核对命令原件和构建文件。

## 三份回执的共同要求

每份回执在顶层回显六个会话字段，另有 `ok: true`、`operation`、`at` 和非空 `evidence`。使用同一单调时钟起点的非负整数毫秒，证据写明原始记录或实际读数。打开、采集和关闭须对应同一输入、构建、用例和执行标识，采集行显式填写的标识也必须匹配。业务触发及通道的起止时间均应在打开与采集完成之间。打开或观测失败仍须尝试释放，释放失败时不得切换采集器继续执行。关闭动作不得改写已采集原件。以下为各自额外提交的字段。

| operation | 实测字段 |
|---|---|
| open | `environment`，`probes` 按能力名给出测量记录，`deployedSha256`、`loadedSha256`、`activeEntry`、`observedState` |
| capture | `observationsSha256` 为解析后 observations 的摘要，`framesSha256` 为 actionEvidence.frames 的摘要。缺省分别按空对象与空数组计算 |
| close | `restoredState` 与冻结初态一致，`released` 必须为 true |

摘要使用 `governance.digest` 的确定性 JSON 编码。声明 [actionChecks](action-evidence.md) 时，所有边界帧的 `at` 必须严格递增并在打开与采集完成之间。非界面动作也能按序回放。未声明动作树检查的非空动作列表需要在 `captureSession.steps` 逐条返回 `stepId`（按请求中的 step-1、step-2 顺序）、`at`、`executed: true`、`actionSha256` 和 `evidence`。必要时结合[业务窗口](path-windows.md)和[视觉与布局](fidelity-checks.md)验证副作用与关键状态。
