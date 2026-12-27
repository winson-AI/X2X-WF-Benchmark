# 迁移审计口径

## 离散状态

| 状态 | 判定标准 | 可选兼容分值 |
|---|---|---:|
| `not_started` | 没有可识别实现 | 0 |
| `stub_only` | 只有接口、占位、mock 或恒定返回值 | 20 |
| `implemented_unverified` | 主路径代码存在，但缺少足够验证或真实依赖 | 50 |
| `partially_verified` | 部分场景通过，仍有明确行为或验证缺口 | 75 |
| `verified` | 所需行为和风险对应验证均通过 | 100 |
| `blocked_external` | 代码侧已到可证明边界，剩余由外部依赖阻塞 | 0（未验收） |
| `excluded` | 经确认不在本次范围 | 不计入分母 |
| `unknown` | 证据不足，无法判断 | 0（未验收） |

兼容分值只用于已有台账。它与验收通过率含义不同，也无法估算 blocked 或 unknown 条目的实现进度。

## 判定原则

- Report raw status distributions alongside means. Trace actual calls and data delivery beyond file presence.
- Treat type checks and builds as evidence for those checks only.
- Cap items with a stubbed required dependency at `stub_only`.
- Cap happy paths missing failure, recovery or lifecycle evidence at `implemented_unverified` or `partially_verified` as justified.
- Never mark required but unexecuted device behavior as `verified`.
- Identify the external blocker, recovery conditions and evidence of code readiness.

## 验收模式与结构化判定

Default `validation_mode` to `full`. Rate each requirement against all target behaviors regardless of mode.

| 模式 | acceptance_scope | PASSED 的必要条件 |
|---|---|---|
| `full` | `full-behavior` | Require verified P0 and release blockers, all risk-driven integration, runtime and device tests, and no known release blocker. |
| `code-only` | `code-and-build` | Require implemented P0 and release blockers with real dependencies, passing required type, unit, contract, build and artifact checks, and no known blockers within scope. Do not access devices. |

For `code-only`, list skipped runtime and device checks and risks in `unverified_items`. Never claim full behavioral acceptance or mark untested requirements verified. Reuse evidence only if source, artifact and device versions match the baseline.

When a top-level `verdict` is requested, apply mutually exclusive rules in order.

- `FAILED` — Return when the baseline, target contract or item evidence cannot support a reliable audit.
- `NEEDS_MIGRATION_FIX` — Return for actionable code, test or build gaps within mode. Retain concurrent external blockers.
- `BLOCKED` — Return for remaining external, device, environment or human evidence blockers without actionable code gaps. Include missing required device evidence in full mode.
- `PASSED` — Require all criteria for the mode. List outstanding non-P0, nonblocking improvements.

Record `validation_mode`, `acceptance_scope`, per-requirement status and evidence, `unverified_items`, external blockers and any requested `verdict`. Reject unknown modes.

## 汇总

Report counts and percentages by status, P0 blockers, behavioral and verification gaps, external blockers and unknowns.

验收通过率的分子是 verified 数量，分母是范围内需求总数。例如 1 项 verified 和 9 项 blocked_external 的通过率为 10%。

Exclude only confirmed `excluded` items. Include blocked_external and unknown. Return N/A for an empty scope.

Use the fixed score mapping and the same denominator for historical weighting. Label it “兼容分值，非验收通过率”. Document the method. Preserve historical percentages unless backfill is explicitly approved. Never report only an unweighted average across priorities.
