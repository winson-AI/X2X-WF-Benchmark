# 平台能力映射

源端系统依赖与目标端生产接口通过实际能力和版本证据对应。

Use this reference when the SDD contains source browser, operating-system,
framework-runtime, or host SDK dependencies. Resolve every production-reachable
dependency against target project evidence and authoritative target knowledge.
Do not create a separate mapping artifact; record the result in the affected
implementation-ledger entries.

## Dispositions

- **Direct target capability:** Preserve the source semantics with a documented
  target API or component. Use `REUSE` when the target already has the proven
  capability; otherwise use `CREATE`.
- **Adapter:** Preserve the source contract behind a target-local wrapper or
  service. Use `EXTEND` for an existing compatible boundary or `CREATE` for a
  new one.
- **Approved adaptation:** Use `ADAPT` only when a matching target-profile rule
  or recorded user decision authorizes the semantic change. Record the
  deviation and its observable impact.
- **Blocked:** Use `BLOCKED` when required target knowledge, platform support,
  account capability, permission, or configuration is unavailable and no
  approved adaptation exists.

Do not add an `UNUSED` ledger entry. Production reachability belongs to Analyze;
if a dependency appears in the SDD, Implement must resolve it or report that the
SDD contains an evidenced analysis defect.

## Evidence

For each disposition, record the source requirement, concrete target API or
adapter, target-project implementation references, decision-relevant knowledge,
failure behavior, and any runtime or account prerequisite. API existence alone
does not prove that the current account, domain, permission, or runtime can use
it.

## Reuse across runnable flows

Identify the target project's shared request, navigation and host-lifecycle
boundaries before generating each page. Extend those adapters when their contracts
match instead of generating independent page-local substitutes. Test payloads,
return values and failure behavior at the adapter boundary with existing local
infrastructure; retain live runtime prerequisites as pending evidence.

A frozen dataset supports UI replay and state-branch testing. It does not prove
that production services, host events, authentication or navigation work. Keep
fixture injection separate from production wiring, and record which checks cover
each. Missing host support blocks dependent behaviors while independent UI work
can proceed under source-backed behavior requirement references.
