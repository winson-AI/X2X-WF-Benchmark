# HarmonyOS 工程与设备核对

检查 build-profile.json5 的 product、模块、SDK 和签名配置，结合 oh-package.json5 及锁文件确认依赖。按工程包装器的实际任务打 HAP，记录包名、模块、Ability、产物摘要和安装版本。hdc list targets 确认设备后按标识选取，分别为真机和模拟器记录架构、系统版本、分辨率、字体与 SysCap。

以相同测试账号执行授权和拒绝、重启及恢复。同步保存截图、窗口布局树、交互前后状态和日志。仅有预览不能证明 HAP 已启动。平台 API 文档中的语言绑定、最小 API 和权限要分别与当前 SDK 交叉验证。
