# RN 升级与业务适配

增加 Harmony 平台和升级 RN 是两类变更。即使第三方库都有鸿蒙版，RN API、React 生命周期/类型、Hermes 行为和原生架构变化仍可能要求业务修改。保持 RN 版本也不能跳过新平台引擎/架构差异。本版只执行源码、类型和构建层面的适配；需要设备才能确认的行为记录为后续项，不以运行测试作为编包完成条件。

## 资料与适用范围

1. 用户提供的 [RN升级需要开发者适配整理](https://gitcode.com/CPF-RN/ohos_react_native/blob/master/docs/zh-cn/RN升级需要开发者适配整理.md)。本参考 编写时实际阅读的是官方 `v0.77.71` tag 同名文件（commit `aa1edfcd8cc7e9bb336cda145a0245f69038c411`），正文主要覆盖 0.59–0.72 的历史变更；不是所有后续版本的完整清单。主分支若已移动目录，从 README 的文档导航定位。
2. 同仓库 [上游社区不兼容变更](https://gitcode.com/CPF-RN/ohos_react_native/blob/master/docs/zh-cn/上游社区不兼容变更.md)：补充较新 RN 的 JS、类型、Codegen、Yoga/C++ 变化；按目标 tag 和实际跨越版本筛选，不把底层框架开发事项全部转成应用业务改动。
3. [React Native 官方升级指南](https://reactnative.dev/docs/upgrading) 和其链接的 [Upgrade Helper](https://react-native-community.github.io/upgrade-helper/)：指定原始/目标版本比较 package 和 Android/iOS 模板差异，再核对对应版本 release notes/API/源码。
4. 用户提供的 [华为开发者论坛案例：已有React Native工程如何适配HarmonyOS](https://developer.huawei.com/consumer/cn/forum/topic/0203199483801972322)：已读取正文，2025-11 发布的社区文章，示例安装 RN 0.72.5，并提到当时 0.77.1 的支持；作为历史接入案例，不当作当前官方版本矩阵。

论坛案例支持“环境 → RNOH依赖 → harmony宿主 → 三方库 → Metro/bundle → 平台与原生代码 → 构建签名运行”的路线，本参考 将其用于已有工程接入，保留源码基线与 API 适配，并以 HAP 编包为终点。以下细节按目标版本重新判断：

- 不照抄固定 RN 0.72.5 或不带版本的 RNOH 安装命令，更不把较新业务降级到该示例版本。
- 文章将文档未列出的库视为未适配；本参考 保留 unknown 并补查发布仓库/包，目录缺项不能证明不支持。
- Platform 的导入取决于目标版本的 Metro 映射与导出实现；本次 0.77.71 样本通过 `react-native` 导入也能识别 harmony，不做全局机械替换。
- `npm run codegen` 需要项目确实定义对应脚本；模板/Hvigor已生成时验证产物，不虚构命令或重复生成注册。
- `RNOH_C_API_ARCH`、签名界面选项和工程创建步骤按目标模板、SDK、宿主环境核对。交付 bundle 明确关闭开发模式并检查其已打入 HAP，不照搬含糊的 `--dev` 参数。

## 执行方式

- 记录 from/to 的 RN、React、架构、JS 引擎；根据版本差异判断哪些变更适用，不能给较新工程机械套一遍从 0.59 开始的所有改法。
- 对预检发现的热点回到业务源码确认接收者、生命周期、调用语义。逐项记录 `source_location / applicable_versions / evidence / action / runtime_followup / status`。
- 更新工程模板与工具链配置时，保留原生业务注册、签名、flavor、权限、构建脚本、Metro 变换器；使用差异合并，不能用新模板覆盖原工程。
- 涉及订阅、回调、渲染或引擎的改动，依据目标源码/API完成必要适配；将生命周期、布局和引擎行为记录为后续运行检查项，本阶段不执行。
- 分开记录 RN 升级与鸿蒙接入的改动，供后续运行阶段定位原因；本阶段不要求原 Android 和升级后 Android 的设备对比。

## 高价值排查项

| 线索 | 要核对的内容 | 禁止机械套用的结论 |
|---|---|---|
| NativeModules、TurboModuleRegistry、自定义 View/command | 当前模块契约、目标框架的兼容实现、Codegen签名、注册和事件；业务封装是否存在 | 不能把所有 NativeModules 文本替换成 TurboModule；不能凭文档创建不存在的 RNBridge |
| addListener/removeListener/removeEventListener/removeSubscription | 具体事件 API 在目标版本的订阅返回值与清理方法；需要时保存 subscription 并 remove | 同名第三方 emitter 的 removeListener 不一定废弃；不能全局替换 |
| Platform 分支、.android.* 文件 | Harmony 默认分支、文件解析和共享实现；有无显式支持 | PlatformUtils.isHarmony/isAPP 是特定工程封装，不是 RN 通用内置 API |
| setNativeProps、UIManager.measure、ref测量和commands | 目标 RN/RNOH、Fabric 与组件实际支持情况；优先保持行为和可验证的 ref/state/onLayout 路径 | 历史文档的“新架构废弃”不能视为所有平台和版本都已移除 |
| Date.parse/new Date 字符串、Intl/引擎行为 | 非标准日期格式、时区与本地/UTC语义；记录目标 Hermes 下待确认的行为 | 不把字符串里的斜线统一替换成短横线就当修复；使用明确时区的标准日期或数值构造并保持原业务语义，未实测部分明确记录 |
| 从 react-native 导入已拆分核心模块、Libraries 深路径 | 目标版导出、迁出的独立包及对应鸿蒙适配 | 不根据旧历史条目的版本标签推断当前源码一定有问题 |
| Animated、TextInput、FlatList/ScrollView | 驱动选项、事件字段、ref/类型、布局引擎和滚动行为 | 编译通过不证明视觉/交互一致 |
| 原生 C++/JNI/JSI、Codegen Spec | 可空参数、头文件/库链接、命令签名与生成器输入类型变化 | 只有自定义原生模块或依赖调用这些接口时才需要修改应用侧 |

`audit_project.py` 的 upgrade_hotspots 只是检索入口，不是弃用诊断或自动 codemod；别名、动态调用和复杂语法仍需人工/agent补充。目标版本、业务实际使用和源证据共同决定改动。
