# native-stack 适配要点

本地整理摘要，非官方全文；不替代目标版本配套检查。

- 映射：`@react-navigation/native-stack` → `@react-native-ohos/native-stack`。
- 快照主推鸿蒙 native-stack 与鸿蒙 screens 组合；RN 0.77 线为 `7.3.13` 系列、社区基线 `7.3.10`。
- 同时核对 `@react-navigation/native`、screens、safe-area 的实际解析版本；不要混装不同代的导航组合。
- 检查 Harmony alias 和包内导入，保持 Android 导航依赖仍能正常解析。

保留 `createNativeStackNavigator`、现有 `Stack.Screen`、路由参数、初始页及 header 配置。
样本保留首页、新建、详情和设置四个页面；不能用单页演示替代原导航完成编包。
本次未确认独立的 native-stack 补丁缺陷；内容容器问题先核对 screens 注册链，不臆造导航实现。
返回与转场行为是否一致属于后续运行验证，不能由 HAP 生成推断。

来源：CPF-RN/usage-docs，提交 `37f91b68838de71dbe58911734f245b093f1a4ac`。
原文路径：`zh-cn/react-navigation-native-stack.md`。
