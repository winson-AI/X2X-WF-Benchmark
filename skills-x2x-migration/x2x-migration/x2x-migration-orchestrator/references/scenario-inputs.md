# 样本来源和业务分支

先从源码和需求确定输入条件，再独立设计断言。单次场景与分片路径都可以在现有 `input` 旁声明 `when`、`inputBinding`，两项可独立使用。前者确认样本符合业务分支，后者把冻结输入与受控样本逐字段核对。即使验证字段缺失也要显式给出输入对象。

## 绑定外部样本

用项目适配器从接口、存储、文件或受控环境取得数据，保留采集依据。先脱敏，禁止将凭据写入样本。按项目实际情况选择转换前的取样点，将相关数据保存为 UTF-8 JSON。例如 `samples/free.json` 的内容如下，行尾有一个 LF。

```json
{"caseId":"price-free","source":"catalog","purpose":"render","data":{"items":[{"price":0,"sku":"A"}]}}
```

下列片段与场景或路径的其他字段合并使用。调整样本时按实际文件字节重新计算 SHA-256。

```json
{
  "id": "price-free",
  "input": {"amount": 0, "item": "A"},
  "inputBinding": {
    "path": "samples/free.json",
    "sha256": "e7118739a657a056d1df198b65faf639109ff0e4ddc53d961c7a09a8c8cfafbd",
    "source": "catalog",
    "purpose": "render",
    "fields": {"amount": "items.0.price", "item": "items.0.sku"}
  },
  "when": {"all": [
    {"path": "amount", "op": "eq", "value": 0},
    {"path": "item", "op": "nonblank"}
  ]}
}
```

- 单次运行相对 profile 文件所在目录解析 `path`，分片相对分片控制目录解析。文件必须在目录内，禁止符号链接和向上引用。冻结后继续核对路径和原始字节。样本中禁止重复键和非有限数字。
- 样本的 `caseId` 对应场景或路径 ID。`source` 和 `purpose` 使用稳定的来源与用途标识。需要追溯采样构建时，在样本和绑定中同时指定 `sourceBuildSha256`，两处的摘要必须一致。审计仍需核查原始来源和装载记录。
- `fields` 的键是输入顶层字段名，值是相对样本 `data` 的路径。只投影白名单字段，选中对象或数组会包含完整子树。投影结果必须与冻结的 `input` 完全相同。缺少末级键时仅允许与该输入字段的 `missing` 条件配合使用。
- 每个样本用独立 ID。原始样本被改写、换错来源或绑定其他场景时应停止并查证。修复后必须按[原样本复验](evidence.md)，另一个满足相同条件的样本不能关闭原失败记录。

## 判定条件

`when` 可以是单个条件，也可以用 `all` 要求一组条件同时满足。路径相对冻结的 `input`，用点分隔键。键名支持文字、数字、下划线、连字符。数组索引从 0 开始。父对象缺失、类型不符、数组越界均为配置或数据错误。

| 操作 | 取值和约束 |
|---|---|
| `eq`、`ne` | 提供 `value`，要求字段存在。按 JSON 值严格比较，区分 `false`、`0`、`0.0`、`"0"`、`null` 和空字符串 |
| `gt`、`gte`、`lt`、`lte` | 提供 `value`，两边均为有限数字 |
| `exists`、`missing` | 省略 `value`，检查末级键是否存在，值为 `null` 时仍存在 |
| `nonblank` | 省略 `value`，要求字段为去除首尾空白后仍有内容的字符串 |

## 复核候选

[输入检查器](../scripts/scenario_inputs.py)在同一功能或验收项、目标、来源、映射和其他字段条件下寻找边界。显式指定 `stateId` 时还按状态区分。例如已测价格大于零时，提示检查同一条件下价格等于零的样本。候选通过 `caseId` 和从 0 开始的 `conditionIndex` 引用原条件。替换该字段的条件，保留其他字段的约束。`valueFrom` 为 `condition` 时沿用引用的值，`oppositeBoolean` 取反，`emptyString` 取空字符串。

候选只供测试设计复核。确认业务语义、补齐样本和独立断言后，按原流程冻结。输入条件满足仍需实测分支触发、两端实际消费和业务结果。
