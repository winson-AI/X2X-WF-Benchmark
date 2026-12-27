# 稳定性、复现性与鲁棒性包络（stability_envelope）

多轮评测里最容易犯的错，是把「实现变化」「评估器迭代」「随机噪声」混在一个百分比差里。
`scripts/stability_envelope.py` 不重算 P3 指标，只消费已冻结产物，机械回答三个不同的问题：

| 断言 | 问题 | 失败意味着 |
|---|---|---|
| **复现性 reproducible** | 同内容是否得到同身份、同判定？ | 产物里泄入了 ID/路径/时钟/随机源 |
| **稳定性 stable** | 同 scope、同分母、同判定策略的重复轮，离散度是否在噪声内？ | 指标不可重复，点估计没有重复性语义 |
| **鲁棒性 robust** | 换口径、换映射、换判定策略后结论是否翻向？ | 结论依赖口径选择，不能对外声称 |

三者不可互相替代：复现性可以完美而稳定性很差（同输入同输出，但重抽输入就变），
稳定性可以很好而鲁棒性很差（同一构造下很稳，换个口径方向就反）。

## 1. 输入契约

每个轮次一个目录，至少含 `functional/migration-eval.json`；可选
`run-manifest.json`、`functional/run-manifest.json`、`rejudge/report.json`、
`enum/gate.json`、`functional/metric-ledger.json`。

> 两份清单分工读取：轮级 `run-manifest.json` 提供 `content/identity/decision`
> 摘要；P3 的 `functional/run-manifest.json` 提供 `codeGraph` 与 `metricLedger`。
> 只有轮级清单时，图谱/台账层按「未观测」处理，不冒充通过。

```bash
stability_envelope.py --round a=runA --round b=runB --out report.json --md report.md
```

或一份 `rounds.json`：

```json
{
  "rounds": [{"label": "a", "dir": "runA"}, {"label": "b", "dir": "runB"}],
  "config": {"minRounds": 2, "tolerance": {"coverageStrict": 0.05}}
}
```

`--strict` 在总等级 C 或同层指标 `UNSTABLE` 时非零退出，用于 CI 门禁。
`--expect expectations.json` 载入预注册期望带；`--strict-expectations` 在任一轮
超出期望带时非零退出。

## 2. 分层：先分组，再谈方差

轮次只有在**同一层**内才允许计算 SD/CV。层的键是：

```text
(scopeKey, graphKey, denominatorKey, methodKey)
  scopeKey       = (sourceTreeHash, targetTreeHash)
  graphKey       = (sourceGraphContractDigest, targetGraphContractDigest)
  denominatorKey = ((fp,count,featureKeySetSha256), (tc,...), (trk,...))
  methodKey      = judgePolicyDigest
```

- 缺 `run-manifest` 的轮次没有 `scopeKey`，退化为 `no-scope`；
- 缺代码图谱契约的轮次 `graphKey=None`，只与同样缺契约的轮次同层；
- 分母不同（计数或 `featureKey` 集不同）即不同层，不参与同层方差；
- 判定策略不同（balanced/lenient、判据版本不同）即不同层，只能作方法敏感度对照。

> **同一码树 ≠ 同一分析逻辑。** `sourceTreeHash` 只证明源码字节相同，不证明
> 图谱是用同一分析器/规则/模块映射构建的。`graphKey` 来自
> [code-graph-contract.md](code-graph-contract.md)：分析器画像、图谱 schema、
> 快照摘要任一不同都不进同层统计。图谱与源码树不一致（`GRAPH_STALE`）时，
> 该轮次直接降级为诊断，不参与稳定性结论。

> **同一百分比 ≠ 同一统计列表。** 两个轮次算出相同的覆盖率，可能分子分母
> 成员完全不同。`metric-ledger.json`（见 [metric-ledger.md](metric-ledger.md)）
> 把每个指标的统计列表固化为摘要；`stability_envelope` 消费它时，列表不一致
> 的轮次不能用作「指标稳定」的证据。

**跨层统计一律标 `DESCRIPTIVE_ONLY`**：只报既有区间，不冒充实测重复，不做显著性结论。

## 3. 四个摘要各管什么

| 摘要 | 语义 | 同内容不同 ID | 同路径双跑 |
|---|---|---|---|
| `contentDigest` | 评估内容身份 | 必须相同 | 相同 |
| `identityDigest` | `featureKey` 集身份 | 必须相同 | 相同 |
| `decisionDigest` | 同身份下的状态分布 | 必须相同 | 相同 |
| `manifestDigest` | 运行字节（含 ID 分配/路径） | 允许不同 | 必须相同 |

- **复现性判定**看前三个：`content`/`identity`/`decision` 全同才算同内容可复现。
- **ID 置换不变性**：`identical content` 但 `idSetSha256` 不同、四指标相同、`identityDigest` 相同。
- **双跑**：同 `roundId` **且**同 ID 集，才要求 `manifestDigest` 相同；同内容不同 ID 的
  `manifest` 不同属预期，不得据此判"不可复现"。
- **同列表**：复现性只证明「同输入的输出一致」，不证明两次计算用的是同一批统计条目。
  `metric-ledger.json` 的 `LIST_IDENTICAL` 才允许把两轮当作同指标重复；`LIST_DRIFT`
  即使数值相同也必须披露（见 [metric-ledger.md](metric-ledger.md)）。

## 4. 统计口径

- **Wilson CI**：比例型指标（覆盖率/等价率/埋点率）的 95% 区间，小样本不塌缩到 0。
- **MDD80**：两独立比例、80% power、双侧 α=.05 的最小可检测差
  `(1.96 + 0.8416) · sqrt(2p(1-p)/n)`。它是**噪声底**：差值小于它，不能宣称方向。
- **离散度**：`SD`、`CV`、`range`。`CV = SD / mean`。
- **口径族**：`strict` / `loose` / `exPlatform` / `weighted`。

### 4.1 同层裁决

| 情形 | 裁决 |
|---|---|
| 有效轮次 < `minRounds` | `INSUFFICIENT` |
| 平均分母 < `minDenominator` | `FRAGILE`（只作方向参考） |
| `CV > maxCv[metric]` | `UNSTABLE` |
| `range > 2 × tolerance` | `UNSTABLE` |
| `range > tolerance` | `FRAGILE` |
| `range > MDD80` | `FRAGILE`（样本量不足） |
| 其余 | `STABLE` |

## 5. 鲁棒性口径

### 5.1 四口径三明治

口径之间应满足定义关系：

```text
strict ≤ exPlatform ≤ loose
strict ≤ weighted  ≤ loose
```

`exPlatform` 排除平台特例，`weighted` 给部分得分。任一越界说明「平台特例」或「部分得分」
算反了，属实现异常（`caliberMonotone=false`）。

同族差再与容差比较：

- `exPlatform - strict ≤ caliberTolerance`
- `weighted - loose ≤ caliberTolerance`

超过容差说明口径选择本身会改变结论量级；只披露，不冒充实测。

### 5.2 映射敏感性

消费 `crosswalk.json` 的 `comparability.sensitivity`：

- `strongOnlyDelta` / `withWeakDelta` / `signStable`；
- `signStable=false` 表示结论方向依赖弱映射，只能 `WITH_DISCLOSURE`；
- `coverageLabel` 为 LOW 或映射缺失时，整份对照降为描述。

## 6. 五层裁决与总等级

| 层 | 通过条件 |
|---|---|
| `reproducible` | 同内容 `identity`/`decision` 一致，或同 ID 集双跑 `manifest` 一致 |
| `identityStable` | `featureKey` 覆盖=1、无重复、`enum/gate.json` 为 `PASS` |
| `judgmentStable` | 总体 κ ≥ `minKappa`、边界态 κ ≥ `minBoundaryKappa`（偏斜分层改判 AC1 ≥ `prevalenceRobustMin`）、`effectiveK` ≥ `minEffectiveK`、`unresolved` ≤ `maxUnresolved`、`dropRate` ≤ `maxDropRate`、retention verdict = PASS |
| `constructionRobust` | 口径单调且同族差在容差内 |
| `predictiveStable` | 每个同层重复组的裁决为 `STABLE` |

总等级：

```text
A = 五层全过
B = reproducible 与 identityStable 通过，其余仍有缺口
C = reproducible 或 identityStable 未过 —— 只能作诊断值
```

> 「未知」不同于「通过」：缺摘要/缺复判/缺枚举裁决时该层为 `null`，总等级不得升到 A/B。

### 6.1 边界态偏斜与 κ 悖论

边界态常常接近单类分布（例如 90% 判 `fail`），这时 Cohen/Fleiss κ 的 `pe` 被抬高，
κ 会在 `po=0.82–0.87` 时跌到 0 附近甚至为负，但成对一致率仍有 89%–94%。这是**指标
适用条件**问题，不是"判定随机"。

处置（必须预注册，且两者同时发布）：

- 报 `κ` + bootstrap CI + `po`/`pe`/`majorityShare`；
- `majorityShare ≥ boundaryPrevalenceCap`（默认 0.85）时，报告置 `admissible=false`，
  以 Gwet's AC1 为主口径（`prevalenceRobustMin` 默认 0.60），κ 仍并列；
- PABAK 仅作参考上界；
- 不得用"κ 为负"直接宣布结果不可信，也不得用 AC1 替换 κ 而不披露；
- 想让 κ 真正达标，应修正边界态定义（判前可识别的不确定条目，而非"判后不是 full"）、
  提高边界样本量/ K、用证据锚点 + rubric 收敛分歧，而不是下调门槛。

详见 [reliability-acceptance.md](reliability-acceptance.md)。


## 7. 期望指标 ± 容忍带（预注册）

容忍带 = `max(实用阈值, 当前分母的 MDD80)`。推荐默认：

| 指标 | 实用阈值 | 备注 |
|---|---:|---|
| `coverageStrict` | 0.05 | 且需 ≥ MDD80 才宣称方向 |
| `coverageLoose` | 0.05 | 跨轮对比首选 |
| `behaviorEquivalence` | 0.05 | 必须并列 `autoDerivedShare` |
| `trackingStrict` | 0.05 | 分母 < 50 时放宽到 0.10 |
| `trackingLoose` | 0.05 | 同上 |
| 同族口径差 | 0.10 | `exPlatform` vs `strict`、`weighted` vs `loose` |
| `minKappa` | 0.60 | |
| `minBoundaryKappa` | 0.50 | 仅在 `majorityShare < boundaryPrevalenceCap` 时作为主口径；边界值集只含不确定态（`tc.fail` 不计入），空边界层记 N/A |
| `boundaryPrevalenceCap` | 0.85 | 超过则 κ 失真，转 AC1 并置 `admissible=false` |
| `prevalenceRobustMin` | 0.60 | Gwet's AC1 口径（`requirePrevalenceRobust`） |
| `boundaryMinItems` | 20 | 边界态最小条目数，否则 CI 过宽；0 条且 `boundaryEmptyPolicy=not-applicable` 时记 N/A |
| `kappaCILower` | 0.50 | 边界态 κ bootstrap CI 下界（`requireKappaCI`） |
| `overallKappaCILower` | 0.60 | 总体 κ bootstrap CI 下界（`requireKappaCI`） |
| `maxDropRate` | 0.10 | 轮内舍弃占比上限 |
| `minEffectiveK` | 3 | 独立性不满足时降档 |
| `maxUnresolved` | 0.05 | |

这些值先作为**预注册默认**写入配置；前 2–3 轮只告警，校准后再转硬门禁。
不要在看到结果后回改阈值；阈值变更必须新开 `protocolVersion` 并披露。

### 7.1 期望带检查

```json
{"coverageStrict": {"target": 0.70, "tolerance": 0.05},
 "trackingStrict": {"target": 0.30, "tolerance": 0.10}}
```

```bash
stability_envelope.py --round a=runA --expect expectations.json \
  --strict-expectations --out r.json --md r.md
```

每轮逐指标输出 `observed` / `delta` / `withinBand` / `resolvable`：

- `withinBand = |observed - target| ≤ tolerance`：是否越出预注册带；
- `resolvable = |delta| ≥ MDD80`：该差值在当前分母下是否可分辨。

**在带内但不可分辨，只能说"未越界"，不能说"达到目标"。** 例如 n≈100 时
MDD80≈0.15–0.20，0.6 与 0.7 的差（0.1）在统计上无法区分。要宣称达成，
要么扩大分母，要么改用配对设计，不能靠多跑几轮堆样本。

## 8. 报告纪律

1. 单轮点估计必须附 CI；无 CI 的轮次标「诊断值」。
2. 跨分母对比必须给 `as-measured` 与 `common-core` 两列，并标 `coverageLabel`。
3. `autoDerivedShare > 0.5` 时标题只能写「推断等价率」。
4. 跨轮差值必须同时给 `MDD80` 与 `signStable`；`signStable=false` 写「结论不稳健」。
5. 「提升/下降」必须能追溯到同 scope + 同分母 + 同策略；否则改写成「既有区间」。
6. 同内容不同 ID 的 `manifest` 差异属预期，不得写成「复现失败」。

## 9. 与其他执行器的关系

| 脚本 | 边界 |
|---|---|
| `measurement_lock.py` | 锁分母/公式/身份/证据/协议，产出摘要 |
| `code_graph_contract.py` | 固化分析逻辑与图谱快照，喂 `graphKey` 与构造鲁棒性 |
| `metric_ledger.py` | 固化每个指标的统计列表，证明同列表而非仅同数值 |
| `enumeration_gate.py` | 裁决 K 份枚举是否收敛，喂 `identityStable` |
| `intra_round_rejudge.py` | 轮内共识与 κ，喂 `judgmentStable` |
| `compare_gate.py` | 两轮之间是否可直接比（分母/身份/图谱契约/统计列表），喂映射敏感性 |
| `round_runner.py` | 单轮执行轨道与 `manifestDigest` 双跑 |
| `stability_envelope.py` | **跨轮**复现/稳定/鲁棒包络与五层评级 |
| `goldenset.py` | 人工真值，校准自动指标是否可信 |

`stability_envelope.py` 不做语义判定，只做机械汇总；所有输入必须是已冻结产物。

## 10. UI 采集层复现边界（与 P3 指标分层互补）

> 本文前九节回答「P3 指标跨轮是否稳定」；本节回答「UI 双端截图/树/像素指标能不能复现」。
> 完整改动面/同源预览/同起点容器边界见
> [ui-comparison-boundaries.md](ui-comparison-boundaries.md)。

| 层 | 可复现性 | 说明 |
|---|---|---|
| 数据身份 | **可复现** | 冻结 seal + canonical/binding 逐文件 sha + 每态 `inputSha256`；同数据同身份 |
| 渲染/采集 | **不保证逐字节一致** | CDN 冷缓存、动画相位、字体/GPU、等待窗口、设备时序；同环境稳定态通常一致，但须回执证明 |
| 像素指标 | **同输入确定** | SSIM/MSE/PSNR 纯算法；LPIPS 依赖权重/设备；可留双跑摘要作确定性证据 |
| DOM/树指标 | **依赖快照与通道** | uiautomator 抓取时机；单端文本能力缺失 → N/A/0 是通道口径，不是文本不一致 |

**可宣称 / 不可宣称**：

- 可：「同数据、同环境、同参数下本轮可重复」「相同输入图上 SSIM/MSE/PSNR 双跑一致」
  「某差异高于噪声底」「重采后数值一致（附例外）」。
- 不可：「同一批 mock 必得同一批截图」「指标必须完全一致」「跨环境 bit-identical」
  「重采通过即可删分母/覆盖首轮」。

**噪声底**：优先 `scripts/noise_floor.py` 标定（合格对 → mean/std/p95 → 阈值=p95+margin）；
无标定则用验收阈值，但报告必须写「未标定噪声底」及所用阈值。差值小于噪声底/`MDD80`
时只能写「未越界/不可分辨」，不得写「提升/下降/达标」。

**证据与例外**：run manifest + 冻结 seal + 双端 binding sha + 逐态截图 sha + 消费回执 +
指标回执 + 报告 QA；重采/补采写 `retake-log`（原值→新值、原因、是否复现），未复现项保留分母，
不得静默换图、跨轮复用旧图旧分或只报一致项。

## 11. 自检

```bash
python3 scripts/stability_envelope.py --self-test
```

自检覆盖：同层复现、ID 置换（manifest 允许不同）、方法变体、同层不稳定、分母不同只描述、
口径越界、枚举 BLOCK 降级、真双跑（同 ID 集 + 同 manifest）、期望带内/带外与 MDD80 可分辨性。
