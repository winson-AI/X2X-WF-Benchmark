# safe-area-context 适配要点

本地整理摘要，非官方全文；布局效果留待运行验证。

- 映射：`react-native-safe-area-context` → `@react-native-ohos/react-native-safe-area-context`。
- 快照 RN 0.77 线是鸿蒙 `5.1.1` 系列、社区基线 `5.1.0`；其他 RN 线单独配套。
- 核对 alias、HAR、原生组件注册；Autolink 支持随版本变化，不按库名直接假定。
- 保留 `SafeAreaProvider`、实际用到的 SafeAreaView/Hook 以及上层导航依赖。

样本在主题与导航外层使用 `SafeAreaProvider`，不能为消除缺模块错误直接删除它。
检查状态栏、容器 padding 和安全区职责，避免将固定边距冒充真实 insets。
样本接入还需核对旧 `RNPackage` 与目标 `RNOHPackage` 接口，保留原模块工厂与组件 builder；不以空实现或零 insets 绕过。
编包只确认链接与资源，旋转、刘海屏和系统栏变化仍未验证。

来源：CPF-RN/usage-docs，提交 `37f91b68838de71dbe58911734f245b093f1a4ac`。
原文路径：`zh-cn/react-native-safe-area-context.md`。
