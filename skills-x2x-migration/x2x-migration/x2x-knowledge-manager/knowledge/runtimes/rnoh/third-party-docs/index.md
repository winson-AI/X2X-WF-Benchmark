# 三方库适配资料（精简离线版）

本目录只保留一份鸿蒙适配包索引，以及本次场景使用的 8 个库的接入要点。查阅直接读本地 Markdown，不联网获取资料。

- [鸿蒙适配包索引](README.md)：290 条“原库 → 鸿蒙适配包”名称映射，供依赖分析查找；不是 290 份组件手册。
- [来源与范围](SOURCE.json)：官方文档提交、摘要来源及文件哈希。
- [上游许可证](LICENSE)：Apache-2.0。

## 本次场景涉及的库

| 能力 | 本地适配要点 |
|---|---|
| 原生页面容器 | [screens](zh-cn/react-native-screens.md) |
| 导航栈 | [native-stack](zh-cn/react-navigation-native-stack.md) |
| 手势 | [gesture-handler](zh-cn/react-native-gesture-handler.md) |
| 安全区域 | [safe-area-context](zh-cn/react-native-safe-area-context.md) |
| 动画 | [reanimated](zh-cn/react-native-reanimated.md) |
| SVG 图形 | [SVG](zh-cn/react-native-svg.md) |
| 持久化存储 | [MMKV](zh-cn/react-native-mmkv.md) |
| 图标字体 | [vector-icons](zh-cn/react-native-vector-icons.md) |

这些页面是按本次迁移场景整理的适配摘要，包含候选包、必要接线、检查点和已知版本案例，不是官方完整 API 手册。其余库先查索引，再依据实际工程补充所需资料；未提供正文时标待确认，不自动联网。

纯 JS 库无需照搬原生库接入步骤，但仍应检查平台分支、间接原生依赖和 RN API。这里不附带纯 JS 库手册、全部官方文档或图片资源。

索引中的支持标记和摘要中的历史版本都不能代替精确版本/API 核对。组件 builder、HAR 与注册预检见 [原生预检](../native-preflight.md)，版本选择见 [版本预检](../version-preflight.md)。
