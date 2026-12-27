# 双端观测预检与字段断言

使用可见树验证最终业务值时，在场景或分片路径中加入 `fieldChecks`。单次运行的场景还需启用 `tree` 通道。保留原有输入、逻辑断言和必需的界面证据。

## 冻结字段

以下片段验证商品行中的数量从 1 变为 2，同时核对列表顺序和错误提示。每端以自己的定位规则取值，共享同一份业务预期。

```json
{
  "fieldChecks": {
    "quantity": {
      "source": {"within": "cart", "itemKey": "book", "id": "amount"},
      "target": {"within": "cart", "itemKey": "book", "id": "quantity"},
      "attribute": "value",
      "before": 1,
      "expected": 2
    },
    "titles": {
      "source": {"within": "cart", "id": "title"},
      "target": {"within": "cart", "id": "title"},
      "kind": "list",
      "expected": ["图书", "文具"]
    },
    "errorVisible": {
      "source": {"within": "cart", "id": "error"},
      "target": {"within": "cart", "id": "error"},
      "kind": "exists",
      "expected": false
    }
  }
}
```

- 观察每帧中可见的节点。界面场景按实测视口裁剪，未提供实测视口的路径沿用 `interactionCoverage.viewport`。用 `within` 指定唯一父容器的 ID，再用 `itemKey` 指定该范围内唯一的业务行。行键去除首尾空白后须唯一，由后代继承。按 `id` 选择该行内的节点，避免用列表位置代替业务身份。
- 父节点禁用时，子节点声明可用也按禁用处理。无法导出语义的区域处于定位范围内或遮挡父容器时需补证。范围外的独立画布不影响局部取值，整树交互检查仍覆盖该画布。
- 默认 `kind` 为 `value`，读取唯一节点的标量属性，属性默认 `text`。显式 `null`、空串、数值、布尔值按 JSON 类型比对，属性缺失需补证。`list` 按树顺序提取各节点的同一属性，保留重复值。
- `exists` 确认单个节点是否出现，`count` 统计命中数量。二者都不读属性。断言消失、空列表或零个节点时，双端必须指定并实测可见的 `within` 容器，防止把进错页面当成空态。容器之外的行不会计入。
- 对短暂提示、无法导出语义的绘制区域或业务调用，使用适当的采集器或[事件探针](../../x2x-test-validator/references/behavior-evidence.md)。字段结果不替代完整树对比、资源、动作和副作用验证。

## 检查观测能力

```sh
python3 -B "$ENTRY/scripts/x2x.py" preflight "$PROFILE"
python3 -B "$ENTRY/scripts/x2x.py" preflight "$PROFILE" --plan "$PLAN"
```

可在工程配置的 `source`、`target` 分别声明 `fieldCapabilities`。按需提供以下字段，每项列表都表示该端在工程范围内支持的完整集合。动态生成的标识无法穷举时，省略相应列表。

| 声明 | 检查范围 |
|---|---|
| `attributes` | 运行树导出的属性名，包含定位所需的 `id`、行键 `itemKey` 与读取的属性 |
| `nodeIds` | 声明可定位的控件和容器 ID |
| `actions` | 场景动作名称或结构化动作的 `type` |
| `probes` | 已接入的业务通道，包括预期零调用的通道 |
| `beforeTree`、`navigation` | 布尔值，分别表示能否采集操作前树及导航到达记录 |

预检按端、场景或路径、字段汇总 `issues` 和 `pending`。明确缺少能力时返回 `GAPS`。分片配置若声明 `capabilities`，还会核对运行树和截图通道。声明满足或细节未知时仍需实测，`READY` 只表示静态检查未发现矛盾。预检不会触发设备、模型或业务动作。

## 同次取证

按[采集与复测规则](evidence.md)提交当前执行、构建和输入身份。采集请求中的 `fieldChecks` 仅包含端侧选择器、读取方式和是否需要前帧。单次运行通常将操作后的树放入 `observations.tree`，声明了 `before` 时另在回执顶层提交 `beforeTree`。[浏览器同帧采集](browser-verification.md)若请求 `collection.afterTree`，保留操作前的 `observations.tree`，在回执顶层提交操作后的 `afterTree`。分片按端分别在 `tree`、`beforeTree` 引用对应的独立原始文件。可在同一回执的 `fieldValues` 申报全部操作后字段值。

控制器从原树重新取值。初态不符、证据不可读、命中歧义、密码节点、不可见语义或申报与实测冲突时返回 `BLOCKED`。可信实测与冻结预期不同才产生字段差异，按源端冲突或目标端修复处理。问题清单只显示业务字段名、阶段和原因。字段名和场景 ID 使用非敏感标识，采集端负责在落盘前保护敏感信息。
