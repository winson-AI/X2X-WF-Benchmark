# 多步骤操作和中间状态

当最终结果相同但中间过程也要验收时，在场景或分片路径上同时冻结 `input`、`actions` 和 `actionChecks`。控制器对两端分别验证每次操作，沿用[原有验收流程](evidence.md)。已有业务、交互、输入和媒体要求继续生效。`actionTrace` 仅用于覆盖诊断。

## 声明步骤

下面的片段要求面板打开后再关闭。即使两次操作后的最终状态与初始状态一致，也要证明中间确实出现过展开态。

```json
{
  "input": {"panel": "details"},
  "actions": [{"type": "click", "target": "open"}, {"type": "click", "target": "close"}],
  "actionChecks": [
    {
      "id": "expand",
      "source": {"id": "open", "required": ["details"], "forbidden": ["busy"]},
      "target": {"id": "show", "required": ["details"], "forbidden": ["busy"]},
      "after": {"expanded": {
        "source": {"id": "details"}, "target": {"id": "details"},
        "attribute": "expanded", "before": false, "expected": true
      }}
    },
    {
      "id": "collapse",
      "source": {"id": "close"},
      "target": {"id": "hide"},
      "after": {"expanded": {
        "source": {"id": "details"}, "target": {"id": "details"},
        "attribute": "expanded", "expected": false
      }}
    }
  ]
}
```

- `actionChecks` 与非空 `actions` 按顺序一一对应，步骤 `id` 唯一。动作可用字符串，或带 `type` 的对象。对象若含 `target`，其值须与源端接收者 ID 一致。两端分别指定接收操作的节点 `id`。列表项使用相同的 `itemKey`。若 `interactionCoverage.idMap` 显式映射了源端接收者，目标端必须使用该映射。绑定 `factRef` 的动作还须携带源端 `target` 和对应的行标识，未映射时两端接收者同名。
- 每步的 `after` 至少包含一项[字段断言](field-checks.md)。`expected` 检查操作后状态，可选 `before` 检查紧邻的操作前状态。已有字段类型、可见容器、行定位、歧义和隐私规则均适用。
- 若声明 `behaviorEvidence`，每个业务窗口只能对应一个标有 `"trigger": true` 的步骤，并核对真实 `triggerId`。在一条路径内连续核对多个触发时，使用[按步骤声明的业务窗口](path-windows.md)。操作回执不能替代事件、零调用或导航证据。
- 单窗口沿用原有时间要求。若步骤另外记录 `triggerAt`，它必须与对应业务回执中的触发时间一致。若相邻帧提供 `at`，按已提供的边界核对 `before.at <= triggerAt < after.at`。单窗口探针允许提前开启。

预检按端核对 [fieldCapabilities](field-checks.md) 中声明的动作、节点、属性及操作前采样能力。每次派发都依赖实时前态，故显式声明 `beforeTree: false` 会阻止逐步检查，即使字段只断言操作后状态。长按接收者支持 `longClickable` 和 `long-clickable`。未声明的能力留待实测。步骤树随操作回执提交，单独启用逐步检查无需添加最终 `tree` 通道或额外的 `beforeTree` 文件。

## 可信宿主逐步执行

单次请求从 `collection.actionChecks` 读取本端列表，分片请求从 `paths[].actionChecks[side]` 读取。每项包含 `id`、`command`、`required`、`forbidden`、`trigger` 和 `fields`。`command` 包含完整的 `action` 和本端 `receiver`，后者仅含 `id` 与可选的 `itemKey`。`fields` 仅给出采集要求，预期值留在控制器。

1. 操作前获取当前可见状态树。用 [guard](../scripts/action_evidence.py) 的 `guard(step, tree, viewport)` 或等价检查确认接收者唯一、可见、可操作，且不处于私密、遮挡或禁用状态。每个 `required` 标识必须唯一可见，每个 `forbidden` 标识都必须不出现。检查异常、状态改变或目标不明确时立即停止，重新采集，禁止在定位不明确时点击或自动重试。
2. 使用实际接收者执行一次操作，记录真实命令与触发标识。点击、长按、输入、滚动和变更等按[交互能力](../scripts/interaction_coverage.py)核验。非界面操作可由适配器将服务、命令入口和输出映射到同样的结构化树，自定义动作要求接收节点实测 `enabled: true`。
3. 紧接着采集操作后的状态，作为下一步的前态。保持采样不可变，禁止根据计划推算中间值。宿主负责真实触发、构建、采集完整性和敏感值脱敏。控制器重新检查每步的身份、操作、相邻状态和字段断言。

[浏览器宿主](../scripts/computer_use.js)启用逐步检查时，`adapter.read` 每次返回的状态必须包含 `tree`。`adapter.guard(tab, step, tree, context)` 必须在派发前完成上述检查并返回 `true`。宿主发现采集或检查期间计划被改写时停止派发。

`adapter.act(tab, action, context, step)` 返回 `{executed: true, command, triggerId}`。若另附步骤 `id`、`runId` 或执行上下文字段，须与本步及本次执行一致。`adapter.summarize` 交付以下记录，宿主逐一核对采样树、步骤 ID、执行状态、命令及触发标识。未声明逐步检查的适配器沿用原调用方式。

## 对齐动作前后的业务状态

对每步 `after` 中的逻辑字段，沿用双端各自的选择器和属性，在相邻前帧读取同一字段。声明了 `before` 时两端仍须分别满足冻结断言。未声明时，单次运行和分片复验用源端前帧的字段状态摘要核对目标端。按用例与步骤隔离，诊断中不暴露字段原值。

例如源端点击后才出现合计，目标端初始帧已经显示合计。即使两端末值相同，首帧差异仍按数据准备问题阻塞。后续步骤的前帧属于上一步实测结果，差异转入实现修复。源端重复操作后值不变时，目标端允许同样保持不变。在未声明 `before` 的前帧，弹窗容器或列表项尚未创建时，按字段尚未出现处理。目标端提前存在该字段仍会产生差异。已出现但值为空的字段与尚未出现的字段分别核对。容器或列表项有歧义、受保护或被遮挡时阻塞。显式前态和全部后态继续按原规则要求可核实的选择器和断言。

## 提交与复核

单次运行的两端构建回执提供 `buildSha256`，观察响应在 `observations` 同级提交 `actionEvidence`。分片路径每端提供实际 `build` 文件引用、`runId`（业务路径可取自业务回执）和 `actionEvidence`。

| 记录 | 必填内容 |
|---|---|
| `actionEvidence` | `caseId`、`side`、`inputSha256`、`buildSha256`、`verificationId`、`runId`、`frames`、`steps`。和同次字段、业务及构建证据共享执行身份 |
| `frames[]` | 按时间排列的初始树和各步操作后的树。每项含独立且不得复用的 `id`、`runId`、`verificationId` 和内联 `tree` |
| `steps[]` | 按计划顺序记录步骤 `id`、`runId`、`verificationId`、本次执行内唯一的 `triggerId`、`executed: true`、实测 `command`、`before` 与 `after` |
| `before`、`after` | 分别引用此步紧邻的前后两帧，含帧 `id` 和按 [digest](../scripts/governance.py) 对树的 JSON 值计算的 `sha256` |

有独立首尾树证据时，首尾帧必须与它们一致。即使没有声明整树通道，单次提供的 `observations.tree` 和分片提供的 `tree` 仍参与末帧核对。分片的 `beforeTree`、`tree` 和 `afterTree` 均为文件引用。浏览器动作前同帧采集保留原树与截图，并按请求补交操作后的 `afterTree`。仅为动作采集的内联树无需增加最终树通道。

缺帧、跳步、身份冲突或命令不符走 TEST 补证。首帧初态不符走 DATA 校准。第二步起，已测得的前置字段差异属于上一步产生的中间状态差异。已证实的源端差异沿用源端冲突流程，目标端差异按原样本复测。单次判定见 `verification/<用例 ID>/actions.json`，分片按 `sourceActions` 和 `targetActions` 分别记录。

## 事件采样

可用[源端事件路径](event-path.md)生成动作和中间断言。按需在步骤上声明 event 或 effectLinks，核对真实触发间隔和接收者与业务事件的关联。浏览器宿主同样需要每个边界的实际时间。

当用例声明 [executionChecks](live-verification.md) 时，启动、动作触发、动作前后帧和结束采集在同一时间轴上核验。每一步还需按冻结动作与实测后帧分别提供摘要。
