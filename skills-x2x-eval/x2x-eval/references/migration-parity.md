# x2x-eval · 三阶段对齐范式（migration-alignment）

> 语义级功能还原度的输入契约、判定流程与计量规则。
> 执行器：`scripts/functional_migration_eval.py`（校验 → 指标 → JSON + dashboard 报告）。
> 与 §4 的关系：§4 定义四项指标；本范式给出其**作业流程与逐点判定模型**（功能点
> 五态、用例 gating、埋点三维度），是 `functional_coverage.py` 简单清单口径的演进。

## 1. 三阶段流程

```
P1 存量项目理解 ──▶ P2 目标项目现状 ──▶ P3 迁移进度对齐后评估
（冻结分母基线）      （逐点语义核验）      （指标计算 + 报告 + 缺口清单）
```

| 阶段 | 输入 | 产出 | 不可妥协项 |
|---|---|---|---|
| **P1 存量项目理解** | 源工程（原引擎）源码 + 既有交互文档/checklist | 三份冻结清单：功能点 FP（含行为规格 + 源码:行号）、测试用例 TC（前置/步骤/可观测预期 + 关联 FP）、埋点 TRK（eventId/SPM/参数 + 触发位置/时机） | 分母穷举经评审后**冻结**；增补走人工输入并标注来源（存量抽取 / 人工输入）；分母口径不得在 P3 阶段临时缩小。抽取规则/溯源证据/周延断言/去重签名/SKIP 纪律见 [抽取溯源与指标口径规范](extraction-caliber.md)，机械门禁 `scripts/eval_extraction_gate.py check` |
| **P2 目标项目现状** | 目标工程源码 + 组件/功能映射（可辅以 code graph ） | 每个 FP 附**目标端 file:line 证据**与迁移状态；每类 TRK 附目标端对应调用点 | 「已实现且可达」三条件：代码存在（检索/行号核实）+ 入口可达（非死代码）+ 可触发（行为规格链路闭环）；代码级存在只是必要条件。生成-评审分离与可判定性边界见 extraction-caliber.md §2 |
| **P3 对齐评估** | P1+P2 对齐产物（fp/tc/trk 三份 JSONL）+ 测量契约 | `functional/migration-eval.json` + `functional/run-manifest.json` + `report-functional.html`（dashboard 格式） | fail-closed 校验（未知枚举/重复 ID/TC 悬空引用 FP → 非零退出）；分母/公式/身份/证据/运行五把锁（[measurement-contract.md](measurement-contract.md)）；缺证据条目披露不漂白；未解决问题随分披露。结论发布前配溯源快照复跑验证（extraction-caliber.md §3.3） |

**阶段纪律**：P1/P2 为「分析型」工作（人 + agent 源码审读），P3 为「确定性计算」
（脚本唯一职责）——**判定语义不进脚本**，脚本只消费结构化判定并保证可复算；
任何人更换 P3 重跑必须得到同一组数字。

**多轮共识统计（制度化）**：两层机制，回答不同问题，不可互相替代：

1. **轮内复判（intra-round rejudge）**：同一轮内对**冻结分母**做 K≥3 次盲判定 →
   `intra_round_rejudge.py` 共识/置信/Fleiss κ/随机审计 → final + unresolved。
   分母由 `measurement.lock.json` 锁定，复判不重枚举分母；用于回答「同一条目判成什么、
   轮内是否自洽」。协议（K/门槛/停止规则/种子）必须先预注册再执行。
2. **跨轮复判（cross-run）**：P1+P2 全流程**独立采样 ≥3 轮**（同基线、轮间禁读互判）→
   `symbol_census` 符号域 → `multi_run_align.py` 对齐去重（final = 在场 ≥3 轮且置信度 ≥0.85）；
   用于回答「整轮重新分析时，分母构成与判定是否稳定」。

推荐顺序：跨轮独立采样得到候选分母 → 冻结（measurement lock）→ 每轮内部 K 次复判 →
final 进 P3。两层都做时，报告分别披露轮内 κ 与跨轮 κ；只做一层时，必须显式说明另一层未覆盖。
两层产生的 unresolved 均**不静默删除、不缩分母**，进报告 §4 仲裁桶。
共识轮产出逐条置信度与 **6 对分子/分母 95% CI**（`confidence.metricCI`：覆盖率
strict/loose/exPlatform、行为等价、埋点 strict/loose；固定种子可复现）。
单轮未复判产物只能作诊断报告，必须显式标注「单轮点估计，无 CI」；跨轮对比口径见 §5 报告纪律，
分母构成变化另见 [common-core crosswalk](rejudge-and-crosswalk.md#4-共同核心映射common-core-crosswalk)。

## 1.1 测量契约（P3 前置）

P3 不是「读三份 JSONL 算数」，而是「在锁定的分母/公式/身份/证据/运行条件下算数」。完整规范见
[measurement-contract.md](measurement-contract.md)，核心五把锁：

| 锁 | 产物 | 作用 |
| --- | --- | --- |
| 分母锁 | `measurement.lock.json.denominator` | ID 集/计数冻结；分母漂移 fail-closed |
| 公式锁 | `formulaVersion`（当前 `mv-1`） | 分母/枚举/gating/权重变更必须升版本 |
| 身份锁 | `identity` + `feature-contract.jsonl` | `featureKey` 内容身份；同 ID 换内容/身份集合漂移 fail-closed |
| 证据锁 | `evidenceSnapshot.sha256` | 引文逐字可回查；证据漂移先修再发布 |
| 运行锁 | `functional/run-manifest.json` | 输入/配置/脚本/种子/输出摘要可复现 |

```bash
# P0 预注册：先定 K/门槛/停止规则/种子并登记台账（先注册、后执行）
python3 scripts/measurement_lock.py protocol init \
    --protocol protocol.json --ledger measurement-ledger.jsonl --actor evaluator \
    --passes 3 --min-runs 3 --min-agreement 0.8 --min-kappa 0.6 --seed 42
python3 scripts/measurement_lock.py build --protocol protocol.json \
    --fp fp.jsonl --tc tc.jsonl --trk trk.jsonl \
    --config eval-config.json --evidence-snapshot evidence-snapshot.json \
    --out measurement.lock.json
python3 scripts/measurement_lock.py protocol verify \
    --protocol protocol.json --ledger measurement-ledger.jsonl
python3 scripts/measurement_lock.py verify --lock measurement.lock.json \
    --fp fp.jsonl --tc tc.jsonl --trk trk.jsonl
python3 scripts/measurement_lock.py audit --lists extract-a.jsonl extract-b.jsonl \
    extract-c.jsonl --out completeness-audit.json   # 捕获-再捕获完整性审计
```

完整性审计只披露「可能还有多少条目没被枚举」，估计值不写入分母；分母不完整时收敛手段是
扩充独立抽取/补采，不是用估计值补齐。

## 2. 三大指标（与 SKILL.md 功能还原度卡一致）

| 指标 | 公式 | 分母 | 分子 | 附加口径 |
|---|---|---|---|---|
| 1 功能覆盖率 | 完全迁移 FP ÷ FP 总数 | P1 功能点全量 | `status=full` 的 FP（已实现且可达） | 宽松 =（full + 0.5×part）÷ 总数；**排除平台口径** = 剔除 `none-platform/none-dissolved` 后重算（参考值，主口径不剔除） |
| 2 行为等价率 | 双端一致 TC ÷ 完成用例 | `pass+fail`（完成用例） | `result=pass` | blocked（平台/场景不可执行）与 pending（部分迁移无显式判定）**不计分母**、单独披露；全量口径 = pass ÷ TC 总数（参考值） |
| 3 埋点准确率 | 双一致 TRK ÷ TRK 总数 | 存量抽取 + 人工输入点位全量 | `status=ok`（调用+参数双一致） | 宽松 =（ok + 0.5×part）÷ 总数；作为行为等价的一类专项验收 |

**语义边界**：覆盖率看"迁没迁、能不能用"，等价率看"用起来一致吗"，埋点看
"上报口径一致吗"——三者分母不同，禁止互相混算。

### 2.1 口径包络（metricEnvelope）

单个数字不足以支撑结论，P3 同时发布包络（`functional/metric-envelope.json`）：

- **覆盖率四口径**：`strict`（full/总数）、`loose`（full+0.5×part）、`exPlatform`（剔除
  平台特例/场景消解）、`weighted`（part 按「已实现子能力/总子能力」加权；无子能力清单
  退回 0.5 并披露）。四口径同向才可称「稳健」，单轮不作方向稳健结论。
- **行为等价三层**：显式断言（`result` 人工给定）、gating 推断（`autoDerived`）、
  以及两者的**矛盾率**（FP 全迁移但显式用例失败 / FP 未迁移但显式用例通过）。
  `autoDerivedShare > 0.5` 时标题只能写「推断等价率」，不得写「行为验证通过率」。
- **埋点组级矩阵**：组级 `stableOk`/`stableMiss` 计数 + 三维度（调用/标识/参数）分解 +
  聚合率 Wilson 95% CI；n 小时以组级缺口簇为主，聚合率只作辅助。
- **决策/排序稳定性**：`P(覆盖率 ≥ 阈值)` 由 CI 与阈值位置近似（仅披露，不冒充实测），
  模块排序用 Kendall τ 衡量重抽稳定性。

### 2.2 可靠性/鲁棒性验收

`config.acceptance` 预注册阈值（见 [config/eval-config.schema.md](../config/eval-config.schema.md)），
P3 逐项裁决：身份覆盖/重复键、common-core 覆盖与弱映射质量、autoDerivedShare 标题规则、
四口径齐全、复判总体 κ/边界态 κ/unresolved/独立性/审计错误率、枚举收敛 verdict。
默认 `mode=block` 即硬门禁（仅显式 `mode=warn` 为诊断豁免），
阈值校准必须发生在预注册阶段而不是看到结果之后。
枚举 `verdict≠PASS` 时 `measurement.quality=diagnostic`，报告加「诊断值」水印，
不得输出验收结论。阈值本身不得在看到结果后回填到同一轮的判定中。

## 3. 逐点判定模型

### 3.1 功能点五态（FP.status）

| 状态 | 语义 | 判定依据 |
|---|---|---|
| `full` 完全迁移 | 三条件全满足（代码存在 + 入口可达 + 可触发） | 目标端证据（file:line）+ 行为规格链路闭环 |
| `part` 部分迁移 | 主链路在、子能力缺失或口径偏差 | 逐条列出缺失子能力（进缺口清单排期） |
| `none` 未迁移·功能缺口 | 目标端无对应行为 | 与 `none-platform`/`none-dissolved` 严格区分 |
| `none-platform` 未迁移·平台特例 | 源端平台专属行为，目标统一运行时无对应场景 | **保留分母**，报告单列；提供排除口径参考值 |
| `none-dissolved` 未迁移·场景消解 | 防御/兜底类行为，其触发前提在目标端已结构性消失 | 同上 |

> 平台特例/场景消解**不是漂白通道**：归类必须给源码依据（源端平台分支行号 +
> 目标端统一运行时证据），且主口径分母不剔除。

### 3.2 用例 gating（TC.result，可自动判定）

```
显式 result 优先（人工判定语义细节）
result=null → 按关联 FP 状态自动判定（autoDerived=true）：
  任一关联 FP ∈ {none-platform, none-dissolved} → blocked（平台/场景不可执行，不计分母）
  否则任一关联 FP = none                       → fail（功能未迁移，双端必不一致）
  否则全部关联 FP = full                        → pass
  否则（含 part 且无显式判定）                  → pending（留披露桶：部分迁移子集
                                                   无法自动裁决一致性，不冒充通过
                                                   也不冒充失败）
```

阈值联动即由此实现：功能点完成状态为行为等价率提供执行阈值——关联 FP ❌ 的
用例不可能进入"一致"分子。**断言五锚点**（用例可观测预期应落在）：UI 状态 /
跳转 scheme·URL / 事件 / 网络请求 / 埋点上报。

### 3.3 埋点三维度（TRK.status）

| 状态 | 判定（全部满足才 ok） |
|---|---|
| `ok` 一致 | ①调用发生（触发时机下目标端确实调用，次数一致）②标识一致（eventId / SPM A.B + 坑位规则）③参数一致（键集合 + 取值来源） |
| `part` 部分一致 | 调用链路存在，但 eventId 家族 / SPM / 参数集存在口径坍缩或偏差（逐字段登记差异） |
| `miss` 缺失 | 目标端无对应调用（或仅存在无参通用链路） |

跨引擎命名不可直接对齐的调用点（`reportXxx` vs `trackXxx`）需人工对齐表；
未对齐项保持 miss 不漂白。埋点是行为等价的**子集口径**——埋点用例的等价判定
以本清单点位状态为闸门。

## 4. 输入契约（JSONL，每行一对象）

```jsonc
// fp.jsonl —— P1 基线（分母）+ P2 状态与证据（分子判定）
{"id": "FP-<模块>-01", "module": "模块码", "title": "功能点",
 "status": "full|part|none|none-platform|none-dissolved",
 "sourceEvidence": "源端 file:line（P1）", "targetEvidence": "目标端 file:line（P2）",
 "note": "差异说明/缺失子能力清单",
 "confidence": null, "confidenceBasis": null,  // 有独立复判证据时填写
 "votes": {"full": 3}, "runs": 3}                                        // 展示用投票/在场轮数

// tc.jsonl —— P1 用例库；result 可留 null 走 gating 自动判定
{"id": "TC-<模块>-001", "module": "模块码", "title": "用例",
 "fps": ["FP-<模块>-01", "FP-<模块>-02"],      // 关联功能点（gating 依据，必填非空）
 "type": "正常|边界|异常|平台",
 "result": "pass|fail|blocked|null",            // null → 自动判定并标 autoDerived
 "note": "判定依据（不一致时登记差异明细）",
 "confidence": 0.85, "confidenceBasis": "…"}    // 可选

// trk.jsonl —— P1 抽取 + 人工补充；P2 双端核验
{"id": "TRK-001", "name": "点位名", "group": "分组",
 "status": "ok|part|miss",
 "source": "源端调用点证据", "target": "目标端调用点证据", "note": "差异字段",
 "confidence": 0.95, "confidenceBasis": "…"}    // 可选
```

fail-closed 校验（P3 执行器非零退出）：文件缺失 / 未知状态枚举 / 重复 id /
TC 悬空引用 FP / 空分母 / confidence 非 0-1 数值。`full/part` 缺 `targetEvidence`
不判死，逐条披露 `evidenceMissing`（不漂白、不缩分母）。

**划分口径**（粒度/计数单位/五态边界/多轮置信度规则的显式条文）见
[semantic-caliber.md](semantic-caliber.md)；**多轮对齐**（重复采样 **≥3 轮** →
census 符号域对齐去重 → 共识判定 + 逐条置信度 → 在场 ≥3 且 ≥阈值最终列表 + 仲裁桶）
由 `scripts/multi_run_align.py` 执行：

```bash
python3 scripts/multi_run_align.py --fp a.jsonl b.jsonl c.jsonl \
    --tc a.jsonl b.jsonl c.jsonl --trk a.jsonl b.jsonl c.jsonl \
    --labels v0,v1,v2 --out-dir <dir> [--min-confidence 0.85] \
    [--anchor-strip-prefix <工程目录前缀>] \
    [--symbols <symbol_census 产物 symbols.stable.jsonl>] \
    [--source-root <源工程根>]
# 产出 fp/tc/trk 的 all/final/unresolved JSONL + alignment-summary.json；
# final（≥0.85）直接作为 P3 输入，unresolved 保留供人工仲裁或追加采样轮。
# alignment-summary 含分状态翻转/保持率、仲裁优先域（keep 最低的边界态）、
# 符号域绑定统计（symbolDomain）与对齐层证据漂移清单（evidenceDrift）。
# --symbols：census 符号指纹为最高优先对齐键（既有语义产物免重判进入稳定 ID 域，
#   规范锚→包围符号绑定，同 HEAD 恒定；产物行携带 symbolId/symbolName）。
# --source-root：代表行偏好可验证证据；失效候选入漂移清单、全失效标 evidenceWarning。
# 产物证据串附带机械派生的（锚 path:line）（E 契约，原文保留）。
```

**轮内复判**（同一轮内 K≥3 次盲判定；协议先预注册；与跨轮复判互补）：

```bash
python3 scripts/intra_round_rejudge.py \
    --fp passes/p1/fp.jsonl passes/p2/fp.jsonl passes/p3/fp.jsonl \
    --tc passes/p1/tc.jsonl passes/p2/tc.jsonl passes/p3/tc.jsonl \
    --trk passes/p1/trk.jsonl passes/p2/trk.jsonl passes/p3/trk.jsonl \
    --labels p1,p2,p3 --lock measurement.lock.json --out-dir rejudge \
    --min-agreement 0.8 --min-kappa 0.6 --seed <预注册种子>
# 产出 report.json + <kind>.final.jsonl / <kind>.unresolved.jsonl + audit-sample.jsonl；
# final 直接作为 P3 输入，unresolved 进 §4 仲裁桶（不缩分母）。
# report.selfCheck.ok 未过 / κ 低于门槛 / 分母锁漂移 → quality=low，严格模式非零退出。
```

**共同核心映射**（跨轮分母构成不同时；与 as-measured 并列发布，不替代）：

```bash
python3 scripts/common_core_crosswalk.py --old old/fp.final.jsonl --new new/fp.final.jsonl \
    --kind fp --symbols symbols.stable.jsonl --weight-mode loose --out crosswalk.json
# 输出 as-measured / common-core 双口径、映射覆盖率、未映射质量、拆分权重（1/m、1/n）。
```

**P3 前验收门禁**（semantic-caliber §4.2；C5 失败=真实覆盖缺口的机器披露，不放宽）：

```bash
python3 scripts/eval_extraction_gate.py check --fp <final>/fp.final.jsonl \
    --tc <final>/tc.final.jsonl --trk <final>/trk.final.jsonl \
    [--expected-fp N --expected-tc N --expected-trk N] \
    [--lock measurement.lock.json --formula-version mv-1] --out gate-report.json
# C1-C9 结构/枚举/外键/周延/证据/冻结计数；C10-C11 测量锁与公式版本（选 --lock 时生效）；
# C16 代码图谱契约（选 --code-graph-* 时生效）；C17 指标台账（选 --metric-ledger 时生效）。
python3 scripts/eval_extraction_gate.py snapshot --fp <final>/fp.final.jsonl \
    --trk <final>/trk.final.jsonl --source-root <源工程根> --out evidence-snapshot.json
python3 scripts/eval_extraction_gate.py verify --snapshot evidence-snapshot.json \
    --source-root <源工程根> --out verify-report.json   # 引文逐字可回查，漂移非零退出
```

**跨轮校准（可选，deterministic-extraction L2/L3/R8 的 P3 集成）**——eval-config 的
`functional.migrationEval.calibration` 块声明对照轮（**单对 `{a,b}` 或多对
`pairs=[[a,b,label],…]` 链式呈现**），P3 自动计算并随指标发布每对的
κ / P_o / 指标 bootstrap CI / 枚举层新增·消失 / 判定层翻转：

```jsonc
"calibration": {"pairs": [["runA/fp.jsonl", "runB/fp.jsonl", "A×B"],
                          ["runB/fp.jsonl", "runC/fp.jsonl", "B×C"]], "boot": 2000, "status": "full"}
```

标题模糊对齐为下界（无稳定 ID 时如实标注）；κ/CI 落入 `functional/migration-eval.json`
的 `confidence.calibration` 并在报告 §1/§4 展示。

**6 对分子/分母 95% CI（L2 投票重抽，自动）**——输入行携带多轮 votes（multi_run_align 产物）
时，P3 自动以固定种子 bootstrap 产出 `confidence.metricCI`（覆盖率 strict/loose/exPlatform、
行为等价、埋点 strict/loose 各一点 CI；等价率=显式 result 固定 + autoDerived 用例按重抽 FP
状态 gating 重导）；`metricBoot`（默认 2000）可配；无 votes 输入不产出 CI（不编造）；
严格模式下 6 对 CI 缺任一即判指标不可验证并 fail-closed。

## 5. 输出契约

```
<outputRoot>/
├── functional/migration-eval.json    三大指标（严格/宽松/排除平台口径）+ 模块/分组
│                                      聚合 + 状态分布 + evidenceMissing + formulaVersion
│                                      + measurement（锁/轮内复判/共同核心/跨轮 multiRun/
│                                      sampling/代码图谱/extractionGate 摘要）
├── functional/metric-envelope.json   四口径包络 + 行为三层 + Wilson CI + 决策/排序稳定性
│                                      + 可靠性验收（默认 block 硬门禁）
├── functional/extraction-gate.json   每次执行机械跑 C1-C17 的门禁报告（严格模式失败即停）
├── functional/code-graph-{source,target}.json  代码图谱契约（源/目标，若可用）
├── functional/run-manifest.json      运行清单：输入/配置/脚本/种子/输出摘要 + manifestDigest
├── functional/metric-ledger.json     指标台账（分子/分母列表摘要 + ledgerDigest，随执行产出）
├── measurement.lock.json             （严格模式必需）分母/公式/证据/协议冻结
├── rejudge/                          （严格模式必需）轮内复判：report/final/unresolved/audit-sample/manifest
├── aligned/                          （严格模式必需）跨轮对齐：final/unresolved/alignment-summary
└── crosswalk.json                    （跨轮比较必需）共同核心映射：as-measured vs common-core
<art>/                                默认是 <outputRoot> 的父目录
└── report-functional.html            四区块 dashboard（模板主源 assets/functional_report_template.html，格式契约见 functional-report-spec.md）：
                                       §1 整体指导/执行状态（三阶段状态 + 判定方法 +
                                          诚实声明）· §2 评估数据（指标卡 + 模块/分组
                                          分布 + 指标联动）· §3 逐项清单（FP/TC/TRK
                                          可搜索筛选表，双端证据列）· §4 结论与未解决
                                          问题（缺口清单 + 口径与限制）
```

报告纪律（与 honest-delivery 一致）：每个分数紧邻分母口径；未迁移（平台特例/
场景消解）单列不并入功能缺口；blocked/pending 用例单独披露；autoDerived 用例
逐条标注；语义级判定**不冒充**双端运行时回放结论（回放验证另行执行时以其结论
为准并覆盖本报告对应条目）。

**跨轮披露纪律（指标稳定性/鲁棒性/可复现）**：
- 单轮报告必须标注「单轮点估计，无 CI」；≥3 轮共识报告必须发布逐条置信度与
  **6 对分子/分母 95% CI**（`confidence.metricCI`）。
- 等价率跨轮对比必须同时披露 autoDerived 比例与显式 fail 密度（判定风格协变量），
  否则不可比；覆盖率跨轮对比用宽松或排除死代码口径（宽松口径把 full/part 边界
  风格差经 part×0.5 减半，跨轮离散度显著低于严格口径）。
- 关键模块建议双盲判定（两个独立 agent）+ 分歧仲裁；最低成本为「跨模块锚点冲突
  主代理强制裁决 + 翻转类判定 100% 代码复核」（semantic-caliber §4.3）。
- 跨轮校准（κ/P_o/漂移分解）可经 `cross_run_diff.py` 与 P3 `calibration` 块发布。
- **分母构成变化必须走共同核心映射**（[rejudge-and-crosswalk.md §4](rejudge-and-crosswalk.md#4-共同核心映射common-core-crosswalk)）：
  as-measured 与 common-core 并列；同时披露映射覆盖率、未映射质量与拆分权重；
  coverage 低或未映射质量高时，common-core 只作参考，不得替代 as-measured。
- 公式版本不同（`formulaVersion` 不一致）时禁止横比；先升版本/重跑，再比较。
- 跨评估比较前先过**可比性门禁**：`compare_gate.py` 按公式/契约/分母/锁状态/映射覆盖率
  裁定 `COMPARABLE_DIRECT` / `COMPARABLE_COMMON_CORE` / `COMPARABLE_WITH_DISCLOSURE` /
  `NOT_COMPARABLE`；不可比默认非零退出。「两个数字都算出来了」不构成可比证据。

## 6. 与技能内其他通道的关系

| 通道 | 关系 |
|---|---|
| `measurement_lock.py` | P3 **测量契约**：预注册协议（`protocol init/verify`）、分母/公式/证据/配置冻结、哈希链台账、捕获-再捕获完整性审计、运行清单；见 measurement-contract.md |
| `intra_round_rejudge.py` | **轮内** K 次盲复判：共识/置信/Fleiss κ/随机审计/自检；final 进 P3，unresolved 进仲裁桶 |
| `common_core_crosswalk.py` | **跨轮共同核心**：featureKey 优先、ID/符号需内容证据、多对多映射、weakMappings、拆分权重、条目/component 覆盖率、未映射质量、双口径 |
| `compare_gate.py` | **跨评估可比性门禁**：公式/契约/分母/锁/映射覆盖率机械裁决，输出 DIRECT/COMMON_CORE/WITH_DISCLOSURE/NOT_COMPARABLE；不可比非零退出 |
| `eval_extraction_gate.py` | P1/P2 抽取溯源的**机械门禁**（extraction-caliber.md 可判定侧执行器）：check（C1-C9 结构/枚举/外键/周延/证据格式/签名/冻结计数；选 `--lock` 时 C10-C17 测量锁/公式版本/身份/枚举/复判/构念/图谱/台账）+ snapshot/verify（证据行号快照与复跑漂移检测）；机械核不碰语义，语义核不可机械断真 |
| `functional_inventory.py` | P1 的程序分析辅助（四类资产分母全集合 + code graph 证据增强）；分母仍以 P1 冻结基线为准 |
| `functional_coverage.py` | 简单清单口径（checklist/cases/manifest 直算）；本范式是其**判定模型演进**（五态/gating/三维度），两者共存，口径以本范式报告为准时须声明 |
| `functional_rates.py` | 隔离组件范式的三率诊断层（codegraph 聚类分母）；本范式分母为 P1 人工冻结基线，两分母不同禁止混算 |
| 运行时回放（eval_driver 等） | 本范式为语义级（静态）判定；运行时回放是验收层证据，两者结论冲突时以回放为准并回写 P2 状态 |
| UI 一致性（板块 A） | 功能与 UI 双板块互不加权；本范式只产出板块 B 的功能迁移评估 |
