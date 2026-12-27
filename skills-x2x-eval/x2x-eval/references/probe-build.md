# 构建隔离探针

优先使用项目提供的构建流程。需要校验脚本产物与打包标记时，可运行 `build_probe_package.py`。仅在已授权的隔离副本中执行可信命令，先核对构建、打包目录及归档范围。

```bash
python3 scripts/build_probe_package.py --cwd "$COPY" --template-id "$ID" --build-cmd "$BUILD" --pack-cmd "$PACK" --log-marker "$LOG_MARKER" --artifact "$ENTRY" --markers "$MARKERS" --pack-pattern "$PATTERN"
```

`--markers` 是逗号分隔的必需标记。`--pack-pattern` 支持 `{templateId}`。用 `--src-dir`、`--pack-dir`、`--archive-dir` 指定副本内的目录。确认产物新鲜、日志包含要求的标记、入口保留回执代码、归档与部署产物摘要一致。构建通过后仍需核验设备实际加载的版本与输入。
