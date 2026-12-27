# 采集准备与执行

使用已有证据时跳过设备操作。新增采集先按[设备准备](device-setup.md)确认控制方式与授权，再准备[隔离探针](probe-build.md)。仅在设备控制和日志协议符合脚本要求时使用内置批采工具，其他环境通过[外部采集器](external-inputs.md)或导入证据接入。

## 输入和绑定

1. 明确 `run.id`、`run.outputRoot`、`dataContract.mockSet` 和两端设备、启动命令、日志标记。按[输入矩阵](mock-matrix.md)准备 `manifest.json`、`fixtures/<id>.json`、可选的 `after/<id>.json`。每端分别指定 `liveCapture.bindings.<side>.path` 与 `format`，可用 json 或 ts。使用不同的评估副本文件，避免覆盖原始输入。
2. 执行下列命令。初始化只用于新采集。检查预写清单后再写入并核验绑定。

```bash
python3 scripts/live_capture_start_origin.py --config eval-config.json --init
python3 scripts/live_capture_fixtures_sync.py --config eval-config.json --dry-run
python3 scripts/live_capture_fixtures_sync.py --config eval-config.json
python3 scripts/binding_proof.py --config eval-config.json
```

3. 部署两端副本并确认运行版本与输入。用 `live_capture_anchor_probe.py` 取得锚点，按[起点校准](start-alignment.md)测量、同步、重建并复核。绑定变更后重新生成证明。

## 预检与批采

```bash
python3 scripts/binding_proof.py --config eval-config.json --check
python3 scripts/live_capture_preflight.py --config eval-config.json --end both
python3 scripts/live_capture_batch.py --config eval-config.json --end source --smoke
python3 scripts/live_capture_batch.py --config eval-config.json --end target --smoke
```

确认就绪、输入、内容、起点、操作前后变化及稳定帧。抽查通过后去掉 `--smoke` 分端执行。可使用 `--only` 限定单元，`--resume` 仅用于同一配置和输入的中断恢复。留存失败日志、原始截图、节点树与收据，核对计划数、实际数和可比数。阻塞项按[异常诊断](pitfalls.md)处理。
