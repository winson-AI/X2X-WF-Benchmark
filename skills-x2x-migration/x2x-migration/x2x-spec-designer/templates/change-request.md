# 变更申请 CR {{cr-id}}

- requested_by: {{fixer-or-author-instance}}
- module_id / freeze_id / code_baseline: {{refs}}
- causing_event / diagnosis: {{refs}}
- status: proposed

## Problem / Evidence
{{冻结契约无法满足或有歧义的原因、复现、真实日志}}

## Proposed Change
{{当前→建议行为；REQ/design/tasks/checklist/test-design 的具体定义差异}}

## Impact
{{受影响模块、DAG/锁、CASE/PATH、代码/数据/外部 API 与待作废的证据}}

## Regression / Rollback
{{重跑集合、覆盖保证、回滚步骤；不能靠删除失败路径通过}}

## Decisions
- Spec-Designer impact analysis: pending
- Module-Orchestrator review: pending
- Human decision if semantic/core architecture change: pending
- New revision / manifest / freeze acceptance: pending

Obtain approval before changing semantics covered by the CR. Implementation-only patches may proceed without individual change requests.

## Decision Envelope Classification
- change_class: {{evidence-only|within-envelope|outside-envelope}}
- prior_execution_baseline / proposed_plan_hash: {{hashes}}
- envelope_diff / acceptance_diff: {{具体差异或 none}}
- owner_module_id / owner_role: {{routing}}

由规格设计者修订，编排器复核。使用 [change.json](change.json) 绑定本次提案与候选摘要。原契约、计划及修订记录由控制器存档。