# SVG 适配要点

本地整理摘要，非官方全文；并非所有 SVG 属性都已验证。

- 映射：`react-native-svg` → `@react-native-ohos/react-native-svg`。
- 快照 RN 0.77 线为鸿蒙 `15.12.1` 系列、社区 `15.12.0`，列出 API15+；不要照抄页面中另一版本线的安装示例。
- 核对实际选择的 ArkTS/CAPI 实现、HAR 和组件注册，避免重复接入两套实现。
- 若业务把 `.svg` 当模块导入，应合并现有 transformer/resolver，不能覆盖 Metro 配置丢掉该能力。

按实际调用保留 Svg、Path 等组件，以及 viewBox、尺寸、颜色和事件；未使用的 API 不作通过声明。
本次只确认依赖接入，未确认该库独立补丁缺陷，不用占位图片替代原矢量内容。
构建和 bundle 通过不证明裁剪、渐变、文字或交互渲染一致。

来源：CPF-RN/usage-docs，提交 `37f91b68838de71dbe58911734f245b093f1a4ac`。
原文路径：`zh-cn/react-native-svg.md`。
