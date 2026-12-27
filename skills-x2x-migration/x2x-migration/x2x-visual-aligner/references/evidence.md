# 双端采集与视觉复核

宿主按场景、设备、输入、视口和状态组织原始证据。浏览器使用[自动降级协议](../../x2x-migration-orchestrator/references/browser-verification.md)。移动设备可选[采集适配器](../adapters/mobile/references/capture-hook.md)与[预览引导](../adapters/mobile/references/preview-capture.md)。其他平台由项目提供设备工具。VISUAL 是已安装的视觉角色目录，OUT 是当前用例的独立证据目录。像素工具依赖 Pillow。

```bash
python3 -B "$VISUAL/scripts/compare_screenshots.py" --source "$SOURCE_IMAGE" --target "$TARGET_IMAGE" \
  --out-json "$OUT/metrics.json" --out-diff "$OUT/diff.png"
python3 -B "$VISUAL/scripts/ui_visual_score.py" --reference "$SOURCE_IMAGE" --candidate "$TARGET_IMAGE" \
  --profile generic --out "$OUT/score"
```

## Verification rules

1. Compare the same state on both sides. Repeat per transition. Match viewport, scale, content, locale, theme and fonts. Preserve raw files. Never crop, resize or discard a region to conceal a mismatch.
2. Pair screenshots with DOM or semantic trees, callbacks, input receipts, resource hashes and actual API results. Use synchronized recordings for transient behavior. Treat normalized scores as advisory. Use the mobile-app preset only when its excluded top region is justified.
3. Require explicit approval before sending screenshots to a model. The optional [semantic inspector](../scripts/semantic_visual_inspect.py) uses a separate runtime configuration. Redact private data and preserve unassessed scope if a channel is unavailable.

## 从运行树查找遗漏交互

在单次运行的场景或分片计划的测试路径中冻结 `input` 和 `interactionCoverage`。使用 `{}` 按相同标识检查。跨端标识不同时可用 `idMap` 声明源到目标的一对一映射。同一操作宿主下映射的所有子标识必须指向同一个目标宿主。映射只协助定位，检查范围仍包含两端树中导出的其他可见控件。单次运行仍会独立比对完整的 `tree` 通道。若要排除屏外节点，使用与采集一致的物理视口。

```json
{
  "input": {"product": "A"},
  "interactionCoverage": {
    "viewport": [360, 800],
    "idMap": {"save": "bookmark"}
  }
}
```

按相同初态、输入和视口分别采集。单次运行通过 `observations.tree` 交付一棵树，分片观测的每端 `tree` 提供对应文件的 `path` 和 `sha256`。多步动作按状态分别取证。平台适配器负责把原始语义转换成以下形式，并保留原始文件。仅有图片、文本列表或标记字符串时需补采结构化语义。

```json
{
  "attributes": {"itemKey": "A", "rectFormat": "xywh", "coordinateSpace": "app-content", "unit": "px"},
  "children": [
    {
      "attributes": {"id": "save", "clickable": true, "enabled": true, "longClickable": true, "bounds": [16, 40, 100, 48]},
      "children": [{"attributes": {"text": "收藏"}}]
    },
    {"attributes": {"id": "share", "clickable": true, "enabled": true}}
  ]
}
```

- 节点属性可直接放在节点上，或放在 `attributes` 中，同一节点只用一种形式。子节点用 `children` 数组，叶节点可省略。用 `visible`、`hidden` 与 `bounds` 标明可见范围。矩形使用父节点声明的 XYWH，分别表示左上角、宽高。无可用语义的绘制区域标记 `opaque: true`。
- 使用稳定的 `id` 和列表行的字符串业务键 `itemKey`，后代继承行键。无标识时可用唯一的 `label` 或 `text`。静态子标签归到实际操作宿主，独立按钮单独检查。重复项无法唯一定位时补齐标识并重采。敏感值在采集端脱敏，密码节点标记 `password: true`。
- 保留实际导出的布尔值 `clickable`、`longClickable`、`editable`、`scrollable`、`checkable`、`enabled`、`selected` 和 `checked`。未导出的属性留空，避免把未知值写成 `false`。
- [交互检查器](../../x2x-migration-orchestrator/scripts/interaction_coverage.py)按原树路径返回 `matches`、`issues` 与 `summary`。根为 `0`，其第二个子节点为 `0/1`。示例中即使只声明了收藏，目标分享按钮明确失去点击能力也会产生 `FAIL`。若未导出点击属性、配对有歧义、存在额外入口或无法读取语义，则返回 `BLOCKED`，同时保留已确认的差异。补证后以原场景复测。

`PASS` 只说明本帧已导出的交互属性一致。若两端都漏导某一入口，仍需回查源端事件绑定并补测。实际动作后的业务结果按[运行时业务证据](../../x2x-test-validator/references/behavior-evidence.md)独立核实。

比较器优先读取截图旁的 `<state>.capture.json`。双方声明应用内容空间时，按各自的 XYWH 像素区域取图，预裁图直接使用，禁止叠加估算顶部裁剪。主回执与嵌套证据须一致。采集失败、单端缺少声明、摘要与实际文件冲突或按宽度归一化后仍需截去内容时阻塞。旧的无回执移动端估算仅用于辅助诊断。
