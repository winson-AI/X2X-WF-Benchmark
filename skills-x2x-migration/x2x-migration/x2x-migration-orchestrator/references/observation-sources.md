# 同次执行的多来源观测

同一操作可能同时产生界面树、业务输出和事件记录。用 `observationSources` 在场景或分片路径上声明每端必须提供的探针和观测项。各探针提供独立的原始文件，控制器核对身份后，按原有通道规则复算。未声明的一端沿用原观测协议。

## 冻结采集范围

下面的单次场景片段要求界面探针保存树和原件，两个记录器独立报告业务值。场景仍需声明对应的 `channels`、`input`、独立预期和原有必需项。

```json
{
  "observationSources": {
    "source": {"ui": ["channel:tree", "treeOrigin"], "app": ["channel:logic"], "monitor": ["channel:logic"]},
    "target": {"ui": ["channel:tree", "treeOrigin"], "app": ["channel:logic"], "monitor": ["channel:logic"]}
  }
}
```

| 可用位置 | 观测项 | 复算规则 |
|---|---|---|
| 单次 | `channel:通道名` | 合入已声明的 `observations`。截图、视频和操作后截图仍由原媒体通道提交 |
| 分片 | `tree`、`screenshot` | 仅允许路径所需的文件引用，仍核验原件、用途及独立性 |
| 两种模式 | `fieldValues`、`behaviorEvidence`、`actionEvidence` | 分别对应已冻结的[字段](field-checks.md)、[业务事件](evidence.md)、[逐步动作](action-evidence.md)。整项提交，不能拼接不同事件窗口或步骤 |
| 两种模式 | `beforeTree` | 适用于前置字段或逐步动作。单次传树，分片传文件引用 |
| 两种模式 | `afterTree` | 适用于逐步动作，交叉核对最后一帧。单次传树，分片传文件引用 |
| 两种模式 | `treeOrigin` | 与同一探针的规范化树一起提交，用于回查转换前的原件 |

单次请求的 `collection.observationSources` 仅列当前端。分片请求的路径按端列出 `observationSources`。采集要求不含断言值。主回执保留执行状态、已消费输入、原有的动作和上下文等必需字段，并显式提供 `runId` 和 `observationRefs`。后者按探针名映射到文件引用，每项仅含 `path` 和 `sha256`。单次相对该用例的输出目录，分片相对请求的产物根。单次构建须给出实际 `buildSha256`，分片仍需 `build` 文件。使用浏览器时，由能保存文件的可信项目插件提供这些引用。

## 记录与复核

单个探针文件可按下列方式构造。这里的 `context` 包含本次 `caseId`、`side`、`verificationId`、`inputSha256` 和 `buildSha256`。相同执行内共用 `runId`，换端、换路径或重试均需新身份和独立文件。

```python
record = dict(context, runId=run_id, probe="ui", values={
    "channel:tree": normalized_tree,
    "treeOrigin": {"raw": raw_file_ref, "treeSha256": digest(normalized_tree)}
})
```

`raw` 引用转换前的独立文件。文件摘要取原始字节，规范化树摘要按 [digest](../scripts/governance.py) 计算。分片从 `tree` 引用读回 JSON 再计算。摘要可核对记录间的关联，转换语义与采集器独立性仍由可信宿主和审计角色复核。

- 先核对主回执执行状态、输入和动作。跳过执行按 TEST 补证，输入不一致按 DATA 校准。探针名称和观测项必须与声明完全一致。缺件、越界、混用执行身份或摘要失效时按 TEST 补采。不能由探针代报执行结果。
- 主回执和探针，或多个探针对同一项给出不同 JSON 值时转 REVIEW。比较时区分类型和数组顺序。独立文件分别核验摘要，再比较规范化树内容或截图字节摘要。冲突诊断仅列标识和观测项。已确认的源端冲突与目标端差异按[原有路由](evidence.md)处置。
- 仅当多条独立路径按设计应得到相同业务结果时，在各自声明中加入同名的 `"observationAgreement": {"group":"checkout","slots":["channel:logic"]}`。仅比较本轮同端、同构建、同输入、相同初态标识、条件和操作步骤下共同声明的项。运行会话还需匹配本端入口与复位初态。动作顺序参与比较，前置条件集合中的排列顺序、空列表的省略、步骤名称及预期值不影响分组。可选逻辑、接口（`channel:api`）、字段集合及业务事件（按窗口顺序比较通道、载荷、目的地、参数和锚点，忽略执行元数据）。单次场景还可指定在 `expected` 中有独立断言的业务通道，例如 `channel:balance`。树、媒体、组件、交互和资源不参与业务值分组。路径各自保留独立验收、运行身份和证据，复核只列本次发生冲突的路径。分片跨命令冲突也不能通过。
- [交付复核](delivery-review.md)可以定位通过后丢失或变化的探针原件。保留原有记录，重新执行受影响的验证与审计。
