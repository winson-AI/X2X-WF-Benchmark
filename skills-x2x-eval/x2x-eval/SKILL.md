---
name: x2x-eval
description: 评估两个实现之间的 UI 还原度、功能迁移完整性、行为等价性、埋点一致性、代码质量与性能。适用于跨框架迁移、重构验收、版本对比和离线证据复核。先按用户意图确认评估范围，按需采集证据，使用内置 HTML 模板生成并校验报告。
---

# 双端还原度评估

`source` 表示定义基线的实现，`target` 表示待核验的实现。以用户给出的对应关系为准。两端可以采用相同或不同技术栈，也可以是同一项目的两个版本。不要根据目录名、语言、设备或文件格式推断迁移方向。

## 1. 先明确用户评估意图

在准备环境、采集或计分之前，先从用户原话识别要回答的问题。使用下列命令做分类，参数替换为用户的实际请求。

```bash
python3 scripts/eval_intent_router.py --intent "评估模块迁移效果"
```

- 用户已明确指定范围时直接采用。已提供的结构化范围可直接使用，示例配置中的默认值不能代表用户选择。
- 返回 `needsConfirmation=true`（`ambiguous` 或 `assumed`）时，停在分类阶段，向用户询问「本次要评 UI 还原度、功能还原度、代码质量与性能，还是综合评估（含三个维度）？」仅给出项目路径、模块名或“评估迁移效果”不足以选择范围。不得根据目录名推断，也不得将建议值当成确认。
- 将原话写入 `run.intent`，将选定范围写入 `run.evaluationScope`。发生澄清时，再把用户实际选择的范围写入 `run.confirmedScope`。如果明确意图与配置冲突，先纠正配置。禁止把原话改写为“综合评估”来通过检查。

### 核对输入

1. 明确比较对象、版本、业务边界和验收目标。只在缺失信息会影响基线、执行范围或判定时询问用户。
2. 读取用户提供的配置和证据清单。需要新配置时从 [配置示例](config/eval-config.example.json) 复制到独立工作目录，替换路径和状态，按[配置契约](config/eval-config.schema.md)补充对应维度。禁止直接将占位值作为证据。
3. 核对 `run.id`、`run.outputRoot`、`run.evaluationScope`、`ends`、`dataContract`、`stateMatrix`。每端独立声明项目路径、展示名称、输入字段、组件范围、采集方式和回执协议。输出与项目源码分开。
4. 评估指定模块的源码时，先按项目约定或已确认的模块映射，在 `ends.target.requiredFiles` 中列出能识别该模块的入口、实现文件或文件模式。不要使用整个仓库的通配符，或把同名示例当作业务实现。无法确定交付位置时先核实映射，不能用猜测的目录判定缺失。
5. 已有证据可直接复核。需要新增证据时才调用[外部工具](references/external-inputs.md)。设备、启动命令、探针、部署产物和请求协议由调用方提供。只在授权的评估副本中操作，禁止为提高分数改业务实现。

## 2. 按范围选择执行路径和 HTML 模板

| 范围 | 评估内容 | 模板 | 交付 |
|---|---|---|---|
| `ui` | 组件映射、同数据渲染、布局与像素、交互前后状态 | [UI](assets/ui_report_template.html) | `report-ui.html` |
| `functional` | 功能点、用例、埋点和对应证据 | [功能](assets/functional_report_template.html) | `report-functional.html` |
| `code-quality` | 两端代码质量和可观测的性能指标 | [质量](assets/code_quality_report_template.html) | `report-code-quality.html` |
| `full` | 上述三项与汇总 | 上述三套和[汇总](assets/dashboard_template.html) | 三份明细和 `report.html` |

按[环境依赖清单](dependencies.yaml)核对所选步骤需要的工具、Python 包和外部输入。在技能根目录使用以下命令。将配置路径换成当前任务的实际路径。

```bash
python3 scripts/eval_intent_router.py --config eval-config.json --phase plan
python3 scripts/preflight.py --config eval-config.json --inputs-only --stage offline --json
```

第一条命令输出[阶段计划](references/eval-intent-routing.md)，不会执行采集。只有计划通过才按选中范围执行下列对应章节。核对 `plan.templates` 中的模板、生成阶段与输出路径。两条命令都会检查已声明的目标交付物。R9 阻塞时披露缺失路径和当前版本，停止采集、计分与验收。仅离线复核已有证据时可省略交付物声明，并标明未核验当前源码。根据实际步骤选择相应预检，环境与证据仍需单独核验。需要编排时使用[轮次执行器](references/round-runner.md)。

## 3. UI 评估

按照 [UI 评估流程](references/ui-evaluation.md) 执行。

正式迁移使用 [必需评估协议](references/cross-skill-handoff.md) 逐路径返回差异，不依赖迁移包运行。收到附加目标时，按[附加测量入口](references/metric-plan.md#附加测量入口)先运行 `scripts/evaluation_adapter.py --describe`，再独立复测。以源端定义状态、步骤和指标。分别核对初始、动作后和指定步骤，低色彩页面须复核双端可见证据。保留双端各自的运行身份及缺证项，将逐项诊断交回控制器安排补证或修复复验。

新增取证时，先根据评估要求确定状态、操作、视口和证据通道，生成[采集请求](references/capture-hook.md)。用 `eval_driver.py --config eval-config.json --plan` 核对设备与操作，随后由同包的 `x2x-capture` 或已配置的自定义 Hook 负责环境准备和采集。仅在获授权的设备与应用副本上执行。既有证据复核跳过 Hook。采集成功后仍需核验绑定、渲染及可比性。

双端资源独立、互不影响且无需等待源端生成输入时，可按[双端并行与补采](references/capture-hook.md#双端并行与补采)设置 `capture.parallelEnds=true`。中断时先运行 `eval_driver.py --config "$CFG" --recovery-plan`，保留完整配对和所有失败原件。仅对允许单独复测的缺证状态安排新采样。

1. **确定分母**。收集两端组件、组合、页面、交互行为、影响范围与代码锚。记录拆分、合并、内联、缺失和允许差异。用 `ui_analysis_gate.py` 检查[分析摘要](references/ui-analysis-precondition.md)。
2. **确定可比条件**。核对[改动边界](references/ui-comparison-boundaries.md)、[同源数据](references/data-contract.md)、[视口和起点](references/start-alignment.md)。组件、组合、页面分别计算。上下文依赖导致无法隔离时按[升层规则](references/unit-escalation-triggers.md)记录原因。
3. **取得证据**。上游已交付双端证据时按[跨技能交付契约](references/cross-skill-handoff.md)核验并导入，使用返回的评估目录。带有冻结指标计划时按[三维指标对账](references/metric-plan.md)复测并保留缺测原因。按[行为分类](references/interaction-behavior-taxonomy.md)选择截图、树、事件、视频或日志。需要实拍时使用[采集准备](references/live-capture-preparation.md)。证据必须绑定相同状态与输入。缺少运行时证据时只能交付静态诊断。引导、分页、轮播和往返交互要预先列出实际手势，按[交互录屏协议](references/capture-hook.md#引导与翻页)录制双端全过程。逐页往返，单独验证入口按钮。多步分页预先标定双端共用的标题区域。单对录屏使用同一录制方式，短片缺帧时两端一起切换并复采。
4. **先核验再计分**。运行 `comparability_gate.py`、`render_fidelity.py`，核对[可计分条件](references/comparability-gate.md)和[渲染与交互证据](references/render-fidelity-and-interaction-sample-gates.md)。低色彩页面可预先指定 [pageChecks](references/comparability-gate.md#pagechecks)，核对两端截图可见结构及 OCR 或节点文字，保留原色数阈值。不可比项保留分母，记录 N/A 及原因。
5. **生成报告**。按[指标定义](references/methodology.md)调用适用的像素、结构、时序、交互指标与 `ui_scores.py`。涉及录屏时先运行 `video_metrics.py`，在报告 B.3.2 复核双端视频、逐步变化及页面顺序。没有可用时间线时交互过程留为 N/A。要求模块级静态与动态合成时，采集前登记[模块评分权重和交互页清单](references/module-ui.md)，按页等权并披露覆盖率。第 6 节统一调用 `build_report_ui.py`，生成后用 `eval_claim_gate.py` 检查声明与回执是否一致。诊断裁剪见[差异区域](references/diff-bbox-crop.md)。

### 覆盖不足或分数异常时

- 先按[起点校准与受控状态](references/start-alignment.md)区分采集失败、输入不同、页面职责不同和可见差异。逐项给出缺证原因和复核办法。不得降低判定阈值、删除状态或拿其他页替代。
- 默认按[视频评分 v2](references/video-channel-transient-protocol.md)计分。先验证源端，再判断目标端。分页源端漏翻或起点不同需复采，目标端漏翻和顺序错误按计划步数扣分。仅有画面变化时披露未核实落点。编码帧数和时长只用于检查采集质量。
- 每次复采单独留档。优先用同一份证据按两个版本复算，明确分数变化来自规则还是实现。禁止跨版本混算、择高分或将 UI 诊断当作功能验收。

## 4. 功能评估

先完成协议要求的独立源端抽取和冻结。仅在源端版本、文件、输入、协议与分母未变且契约允许时，核验摘要后沿用源端清单和图谱。目标变更后重新核验受影响的证据与判定。安排额外的完整盲复判前，先确认候选通过必要回放并已备齐实测材料。不得沿用旧目标投票，不得减少协议要求的轮次和抽检。

1. **基线**。在独立复判前逐类执行[冻结前身份检查](references/feature-identity.md#冻结前检查)，复核相同标题下的不同前置条件和预期。按[语义规范](references/semantic-caliber.md)和[抽取规范](references/extraction-caliber.md)枚举功能点、用例、埋点。检查[图谱契约](references/code-graph-contract.md)、[身份和枚举收敛](references/feature-identity.md)。扫描器不支持当前语言时使用外部清单，披露未覆盖范围。
2. **核验**。逐项追踪入口、调用、状态变化、输出和可达性，给出文件位置或运行时证据。Java、Kotlin 和 Kotlin 脚本支持 `file:line`、行区间与逗号分隔的多处位置。按[迁移评估](references/migration-parity.md)保留完整、部分、缺失、平台专属、待确认等状态。平台专属必须有范围声明和依据。
3. **计量**。按[测量契约](references/measurement-contract.md)锁定公式、分母和证据。严格验收需要[独立复判与共同核心映射](references/rejudge-and-crosswalk.md)、[可靠性检查](references/reliability-acceptance.md)和[指标台账](references/metric-ledger.md)。比较多次结果前先检查[可复现性](references/stability-and-reproducibility.md)。
4. **交付**。备好 FP、TC、TRK 清单，第 6 节统一调用 `functional_migration_eval.py` 计量并输出[功能报告](references/functional-report-spec.md)。可选[静态对齐流程](references/static-alignment-pipeline.md)只在项目满足输入契约时使用。无完成用例时保留阻塞和待判数量，行为等价率记为 N/A，不得宣称行为等价或验收通过。

当范围内确实没有业务埋点时，保留检索范围、来源及零字节 TRK 清单。按[零埋点诊断](references/measurement-contract.md#零埋点诊断)单独出具诊断。禁止补造埋点、自动切换已冻结的模式，或用诊断替代严格验收。缺文件、清单未完成、抽取失败均按缺证处理。

## 5. 代码质量与性能

按[代码质量指标](references/code-quality-metrics.md)分别运行 `code_quality_metrics.py`，有性能回执时补充 `perf_baseline.py`，由 `build_report_code_quality.py` 汇总。工具不可用或平台能力受限时，明确披露未测项。

扫描独立快照时核对回执中的 `projectRoot`，必要时显式指定[代码质量项目根](references/code-quality-metrics.md#扫描根目录)。性能采集使用同一候选与同一入口，分别披露冷启动和页面首个可见帧的观测范围。

## 6. 统一生成并交付 HTML 报告

任一明细生成失败时，其他独立明细仍会尝试生成。仅交付回执中本轮 `GENERATED` 的明细，并标明未完成的维度。汇总保持 `BLOCKED`，禁止用目录内旧报告补齐。

准备好所选维度的数据后，只运行一次以下入口。它复核计划，按[报告模式](references/report-modes.md)调用内置模板生成器并自动执行交付检查。不会重新启动设备、采集或扫描。已通过轮次执行器生成全部报告时，只需用 `--phase verify` 复核。

```bash
python3 scripts/eval_intent_router.py --config eval-config.json --phase report
```

- 默认在 `run.outputRoot` 的父目录输出。单项只交付相应明细。综合先生成三份明细，再生成 `report.html`，保留四份文件的相对位置。核对 `receipts/eval-intent-report.json` 内的生成状态、模板及文件摘要，以及 `receipts/eval-intent-verify.json` 中的检查结果。
- **最终交付必须使用对应的模板 HTML**。不要另写独立 HTML、临时生成器或用聊天摘要替换模板。可在答复中附结论、报告入口和证据目录。生成失败时说明失败阶段和缺失输入，修复后重跑。交付检查阻塞时只可披露已生成的诊断及限制，不得宣称验收通过。

如需独立复核已生成的报告，运行以下命令。

```bash
python3 scripts/eval_intent_router.py --config eval-config.json --phase verify
```

各维度独立呈现。列出已验证数量、未验证数量、排除依据、阻塞原因和证据路径。不得把诊断分转换为验收分，也不得用默认值补齐缺失测量。详见[交付要求](references/honest-delivery.md)和[异常处理](references/pitfalls.md)。
