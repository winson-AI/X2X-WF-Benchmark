# 原生发布包只读预检

在依赖安装完成后、首次 Hvigor 构建前运行。它把可静态确认的发布包缺陷提前暴露，不安装依赖、不执行包脚本、不联网、不修改 npm 包/HAR/工程，也不接触设备。主流程仍以生成 HAP 为终点。

```bash
python3 scripts/preflight_native.py \
  --project <RN工程> --output <输出目录>/native-preflight.json
```

默认只发现工程 `package.json` 直接依赖/开发依赖中，已安装且具有 Harmony 元数据的包内 HAR，以及框架 HAR；不会递归发现所有间接依赖、自有 HAR 或 workspace 外的包。需补充时显式选择，`--har` 可重复；提供后仅检查这些 HAR：

```bash
python3 scripts/preflight_native.py \
  --project <RN工程> \
  --har <RN工程>/node_modules/<包>/harmony/<库>.har \
  --output <输出目录>/selected-har-preflight.json
```

`--project` 与 `--har` 的相对路径按当前工作目录解析。`--output` 必须是新路径，脚本拒绝覆盖；唯一写操作是创建该报告及其父目录。退出码：`0` 为 `passed`，`1` 为 `failed`，`2` 为 `needs_review`；参数/读取配置错误由 argparse 报错并退出 `2`，此时不产生有效报告。

## 报告与判定

顶层含 `artifact_kind / status / project / read_only / scope / archives / checks / findings`。每份 HAR 记录 SHA256 和已读取源码数；finding 至少含 `code / severity / message / evidence`。证据使用 HAR 文件路径、包内 member、可定位时的 1-based 行号；`review` 是未知或需人工确认，不能作为通过。

- `failed`：存在 `error`，例如可确认的本地构建目录缺失、精确 C++ 元数据头文件缺失，或可证明的 ArkTS 内容构建器漏注册。
- `needs_review`：没有 error，但存在动态表达式、继承、其它渲染路径、旧接口、覆盖范围不足等待确认项。
- `passed`：本次选定输入在支持范围内没有发现缺口。它不证明宿主已消费对应 HAR、实际注册完整、编译成功、页面显示或业务正确。

不要为了使报告变绿而删库、删组件、强转类型、添加空原生实现。针对具体 error 回查源码；对 review 记录人工判断或实际编译结果。

## 内容构建器的证据链

`ARKTS_CONTENT_BUILDER_MISSING` 仅针对窄且可核查的同一路径：

1. 包内相对 import 能解析至 `@Component struct`，该组件声明静态 `NAME`，并实际使用 `ContentSlot(this.ctx.getContentForTag(this.tag))`。
2. 同一注册文件的命名 builder 函数含简单 `ctx.componentName == Component.NAME` 分支，并实例化该组件。
3. 注册类直接继承 `RNOHPackage`；唯一 `createWrappedCustomRNComponentBuilderByComponentNameMap` 方法是可解析的 `return new Map().set(Component.NAME, wrapBuilder(builder))...` 静态链。
4. 该组件缺少映射，且未发现手工组件组合、真正的 C++ 实例工厂路径或源码扫描缺口。

因此可以提前检出 screens 4.8.4 的实际缺陷：已有 `RNSScreenContentWrapper.ets`、真实 ContentSlot builder 和 `componentBuilder` 分支，但静态 map 漏掉 `.set(RNSScreenContentWrapper.NAME, wrapBuilder(componentBuilder))`。这里没有针对包名/版本硬编码替换规则。

动态 map 即使源码内出现 `.set` 也只算 review；条件返回、`super`/其它基类、跨文件 builder、别名/复杂 import、动态 NAME、switch/反向比较等超出证明范围。组件在容器中手工实例化也只算 review，不能要求其另行注册一次。已有 key 却指向另一个 builder 时不能推断该 builder 的委托行为，保持 review。

C++/Fabric 的 descriptor、Codegen 声明或 JSIBinder 本身不证明提供另一条实际渲染实现，不能据此压掉漏注册 error。发现与该组件关联的实例工厂/原生节点创建路径时保守降为 review；该扫描不是完整调用图，不能自动决定运行时会选哪一条路径。

## CMake、类名与框架线索

- CMake 仅从常见 HAR 库入口 `src/main/cpp/CMakeLists.txt`（不存在时使用包根 `CMakeLists.txt`）沿简单、无条件、包内 literal `add_subdirectory` 建立闭包。可达路径缺目录才报 `CMAKE_LOCAL_DIRECTORY_MISSING`。这是假定选定 HAR 使用该常规库入口；不证明宿主实际包含它。
- 非入口可达的 vendored CMake、条件分支、变量/生成表达式、外部/父目录路径、可能的生成或 include 行为均 review。框架 HAR 内未被当前入口消费的 Hermes 子工程缺 `hermes_abi` 不得被误判成当前编包错误。
- 包旁边的实际 raw 源码只作为对照线索。若同版本 raw 源码含 MMKV/Core，而 HAR 的可达 CMake 引用它却漏打包，仍报 HAR 缺失，不用 raw 目录替它判通过。
- 读取对应 npm `harmony.autolinking.cppPackageClassName`，核对包内同名 `.h/.hpp` 和 class/struct 声明。未显式声明、继承/别名/生成复杂时 review。头文件与类存在不证明 include 路径、命名空间、链接、宿主消费或注册正确；仍需按实际构建错误核查。
- 旧 `extends RNPackage` 只记录 `LEGACY_RNPACKAGE_INTERFACE`，不自动要求替换或空补方法。应比较目标 `RNOHPackage` 接口，并保留原 TurboModule factory、C++实现与真实组件 builder。
- 仅对已安装 `oh_modules` 下可读取的物理 manifest 给出多份 `@rnoh/react-native-openharmony` 线索，按真实路径去重。多份物理缓存不等于重复运行时；声明了 override 也不证明完成去重。未安装或非标准目录不能由此证明没有重复。

## 安全与覆盖范围

HAR 只作为 tar 在内存读取选定文本成员，不解包。拒绝绝对路径、父路径穿越及重复源码成员；不跟随 symlink/hardlink 或特殊成员。默认上限：20,000 个成员、单源码 2 MiB、总源码 64 MiB、归档声明展开体积 512 MiB。源码超限按每 HAR 聚合为一条 `HAR_SCAN_LIMIT`；覆盖不足时不证明缺失的 header 或不存在替代渲染路径。损坏/不安全归档为 error。

这是标准库启发式源码检查，不是 TypeScript/ArkTS/CMake 编译器；不解析全部宏、条件、生成、继承和外部路径。符号索引已存在时仍可用对应图工具补充人工定位，脚本不会建立索引。

## 补丁与复现

预检只报告，不能自动修包。确需修补发布包时，把修补条件绑定到精确包版本、原始 HAR SHA256 和目标源码形态；保留原包/补丁 diff 与补后 SHA256。补丁应幂等，版本/形态不匹配时退出，不做全局固定文本替换。干净安装后依次重放补丁、ohpm 安装、Autolinking/构建；不要只修改生成工厂或已解开的缓存。运行期发现可单独归档为可选经验，不能把设备验收重新变成默认完成条件。

维护预检时保留回归合同：真实已修补 screens HAR 不得出现漏注册 error；仅移除 ContentWrapper 一条 `.set` 的副本必须精确检出缺失，并保留文件/行号证据。动态映射、手工组合、真正的原生路径、单纯 Fabric descriptor、MMKV 缺 Core、非活跃 vendored CMake、恶意 tar 和只读边界应分别测试。实际样本、输入哈希与测试报告放在验证记录中，不作为跨版本兼容承诺。
