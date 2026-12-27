# 接入与排错

## 版本与工程结构

先锁定 RN / React / RNOH / harmony CLI / HAR / Hvigor 插件 / SDK / ABI 组合。它们需要兼容，不要求所有版本数字相同。引用当前发布 tag 的模板与包元数据，避免维护一张会过期的通用版本表。

新增 `harmony/` 时优先复用该 tag 中真实存在的官方模板；若公开 CLI/template 包可用则用对应初始化方式，不存在则从源码模板或官方 Empty Ability 集成路线创建。先检查包是否存在，不能反复重试不存在的模板；也不能把某次 404 写成所有版本永远不可用。

保留原 `App.tsx`、路由、状态管理和 SafeAreaProvider 等业务依赖。可以临时建立独立最小启动入口定位宿主问题，但最终包必须恢复业务入口并纳入实际 bundle，不能删 Provider 后只编译 HelloWorld。

## 接线检查表

| 层 | 必须核对的连接 |
|---|---|
| JS | 目标 RN/React 及配套 Babel、Metro、CLI；尊重原包管理器和 lockfile |
| Metro | 目标版本的 Harmony 配置合并到原配置；保留 SVG transformer、workspace、assets 和 alias |
| 鸿蒙依赖 | npm 包对应的本地 HAR 或文档指定的 ohpm 包；override 避免引入第二份不兼容运行时 |
| 构建插件 | Hvigor 插件路径和版本来自实际安装的 CLI/模板，不能混搭旧 tgz 路径 |
| 原生层 | CMake/PackageProvider/ArkTS packages；Codegen、Autolinking 按所选版本配置 |
| ArkTS 组件 | 声明的组件名、真实 builder 分支、包返回的 builder 映射以及宿主消费路径；按实际渲染方式检查，不能只确认包已注册 |
| 宿主 | EntryAbility 创建上下文，页面连接 RN 实例；`appKey` 与 AppRegistry 注册名完全一致 |
| 资源 | 字体族名称与 rawfile 注册匹配，图片 bundle assets 路径正确；按实际 API 配权限 |
| 打包 | bundle 路径/名称与 provider 一致，检查 HAP 包含本次生成的 bundle 和资源 |

依赖落盘及生成后运行 [原生预检](native-preflight.md)，检查 **实际被 ohpm/Hvigor 消费的包**。同版本 npm 旁边存在源码不能证明 HAR 内也完整。检查 CMake、PackageProvider 和生成代码是否实际消费库的注册；编译链接通过不证明运行时模块、事件和组件可用，后者记录为未验证。

## 构建和产物检查

检查项目实际命令后执行，下面是流程而非跨版本固定命令：

1. 按 [版本预检](version-preflight.md) 确认实际发布版本与安装/bundle/Hvigor 的各自 Node。使用原包管理器非交互安装配套依赖；已有一致 lockfile 时优先可复现安装。不要因 peer 冲突默认加 `--force/--legacy-peer-deps`，先分析冲突。
2. 按库要求执行补丁、Codegen/Autolinking 及 ohpm 安装。由官方 Hvigor 插件自动生成时不重复手写同一注册。生成步骤改变依赖清单时再次安装，核对旧 HAR 没有残留；运行预检并闭环已证实的问题。
3. 使用目标 CLI 生成 Harmony 静态 bundle 和资源，然后 Hvigor 构建 HAP。
4. 记录整个 bundle/Hvigor 命令退出码、日志、起止时间和源码输入哈希；单个 CMake 子任务结束后仍可能在 Ninja 失败。
5. 按 [编包证据检查](build-check.md) 核对 HAP 新鲜度、业务 bundle/资源哈希与目标 ABI 原生库。此步骤只验证编包。依照场景继续安装、启动、回放和采集证据。

构建脚本允许参数化 SDK/工具路径，不硬编码作者机器目录。密钥保留在原签名机制或本机配置中，不复制进交付物。已有签名可继续使用；无签名时使用局部 unsigned 构建配置并标注，不为编包强制创建发布签名。

## 按症状排查

| 症状 | 检查路径 |
|---|---|
| 找不到 bundle-harmony | 实际 CLI 版本、命令发现配置、安装完成状态 |
| HAR/CMake 解包或链接失败 | npm 安装是否完成，文件完整性、SDK/ABI、HAR/插件配套 |
| 生成的 C++ Package 头文件不存在 | npm 别名/包名推导是否与 HAR 真实导出一致；修正实际版本支持的 Autolinking 元数据并重新生成 |
| package 接口不匹配 | 实际 RNOH 副本/版本、旧 RNPackage 与目标接口差异，保留真实模块和组件实现 |
| 模块找不到 | JS 导入映射、库是否有鸿蒙实现、Codegen 输出、原生注册、重复运行时 |
| Android 升级后失败 | RN Gradle插件、Gradle/AGP/Kotlin/JDK/NDK匹配；源码误提交的 autolinking 绝对路径缓存 |
| 产物未更新 | JS bundle时间/哈希、HAP内容、CMake/Hvigor缓存；仅清相关可再生缓存 |

修改应针对构建根因并保留业务；同一故障有新证据再重试。设备崩溃、键盘、视觉和交互问题记录为后续运行验证范围，本阶段不主动执行。

具体版本的缺陷用于触发定向预检，例如 screens 内容 builder 漏注册；预检可提前发现源码上可证实的遗漏，但不证明页面必然可用。补丁重放与中断续作见 [补丁与续作](patches-and-resume.md)。
