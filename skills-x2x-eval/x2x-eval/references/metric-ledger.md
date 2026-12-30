# 指标台账（metric_ledger）

分母为 0 的指标写入 `value: null`，包括无完成用例、无适用平台项及[零埋点诊断](measurement-contract.md#零埋点诊断)。保留计数和列表摘要。复核时需要报告显式给出 null，缺字段、补零或补满分均不一致。历史台账中零分母记 0 的结果应单列，不能覆盖旧件或直接当作新版数值。

同一个百分比，可能来自完全不同的统计列表。分母总数相同、`featureKey` 集合相同，
但分子成员、状态分布或 TC gating 结果不同，指标数值却可能恰好相同。只比较
百分比，会把「换了统计列表」误读成「指标稳定」。

`scripts/metric_ledger.py` 把「计算同一指标时采样到的统计列表」固化为可复核台账，
让独立重复时的核对变成逐位比较。

## 1. 台账结构

```json
{
  "schema": "metric-ledger-1",
  "formulaVersion": "mv-1",
  "contractVersion": "mc-1",
  "kinds": {
    "fp": {
      "count": 0,
      "idSetSha256": "...",
      "featureKeySetSha256": "...",
      "statusCounts": {"full": 0, "part": 0, "none": 0},
      "canonicalRowsSha256": "..."
    },
    "tc": {"count": 0, "idSetSha256": "...", "...": "..."},
    "trk": {"count": 0, "idSetSha256": "...", "...": "..."}
  },
  "metrics": {
    "coverageStrict": {
      "value": null,
      "denominatorCount": 0,
      "denominatorIdsSha256": "...",
      "numeratorIdsSha256": "...",
      "weightedNumeratorSha256": "...",
      "numeratorMass": 0.0,
      "formula": "full/denominator",
      "partWeight": 0.0
    },
    "coverageLoose": {"...": "..."},
    "coverageStrictExPlatform": {"...": "..."},
    "behaviorEquivalence": {
      "value": 0.0,
      "denominatorIdsSha256": "...",
      "numeratorIdsSha256": "...",
      "autoDerivedPass": 0,
      "explicitPass": 0,
      "gatingTraceSha256": "..."
    },
    "trackingStrict": {"...": "..."},
    "trackingLoose": {"...": "..."}
  },
  "resolution": {
    "gating": "explicit-first（TC.result 显式优先；null → 关联 FP 状态 gating）",
    "partWeight": 0.5,
    "sortKey": "featureKey（缺省回退 id）",
    "derivedTcStatusCounts": {"...": 0}
  },
  "ledgerDigest": "..."
}
```

- 每个 `kind` 只投影**身份与状态**（`featureKey`/`id`/`module`/`status`/`group`/
  `fps`/`result`/`autoDerived`），不含置信度、证据文本等易变字段；同一批统计列表
  重跑时摘要恒定。
- 每个指标记录分母列表、分子列表、加权分子与数值；`behaviorEquivalence` 另记
  gating 轨迹摘要，证明「哪些 TC 是显式判定、哪些由 FP 状态推出」。
- `canonicalRowsSha256` 按 `featureKey`（缺省回退 `id`）排序后计算，保证输入顺序
  不影响台账。
- `ledgerDigest` 覆盖除自身外的全部字段。

## 2. 三态裁决

`diff` 比较两份台账，对每个指标给出：

| 裁决 | 含义 | 处置 |
|---|---|---|
| `LIST_IDENTICAL` | 分母/分子/加权列表与数值都相同 | 可作为同列表重复 |
| `VALUE_DRIFT` | 列表相同、数值不同 | 计算逻辑漂移（公式/精度/加权） |
| `LIST_DRIFT` | 分子或分母列表不同 | 统计对象换了，百分比不可直接比较 |

零埋点诊断还会比较检索范围说明。两轮说明不同时，`kinds.trk.sameEmptyTrackingReason` 为 false，整份台账标为 `METRIC_INPUTS_DRIFT`。

只有 `SAME_METRIC_INPUTS`（全部 `LIST_IDENTICAL`）才允许把两轮当作「同一指标重复」。
`LIST_DRIFT` 即使数值相同也必须披露。

## 3. 使用

```bash
# 从 P3 输入生成台账
metric_ledger.py build --fp fp.jsonl --tc tc.jsonl --trk trk.jsonl \
    --out functional/metric-ledger.json

# 独立复算：重算并核对台账，可选核对已发布报告数值
metric_ledger.py verify --round roundDir --report functional/migration-eval.json

# 两轮/两方法台账比对（LIST_DRIFT 时非零退出）
metric_ledger.py diff --a roundA/metric-ledger.json --b roundB/metric-ledger.json
```

`functional_migration_eval.py` 在 P3 阶段自动写出
`functional/metric-ledger.json`，把摘要写入 `run-manifest.json` 的 `metricLedger` 段；
若 `measurement.metricLedger` 已预注册，则重算摘要必须一致，否则按
`requireMetricLedger` 告警或失败。`eval_extraction_gate.py` 的 C17 用当前
FP/TC/TRK 输入重算台账，与发布台账逐位比对。

| 配置键 | 默认 | 作用 |
|---|---|---|
| `measurement.metricLedger` | — | 预注册台账（至少含 `ledgerDigest`） |
| `measurement.requireMetricLedger` | `false` | 台账不一致时硬失败 |

## 4. 与稳定性包络的关系

`stability_envelope.py` 的分层键已包含分母（`denominatorKey`）。台账进一步回答
「同一分母层里，分子是不是同一批条目」。两者互补：

- 分母不同 → 不同层，不做同层方差；
- 分母相同但台账 `LIST_DRIFT` → 虽可计算方差，但必须标注「统计列表已变」，
  不能把数值稳定当作重复性证据。

## 5. 边界

- 台账只证明「列表与数值可复核」，不证明判定语义正确；语义正确性仍由复判协议、
  黄金集与人工抽检负责。
- 台账摘要按 `featureKey` 排序；若输入缺少 `featureKey`，回退 `id`，此时
  「同 ID 换内容」不会改变台账，应由 `feature_identity.py` 的身份契约单独拦截。
- `value` 保留 5 位小数；比较数值时使用台账值，不用报告里的四舍五入展示值。
