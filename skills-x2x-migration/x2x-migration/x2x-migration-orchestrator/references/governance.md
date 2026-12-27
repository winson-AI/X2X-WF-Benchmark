# X2X 控制协议

分片模式的控制文件位于目标工程内的 `<target>/<pair>/`。本协议细化[循环协议](loop-protocol.md)，命令行调用方是控制器信任的宿主。

Write only role-owned artifacts. Reserve state changes and dispatch for the controller. Require the host to verify identity, user replies, capture provenance and command environments.

## 冻结计划

`plan` 从契约中为每个验收项生成任务草稿，为每组验收项、检查与目标生成路径草稿。下例展示数据结构。

Never use sample data as real evidence.

```json
{
  "artifactKind": "plan",
  "testDesigner": "designer-02",
  "tasks": [{
    "id": "TASK-search",
    "sliceId": "search",
    "acceptanceId": "acc.retry",
    "requirement": "REQ-8 请求失败后允许重试",
    "scenario": "SCN-2 首次超时，重试后显示新结果",
    "author": "impl-03",
    "dependsOn": [],
    "writeFiles": ["src/Search.ext"],
    "dimensions": {
      "ui": "源错误态 retryButton 绑定 SearchScreen 的 retry",
      "logic": "SearchViewModel.retry 保持查询条件并重发一次",
      "adhesive": "由既有 SearchRepository 注入请求实现",
      "resource": "N/A，使用现有重试按钮文案，已检查 strings.xml"
    }
  }],
  "paths": [{
    "id": "PATH-retry",
    "acceptanceId": "acc.retry",
    "acceptanceCheckId": "check.retry",
    "kind": "integration-test",
    "target": "desktop",
    "steps": ["首次查询返回超时", "点击重试", "响应返回一条记录"],
    "assertion": "保持关键词，重试只发一次请求并呈现一条记录",
    "testIds": [],
    "assets": [],
    "facets": {"api": {"request":"q=book","response":"count=1","errors":"timeout","stateEffects":"error→content"}}
  }]
}
```

- Assign unique task IDs. Limit dependsOn to the same slice. List target-relative test, host and production files in writeFiles. Supply reuseEvidence for reuse without writes. Reject absolute paths, parent traversal, symlinks and control directories.
- Record at least one action and expectation per path. Require stable JUnit testIds and nonempty assets for unit-test. Record work-relative path, sha256 and optional target per asset. For test source, require a target-relative target owned by a task for that acceptance. Copy it unchanged. Store each distinct test asset in its own file.
- Populate applicable facets from source evidence. Use request, response, errors and stateEffects for API, sources, fetchConditions, derivedFields and invalidation for data, event, parameters, trigger and count for analytics, and page, state, coverage and baseline for visuals. Require nonempty strings. Limit coverage to viewport or scroll. Use an empty object when none apply.
- Run init to validate semantics, coverage, dependencies, test matrix and asset hashes. Read `frozen/<planSha256>.json` as authoritative. Treat plan.json as a draft. Archive contracts, plans and diagnoses in frozen/ by raw SHA-256.

## 派发与验证

```mermaid
sequenceDiagram
    participant O as 编排器
    participant M as 实现者
    participant V as 验证者
    participant A as 审计者
    O->>M: 派发序号 N 的实施或修复任务
    M->>O: 实现账本、变更与自测
    O->>V: 派发整个分片的验证工作包
    V->>O: 全量验收项和真实检查回执
    alt 有代码缺陷
        O->>M: 仅失败项的修复任务
    else 所有分片就绪
        O->>V: 重新派发全项目验证
        V->>O: 最终结果
        O->>A: 核验全局改动与遗留问题
        A->>O: 退回问题或签发审计记录
    end
```

Keep one active slice. Serialize tasks sharing files, devices or build units. Declare exclusiveResources as strings, e.g. `["device:device-1","build:shared"]`. Parallelize only disjoint tasks within one taskWaves batch. Wait for all writers before building and serialize shared tools. Enforce OS isolation separately. Forbid validation tasks from editing production and test sources.

Hash declared task files at request-validation, recording null for absent files. Verify required production files and bindings independently. Recollect evidence after baseline changes. Never rewrite receipts to bypass checks. Repair only failed items and formally revalidate the whole slice. Bind receipts to contract check ID and target. Never substitute self-tests.

### JUnit

下例变量见[使用手册](slices.md)。

Substitute the actual build task, repeat --junit per cwd-relative XML file and use a fresh log path per execution.

```bash
python3 -B "$SCRIPTS/run_validation_check.py" \
  --artifact-root "$R" --cwd "$TARGET" --id "$CHECK_RUN" \
  --acceptance-id "$AID" --acceptance-check-id "$CHECK" \
  --kind unit-test --target "$PLATFORM" --phase runtime --revision "$REV" \
  --log "runs/$REV/$CHECK_RUN.log" --output "runs/$REV/$CHECK_RUN.json" \
  --junit "$XML_RELATIVE_PATH" -- "$TEST_RUNNER" "$TEST_SUITE"
```

脚本核验 XML 变更、时间、执行数、失败、跳过及重复标识，同时保存 XML 副本和日志旁的 .junit.json。verify-current 和 apply-final-result 对正向结果复核 revision、日志、XML 哈希和全部冻结测试 ID。

Append the original JSON to checks. Preserve failure logs. Never fabricate a Red outcome when the first self-test passes.

### 双端观测

带 `input` 的测试路径按[双端观测与复测协议](evidence.md)生成逐样本请求和回执。每次变更都要保留 `pendingReplays` 中的原路径，连同新增路径重新验证。涉及下列专项和测试报告时同时提交对应证据。

### 专项实际值

For a positive verdict on paths with facets, submit `observations-r<revision>.json` with revision, contractSha256, planSha256 and paths keyed by exactly the applicable in-scope path IDs. Include checkId from the actual receipt, independently measured actual matching the facets structure and evidence with relative path and sha256. Verify values, links, receipts and hashes. Confirm provenance from devices, tests or paired observations. Never copy design values. Identify the visual baseline and attach the diff report and actual images. Do not infer pixel equivalence from a controller verdict.

## 变更与决策

1. Copy the current contract and frozen plan into candidate.json and candidate-plan.json in the same directory. Record revision, planSha256, contractSha256, reason, evidence, author, independent reviewer, rollback and affected acceptances in the [change template](../../x2x-spec-designer/templates/change.json).
2. Allow reassignment, test refreezing or one production route revision per decisionId. Limit route edits to selectedRoute, alternativesChecked, sdkEvidence and implementationPlan. Never weaken acceptance or runtime checks or change source behavior. Reanalyze platform, scope or semantic changes.
3. Compute candidateSha256 and newPlanSha256 over canonical JSON. Require a real host-verified decision for changed test paths and other approval-sensitive changes. Compute subjectSha256 after removing the decision key from change.json. Run the following from the controller scripts directory.

```bash
python3 -B - "$R" <<'PY'
from pathlib import Path
import sys
from governance import digest, read
root = Path(sys.argv[1])
for name in ("candidate.json", "candidate-plan.json", "change.json"):
    obj = read(root / name)
    if name == "change.json":
        obj.pop("decision", None)
    print(name, digest(obj))
PY
```

Set both candidate digests before hashing the proposal. Require approved status bound to the same revision and proposal. Use revise to check changes and reopen affected slices and downstream dependents. Preserve unrelated results, history and attempt counts. Never treat approval as a pass.

## 诊断与终审

- After repeated failure, bind the [diagnosis](../../x2x-migration-diagnostician/templates/diagnosis.json) to current state and failed acceptances. Require a new strategy and report for replan. Use suspected or unknown for unproven causes.
- Set resultSha256 in the [audit](../../x2x-migration-auditor/templates/audit.json) to the raw validation_result.json hash. Bind inventory, reuse and regression to real evidence with work-relative path and sha256. Exclude anyone who implemented, repaired, designed or authored tests at any stage from the audit.
- Submit return-findings with the three revision fields, auditor and nonempty openFindings. Include id, acceptanceIds, evidence and regression per finding. Never edit code during audit. Submit status=PASS, openFindings=[] and all taskIds only when clear. Require a valid contract, full result and independent audit.

有过退回时按[复审规则](audit-findings.md)在通过的审计中填写 `resolvedFindings`。逐项核实原条件、实际修复人、新证据和回归结果。测试遗漏需证明新路径确实执行了新增检查，单独核对声明字段与实际命令的对应关系。

## 事件与恢复

写入者通过本地文件锁串行提交。事件摘要用于检查一致性，操作者身份由宿主核实。

Pass --expected-revision on every mutation. Reject stale or repeated requests. Append the previous digest and state snapshot to events/ before projecting work packages and state. Use recover to validate event order and hashes and restore the latest projection. Stop on ambiguous history. Never reset automatically. Preserve production sources, test assets and raw evidence on the host.
