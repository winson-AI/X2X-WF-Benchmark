# 分片迁移与独立验收

适合跨模块、共享依赖或需要中断恢复的项目。编排器负责路由、工作包、冻结、证据校验和状态转换。宿主分配角色，执行双端、生成代码并独立复核。启动只需已安装技能和项目资料。

分片路径可声明[逐步动作](action-evidence.md)和[独立探针](observation-sources.md)。验证命令按冻结范围逐条重放。使用 [delivery-review](delivery-review.md) 只读复核当前材料，补证仍走正式验证及审计流程。

## 安装架构

```mermaid
flowchart TD
    A[用户需求和双端配置] --> R[编排入口与知识路由]
    R --> K{知识技能和索引有效}
    K -->|缺失| I[请求安装授权]
    I -->|已安装| R
    I -->|未授权| X[暂停]
    K -->|有效| S[双端资料与环境]
    S --> D{执行方式}
    D -->|单次运行| P[项目插件与隔离副本]
    D -->|可恢复分片| C[控制器与目标工作副本]
    C --> V{契约适配器}
    V -->|通用| G[双端证据校验]
    V -->|专项| M[平台契约与附加检查]
    C --> J[计划、事件与状态快照]
    G --> E[双端比对与独立审计]
    M --> E
    P --> E
    J -->|恢复| C
```

单次运行使用 [run 协议](protocol.md)，插件由项目提供。分片模式使用相同的[路由和授权](skill-routing.md)，由宿主按工作包调度。两种模式各自保存结果与审计记录。若分片中的检查调用 run，宿主还需核对本轮输入、代码摘要和 evidenceRoot。

## 双端配置

ENTRY 是宿主解析的编排技能目录，PROFILE 为项目 JSON。以下 before 和 after 是相对配置文件的两个独立目录。after 是允许修改的目标工作副本。该配置用于 route 与 slices。执行 check 或 run 还需完整的插件和场景配置。

```json
{
  "source": {"root":"before","framework":"Python"},
  "target": {"root":"after","framework":"Node.js"},
  "sliceAdapter":"generic",
  "routing":{"topics":["contract"]}
}
```

```bash
X="$ENTRY/scripts/x2x.py"
SCRIPTS="$ENTRY/scripts"
python3 -B "$X" route "$PROFILE"
control_slice() { python3 -B "$X" slices --profile "$PROFILE" "$@"; }
```

R 是目标根目录 TARGET 与 route 返回的 artifactPair.directory 拼接后的绝对路径。本例为 `after/.python2nodejs/`。分片控制器使用 Python 3.9+ 和 fcntl 文件锁。运行与验收所需的项目工具、设备与账号由宿主提供。

## 执行流程

配置 [planning](planning.md) 后，通用模式可根据已声明的项目检查生成契约草稿。已有契约按验收项核对用例、源码依据、预期和依赖。工作包随当前验收项给出目标决策与知识引用，按原流程复验并独立审计。

按[覆盖与复测协议](evidence.md)准备源码事实、冻结样本并为验证命令接入 `X2X_EVIDENCE_REQUEST`。同一验收项可包含多条路径，修复时从工作包的 `repairGroups` 读取需要复验的原样本。

路径可按[断言依据](case-quality.md)和[实现追踪](implementation-trace.md)关联源端事实、生产代码与业务结果。多命令测试同一个交付物时声明[构建分组](build-groups.md)，终审须逐组比对审计产物。用 `control_slice retrospect` 查看[场景复盘](scenario-retrospect.md)，统计结果不推进工作流。

```mermaid
flowchart TD
    A[宿主核对源端实测、规格和独立预期] --> B[核对或起草契约，补齐计划和资产]
    B --> C[init 核验规划路径源端基线并冻结派发]
    C --> D{按最新状态选择动作}
    D -->|有就绪分片| E[按写集和依赖实施、自测]
    E --> F[申请整片独立验证并提交结果]
    F -->|通过或可修复| D
    F -->|停滞或超限| G[诊断并审批新策略]
    G --> D
    F -->|外部阻塞| H[先处理独立分片，凭恢复证据重开]
    H --> D
    D -->|全部分片通过| I[申请合并后全量复验]
    I -->|验证未通过| J[提交验证结果，按失败归属重开或等待恢复]
    J --> D
    I -->|通过| K{独立审计并复核原问题}
    K -->|退回| L[按问题登记并分流]
    L -->|补测| M[审批新增覆盖，保留原路径]
    L -->|修复或补证| D
    M --> D
    L -->|范围或规格变化| N[归档，在新副本重新分析]
    K -->|全部销项| O[提交结果并核验审计，确认 COMPLETE]
    O --> P[只读评估交付与未测项]
    P -->|iterate 重开责任分片及依赖方| D
```

启用 [双端规划](planning.md) 时，`init` 使用 `planning.sourceBaseline` 在实施前验证源端。未启用规划的手工契约仍由宿主核实源端证据。完成后的复测见[评估与迭代](assessment.md)。多步路径的工作包在 `planning.checkpointPlan` 中列出计划检查。通过审批补强同一路径时保留原路径标识和样本，独立采集补充回执。新增观测通道时，先逐项核对已冻结的源端值，再将新通道纳入后续复核。历次回执保留可查，恢复和终验使用最近获批的基线。复核 `sourceHits` 及已绑定的画面、布局与动作状态。原有命中证明不可移除。若评估列出 `iteration.pendingHits`，首次重开用冻结的采集命令重新实测相关路径，沿用原样本和原计划。重采后仍无进展则进入诊断与重新规划。若旧值发生漂移，先查明原因再重新规划。

计划草稿补齐后，使用 `python3 -B "$X" preflight "$PROFILE" --plan "$R/plan.json"` [检查样本和观测规则](field-checks.md)。`init` 和 `revise` 会复核，恢复和复测时重新核验绑定文件。各轮[运行覆盖报告](runtime-coverage.md)只用于查漏。

## Execution rules

1. Run route first. On NEEDS_INSTALL follow the authorization protocol. Verify tools, devices, permissions and roles. Keep both roots disjoint. Use a dedicated writable target copy.
2. Run the source. Gather approved PRDs, designs, cases, call paths, input/output traces and original assets. Freeze OpenSpec and Test Designer expectations before implementation. Never derive the oracle from target code.
3. Supply `migration_contract.json` in R or draft it with generic `planning.checks` with `artifactKind=migration_contract` per the [contract schema](../assets/migration_contract.schema.json). Assign each acceptance to one slice. Trace it to source-relative files with raw SHA-256. Declare dependencies, gates and the command × target matrix. Use exact shlex.join command strings. Use knowledgeTags only for uniquely resolved rule IDs or side:id.
4. Run plan once. Validate the resulting contract. Fill the draft per [freeze protocol](governance.md). Require a distinct testDesigner, paths and immutable test assets. Run init once to freeze route, profile, evidence, contract, plan and shards.
5. Pass the current --expected-revision on mutations. Refresh REV on each dispatch. Assign only the current workPacket to the [implementer](../../x2x-target-implementer/SKILL.md). Respect taskWaves and exclusiveResources. Run author checks and write the [ledger](../assets/implementation_ledger.schema.json) with `artifactKind=implementation_ledger` and actual target-relative file hashes and symbols.
6. Request validation. Have an independent [validator](../../x2x-test-validator/SKILL.md) replay every contracted check using run_validation_check.py with --revision, fresh logs and optional --junit XML. Preserve original receipts in checks. Use [paired capture](../../x2x-visual-aligner/references/evidence.md) for UI. Record API, data, telemetry and visual observations where contracted.
7. Write the [slice result](../assets/slice_validation_result.schema.json) at resultPath. Include `artifactKind=slice_validation_result`, stateRevision, contractRef, sliceId, acceptanceResults, checks and required proofs. Never infer business parity from a build or a screenshot.
8. Request final validation after all slices pass. Re-execute all checks on the merged target. Set `artifactKind=validation_result` and bind [validation_result.json](../assets/validation_result.schema.json) to revision, planSha256 and contractSha256. Have an [independent auditor](../../x2x-migration-auditor/SKILL.md) write audit.json with resultSha256, all taskIds and inventory, reuse and regression evidence. Return findings before applying. Only COMPLETE means accepted.

## 控制命令

命令按阶段分组。每次调用后的状态决定下一步。每次状态变更后从最新派发更新 `REV`，验证结果中的 `stateRevision` 必须对应本次派发。`CHECK_RUN` 为本次唯一检查标识。控制器不会自动执行契约中的任意命令。项目配置中允许联网的知识提供方由 init 在冻结资料时调用。

先准备契约或在通用规划中配置 `checks`。首次启动执行下列步骤。已有派发时按当前工作包继续，中断后用 `control_slice status` 查状态，再按需要用 `control_slice resume` 恢复。

```bash
control_slice plan
python3 -B "$SCRIPTS/validate_migration_artifacts.py" --profile "$PROFILE" --kind contract "$R/migration_contract.json"
# 规格与测试角色核准源端实测，补齐计划、资产和预期
python3 -B "$X" preflight "$PROFILE" --plan "$R/plan.json"
control_slice init --max-attempts 3
```

```bash
control_slice --expected-revision "$REV" request-validation
# 更新 REV 为本次验证派发的修订号，按契约逐条执行，以下展示一条检查
python3 -B "$SCRIPTS/run_validation_check.py" --artifact-root "$R" --cwd "$TARGET" \
  --id "$CHECK_RUN" --acceptance-id "$AID" --acceptance-check-id "$CHECK" \
  --kind integration-test --target "$PLATFORM" --phase runtime --revision "$REV" \
  --log "runs/$REV/$CHECK_RUN.log" --output "runs/$REV/$CHECK_RUN.json" -- "$TEST_RUNNER" "$TEST_SUITE"
control_slice --expected-revision "$REV" verify-current --result "$RESULT_PATH"
```

```bash
control_slice --expected-revision "$REV" request-final-validation
# 更新 REV，重新执行全部检查并写入 validation_result.json
```

全量结果未通过时提交实际结果。全量通过时先独立审计。有发现时只执行退回命令，按[问题类别](audit-findings.md)处理。责任分片和相关下游复验后，再次申请全量验证与复审。

```bash
control_slice --expected-revision "$REV" return-findings --report "$FINDINGS"
```

提交实际失败结果或已通过独立审计的全量结果时执行下列命令。曾经退回的问题必须在通过的审计中逐项销项。以控制器返回状态判断下一步。

```bash
control_slice --expected-revision "$REV" apply-final-result --result "$R/validation_result.json"
control_slice retrospect
```

| 返回状态 | 宿主下一步 |
|---|---|
| WORK_READY | 读取当前工作包，仅实施已派发的任务。 |
| SLICE_VALIDATION_REQUIRED | 由独立验证者复验整片并提交 `verify-current`。 |
| NEEDS_REPLAN | 按[诊断](../../x2x-migration-diagnostician/references/slices.md)区分重试耗尽、补测和范围变化。新策略用 `replan`，受审补测用 `revise --change`，规格或范围变化在新副本重新分析。 |
| WAITING_EXTERNAL | 核实外部条件，确有选项时请求[决策](../../x2x-migration-escalation/references/slices.md)。凭新证据执行 `resume-external`，按范围指定 `--slice` 或 `--final`。 |
| FINAL_READY | 针对合并后的完整工作副本申请全量回归。 |
| FINAL_VALIDATION_REQUIRED | 执行全量复验。通过后独立审计，按结果选择退回或提交。 |
| YIELDED / RECOVERED | 以最新修订号恢复，按控制状态核对进度。 |
| COMPLETE | 复核当前证据，报告覆盖、代码变更、已批准差异与剩余风险。 |

## 状态恢复与适配器

`events/` 记录状态变化，`frozen/` 保存冻结记录。recover 能重建控制状态、工作包和已归档契约。生产源码和原始证据需要独立保存。角色接口见[产物职责](canonical-artifacts.md)、[循环协议](loop-protocol.md)和[宿主适配](runtime-adapters.md)。

Use the generic schemas unless the project explicitly selects `sliceAdapter=mobile` and satisfies the [specialized adapter contract](../adapters/mobile/README.md). Never mix schemas, histories, roots or audit receipts. Keep project paths stable during recovery. Start a new target copy when frozen inputs change. Never reset a broken journal automatically.

## 逐步验收与交付

命令可按[运行会话](runtime-session.md)提交执行全程的原始回执。沿用同一冻结计划核对[视觉与布局](fidelity-checks.md)及[连续业务窗口](path-windows.md)。按[独立复审](audit-findings.md)处理退回。用 [assess --profile](assessment.md) 汇总范围、执行状态、证据时效与后续处理。

### 补齐源端取证

当 [联合评估](assessment.md) 允许 `iterate` 且未要求变更计划时，控制器检查未命中的源端事实、缺少调用参数或副作用的记录，以及有匹配用例但缺少分支命中的路径。仅对相关路径用冻结的适配器和原样本重新实测。只有目标端待补证时沿用源端基线。

在 `engineering.sourceExtensions` 中核对追加回执。每次补采都必须保留此前已测得的值、源端命中和动作帧。原始 `sourceBaselines` 保持不变。按派发结果复验受影响分片和依赖，再完成终审。若原问题没有进展，按报告补强检查或重新规划。

## 分项恢复外部条件

终验同时出现失败和阻塞时，按 `reopenQueue` 修复，另查 `finalBlockers` 中的验收项与责任分片。修复完成后仍有阻塞则等待外部条件，不能直接请求终验。分片自身的外部条件见 `externalBlockers`。

在 WAITING_EXTERNAL 时用 `resume-external` 指定 `--slice` 或 `--final`，用 `--evidence` 提供具体恢复依据。仅有 PASS 等状态文本无效。存在多个待恢复项时，用 `--acceptance-id` 逐项指定。共享同一依据可重复该参数。部分恢复后其余项继续等待。通过 `status` 中的 `blockedBySlice` 和 `finalBlockers` 核对剩余项。修订计划时保留阻塞，`can-finalize` 在仍有终验阻塞时返回 WAITING_EXTERNAL。恢复记录只解除相应阻塞，不增加实现重试次数。按原条件重放所有已恢复项，再进行全量验证和独审。

评估入口对交付副本工作。调用后控制器会重新核对目标代码及原始验证证据。即使建议模式下允许外评不可用，原生验收所依赖的文件也必须保持不变。

启用[附加测量](optional-evaluation.md)后，工作包列出受影响路径和剩余差异。最终验证引入的新失败也需要按相同目标复测并重新终审。
