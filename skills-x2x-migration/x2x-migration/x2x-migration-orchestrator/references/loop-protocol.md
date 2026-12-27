# 跨运行时迁移循环

状态和工作包连接分片实现、复验、修复与恢复。

## 目录

1. 执行控制和迁移事实
2. 分片间调度
3. 分片内实现与验证
4. 状态转换
5. 重试与阻塞策略
6. 最终验证分派
7. 交付报告

## 1. 执行控制和迁移事实

Keep migration facts separate from execution control.

迁移事实

- `migration_contract.json`: immutable source-backed scope, slice DAG, acceptance ownership and gates.
- `implementation_ledger.json`: provisional production mappings and executed implementation evidence.
- `validation_result.json`: final independent project verdict.

执行控制

- `execution_state.json`: durable cursor and state machine.
- `work_packet.json`: the only slice/acceptance set an implementer may mutate.
- `slice-validation-results/*.json`: independent slice closure decisions.

Never infer the active slice from ledger status. Never change contract facts to make control
state advance.

## 2. 分片间调度

```mermaid
flowchart TD
    R[恢复当前执行状态] --> S{依赖已满足}
    S -->|是| W[派发分片执行与独立验证]
    S -->|否| B[保留阻塞，检查其他分片]
    B --> R
    W -->|通过| D{所有分片已完成}
    W -->|退回| R
    D -->|否| R
    D -->|是| F[全量验证与审计]
    F -->|发现问题| O[重开责任分片及下游]
    O --> R
    F -->|通过| C[完成]
```

Treat `migrationTopology.orderedSliceIds` as a deterministic tie-breaker, not permission to
skip unsatisfied dependencies. Keep one active slice. If an externally blocked slice prevents a
dependent slice, continue every independent ready slice before reporting `WAITING_EXTERNAL`.

## 3. 分片内实现与验证

Implement only the active acceptance IDs. Load its knowledgeRefs and bind requiredChecks to the check × target matrix. Run focused gates and record real ledger mappings before requesting independent verification.

```mermaid
flowchart TD
    W[读取工作包] --> T[实施与自测]
    T --> L[写入实现台账]
    L --> V[只读复验整片]
    V -->|通过| A[关闭分片]
    V -->|失败| R{允许继续修复}
    R -->|是| T
    R -->|否| D[诊断与重新规划]
    V -->|阻塞| E[记录外部条件与证据]
```

The implementer cannot approve its own slice. The validator is read-only. A successful compile or
package is necessary when contracted but cannot prove UI, behavior, data or navigation parity.
Knowledge references cannot add acceptance items or replace contract/runtime evidence.

The slice result uses the same normalized command receipts as final validation. Acceptance results
refer to receipt ids through `checkIds`; they do not introduce a second evidence-id namespace.
`verify-current` independently checks receipt scope, execution, target, raw-log hash and contract
matrix closure. Scoped `proofs` are required only for behavior, UI, layout or platform subjects;
their oracle and required targets remain authoritative only in the contract.

For a UI proof, `coverageRefs` exactly equals the contract-derived structural closure
(`screen:`, `surface:` and `node:`) for its subject. Bindings and resources are verified
independently from current target code and packaged resources; they are not runtime coverage
tokens. The referenced successful `ui-structure`/`ui-runtime` raw log must contain:

```text
X2X_UI_COVERAGE {"subjectId":"<id>","coverageRefs":["screen:<id>","node:<id>"]}
```

The check that emits the record must inspect target structure or runtime semantics. A shell launch,
an echoed contract payload, or a production `*UiRegistry`/`*UiRef` that re-registers contract ids is
not UI evidence.

## 4. 状态转换

Slice transitions:

```text
not_started -> ready -> in_progress -> validating -> implemented
                                      |          |
                                      |          -> externally_blocked
                                      -> in_progress
                                      -> needs_replan
```

Workflow transitions:

```text
running -> yielded -> running
running -> needs_replan -> running
running -> waiting_external
waiting_external -> running          # resume one externally blocked slice
waiting_external -> final_ready      # retry environment-only final validation
running -> final_ready -> final_validating -> complete
final_validating -> running  # final rejection reopens owner slices
```

`partial` is a ledger implementation fact, not a stable slice state or a successful workflow
terminal. Runtime interruption produces `yielded` plus a resume command.

## 5. 重试与阻塞策略

分片按失败样本和责任范围追踪重试。工作包的 `repairGroups[].paths[]` 保留原输入摘要、失败归因与处理动作。使用同一 `maxAttemptsPerFailure` 上限，分开检查以下计数。

- `attempts` 记录实现失败。`retryCounts` 分别记录源端补采、目标端补采、测试、数据和复核等失败。同一路径已测出的差异与缺证按各自责任计数，同一轮同一责任只计一次。真实外部阻塞按恢复流程处理。
- 全量验证退回后，局部通过仍保留原样本与全量复验义务。切换责任端、暂停或恢复不会清空原计数。
- 触及上限进入 `NEEDS_REPLAN`，复核失败证据并提交有实质区别的策略。只更新已诊断范围内耗尽的预算，继续处理其余待复验路径。

Attempt exhaustion is not an external blocker and never completes the migration.

Use `externally_blocked` only when all unresolved acceptance items:

- depend on a prerequisite outside code owned by the migration task;
- name executed failure evidence or an unavailable command and why;
- name an unblock condition and exact resume command;
- leave every independent acceptance item implemented.

Examples include missing SDK artifacts, credentials, device access or an unavailable required
service. Unimplemented code, build defects, task difficulty, context limits and budget exhaustion
are not external blockers.

When the prerequisite becomes available, do not edit `execution_state.json`. Record fresh proof and
reopen only the affected scope:

```text
python3 "$ENTRY/scripts/x2x.py" slices --profile "$PROFILE" \
  --expected-revision "$REV" resume-external --slice <slice-id> --evidence <proof>

python3 "$ENTRY/scripts/x2x.py" slices --profile "$PROFILE" \
  --expected-revision "$REV" resume-external --final --evidence <proof>
```

The slice form emits a remediation `WORK_READY` packet for the formerly blocked acceptance ids.
The final form returns to `FINAL_READY`; request and rerun the entire independent final validation.
Neither transition treats the supplied proof as PASS—the normal implementation and validation
gates must execute again. `externalResumeHistory` retains the assertion and state revision trail.

## 6. 最终验证分派

Permit `request-final-validation` only when every slice is `implemented`. Persist
`final_ready -> final_validating`, run a fresh full-project validator, and audit any PASS before applying it. A
final PASS requires the final result to contain PASS for every contract acceptance item.

On final FAIL or PARTIAL with code-owned failures:

1. map each failed acceptance id to its owner slice;
2. reopen that slice;
3. invalidate already-implemented transitive dependents;
4. issue a remediation packet;
5. rerun slice closure and final validation.

On environment-only BLOCKED, retain implemented code and report `WAITING_EXTERNAL` with the
unexecuted evidence and resume commands. After the prerequisite changes, use
`resume-external --final`, request final validation again and collect fresh evidence. Never report
`COMPLETE`.

独立审计发现问题时提交 `return-findings`，按[问题类别](audit-findings.md)分流。测试遗漏须受审补测，规格或范围变化需重新分析冻结。保留原问题，完成全量回归与逐项独立复审后再提交通过结果。

## 7. 交付报告

Report one of:

- `COMPLETE`: all slices implemented and independent final PASS with a clean audit.
- `WAITING_EXTERNAL`: no independent work remains and every unresolved proof has external evidence.
- `NEEDS_REPLAN`: retry limits or open findings require a new strategy, reviewed coverage or scope analysis.
- `YIELDED`: the host stopped this invocation; include the durable resume command.
- `INVALID_STATE`: contract hash, ownership, revision or transition invariants failed.

Include slice coverage, acceptance coverage, required-target results, external blockers and the
resume command. Do not use phrases equivalent to "migration complete" for non-COMPLETE states.

使用[联合评估](assessment.md)区分历史结论、当前有效证据和未核实范围。报告中的建议需由宿主按最新状态执行。
