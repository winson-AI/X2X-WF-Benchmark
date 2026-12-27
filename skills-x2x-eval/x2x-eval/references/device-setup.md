# 设备与运行环境

离线评估使用已有证据，可跳过设备准备。实拍时分别提供设备标识、控制工具、启动和退出方式、部署位置、授权范围和证据导出方式。

1. 核对设备在线、可操作、版本正确且具备必要权限。按适配器选择连接检查方式。使用 ADB 时可运行 `adb devices -l`，使用 HDC 时可运行 `hdc list targets`。
2. 指定每端设备，记录分辨率、密度、字体缩放、主题、语言、时区、方向、系统栏、网络与初始状态。禁止默认授予应用权限。
3. 启动指定入口并检查状态标记、内容锚点和输入摘要。先验证单个状态，再按[采集流程](live-capture-preparation.md)批量执行。
4. 设备离线、弹窗遮挡或加载超时时保留日志，将相关样本标为不可比。恢复后重新确认设备和状态。只清理本任务创建的临时文件。

## 内置设备检查

`liveCapture.devicePreflight.platforms` 声明要检查的通道。`requiredDevices` 按通道指定数量，未列出 `platforms` 时使用 `requiredDevices` 的键。内置检查器支持 `android`（ADB）和 `harmony`（HDC），只核对已声明的通道。可在 `liveCapture.ends.<side>.device` 绑定设备。工具不根据设备类型推断角色。其他通道由调用方提供检查结果。

```bash
python3 scripts/device_preflight.py --config eval-config.json --check-only
```

默认只检查。仅在 `autoProvision` 显式开启且没有 `--check-only` 时，才会按需尝试启动已有的模拟器。通道可用与采集脚本兼容是两项独立检查。
