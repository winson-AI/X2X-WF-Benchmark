# 轮内重复采样与可靠性验收（vote-first, confidence-second）

> 适用：同一轮内对**冻结分母**做 K 次独立重复采样/复判之后，如何得到一份可冻结的
> 最终判定，以及如何判断"这批评估结果足够可信，可以进入验收"。
>
> 执行器：`scripts/sample_retention.py`（保留裁决）、`scripts/intra_round_rejudge.py`
> （复判编排）、`scripts/confidence.py`（κ/AC1/PABAK/边际诊断）、
> `scripts/measurement_lock.py`（预注册与守恒）、`scripts/functional_migration_eval.py`
> （可靠性门禁）。以上脚本均支持 `--self-test`。

---

## 1. 采样保留：先投票，后置信

轮内重复采样会产生 K 份清单。**不能把并集当分母**（虚增条目），也**不能把没把握的条目
静默删掉**（偏置指标）。预注册规则如下：

### 1.1 第一层：过半命中直接保留

- 同一样本内先按 `id`（判定）或 `featureKey`（枚举）**去重**，同一样本只投一票；
- `support × 2 > K` → 保留。K=3 时等于"≥2 次命中"；K=4 时必须 ≥3 次（2:2 不算过半）；
- 计票对象是**数据是否命中**，不是"取值是否一致"：
  3 次都出现但取值 1:1:1 的条目**仍然保留**（它的存在性有共识），取值另按 1.2 处理；
- 保留行的取值：
  | 情形 | 取值 | `valueResolution` |
  | --- | --- | --- |
  | 某取值票数 ×2 > K | 该值 | `majority-of-K` |
  | 某取值在命中样本内过半 | 该值 | `majority-of-present` |
  | 有唯一相对多数（无过半） | 该值 | `plurality-of-present` |
  | 最高票并列 | 保守序靠前者 | `tie-break-conservative` |
- **保守序**（预注册，方向固定为"不抬高指标"）：
  - `fp`: `none-platform < none-dissolved < none < part < full`
  - `tc`: `blocked < pending < auto < fail < pass`
  - `trk`: `miss < part < ok`

### 1.2 第二层：未过半 → 逐条全局置信度

- 未过半命中（含整条缺场）、或取值平票时无法按 1.1 定值时，对**每条记录**给出
  一次"全局判断"：`{id|featureKey, value, confidence ∈ [0,1], reason}`；
- `confidence ≥ 0.85` → 保留（`retention=confidence`）；
- `confidence < 0.85` → 舍弃（`retention=dropped`, `dropReason=low-confidence`）；
- **缺全局判断** → 不静默删，进 `unresolved`（`dropReason=unjudged`）并让 gate **BLOCK**。
  这保证"没判就丢"不可能通过。

### 1.3 引用闭合与舍弃上限

- TC 引用的 FP 被舍弃时，TC 记为 `dependency-dropped`（或用 `--keep-orphans` 保留，
  交给下游 C4 暴露悬空引用）；
- `dropRate = 舍弃条数 / 并集 ≤ maxDropRate（默认 0.10）`，超限直接 BLOCK；
- 每一行都落 `provenance`：`support / votes / valueResolution / confidence / reason`；
- 固定排序 + 固定阈值 → 同输入重跑同 `digest`；
- 保留行**原样输出**，不注入额外字段，避免改变 `featureKey`/内容身份。

### 1.4 命令

```bash
# 枚举层去重（按 featureKey）
python3 scripts/sample_retention.py --kind fp \
    --samples enum/p1.jsonl enum/p2.jsonl enum/p3.jsonl \
    --arbitration arbitration/fp.jsonl --by featureKey \
    --threshold 0.85 --max-drop-rate 0.10 --strict \
    --out-dir retention

# 判定层（按 id；未过半条目必须有全局判断）
python3 scripts/intra_round_rejudge.py \
    --fp passes/p1/fp.jsonl passes/p2/fp.jsonl passes/p3/fp.jsonl \
    --tc passes/p1/tc.jsonl passes/p2/tc.jsonl passes/p3/tc.jsonl \
    --trk passes/p1/trk.jsonl passes/p2/trk.jsonl passes/p3/trk.jsonl \
    --labels p1,p2,p3 --lock measurement.lock.json \
    --retention vote-then-confidence \
    --global-judgment arbitration/fp.jsonl arbitration/tc.jsonl arbitration/trk.jsonl \
    --out-dir rejudge --strict
```

`--retention auto`（默认）在有 `--global-judgment` 时走本策略，否则回退 `legacy`
并在 `summary.retentionPolicy` 里如实标注。

---

## 2. 共识规则

判定前固定最少复判次数、同意比例、边界定义、仲裁和缺失处理方式。分别核对一致率、类别分布、置信区间与未解决比例。不得根据结果修改验收标准。

## 3. 可靠性验收方案

### 3.1 三层证据（缺一不可）

| 层 | 回答的问题 | 机器判据 |
| --- | --- | --- |
| `identityStable` | 分母本身稳定吗？ | `featureKey` 覆盖=1、无重复、`enumeration_gate.py` 为 PASS |
| `judgmentStable` | 同一条目重复判，结论稳定吗？ | κ/AC1 + CI、边界态、unresolved、dropRate、审计错误率上界 |
| `reproducible` | 同输入重跑会得到同一结果吗？ | `selfCheck.digest` 一致、双跑 `final` 集合一致、锁 `lockDigest` 一致 |

可靠性验收 = 三层都过；只过其中一层只能写"诊断"，不能写"验收"。

### 3.2 κ 的正确用法（避免 κ 悖论）

`confidence.py` 现在同时给出 `κ / AC1 / PABAK / po / pe / majorityShare`。
预注册裁决口径：

1. **始终并列发布** `κ`、`κ` 的 bootstrap CI、`po`、`pe`、`majorityShare`；
   只报点估计等于隐藏了"这个 κ 在当前边际下是否可用"。
2. **适用性门槛**：`majorityShare < boundaryPrevalenceCap`（默认 0.85）。
   低于该值 → 以 κ 为主口径。
3. **超过门槛（偏斜分层）**：以 **Gwet's AC1** 为主口径，κ 仍并列披露。
   AC1 的机会一致率用 `Σπ_j(1-π_j)/(q-1)`，不会因为"大家都判同一类"被抬到 1 附近。
   预注册 `prevalenceRobustMin=0.60`。
4. **PABAK** 只作参考上界（`2·P_o-1`），不能单独作为通过依据。
5. **不许**用 AC1 替换 κ 而不写进协议；两者回答的是不同问题，切换必须预注册并同时发布。

`reliability_check` 中对应开关（默认只披露，验收时显式打开）：

```json
"acceptance": {
  "requirePrevalenceRobust": true,
  "boundaryPrevalenceCap": 0.85,
  "prevalenceRobustMin": 0.60,
  "prevalenceRobustCILower": 0.40,
  "requireKappaCI": true,
  "kappaCILower": 0.50,
  "overallKappaCILower": 0.60,
  "requireBoundaryMinItems": true,
  "boundaryMinItems": 20,
  "boundaryEmptyPolicy": "not-applicable",
  "requireMetricAgreement": false,
  "maxDropRate": 0.10
}
```

- `boundaryPrevalenceCap` 必须**在看到结果前**定：事后挑选一个恰好让自己通过的 cap
  属于调门槛。推荐按"单一类别 ≥80%–90% 时 κ 由 prevalence 主导"的原理先论证再取值。
- `requireMetricAgreement=true` 表示 κ 与 AC1 的通过/不通过判定必须一致；不一致说明
  "换指标就换结论"，只能降为披露。默认 false（并列发布，各自裁决各自的门槛）。
- `boundaryDefinition`（写入 `judge` 而非 `acceptance`）必须是 `any-pass`（默认，任一
  pass 判成边界值即计入）或 `consensus`（共识值）。**不要用 `consensus` 做验收主口径**：
  2:1 的争议条目会被归入 stable，等于把"最有分歧的条目"排除在一致性统计之外（循环论证）。
  该字段同样必须预注册：用 `any-pass` 重算既有评估属于事后改判，只能开新一轮。
- **边界值只收"不确定态"**：`fp: part/none/none-platform/none-dissolved`、
  `trk: part/miss`、`tc: blocked/pending/auto`。`tc.fail` 与 `tc.pass` 都是**可判定**
  结果，不能把 `fail` 塞进边界：否则边界层≈全体未通过项，在 95% fail 时 `Pe≈Po`，
  κ 会因悖论变成 0 附近甚至负数（见 `references/reliability-acceptance.md` §3.5）。
- `boundaryEmptyPolicy=not-applicable`：预注册的边界口径产生 0 条边界条目时，边界 κ
  记 N/A（报告必须显式写"不可测"），由总体 κ 与 CI 裁决；`fail` 表示空边界直接阻断。
  该字段同样必须预注册，不能看到"边界层为空"后再改。
- `requireKappaCI=true` 时**同时**门禁总体 κ 的 CI 下界（`overallKappaCILower=0.60`）
  与边界 κ 的 CI 下界（`kappaCILower=0.50`）；偏斜分层改用 AC1 CI
  （`prevalenceRobustCILower=0.40`）。点估计过线但 CI 下界跨门槛时，不得宣称"可靠"。

### 3.3 让一致性真正达标的三种正当手段

1. **修正分层定义**：边界态应是"判前可识别的不确定条目"（缺目标锚点、部分映射、
   平台场景差异、入口不可达、`blocked/pending/auto`），不是"判完发现不是 full/pass"
   的条目。把 90% 的 `fail` 塞进 boundary，等于用 κ 去测一个几乎单类的分布，必然失真。
   实现上继续固定 `boundaryDefinition=any-pass`（任一 pass 判成边界值即计入；用共识值
   分层会把 2:1 的争议条目归到 stable，使一致性统计恰好跳过最有分歧的样本），但边界
   **值集**只保留不确定态。`tc.fail` 为可判定负例，不计入边界。
2. **提高边界态样本量与 K**：样本量需达到预先定义的门槛，报告置信区间。
   追加轮次必须由 **CI 下界**触发并在协议里预注册，不能看到点估计差一点就加一轮。
3. **让分歧可归因**：每条判定绑定 `sourceEvidence`/`targetEvidence`（`file:line`）与
   三维 rubric（存在性 / 入口可达 / 可触发），把"写法差异"和"真语义分歧"分开。
   一致率上升应来自 rubric 收敛，而不是来自"把不确定的都删掉"。
4. **把"未判"与"判错"分开**：`result=null`/`auto` 是"未执行"而不是一个判定档位。
   若把 `auto` 与 `pass`/`fail` 放进同一个 κ 矩阵，会把"缺测"错算成"分歧"。
   仲裁时应先把 `auto` 变成真实结论或显式 `blocked`，再进入一致性统计。

### 3.4 预注册清单（先写协议，再看结果）

| 字段 | 推荐值 | 作用 |
| --- | --- | --- |
| `passes` / `minRuns` | 3 / 3 | 轮内 K 次盲判定 |
| `retentionPolicy` | `vote-then-confidence` | 保留策略 |
| `confidenceThreshold` | 0.85 | 未过半条目的保留阈值 |
| `maxDropRate` | 0.10 | 舍弃上限 |
| `minKappa` | 0.60 | 总体 κ |
| `boundaryKappa` | 0.50 | 边界态 κ（可用时） |
| `boundaryDefinition` | `any-pass` | 边界态分层口径；`consensus` 会把争议条目排除在统计外。边界**值集**只含不确定态（`tc.fail` 不算边界） |
| `boundaryEmptyPolicy` | `not-applicable` | 边界层为空时记 N/A 并由总体 κ 裁决；`fail` 为直接阻断 |
| `boundaryPrevalenceCap` | 0.85（先论证再定） | κ 适用性门槛 |
| `prevalenceRobustMin` | 0.60 | 偏斜分层的 AC1 口径 |
| `boundaryMinItems` | 20 | 边界态最小样本量 |
| `kappaCILower` | 0.50 | 边界态 κ 的 CI 下界门槛（`requireKappaCI`） |
| `overallKappaCILower` | 0.60 | 总体 κ 的 CI 下界门槛（`requireKappaCI`） |
| `maxAuditError` | 0.05–0.10 | 随机审计错误率上界 |
| `seed` | 固定整数 | 抽样/CI 可复现 |
| `stopping` | "CI 下界不达标才追加，最多 maxPasses" | 防止刷轮次 |

字段写入 `measurement.lock.json.judge` 与 `protocol.json`，`protocolDigest` 入台账；
执行后不得改值，只能在下一轮重新预注册。

### 3.5 边界诊断：把"为什么不过线"拆成可复核的数字

`boundary_diagnostics.py` 读取本轮 `strict/rounds/r*/{kind}.full.jsonl` 与
`strict/rejudge/report.json`，输出 `strict/boundary-diagnostics.json`。它**只读、不参与
门禁**，但每条结论都必须能在里面找到对应数字：

| 字段 | 回答的问题 |
| --- | --- |
| `patterns[]` | 边界层里每个评分模式（如 `part,part,full`）出现多少次、哪个 pass 是 outlier |
| `patterns[].reasons` | 该模式代表行的 `note`/`detail`，把分歧归因到具体规则 |
| `patterns[].counterfactual` | 若该模式按多数值收敛，κ/CI 变成多少、Δκ 多大 |
| `counterfactualAllUnanimous` | 所有分歧都收敛后的 κ 上界（规则分歧的总代价） |
| `bootstrap` | 重抽均值/标准差/2.5%/97.5%/低于门槛的比例，解释 CI 下界 |
| `marginal` | `po/pe/majorityShare/admissible`，判断 κ 是否进入悖论区 |
| `legacy` | 可选的不同边界定义对照，不用于替代预注册的验收规则 |
| `crossCheck` | 与 `rejudge/report.json` 的同一分层逐值核对，防止脚本与门禁口径漂移 |

目录相似度只可用于生成候选。完整实现必须有语义声明与实际接线证据。类别高度偏斜时同时核对观察一致率、机会一致率和稳健指标。

### 3.6 判定表

| 结果 | 条件 |
| --- | --- |
| **PASS（可验收）** | 三层全过；retention PASS 且 dropRate ≤ 上限；κ（或预注册的 AC1）与 CI 下界达标；unresolved ≤5%；审计错误率 ≤ 上限 |
| **BLOCK（不可验收）** | 任一层未过、缺全局判断、dropRate 超限、分母漂移、枚举 BLOCK |
| **诊断（允许发布但不得称验收）** | 显式 `acceptance.mode=warn`，且报告置顶标注"非验收结论" |

### 3.7 反模式（一旦出现，结论作废）

- 看到结果再调 `confidenceThreshold` / `maxDropRate` / `boundaryKappa`；
- 看到 `tc` 的负 κ 后再把 `fail` 移出边界、或看到边界层为空后再把
  `boundaryEmptyPolicy` 改成 `not-applicable`（两者都必须下一轮预注册）；
- 把 `unresolved` 当 0 或直接删除；
- 只报点估计，不报 CI 与 `majorityShare`；
- 用 AC1 替换 κ 但不披露、不预注册；
- 为了提高一致率反复追加轮次（无预注册 stopping rule）；
- 只改规则让 CI 过线，却不重跑、不重新预注册就宣称既有结论也可靠；
- 把 `boundary-diagnostics.json` 当门禁结果或事后改判依据（它只读、只解释）；
- 舍弃条目后直接拿新分母和既有数字比较（必须给 best/worst 敏感性上下界，
  并在报告里标注分母变化）。

---

## 4. 脚本对应关系

| 机制 | 执行器 | 关键输出 |
| --- | --- | --- |
| 采样保留（投票 + 置信） | `sample_retention.py` | `<kind>.merged/dropped/provenance.jsonl`、`<kind>.retention.json` |
| 轮内复判编排 | `intra_round_rejudge.py` | `buckets={expected,final,unresolved,dropped}`、`summary.retention*` |
| 一致性统计 | `confidence.py` | `fleiss_kappa` / `gwet_ac1` / `pabak` / `marginal_skew` / bootstrap CI |
| 预注册与守恒 | `measurement_lock.py` | `judge.retentionPolicy/confidenceThreshold/maxDropRate`、`rejudge.dropped` |
| 抽取门禁 | `eval_extraction_gate.py` | C14：P3 输入 = `buckets.final` |
| 可靠性门禁 | `functional_migration_eval.py` | `judge.retention` / `judge.dropRate` / `judge.kappaCI` / `judge.boundaryKappaPrevalence` / `judge.boundaryAc1` / `judge.boundaryKappaCI` |
| 边界诊断（只读） | `boundary_diagnostics.py` | `strict/boundary-diagnostics.json`（模式计数/反事实/旧口径悖论） |
| 复现核对 | `repro_check.py` | `strict/reproducibility-check.json`（`--by byte`）/ `strict/cross-id-convergence*.json`（`--by featureKey`） |

---

## 5. 可复制的验收流程

```text
1) 预注册：measurement_lock.py protocol --judge '{...}' → 台账登记（先注册）
2) 冻结分母：measurement_lock.py build --fp/--tc/--trk → measurement.lock.json
3) K 份盲采样/复判：passes/p1..pK（元数据含 model/promptHash/contextHash）
4) 保留裁决：intra_round_rejudge.py --retention vote-then-confidence
            --global-judgment ... --strict（或 sample_retention.py 单类型）
5) 门禁：eval_extraction_gate.py check --rejudge-report ...
        functional_migration_eval.py --config ...（acceptance.mode=block）
6) 判读：三层证据 + κ/AC1/CI + dropRate + 审计上界；任一不过 → BLOCK，
        发布失败记录与 dropped 清单，不改门槛、不删分歧
```

> 一句话：**保留靠投票，定不了靠置信，舍弃要留痕，一致性要看边际。**
> 可靠性验收不是"把数字调到过线"，而是证明"分母、判定、复现"三件事在预注册口径下都站得住。

---

## 6. 从零跑一轮（无既有数据）

完整编排见 [static-alignment-pipeline.md](static-alignment-pipeline.md)：
`scripts/static_alignment_round.py --out <新目录> --round <轮次>`。
它把上面的 1)–6) 串成一条 fail-closed 链路，并用**显式断言**（`result=pass/fail`）
和**埋点三通道**（`literal/callsite/params`）保证 `autoDerivedShare=0`；
`acceptance` 采用 §3.2 的预注册口径（`requirePrevalenceRobust=true`、
`boundaryPrevalenceCap=0.85`、`prevalenceRobustMin=0.60`、`boundaryMinItems=20`、
`requireKappaCI=true`、`overallKappaCILower=0.60`、`boundaryEmptyPolicy=not-applicable`）。
