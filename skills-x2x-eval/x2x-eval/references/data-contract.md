# 数据冻结、回放与身份

同一状态的两个实现消费相同的业务输入，使用可验证的请求身份、响应摘要和状态回执关联证据。直接提供输入文件时可使用[绑定证明](live-capture-preparation.md)，无需录制网络请求。

## 按需冻结

先确认[外部工具](external-inputs.md)、录制范围和脱敏规则。单个录制日志仅包含一个运行标识和状态。为每份数据选择独立的空目录。

```bash
python3 scripts/preflight.py --config eval-config.json --inputs-only --stage freeze --json
python3 scripts/freeze_recording.py --config eval-config.json --log recording.log --run-id "$RUN_ID" --state-id "$STATE" --revision "$REVISION" --workdir "$WORK" --out-ts "$MODULE"
```

检查解码、冻结、校验各步骤退出状态。保存已校验的冻结包及其摘要。`--out-ts` 仅用于需要模块的适配器。通过 `--normalizations` 显式声明允许忽略的非业务字段。不得抹除会改变请求语义的字段。

## 回放与核验

在采集前安装适配器，确认已就绪并记录命中、未命中、异常与实际消费。回显优先提供完整请求对象，包含 `kind` 和身份计算所需字段。SDK 简写仅在冻结包可唯一确定函数和所需参数或提供 `dataContract.echoTemplate` 时使用。多种请求形态并存时逐条提供完整对象。

```bash
python3 scripts/cross_end_identity.py --config eval-config.json --state "$STATE" --echo-log "$ECHO_LOG"
```

用 `target_replay_preflight.py` 核验待评实现回放，用 `same_data_manifest.py` 汇总身份与实际消费证据。核对状态、请求序列、响应摘要及变化后输入，区分必要请求与可豁免请求。缺片、未命中、意外联网、状态串用或消费不明时，保留记录并阻断相关评分。

## 页面级核验配置

`dataContract.sameDataCheck` 中的 `frozenBundlePattern` 与 `targetPreparePattern` 使用 `<stateId>` 插入状态标识。默认位置为 `recordings/<stateId>/frozen-bundle` 和 `receipts/target-replay-prepare-<stateId>.json`。页面状态使用 `unit: page`，`id` 省略时由 `state` 提供。准备回执包含 `config.records` 与 `normalizations`。`dataContract.echoPrefix` 用于匹配请求回显标记。

可用 `sourceFrozenModule` 提供按状态标识索引的 JSON 对象或导出 `FROZEN_STATES` 的模块。每条记录有 `requestId` 和 `sha`。需要验证部署产物时提供 `sourceDevpackReceipt` 或 `targetInstallTailReceipt`。后者还需要 `targetPageDirs` 从状态标识映射到实际页面目录，以及 `targetPageRoot` 和 `targetEntry` 指定目录根与入口文件。查阅结果时检查 `skipped`，未执行的项目不构成一致性证明。
