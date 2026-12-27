# 确定性抽取与置信度规范（deterministic-extraction · 机械化分母 / 统一埋点 / 判定置信度）

> 定位：`extraction-caliber.md` 的**确定性前置层**。extraction-caliber 管「过程合规」（图谱门 /
> in-flow check / fail-closed / 引文可回查），本规范管「产物确定性」——把枚举与计数交给机器，
> 把语义留给受约束的 LLM，把验收从抽样升级为全量机械，把判定层残余不确定性以置信度显式量化。
> 本规范与执行器均为**通用机制**：不含任何具体评估轮次/工程/数据表述（模块归属、埋点封装
> 注册表等工程差异一律外置为配置）。

## 0. 前置能力契约（code graph）

本层全部引擎以**项目图谱（code graph）为前置能力**，与 extraction-caliber §1.2 图谱门同源：
图谱缺失/过期/不可直读 → **硬失败**，不静默降级为纯词法检索（降级产物缺调用链可达性与闭合
触达面，与 §1.2 同口径）。

机器可读契约（SQLite 或等价导出，三表）：

| 表 | 必需字段 | 用途 |
| --- | --- | --- |
| `nodes` | id, kind, name, qualified_name, file_path, start_line, end_line, is_exported | 符号枚举与消歧（G1/G2） |
| `edges` | source, target, kind, line（kind 至少含 calls / references / instantiates / imports） | 可达性、调用点、触达面（G3/T1/T4） |
| `files` | path, content_hash | 指纹绑定（G4） |

- 查询均为标准 SQL 无方言依赖；非 homegraph 图谱只要导出同构三表即可替换
- `preflight` 硬失败守卫内置于 census 引擎（库/表缺失即退出码 2 并给出契约指引）
- **G6 完备性交叉校验**同时是图谱覆盖度的机械审计：重点核对图谱可能遗漏的**对象字面量方法**
  （`const api = { method: … }`）与**箭头函数 const**（`const handler = () => …`）不入
  nodes——census = 图谱 ∪ 词法补齐扫描，词法补齐清单即「图谱缺失报告」，回流索引器修复

## 1. 控制抽取漂移

在判定前固定范围、枚举单位、模块归属及边界规则。分别记录条目增减与相同条目的判定变化。用稳定 ID、代码锚和独立复判定位差异。

## 2. 符号普查与稳定 ID（G1-G6 · `scripts/symbol_census.py`）

**图谱理解限制**（约束图谱消费方式）：
- **G1 分母唯一来源**：功能点分母的符号清单只能来自 census 机器输出；LLM 只能给清单内符号补
  语义（命名/行为规格/分组），清单外符号必须先入 census 才可被引用——枚举完整性由脚本保证
- **G2 规范符号键** = (file_path, qualified_name, kind)；同名符号以 qualified_name 区分
- **G3 可达性两层**：strong = 图谱入边 calls/references/instantiates ≥1（含同文件——局部函数
  靠同文件调用证活）；local = 同文件名出现 ≥2（JSX/模板接线不产生调用边的词法回退，确定性）。
  **默认导出 JSX 组件**（`export default function Foo` / 默认导出箭头组件）常被图谱记为匿名或
  不入节点，`default_export_refs()` 按 `import Foo from` / `<Foo />` 补齐 `importRefs`/`strongRefs`
  并置 `wired`——否则默认导出组件会在三视角交集中被误排除。语义死代码（注释态 UI/运行时不可达
  分支）由 LLM 显式降级并携带 callers/分支证据，进**可审计降级表**——判断显式化而非消失
- **G4 图谱指纹绑定**：输出携带指纹（files/nodes/edges 计数 + 全文件 content_hash 聚合）；
  指纹不符 → ID 域作废重建
- **G5 稳定 ID**：`FP-{sha1(module|qualified_name|file_path)[:10]}`；模块归属 = **有序最长前缀
  映射表**（`--module-map`，工程配置）+ 跨域例外显式登记；同族多形态（如新旧两版卡族）
  合并显式化为「一个 FP + variants[]」，不隐式合并
- **G6 图谱完备性交叉校验**：census = 图谱 ∪ 词法补齐（见 §0）。**模块映射表同时定义产品
  范围**：未映射前缀（docs/scripts/测试工装等）= 范围外排除

**图谱操作确定性**：全部 SQL ORDER BY + 排序落盘 + sha1 规范串 + 脚本内双跑摘要自证（外部
`diff` 逐字节验证）。词法近似已知噪声：注释中的同名提及会被计为引用——生产路径 AST 引用
解析排除注释。

```
symbol_census.py --root <工程根> [--db .homegraph/homegraph.db]
    --module-map <map.json> --out symbols.stable.jsonl
symbol_census.py --self-test
# map.json（有序最长前缀，兼具产品范围定义）:
#   [["src/components/nav/pop/", "POP"], …, ["src/", "CORE"]]
# 输出：首行 JSON 头（fingerprint/outputDigest/symbolCount/lexicalOnly/outOfScope）+ 符号行
#   {id,module,symbol,qualified,path,line,kind,exported,strongRefs,importRefs,wired,localOcc}
```
质量口径：同 (HEAD, 图谱指纹) 下输出**逐字节恒等**（双跑自证）；分母不再随重抽轮次摆动。

> 词法 `kind` 与图谱节点分开登记（`lexical-function` / `lexical-method` / …），便于审计
> 「图谱盲区」。census 只保证**候选符号清单**确定；哪些符号构成 FP、如何判迁移状态由
> [static-alignment-pipeline.md](static-alignment-pipeline.md) §3.1 的功能语义判定完成，
> 不由 census 决定。

## 3. 埋点统一标准（T1-T8 · `scripts/tracking_census.py`）

**「同一套统一标准」的机械化条文**：
- **T1 触达面闭合**：点位候选 = L1 封装注册表（`--registry` JSON，工程配置——埋点体系的最底层
  触达函数清单，如 pv/expo/click 封装）的图谱 calls 边全集；注册表闭合保证穷举闭合
- **T2 计数单位（写死）**：一个点位 = 一个 **SPM 标识集合**（c 段码∪b 段页 ID 的归一化有序
  集）；cl/expo 同集合自动合并——计数单位不再每轮重掷
- **T3 常量解析**：窗口内标识符与点号子键（`OBJ.key`→key）经**全仓 SPM 常量表**解析为字面量
- **T4 调用点全集**：点位聚合全部调用点（file:line + 包围符号 qualified_name）
- **T5 触发时机** = 调用点所在符号（图谱 source 节点），不由 LLM 判断
- **T6 参数键集** = 调用语句窗口（调用行前 3 后 8 行）内对象字面量键（词法近似）
- **T7 排除**：L1 定义文件内自调用；调用点所在符号 strong-wired=false（死分支调用点单独计数
  供审计）
- **T8 稳定 ID**：`TRK-{sha1(sorted(标识集合))[:10]}`
- **LLM 职责收敛为**：点位业务命名、业务域归类、触发语义描述——不再决定「什么是点位/怎么合并」

```
tracking_census.py --root <工程根> [--db .homegraph/homegraph.db]
    --registry <l1.json> --out trk.census.jsonl [--validate <既有 inventory JSONL>]
tracking_census.py --self-test
# l1.json: [{"name": "reportExpo", "file": "%/utils/mta.ts"}, …]
```
质量口径：双跑逐字节一致；`--validate` 对既有人工 inventory 出标识召回/零假阳性/集合级复现
（集合级复现低是结论而非缺陷——人工合并粒度本身不是稳定标准）。**能力边界（诚实登记）**：
常量/参数经上层包装传播的标识需 AST 数据流；分组贴合人工语义点位需 AST 实参级提取——词法
引擎产出的是「另一套但逐字节可复现」的统一标准。默认 SPM 标识模式适配 mta 惯例
（`c########`/`a####.b######`），异构体系改脚本头部 `TOKEN_PATTERNS`。

## 4. 证据生成期校验（R4 · `scripts/evidence_lint.py`）

P2 subagent **返回前必须自跑**（写盘前拦截，门禁 snapshot/verify 只做终验）。校验（全机械）：
- **E1 路径形态**：仓库根完整相对路径（禁裸文件名/绝对路径）
- **E2 存在性**：文件必须存在；target 模式探测路由别名（`pages/X` → `src/pages/X` 同构副本）
- **E3 行界**：行号（含区间上界）必须在文件范围内
- **E4 脆弱锚警告**：命中行超长或文件行数过少（压缩/单行文件行号语义失义）——生产应改内容
  片段锚（snippet 唯一命中）
- **E5 scope**：target 模式引用评估工装目录（默认 `probe/`，可 `--exclude` 配置）一律违规

退出码 1 = 生成期必须修复后再返回。同时补两类门禁盲点：裸文件名被 loc 提取器**静默跳过**
（「全命中」幸存者偏差）、压缩文件脆弱锚不告警。

## 5. 判定置信度（L1-L3 · `scripts/confidence.py`）

- **L1 条目置信度**：双盲一致 = 0.95（留同源共同错误余量——同 prompt 锚定下两 agent 会犯同错
  故不满 1）；分歧仲裁后 = 0.85；未仲裁 = 0.50；单 run 无对照 = **P_o**（观察一致率）
- **L2 指标置信区间**（bootstrap，固定种子=可复现）：matched 条目两 run 判定 50/50 重抽；
  unmatched 以 P_o 保留、否则按本 run 边际分布**对称**重抽（防系统性降级偏置）；**点估计必须
  落在自身 CI 内**（自检断言）
- **L3 评估员一致性**：κ=(P_o−P_e)/(1−P_e) + 状态翻转矩阵 + **分状态保持率**；保持率最低的
  状态 = 仲裁优先域。

优先采用相同流程下的独立盲判进行校准。跨批次数据仅作为参考，披露对齐方式与分母差异。

**轮内复判（intra-round）**：同一轮内对冻结分母做 K≥3 次盲判定，用 Fleiss' κ（多评估者）
而非成对 κ；协议先预注册（K/minAgreement/minKappa/auditRate/seed），一致条目按比例随机抽审
以探测共同错误；未收敛条目不缩分母。与跨轮复判的分工见
[rejudge-and-crosswalk.md](rejudge-and-crosswalk.md)。

## 6. 跨运行一致性报告（R8 · `scripts/cross_run_diff.py`）

把「数字为什么变了」显式分解：**枚举层**（新增/消失）vs **判定层**（状态翻转/分状态保持率），
附模块分母差值表。无稳定 ID 时标题模糊对齐为下界——匹配率低下本身即稳定 ID 必要性的证据。

## 7. 与三阶段编排的集成（pipeline）

```
┌ 确定性层（机器，前置=code graph 契约 §0）─────────────────────┐
│ 图谱直读（SQLite）┐                                          │
│ 词法补齐扫描 ──────┼→ symbol_census（G1-G6，指纹绑定）          │
│                    │   └→ 稳定 ID 域（G5）                     │
│ L1 注册表+calls 边 ┤→ tracking_census（T1-T8 统一标准）          │
│ 全仓 SPM 常量表 ───┘                                          │
├ 语义层（受约束 LLM）──────────────────────────────────────────┤
│ P1′=给 census 符号分组/命名/写行为规格（不决定分母）              │
│ P2′=双盲判定（结构化 locs）+ evidence_lint 生成期自检            │
│      分歧→仲裁 agent（聚焦保持率最低的边界态）                   │
│ 轮内复判：冻结分母 → K≥3 盲 pass → intra_round_rejudge（κ/审计）  │
├ 验收层（全量机械）────────────────────────────────────────────┤
│ measurement_lock（分母/公式/证据/台账/完整性审计）               │
│ eval_extraction_gate（check C1-C17/snapshot/verify）             │
│ + evidence_lint 终验 + cross_run_diff + confidence（κ/CI 随报告） │
│ + common_core_crosswalk（跨轮分母构成变化时双口径）               │
└──────────────────────────────────────────────────────────────┘
```

落点：§1.2 图谱门后接 census（G1/G6 + §0 前置契约）；§1.3 FP 抽取改为「census 符号分组」；
§1.9 TRK 抽取改为「tracking_census 点位 + LLM 补语义」；§2.1 生成-评审分离升级为双盲+仲裁；
§2.4 引文可回查前插 evidence_lint；§3 指标发布附 confidence CI 列。

## 8. 诚实边界与生产化路径

| 已实现（词法/图谱原型） | 生产化升级 | 对症 |
| --- | --- | --- |
| 词法补齐（注释噪声） | AST 符号与引用解析 | G6 精确化 |
| 窗口词法常量解析 | AST 实参提取 + 上层包装数据流传播 | T2 分组保真/召回补齐 |
| 行号锚（压缩文件失义） | 内容片段锚（snippet 唯一命中） | E4 脆弱锚 |
| 单 run 判定 | 双盲采集 + 仲裁（L1 置信度规则） | 判定层漂移量化 |
| bootstrap CI（既有校准） | 同 pipeline 双盲校准 | L2 精确化 |

## 9. 脚本注册表（全部 `--self-test` 合成数据自验证；前置=§0 code graph 契约）

| 脚本 | 规则 | 机制 |
| --- | --- | --- |
| `scripts/symbol_census.py` | G1-G6 | 图谱∪词法 census + 稳定 ID + 指纹 + preflight 硬失败 + 双跑自证 |
| `scripts/tracking_census.py` | T1-T8 | L1 闭合 + 统一计数 + 常量解析 + preflight + 确定性 |
| `scripts/evidence_lint.py` | R4/E1-E5 | 生成期证据校验（裸文件名/别名/越界/脆弱锚/scope） |
| `scripts/confidence.py` | L1-L3 | 成对 κ + Fleiss' κ（多 pass）+ 翻转矩阵 + 指标/κ bootstrap CI |
| `scripts/cross_run_diff.py` | R8 | 枚举层/判定层漂移分解（可选 JSON 报告） |
| `scripts/measurement_lock.py` | 测量契约 | 分母/公式/证据/协议锁 + 哈希链台账 + 捕获-再捕获完整性审计 + run manifest |
| `scripts/intra_round_rejudge.py` | 轮内复判 | K≥3 盲 pass → 共识/置信/Fleiss κ/随机审计/守恒自检 |
| `scripts/common_core_crosswalk.py` | 共同核心 | featureKey 优先、ID/符号需内容证据 + 多对多映射 + weakMappings + 拆分权重 + 条目/component 覆盖率/未映射质量 + 双口径 |
