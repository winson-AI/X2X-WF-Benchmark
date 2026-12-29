# X2X 运行与配置指南

在[规划阶段](x2x-migration/x2x-migration-orchestrator/references/planning.md)先确认可重复执行的范围和复位条件，再设置 policy.sourceSamples。若要求同一目标构建多次通过，用 policy.targetSamples 和 policy.finalSamples 指定次数，按[采集协议](x2x-migration/x2x-migration-orchestrator/references/protocol.md)复位并重新取证。按[工程指标策略](x2x-migration/x2x-migration-orchestrator/references/fidelity-checks.md)声明 metricPolicy 和目标修复假设，复验时同时对照上轮、已保留构建和冻结的源端样本。

启用 interactive 后逐帧核对源端初始状态、中间控件和最终页面。按 sourceMetricGaps 回查对应动作与组件，补齐映射或采集证据后重新对账。评估时先确认采样完整性，在相同采样次数下检查 regressedStates 与 newFailures。若初始画面改善但交互后退化，回查对应动作的源端原件和源码，调整目标组件，重新构建、预览并复验整条路径。

冻结前将工程或页面目标落实到每条适用用例的 [acceptanceGoals](x2x-migration/x2x-migration-orchestrator/references/fidelity-checks.md)。从 repairTargets 查看各状态的超限量与源码候选。按 preview.repairReview 对账，优先定位退化状态及未映射差异。遇到 REPAIR_AND_REMEASURE，先回查已确认的超限原件，修复后在同一新构建上完整补采。按[指标趋势](x2x-migration/x2x-migration-orchestrator/references/assessment.md)复核构建和退化，再决定继续修复或重新规划。读取评估中的 `engineering.metricCoverage`，优先核实缺测和退化，按受影响分片复测。逐项核对本轮源码及构建后，仍须检查项目交付结论。

## 先确定迁移范围

将需求交给 [x2x-migration-orchestrator](x2x-migration/x2x-migration-orchestrator/SKILL.md)。可直接给出如下指令。

> 将源工程的搜索功能迁往目标工程。优先使用现有 PRD、用例、交互稿和功能清单。核查空结果、分页、失败和重试，复用原图标、文案与请求参数。先运行源端，冻结规格和测试，再生成目标代码。比较两端同一输入下的结果，最多迭代三轮，列出未测项。

1. 给每项行为分配稳定 ID，关联需求、用例、源码位置和排除理由。已有资料优先复核。由分析者提取普通文档中的需求，记录原文位置和冲突，保留独立的验收依据。
2. 盘点目标工程。迁移范围内以源端为准，更新与源端不一致的目标行为。对目标独有能力逐项验证。空目录或骨架需要建项和构建方案，增量迁移需标明复用点、受保护文件、调用方和存量回归。两端分别选择工具、设备和数据。
3. 为每个场景声明输入、动作、通道和预期。参见[逻辑用例](tests/fixtures/price/docs/cases.json)与[界面用例](tests/fixtures/counter/docs/cases.json)。按[协议](x2x-migration/x2x-migration-orchestrator/references/protocol.md)配置项目命令、权限和产物，核对[运行与采集条件](x2x-migration/x2x-migration-orchestrator/references/runtime.md)。
4. 业务资料放入 `inputs`，框架规则、私有索引和快照放入 `knowledge` 或按[知识路由](x2x-migration/x2x-migration-orchestrator/references/skill-routing.md)选用。关键文件固定摘要，技术知识用于选择实现方案，业务判定须回到需求和源端实测。

先看 `scopeStatus`。清单不完整时，补充工程分析依据。未覆盖入口按 `entryCandidates` 补全样本和源端预期。

规划时核对 `unmappedEntries` 和 `checkpointPlan`。前者列出没有对应样本或获批排除依据的源端入口，后者列出单步和多步交互缺少的检查和双端采集需求。结合[双端规划](x2x-migration/x2x-migration-orchestrator/references/planning.md)确认范围，再按[联合评估](x2x-migration/x2x-migration-orchestrator/references/assessment.md)补强原路径。相同问题持续存在时先诊断，再决定是否追加检查或重新规划。

为执行检查声明端侧适配器与知识引用。按实际运行窗口取得系统状态栏高度，冻结应用视口与双端偏移，参见[内容区采集协议](x2x-migration/x2x-migration-orchestrator/references/fidelity-checks.md)。对照失败轮的源端实现、结构、差异范围与调用修复目标组件，重建并复验原样本和关联用例。

## 从源端行为追到交付

1. 核对 `scopeAudit`、`riskScenarios` 和 `effectChecks`。核对 `analysisGaps`、`inputDomains` 和 `dataLinks`，用同一输入验证前置条件和内层分支。分支预测连续冲突时按原风险追加纠偏并保留历史。数据依赖与源端实测冲突时重新核对规划。其他语言或动态行为可用 `planning.sourceConditions` 和 `planning.sourceEffects` 补充经复核的源码位置和取证要求。
   遇到 `unresolved` 时按位置和原因补齐条件链，包括只触发过单侧结果的判断。采集实际运行、动作、状态和构建身份，核对轨迹与外层观测是否属于同一执行。
2. 在源端实测后冻结预期。目标端已有实现与源端不一致时更新目标实现。按逻辑字段复核每步前后状态，逐次核对调用入参、返回值及写入结果。把有先后依赖的业务事实列入 `planning.causalGroups`，从源端实测获取相对顺序。独立并发任务无需绑定。
3. 对照 `scope.behaviorCoverage` 和 `scope.effectCoverage`。例如退款返回正确但余额未采集时，按 `iteration.pendingEffects` 的业务键和 `calls` 中尚未核实的调用序号补采。检查 `iteration.pendingBehavior` 中的 `needsSource`，分片复验时核对追加的源端回执。实测确认目标余额错误时修复目标实现，再用原输入复验。
4. 失败时按 `recovery` 检查策略与剩余次数。补测转为 `PASS` 且联合评估为 `REVIEW` 时检查 `repairBudget`。有未关闭的调用差异时沿用原预算，耗尽后重新规划。按 `iterationProgress` 复核原问题是否解决。若出现 `branch-conflict`，先核对原始命中和规划假设，再按[条件纠偏规则](x2x-migration/x2x-migration-orchestrator/references/planning.md)补充 `planning.branchCorrections`。

## 已安装技能的用法

以宿主解析出的编排技能目录运行 `python3 "$ENTRY/scripts/x2x.py" route "$PROFILE"`。收到 NEEDS_INSTALL 时，按[安装流程](x2x-migration/x2x-migration-orchestrator/references/skill-routing.md)展示安装来源和目标，获授权后安装并重新路由。已安装但索引损坏时先修复安装或更正技能路径。

## 双端理解与迁移规划

先把 `ENTRY` 设为编排技能目录，`PROFILE` 设为项目配置的绝对路径。按所需产物选择命令。

| 命令（均接在 `python3 -B "$ENTRY/scripts/x2x.py"` 后） | 产物和下一步 |
|---|---|
| `event-path "$RECORD" --plan "$PLAN" --coverage "$COVERAGE"` | 按[源端 DOM 事件与相邻帧](x2x-migration/x2x-migration-orchestrator/references/event-path.md)生成路径草案并对账已有任务。省略两个可选参数时只生成草案。核对映射和时间容差后按审批流程补入用例。 |
| `plan "$PROFILE" --out "$DRAFT"` | 在配置与双端工程以外的新目录生成 `planning.json`、`cases.json`，有用例或草案时同时生成 OpenSpec 草稿。省略 `--out` 可只看标准输出。 |
| `explore "$PROFILE" --out "$SAMPLE"` | 缺少业务预期时独立采集源端，复核草稿及依据，正式冻结前重新实测。 |
| `slices --profile "$PROFILE" plan` | 只用于分片。在目标工作副本的方向目录核对已有契约，通用模式也可按 `planning.checks` 生成契约，再补齐计划、写集、责任人和测试资产。 |
| `slices --profile "$PROFILE" init` | 启用双端规划时，先配置 `planning.sourceBaseline`。逐条实测源端并与规格、用例核对，冻结后按首次派发执行。 |

预览允许省略 `planning`。要让正式流程使用[双端规划](x2x-migration/x2x-migration-orchestrator/references/planning.md)，需在配置中声明它，并把核实后的需求与用例写回输入。只改导出的草稿不会影响后续运行。单次模式预检后直接使用 `run`，由运行器实测源端并核对独立预期，通过后冻结。

## 从源码核对用例

用 `python3 -B "$ENTRY/scripts/x2x.py" preflight "$PROFILE"` 检查[外部输入与边界](x2x-migration/x2x-migration-orchestrator/references/scenario-inputs.md)和[两端观测能力](x2x-migration/x2x-migration-orchestrator/references/field-checks.md)。分片加 `--plan "$PLAN"`。按[运行覆盖报告](x2x-migration/x2x-migration-orchestrator/references/runtime-coverage.md)补查多状态入口、业务触发和路由。修复布局时可先做[局部视觉试调](x2x-migration/x2x-visual-aligner/references/visual-preview.md)，随后重新构建并完成正式复测。

在工程配置中声明 [sourceCoverage](x2x-migration/x2x-source-analyst/references/coverage.md) 后，先运行 `python3 -B "$ENTRY/scripts/x2x.py" coverage "$PROFILE" --discover`。核对遗漏的入口和操作，再补全场景或分片任务。按[双端证据与复测协议](x2x-migration/x2x-migration-orchestrator/references/evidence.md)为相关路径配置输入、交互树和业务探针。没有实际观测时保留未验证状态。

## 已安装技能的分片模式

编排技能目录下的 [slices.md](x2x-migration/x2x-migration-orchestrator/references/slices.md) 包含双端配置、控制命令、工作包和回执格式。执行端以宿主提供的 ENTRY 和项目 PROFILE 为准。选择独立、可写的目标工作副本，用绝对路径可在任意目录启动。

```bash
python3 -B "$ENTRY/scripts/x2x.py" route "$PROFILE"
python3 -B "$ENTRY/scripts/x2x.py" slices --profile "$PROFILE" plan
```

## 过程文件位置

`run --workspace` 按双端短名自动分组，为每次运行创建新目录。通过 route 查看 artifactPair，运行后从 runRoot 定位文件。使用 --out 可直接指定单次运行目录。详情见[目录契约](x2x-migration/x2x-migration-orchestrator/references/artifacts.md)。

## 试跑与排查

在包根目录执行。check 只检查配置、文件、能力声明和命令入口。run 才会执行插件。运行器会在配置目录和双端输入树之外创建新的输出目录。

```bash
G=x2x-migration/x2x-migration-orchestrator
D=$(mktemp -d)
run_example() {
  profile=$(python3 -B examples/adapters/prepare.py "$1" "$D/input-$1") &&
  python3 -B "$G/scripts/x2x.py" route "$profile" &&
  python3 -B "$G/scripts/x2x.py" check "$profile" &&
  python3 -B "$G/scripts/x2x.py" run "$profile" --out "$D/$1"
}
run_example price
cat "$D/price/attempt-01/gaps.json"
cat "$D/price/target/price.js"
cat "$D/price/result.json"
```

逻辑示例先复用存量实现。超额优惠场景中，目标端错误地抵扣了 60 分运费。第二轮按源表达式和本地映射重写，再执行全部三例并独立复核。可把 maxAttempts 改为 1 观察 NEEDS_REPLAN。

## 浏览器示例与自动降级

[控件配置](tests/fixtures/counter/profile.json) 默认启用 auto。Node 负责构建和代码分析。优先使用命令行 Playwright，可通过 X2X_ENGINE 和 X2X_BROWSER 指定引擎和可执行文件。仅在导航前的模块加载或浏览器启动失败时自动请求 Computer Use 内置浏览器接管，切换后重新采集双端。业务断言失败仍按原路径处理。

建议在支持 Computer Use 的宿主中直接发出以下指令。

> 用 X2X 运行数量按钮示例，按自动模式验证双端。如果出现 X2X_BROWSER_REQUEST，按浏览器验证协议处理每次请求，直到运行器完成独立审计。报告实际使用的浏览器、降级原因及证据路径。

[宿主操作步骤和流程图](x2x-migration/x2x-migration-orchestrator/references/browser-verification.md)说明如何响应请求。独立终端没有内置浏览器工具，需有宿主同时处理请求，或配置 browser.fallback 命令。未收到证据时该示例会在 180 秒后返回 BLOCKED。只想测试命令行时将模式设为 cli。沿用上面的函数执行。

```bash
run_example counter
cat "$D/counter/result.json"
R="$D/counter"
if [ -f "$R/fallback.json" ]; then R="$R/computer-use"; fi
ls "$R/baseline/source/cases/count"
ls "$R/attempt-01/target/cases/count"
```

通过时核对 before、after 的 PNG 或 JPEG、DOM 和 response.json。预期轨迹为 1 → 2 → 3。截图只覆盖指定视口，离线回归不能替代真实浏览器实测。切换后按 `result.json` 中的 `evidenceRoot` 定位有效证据。

## 运行与复验

跨框架采集用 [domKnowledge](x2x-migration/x2x-migration-orchestrator/references/skill-routing.md) 分别绑定两端知识。按源端 `domInventory` 核实组件映射，按 `domReview` 补齐遗漏，再以相同动作复测。

普通 PNG 截图按实际尺寸和文件内容校验。使用 JPEG、交错 PNG 或像素级检查时需安装 Pillow。需要控制双端初态和清理时配置[运行会话](x2x-migration/x2x-migration-orchestrator/references/runtime-session.md)。录屏与动态状态依赖适配器。冻结前声明[区域、帧和组件](x2x-migration/x2x-migration-orchestrator/references/fidelity-checks.md)及[连续业务触发](x2x-migration/x2x-migration-orchestrator/references/path-windows.md)。审计退回后按[原条件复测与复审](x2x-migration/x2x-migration-orchestrator/references/audit-findings.md)逐条销项。

## 读取结果

下表为单次运行产物。分片按目标工作副本下的 `artifactPair.directory` 查阅工作包、冻结材料和事件记录。

| 位置 | 用途 |
|---|---|
| inputs.json、baseline/、analysis-source/ | 文件摘要、源端实际执行、场景采集与源码定位 |
| openspec/changes/migration/、test-design.json、freeze.json | 规格、任务、验收清单、用例及冻结摘要 |
| attempt-NN/ | 生成策略、映射、目标构建与实测、差异、诊断或审计。每个钩子保留请求、响应与标准错误 |
| target/、result.json | 候选代码与最终结论。通过后按变更清单评审和合入 |
| planning.json、source-coverage.json | 按配置生成的规划与源码覆盖记录 |
| delivery.json | 单次运行通过后的证据清单。丢失时需复核，不能据此推断当前仍然有效 |

交付前执行下列只读命令之一，按[复核结果](x2x-migration/x2x-migration-orchestrator/references/delivery-review.md)区分历史验收状态和当前可核实的证据。

```bash
python3 -B "$ENTRY/scripts/x2x.py" delivery-review "$RUN_ROOT"
python3 -B "$ENTRY/scripts/x2x.py" slices --profile "$PROFILE" delivery-review
```

PASS 仅覆盖当前用例。BLOCKED 先处理环境、证据或基线问题。NEEDS_DECISION 仅在配置 ask 且资料与实测冲突时返回，宿主可展示冲突。NEEDS_REPLAN 需要改变方案或补充证据。修订后使用新目录重跑，保留旧证据。配置检查和创建目录前的错误见标准错误。

运行[联合评估](x2x-migration/x2x-migration-orchestrator/references/assessment.md)生成中文报告、可追溯的结构化结果及待人工复核的经验。单次与分片分别使用以下命令，输出目录应各自独立。

```bash
python3 -B "$ENTRY/scripts/x2x.py" assess "$RUN_ROOT" --out "$RUN_REPORT"
python3 -B "$ENTRY/scripts/x2x.py" assess --profile "$PROFILE" --out "$SLICE_REPORT"
```

交付前对照生产台账和只读复用文件。单独的构建或安装结果列入工程检查，业务功能需有对应断言。查看 `delivery-review` 返回的证据状态，查询成功只说明命令执行完毕。`assess` 在证据为 `CURRENT` 时返回 0。需要按项目交付条件把关时，追加 `--require-ready` 并检查 `projectDelivery`、运行时遗漏项和存量回归。先看 `assessment.md` 的范围、缺口与未测项，再从 `assessment.json` 的 `paths` 回查原件和 `nextActions` 建议。两条命令都不会推进控制器。即使当前证据有效，也要单独核对源码覆盖、运行时新入口及存量回归。

采集前按端核验 DOM 指南及所需能力，采集后核对原始树和动作帧摘要。按源端实际内容和状态指定组合组件成员，检查结构复验任务及三维结果。未采到的区域保留复核项，不能据目标端现状缩减源端范围。

混合技术栈先检查知识作用范围和执行探针，再采集源端业务身份。复用渲染位置不能证明业务对象一致。接续时核对补充前后的知识摘要与影响路径，复验原始源端基准、目标实现及关联测试。

## 真实工程复验

[执行与验收契约](x2x-migration/x2x-migration-orchestrator/references/live-verification.md)说明如何绑定双端设备与构建、审查源端局部渲染波动、按动作检查业务集合，并在源码复验时保护已恢复的业务行为。

## 实机预览和迭代

按[真实设备协议](x2x-migration/x2x-migration-orchestrator/references/protocol.md#真实设备的稳定采集与控制器修复)设置 liveExecution。先用源端多次运行确认业务节点和画面稳定，再用 traceBuilds 核对源码、产物、安装与前台应用。metricRepairs 仅适用于已明确允许的目标文本编辑。检查原路径以及所有受影响路径的复测和退化结果后再交付。

检查 metric-feedback.json 时，先看 complete 与 regressions，再看 effective。单次改善不能替代同构建重复采样。候选耗尽后，按 recovery.json 的实际剩余次数安排复核。

## 必需评估

按源端实际执行区分入口、状态和绘制位置。需要业务耗时时使用隔离探针并核实功能对照。多文件候选必须绑定同一基准和失败证据，整组验证及恢复，重试沿用既有预算。

优先确认源端节点归属和测量条件。用分项时间线区分业务退化和采集波动，按最差样本核对候选。交付前重放从首次修复到终态的补丁链。

先区分源端动态内容、工具采集开销和业务响应。按冻结规则和实际观测定位差异。单次流程可通过受控提案插件动态生成补丁，修改后重新构建并复验。恢复旧候选仍须重新验收。

先核对源端状态、数据和选择器，再确认各轮实际执行的样本数量。连续变化区域仅作为补采线索。分别报告动作是否执行、业务状态是否改变、视频能否测量。修复前核对失败样本及其候选源码，复验后按[交付证据复核](x2x-migration/x2x-migration-orchestrator/references/delivery-review.md)确认历史证据仍然可用。

参阅[动态基准与局部效果](x2x-migration/x2x-migration-orchestrator/references/live-verification.md)，用 dynamicContent、liveExecution.conditions 和 localEffects 分别冻结数据来源、稳定采集条件及动作前后效果。

先运行 preflight 检查双端观测与评估能力，再按需为附加目标选择 advisory 或 optimize。按源端范围核对每轮必测维度、未覆盖动作和缺证项。检查每个失败目标的源码映射、安装摘要和同一构建的最差样本。详见[必需评估与迁移复验](x2x-migration/x2x-migration-orchestrator/references/optional-evaluation.md)。

动态内容需要先验证归因，输入法与焦点需要按源端状态等待。应用内多次采样和端到端检查点分别判定。多文件候选恢复后重新执行父版本，再按当前差异切换策略。配置及证据要求见[真实执行手册](x2x-migration/x2x-migration-orchestrator/references/live-verification.md)。

业务响应按最差配对复核，绝对差超限且源端更慢时须先复核源端。策略试验被拒绝后，查看恢复版本的构建与样本回执。即便重测改善，原评估要求的复核仍需完成。
