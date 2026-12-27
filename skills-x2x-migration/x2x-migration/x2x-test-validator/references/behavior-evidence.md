# 运行时业务证据

对需要核对请求、埋点、缓存修改或页面跳转的用例，在场景或分片测试路径中声明 `behaviorEvidence`。观测器将实测记录放在回执的同名字段。每端使用本次运行的标识和构建。保留原始日志、媒体和探针配置以便独立复核。此项检查与既有断言、测试和审计同时生效。

## 冻结断言

- 在 `channels` 中按探针名称声明非负整数次数。用 `effects` 逐一列出有序的通道和非空载荷对象，数量要与各通道一致。用相同的时钟记录跨通道事件。同一时刻的事件按实际发生顺序排列。
- 需要导航证明时，分别冻结调用事件和 `navigation` 中的到达预期。每个到达预期包含目标、参数对象、能辨认目的页的非空锚点列表。没有参数时用 `{}`。断言不应发生跳转时，显式监测路由通道并要求次数为零。
- 同一次取证需要核验截图和运行树时声明 `capture: true`。每次复测重新装载、驱动和采集。不得给旧记录重写标识。

## 核对观测

1. 按宿主发出的 `evidenceContext` 核对 `verificationId`、端、用例、输入摘要和构建摘要。观测器须在实测端独立检查实际加载的构建和消费的输入。每次执行分配新的 `runId`。用 `triggerId` 关联原始动作或自动触发记录。宿主负责校验标识未复用、文件内容和采集来源。
2. 记录各通道的开启状态、来源及起止时间。要求 `0 <= start <= triggerAt < end`，每个事件的 `at` 在触发时刻与对应窗口结束时刻之间。没有事件也要交付有效窗口和空数组。等待业务完成或满足已审观察期限后再结束观测。
3. 用同一执行和触发的实测事件核对次数、顺序及内容。导航的 `seq` 从 1 开始连续递增。目标页面从实际收到的参数和渲染后的锚点生成到达记录。不可从发出的路由请求推测页面已到达。
4. 媒体采集需新的 `captureId`。按顺序记录装载、消费、就绪、快照四个阶段。宿主根据本轮产物独立计算 `context.media`，与回执所列全部摘要核对。仅核验回执无法证明采集器如实上报，仍需检查探针接入、原始证据和设备状态。
5. [校验器](../../x2x-migration-orchestrator/scripts/behavior_evidence.py)的 `verify(expectations, actual, context)` 对缺证、混批、错端、输入或构建不符返回 `BLOCKED`。有效观测下的次数、载荷、动作结果或目标页差异返回 `FAIL`。仅当这些检查全部通过时返回 `PASS`。保留 `issues` 中的字段和原因，按原用例复测。

下列两组数据分别展示冻结字段、实测字段和宿主校验上下文。示意标识和摘要仅用于说明格式。实际采集时由宿主提供五项绑定信息，媒体摘要在取得文件后由宿主补充。禁止向采集器提供冻结预期作为实测值。

## 取消后没有发出请求

```json
{
  "expectations": {"channels": {"request": 0}, "effects": []},
  "actual": {
    "verificationId": "check-cancel",
    "side": "source",
    "caseId": "cancel",
    "inputSha256": "aaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa",
    "buildSha256": "bbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbb",
    "runId": "run-cancel",
    "triggerId": "tap-cancel",
    "triggerAt": 5,
    "channels": {
      "request": {"enabled": true, "source": "client-probe", "start": 0, "end": 1000}
    },
    "events": []
  },
  "context": {
    "verificationId": "check-cancel",
    "side": "source",
    "caseId": "cancel",
    "inputSha256": "aaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa",
    "buildSha256": "bbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbb"
  }
}
```

## 打开详情并核对同次快照

```json
{
  "expectations": {
    "channels": {"route": 1},
    "effects": [{"channel": "route", "payload": {"target": "detail", "id": 7}}],
    "navigation": [{"target": "detail", "params": {"id": 7}, "anchors": ["detailTitle"]}],
    "capture": true
  },
  "actual": {
    "verificationId": "check-detail",
    "side": "target",
    "caseId": "open-detail",
    "inputSha256": "1111111111111111111111111111111111111111111111111111111111111111",
    "buildSha256": "2222222222222222222222222222222222222222222222222222222222222222",
    "runId": "run-detail",
    "triggerId": "tap-item",
    "triggerAt": 100,
    "channels": {
      "route": {"enabled": true, "source": "router-probe", "start": 90, "end": 200}
    },
    "events": [
      {"at": 101, "triggerId": "tap-item", "runId": "run-detail", "channel": "route", "payload": {"target": "detail", "id": 7}}
    ],
    "navigation": [
      {"seq": 1, "triggerId": "tap-item", "runId": "run-detail", "target": "detail", "params": {"id": 7}, "anchors": ["detailTitle"]}
    ],
    "capture": {
      "captureId": "frame-detail",
      "media": {
        "screenshot": "3333333333333333333333333333333333333333333333333333333333333333",
        "tree": "4444444444444444444444444444444444444444444444444444444444444444"
      },
      "events": [
        {"event": "loaded", "verificationId": "check-detail", "runId": "run-detail", "captureId": "frame-detail", "inputSha256": "1111111111111111111111111111111111111111111111111111111111111111", "buildSha256": "2222222222222222222222222222222222222222222222222222222222222222"},
        {"event": "consumed", "verificationId": "check-detail", "runId": "run-detail", "captureId": "frame-detail", "inputSha256": "1111111111111111111111111111111111111111111111111111111111111111", "buildSha256": "2222222222222222222222222222222222222222222222222222222222222222"},
        {"event": "ready", "verificationId": "check-detail", "runId": "run-detail", "captureId": "frame-detail", "inputSha256": "1111111111111111111111111111111111111111111111111111111111111111", "buildSha256": "2222222222222222222222222222222222222222222222222222222222222222"},
        {"event": "snapshot", "verificationId": "check-detail", "runId": "run-detail", "captureId": "frame-detail", "inputSha256": "1111111111111111111111111111111111111111111111111111111111111111", "buildSha256": "2222222222222222222222222222222222222222222222222222222222222222"}
      ]
    }
  },
  "context": {
    "verificationId": "check-detail",
    "side": "target",
    "caseId": "open-detail",
    "inputSha256": "1111111111111111111111111111111111111111111111111111111111111111",
    "buildSha256": "2222222222222222222222222222222222222222222222222222222222222222",
    "media": {
      "screenshot": "3333333333333333333333333333333333333333333333333333333333333333",
      "tree": "4444444444444444444444444444444444444444444444444444444444444444"
    }
  }
}
```
