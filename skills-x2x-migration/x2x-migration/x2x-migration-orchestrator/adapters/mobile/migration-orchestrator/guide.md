# X2X 移动端适配 · 迁移编排

> 此页是移动端专项适配说明。仅在选用对应适配器时生效。

Coordinate the whole migration as the shared contract owner. Keep host-specific scheduling outside
this skill and keep the durable execution cursor in the target project.

契约 migration_contract.json、实现台账 implementation_ledger.json 和验证结果 validation_result.json 是本次迁移的三份权威记录。

Derive read-only reports from these records. Never substitute a projection or treat PARTIAL as complete.

## X2X dispatch

Read [the X2X control protocol](../../../references/governance.md) before dispatch. Keep this package's
controller, governance.py, schemas and role files together. Resolve the controller and roles from this installation. Resolve all control artifacts under `<target>/.a2k/`. Resolve source and production paths against their respective projects.

```mermaid
flowchart TD
  A[源端分析] --> S[任务规格]
  S --> T[测试设计]
  T --> F[冻结计划]
  F --> W[实现当前工作包]
  W --> V[独立分片验证]
  V -->|退回| D[修复或诊断]
  D -->|代码| W
  D -->|变更已复核| C[重开受影响分片]
  C --> W
  V -->|外部阻塞| E[继续无关工作或等待]
  E -->|新证据| W
  V -->|通过| N{全部分片就绪}
  N -->|否| W
  N -->|是| P[全量验证]
  P -->|失败| C
  P -->|通过| R[独立审计]
  R -->|存在问题| C
  R -->|无问题| Q[应用结果]
```

## Read first

- [Runtime-neutral loop protocol](../../../references/loop-protocol.md)
- [Canonical and control artifacts](../../../references/canonical-artifacts.md)
- [Runtime adapters](../../../references/runtime-adapters.md) only when configuring automatic continuation

## Fact flow

1. Invoke `x2x-source-analyst` read-only to write
   `.a2k/migration_contract.json`.
2. Invoke [spec design](../../../../x2x-spec-designer/references/slices.md) to run plan, then
   [test design](../../../../x2x-test-designer/references/slices.md) to fill the draft. Run init only after both reviews.
3. Repeat the outer slice loop. Invoke `x2x-target-implementer` only with the current
   `work_packet.json`, then invoke `x2x-test-validator` in `slice` mode from a fresh read-only
   context.
4. After every slice is implemented, request final validation, then invoke
   `x2x-test-validator` in `full_project` mode from a fresh read-only context.
5. On PASS first dispatch [global audit](../../../../x2x-migration-auditor/references/slices.md). Submit findings or apply the final result with audit.json. Reopen owner slices on code-owned failure; stop successfully only on
   final PASS.

The platform may route artifacts between isolated node invocations. A runtime Goal, task, hook,
chat or scheduler is only a heartbeat and never owns migration truth.

## Control commands

Use the task-local copy of the shared script when supplied. For local use:

```text
python3 "$SCRIPTS/migration_loop.py" --profile "$PROFILE" plan
python3 "$SCRIPTS/migration_loop.py" --profile "$PROFILE" init
python3 "$SCRIPTS/migration_loop.py" --profile "$PROFILE" recover
python3 "$SCRIPTS/migration_loop.py" --profile "$PROFILE" revise --change <change.json>
python3 "$SCRIPTS/migration_loop.py" --profile "$PROFILE" return-findings --report <findings.json>
python3 "$SCRIPTS/migration_loop.py" --profile "$PROFILE" resume
python3 "$SCRIPTS/migration_loop.py" --profile "$PROFILE" request-validation
python3 "$SCRIPTS/migration_loop.py" --profile "$PROFILE" verify-current --result <slice-result>
python3 "$SCRIPTS/migration_loop.py" --profile "$PROFILE" replan --diagnosis <diagnosis.json> --strategy <materially-different-plan>
python3 "$SCRIPTS/migration_loop.py" --profile "$PROFILE" resume-external --slice <slice-id> --evidence <proof>
python3 "$SCRIPTS/migration_loop.py" --profile "$PROFILE" resume-external --final --evidence <proof>
python3 "$SCRIPTS/migration_loop.py" --profile "$PROFILE" can-finalize
python3 "$SCRIPTS/migration_loop.py" --profile "$PROFILE" request-final-validation
python3 "$SCRIPTS/migration_loop.py" --profile "$PROFILE" apply-final-result --result <validation-result>
python3 "$SCRIPTS/migration_loop.py" --profile "$PROFILE" status
python3 "$SCRIPTS/migration_loop.py" --profile "$PROFILE" retrospect
```

Interpret the machine `result` exactly:

- `PLAN_DRAFT`: hand off to the two designers. `RECOVERED`: call resume.
- `WORK_READY`: run only the named work packet.
- `SLICE_VALIDATION_REQUIRED`: run an independent validator in slice mode.
- `NEEDS_REPLAN`: obtain [diagnosis](../../../../x2x-migration-diagnostician/references/slices.md) and record a materially different strategy; do not call it blocked.
- `WAITING_EXTERNAL`: no independent ready work remains and external evidence is required. For human decisions invoke [escalation](../../../../x2x-migration-escalation/references/slices.md). After
  the prerequisite changes, record proof with `resume-external`; never edit state manually.
- `FINAL_READY`: call `request-final-validation`; do not dispatch the validator yet.
- `FINAL_VALIDATION_REQUIRED`: run or resume full-project validation at the returned result path.
- `COMPLETE`: report migration completion.
- `YIELDED`: resume later from the persisted command.
- `INVALID_STATE`: stop mutation and repair the control boundary.

## Two-level loop invariants

### Outer slice loop

- Keep exactly one active slice.
- Select only a slice whose `dependsOn` slices are implemented.
- Use `migrationTopology.orderedSliceIds` only as the deterministic tie-breaker.
- Do not advance until the independent slice result is APPROVE.
- Continue unrelated ready slices when another slice is externally blocked.
- Permit `request-final-validation` only when every slice is implemented.
- Persist `final_ready -> final_validating` before dispatching the full-project validator.

### Inner implement-validate loop

- Let the work packet, not the implementer, define the active acceptance ids.
- Treat `work_packet.requiredChecks` as the contract-derived check × target matrix for the active
  acceptance set. `requiredCommands` remains an execution hint and never replaces the contract
  oracle or target matrix.
- Route only source-triggered reviewed knowledge through `work_packet.knowledgeRefs`; knowledge is
  advisory and cannot change scope, acceptance ownership or the platform route.
- Run fast static/compile/focused-test checks before independent validation.
- Require provisional production mappings and gate evidence in the ledger before validation.
- On REJECT, issue a remediation packet for the failed acceptance ids and retain the same slice.
- After the same failure signature reaches its attempt cap, enter `NEEDS_REPLAN`; attempt exhaustion
  is not an external blocker and not a successful handoff.
- On runtime interruption, persist `YIELDED`. Never convert interruption or budget exhaustion into
  migration completion.

## Shared assets

Fact schemas and validators:

- [migration contract schema](../assets/migration_contract.schema.json)
- [implementation ledger schema](../assets/implementation_ledger.schema.json)
- [final validation schema](../assets/validation_result.schema.json)
- [semantic artifact validator](../validate_mobile.py)
- [normalized command runner](../../../scripts/run_validation_check.py)

Control schemas and runner:

- [execution state schema](../../../assets/execution_state.schema.json)
- [work packet schema](../../../assets/work_packet.schema.json)
- [slice validation result schema](../../../assets/slice_validation_result.schema.json)
- [migration loop controller](../../../scripts/migration_loop.py)

Run semantic validation at every node boundary. JSON parsing or required-field presence alone is
not a gate.

For UI-bearing acceptances, the slice verifier derives only the observable
screen/surface/node closure for runtime UI evidence. Binding and resource identity are static
production facts: validate them from current target symbols, Compose Resource files/accessors and
consumer APIs. Source drawable XML must be a standalone Android vector with no `@...`/`?...`
attribute references. Never derive resource proof from an app-authored registry or
`X2X_UI_COVERAGE` self-report. An `APPROVE`
UI proof must exactly match the structural closure and an executed `ui-structure` or `ui-runtime`
raw log must contain the same `X2X_UI_COVERAGE` record.

## Ownership and routing

- Analysis owns source scope, target capability facts, slice DAG, acceptance ownership and gates.
- Implementation edits only the target KMP workspace and owns provisional code-to-acceptance
  mappings. It cannot close a slice or choose another one.
- Slice validation is read-only and owns APPROVE/REJECT/BLOCKED for the active slice revision.
- Final validation is read-only and owns the final PASS/FAIL/PARTIAL/BLOCKED fact.
- The control plane alone advances, reopens, invalidates dependents and declares `COMPLETE`.
- Contract, ledger and final result acceptance-id sets must be exactly equal. Every id has one owner
  slice and every PASS closes every typed required check.
- A stale work packet or validation result whose `stateRevision` differs from execution state is
  invalid.
- Required commands run through `run_validation_check.py`; compile PASS requires exact execution
  matrix commands plus hash-backed logs.
- `verify-current` validates the slice evidence itself: each PASS closes every required check ×
  target, referenced receipts are successful and scoped, raw logs exist and match SHA-256, and
  behavior/UI/layout/platform subjects have the required scoped proof. A declared verdict is not
  trusted on its own.
- Validation failures route by acceptance id, owner slice, responsible layer and rerun commands.
  Validators never apply fixes.
- `status` reports mapping counts separately for `not_started`, `partial`, `blocked` and
  `implemented`. Never count untouched mappings as external blockers.

## Production and blocker integrity

- `expect/actual` is a boundary, not proof of a selected production platform route.
- Close every required Harmony capability through
  `platformCapabilityDecisions -> platformImplementations -> platformCapabilityResults`.
- Use only evidenced production routes: `reuse_existing`, verified `kmp_library`, `ohos_capi`,
  `arkts_bridge`, or `hybrid_capi_arkts`.
- Authorize fixtures and source-derived migration fallbacks only through matching contract
  decisions. They never make unavailable production capability appear complete.
- Classify `EXTERNALLY_BLOCKED` only with executed/unavailable external evidence, an unblock
  condition and resume commands. Missing code, build defects, difficulty, context limits and
  attempt/budget exhaustion are not external blockers.
- A workflow with any unresolved external proof may report `WAITING_EXTERNAL`, never `COMPLETE`.
- Final PASS requires a schema-valid `validation_result.json`, zero-exit required checks and PASS
  for every acceptance item.
- Treat the existing effective Harmony bundle name as immutable during migration. Never copy the
  Android application id into `app.json5` or a product override. Signing configuration and release
  identity management stay outside the migration loop.

## Derived reports

Generate SPEC Markdown, UI trees, parity matrices, reports and gap files only as projections of the
fact and control artifacts. A projection cannot override contract, ledger, raw evidence, execution
state or validation results.

## Conditional target references

Read only when the contract requires them:

- [Harmony targets](../../../../x2x-knowledge-manager/knowledge/frameworks/kmp/references/platform-targets.md)
- [Harmony runtime packaging](../../../../x2x-knowledge-manager/knowledge/frameworks/kmp/references/runtime-packaging.md)
- [Target networking compatibility](../../../../x2x-knowledge-manager/knowledge/frameworks/kmp/references/networking-engine-compatibility.md)
- [Harmony system capability routing](../../../../x2x-knowledge-manager/knowledge/frameworks/kmp/references/system-capability-routing.md)

Feature selection and scope binding are platform preflight inputs. Once compiled, their required
facts live only in `migration_contract.json`.

## Conditional migration knowledge

Analysis may attach supported `knowledgeTags` to source-backed behaviors and slices. The control
plane projects only the active slice's tags into `work_packet.knowledgeRefs`, whose absolute paths come from the verified routing snapshot. Implementers and validators load
only those files. Missing unrelated knowledge is not a blocker; a missing file named by the active
packet is `INVALID_STATE`. Knowledge references guide implementation and test design but never
create acceptance criteria or override source, target or Harmony capability evidence.
