# 连续路径的业务窗口

需要在一次执行中核对多个操作的中间状态、副作用和实际到达时，单次场景与分片路径共用以下协议。每个窗口绑定同一端、同一输入、同一构建和同一次执行中的一个操作。独立的单次触发可用[单窗口业务证据](../../x2x-test-validator/references/behavior-evidence.md)。连续路径中即使只有一步会触发业务，也建议用 `windows` 指定 `stepId`，将探针起止时间约束在对应步骤内，避免把后一步的事件归给前一步。

单窗口与多窗口使用相同的时间边界。提供步骤或帧时间时，保留触发步骤的相邻帧时间，所有记录器都须在该区间内启动和结束。事件不能跨到另一操作。独立触发且完全没有时间轴的路径保留触发身份校验，此时无法证明逐帧时序。

使用 `runtimeSession` 且没有逐步树检查时，业务触发时间须对应实际派发记录中的一次操作，窗口不能覆盖相邻操作。两端核对同一操作序号，时间戳使用各自会话的时钟。

## 冻结步骤

沿用[逐步操作](action-evidence.md)中的面板示例。在 `expand` 和 `collapse` 两个步骤上各加 `"trigger": true`，将以下声明放在 `actionChecks` 同级。

```json
{
  "behaviorEvidence": {
    "windows": [
      {
        "stepId": "expand",
        "channels": {"request": 1, "save": 0},
        "effects": [{"channel": "request", "payload": {"panel": "details"}}],
        "navigation": [{"target": "details", "params": {}, "anchors": ["title"]}]
      },
      {
        "stepId": "collapse",
        "channels": {"request": 0, "save": 0},
        "effects": [],
        "navigation": []
      }
    ]
  }
}
```

- 按执行顺序为每个触发声明一个窗口，`stepId` 对应步骤的唯一 `id`。可以在两次触发之间保留仅核对操作和状态的步骤。重试同一业务操作也要分配不同的步骤 ID。
- 每个窗口独立声明探针、次数、事件顺序和可选到达序列。禁止混用顶层单窗口断言。可在 `windows` 同级声明 `capture: true`，沿用整次运行的快照核对。
- 采集器在单次请求的 `collection.windows` 或分片请求的 `paths[].windows` 读取步骤 ID、通道名称列表和导航开关。外层 `channels` 列出所需探针的并集。预期次数、载荷和目的地只留给控制器。
- 输入和业务对象沿用冻结的 `input`、`actions`、`itemKey` 与接收者映射。按 `actionChecks[].after` 复算每步字段。需要核对过渡画面或布局时，可让 `visualChecks.frames[].step` 和 `layoutChecks` 的组件步骤引用相同 ID。

## 记录同一条时间线

用相对本次采集起点的毫秒数记录时间，允许非负有限小数。所有步骤，包括无业务窗口的步骤，均在 `actionEvidence.steps[]` 提交 `triggerAt`，在相邻的 `actionEvidence.frames[]` 提交 `at`。浏览器适配器分别从 `act` 返回触发时间和从 `read` 返回状态时间。

`behaviorEvidence` 的回执保留整次执行的 `verificationId`、`side`、`caseId`、`inputSha256`、`buildSha256`、`runId` 和按需提交的 `capture`。在其 `windows` 中按声明顺序提交实测窗口。下例展示从 0 到 100 毫秒、从 100 到 180 毫秒的两个相邻操作对应的窗口。

```json
[
  {
    "stepId": "expand", "triggerId": "open-1", "triggerAt": 10,
    "channels": {
      "request": {"enabled": true, "source": "client", "start": 0, "end": 95},
      "save": {"enabled": true, "source": "store", "start": 0, "end": 95}
    },
    "events": [{
      "runId": "run-A", "triggerId": "open-1", "eventId": "run-A-request", "at": 11,
      "channel": "request", "payload": {"panel": "details"}
    }],
    "navigation": [{
      "runId": "run-A", "triggerId": "open-1", "eventId": "run-A-arrival", "at": 45,
      "seq": 1, "target": "details", "params": {}, "anchors": ["title"]
    }]
  },
  {
    "stepId": "collapse", "triggerId": "close-1", "triggerAt": 110,
    "channels": {
      "request": {"enabled": true, "source": "client", "start": 100, "end": 175},
      "save": {"enabled": true, "source": "store", "start": 100, "end": 175}
    },
    "events": [],
    "navigation": []
  }
]
```

1. 核对每步真实的 `triggerId` 和 `triggerAt`。每个通道须满足 `before.at <= start <= triggerAt < end <= after.at`。等待业务完成或达到已审观察期限再采集后帧。异步事件无法归属时补证，禁止重排时间线。
2. 即使预期零次调用也要保留有效的探针和空事件列表。事件按时间排序且位于触发至各自通道结束的区间内。导航按窗口从 1 编号，以实际到达为准，时间在触发至本窗口最后一个已声明通道结束之间。额外探针不能延长到达时限。
3. 事件和到达各自提交原始记录的唯一 `eventId`。同一记录不能跨通道、步骤、端或复测重复计数。保留原始日志、探针与媒体，禁止通过改写标识复用旧记录。
4. 缺证、时间越界、触发不符或事件复用返回 `BLOCKED`。有效观测下的次数、载荷或到达差异返回 `FAIL`，结果中可按 `step` 和 `field` 定位。路径仍须通过双端全部检查和原有审计。查看[运行覆盖](runtime-coverage.md)中的 `pathWindows` 复核时间与证据摘要。
5. [多来源观测](observation-sources.md)启用 `behaviorEvidence` 一致性核对时，逐窗口比较事件通道、载荷与实际到达的目的地、参数、锚点。步骤别名、独立执行标识、事件 ID 与时间值可不同。将事件或导航记录移至另一个窗口仍会报告冲突。
