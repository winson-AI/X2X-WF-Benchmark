# reanimated 适配要点

本地整理摘要，非官方全文；不要把不同代的动画配置混用。

- 映射：`react-native-reanimated` → `@react-native-ohos/react-native-reanimated`。
- 快照 RN 0.77 线为鸿蒙 `3.18.1` 系列、社区 `3.18.0`；样本使用该组合。
- 核对 JS 包、原生实现、引擎和所选代际要求的 Babel/worklet 配置，保留已有 Babel 插件。
- 新版独立 worklets 的说明不应无条件套到旧版 3.x；是否新增依赖以实际包和代码为准。

追踪业务及导航间接使用的动画、共享值、手势联动和回调，不把仅在依赖表出现当作全部 API 已使用。
保留实际调用及原生链接，不用静态 View 或永久 mock 替代动画。
本次未确认该库独立补丁缺陷；不预置补丁或升级到另一大版本来碰运气。
HAP 通过不证明 worklet 执行、动画时序或帧率正确。

来源：CPF-RN/usage-docs，提交 `37f91b68838de71dbe58911734f245b093f1a4ac`。
原文路径：`zh-cn/react-native-reanimated.md`。
