# 轮内复判与共同核心映射（intra-round rejudge / common-core crosswalk）

> 定位：解决两类「数字不稳定」问题的执行侧规范：
> 1. **轮内随机性**：同一轮只判一次，点估计无法自证；一轮内做 K 次盲复判，轮内给出共识与置信。
> 2. **跨轮不可比**：两轮分母构成不同（新增/消失/拆分/合并），as-measured 差异混入构成效应；
>    映射到共同核心后，同时发布 as-measured 与 common-core 双口径。
> 与 [measurement-contract.md](measurement-contract.md) 配套：复判协议写进锁，映射结果进报告。
> 本文与执行器均为通用机制，不含具体评估轮次/项目/数据。

## 1. 轮内多轮复判协议（P0–P5）

### P0 预注册（先协议，后结果）

在查看任何 pass 结果前，把以下内容写入 `measurement.lock.json.judge` 并追加台账
`protocol-registered`：

```jsonc
{
  "passes": 3,              // K，必须 ≥3
  "minRuns": 3,             // 条目至少被 K 个 pass 中几个判过，才可能进 final
  "minAgreement": 0.8,      // 多数档的最低一致率
  "minKappa": 0.6,          // 轮内多评估者一致性门槛（Fleiss' κ）
  "auditRate": 0.1,         // 对「一致条目」随机抽审的比例（共同错误探测）
  "maxAuditError": 0.1,     // 抽审错误率上限
  "maxPasses": 5,           // κ 不达标时最多追加到几轮
  "stopping": "K 次后若 κ 低于门槛则追加 1 轮；仍不达标发布 low-quality 标记",
  "blind": true,
  "seed": 42,
  // 轮内保留（先投票后置信，见 reliability-acceptance.md）
  "retentionPolicy": "vote-then-confidence",  // legacy | vote-then-confidence | auto
  "confidenceThreshold": 0.85,                // 未过半命中条目的保留阈值
  "maxDropRate": 0.10,                        // 舍弃占比上限
  // 可靠性口径（默认只披露；acceptance 显式打开才硬化）
  "boundaryDefinition": "any-pass",          // 边界值集只含不确定态；tc.fail 不计入
  "boundaryEmptyPolicy": "not-applicable",   // 空边界层记 N/A；fail=阻断
  "boundaryMinItems": 20,                     // 边界态最小样本量
  "boundaryPrevalenceCap": 0.85,              // 多数类占比超此值 → κ 失真，转 AC1
  "requirePrevalenceRobust": false,
  "prevalenceRobustMetric": "ac1",
  "prevalenceRobustMin": 0.60,
  "requireKappaCI": false,
  "kappaCILower": 0.50,                       // 边界 κ 的 CI 下界
  "overallKappaCILower": 0.60                 // 总体 κ 的 CI 下界
}
```

纪律：K、门槛、停止规则、种子先定；不允许看到结果后调低门槛或删条目。

### P1 全量判定

- 每个 pass 按**同一份冻结分母 ID** 全量判定；不得增删 ID、改 ID 域或换粒度。
- pass 之间不交换判断（提示词卫生：事实可传，判断不可传）。
- 每个 pass 是一个独立目录，例如 `passes/p1/fp.jsonl`、`passes/p2/fp.jsonl`。

### P2 盲复判

- pass 标签匿名/顺序独立；执行者不知道当前是第几 pass，也不知道其他 pass 的结论。
- 同一执行者可在不同时间做多个 pass，但不得回看上一 pass 的输出；更稳妥的是不同执行者。
- 复判只回答「这条判成什么」，不重新枚举分母——分母由锁固定。

### P3 争议与随机审计

- **争议桶**：同一 ID 在不同 pass 出现不同值 → 全量进争议披露（不静默取第一个）。
- **随机审计**：对「所有 pass 一致」的条目按 `auditRate` 抽样，人工/独立 agent 复核；
  目的是发现**共同错误**（同 prompt/同锚定导致的同向误判），这类错误不会被多数投票发现。
- 审计结果回填 `audit-sample.jsonl` 后重跑脚本，报告给出 `errorRate`；超过
  `maxAuditError` 标 `COMMON_MODE_RISK`，相关结论降级为待仲裁。

### P4 共识与置信（vote-first, confidence-second）

旧口径（全票才算共识）会把"三次都出现但取值 1:1:1"的条目扔进 unresolved，进而让下游
TC 悬空引用、C4 失败。新口径分两层（详见
[reliability-acceptance.md](reliability-acceptance.md)）：

**第一层：投票保留**

| 条件 | 取值 | 去留 |
| --- | --- | --- |
| `support × 2 > K`（严格过半命中） | 多数值；无多数取相对多数；平票按保守序 | final（`retention=vote-majority`） |

- 计票对象是**数据是否命中**：K=3 时出现 ≥2 次即保留，即使三次取值不同；
- 同一样本内先按 `id`/`featureKey` 去重，同一样本只投一票；
- **保守序**（不抬高指标）：`fp` none-platform<none-dissolved<none<part<full；
  `tc` blocked<pending<auto<fail<pass；`trk` miss<part<ok；
- 保留原因记入 `valueResolution`：`majority-of-K` / `majority-of-present` /
  `plurality-of-present` / `tie-break-conservative`。

**第二层：未过半 → 逐条全局置信度**

| 条件 | 取值 | 去留 |
| --- | --- | --- |
| 未过半命中，全局判断 `confidence ≥ confidenceThreshold`（默认 0.85） | 全局判断值 | final（`retention=confidence`） |
| 未过半命中，`confidence < 阈值` | — | **dropped**（留痕，不进分母） |
| 未过半命中，**缺全局判断** | — | **unresolved**（不静默删，gate BLOCK） |

- `dropRate = dropped / union ≤ maxDropRate`（默认 0.10），超限 BLOCK；
- TC 引用的 FP 被舍弃 → TC 记 `dependency-dropped`（或 `--keep-orphans` 交 C4 暴露）；
- 舍弃会改变分母，报告必须并列 `dropped` 清单与 best/worst 敏感性上下界，
  不得把舍弃后的比率当作全量比率的无偏估计；
- `legacy` 口径仍保留（`--retention legacy`），但新预注册一律用
  `vote-then-confidence`。

同时发布：

- **Fleiss' κ**（完整评分条目）与 bootstrap 95% CI；
- **AC1 / PABAK / po / pe / majorityShare**（边际偏斜诊断，见 §独立性与分层）；
- **两两一致率矩阵**（哪个 pass 是离群）；
- **分状态率**（consensus 的 full/part/… 比例与 CI）；
- **rater 覆盖**（只被一个 pass 判到的条目比例）；
- **retention 汇总**（`keptByRetention` / `valueResolution` / `droppedByReason`）。

### 独立性与分层（新增）

- **pass 元数据**：每个 pass 记录 `model` / `promptHash` / `contextHash` / `temperature` /
  `passOrder` / `role`（`judge`|`adversarial`|`auditor`）。用 `--pass-meta` 传入或放同名
  `.meta.json`。
- **独立性裁决**：K 个 pass 的 `(model,promptHash,contextHash)` 全相同、且无
  反方审计角色时，视为**单一来源**：`effectiveK=1`，K/K 一致的 0.95 档降为 0.85。
  只有不同模型/提示/上下文或反方审计角色才算独立证据。
- **分层复判**：边界态（FP `part`/`none`/`none-platform`/`none-dissolved`，TC
  `fail`/`blocked`/`pending`/`auto`，TRK `part`/`miss`）必须全 K 复判；稳定态可抽样，
  但须在 `report.kinds[kind].strata` 如实披露 `completeRate` 与缺失清单。边界态
  覆盖不足时该类型标记 `quality=low`。报告同时给出 `kappaByStrata.boundary/stable`
  （Fleiss' κ + CI）、`ac1`、`pabak`、`po`/`pe`/`majorityShare` 与 `admissible`
  标记。边界态 κ 默认下限 0.50（见 `acceptance.boundaryKappa`）：总体 κ 达标不能替代
  边界态一致性。
- **κ 悖论处置（预注册）**：当边界态多数类占比 ≥ `boundaryPrevalenceCap`（默认 0.85）
  时，`pe` 被抬高会让 κ 失真甚至为负。此时报告置 `admissible=false`，并在
  `acceptance.requirePrevalenceRobust=true` 时以 **Gwet's AC1**（`prevalenceRobustMin`，
  默认 0.60）为主口径，κ 仍并列发布。**不得**仅凭 κ 为负就宣布"判定不可靠"，也不得
  把 AC1 当作降低门槛的借口：两者必须同时出现在报告里。
- **序贯停止**：κ（或预注册的 AC1）低于门槛、或 κ 的 bootstrap CI 下界低于
  `kappaCILower`、或独立性不足时 `summary.sequential.needsAdditionalPass=true`，
  按 `maxPasses` 追加 pass；追加由**下界**触发而不是点估计差一点。仍不达标则发布
  low-quality 并披露，不强行达成一致。

### P5 unresolved 与 dropped

- **unresolved**：未过半命中且缺全局判断（`unjudged`）的条目写入
  `<kind>.unresolved.jsonl`，**不删除、不缩分母**，并让 gate BLOCK。收敛路径是补充
  全局判断、人工仲裁或追加 pass。
- **dropped**：全局置信度不足（`low-confidence`）或依赖被舍弃（`dependency-dropped`）
  的条目写入 `<kind>.dropped.jsonl`，**必须逐条留痕**（原行 + `dropReason` +
  `dropConfidence` + `support`），且 `dropRate` 受预注册上限约束。舍弃是"明确弃权"，
  不是"静默删除"；报告须同时给出 best/worst 敏感性上下界。


### 自检（脚本内置）

- `passes == protocol.passes`；
- 每个 pass 的 ID 集与锁一致（`idsSha256`/计数）；
- `final + unresolved + dropped == judged union == locked denominator`；
- `retention=vote-then-confidence` 时 retention verdict 必须 PASS，`dropRate ≤ maxDropRate`，
  且 `dropped` 逐条留痕；
- `final` 条目必须是"过半命中"或"全局置信度 ≥ 阈值"；`unresolved` 只能是缺全局判断；
- 同输入双跑 `selfCheck.digest` 相同；
- κ / 边界态 κ（或预注册 AC1）/ CI 下界不达标、审计错误率超限、分母漂移 →
  `quality=low`，严格模式非零退出。

## 2. 复判输入/输出契约

```bash
python3 scripts/intra_round_rejudge.py \
    --fp passes/p1/fp.jsonl passes/p2/fp.jsonl passes/p3/fp.jsonl \
    --tc passes/p1/tc.jsonl passes/p2/tc.jsonl passes/p3/tc.jsonl \
    --trk passes/p1/trk.jsonl passes/p2/trk.jsonl passes/p3/trk.jsonl \
    --labels p1,p2,p3 --lock measurement.lock.json \
    --retention vote-then-confidence \
    --global-judgment arbitration/fp.jsonl arbitration/tc.jsonl arbitration/trk.jsonl \
    --out-dir rejudge --min-kappa 0.6 --seed 42 --strict
```

输出：

```
rejudge/
├── report.json                 协议/锁校验/分类型 κ/AC1/一致率/保留/审计/自检/守恒桶
├── fp.final.jsonl              过半命中或置信达标，可作为 P3 输入
├── fp.unresolved.jsonl         缺全局判断（不缩分母，gate BLOCK）
├── fp.dropped.jsonl            置信不足/依赖舍弃（逐条留痕，受 dropRate 上限约束）
├── tc.final.jsonl / tc.unresolved.jsonl / tc.dropped.jsonl
├── trk.final.jsonl / trk.unresolved.jsonl / trk.dropped.jsonl
├── audit-sample.jsonl          随机审计抽样（待回填）
└── manifest.json               输入/输出摘要 + 协议摘要
```

关键字段：

- final 行：原行字段 + `confidence` / `confidenceBasis` / `votes` / `runs` / `agreement` /
  `passIds` / `disputed`；保留策略下另有 `retention`（`vote-majority`|`confidence`）、
  `retentionBasis`（`valueResolution`）、`retentionConfidence`；
- TC 的 `result=null` 在投票中记为 `auto`，final 仍还原为 `null`，由 P3 走 gating；
- unresolved 行额外带 `unresolvedReason`；dropped 行带 `dropReason`/`dropConfidence`；
- `report.json.buckets[kind] = {expected, final, unresolved, dropped, judgedUnion, extra, missing}`，
  供 `measurement_lock.py build --rejudge-report` 校验
  `final + unresolved + dropped = baseline`（`dropped` 非空时另外校验 `dropRate` 上限）；
- `report.json.summary` 另含 `retentionPolicy` / `retentionByKind` /
  `droppedByKind` / `dropRateByKind` / `ac1ByStrata` / `strataAdmissible`。

## 3. 为什么还需要跨轮复判

轮内复判控制的是「同一轮内的判定随机性」；跨轮复判（`multi_run_align.py`）控制的是
「整轮重新分析（含分母重枚举）的方差」。两者不能互相替代：

| 机制 | 分母 | 回答 | 执行器 |
| --- | --- | --- | --- |
| 轮内复判 | 锁定，不重枚举 | 同一条目判成什么？轮内一致吗？ | `intra_round_rejudge.py` |
| 跨轮复判 | 每轮独立枚举 | 分母构成是否稳定？哪些条目新增/消失？ | `multi_run_align.py` |

推荐顺序：先跨轮/独立抽取得到候选分母 → 冻结 → 每轮内部 K 次盲复判 → final 进 P3。
若只做其中一层，报告必须说明另一层未覆盖。

## 4. 共同核心映射（common-core crosswalk）

### 4.1 问题

新增功能、条目拆分与重新枚举都会改变分母。共同核心只比较两次评估中均存在的语义单元，并对拆分、合并加权。

### 4.2 映射优先级

| 优先级 | 键 | 说明 |
| --- | --- | --- |
| ① | `featureKey` 精确 | 内容寻址身份（[feature-identity.md](feature-identity.md)）；同内容换 ID 仍能对上 |
| ② | 稳定 ID + 内容证据 | 共享 ID **且** 标题/符号/锚至少一项成立；ID 本身不成边 |
| ③ | census 符号指纹 + 内容证据 | `--symbols symbols.stable.jsonl`；同符号但内容证据不足降级为弱映射 |
| ④ | 源码锚重叠 | 同文件行区间 IoU ≥ 0.25（不发明锚，只重排既有引用） |
| ⑤ | 模块 + 归一化标题 | 精确优先；模糊 ≥ `--min-title`（默认 0.9，下界） |

ID 只是位置标签。仅 ID 相同、内容证据不成立的候选进入 `mapping.weakMappings`，计入
`weakMappingMass`，不参与共同核心。映射仍是**多对多**：一个旧条目可对应多个新条目（拆分），
反之亦然（合并）。用并查集把候选边合成 component，而不是强制一对一。

### 4.3 拆分/合并权重

一个 component 有 m 个旧条目、n 个新条目：

- component 在共同核心中只占 **1 个语义单元**；
- 每个旧条目权重 `1/m`，每个新条目权重 `1/n`；
- component 的旧侧得分 = 旧条目状态权重的平均；新侧同理；
- 这样「拆成两条」不会把该语义单元的权重翻倍，「合并成一条」也不会减半。

状态权重（与 P3 口径一致）：

| 口径 | FP | TRK |
| --- | --- | --- |
| strict | full=1，其余 0 | ok=1，其余 0 |
| loose | full=1，part=0.5，其余 0 | ok=1，part=0.5，其余 0 |

### 4.4 双口径与披露

同时发布：

- **as-measured**：各轮按自身分母计算的指标（原始口径，主口径）；
- **common-core**：只保留映射上的 component，按 component 等权；
- **asMeasuredDelta / commonCoreDelta / deltaGap**：差值差 = 分母构成效应；
- **映射覆盖率**：旧/新条目覆盖 + **component 覆盖** + **弱映射质量**；
- **未映射质量**：old-only / new-only 的状态分布、加权质量、偏差方向；
- **拆分权重清单**：每个 1:n / n:1 / n:m component 的成员与权重；
- **弱映射清单**：ID-only/symbol-only 等「有定位但无内容证据」的候选，显式披露而非静默丢弃；
- **commonCoreShare**：`min(oldItemCoverage, newItemCoverage)`，即共同核心覆盖的各自条目比例；
- **弱映射敏感性**：同时给出 `withWeak`（含弱映射）与 `strongOnly`（仅强映射）两套
  common-core Δ 与 `signStable`；异向时 common-core 结论不稳健，只并列披露、不据此下结论。

披露规则：

1. 两个口径并列，禁止只发布 common-core；
2. 覆盖率低（item 或 **component 覆盖 <0.8**）或未映射质量高（>0.2）或弱映射质量高（>0.2）时，
   `coverageLabel=LOW`，common-core 只作参考；
3. 未映射条目不删除：old-only/new-only 全部列入披露，说明其状态与可能影响；
4. 映射方法（`featureKey`/id/symbol/anchor/title）计数随报告发布；模糊标题匹配必须标注为下界；
5. `coverageLabel` 取 `min(oldItemCoverage, newItemCoverage, componentCoverage)`，并叠加
   `maxUnmappedMass` 与 `weakMappingMass` 的阈值判断；只看条目覆盖会把「一对一但整体缩水」
   误判为可映射。

### 4.5 执行器

```bash
python3 scripts/common_core_crosswalk.py \
    --old old/fp.final.jsonl --new new/fp.final.jsonl --kind fp \
    --symbols symbols.stable.jsonl --weight-mode loose \
    --out crosswalk.json
# 严格口径 / 排除平台特例
python3 scripts/common_core_crosswalk.py --old … --new … --kind fp \
    --weight-mode strict --exclude-platform --out crosswalk-strict.json
```

输出要点：

```jsonc
{
  "old": {"count": 0, "asMeasured": {"denominator": 0, "numerator": 0, "rate": 0}},
  "new": {"count": 0, "asMeasured": {"…": "…"}},
  "mapping": {
    "coverage": {"oldItemCoverage": 0, "newItemCoverage": 0, "componentCoverage": 0,
                 "weakMappingMass": 0,
                 "methodCounts": {"featureKey": 0, "id": 0, "symbol": 0,
                                  "anchor": 0, "title": 0}},
    "splitWeights": [{"componentId": "C0001", "mapping": "1:n",
                      "old": ["…"], "new": ["…"], "oldWeight": 1.0, "newWeight": 0.5}],
    "edges": [{"old": "…", "new": "…", "method": "featureKey", "contentVerified": true,
               "titleSim": 0, "symbolMatch": true, "anchorIoU": 0, "sameModule": true}],
    "weakMappings": [{"old": "…", "new": "…", "method": "id",
                      "reason": "id-without-content-evidence", "contentVerified": false}],
    "unmapped": {"old": {"count": 0, "statusDistribution": {}, "weightedMass": 0},
                 "new": {"…": "…"}}
  },
  "commonCore": {"denominator": 0, "old": {"rate": 0}, "new": {"rate": 0},
                 "delta": 0, "improved": 0, "regressed": 0, "unchanged": 0},
  "comparability": {"asMeasuredDelta": 0, "commonCoreDelta": 0, "deltaGap": 0,
                    "coverageLabel": "HIGH|MEDIUM|LOW",
                    "componentCoverage": 0, "maxUnmappedMass": 0,
                    "weakMappingMass": 0, "disclosure": "…"},
  "selfCheck": {"ok": true, "checks": [], "digest": "…"}
}
```

自检：旧/新侧 component 权重和 = component 数；映射/未映射桶守恒；common-core 非空；
同输入双跑同 digest。

### 4.6 可比性门禁（compare_gate.py）

共同核心映射回答「怎么比」，可比性门禁回答「**能不能比**」。比较前先跑：

```bash
python3 scripts/compare_gate.py --a runA/ --b runB/ --out compare-gate.json
```

裁决：

| 裁决 | 条件 | 动作 |
| --- | --- | --- |
| `COMPARABLE_DIRECT` | 同公式/同契约/同分母/同身份版本/同 gating | 直接比较 |
| `COMPARABLE_COMMON_CORE` | 分母不同 + 映射 HIGH + 自检通过 | as-measured 与 common-core 并列 |
| `COMPARABLE_WITH_DISCLOSURE` | 分母未锁定、映射 MEDIUM、源码树不同（as-measured）、统计列表不同，或 autoDerivedShare 差 0.10–0.25 | 只并列披露 |
| `NOT_COMPARABLE` | 公式/契约/身份版本不一致、gating 不同、autoDerivedShare 差 >0.25、锁漂移、覆盖 LOW/缺映射/自检失败、代码图谱分析器/快照/一致性异常 | 不得比较 |

纪律：不可比时默认非零退出；不要用「两个数字都算出来了」当作可比证据。行为等价率若大量来自
FP gating 自动推导，两个评估的 `autoDerivedShare` 差距过大就说明不是同一构造，不能直接横比。

除分母/公式/身份外，门禁还消费两份新摘要：

- **代码图谱契约**（`functional/run-manifest.json.codeGraph`）：分析器画像、schema、
  快照、源码树与一致性。分析逻辑不同、schema 不同、图谱过期，或同树同逻辑但快照
  不同，一律 `NOT_COMPARABLE`；源码树不同只降级为 `COMPARABLE_WITH_DISCLOSURE`。
- **指标台账**（`functional/run-manifest.json.metricLedger`）：各指标的分子/分母/
  加权列表摘要。列表不同（`LIST_DRIFT`）时，即使百分比相同，也只能
  `COMPARABLE_WITH_DISCLOSURE`，不得声称「指标持平」。

## 5. 与 P3 / 报告的集成

`eval-config` 的 `functional.migrationEval.measurement` 块（见
[eval-config.schema.md](../config/eval-config.schema.md)）可声明：

```jsonc
"measurement": {
  "lock": "measurement.lock.json",
  "requireLock": true,
  "featureContract": "feature-contract.jsonl",
  "requireIdentity": true,
  "rejudgeDir": "rejudge",
  "requireRejudge": true,
  "multiRun": "aligned/alignment-summary.json",
  "minRounds": 3,
  "requireMultiRun": true,
  "enumeration": "enum/gate.json",
  "crosswalk": {"old": "old/fp.final.jsonl", "new": "new/fp.final.jsonl", "kind": "fp"},
  "requireCrosswalk": true,
  "formulaVersion": "mv-1",
  "mode": "acceptance"
}
```

P3 行为：

1. `rejudgeDir` 存在时，自动以 `<dir>/fp.final.jsonl` 等作为输入（若未显式覆盖）；
2. 校验 P3 输入计数 = rejudge `buckets.final`，防止误把 unresolved 当分母；
3. 校验 `featureContract`：`featureKey` 覆盖、重复键、ID→key 映射（同 ID 换内容即不一致）；
4. 锁/复判/身份/映射/多轮**未提供或自检未过**时，`require*` 控制 fail-closed 或披露继续
   （`requireIdentity` 还要求存在冻结的 `featureContract`，`requireCrosswalk` 要求存在映射，
   `requireMultiRun` 要求 `multiRun` 报告或行内 `runs`/`confidence` ≥ `minRounds`）；
5. `mode=acceptance`（默认，严格档）时任一前置未过即 fail-closed；仅显式 `mode=diagnostic` 只披露；
6. `migration-eval.json.measurement` 与 `functional/run-manifest.json` 记录锁/复判/身份/构造摘要；
7. 报告 §1/§4 展示公式版本、锁状态、轮内 κ、common-core 覆盖率、双口径差值与「诊断值」徽章。

## 6. 纪律清单

- 先预注册，后看结果；不因结果调门槛。
- 分母锁与复判分离：复判不重枚举分母。
- 跨轮对齐用 `featureKey`；ID 只是标签，不得单独作为同一功能的证据。
- 轮内与跨轮各司其职，不互相冒充。
- unresolved / 未映射 / 低覆盖全部披露，不静默删除、不缩分母。
- common-core 不能替代 as-measured；两个口径必须并列。
- 单轮未复判的报告只能作诊断，不能声称「稳定复现」。
