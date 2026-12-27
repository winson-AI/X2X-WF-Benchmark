# JSON 输入输出契约

机器可读的字段定义见 result.schema.json。
stdout 是一个 UTF-8 JSON 对象加换行；`--help` 输出人类用法文本。脚本日志写 stderr。

| 字段 | 含义 |
|---|---|
| operation / request_id | 命令、本次调用 ID |
| status / error / warnings / duration_ms | 操作状态、有界错误与诊断、总耗时 |
| source / device | device 或 file；文件解析的 device=null |
| snapshot_id | 本次 UUID，也是证据子目录名 |
| captured_at / processed_at | 设备取得证据的时间 / 本次处理时间；parse 的 captured_at=null |
| screen | width/height、portrait/landscape/square、screen_pixels；未知为 null |
| available | 有效 DOM 是否含节点，不代表目标可定位或任务成功 |
| format / tree | compact 短键树或 raw 的 attributes/children 树 |
| node_count / returned_node_count | 完整树 / stdout 返回节点数 |
| truncated / truncation_reasons | 因 max_nodes 或 max_output_bytes 删除节点；正常字段压缩不算截断 |
| layout_path / screenshot_path | 本地完整规范化布局 / 可选真实截图的绝对路径 |

doctor 单独返回 versions、hdc_available、devices、device_count、truncated，不含快照字段。
命令校验失败返回简短 Failure envelope，不伪造布局或快照。

| 原始属性 | compact |
|---|---|
| type / text / id / key / description | t / tx / i / k / d |
| bounds | b，四整数像素数组 `[left,top,right,bottom]` |
| checked / selected / enabled / checkable | chk / sel / en / ckb |
| scrollable / clickable / focused | sc / cl / f |
| children | c |

这里的 b 保留平台原始边界。向迁移验收交付时，适配层将其转换为 `[left,top,right-left,bottom-top]`，标明 `rectFormat=xywh` 和实际像素空间。按原屏导出时同时给出原屏宽高与内容区，保留原件供复核。

状态只将 true/false、0/1 及对应字符串转换为 1/0；未知值省略并诊断。
缺失字段是未知；false 保留为 0。
布局允许缺少 attributes/children 的容器，根必须为对象。最多解开一层额外 JSON 字符串编码。
输入硬上限 20 MiB / 50000 节点 / 128 层，超限整体失败。

| 场景 | status / 退出码 |
|---|---|
| 成功，包括正常预算截断 | ok / 0 |
| 有效 DOM 但请求截图、尺寸或关闭失败；仅有有效请求截图 | partial / 0 |
| 参数、配置、缺少 SN、非法布局、输入超限 | error / 2 |
| 无有效证据的断连、采集失败、超时 | error / 1 |
| 设备忙、Memory 租约或 store 无法读取 | error / 3 |
| 缺依赖、HDC 或不支持的 SDK | error / 4 |
| 用户中断 | error / 130 |

error 为 `{code,message,retryable}`，warning 为 `{code,message}`。retryable 不触发自动重试。
常见 code：device_required、device_unavailable、device_busy、device_leased、invalid_arguments、
invalid_config、invalid_layout、input_too_large、layout_limit_exceeded、hdc_missing、
dependency_missing、sdk_unsupported、timeout、output_budget_too_small。

observe/parse 默认 max_output_bytes=16384（4096..262144）、max_nodes=300（1..5000），
timeout=30（1..120 秒，清理最多另加 2 秒）；doctor 默认 10 秒。
单根过大时返回 tree=null、returned_node_count=0、truncated=true 和完整 layout_path。
最小 envelope 也过大时返回 output_budget_too_small，宿主需提高预算或缩短路径。
