# 异常诊断

| 现象 | 检查与处置 |
|---|---|
| 外部工具无法加载 | 检查阶段、配置相对路径和工具接口，运行[输入预检](external-inputs.md) |
| 同一页面内容不同 | 检查入口、请求身份、输入摘要、实际消费和分片完整性 |
| 两端整体偏移 | 核对坐标系、系统栏、视口与宿主边界，重新[测量起点](start-alignment.md) |
| 截图为空或过早 | 检查就绪、遮挡、稳定帧与加载失败回执。空白截图不得计满分 |
| 点击后没有变化 | 核对命中区域、事件回执、状态变化与交互后输入，按行为类型判断 |
| 缺少树、视频或性能数据 | 披露通道不可用的范围，仅输出可验证的指标 |
| 功能清单数量变化 | 比对版本、范围、枚举单位和身份映射，查明新增、拆分与合并 |
| 多次判定不一致 | 保留原始判定和证据，核对计量契约并进行独立复判 |
| 报告声明高于证据等级 | 降级为诊断，列出缺少的证据与复核条件 |
| macOS 沙箱下 Vision OCR（`Code=8`）或 VideoToolbox 硬解（`-12911`）失败 | `pageChecks` 走同名 `.dom.json` + `.capture.json`（OBSERVED）通道；`page_ocr.swift` 捕获 Vision 异常并向 stderr 输出 `VISION_OCR_ERROR`（退出码 `2`），`video_metrics.py` 自动捕获并降级为 `titleNa` 而非中断流水线；视频抽帧优先走 `ffmpeg` 软解（`eval_lib.find_bin()` 自动探测 `/opt/homebrew/bin` 与 `/usr/local/bin`，解码失败显式报 `VIDEO_DECODE_FAILED`） |
| `comparability_gate.py` 复跑后报告仍报旧门禁结果 | 检查 `--out` 是否指向 `run.outputRoot` 上一级的 `receipts/comparability-gate.json`，重跑门禁后再依次刷新指标与报告 |
