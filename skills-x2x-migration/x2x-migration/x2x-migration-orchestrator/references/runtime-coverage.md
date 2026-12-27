# 跨状态行为与导航对账

对照[源码归属](../../x2x-source-analyst/references/coverage.md)、场景或路径、运行树和[业务事件](../../x2x-test-validator/references/behavior-evidence.md)检查漏测。声明树通道、字段、逐步动作、交互检查或业务采集截图时均可反查已采集的树。编排器在实际检查过程中生成只读诊断，使用当次原始回执。报告不能充当通过凭证，不会修改任务依赖、审批、复测清单或预算。

## 关联动作

- 在场景声明稳定的 `stateId`，省略时使用场景 ID。每个需要验证的状态保留独立 ID 和冻结输入。
- 单次运行沿用场景的 `factRefs` 和 `actions`。分片由任务负责源码归属，在同一验收项的具体路径 `actions` 中按需指明对应操作，避免按任务给全部路径计算覆盖。路径没有唯一对应动作时列入 `unbound`，复核其适用性。
- 每个操作用 `factRef`、`type` 和 `target` 对应源端事实 ID、操作和接收者。带业务行键的控件需在操作中指定相同的字符串 `itemKey`，即使视口中仅有一行也要核对。目标端控件改名时用既有 `interactionCoverage.idMap` 配对。定位口径和整树检查保持独立。
- 对需追踪的操作启用 `behaviorEvidence`。请求中的 `actionFacts` 提示采集器需要关联的动作和行键，`interactionIdMap` 提供目标端映射。单次运行在回执顶层，分片在每条路径对应端的记录上提供 `actionTrace`。下例展示一次实际触发的记录，标识取自当次执行。

```json
{
  "actionTrace": [{
    "factRef": "checkout", "type": "click", "target": "buy",
    "runId": "device-run", "verificationId": "本轮检查标识", "triggerId": "tap-buy",
    "triggerTree": {"id": "buy", "clickable": true},
    "treeSha256": "触发前树的规范化 JSON 摘要"
  }]
}
```

`target` 填本端实际控件 ID。列表操作还要带相同的 `itemKey`。若额外提供端、场景、输入或构建标识，须与本次业务回执一致。使用 [digest](../scripts/governance.py) 核对触发前树。单动作可直接引用本次已提交的 `beforeTree`，此时省略 `triggerTree`，分片须通过字段前置断言提交该树。操作后的树单列为 `after`，不能证明动作发生前控件可用。一个业务事件窗口只能归属一个明确触发。无法确认的操作类型、未导出能力和重复命中均保留待核对。

采用[连续路径](path-windows.md)时，`actionTrace` 可提交多条记录，每条增加 `stepId`，`treeSha256` 必须对应该步骤已复算的操作前树。可省略重复的 `triggerTree`。若提交 `triggerAt`，须与本步骤一致。缺少记录或同一步有多条记录时，该步骤不计触发。反查保留每帧的 `before` 或 `step-N` 标识，用 `stepId` 指明对应触发。报告 `pathWindows` 列出双端各步状态、时间和证据摘要。导航在每个步骤内按 `windowSeq` 核对，`seq` 表示整条路径的报告顺序。

## 从运行树反查入口

在 `inventory.entries` 按 `caseId`、`state`、`side` 和 `frame` 找到原始证据，再按树路径 `path` 定位控件。初始树为 `before`，完成操作后为 `after`。启用 `actionChecks` 时，已复算序列的中间树用 `step-N` 表示完成第 N 个动作后的状态。被确认的触发前树标记为 `trigger`，相同的初始帧只列一次。未复算或被阻断的步骤记录不能补足运行树。

每个可见宿主按实际导出的 `capability` 拆开反查。目标端沿用 `idMap`，被动子节点 ID 可作为宿主别名。按继承的行键区分同名控件，不按文本和出现顺序猜测。反查跳过隐藏、视口外、私密和不透明子树，行键和定位标识仅保留摘要。用 `factRefs` 查看候选源码事实，用 `declaredRefs` 核对当前路径声明。

同一帧内多处显式声明同一行键时，该行的入口留作歧义复核。不同宿主共用的装饰标签若不指向当前操作，不影响各自的唯一标识。反查还会检查别名和候选事实的冲突，因此即使 `actions` 中的直接定位和触发均已验证，反查仍可能提示 `ambiguous`。

| 诊断状态 | 复核重点 |
| --- | --- |
| `unmapped`、`undeclared`、`review-decision` | 分别核对运行时新增入口、有事实但当前路径未绑定的操作、与已有处置相遇的事实。沿原流程复核范围和审批。 |
| `anonymous`、`ambiguous`、`row-mismatch` | 核对稳定标识、候选冲突和业务行键。 |
| `disabled`、`unknown-action` | 核对禁用状态和采集器实际导出的动作属性。 |
| `matched`、`triggered`、`verified` | 分别表示已对上声明、已核实本端触发、已通过双端对账和完整验收。触发项的 `behavior` 记录本端业务结果。仅有别名或操作后可见不能证明触发。 |

`inventory.counts` 统计各端各帧的观测条目，`invalidFrames` 标记无法解析的树。反查结果不增加声明分母，不修改冻结事实、处置或正式结论。若两端都漏导某个入口，需从 `actions`、`unbound` 和 `reviewGroups` 反向核对，空清单不能证明已覆盖。

## 阅读报告

- 单次运行查看结果 `runtimeCoverage` 指向的报告，修复前后的分析分别保存在各自执行目录。进入审计时插件还会收到 `runtimeCoverage` 指向的预审材料，审计尚未通过时不计算已验证项。
- 分片复验和全量验证分别生成 `runtime-coverage-r<revision>.json`。重名时另建独立文件。按计划摘要、检查轮次和路径 ID 查阅。分片报告仅表示该片本次检查的范围。诊断文件无法保存时仍须完成正式验证和审计，回查原始记录以核实覆盖。
- `actions` 对照各状态两端的可见性、实际触发与结果，按 `reviewGroups` 查看同一事实在不同状态的缺口。通过完整验证、入口可用、触发明确且双端业务结果均符合预期时才计入 `verifiedActions`。
- `navigation` 从当前状态按 `seq` 展开，允许回跳。对照每端目的地、参数和锚点，区分缺少到达、额外到达、错序和参数冲突。额外边不进入声明分母。仅当路径整体通过且两端均验证成功时计入 `verifiedEdges`。报告不展示参数值，沿路径回查受控原始证据。
- 阅读 `interactionGaps` 和未绑定项，逐项核实未观测、只可见未触发、结果缺证或已确认差异。双端同时漏导仍需补证。按原审批流程处理新增范围，保留冻结样本和全部正式检查。局部[视觉试调](../../x2x-visual-aligner/references/visual-preview.md)不更新任何覆盖结论。
