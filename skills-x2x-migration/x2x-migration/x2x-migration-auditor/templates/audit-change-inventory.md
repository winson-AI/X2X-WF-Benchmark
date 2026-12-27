# 本次迁移代码修改清单 · {{run-id}} / {{review-revision}}

> 本模板由独立审计者填写。覆盖范围从本轮起点延伸到当前候选，包括所有模块与公共代码。

Read test status only from the ledger. Never turn a code review into a Green test result.

## 1. 范围与基线

- Auditor instance：{{独立审计者 ID}}
- Ledger sequence / 审查时间：{{sequence / timestamp}}
- 迁移入口与范围：{{project 或 single-module；根功能及父/子模块}}
- 存量项目 / 目标项目：{{绝对路径}}
- 起点：{{commit/tree 或非 Git 快照；本轮开始时已有工作区修改清单及证据}}
- 当前候选：{{commit/tree、暂存/未暂存/未跟踪文件快照；不能仅填 HEAD}}
- 审查 snapshot 摘要：{{audit-code-review.snapshot 的摘要；与本版 JSON 绑定同一候选}}
- 完整 diff / 文件清单：{{固化证据链接及 sha256；包含新增、修改、删除、重命名、构建/依赖/资源}}
- 功能清单 / 分配 / SPEC 依据：{{global feature inventory、父子 scope、冻结 SPEC/tasks 的固化链接}}
- 二方库 / 目标已有能力依据：{{目录、provider owner、版本、需求映射及 fidelity 证据}}
- 完备性：{{complete 或 incomplete；缺少起点、未知改动来源、未归属文件等须列入第 8 节}}

## 2. 模块汇总

| 根模块 / 父 MO | 子模块 / owner | 功能点 ID / 名称 | CHG-ID 清单 | 代码修改路径数（去重） | 直接 / 下游影响范围 | 本次无修改时的依据 |
| --- | --- | --- | --- | --- | --- | --- |
| {{Mxxx / parent-mo-Mxxx}} | {{Mxxx / owner}} | {{功能清单 ID / 名称}} | {{CHG-001…或无}} | {{n}} | {{模块/入口/平台/消费者}} | {{复用既有实现、未实现等真实原因；有修改填不适用}} |

Cover every registered leaf. Aggregate parent modules only. Count shared files once per owner and link consumers through impact mappings.

## 3. 功能点与实现追溯

| 功能点 ID / 名称 | 子模块 / scope | REQ / 冻结 TASK | 行为变化与迁移结果 | UI / Logic / Adhesive / Resource | CHG-ID | CASE-ID / PATH-ID（含所属模块） | SPEC / fidelity 依据 |
| --- | --- | --- | --- | --- | --- | --- | --- |
| {{既有功能 ID / 名称}} | {{Mxxx / 范围}} | {{REQ / TASK}} | {{新增迁移、适配、重构、删除冗余、保持既有行为、未实现}} | {{涉及维度；不适用项给依据}} | {{关联修改；无修改则说明复用来源}} | {{Mxxx:CASE / PATH；无已定义用例则明确缺口}} | {{固化链接及摘要}} |

Derive features from the global inventory and assigned scope. Preserve many-to-many relations between features, changes and cases. Include reuse without edits and all missing implementations and coverage.

## 4. 逐文件代码修改清单

| CHG-ID | owner / 关联功能 / TASK | 修改类型 | 修改前原始路径 | 修改后目标路径 | 符号 / 行段 | 修改内容与原因 | 修改前 → 后摘要 | diff / 修改前后快照证据 |
| --- | --- | --- | --- | --- | --- | --- | --- | --- |
| {{CHG-001}} | {{Mxxx / feature / TASK}} | {{add / modify / delete / rename}} | {{绝对路径；新增为不适用}} | {{绝对路径；删除为不适用}} | {{类/函数/配置键/资源；二进制注明}} | {{具体调整及必要性}} | {{before-sha → after-sha；不存在的一侧为不适用}} | {{固化链接及 sha256}} |

Account for sources, tests, builds, dependencies, locks, assets, configuration and generated files. Keep both paths on rename. Link archived evidence, including the original snapshot for deletions. Never use live files as permanent evidence.

**本轮已有工作区修改、未纳入迁移的改动及归属不明项**：{{逐路径列出来源/排除理由/证据；归属不明提交人工，不擅自覆盖或归功于本轮}}。

## 5. 影响范围与复用 / 公共能力

| CHG-ID / 能力 ID | 直接影响（入口/接口/状态/数据/资源/平台） | 提供方 owner / 版本 | 实际消费者 / 下游模块 | 二方库复用、适配或公共提取决策 | 生产接线 / 冗余清理证据 | 影响分析及回归范围依据 |
| --- | --- | --- | --- | --- | --- | --- |
| {{CHG / capability 或不适用}} | {{具体影响}} | {{TARGET/外部库/唯一 owner 与旧→新版本}} | {{模块及调用链}} | {{reuse / adapt / reference / new / 提取；理由}} | {{依赖、DI、调用入口及已删除冗余的证据}} | {{调用/依赖边、fidelity 差异、受影响 PATH}} |

Record unchanged library versions and usage separately. Count shared abstractions only with real consumers. Report uncertain impact as a finding. Never silently narrow regression scope.

## 6. 测试用例与测试路径映射

| 所属模块 / CASE-ID / Name | PATH-ID / Name / query | 功能点 / CHG-ID | 测试脚本 / 配置 / 数据证据路径 | ASSERT-ID / 验证目标 | 回归选择及依据 | 已记录状态 / executed / stale | test_run / retest_of / 基线 | 根因 / 结果证据 |
| --- | --- | --- | --- | --- | --- | --- | --- | --- |
| {{Mxxx / CASE / Name}} | {{冻结 PATH / Name / query 或 query 文件}} | {{feature / CHG}} | {{固化脚本、配置及数据引用；无脚本明确未生成，不填密钥}} | {{ASSERT / 预期行为}} | {{Red/Yellow复核、重构影响、共享能力下游或保留有效Green；证据}} | {{green-passed/red-bug/yellow-blocked；真实执行及过期标记}} | {{真实 ID/代码基线；未执行明确无}} | {{非Green/未执行/过期原因、Main回执/日志/截图/录屏/断言链接}} |

Record PATH test IDs separately from script paths. Separate builds from business tests. Preserve invalidated Green evidence as stale and rerun affected cases.

Retest Red and Yellow cases plus every case affected by refactoring, reuse or shared changes. Justify retained Green cases. Record owner and next steps for missing cases, paths or scripts. Never invent IDs or outcomes.

## 7. 清单核对与统计

- 功能点数 / 已关联修改数 / 直接复用无修改数 / 未实现或不明确数：{{去重统计及依据}}
- 新增 / 修改 / 删除 / 重命名文件数：{{与完整 diff 一致；重命名单计一项}}
- 直接影响 / 下游影响模块：{{去重列表}}
- 待复测 CASE/PATH / 保留有效 Green / 缺测或过期数量：{{按所属模块+ID去重；不把 PATH 数当 CASE 数}}
- diff → CHG → 功能/REQ/TASK → CASE/PATH/ASSERT 是否可双向追溯：{{结论与缺口}}
- 未映射功能、文件、修改、用例或消费者：{{明确无，或逐项转第 8 节}}

## 8. 治理发现及后续动作

| CR-ID / 缺口 | 功能 / CHG / CASE / PATH | 根因与证据 | owner / 影响范围 | 下一步 | 对应 Ledger 记录 |
| --- | --- | --- | --- | --- | --- |
| {{稳定 CR-ID 或待澄清项}} | {{关联 ID}} | {{实际根因或尚待诊断；固化链接}} | {{唯一 owner 及消费者}} | {{Fixer/CR重新冻结/Testing/人工/自动化缺测记录}} | {{event / finding / batch 引用}} |

清单用于审查、分派和审计报告。

Do not expand write access, edit SPEC, change test outcomes or start extra full-project tests. Link subsequent revisions and retain old records and failures.

## 埋点补充（条件适用）

Record applicability or justify N/A per module and task. Skip event-specific requirements for N/A. Otherwise map event_id, source and target events, parameters, SDK wiring, consumers and emitted/sdk-dispatched/server-received levels across features, changes and tests. Record causes and evidence for missing, duplicate or incorrect events and observation gaps. See [telemetry-analysis.md](telemetry-analysis.md).
