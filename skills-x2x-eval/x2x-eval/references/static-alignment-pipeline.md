# 从零严格评估流水线（static-alignment · acceptance + block）

> 适用：给定一套**存量工程**与**目标工程**，在不复用任何既有评估数据的前提下，
> 一轮产出可复核的功能还原度结论。执行器：
> `scripts/static_alignment_round.py`（编排）、`scripts/static_alignment.py`（抽取/契约）、
> `scripts/alignment_instruments.py`（三通道证据仪器）。
> 三者均带 `--self-test`（编排器以实际轮次的 gate/selfCheck 作为端到端自检）。

---

## 1. 适用条件

固定项目范围、代码版本与枚举单位。静态分析只证明代码级对齐。必须区分规则敏感性分析和独立盲判，保留原始证据及判定依据。

## 2. 阶段与产物

```
E1 census           symbol_census.py（双端）              gates/census-{source,target}.jsonl
E2 inventory        functional_inventory.py               functional/inventory.json
代码图谱契约        code_graph_contract.py（双端）         gates/code-graph-{source,target}.json
三视角枚举          static_alignment.views_of/contract_rows + enumeration_gate.py
                                                          strict/enum/*
交集排除审计        functional_semantics.exclusion_audit  strict/enum/exclusion-audit.json
K=3 盲判定          strict/rounds/r{1,2,3}/*.full.jsonl + pass-meta-*.json
预注册协议          measurement_lock.py protocol init     strict/protocol.json
基线锁              measurement_lock.py build             strict/measurement.lock.baseline.json
轮内复判            intra_round_rejudge.py               strict/rejudge/report.json
证据补全/身份       feature_identity.py + snapshot/verify strict/feature-contract.jsonl
枚举收敛            enumeration_gate.py                  strict/enumeration-gate.json
终锁                measurement_lock.py build             strict/measurement.lock.json
抽取门禁 C1–C17     eval_extraction_gate.py check         strict/extraction-gate.json
P3 严格评估         functional_migration_eval.py          functional/migration-eval.json
可靠性裁决          reliability_check（P3 内 + 单独落盘）  strict/reliability-check.json
边界诊断（只读）    boundary_diagnostics.py               strict/boundary-diagnostics.json
复现核对            repro_check.py                       strict/reproducibility-check.json
报告                report-functional.html（验收口径）     根目录
```

**输出目录必须不存在**；已存在直接退出，防止覆盖既有证据。所有分母、判定、证据、
身份、枚举都由本轮重新计算，不读取任何既有评估目录。

## 3. 显式断言（替代 gating）

`static_alignment.build_tc_explicit()` 为每个判定单元生成一条或多条用例：

| 用例族 | 判定依据 | 证据 |
| --- | --- | --- |
| `TC-{module}-A**` | 对应 FP 的功能语义状态（symbol + wiring） | FP 的 `targetEvidence` |
| `TC-ROUTE-***` | 目标端路由是否存在 | inventory 路由锚点 |
| `TC-NET-***` | 接口 id 是否出现在请求层/目标源码 | `file:line token` |
| `TC-EVT-***` | 事件处理器/绑定是否存在（按 pass 宽严） | `file:line token` |
| `TC-TRK-***` | 埋点三通道合成状态 | literal/callsite/params 证据 |

约束：

- 每条 TC 的 `fps` 必须非空且可解析（C1/C4）；埋点用例挂到其所在组件/模块的 FP，
  找不到父级时挂到最近的祖先目录对应 FP，不伪造跨模块引用；
- 目标端缺失证据时只能给 `fail`，不得用源端锚点回填目标端 `target` 字段；
- **身份字段与判定字段分离**：`note` 只写与 pass 策略无关的说明，pass/policy/状态细节放
  `detail`；`symbolId`、`anchors`、`sourceEvidence` 取源端稳定锚点。原因是复判的
  "代表行"按首个同值 pass 选取，若身份字段里混入 `status`/`targetEvidence`，同一条用例
  会因 strict→`none`、balanced→`part` 得到不同 `featureKey`，跨 ID 编排复算时表现为
  伪漂移（判定其实没变）。

### 3.1 FP 功能语义判定（符号 + 接线 + 行为锚）

FP 判定单元由 `functional_semantics.py` 从源码结构与代码图谱重建，不再以文件/目录
同构作为迁移依据。判定单元：

| `kind` | 来源 | 说明 |
| --- | --- | --- |
| `page` | 顶层页面入口 | 身份 = 路由；目标端存在同路由即 `full` |
| `page-capability` | 页面内生命周期 / 用户可见交互方法 | 身份 = 符号 + 行为锚，作用域限本页 |
| `component` | 组件声明（含组件文件内子组件、默认导出组件） | 身份 = 归一化符号名 + 真实接线 |
| `hook` | `src/hooks/use*.ts` 导出的函数 | 身份 = 函数名 + 调用接线 |
| `request` | `src/request/*.ts` 导出的函数 | 身份 = 函数名 + 调用接线 |
| `util` / `common` | 工具 / 公共桥接函数 | 只收函数声明；常量/配置对象不建 FP |

证据通道（互不共享聚合结果）：

1. **semantic**：目标端是否存在语义等价声明。名称按 camelCase/分隔符拆词，剔除结构词
   后比较名称与通用类型词。缺少显式名称时，目录名仅作候选身份，仍须提供接线证据。
2. **wiring**：声明是否真实接线——文件 import/被 import、JSX 使用、`usingComponents`
   注册、同页调用/引用。仅「目标端有同名目录」不构成接线。
3. **behavior**：事件名、埋点标识、functionId、路由等行为锚是否在目标端出现。
   行为锚只在**没有符号命中**时用于发现改名实现（记为 `part`）；符号命中且已接线时，
   不同框架的事件名称可以不同，结合事件语义与调用关系判断。

三种 pass 只在**语义等价阈值**上敏感，接线要求不放宽：

| pass | `full` 条件 | 其余 |
| --- | --- | --- |
| `strict` | 声明存在 + 已接线 + semantic ≥0.99 | 有声明未接线/低等价 → `part` |
| `balanced` | 声明存在 + 已接线 + semantic ≥0.85 | 同上 |
| `lenient` | 声明存在 + 已接线 + semantic ≥0.70 | 同上 |

- 无声明且无行为锚 → `none`。有明确平台专属依据时可单列 `none-platform`。非 `full` 状态保留在分母中。
- 所有结论必须带 `file:line token` 证据（命中声明、接线点或行为锚所在行）。
- 判定不含目录/路径相似度；目录名只在 MiniProgram 组件没有显式声明时作为组件身份，
  且必须再经 import/JSX/`usingComponents` 接线证据确认。

## 4. 三通道埋点仪器

`alignment_instruments.py` 对每条埋点输出三个通道及证据：

| 通道 | 判据 | `ok` | `part` | `miss` |
| --- | --- | --- | --- | --- |
| `literal` | 目标源码是否出现同一标识字面量 | 出现 | — | 未出现 |
| `callsite` | 标识出现处是否伴随 track/report/mta 等调用 | 有调用 | 仅字面量 | 未出现 |
| `params` | 标识出现处是否携带 spm/pageId/eventId 等参数键 | 有参数 | 仅字面量 | 未出现 |

三通道各自独立扫描，不共享聚合结果。`combine_trk()` 按预注册策略合成：

- `strict`：`literal ∧ callsite ∧ params` 才 `ok`，否则 `literal` 有则 `part`，否则 `miss`；
- `balanced`：`literal ∧ callsite` 为 `ok`；
- `lenient`：`literal` 即 `ok`，否则有调用/参数为 `part`。

`target` 只在 `ok/part` 时写目标端证据；`miss` 必须为 `null`，否则证据快照会把
源端路径当目标端锚点并报 `FILE_MISSING`。

## 5. 预注册的可靠性口径

`eval-config.json` 的 `acceptance` 与 `protocol.json` 的 `judge` 必须一致：

```json
{
  "mode": "block",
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

- 既有门槛不变：总体 κ ≥ 0.60、可用边界 κ ≥ 0.50、unresolved ≤ 5%；
- 多数类占比 ≥ 0.85 的分层（κ 悖论）改用 AC1；κ 点估计与 bootstrap CI 仍并列发布；
- 边界值集只含不确定态。`tc.fail` 是可判定负例，不计入边界。
- `boundaryEmptyPolicy=not-applicable`：边界层为空时边界 κ 记 N/A，由总体 κ 裁决；
- `requireKappaCI=true` 时总体 κ 与边界 κ 的 CI 下界同时门禁
  （`overallKappaCILower=0.60`、`kappaCILower=0.50`）；偏斜分层改用 AC1 CI；
- `requireMetricAgreement` 默认关闭：κ 与 AC1 结论不一致时如实披露，不静默择一。

## 6. 独立性声明（必须如实写）

三 pass 的独立性等级：

| 等级 | 含义 | 是否可称"独立复核" |
| --- | --- | --- |
| `independent-evidence` | 不同证据通道（如 literal/callsite/params）各自取证 | 是 |
| `rule-sensitivity` | 同一证据、不同宽严规则 | **否**，只能称判定敏感性 |
| `same-prompt` | 同模型同提示同上下文 | 否，`effectiveK=1` |

本流水线 FP/TC 为 `rule-sensitivity`，埋点为 `three-channel`（合成前）。报告中不得把
`rule-sensitivity` 写成"三次独立人工判定"。

## 7. 通过/失败的判定顺序

1. 任一阶段命令非零退出 → 立即 fail-closed，写 `strict/acceptance-result.json`；
2. 抽取门禁 C1–C17 未通过 → FAIL，不产验收报告；
3. 严格 P3 的 `reliability_check` 为 BLOCK → FAIL；
4. 全部通过 → `status=PASS`，根目录 `report-functional.html` 为验收口径；
5. FAIL 时额外产出诊断口径报告（顶部黄色横幅 + README 声明），**不得作为验收结论**。

## 8. 复现

```bash
cd <skill>/scripts
python3 alignment_instruments.py --self-test
python3 static_alignment.py --self-test
python3 static_alignment_round.py --self-test
python3 boundary_diagnostics.py --self-test
python3 repro_check.py --self-test

# 参数化入口：源/目标、范围、模块映射、模型都从命令行给，不写死在脚本里
python3 static_alignment_round.py \
    --source /path/to/source-app --target /path/to/target-app \
    --source-scope src/pages/a/,src/utils/ \
    --target-scope src/pages/a/,src/utils/ \
    --module-map-source path/to/src-map.json \
    --module-map-target path/to/tgt-map.json \
    --out <不存在的新目录> --round <轮次> \
    --id-order path|reverse|module \
    --pass-policies strict,balanced,lenient \
    --acceptance-config config/acceptance-strict.json
```

同输入、同参数、同 `--id-order` 重跑应得到相同 `lockDigest`、相同 final 集合与相同指标：

```bash
python3 repro_check.py --a <首轮目录> --b <重跑目录>            # 逐字节比 p3
python3 repro_check.py --a <v1> --b <v2> --by featureKey        # 跨 ID 编排比判定
```

`--by featureKey` 按内容身份比较 `status/result`，用于验证"ID 置换不改变判定集合"；
`--by byte` 用于验证同参数复跑逐字节一致。两者都通过，才可声称"可重复且独立收敛"。
`strict/run-command.json` 记录完整 argv 与解析后的 scope/module-map，复核直接照抄。
