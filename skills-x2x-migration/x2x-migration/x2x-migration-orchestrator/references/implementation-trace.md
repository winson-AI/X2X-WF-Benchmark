# 从源码行为追踪到实现和测试

先完成[源码事实归属](../../x2x-source-analyst/references/coverage.md)。需要对一个功能内的分支、转换或副作用逐项核对时，在单次场景或通用分片路径声明 `implementationTrace`。未声明的事实仍沿用原有验收要求。

## 冻结关联

例如，订单提交时根据输入折扣计算应付金额，再将结果写入请求。分片可在路径上声明下列两项关联。

```json
{
  "implementationTrace": [
    {"taskId":"checkout","factRef":"price-rule","targetRef":"calculate",
     "inputPath":"order.discount","outputRef":"field:amount"},
    {"taskId":"checkout","factRef":"submit-order","targetRef":"serialize",
     "inputPath":"order.discount","outputRef":"effect:submit"}
  ]
}
```

- 每条声明引用本验收项中指定任务的 `factRefs`。单次运行直接引用当前场景的事实，省略 `taskId`。
- `targetRef` 标识执行转换或业务操作的目标实现。多个事实可引用相同目标。一个事实有多处实现时，每处单列。完全重复的关联会被拒绝。不同验收项可分别使用同名目标。在同一验收项内跨任务共用目标时，冻结前会检查这些任务是否有共同的生产文件可用于该目标。
- `inputPath` 与 `outputRef` 可一起省略。输入按[冻结样本](scenario-inputs.md)的字段路径查找，缺失分支需用 `when` 明确声明 `missing`。输出引用本场景或路径的 `field:<字段>`、`effect:<事件通道>`，单次运行还支持 `expected:<通道>`。名称与[断言依据](case-quality.md)一致。保留原始输入、实测事件和字段重算，不能用转换说明推断测试结果。
- 通用分片若直接复用已有实现，在任务中填写 `reuseEvidence`，并在对应关联上增加 `reuse`，含目标相对路径 `path` 与文件摘要 `sha256`。复用文件必须位于所有任务的写入范围之外，验证时核对已冻结的路径及内容。任务只负责交付测试或没有写入范围时，关联已有生产代码也需要填写 `reuse`。

## 定位目标实现

单次运行由 `target.analyze` 在原有 `anchors` 之外返回 `targets` 数组，作用域为本次分析。分片使用通用实现台账中同一验收项的 `targets`。例如下面的记录将 `calculate` 绑定到实际计算金额的符号。摘要占位值应替换为真实文件和片段的 SHA-256。

```json
{
  "traceId":"calculate", "path":"domain/price.ts", "symbol":"payable",
  "lineStart":12, "lineEnd":18,
  "sha256":"<文件摘要>", "snippetSha256":"<片段摘要>"
}
```

`traceId` 在对应作用域内唯一。行号从 1 开始，含首行和末行。按原文件逐行取 UTF-8 字节，保留行尾换行符及原始换行格式。符号必须出现在指定片段中。每次修复后按当前代码重新定位和计算摘要。

单次运行按用例的 `mapping` 核对文件，分片按任务 `writeFiles` 或明确的只读复用依据核对。当前及历史迁移控制目录、冻结的测试原件和交付的测试文件都不能用作实现位置。验证时按文件系统标识检查硬链接等别名，避免将同一测试文件当成生产代码，或将其他分片的写入文件当成只读复用。

## 复核与影响分析

- 单次运行在各次尝试目录查看 `implementation-trace.json`。有明确关联时，目标分析返回的文件摘要须与本次生成结束时的清单一致。独立审计插件通过 `implementationTrace` 接收当前报告路径。不同候选实现分别取证。
- 分片请求验证时查看 `implementation-trace-r<轮次>.json`。显式声明的关联按 `execution_state.json` 的 `implementationTraceSha256` 查阅 `frozen/<摘要>.json`。验证和终审在各自的基线上重新核验位置、文件、代码片段和测试归属。审计时以冻结副本为准。
- `links` 可按事实和路径 ID 回查输入、断言及本轮实测。报告不复制输入值、预期值或代码内容。`unlinked` 提示哪些已归属的事实缺精确实现关联。`pathsByFile` 可从变更文件反查涉及的路径，实际回归仍覆盖全部既定范围。
- 移动专项台账继续使用既有 `behaviorMappings` 与 `dataFlowMappings`。通过 `behaviorFlows` 查看行为、数据流与本轮验收项的关联。同一数据流经过多个实现时，按台账中的 `fromTarget` 和 `toTarget` 逐段列出。无需增加通用追踪字段。

行段和摘要只能确认代码位置与内容。独立审计仍要确认符号承担了对应行为、业务流实际经过该实现，以及两端实测证据满足验收要求。
