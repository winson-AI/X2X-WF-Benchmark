# 抽取溯源与指标口径规范（extraction-caliber · P1/P2/P3 分子分母）

> 定位：**结论可复现**的唯一规范——任何人重跑 P3 得同一组数字；任何人按本规范重建 P1/P2，产物可机械比对。
> 前提：环境具备 **code graph 基础能力**（索引生命周期 + 符号查询 + 调用链），据此**建立项目图谱**后，按本规范吸收的抽取机制完成 P1/P2/P3。
> 执行器：`scripts/eval_extraction_gate.py`（可判定侧机械门禁：check / snapshot / verify / --self-test）。
> 与 migration-parity.md 的关系：该文定义 P1/P2/P3 流程与判定模型；本规范定义**分母抽取规则、分子证据口径、溯源与复现门禁**，是其抽取层的细化与机械化。

---

## 0. 抽取机制总览（本规范吸收并落地的机制）

| 机制 | 语义 | 本规范落点 |
| --- | --- | --- |
| 索引新鲜度 + 硬失败 | 图谱过期/不可用即停，**不静默降级为纯文本检索**（降级产物缺调用链 grounding，不可比） | §1.2 图谱门 |
| 原子行为拆分 | 原子行为=正常或边界/异常一支；完备不冗余 | §1.3 FP 粒度 |
| 四诚实 | 有源（对得上需求/源码）/ 周延（每分支有去向）/ 可循（动作具体）/ 可证（断言二值可观测） | §1.4 TC 抽取 + §2.3 评审 |
| 可判定性边界 | 机械核不做语义判断，语义核不可机械断真，**两者不合并** | §2.2 门禁分工 |
| 生成-评审分离 | producer ≠ reviewer；自证无效 | §2.1 |
| 周延断言 | 每个功能点至少 1 条用例或 SKIP 记录；「上游拆了、下游漏测」=FAIL | §1.5 → check C5 |
| 三表映射 | 用例↔功能点↔埋点经 ID 外键互链 | §1.6 → check C4 |
| 去重签名 | 精确签名判重；**程序绝不抹平数据差异**（`100`≠`101`） | §1.7 → check C8 |
| SKIP 规范 | 做不到写 `[SKIP: <原因>]`+应有预期，不假装做到 | §1.8 → check C7 |
| 引文可回查 | 语义判定引用的源码位置必须可机械回查；机械核只证引文真实、**不证判定正确** | §3.3 溯源快照 |
| 确定性分母 | 符号清单/埋点点位由 census 引擎机器枚举（图谱∪词法+指纹绑定+双跑自证），LLM 只补语义 | [deterministic-extraction.md](deterministic-extraction.md) §1/§2 |
| 统一埋点计数 | 点位=SPM 标识集合（L1 封装注册表闭合）；cl/expo 同集合合并——计数单位不再每轮重掷 | [deterministic-extraction.md](deterministic-extraction.md) §2 |
| 生成期证据校验 | 证据写盘前 lint（裸文件名/别名/越界/脆弱锚/scope），门禁只做终验 | [deterministic-extraction.md](deterministic-extraction.md) §3 |
| 判定置信度 | 双盲+仲裁；κ/分状态保持率/指标 bootstrap CI 随报告发布，残余不确定性不掩盖 | [deterministic-extraction.md](deterministic-extraction.md) §4 |

---

## 1. P1 抽取（分母形成）规则

### 1.1 范围与冻结
- 固定**源工程根 + HEAD commit**（记录 `git rev-parse HEAD` 与工作区状态）；范围声明写入产物 header。
- 分母穷举经评审后**冻结**（baseline）：条数、ID、口径三冻结；增补走人工输入并标注来源；P3 阶段不得临时缩小分母。
- 冻结完整性由 `eval_extraction_gate.py check --expected-fp N --expected-tc N --expected-trk N` 机械保证。

### 1.2 项目图谱门（code graph 基础能力 → 建立项目图谱，硬失败策略）
- 抽取前必须以 code graph 基础能力**建立并保持项目图谱**（以所选 code graph CLI 为准，能力面约定）：
  - **索引生命周期**：`status`（读取索引规模 files/nodes/edges）→ 未索引 `init` / 过期 `sync`（或全量重建）；
  - **符号查询**：`query`（按名搜符号→file:line）、`node`（单符号源码+caller/callee 链）、`callers`/`callees`（调用链上/下行）、`explore`（领域探索）、`files`（索引文件清单）。
- **硬失败**：CLI 不可达 / init/sync 失败 → 停并如实报告，**不静默降级为纯 Read+Grep 继续**。
- 记录索引规模（files/nodes/edges）入产物 header——这是分母的图谱地基指纹（重建基线时可比对图谱是否同源）。

### 1.3 功能点（FP）抽取规则
- **分母机器锚（census 前置）**：FP 枚举以 `symbol_census.py` 输出为分母锚
  （G1：清单内符号补语义，清单外不自建）；每条 FP 绑定 `symbolId`（G5 稳定 ID），
  「同符号族合并 / 成功+失败链合并」由 census 的 exports/callers/strongRefs 结构
  机器裁决，LLM 只做语义解释。以符号清单固定枚举边界。
- **粒度**：一个独立可观察行为一条（触发→动作→可观察结果）；内部辅助计算合入所属行为。图谱法按符号聚合、文本法按行为细切，**同一冻结基线内只用一种口径并声明**。
- **溯源证据（有源）**：每条 FP 必须带 `file:line` 证据。图谱法为 symbol@file:line + **调用链可达性**（`callers` 链，或「无 callers=未接线」——调用链归零是未接线的直接证据）；闭包内联符号图谱未索引时允许「源读定位」行号，须在证据列标注。
- **属性标注**：平台特例（宿主能力或版本要求）与防御兜底必须标注——它们进入 P2 的 none-platform/none-dissolved 判定轨道，不混入功能缺口。
- **未接线件**：注释态/无调用方不算功能，**登记但不占分母**。

### 1.4 测试用例（TC）抽取规则（四诚实）
| 诚实 | 规则 | 违例 |
| --- | --- | --- |
| **有源** | 每条 TC 的 `fps[]` 必须指向真实存在的 FP（外键）；关联语义须真实（防牵强挂靠——语义侧核） | 悬空引用=check C4 FAIL |
| **周延** | 每个 FP 至少 1 条 TC **或** 1 条带原因的 SKIP 记录；「或/边界/异常」打开的分支每支有去向 | 漏一个 FP=check C5 FAIL |
| **可循** | 步骤落到具体对象（「点击X按钮」），不含糊（「随便点个」） | 机械核非空，语义核具体性 |
| **可证** | 预期为二值可观测状态（TP 非恒真空话：禁止「运行正常/不崩溃」） | 机械核非空，语义核非平凡 |

- 类型枚举固定：`正常 / 边界 / 异常 / 平台`。
- **计数单位机器锚**：迁移对齐范式的合成用例以「覆盖的对齐后 FP 集 + type」为
  计数骨架（每条 final FP ≥1 条 TC 由机器派生骨架，agent 填断言语义与五锚点）；多轮
  对齐时 TC 以 **FP 介导键**（重映射后 FP 集合 + type）为主对齐键——无源测试脚本锚
  的合成用例靠它跨轮去重。
- 默认建议 gating 模式（result=null 自动判定）；显式 result 只在有具体行为证据时填写；
  **FP note 已列 part 差异子能力时必须显式判定**（semantic-caliber §4.3 守卫）。

### 1.5 周延断言（总量性）
`check C5`：TC 的 fps 覆盖集合 ⊇ FP 全集（或 SKIP 账本）。**上游拆了功能点、下游漏造用例**直接 FAIL 并列出缺口——这是分母到用例层的完整性保证。

### 1.6 三表映射
- fp.jsonl / tc.jsonl / trk.jsonl 构成三清单；TC.fps 是对 FP 的外键；TRK 与 FP 的业务关联经 group/module 命名空间对齐。
- check C4 校验全部外键；**不要求 TRK↔FP 硬外键**（埋点点位与功能点是多对多语义关系，机械外键会造伪约束）。

### 1.7 去重签名
- FP 签名 = `(module, title)`；TC 签名 = `(title, fps 排序, type, note)`；TRK 签名 = `(group, name)`。
- **精确重复检测，绝不抹平数据差异**：签名不同即不判重复（`100` 与 `101`、`歌单A` 与 `歌单B` 原样进签名）。重复只报告不自动删（语义侧裁决）。

### 1.8 SKIP 规范
- 做不到的写 `[SKIP: <原因>]` 记录，仍须带应有预期与解除条件；**不假装做到**（不造恒真 TC 冒充覆盖）。
- 原因枚举建议：`输入缺失 / 环境受阻 / 能力未建 / 上下文超窗 / 不可观测 / 白盒`。

### 1.9 埋点（TRK）抽取规则
- 归并单位 = **eventId/SPM 识别规则**（同一规则多调用点=同一点位，调用点全列）；纯封装定义与 callers 为零的常量不构成点位。
- 每点位登记：识别规则字面量/拼装规则、调用点（symbol@file:line）、触发时机（含**不触发条件/去重/频控语义**）、参数键集合与取值来源、业务域。
- 封装层（L0/L1/L2）记录 callers 规模——坍缩面量化的地基。
- 非 SDK 回传（userData/filterRankIds 等）按数据链路点位登记。

---

## 2. P2 逐点核验（分子判定）规则

### 2.1 生成-评审分离
- **producer ≠ reviewer**：P1 抽取者、P2 判定者、主 agent 复核者三角色分离；同一 agent 不得自证其判定（自抽取自判定=无效，须独立复核或重派）。
- 主 agent 的抽查复核是强制环节（每路 ≥3 锚点），复核记录随产物留档。

### 2.2 可判定性边界（不合并红线）
| 侧 | 职责 | 工具 |
| --- | --- | --- |
| **可判定（机械）** | 结构/枚举/唯一/外键/覆盖/签名/证据格式/快照比对 | `eval_extraction_gate.py` |
| **不可判定（语义）** | 行为等价、判定依据合理性、预期非平凡、牵强挂靠 | agent/人 |
- 机械检查**永不触碰语义**（只查存在/计数/二值/枚举/字面）；语义结论**永不冒充机械证明**。两侧结论分层报告。

### 2.3 证据口径（有源/可证）
- full/part 必须给**目标端 file:line** 证据；none 类必须说明检索过什么与为何无对应（检索词+结论）。
- P2 判定落盘 JSONL：`{"id","status","targetEvidence","note"}`——note 中文一句话依据。
- 判定语义沿用 migration-parity.md 五态/三维度；「实现存在但不可达/死链」判 none 并指明断点。**调用链证据边界**：目标端图谱 callers 为零是 TS 调用符号的死代码直接证据；但组件经 jxml/json 模板接线（usingComponents + 标签引用）不产生 TS 调用边——此类符号须以模板接线文件为可达性证据，不得仅凭 callers 为零判死链。

### 2.4 引文真实性
- 语义判定引用的源码位置必须**可机械回查**：`snapshot` 模式对 P1/P2 证据行号落快照（行文本+哈希）；`verify` 模式重读比对。**机械核只证引文真实（行文本未漂移），不证判定正确**——判定正确性属语义侧，不可机械断真。

---

## 3. P3 计算与复现规则

### 3.1 fail-closed 清单（P3 内机械执行，不是可选步骤）
`functional_migration_eval.py` 每次执行都会机械调用 `eval_extraction_gate.py check`（C1-C17），
产物 `functional/extraction-gate.json`；严格模式失败即停，`mode=diagnostic` 只披露且不得冒充验收。
C1 结构 C2 枚举 C3 唯一 C4 外键 C5 周延 C6 证据格式（file:line 模式存在；full/part 的 targetEvidence 非空）
C7 SKIP 规范 C8 去重签名 C9 分母冻结计数；C10-C11 测量锁/公式 C12 身份 C13 枚举收敛
C14 轮内复判 C15 指标构造 C16 代码图谱 C17 指标台账。

### 3.2 指标口径（分子分母）
| 指标 | 分母 | 分子 | 附加口径 |
| --- | --- | --- | --- |
| 功能覆盖率 | FP 总数（冻结） | status=full | 宽松=+0.5×part；排除口径=剔除 none-platform/none-dissolved 后重算（参考值） |
| 行为等价率 | 完成 TC（pass+fail） | result=pass（gating 或显式） | blocked/pending 单列不计分母 |
| 埋点准确率 | TRK 总数（冻结） | status=ok（三维度全满足） | 宽松=+0.5×part |
- 三分母互斥**禁止混算**；语义级判定不冒充运行时回放。

### 3.3 溯源快照与复跑验证（结论可复现的机械保证）
```
eval_extraction_gate.py snapshot --fp fp.jsonl --trk trk.jsonl --source-root <源工程根> \
                                [--target-root <目标工程根>] --out evidence-snapshot.json
eval_extraction_gate.py verify  --snapshot evidence-snapshot.json --source-root <源工程根> \
                                [--target-root <目标工程根>] [--out verify-report.json]
```
- `snapshot`：抽取 fp.sourceEvidence / trk.source 中全部 `file:line` 字面量的**实际源码行文本**（trim）+ sha256 → 快照（多基准+后缀索引路径解析：相对仓库根 / 相对 src / 相对组件目录书写的证据路径均可解析；同文件行号缩写 `@:N` 不入快照，check C6 给出提示）。**提供 `--target-root` 时对 P2 证据（fp.targetEvidence / trk.target）一并双端快照**——发布门覆盖分子与分母两侧溯源。
- `verify`：重读源码逐条比对。漂移分类：`FILE_MISSING`（文件没了）/ `LINE_OUT_OF_RANGE`（行号越界——含文件归属笔误：行号对但写错文件）/ `TEXT_DRIFT`（行内容变更）。任一漂移→非零退出。
- 语义：**快照一致 ⇒ 溯源引文仍真实**（证据行未变）；不证明判定正确（§2.2 红线）。源码演进后 verify 失败=基线溯源过期，须重核受影响条目再重算 P3——这就是「结论可复现」的完整闭环：**冻结分母 + 判定落盘 + 快照可验 + P3 确定性**。

### 3.4 门禁脚本用法汇总
```bash
eval_extraction_gate.py check    --fp <fp.jsonl> --tc <tc.jsonl> --trk <trk.jsonl> \
                                 [--expected-fp N --expected-tc N --expected-trk N] \
                                 [--lock measurement.lock.json --formula-version mv-1] \
                                 [--feature-contract feature-contract.jsonl] \
                                 [--enumeration-report enumeration-gate.json] \
                                 [--rejudge-report rejudge/report.json] \
                                 [--require-construct] \
                                 [--code-graph-source functional/code-graph-source.json] \
                                 [--code-graph-target functional/code-graph-target.json] \
                                 [--metric-ledger functional/metric-ledger.json] \
                                 [--out gate-report.json]
eval_extraction_gate.py snapshot --fp <fp.jsonl> --trk <trk.jsonl> --source-root <源工程根> \
                                 [--target-root <目标工程根>] --out evidence-snapshot.json
eval_extraction_gate.py verify   --snapshot <evidence-snapshot.json> --source-root <源工程根> \
                                 [--target-root <目标工程根>] [--out verify-report.json]
eval_extraction_gate.py --self-test
```
退出码：0=通过；2=校验失败（报告列明 C1-C17 / 漂移明细）；1=输入无效。脚本仅标准库。
C10-C11=测量锁/公式版本；C12=身份契约；C13=枚举收敛（BLOCK 失败、WARN 披露）；
C14=轮内复判协议（K≥3/自检/输入=final/三桶守恒 final+unresolved+dropped=judgedUnion；
     retentionPolicy≠legacy 时保留裁决必须 PASS 且 dropRate≤预注册上限）；
    C15=锁内构造与身份披露（`--require-construct`）；
C16=代码图谱契约（画像/schema/快照/源码树/一致性，见 [code-graph-contract.md](code-graph-contract.md)）；
C17=指标台账重算逐位一致（见 [metric-ledger.md](metric-ledger.md)）。

---

## 4. P1/P2/P3 与门禁的编排顺序（code graph 基础能力 → 项目图谱 → 抽取 → 评估）

```
code graph 基础能力（索引生命周期 + 符号查询 + 调用链）
  └→ 建立项目图谱（§1.2 硬失败门：status/init/sync，记录索引规模指纹）
       └→ P1 抽取（§1 规则：FP/TC/TRK + 溯源证据 + 周延/去重/SKIP）
            └→ gate check（C1-C9）────── FAIL → 修补分母，不进入 P2
                 └→ P2 逐点判定（§2 规则 + 生成-评审分离）
                      └→ gate check（C6 目标证据）+ snapshot（P1 侧快照）
                           └→ P3 functional_migration_eval.py（fail-closed + 指标）
                                └→ 结论发布配 verify（复跑验证溯源未漂移）
```
