# gesture-handler 适配要点

本地整理摘要，非官方全文；补丁仅针对核验过的包内容。

- 映射：`react-native-gesture-handler` → `@react-native-ohos/react-native-gesture-handler`。
- RN 0.77 样本使用鸿蒙 `2.23.4`、社区 `2.25.0`；安装版本、原包 peer 与实际 HAR 须一致。
- 核对 C++/ArkTS Package 类名、继承基类和 Autolink 生成结果；不要按 npm 名称猜注册类。
- 保留实际使用的手势、回调和根容器；间接依赖也需检查，不能用普通 View 替代手势组件。

已遇问题：样本 `2.23.4` 包重命名后推导的 C++ 类名与 HAR 导出不符。
该包实际类名为 `RnohReactNativeHarmonyGestureHandlerPackage`，可在核对后显式配置。
同一样本还修正了 ArkTS 包继承的 `RNPackage`/`RNOHPackage` 配套；不是跨版本通用替换规则。
必须保留原手势实现，记录原始哈希、补丁与实际消费路径。

来源：CPF-RN/usage-docs，提交 `37f91b68838de71dbe58911734f245b093f1a4ac`。
原文路径：`zh-cn/react-native-gesture-handler.md`；缺陷另据本地样本修补记录。
