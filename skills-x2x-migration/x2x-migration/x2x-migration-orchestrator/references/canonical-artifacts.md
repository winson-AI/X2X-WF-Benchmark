# 权威产物与写入职责

表中列出每项产物的写入者、用途和覆盖限制。

| 产物 | 写入者 | 内容 | Override rules |
|---|---|---|---|
| `migration_contract.json` | `x2x-source-analyst` | 源码范围、目标能力快照、界面与行为、平台路线、分片与验收项 | Reject SPEC, UI tree or parity Markdown/JSON. |
| `implementation_ledger.json` | `x2x-target-implementer` | 验收与代码映射、平台实现、生产接线、测试和分片检查 | Reject Migration report or role verdict. |
| `validation_result.json` | `x2x-test-validator` | 独立静态、运行、构建、测试与平台证据及最终状态 | Reject Migrator status, validation prose or a controller status. |

All live under the task-private `<target>/<pair>/` root. References inside artifacts should be relative to that root unless the field explicitly identifies source or target source evidence.

## Control-plane ownership

控制文件记录调度状态，三份权威记录保存迁移事实。

| 产物 | 写入者 | 内容 | Override rules |
|---|---|---|---|
| `execution_state.json` | `migration_loop.py` | 进度、活跃分片、尝试次数、阻塞、外部恢复记录、重开队列和最终状态 | Reject Chat, runtime Goal, scheduler state or ledger inference. |
| `work_packet.json` | `migration_loop.py` | 按阶段区分实现范围和只读验证范围 | Reject Implementer-selected horizontal batches. |
| `slice-validation-results/*.json` | `x2x-test-validator` in slice mode | 绑定 stateRevision 的单个分片独立结论 | Reject Migrator self-verdict or final-project result. |

Only `migration_loop.py` advances or reopens slices. Reject a work packet or slice result when its
`stateRevision` is stale. Keep one active slice and write control artifacts atomically.

`work_packet.knowledgeRefs` is a deterministic projection of reviewed `knowledgeTags` already
attached to the active contract behavior/slice. It is advisory context, not a fourth fact source,
and cannot change acceptance ownership, required checks or platform capability decisions.

Validate the canonical artifact before publishing derived reports. Regenerate any report that conflicts with the canonical facts. Never edit the canonical artifact to match a report.

An explicitly authorized platform dependency fixture remains within these three facts: `migration_contract.json` owns the `accepted_fixture` decision and impact, `implementation_ledger.json` owns its `dependencyDecisionId` binding, and `validation_result.json` owns the visible `acceptedDifferences` plus `notEvaluatedChecks`. No separate fixture report is authoritative.

An incremental source-derived migration seam uses the same ownership model without pretending production parity: `migration_contract.json` attaches `migrationFallback` to the proven blocked dependency and limits the renderable acceptance ids, `implementation_ledger.json` records `source_derived_fallback` plus `productionReadiness: blocked_by_dependency`, and `validation_result.json` publishes matching `migrationFallbacks` evidence with a non-PASS status. The unavailable production adapter remains blocked and replaceable at the declared boundary.

Bind each platform decision to its production implementation, target files and independent runtime checks. Never accept a declaration alone.

`PARTIAL` remains a ledger/final-validation fact and never means that a bounded full-project
migration completed. A host interruption is `YIELDED`; repeated code-owned failure is
`NEEDS_REPLAN`; proven external inability is `WAITING_EXTERNAL`; only final independent PASS and a clean audit
produces `COMPLETE`.
