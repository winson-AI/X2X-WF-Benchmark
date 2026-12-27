# 组件级视觉试调

在实施或修复过程中，对同一页面状态的多次候选渲染进行只读比较。每次检查选定组件、前后相邻的可见同级节点、整个视口以及全树交互。手动试调由实施者在获准写入的文件内进行。不向设备发送操作，不加载模型，不登记构建或回执，不变更重试次数和待复测样本。

## 准备参考帧

1. 用可信的工程采集器在源端复现选定场景。核对实际加载的构建、消费的输入、页面身份和稳定状态。保留同次截图、[规范化运行树](evidence.md)与帧清单。先在采集端脱敏。
2. 在独立的诊断目录准备计划。固定参考清单原始字节的 SHA-256 和源构建摘要。源构建、输入、页面状态或环境发生变化时重新采集并核对参考帧。
3. 每轮由宿主为新目标采集分配唯一标识，重新加载当前候选，核对目标构建，保存新的目标帧清单。把预先分配的标识和实际候选构建摘要传入命令。工具核对记录之间的一致性。宿主负责保证标识新鲜、真实加载与数据来源，不能给旧文件重新标记。

以下是帧清单格式。摘要占位符均替换成小写十六进制 SHA-256。两端分别提供独立的文件。目标端使用 `"side": "target"` 及自己的构建摘要、运行标识、采集标识和文件引用。文件路径相对各自的清单目录，不能越界、使用符号链接或共用同一个文件。

```json
{
  "side": "source", "stable": true,
  "runId": "sample-run", "captureId": "sample-frame", "buildSha256": "源构建摘要",
  "context": {
    "caseId": "details", "state": "loaded", "inputSha256": "实际消费输入摘要",
    "viewport": [360, 800], "scroll": [0, 0],
    "density": 2, "fontScale": 1, "locale": "zh-CN", "theme": "light"
  },
  "screenshot": {"path": "frame.png", "sha256": "截图文件摘要", "captureId": "sample-frame"},
  "tree": {"path": "tree.json", "sha256": "树文件摘要", "captureId": "sample-frame"}
}
```

`context` 与计划逐字段严格一致。输入按[冻结输入规则](../../x2x-migration-orchestrator/references/evidence.md)计算摘要。项目可在上下文中增加可比条件，例如动画时点、字体和语言环境。计划、帧清单与树使用无重复键、数值有限的 JSON。

视口、滚动偏移和组件边界使用物理像素。截图支持原始静态 PNG 或正向 JPEG，尺寸必须匹配视口。比较按每通道 8 位的 RGBA 进行。遇到 16 位 PNG 时会返回 `INCOMPLETE`，避免截断低位后漏报差异。此时保留原件，使用支持该位深的工具复核。

## 选择组件

```json
{
  "sourceFrameSha256": "参考帧清单文件摘要", "sourceBuildSha256": "源构建摘要",
  "context": {
    "caseId": "details", "state": "loaded", "inputSha256": "实际消费输入摘要",
    "viewport": [360, 800], "scroll": [0, 0],
    "density": 2, "fontScale": 1, "locale": "zh-CN", "theme": "light"
  },
  "anchor": {"id": "pageTitle"},
  "components": [{"id": "price", "itemKey": "first", "attributes": ["text", "fontSize"]}],
  "idMap": {"price": "amount"},
  "interactionIdMap": {"save": "bookmark"}
}
```

用稳定的页面节点作为 `anchor`，避开试调区域。组件和页面锚点均按唯一 `id` 定位，重复列表可加 `itemKey`。可选的 `idMap` 只映射视觉节点，`interactionIdMap` 沿用交互检查的一对一操作宿主映射。两端有任一端导出文字、角色、值、颜色、字体、边距、样式或资源摘要时，工具会检查对应属性。用 `attributes` 指定两端都必须导出的属性，可选字段见[脚本](../scripts/visual_preview.py)的 `DISPLAY_FIELDS`。图标或字体差异还应核对资源摘要与实际使用位置。

映射时按业务行检查唯一性。已改名的组件与沿用原名的组件若指向同一目标节点，需要重新定位。项目特有的显示属性可由适配器归入 `style` 对象，按 JSON 类型和内容整体比较。必测属性不能为 `null`。已导出的 `resourceSha256` 必须为小写十六进制 SHA-256 摘要。两端同时缺少有效值也需补证。

## 运行与复验

`VISUAL` 是已安装的视觉角色目录，`ENTRY` 是已安装的编排角色目录。两个角色同级安装时可省略 `--entry`。此命令按需使用 Pillow。将输出保存到本轮独立诊断目录，禁止把输出路径指向正式产物。

```bash
python3 -B "$VISUAL/scripts/visual_preview.py" --entry "$ENTRY" \
  --plan "$PLAN" --source "$SOURCE_FRAME" --target "$TARGET_FRAME" \
  --target-build "$BUILD_SHA256" --target-capture "$CAPTURE_ID"
```

- 预览计划可复用正式路径的 `visualChecks.statusBarPx`。每端帧清单按[内容区协议](../../x2x-migration-orchestrator/references/fidelity-checks.md)提交 `captureSpace`，其中 `captures` 只包含该帧 `screenshot` 的原件摘要。保持内容视口、树坐标与正式验收一致。
- `screen` 给出内容视口逐像素差异数量、比例、最大通道差和变化外接矩形。屏幕与组件的 `region` 统一为应用内容像素 `[x,y,width,height]`。比较覆盖 RGBA 全部通道，无缩放、裁剪豁免或评分阈值。
- `components` 以计划下标和两端树路径定位。邻项用 `neighborOf` 和 `direction` 标识。局部区域取双端可见边界的外接矩形，`deltaPx` 为目标减源端的左、上、右、下边界偏移。结果仅列变化的字段名。
- `interactions` 保留全树交互比较详情。所选组件对齐时仍需检查周围布局和其他操作是否退化。
- `DIFFERENCES` 或 `NO_DIFFERENCES` 表示诊断完成，退出码为 0。`INCOMPLETE` 退出码为 2，检查采集、定位和缺失属性，再查看能确定的差异。每份报告均带 `diagnosticOnly=true` 和 `formal=false`。

确定修改后，重新构建正式产物，按[原样本复测与完整回归](../../x2x-migration-orchestrator/references/evidence.md)重新取证和独立审计。任何预览结果均不得作为正式验收结论。

## 指定指标试调

预览计划可携带[验收指标](../../x2x-migration-orchestrator/references/fidelity-checks.md)中的静态截图或当前树组件目标，同时传入对应的 visualChecks 和 layoutChecks。按原应用内容区域计算，报告的 goals 保留实测值及超限量。单帧计划不能替代录屏、动作时间轴和跨状态比较。遇到此类目标应运行完整路径。预览始终为诊断，修改目标源码后必须新建构建、重采并正式复验。

## 高相似度精细收口顺序

当整屏结构已基本对齐（宏观相似度已达标但细粒度像素差异率仍未收敛）时，按以下顺序定位并试调，避免盲改外层布局：

1. **原件资产与绘制常量**：优先核对图标、位图、矢量原件是否从源端直接复刻；对源端自绘或图形管线组件，直接抽取源码中的尺寸比例、锚点与偏移常量，不依赖目测近似重绘。
2. **物理像素取整**：核对描边宽度、分割线、圆角半径在目标屏幕密度下的物理像素落点，消除逻辑单位换算导致的 1 像素级加粗或虚边。
3. **字体与排版微调**：逐项核对字体族、字重（如常规与中等字重差异）、字距、行高及基线对齐，优先消除全局字距或默认行高引入的文本像素偏移。
4. **局部微偏移与遮罩**：最后校准图标与文字的亚像素偏移、弹窗遮罩色值及透明度，并确保从整屏派生应用内容区样本时同步更新裁剪图、扣减状态栏后的树坐标、新摘要回执与清单尺寸。
