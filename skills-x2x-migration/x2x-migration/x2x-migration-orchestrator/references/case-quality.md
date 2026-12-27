# 用例有效性与断言依据

在冻结前执行[场景预检](scenario-inputs.md)。按功能或验收项检查预期依据，核对操作、状态和输入是否能区分待验分支。仍需实际运行两端并复核原始记录。

## 标明断言依据

单次场景和分片路径可以通过 `assertionBasis` 标明部分或全部断言的依据。键指向当前声明的断言。单次场景使用 `expected:<通道名>`，分片路径使用 `assertion`。两者均可使用 `field:<字段名>`、`effect:<事件通道名>`、`behaviorEvidence`、`interactionCoverage` 和 [actionChecks](action-evidence.md)。

```json
{
  "expected": {"logic": {"total": 0}},
  "assertionBasis": {
    "expected:logic": {"kind": "test", "ref": "total#freeOrder"}
  }
}
```

- `kind` 可选 `test`（已有测试）、`source`（源端实现）、`source-run`（源端实测）、`computed`（独立计算）、`decision`（业务决策）或 `inferred`（待核实的推断）。
- `ref` 填可复核的测试名、源码位置、实测记录、计算规则或决策标识。审计时核实引用与断言的关系。未启用规划时由宿主核实依据，预检检查声明结构和断言归属。不要根据目标端结果编写预期。
- `inferred` 在预检中列为 `unverified-assertion`，进入复核。取得独立依据后，更新声明并重新预检。未经核实不能冻结或用于正式测试。
- 依据随场景或路径冻结，采集请求不直接传递这些引用。按业务语义保留字段中的 `0`、`false`、`null` 和空值，仍须提供完整的必需通道。

## 规划中核实引用

启用双端规划后，`source` 使用“源文件相对路径#完整符号”，必须能在已盘点源文件中定位。其他已确认的依据使用“输入资料 ID#记录 ID”。例如将 `{"kind":"reference","id":"total","path":"checks/basis.json"}` 加入 `inputs`，以下文件给出对应测试记录。

```json
{"assertions":[{"id":"freeOrder","caseId":"zero","kind":"test","field":"expected:logic",
  "value":{"total":0},"evidence":"订单测试 freeOrder 的零金额断言"}]}
```

核对唯一记录、类型、用例、字段、完整值及证据说明，`decision` 还须有 `status: "approved"`。事件通道按整个 `behaviorEvidence` 规则核对。`source-run` 须有 `executed: true` 及 `sourceSha256`、`inputSha256`、`actionsSha256`，依次对源文件摘要映射、输入、动作取规范 JSON 摘要。用例追踪保留依据摘要。引用不存在、含义冲突或引用空白文档时，先修正材料。引用核实不能代替源端实际运行、独立审计或决策人的授权。

## 复核区分度

`caseWarnings` 只列出 ID、操作位置或原因。成对出现的场景要核对 `caseId` 与 `relatedCaseId` 的实际区别。

- `duplicate-case` 表示仅 ID 不同。独立录制的样本、不同状态、不同测试资产应按各自实际来源声明。
- `same-assertions` 表示声明了分支条件的场景输入不同，断言及执行上下文相同。核对是否遗漏字段、动作结果或副作用。例如计费与免单都检查“请求成功”时，可补充金额和实际扣款次数。在业务结果确实相同时保留原断言。
- `empty-action` 表示动作列表中存在空白项。按项目适配器约定复核该操作的实际含义。无需操作的场景可直接声明空列表。

提示不影响预检结论、用例数量及复测范围。每个场景仍需独立执行。若确认需要调整已冻结范围，按原流程审批。

## 核对执行记录

计划中的跳过标记会阻止冻结。引用的断言记录如明确标为跳过、未执行或失败，即使引用文本匹配也不能作为有效依据。恢复冻结计划后，验证命令和验收入口会重新核对当前范围的声明。需要修订时按既有审批流程处理。

采集后核对构建、运行、观测、比较和审计回执顶层的执行状态。分片核对命令回执、检查项以及各维度的观测记录。执行标志使用布尔值。出现 `skip`、`skipped`、`blocked` 为真或 `executed`、`ok` 为假时，不能用该记录证明成功。顶层 `status` 为 `SKIP`、`SKIPPED`、`BLOCKED`、`ERROR`、`FAILED` 或 `FAIL` 也不能作为通过依据。若比较器给出具体的媒体差异或审计提供了明确发现，`FAIL` 按原流程进入修复或复核。业务载荷中的同名字段保留原意。

观测回执可选的 `inputSha256` 必须对应冻结输入。显式声明 `triggered` 时需为真，并提供可核对的 `triggerEvidence`（例如 `{"call":"submit","line":32}`）或按已声明的[业务取证协议](evidence.md)提交完整事件记录。单独的布尔值或空记录不能充当触发证据，附加说明不能代替规定的采集窗口与运行身份。
