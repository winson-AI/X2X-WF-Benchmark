# screens 适配要点

本地整理摘要，非官方全文；只指导接入，不能证明运行一致。

- 映射：`react-native-screens` → `@react-native-ohos/react-native-screens`。
- 快照的 RN 0.77 线以社区 `4.8.0` 为基线；样本鸿蒙包为 `4.8.4`，不是所有项目默认版本。
- 与 native-stack、safe-area 等配套，核对平台 alias、HAR、包注册及组件 builder；不要仅看安装成功。
- 保留原导航页面、参数、返回栈和内容容器，不能用空 builder 消除错误。

已遇问题：样本 `4.8.4` HAR 中有 `RNSScreenContentWrapper` 实现及分发分支，但静态 builder map 漏注册。
仅确认相同缺陷后补接已有真实 builder，并核对实际消费的 HAR；不要凭版本号给所有包打补丁。
补丁需固定输入哈希并可重放，更新包版本后重新检查。

来源：CPF-RN/usage-docs，提交 `37f91b68838de71dbe58911734f245b093f1a4ac`。
原文路径：`zh-cn/react-native-screens.md`、`zh-cn/react-native-ohos-react-native-screens.md`。
缺陷依据：本地 RN 0.77.1 / RNOH 0.77.76 样本的包源码及预检记录；与官方摘要分开看。
