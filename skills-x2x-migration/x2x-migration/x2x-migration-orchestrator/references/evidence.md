# 从源码检查到原样本复测

先按风险选择证据。原有的契约、逻辑断言、整树比较、截图、专项检查、真实测试与独立审计继续生效。静态发现、单帧属性、事件实测分别回答不同问题。

## 哪些检查会实际执行

- 单次运行按冻结场景回放。启用[双端规划](planning.md)的分片路径通过 `plannedCaseId` 绑定规划用例。项目检查命令按请求提交两端的动作和通道观测，控制器据此复算。
- 沿用已有契约、未绑定规划用例的分片，按原检查命令、回执及显式专项规则验收。仅在路径上写入 `actions`、`channels` 或 `expected` 不会自动启用规划用例的观测复算。逐条核对 `X2X_EVIDENCE_REQUEST`、实际断言与返回原件，补测时要确认命令确实执行了新增检查。

| 需要回答的问题 | 配置位置 | 交付依据 |
|---|---|---|
| 场景是否遗漏入口，调试宿主是否删掉关键行为 | 工程的 `sourceCoverage` | [源码事实与遗漏检查](../../x2x-source-analyst/references/coverage.md)中的文件、依赖、事实、归属与裁定 |
| 不同输入是否验证了不同的行为 | 场景或路径的 `assertionBasis` | [预期依据及用例质量](case-quality.md)与双端执行记录 |
| 源码行为实际落在哪段实现 | 场景或路径的 `implementationTrace` | [目标片段与数据流](implementation-trace.md)和对应路径的业务观测 |
| 同一个交付物是否经过完整验证 | 场景或路径的 `buildGroups` | [本轮分端构建摘要](build-groups.md)与独立审计产物 |
| 当前状态中未写入步骤的操作是否还可用 | 场景或路径的 `interactionCoverage` | [双端运行树](../../x2x-visual-aligner/references/evidence.md)中的实际操作宿主、动作和状态 |
| 操作产生了哪些副作用，目的页是否收到参数 | 场景或路径的 `behaviorEvidence` | [业务观测](../../x2x-test-validator/references/behavior-evidence.md)中的探针、事件、到达记录及采集顺序 |
| 修复后是否重测了原失败输入和其他路径 | 场景或路径的 `input` 及冻结计划 | 本轮检查回执、分路径结果和原始记录 |

## 分支、字段与采集身份

在场景或分片路径设置[样本来源和分支条件](scenario-inputs.md)与[字段观测](field-checks.md)。使用 `preflight` 一次查看两端采集缺口和待补边界。配置错误、样本不匹配或缺少必需能力时先处理输入和采集条件。已声明的观测仍需实际执行。使用[跨状态对账](runtime-coverage.md)定位入口、触发与导航结果之间的缺口。

- 单次运行使用 `fieldChecks` 时声明 `tree` 通道，构建插件提供 `buildSha256`。观测请求带 `evidenceContext` 和 `collection.fieldChecks`。仅做字段检查时，在回执的 `fieldContext` 原样返回该上下文并补充本次唯一的 `runId`。同时启用业务事件时可以只提交 `behaviorEvidence` 的同次身份。额外提交的身份必须一致。
- 分片路径的请求中，`fieldChecks.source`、`fieldChecks.target` 各自给出采集规则。按端提供 `build`、`tree` 文件引用及运行身份。前置检查还需 `beforeTree` 文件引用。没有业务事件时仍要提供 `runId`。复测及终审分别重新采集。
- `fieldValues` 可选，提供时必须完整且与本次操作后的树一致。申报冲突按 TEST 补证，初态不符按 DATA 校准。字段同样遵循源端冲突、目标端差异及独立复核流程。

连续操作可用 [actionChecks](action-evidence.md) 约束接收者和中间状态。多个采集器可用 [observationSources](observation-sources.md) 关联同一次执行。两者均按路径选择，保留输入、字段、媒体、业务事件、原样本重验及审计要求。交付后用[证据复核](delivery-review.md)检查原件并定位补证范围。

## 准备范围

`ENTRY` 指向已安装的编排技能目录。配置源码检查后可在整理场景前运行发现命令。它即使发现缺口也会正常返回报告。核对模式发现缺口时返回退出码 2。

```bash
python3 -B "$ENTRY/scripts/x2x.py" coverage "$PROFILE" --discover
python3 -B "$ENTRY/scripts/x2x.py" coverage "$PROFILE"
python3 -B "$ENTRY/scripts/x2x.py" coverage "$PROFILE" --plan "$PLAN"
```

第二条按单次运行的场景核对，第三条按分片任务核对。补全 `factRefs` 和实际操作，逐项核对遗漏和排除依据。单次运行的 `source.files` 应包含扫描到的全部文件。分片的 `plan` 生成 `source-candidates.json`，`init` 和 `revise` 核验契约源文件摘要及每项任务所属验收项的 `sourceEvidenceIds`，冻结 `source-coverage.json`。终审时重新检查。候选场景仍需人工或测试设计角色补齐断言和定位依据。

## 冻结执行输入

下列字段可加入场景或分片的 `paths[]`。示例要求在取消后检查其他可见控件，监测提交请求为零。各项检查按业务需要独立配置。使用交互或业务检查时都要显式给出 `input`。

```json
{
  "input": {"action": "cancel", "item": "book"},
  "interactionCoverage": {"idMap": {"save": "saveItem"}},
  "behaviorEvidence": {"channels": {"submit": 0}, "effects": []}
}
```

将决定结果的参数、初态和可复现的数据选择放入输入或冻结的测试资产。敏感凭据只引用受控环境中的身份。JSON 值的摘要使用 [digest](../scripts/governance.py) 的有序键、紧凑分隔符与 UTF-8 编码，文件摘要取原始字节的 SHA-256。

### 单次运行

- 配置交互检查时启用 `tree` 通道。配置 `behaviorEvidence.capture` 时同时启用 `screenshot` 与 `tree`。普通 UI 的全部必需通道仍要提供。交互映射只用于控件配对，不豁免整树差异。
- 对业务用例，两端的构建钩子在 `evidence` 同级返回 `buildSha256`。观察请求附带 `evidenceContext` 和 `collection`，用例中省略 `expected` 和 `behaviorEvidence`。回执在 `observations` 同级提交实测 `behaviorEvidence`。截图按原始文件取摘要，内联树按 JSON 值取摘要。
- 先核验源端。源端冲突按 `onConflict` 停止或请求决定。取证失败及输入不可比会阻塞。目标端实测差异进入 `gaps.json`，`replays.json` 按原用例保留输入摘要和首次失败轮次。下一轮复跑全量用例。原始回执和媒体保存在各端的 `cases/<用例 ID>/`，控制器的判定单独保存在 `verification/<用例 ID>/`。审计与比较钩子不得改写已采集的文件。

### 分片验证

给路径声明 `input` 就会启用逐样本双端回执。没有显式输入的路径仍按冻结步骤、测试资产和约定命令复验。需要精确核验输入时务必声明它。不同测试方案各用独立路径 ID，可共用检查命令。

1. 使用 [验证执行器](../scripts/run_validation_check.py) 与工作包中的当前 `--revision`。执行器向命令传递环境变量 `X2X_EVIDENCE_REQUEST`，其值为本轮请求文件路径。请求提供 `verificationId`、产物根 `root`、输出文件 `output`、匹配命令的 `paths`。每项包含 `caseId`（路径 ID）、`input`、`inputSha256`、`channels`（业务探针名）、`navigation`、`capture`、`tree`。采集器只接收采集要求，必须从实际执行读取结果。
2. 向 `output` 一次写入以路径 ID 为键的 JSON 对象，每个路径值包含且仅包含 `source` 与 `target`。每端填 `verificationId`、`caseId`、`side`、`consumedInput`。在该端记录唯一 `runId`，业务路径在 `behaviorEvidence` 内记录，若外层同时提供则两者须一致。
3. 所有文件引用都用 `{"path":"相对产物根的路径","sha256":"文件摘要"}`。要求运行树时交付 `tree` JSON 文件引用。业务路径附 `build` 引用和实测 `behaviorEvidence`。要求同次采集时再附 `screenshot` 文件引用，采集记录中的树和截图摘要均取对应文件字节。每端每次采集均须独立落盘，禁止借用另一样本的运行、截图或树。
4. 执行器将逐路径判定写入日志 `X2X_EVIDENCE` 行，保留原命令退出码、原始输出摘要和判定摘要。探针提前退出、缺少输出或未交付完整路径时，保留失败回执并补采。不得在原回执下补写观测并申报通过。验证角色在验收项中关联实际检查 ID。控制器在分片复验与全量终审中重新读取文件、检查范围并重新计算。缺少路径、观测过期、文件被改动或未解决的差异均不能通过。
5. 采集器、构建过程、身份和设备由可信宿主控制。摘要校验只证明文件和记录关联一致。仍需独立核查触发动作、实际装载的构建、探针接入和采集来源。

## 失败归因与修复

| 路由 | 下一步 |
|---|---|
| DATA | 校准两端实际消费的输入、初态与数据选择 |
| SOURCE、REVIEW、MODEL | 对照源端行为、预期和采集记录，按范围提交复核或受审变更 |
| TEST | 补齐探针、运行标识与原始记录，重新执行检查 |
| ENVIRONMENT | 核实设备、服务与权限。满足外部阻塞条件时按阻塞流程恢复 |
| IMPLEMENTATION | 对照差异修复责任任务，重测原样本与同一分片的其他路径 |

`pendingReplays` 记录原计划、路径和输入摘要、首次及最近失败、责任方向与尝试次数。`repairGroups` 按验收项、输入摘要和责任方向组织修复，同组各路径分别复验。命令自身失败且无法逐样本定位时保留相关路径。检查器已定位到具体失败且原命令成功时，只登记失败路径。

计划修订可以补充场景，待复验路径的输入、断言和测试资产必须保留。若原规格有误，先进行独立裁定并按范围重新分析。分片通过后再做合并后的全量检查。终审失败的样本保留到全量通过，分片局部通过不会重置次数。原失败重复出现或预算耗尽时进入 `NEEDS_REPLAN`，提交诊断和不同策略后继续。交付仍要求独立审计通过。
