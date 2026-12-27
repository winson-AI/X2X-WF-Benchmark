# Android 源端和目标端运行

从构建变体、清单、资源限定符及导航注册表定位入口。锁定 applicationId、签名、ABI、API level、语言、密度和字体缩放，确认 gradlew 实际模块及 task。用 adb devices -l 选定唯一序列号，所有命令显式绑定设备，保存安装版本和进程名。设备授权、解锁或测试账号缺失就报告阻塞。

使用 adb -s SERIAL exec-out screencap -p 取得截图。UIAutomator 树缺失自绘或合并的节点时补充应用内语义锚点，不能以坐标猜测逻辑。在同一数据集回放权限拒绝、返回栈、重建和重复提交，保存请求与状态变化。
