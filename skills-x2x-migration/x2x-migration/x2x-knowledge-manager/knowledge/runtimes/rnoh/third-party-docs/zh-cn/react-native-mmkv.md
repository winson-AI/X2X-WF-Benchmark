# MMKV 适配要点

本地整理摘要，非官方全文；编包通过不证明数据持久化正确。

- 映射：`react-native-mmkv` → `@react-native-ohos/react-native-mmkv`。
- 快照列 `3.3.1` 对应 RN 0.72/0.77、社区基线 `3.3.0`，不能将其当作所有版本推荐。
- 核对 JSI/原生注册、CMake 源目录和平台 alias；保留 Android 原依赖时避免公共 import 被全平台替换。
- 样本实际使用 `new MMKV()`、`set`、`getString`、`delete`，并通过 Promise 包装接入 redux-persist；这些语义要保留。

已遇问题：样本 `3.3.1` HAR 缺失其 CMake 引用的 `MMKV/Core`，同一 npm 包却包含真实 Core 源码。
仅核对该版本和归档内容后恢复配套源码、保留哈希并重放；不能用空目录、空库或内存 mock 绕过存储。
更换大版本还须核对构造/工厂 API、实例标识、键值及旧数据；运行验证另行进行。

来源：CPF-RN/usage-docs，提交 `37f91b68838de71dbe58911734f245b093f1a4ac`。
原文路径：`zh-cn/react-native-mmkv.md`。
缺陷依据：本地 RN 0.77.1 / RNOH 0.77.76 样本的 CMake 错误与 HAR 修补记录。
