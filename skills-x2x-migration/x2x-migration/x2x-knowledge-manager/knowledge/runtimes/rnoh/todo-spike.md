# 历史样本：TaskTracker

以下记录仅用于定位特定构建问题。完整迁移仍需双端执行与比对。

这是一条历史成功路径，用于解释操作和验收边界，不是所有项目的版本模板。

- 原工程：[glodielukose/react-native-todo-app](https://github.com/glodielukose/react-native-todo-app)，commit `2981a9de02a4550d57fa9158e28c0f28efd639b0`，原 RN 0.76.2 / React 18.3.1。
- 接入选用 [RNOH v0.77.71](https://gitcode.com/CPF-RN/ohos_react_native/tree/v0.77.71)，模板 commit `aa1edfcd8cc7e9bb336cda145a0245f69038c411`，RN 0.77.1 / React 18.3.1 / RNOH 与 CLI 0.77.71。
- 复用原 TaskTracker 入口、列表和新增/勾选/删除逻辑；从官方模板新增 `harmony/`，合并 Harmony Metro 配置，引用配套 HAR/Hvigor 插件，使用静态 `bundle.harmony.js`。
- 使用 Ionicons 和 FontAwesome 字体：将字体加入 rawfile，按真实 fontFamily 注册。字体显示成功不证明图标库其他原生方法都支持。
- 原页面底部绝对定位输入框在鸿蒙键盘弹出后被遮挡，按该页面实测增加仅 Harmony 启用的 KeyboardAvoidingView height 避让；修复后输入框与加号可见。其他宿主须检查是否已原生避让，不能重复套用。

实际验证：原 Android APK 构建并启动；迁移 HAP 构建、安装、离线启动；鸿蒙新增/勾选/删除操作和键盘修复。原业务没有持久化。

实际未证明：完整双端逐项 UI 一致性、迁移后 RN 0.77 Android 回归、真机及正式签名、性能和复杂第三方原生 SDK。构建日志显示 Autolinking linked 0 libraries，页面使用 RNEUI CheckBox，原 native checkbox import 被注释；不能以此样本声称原生库迁移已验证。

本机 unsigned HAP、arm64 模拟器、特定 NDK 版本和 peer-dependency 安装绕过都是环境/样本选择，不作为默认要求。
