# 测量契约（measurement contract · 冻结口径 / 分母锁 / 证据锁 / 台账 / 完整性审计）

> 定位：三阶段对齐范式（[migration-parity.md](migration-parity.md)）P3 的**测量前置契约**。
> 它回答的不是「这一轮判成什么」，而是「这批输入、这套公式、这份证据，是否还是同一件事」。
> 目标：让「同输入 → 同口径 → 同数字」成为可校验事实，而不是对执行者记忆的信任。
> 本文与执行器均为通用机制：不含具体评估轮次、项目、路径或数据。

## 零埋点诊断

仅在源端抽取已经完成、范围与检索依据可复核且清单确实为零时使用。保留真实零字节 `trk.jsonl`。在新诊断配置的 `functional.migrationEval.measurement` 中声明以下字段，说明文字应替换为实际检索边界。

```json
{
  "mode": "diagnostic",
  "expectedTrk": 0,
  "emptyTrackingReason": "已核对范围内的业务入口、事件封装和依赖调用，未识别业务埋点。检索范围见本轮源端清单。"
}
```

`functional.migrationEval.trk` 仍指向该文件，FP、TC 仍须完整。缺文件、空白行、注释、非空清单、未说明原因、非零预期或严格模式都不能使用此分支。记录检索依据供独立审计，程序只验证声明、文件和绑定，不证明检索穷尽。不能用偏好写入、调试日志、网络请求数或界面操作代替埋点。

`eval_intent_router.py --phase plan` 发现现有 TRK 文件为零字节且未配置诊断时会预警。此时先核实抽取是否完成，计划可执行不代表功能报告能通过。

如使用锁或台账，分别给 `measurement_lock.py build` 和 `metric_ledger.py build` 传入相同的 `--empty-tracking-reason` 与 `--trk`。先确定配置与文件，再在新目录冻结。不要将未判定的源端清单锁用作目标判定文件的内容锁。保留源端锁和 ID 对账，配置、文件或说明变化后旧锁不能用于新输入。严格模式仍会阻断，不能自动切换到诊断。

报告保留分母 0、原因与空文件摘要，严格值和宽松值为 null，HTML 显示 N/A。其他维度沿用各自的证据与分母。诊断报告的生成成功不表示功能或迁移验收通过。

## 1. 为什么需要测量契约

语义级评估的输入（FP/TC/TRK）与判定（五态/三维度/gating）都含人工裁量，单靠「再跑一遍」
无法区分三类变化：

| 变化 | 例子 | 是否可比 | 处理 |
| --- | --- | --- | --- |
| 分母构成变化 | 新增/消失功能点、拆分/合并条目 | 不可直接比 | 共同核心映射（见 [rejudge-and-crosswalk.md](rejudge-and-crosswalk.md)） |
| 判定变化 | 同一功能点 full → part | 可量化 | 轮内/跨轮复判 + κ/CI |
| 口径/公式变化 | 分母定义、状态枚举、gating 规则改了 | 不可比 | 公式版本 + 分母锁，禁止静默改 |

测量契约把这三类变化分别落到：**分母锁**、**判定协议**、**公式版本**。任何一项变化都必须
显式留痕（追加台账），不能靠重跑覆盖。

## 2. 五把锁

| 锁 | 锁住什么 | 失败语义 |
| --- | --- | --- |
| **分母锁** | 每类输入的 ID 集、计数、状态摘要 | 分母漂移 = fail-closed；不得静默缩分母或换 ID 域 |
| **公式锁** | 指标公式、状态枚举、gating、权重、单位 | 公式版本不一致 = 不可比；必须升版本并重跑 |
| **身份锁** | `featureKey` 内容寻址身份、`feature-contract` 摘要、ID→key 映射 | 同 ID 换内容 / 身份集合漂移 = fail-closed；ID 不再单独代表功能 |
| **证据锁** | 证据快照（锚行文本 + sha256）与源/目标根 | 证据漂移 = 引文不可回查；先修证据再发布 |
| **运行锁** | 输入/配置/脚本/种子/输出摘要（run manifest） | 运行条件不同 = 不是同一测量；需披露或重跑 |

五把锁不是「更多报告字段」，而是 P3 的入口条件：锁不过，指标仍可算，但只能作为**诊断值**，
不得冒充验收口径。身份锁详见 [feature-identity.md](feature-identity.md)。

### 2.1 严格默认与显式豁免

`functional_migration_eval.py` 的默认档是**最严格验收**，不是「先出分再补锁」：

| 配置 | 缺省 | 缺省行为 |
| --- | --- | --- |
| `measurement.mode` | `acceptance` | 缺锁/复判/身份/枚举/多轮/图谱/门禁任一项 → 非零退出 |
| `requireLock` / `requireRejudge` / `requireIdentity` / `requireEnumeration` | `true` | 缺对应产物即 fail-closed |
| `requireMultiRun` | `true` | 缺 ≥`minRounds` 轮采样或逐条置信度即 fail-closed |
| `requireCodeGraph` | `true` | 图谱与源码树不一致即 fail-closed |
| `acceptance.mode` | `block` | 可靠性/鲁棒性不达标即失败 |
| `mode = "diagnostic"` | 显式 | 唯一豁免：披露后继续，`quality=diagnostic`，不得冒充验收 |

**每次执行都机械跑 `eval_extraction_gate check`（C1-C17）**，产物 `functional/extraction-gate.json`；
严格模式失败即停，diagnostic 只披露。这样「同输入 → 同口径 → 同数字」不依赖执行者记忆。

### 2.2 多轮采样契约（跨轮 + 轮内，两层互补）

- **跨轮**：同一（源, 目标, HEAD/工作区指纹）三元组独立采样 **≥3 轮**（P1+P2 全流程各一轮；
  分子与分母同此要求），轮间禁止交换判断。`multi_run_align.py` 对齐去重后
  `final = 在场 ≥3 轮 且置信度 ≥0.85`；`<3` 轮必须 `--allow-diagnostic` 才可只出诊断。
- **轮内**：同一轮内对冻结分母做 **K≥3 次盲复判**（`intra_round_rejudge.py`），
  `minRuns` 必须 ≥3。默认保留策略 `vote-then-confidence`：过半命中直接保留；未过半
  按逐条全局置信度（`confidenceThreshold` 默认 0.85）保留/舍弃；缺全局判断进 unresolved
  （不缩分母，gate BLOCK）；舍弃进 dropped（逐条留痕，`dropRate ≤ maxDropRate`）。
  详见 [reliability-acceptance.md](reliability-acceptance.md)。
- **采样单元**：FP（触发条件×可观察结果）/ TC（覆盖的对齐后 FP 集+type）/ TRK（SPM/eventId 点位），
  不是「对每个百分比各抽一次」。
- **6 对指标 CI**：覆盖率 strict/loose/exPlatform、行为等价、埋点 strict/loose
  各出 point+95% CI（`confidence.metricCI`，固定种子可复现）；缺任一对即判指标不可验证。

## 3. 契约对象（`measurement.lock.json`）

```jsonc
{
  "contractVersion": "mc-1",
  "formulaVersion": "mv-1",
  "baselineLabel": "string|null",
  "inputs": {
    "fp": {
      "path": "path",
      "count": 0,
      "idsSha256": "sha256(sorted ids)",
      "statusSha256": "sha256(sorted [{id,value,votes}])",
      "fileSha256": "sha256(raw file)",
      "statusDistribution": {"full": 0, "part": 0, "…": 0},
      "enum": ["full", "part", "…"],
      "identity": {
        "withFeatureKey": 0,
        "featureKeyCoverage": 0.0,
        "featureKeySetSha256": "sha256(sorted featureKey)",
        "idToFeatureKeySha256": "sha256({id: featureKey})",
        "duplicateFeatureKeys": []
      }
    },
    "tc": { "…": "…" },
    "trk": { "…": "…" }
  },
  "denominator": {
    "fp": {"count": 0, "idsSha256": "…"},
    "tc": {"count": 0, "idsSha256": "…"},
    "trk": {"count": 0, "idsSha256": "…"}
  },
  "enums": {"fp.status": ["…"], "tc.result": ["…", null], "trk.status": ["…"]},
  "gating": "explicit-first（TC.result 显式优先；null → 关联 FP 状态 gating）",
  "weights": {"fp": {"strict": {"full": 1.0}, "loose": {"full": 1.0, "part": 0.5}}},
  "identity": {
    "version": "fk-1",
    "kinds": {"fp": {"count": 0, "featureKeyCoverage": 0.0}, "…": {}},
    "contract": {"path": "feature-contract.jsonl", "sha256": "…",
                 "kinds": {"fp": {"count": 0, "featureKeySetSha256": "…"}}} | null
  },
  "construct": {
    "gating": "…", "partWeight": 0.5,
    "weights": {"fp": {"…": "…"}}, "enums": {"…": ["…"]},
    "gatingPolicySha256": "sha256({gating,weights,enums})",
    "autoDerivedShare": 0.0
  },
  "judge": {
    "passes": 3, "minRuns": 3, "minAgreement": 0.8, "minKappa": 0.6,
    "auditRate": 0.1, "maxAuditError": 0.1, "maxPasses": 5,
    "stopping": "K 次后若 κ 低于门槛则追加 1 轮（最多 maxPasses）",
    "blind": true, "seed": 42,
    "retentionPolicy": "vote-then-confidence",
    "confidenceThreshold": 0.85, "maxDropRate": 0.10,
    "boundaryDefinition": "any-pass",
    "boundaryEmptyPolicy": "not-applicable",
    "boundaryMinItems": 20, "boundaryPrevalenceCap": 0.85,
    "requirePrevalenceRobust": false, "prevalenceRobustMetric": "ac1",
    "prevalenceRobustMin": 0.60, "requireKappaCI": false, "kappaCILower": 0.50,
    "overallKappaCILower": 0.60
    // 严格验收用 config/acceptance-strict.json：requireKappaCI=true、kappaCILower=0.50、
    // overallKappaCILower=0.60、boundaryEmptyPolicy=not-applicable；judge 与 acceptance 必须一致
  },
  "evidenceSnapshot": {"path": "path", "sha256": "…"} | null,
  "config": {"path": "path", "sha256": "…"} | null,
  "moduleMap": {"path": "path", "sha256": "…"} | null,
  "rejudge": {"path": "path", "sha256": "…", "baseline": {}, "final": {},
              "unresolved": {}, "dropped": {}, "retentionPolicy": {},
              "retention": {}, "independence": {}, "effectiveK": 2} | null,
  "lockDigest": "sha256(canonical(lock without lockDigest))"
}
```

纪律：

- `lockDigest` 是对锁本体的自校验；锁被改写但未重新 freeze，`verify` 必须报 `LOCK_DIGEST`。
- `denominator` 是 P3 实际消费的**分析分母**（通常是轮内复判的 final 列表）；未收敛条目不进
  final，但必须在 `rejudge.unresolved` 中计数；被舍弃条目单列 `rejudge.dropped`，并满足
  `final + unresolved + dropped = baseline`。`dropped` 非空时 `build` 另外校验
  `dropRate ≤ judge.maxDropRate`。
- 锁内不写入墙钟时间；时间只进追加台账。这样同输入重建锁得到同一 `lockDigest`。
- `inputs.*.path` 只用于追溯来源，不参与摘要比较（允许移动到等价位置，内容不变即可）。
- `identity.contract` 只在 `build --feature-contract` 时写入；锁内保存契约文件 sha256 与按类
  `featureKeySetSha256`，`verify --feature-contract` 复算比对。
- `construct` 是指标构造指纹：`gatingPolicySha256` 锁定「同一套 gating/权重/枚举」，
  `autoDerivedShare` 披露行为等价中有多少来自 FP 推导而非显式断言。二者进入可比性门禁。
- `moduleMap` 锁定模块映射文件 sha256（`build --module-map`）；跨轮模块映射不一致时
  common-core 的模块聚合口径不同，`compare_gate.py` 将 HIGH 覆盖降级为并列披露。
- `rejudge.independence` / `rejudge.effectiveK` 记录 K 次复判是否真独立：同模型/同提示/
  同上下文不算独立证据，`effectiveK=1` 时 0.95 置信档降为 0.85。
- `rejudge.retention` 记录每个类型的保留裁决（`vote-majority` / `confidence` /
  `dropped`）与 `dropRate`；`retentionPolicy != legacy` 时 `build` 要求 retention
  verdict = PASS，否则不允许进入 P3。

## 4. 公式版本（formula version）

版本号 `mv-<n>`（需要细分时用 `mv-<major>.<minor>`）：

| 变更 | 版本动作 | 兼容性 |
| --- | --- | --- |
| 分母定义、状态枚举、gating、权重、单位、指标公式 | **major** 升级 | 不兼容；不同主版本结果不可直接比较 |
| 新增报告字段、披露项、诊断信息 | minor 升级 | 指标数字不变 |
| 只改文案/样式 | 不改版本 | 指标数字不变 |

规则：

1. 同一 `formulaVersion` 下，公式条文不得改变；改公式必须升版本。
2. 旧锁保留，不覆盖；新锁在台账追加 `formula-version-bump` 事件。
3. P3 报告与 `migration-eval.json` 必须携带 `formulaVersion`；跨轮对比先比版本。
4. 公式版本只覆盖 P3 计算（分母/分子/枚举/gating/权重），**不覆盖 P1/P2 的语义判定质量**；
   判定质量由复判协议与置信度单独披露。

当前公式条文以 [migration-parity.md §2](migration-parity.md) 与
[semantic-caliber.md](semantic-caliber.md) 为准；执行器常量在 `scripts/measurement_lock.py`
（`FORMULA_VERSION`）与 `scripts/functional_migration_eval.py` 同步。

## 5. 功能身份（featureKey · feature-contract · 枚举收敛）

分母锁锁的是 ID 集合，但 `FP-{module}-{seq}` 这类 ID 是**位置标签**：跨轮复用同一 ID 时，
指向的可能是另一条功能。只锁 ID 会发现不了「同 ID 换了内容」，也无法区分「真的没迁移」与
「换了编号的同一功能」。因此身份从 ID 对齐改为**内容寻址**：

```text
featureKey = sha256(featureKeyVersion | kind | module | symbolId | anchorPaths |
                    triggerType | observableType | normalizedAcceptance)
```

- 行号不进入身份（只保留文件路径）；行号漂移不改变功能身份。
- `triggerType` / `observableType` 用受控词表；缺省时从既有字段或标题/说明推断。
- ID 不参与计算：同内容换 ID 仍同键，同 ID 换内容必换键。
- `softKey` 去掉 module，仅用于枚举收敛里的拆分/合并与模块归属分歧探测。

### 5.1 冻结身份契约

```bash
# 生成冻结身份（每行一条 featureKey，按 id 排序，确定性输出）
python3 scripts/feature_identity.py build --kind fp --input fp.jsonl --out feature-contract.jsonl
# 校验当前输入与契约一致（同 ID 换内容 = ID_REASSIGNED）
python3 scripts/feature_identity.py verify --contract feature-contract.jsonl --fp fp.jsonl
# 跨轮身份差异（ID 只作人类标签）
python3 scripts/feature_identity.py diff --a old.jsonl --b new.jsonl --out identity-diff.json
```

锁通过 `build --feature-contract` / `verify --feature-contract` 记录并复验契约摘要；
`eval_extraction_gate.py check --feature-contract` 对应 C12。

### 5.2 枚举收敛门

轮内复判只回答「冻结后的每一条判成什么」，不证明**分母本身**稳定。K 份独立枚举若得到不同
条目集，复判再细也只是在复判不同分母。`enumeration_gate.py` 在进入 P2 前机械裁决：

| 指标 | 含义 | 默认门槛 |
| --- | --- | --- |
| `featureKeyJaccard` | K 份身份集合两两 Jaccard 均值 | ≥ 0.85 |
| `moduleCountCV` | 各模块条目数的跨枚举变异系数 | ≤ 0.15 |
| `unmatchedMass` | 只在单份枚举出现的条目占并集比例 | ≤ 0.10 |
| `mergeSplitRate` | 同一 softKey 在某份枚举中出现多条的比例 | ≤ 0.05 |
| `moduleDisagreement` | 同一 softKey 跨枚举落在不同模块的比例 | ≤ 0.05 |

裁决 `PASS` / `WARN` / `BLOCK`。**默认只告警**；`--strict` 时 BLOCK 非零退出，供 release 使用。
阈值是预注册默认值：前 2–3 轮先只告警，校准后再转硬门禁。BLOCK 时的正确动作是裁决差异、
追加独立枚举或补采，而不是把并集/估计值当分母。

```bash
python3 scripts/enumeration_gate.py --contracts p1.jsonl p2.jsonl p3.jsonl \
    --labels p1,p2,p3 --out enumeration-gate.json [--strict]
```

P3 通过配置接入这份裁决：`measurement.enumeration` 指向 gate 产物，
`measurement.requireEnumeration=true` 表示 release/acceptance 模式缺产物即 fail-closed。
`verdict != PASS`（WARN 或 BLOCK）时 `measurement.quality` 降为 `diagnostic`，
报告加「枚举收敛 WARN/BLOCK」徽章并写明质量原因；即使分母已按交集冻结，也不得据此
输出验收结论。诊断模式仍出数，但每项指标都带诊断水印。

### 5.3 诊断口径 vs 验收口径

`functional_migration_eval.py` 的 `measurement.mode` 默认 `acceptance`（最严格档）：

- `acceptance` / `release`：锁/复判/身份/枚举/多轮/图谱/门禁任一前置缺失即 fail-closed，不出报告。
- `diagnostic`（须**显式**声明）：前置未齐时仍出数，但 `measurement.quality=diagnostic`，报告加
  「诊断值 · 未满足验收前置」徽章并列出原因；不得冒充验收通过。

另：`acceptance.mode` 默认 `block`（可靠性/鲁棒性阈值即硬门禁）；`requireLock`/`requireRejudge`/
`requireIdentity`/`requireEnumeration`/`requireMultiRun`/`requireCodeGraph` 默认均为 `true`。

## 6. 分母锁与追加台账

### 6.1 分母漂移 vs 内容漂移

`verify` 把漂移分成两类：

- **DENOMINATOR_DRIFT**：`count` / `idsSha256` 变化——分母构成变了，指标不可直接比，
  fail-closed。
- **CONTENT_DRIFT**：`fileSha256` / `statusSha256` 变化但 ID 集不变——判定被修改或证据变更；
  默认也 fail-closed（锁是完整契约），仅在显式 `allowContentDrift` 时降级为披露。

### 6.2 追加型台账（append-only ledger）

台账是 JSONL，每行：

```jsonc
{"seq": 1, "at": "ISO-8601", "event": "denominator-frozen", "actor": "…",
 "payload": {"lockDigest": "…"}, "prev": "GENESIS", "hash": "sha256(row without hash)"}
```

- `seq` 单调、`prev` = 上一行 `hash`，形成哈希链；改既有行会使后续链全部失效。
- 修正只能追加新事件（如 `drift-accepted`、`arbitration`、`rerun`），不能编辑旧行。
- 建议事件：`protocol-registered` / `denominator-frozen` / `lock-verified` / `drift-detected` /
  `drift-accepted` / `arbitration` / `formula-version-bump` / `rerun`。

### 6.3 预注册协议（protocol init / verify）

协议是「先注册、后执行」的机器记录：K、`minRuns`、`minAgreement`、`minKappa`、`auditRate`、
`maxAuditError`、`maxPasses`、`stopping`、`blind`、`seed`。

```bash
# 生成协议（不含墙钟时间，protocolDigest 可复算）并登记到台账
python3 scripts/measurement_lock.py protocol init \
    --protocol protocol.json --ledger measurement-ledger.jsonl --actor evaluator \
    --passes 3 --min-runs 3 --min-agreement 0.8 --min-kappa 0.6 --seed 42

# 执行前校验：协议未被改写，且台账存在匹配登记
python3 scripts/measurement_lock.py protocol verify \
    --protocol protocol.json --ledger measurement-ledger.jsonl
```

纪律：

- 协议必须**先注册、后看结果**；`verify` 找不到匹配的 `protocol-registered` 事件即非零退出。
- `build --protocol protocol.json` 以协议中的 `judge` / `formulaVersion` 为准，避免「协议一套、
  命令另一套」。
- 协议只记录「打算怎么测」，不记录结果；结果与仲裁另走台账事件。

## 7. 证据锁

证据锁复用 `scripts/eval_extraction_gate.py snapshot` 的产物：

```bash
python3 scripts/eval_extraction_gate.py snapshot --fp fp.jsonl --trk trk.jsonl \
    --source-root <源工程根> --out evidence-snapshot.json
python3 scripts/eval_extraction_gate.py verify --snapshot evidence-snapshot.json \
    --source-root <源工程根> --out verify-report.json   # 漂移非零退出
```

把 snapshot 的 sha256 写入 `measurement.lock.json.evidenceSnapshot`。P3/门禁验证时重算；
证据漂移（`FILE_MISSING` / `LINE_OUT_OF_RANGE` / `TEXT_DRIFT`）说明引文已不可回查，
不得以「语义上仍然对」为由跳过。

## 8. 完整性审计（独立抽取 + 捕获-再捕获）

分母锁只能锁住「已知清单」，不能证明清单**完整**。完整性审计用 K 份独立抽取清单估计
未观测条目：

- **观测并集** `observed = |∪ lists|`；
- **样本覆盖** `1 - f1/observed`（f1 = 只被一份清单采到的条目数，Good-Turing）；
- **捕获-再捕获**：每对清单 `(n1, n2, overlap)` 用 Chapman 估计
  `N̂ = (n1+1)(n2+1)/(overlap+1) - 1`，取均值；
- **未观测估计** `estimatedMissing = max(observed, mean N̂) - observed`；
- **coverage** `observed / estimatedTotal`。

纪律：

- 估计值**只用于风险披露**，不写入冻结分母；不能把 `estimatedTotal` 当分母「补齐」。
- `coverage` 低于门槛（默认 0.9）时，正确动作是扩充独立抽取/补采，而不是发布一个更高的数字。
- 审计清单必须相互独立（不同执行者/不同时间/不同提示词），否则捕获-再捕获假设不成立。
- 该审计与轮内复判不同：复判回答「同一条目判成什么」，审计回答「还有没有条目没被枚举」。

## 9. 运行清单（run manifest）

P3 每次运行产出 `<outputRoot>/functional/run-manifest.json`：

```jsonc
{
  "contractVersion": "mc-1",
  "formulaVersion": "mv-1",
  "runId": "…",
  "inputs": {"fp": {"count": 0, "sha256": "…", "idsSha256": "…"}, "…": {}},
  "config": {"path": "…", "sha256": "…"} | null,
  "tool": {"script": "functional_migration_eval.py", "sha256": "…"},
  "seeds": {"metricBoot": 2000, "metricSeed": 42},
  "judge": {"passes": 3, "minAgreement": 0.8, "…": "…"} | null,
  "judgeMeta": {"…": "…"} | null,
  "identity": {"version": "fk-1", "ok": true, "contractSha256": "…"} | null,
  "construct": {"gatingPolicySha256": "…", "autoDerivedShare": 0.0},
  "metricLedger": {"digest": "…", "kinds": {}, "metrics": {}},
  "codeGraph": {
    "ok": true,
    "source": {"available": true, "graphSchemaVersion": "hg-1",
               "contractDigest": "…", "analyzerProfileSha256": "…",
               "snapshotDigest": "…", "treeHash": "…", "consistent": true},
    "target": {"…": "…"}
  },
  "outputs": {"migration-eval.json": "sha256"},
  "manifestDigest": "sha256(canonical(manifest without manifestDigest))"
}
```

- 同输入 + 同公式 + 同种子 → 同 `manifestDigest`；出现差异必须能归因到输入/配置/脚本/种子。
- manifest 不写墙钟时间；时间由台账承担。输出文件路径一律用相对路径，绝对输出目录不得进入摘要。
- manifest 携带 `identity` / `construct` 摘要，跨评估比较时 `compare_gate.py` 可直接判身份版本与
  构造是否同源。
- `metricLedger` 固化「计算同一指标时采样到的统计列表」，证明百分比背后的分子分母是同一批
  条目（见 [metric-ledger.md](metric-ledger.md)）。
- `codeGraph` 固化「同一棵码树用同一套分析逻辑」：分析器画像、图谱快照、源码树与一致性
  （见 [code-graph-contract.md](code-graph-contract.md)）。`outputs` 同时登记
  `functional/code-graph-{source,target}.json`。
- 报告/JSON 可引用 `manifestDigest`，但不要把它写回会改变自身摘要的字段（避免循环）。

## 10. 执行器与 CLI

```bash
# 1) P0 预注册：先定 K/门槛/停止规则/种子，再登记台账
python3 scripts/measurement_lock.py protocol init \
    --protocol protocol.json --ledger measurement-ledger.jsonl --actor evaluator \
    --passes 3 --min-runs 3 --min-agreement 0.8 --min-kappa 0.6 --seed 42

# 2) 身份契约 + 枚举收敛（K 份独立枚举；fp/tc/trk 分别 build 后合并）
python3 scripts/feature_identity.py build --kind fp --input fp.jsonl \
    --out feature-contract.jsonl
python3 scripts/enumeration_gate.py --contracts p1.jsonl p2.jsonl p3.jsonl \
    --labels p1,p2,p3 --out enumeration-gate.json

# 3) 冻结：协议 + 分母 + 身份 + 证据 + 配置
python3 scripts/measurement_lock.py build --protocol protocol.json \
    --fp fp.jsonl --tc tc.jsonl --trk trk.jsonl \
    --feature-contract feature-contract.jsonl \
    --config eval-config.json --evidence-snapshot evidence-snapshot.json \
    --out measurement.lock.json

# 4) P3 前复验（协议 + 锁）
python3 scripts/measurement_lock.py protocol verify \
    --protocol protocol.json --ledger measurement-ledger.jsonl
python3 scripts/measurement_lock.py verify --lock measurement.lock.json \
    --fp fp.jsonl --tc tc.jsonl --trk trk.jsonl \
    --feature-contract feature-contract.jsonl --out measurement-verify.json

# 5) 完整性审计（独立抽取清单）
python3 scripts/measurement_lock.py audit --lists extract-a.jsonl extract-b.jsonl extract-c.jsonl \
    --labels A,B,C --out completeness-audit.json

# 6) 跨评估比较前：可比性门禁
python3 scripts/compare_gate.py --a runA/ --b runB/ --out compare-gate.json

# 7) 代码图谱契约 + 指标台账（独立重复时证明同逻辑、同列表）
python3 scripts/code_graph_contract.py build --root PROJ \
    --module-map module-map.json --out functional/code-graph-source.json
python3 scripts/metric_ledger.py verify --round runA \
    --report runA/functional/migration-eval.json
```

P3（`functional_migration_eval.py`）与门禁（`eval_extraction_gate.py check --lock …`）会自动
复验锁；`eval-config` 的 `functional.migrationEval.measurement` 块见
[eval-config.schema.md](../config/eval-config.schema.md)。

## 11. 失败模式与纪律

| 失败模式 | 错误做法 | 正确做法 |
| --- | --- | --- |
| 分母漂移 | 重跑后直接对比新数字 | 报 `DENOMINATOR_DRIFT`，先解释构成变化或重建基线 |
| 同 ID 换内容 | 沿用 ID 当同一功能 | 报 `ID_REASSIGNED`；跨轮对齐只用 `featureKey`，不用 ID |
| 枚举未收敛 | 把并集/估计值当分母 | 报 `BLOCK`，先裁决差异或追加独立枚举，再谈指标 |
| 构造不同源 | 把「FP 推导的等价」与「显式断言通过」混为一谈 | 比较 `gatingPolicySha256` 与 `autoDerivedShare`，不同源即不可比 |
| 公式漂移 | 改代码但沿用旧版本号 | 升 `formulaVersion`，标注版本间不可比 |
| 证据漂移 | 引文行号失效仍发布 | 重新 snapshot/verify，修证据后再发布 |
| 锁被改写 | 手改 lock JSON 掩盖变化 | 追加台账事件，重新 freeze |
| 完整性不足 | 用估计值补齐分母 | 扩充独立抽取；估计值只作披露 |
| 单次运行冒充稳定 | 只给点估计 | 轮内复判 + κ/CI；单轮报告显式标注 |

报告纪律：每个指标旁紧邻分母口径与公式版本；锁/复判/审计未通过时，指标只能标注为
**诊断值**，不得写成验收通过。

## 12. 跨评估可比性门禁（compare_gate.py）

两次独立评估都「可复现」，不代表「可直接比较」。`compare_gate.py` 只做机械裁决，不重算指标：

| 裁决 | 条件 | 允许的动作 |
| --- | --- | --- |
| `COMPARABLE_DIRECT` | 同公式/同契约/同分母、锁未漂移、身份版本与 `gatingPolicySha256` 一致 | 可直接比较 |
| `COMPARABLE_COMMON_CORE` | 分母不同，共同核心映射 HIGH 且自检通过，构造同源 | 主口径 as-measured + 次口径 common-core 并列 |
| `COMPARABLE_WITH_DISCLOSURE` | 分母未锁定、映射覆盖 MEDIUM，或 `autoDerivedShare` 差在 0.10–0.25 | 只能并列披露，不得声称同分母/同构造 |
| `NOT_COMPARABLE` | 公式/契约/身份版本不一致、`gatingPolicySha256` 不同、`autoDerivedShare` 差 >0.25、锁漂移、覆盖 LOW、缺映射或映射自检失败 | 不得比较；先对齐或重跑 |

```bash
python3 scripts/compare_gate.py --a runA/ --b runB/ --out compare-gate.json
python3 scripts/compare_gate.py --a a.lock.json --b b.lock.json \
    --crosswalk crosswalk.json --out compare-gate.json
```

不可比默认非零退出；`--allow-incomparable` 仅用于「必须出并列披露报告，但明确标注不可比」的
场景。门禁检查 `formulaVersion`、`contractVersion`、分母摘要、锁状态、`identity.version`、
`construct.gatingPolicySha256` / `autoDerivedShare`、映射覆盖率与自检，输出带确定性
`selfCheck.digest`。
