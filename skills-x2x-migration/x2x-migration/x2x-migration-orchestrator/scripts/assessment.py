"""从单次交付或分片事件链生成只读联合评估，保留原有独立验收结论。"""
import argparse
import json
from pathlib import Path

import delivery_review
import dom_coverage
import evidence
import effect_checks
import governance as gov
import iteration
import failure_recovery
import acceptance_goals
import metric_closure
import entry_inventory
import scope_audit
import source_execution
import joint_assessment as joint
import reviewed_knowledge
import replay
import target_regression
import scenario_retrospect
import risk_scenarios
from slice_context import Context, active_baselines


def _optional(root, name, default):
    try:
        file = gov.local(root, name)
        return gov.read(file) if file.is_file() else default
    except (OSError, ValueError, RuntimeError):
        # The independent delivery review owns the missing/stale verdict. A
        # damaged diagnostic file must not hide the remaining recovery steps.
        return default


def _intact(root, refs):
    try:
        return bool(refs) and all(gov.sha(gov.local(root, name)) == sha for name, sha in refs.items())
    except (OSError, ValueError, TypeError):
        return False


def _scope(project, coverage):
    scope = project.get("sourceScope", {})
    unknown = scope.get("unverified")
    gaps = [*coverage.get("gaps", []), *project.get("issues", [])]
    status = "GAPS" if gaps else "UNKNOWN"
    if coverage.get("status") == "ACCOUNTED" and not gaps and unknown == []:
        status = "DECLARED_FACTS_ACCOUNTED"
    inspected = set(coverage.get("sources", {}))
    with_facts = {f["file"] for f in coverage.get("facts", [])}
    unmapped = project.get("unmappedEntries", [])
    if any(row["file"] in with_facts for row in unmapped):
        status = "GAPS"
    incomplete = sorted(with_facts.intersection(project.get("incompleteInventories", [])))
    if incomplete:
        status = "GAPS"
    return dict(status=status, entryCandidates=project.get("entryCandidates", []),
                incompleteInventories=incomplete, unmappedEntries=unmapped, summary=coverage.get("summary"), gaps=gaps, unverifiedFiles=unknown,
                filesWithoutFacts=sorted(inspected - with_facts),
                decisions=coverage.get("decisions", []), unassignedFiles=project.get("unassignedFiles"),
                requirements=[dict(id=item["id"], caseIds=item["caseIds"])
                              for item in project.get("requirements", [])])


def _runtime_scope(scope, paths, runtime):
    # Only an exclusion approved and pinned by source coverage can dispose of a live control.
    excluded = {d["factRef"] for d in scope["decisions"] if d["status"] == "excluded" and d.get("evidence")}
    links = {p["id"]: p for p in paths}
    scope.update(reviewCandidates=[], excludedControls=[])
    for item in runtime or []:
        path = links.get(item["pathId"], {})
        approved = (item["reason"] == "review-decision" and len(item["factRefs"]) == 1
                    and item["factRefs"][0] in excluded)
        bucket = "excludedControls" if approved else "reviewCandidates"
        scope[bucket].append(dict(item, caseId=path.get("caseId"), requirementId=path.get("requirementId"),
                                  sliceId=path.get("sliceId")))


def _target_hits(report, project, specs, semantics, differences, effects):
    """Use only receipts from the last independently verified execution of this path."""
    if report["evidenceStatus"] != "CURRENT" or not project.get("targetBindings"):
        return {}
    root = Path(report["evidenceRoot"])
    single = report["mode"] == "run"
    target = root / "target" if single else root.parent
    paths = {row["id"]: row for row in report["paths"]}
    verified = {}
    for spec in specs:
        pid = spec["id"]
        if not source_execution.target_request(project, spec, ""):
            continue
        path = paths[pid]
        changed = differences[pid] = set()
        fields = effects[pid] = {}
        try:
            if single:
                suffix = "/target/cases/" + pid + "/request.json"
                name, = [n for n in path["references"] if n.endswith(suffix)]
                folder = gov.local(root, name).parent
                verified[pid] = source_execution.single_hits(
                    target, path["targetFiles"], folder, spec, semantics.get(pid, {}), changed, fields)
            else:
                rows = []
                for name in path["references"]:
                    if name.endswith(".receipt.json"):
                        receipt = gov.read(gov.local(root, name))
                        if receipt.get("observations"):
                            raw = gov.read(gov.artifact(root, receipt["observations"]))
                            if pid in raw:
                                rows.append((receipt["verificationId"], raw[pid]["target"]))
                (token, response), = rows
                request = source_execution.target_request(project, spec, token)
                response, _ = evidence.resolve_sources(root, spec, "target", response)
                verified[pid] = source_execution.target_hits(
                    target, path["targetFiles"], request, response, semantics.get(pid, {}), changed, fields)
        except (ValueError, OSError, KeyError, TypeError, AttributeError, RuntimeError):
            # Bad provenance cannot turn an otherwise equal observation into verified behavior.
            continue
    return verified


def _behavior(report, project, specs, semantics):
    scope, paths = report["scope"], report["paths"]
    differences = {}
    effects = {}
    hits = _target_hits(report, project, specs, semantics, differences, effects)
    scope["behaviorCoverage"] = source_execution.behavior_coverage(scope["factCoverage"], paths, specs, hits)
    for row in scope["behaviorCoverage"]:
        pid, fid = row["pathId"], row["factRef"]
        if fid in differences.get(pid, ()):
            row["status"] = "DIFFERENCE"
        source = semantics.get(pid, {})
        groups = [group for group in project.get("causalGroups", {}).get(row["caseId"], []) if fid in group]
        if groups:
            row["causalGroups"] = groups
            if any(gov.digest(g) not in source.get("orders", {}) for g in groups):
                row["needsSource"] = True
        links = [r for r in project.get("dataLinks", {}).get(row["caseId"], [])
                 if fid in (r["producer"][0], r["consumer"][0])]
        if links:
            row["dataLinks"] = links
            measured = [source.get("links", {}).get(gov.digest(r)) for r in links]
            if False in measured:
                row["sourceLinkConflict"] = True
            if None in measured:
                row["needsSource"] = True
        if fid in source.get("counts", {}) and (
                fid not in source.get("calls", {}) or fid in source.get("missingEffects", {})):
            row["needsSource"] = True
    current = report["evidenceStatus"] == "CURRENT"
    scope["effectCoverage"] = effect_checks.coverage(project, paths, specs, scope["behaviorCoverage"], current, effects)
    scope["riskScenarios"] = risk_scenarios.summary(
        project, paths, current, behavior=scope["behaviorCoverage"] + scope["effectCoverage"], evidence=semantics)


def _scope_delta(report, project, profile, writes=()):
    try:
        delta = scope_audit.delta(gov.read(profile), profile.parent, project, report["proof"], writes=writes)
    except (OSError, ValueError, KeyError, TypeError, RuntimeError):
        # A missing root or unsafe link is not an approvable change.
        return
    if delta:
        report["scope"]["scopeDelta"] = delta
        report["nextActions"] = sorted(set(report["nextActions"]) | set(delta["actions"]))


def _delivery(report, project, runtime=None, changed=(), before=None, after=None, levels=None):
    """Evaluate project readiness separately from the immutable acceptance verdict."""
    scope, engineering = report["scope"], report["engineering"]
    actions = set(report["nextActions"])
    reasons = []
    current = report["evidenceStatus"] == "CURRENT"
    paths = report["paths"]
    metrics = metric_closure.matrix(paths, current)
    if metrics:
        engineering["metricCoverage"] = metrics
        if not metrics["converged"]:
            reasons.append("metrics")
            actions.add("RETEST")
    if not current or not paths or any(p["status"] != "PASS" for p in paths):
        reasons.append("acceptance")
    if scope["status"] != "DECLARED_FACTS_ACCOUNTED" or scope["unassignedFiles"]:
        reasons.append("scope")
    audit = scope.get("scopeAudit", {})
    if any(audit.get(side, {}).get("unselected") for side in ("source", "target")):
        reasons.append("project-scope")
        actions.add("REANALYZE")
    if any(row["status"] == "UNVERIFIED" for row in scope.get("riskScenarios", [])):
        reasons.append("risk-scenarios")
        actions.update({"COLLECT_SOURCE", "REVIEW_TEST"})
    if any(row.get("conflictingCaseIds") and not row.get("correctedBy") for row in scope.get("riskScenarios", [])):
        reasons.append("branch-conflict")
        actions.update({"REANALYZE", "REPLAN"})
    if any(row.get("sourceLinkConflict") for row in scope.get("behaviorCoverage", [])):
        reasons.append("source-link-conflict")
        actions.update({"REANALYZE", "REPLAN"})
    if any(row["status"] == "DIFFERENCE" for row in scope.get("behaviorCoverage", [])):
        reasons.append("call-difference")
        actions.add("REPAIR_BEHAVIOR")
    if any(row["status"] == "MISSING" for row in scope.get("behaviorCoverage", [])):
        reasons.append("behavior-coverage")
        actions.add("COLLECT_TARGET")
        actions.update({"COLLECT_SOURCE", "REVIEW_TEST"})
    if any(row["status"] != "VERIFIED" for row in scope.get("effectCoverage", [])):
        reasons.append("effect-coverage")
        actions.update({"COLLECT_SOURCE", "COLLECT_TARGET", "REVIEW_TEST"})
    if report.get("repairBudget"):
        reasons.append("pending-repair")
        actions.add("COLLECT_TARGET")
    if scope.get("unmappedEntries") or scope.get("incompleteInventories"):
        actions.add("REANALYZE")
    if any(item["status"] == "UNVERIFIED" and item["basis"] == "trace"
           for item in scope.get("factCoverage", [])):
        actions.update({"COLLECT_SOURCE", "REVIEW_TEST"})
        reasons.append("source-execution")
    if scope.get("filesWithoutFacts") or (scope["status"] == "DECLARED_FACTS_ACCOUNTED"
                                           and not (scope.get("summary") or {}).get("facts")):
        reasons.append("no-source-facts")
        actions.add("REANALYZE")
    if any(d["status"] not in {"PASS", "N/A"} for p in paths for d in p["dimensions"].values()):
        reasons.append("dimensions")
    if report["blockers"] or any(v["status"] != "CLOSED" for v in report["auditFindings"].values()):
        reasons.append("open-issues")
    _runtime_scope(scope, paths, runtime)
    dom_coverage.reconcile(report, engineering.pop("domInventory", {}), engineering.pop("domBaselines", {}))
    actions.update(c["remediation"] for c in scope["reviewCandidates"] if c["reason"] in dom_coverage.REPAIRS)
    if scope["reviewCandidates"]:
        reasons.append("runtime-coverage")
        actions.add("REVIEW_TEST")
        actions.add("REANALYZE")
    elif runtime is None and any(p["dimensions"]["DOM"]["status"] == "PASS" for p in paths):
        reasons.append("runtime-unverified")
        actions.add("REVIEW_TEST")

    target = project.get("target", {})
    passed = {p["caseId"] for p in paths} - {p["caseId"] for p in paths if p["status"] != "PASS"}
    impact = {}
    if changed and current and target.get("entries"):
        root = Path(report["evidenceRoot"])
        tree = root.parent if report["mode"] == "slices" else root / "target"
        impact = entry_inventory.impact(target, tree, changed)
    results, missing = target_regression.summary(target, changed, before, after, current, passed, impact, levels)
    engineering["entryChanges"] = impact
    engineering["unresolvedExports"] = sorted(name for name, entry in target.get("entries", {}).items()
                                              if name in changed and entry.get("dynamic"))
    engineering.update(targetRegression=results, unverifiedChanges=missing)
    uncovered = target_regression.uncovered(target, changed, target_regression.behavioral_passes(results), impact)
    engineering["unverifiedCapabilities"] = sorted(uncovered)
    if missing or uncovered or any(r["status"] != "PASS" for r in results):
        actions.add("REVIEW_TEST")
        reasons.append("target-regression")
    if report.get("mode") == "slices" and project and not engineering.get("sourceBaselines"):
        reasons.append("source-baseline")
        actions.add("COLLECT_SOURCE")
    if not target:
        reasons.append("target-inventory")
        actions.add("REANALYZE")
    blocked = bool({"acceptance", "open-issues", "call-difference", "metrics"}.intersection(reasons)) or any(r["status"] == "FAIL" for r in results)
    status = "BLOCKED" if blocked else "REVIEW" if reasons else "READY"
    report.update(nextActions=sorted(actions), projectDelivery=dict(status=status, reasons=reasons))
    iteration.progress(report)
    if followup := iteration.proposal(report):
        report["iteration"] = followup
    return report


def _summarize(mode, review, route, summary, project, coverage, specs, rounds, proof, ledger,
               locations, blockers, repair_evidence, *, latest=None, endpoints=None):
    single = mode == "run"
    current = review["evidenceStatus"] == "CURRENT"
    scenarios = {s["id"]: s for s in summary["scenarios"]}
    history = acceptance_goals.history(rounds)
    if latest is None:
        latest = {pid: row for batch in rounds for pid, row in batch["outcomes"].items()}
    stale = {item.get("pathId") for item in review["checklist"]}
    scope = _scope(project, coverage)
    scope["scopeAudit"] = project.get("scopeAudit", {})
    paths = []
    for spec in specs:
        pid = spec["id"]
        case = pid if single else spec.get("plannedCaseId", pid)
        status = scenarios.get(pid, {}).get("current", "UNTESTED")
        if status == "PASS" and not current and (review["evidenceStatus"] != "STALE" or
                                                  not stale or None in stale or pid in stale):
            status = "INVALIDATED"
        last = latest.get(pid, {})
        issues = last.get("differences", [])
        if not issues and status == "BLOCKED":
            issues = [joint.issue("verification", last.get("route") or "REVIEW")]
        link = project.get("trace", {}).get(case, {})
        # Generated slice steps serialize actions, including private input values.
        steps = [s["id"] for s in spec.get("actionChecks", [])]
        if not single and not steps and "plannedCaseId" not in spec:
            steps = spec.get("steps", [])
        builds = {} if status == "INVALIDATED" else last
        item = dict(id=pid, caseId=case, status=status, dimensions=joint.dimensions(spec, status, issues, single=single),
                    issues=issues, requirementId=link.get("requirementId"), requirement=spec.get("requirement"),
                    source=spec.get("anchor"), factRefs=spec.get("factRefs", []), sliceId=link.get("sliceId"),
                    steps=steps,
                    builds=dict(source=builds.get("source"), target=builds.get("build")),
                    references=sorted(last.get("refs", {})))
        item["checkpoints"] = joint.checkpoints(spec, status, item["dimensions"], issues, single=single)
        if item["checkpoints"]:
            # Retain the original checks even when intermediate observations are missing.
            item["pathChecks"] = item["dimensions"]
            item["dimensions"] = joint.with_checkpoints(item["pathChecks"], item["checkpoints"])
        if spec.get("acceptanceGoals"):
            item["acceptanceGoals"] = spec["acceptanceGoals"]
            if "buildGroups" in spec:
                item["buildGroups"] = spec["buildGroups"]
            item["goalHistory"] = history.get(pid, [])
        item.update(locations.get(pid, {}))
        for issue in issues:
            if issue.get("dimension") == "DOM" and issue.get("component"):
                matches = [b for b in project.get("componentBindings", {}).get(case, [])
                           if b["id"] == issue["component"] and (b["kind"] == "transitions"
                               if issue.get("phase") in ("before", "transition")
                               else b["kind"] == "components" and b.get("step") == issue.get("step"))]
                issue["bindings"] = [{k: b[k] for k in ("sourceAnchor", "targetDecision", "targetSites")}
                                     for b in matches]
        paths.append(item)
    ends = route.get("ends", {})
    eligible = repair_evidence and current and proof and ends and summary["history"]["complete"] and paths and all(
        p["status"] == "PASS" for p in paths) and all(v["status"] == "CLOSED" for v in ledger.values())
    candidates = reviewed_knowledge.candidates(rounds, ends, proof) if eligible else []
    target = project.get("target", {})
    decisions = target.get("decisions", {})
    regression = {cid for decision in decisions.values() for cid in decision.get("regressionCaseIds", [])}
    engineering = dict(targetMode=target.get("mode"), strategies={k: v["strategy"] for k, v in decisions.items()},
                       protected=target.get("protected", []), slices=project.get("slices", []),
                       regression=[dict(pathId=p["id"], status=p["status"]) for p in paths
                                   if p["caseId"] in regression])
    actions = {i["remediation"] for p in paths for i in p["issues"]}
    actions.update(action for problem in review["checklist"] for action in problem["actions"])
    actions.update(b["remediation"] for b in blockers if "remediation" in b)
    if scope["status"] != "DECLARED_FACTS_ACCOUNTED" or scope["unassignedFiles"]:
        actions.add("REANALYZE")
    actions.update(v["remediation"] for v in ledger.values() if v["status"] == "OPEN")
    if str(review["historicalStatus"]).upper() == "NEEDS_REPLAN":
        actions.add("REPLAN")
    if any(d["status"] == "UNTESTED" for p in paths for d in p["dimensions"].values()):
        actions.add("REVIEW_TEST")
    cases = {p["caseId"] for p in paths}
    incomplete = {p["caseId"] for p in paths if p["status"] != "PASS"}
    if endpoints is None:
        endpoints = route.get("captureCapabilities", project.get("captureCapabilities", {}))
    for key in ("knowledgeSupplement", "executionReceipts"):
        if route.get(key):
            engineering[key] = route[key]
    engineering["checkpointPlan"] = joint.checkpoint_plan(specs, endpoints, single=single)
    engineering["buildBindings"] = sum(all(p["builds"].values()) for p in paths)
    commands = [] if single else specs
    engineering["checks"] = [dict(pathId=p["id"], kind=s["kind"], status=p["status"])
                             for p, s in zip(paths, commands) if s.get("kind") in {
                                 "build", "package", "install", "static-code", "runtime", "network-smoke"}]
    engineering["resourceChecks"] = [s["id"] for s in specs if (single or "plannedCaseId" in s)
                                     and "resources" in s.get("channels", [])]
    engineering["integrationChecks"] = [s["id"] for s in commands if s.get("kind") == "integration-test"]
    return dict(mode=mode, historicalStatus=review["historicalStatus"], evidenceStatus=review["evidenceStatus"],
                scope=scope, frozenCases=dict(declared=len(cases), passed=len(cases - incomplete)),
                frozenPaths=dict(declared=len(paths), passed=sum(p["status"] == "PASS" for p in paths)),
                dimensions=joint.totals(paths), paths=paths, environments=ends, engineering=engineering,
                auditFindings=ledger, blockers=blockers, checklist=review["checklist"], proof=proof,
                nextActions=sorted(actions), repairEvidenceCurrent=repair_evidence, knowledgeCandidates=candidates)


def _run_locations(root, result, specs, record, declared):
    """Index raw diagnostics even when a failed check prevented the delivery manifest."""
    signed = result["status"] == "PASS"
    attempt = result.get("attempts")
    folder = f"attempt-{attempt:02d}" if attempt else None
    files = record.get("files", {})
    if not signed:
        if not folder:
            folder = max((p.name for p in root.glob("attempt-[0-9][0-9]") if p.is_dir()), default=None)
        files = [p.relative_to(root).as_posix() for top in ("baseline", folder) if top
                 for p in gov.local(root, top).rglob("*") if p.is_file() and not p.is_symlink()]
    mapping = record.get("mapping", {}) if signed else {}
    anchors = {}
    if folder:
        anchors = declared(folder + "/analysis/response.json").get("anchors", {})
        if not signed:
            source = delivery_review.generation_folder(result) if result.get("attempts") else folder + "/generate/"
            mapping = declared(source + "response.json").get("mapping", {})
    locations = {}
    if not isinstance(mapping, dict):
        mapping = {}
    if not isinstance(anchors, dict):
        anchors = {}
    for spec in specs:
        pid = spec["id"]
        prefixes = ["baseline/source/cases/" + pid + "/", "baseline/source/sessions/" + pid + "/",
                    "baseline/source/verification/" + pid + "/"]
        if folder:
            prefixes += [folder + "/target/" + kind + "/" + pid + "/"
                         for kind in ("cases", "verification", "sessions")]
            prefixes += [folder + "/audit/", folder + "/gaps.json", folder + "/audit-findings.json"]
        for item in result.get("auditFindings", {}).values():
            if pid in item["acceptanceIds"]:
                for report in item["reports"]:
                    prior = f"attempt-{report['revision']:02d}"
                    prefixes += [prior + "/audit/", prior + "/audit-findings.json"]
        locations[pid] = dict(target=anchors.get(pid), targetFiles=mapping.get(pid, []),
                              references=sorted(n for n in files if n.startswith(tuple(prefixes))))
    return locations, files


def run(root):
    run_root = root.resolve()
    review = delivery_review.run_report(root)
    result = _optional(root, "result.json", {})
    if "status" not in result or "scenarioRetrospect" not in result:
        summary = dict(history=dict(complete=False), scenarios=[])
        report = _summarize("run", review, {}, summary, {}, {}, [], [], None, {}, {}, [], None)
        report["engineering"]["buildRecords"] = []
        report["evidenceRoot"] = str(root)
        return _delivery(report, {})
    if result.get("fallback"):
        root = gov.local(root, "computer-use")
    signed = result["status"] == "PASS"
    record = {}
    if signed and _intact(root, {"delivery.json": result.get("deliverySha256")}):
        record = _optional(root, "delivery.json", {})

    def declared(name):
        if signed and not _intact(root, {name: record.get("files", {}).get(name)}):
            return {}
        return _optional(root, name, {})

    project = declared("planning.json")
    coverage = declared("source-coverage.json")
    route = declared("route.json")
    summary = result["scenarioRetrospect"]
    specs = declared("test-design.json").get("cases")
    if not isinstance(specs, list):
        specs = [dict(id=s["id"]) for s in summary["scenarios"]]
    history = "verification-history.json"
    rounds, repair_evidence = [], None
    # A scoped stale attachment must not erase other paths' intact build bindings.
    if history in record.get("files", {}) and all("pathId" in p for p in review["checklist"]):
        verification = declared(history)
        rounds = verification.get("rounds", [])
        if len(rounds) > 1 and review["evidenceStatus"] == "CURRENT":
            repair_evidence = _intact(root, verification["previous"])
    locations, files = _run_locations(root, result, specs, record, declared)
    blockers = []
    if not rounds and result.get("status") != "PASS":
        outcomes = {s["id"]: dict(route=result.get("route")) for s in summary["scenarios"]}
        for problem in result.get("issues", []):
            if isinstance(problem, dict) and problem.get("caseId") in outcomes:
                outcome = outcomes[problem["caseId"]]
                outcome["route"] = problem.get("route", result.get("route"))
                if problem.get("results"):
                    outcome["differences"] = joint.measured(problem)
        case = result.get("caseId")
        if case in outcomes and result.get("results"):
            outcomes[case]["differences"] = joint.measured(dict(route=result["route"], results=result["results"]))
        elif case in outcomes and result.get("side"):
            outcomes[case]["differences"] = joint.measured(result)
        for gap in result.get("gaps", []):
            if "channel" in gap and "route" in gap:
                outcomes[gap["id"]].setdefault("differences", []).extend(joint.differences(gap))
        rounds = [dict(outcomes=outcomes)]
        # Interaction details include raw expected and actual values. Keep them in the original.
        detail = outcomes.get(case, {}).get("differences") if result.get("results") else result.get("issues")
        reason = result.get("reason") or result.get("sourceConflicts") or detail
        if reason:
            route_name = result.get("route", "REVIEW")
            issues = outcomes.get(case, {}).get("differences") or [joint.issue("verification", route_name)]
            blocker = next((i for i in issues if i.get("measurement") == "BLOCKED"), issues[0])
            blockers.append(dict(blocker, reason=reason))
    report = _summarize("run", review, route, summary, project, coverage, specs, rounds,
                        result.get("deliverySha256"), result.get("auditFindings", {}), locations, blockers, repair_evidence)
    if signed and "baseline/source-samples.json" in record.get("files", {}):
        series = declared("baseline/source-samples.json").get("samples")
        if isinstance(series, list):
            report["engineering"]["sourceSampleCounts"] = {s["id"]: len(series) for s in specs}
    for field in ("candidateReview", "effectDecisions", "requiredEvaluation", "evaluation", "sourceDrift", "sourceDriftDetails", "captureWindow"):
        if field in result:
            report["engineering"][field] = result[field]
    report["engineering"]["buildRecords"] = sorted(name for name in files
                                                    if name.endswith("/build/response.json"))
    report["evidenceRoot"] = str(root)
    report["runRoot"] = str(run_root)
    report["scope"]["factCoverage"] = source_execution.summarize(
        project, report["paths"], declared("baseline/source-hits.json"), report["evidenceStatus"] == "CURRENT")
    _behavior(report, project, specs, declared("baseline/semantics.json"))
    if not signed:
        failure_recovery.describe(report, root, result)
        if report.get("recovery", {}).get("status") in {"AVAILABLE", "EXHAUSTED", "REPLAN", "CLAIMED"}:
            for path in report["paths"]:
                if "acceptanceGoals" in path:
                    path["goalHistory"] = result.get("goalHistory", {}).get(path["id"], [])
    if signed:
        if name := record.get("scopeProfile"):
            profile = Path(name)
            if _intact(profile.parent, {profile.name: record["inputs"].get(name)}):
                _scope_delta(report, project, profile)
        report["engineering"]["domInventory"] = declared("baseline/dom-inventory.json") or {}
        parent = declared("iteration.json")
        if parent:
            private = {"sourceValues", "sourceKeys", "targetBaseline", "sourceReference", "sourceRoot",
                       "sourceHits", "semantics", "recoveryRoot", "openFindings", "evaluationHistory", "effectHistory"}
            report["previousIteration"] = {k: v for k, v in parent.items() if k not in private}
        policy = declared("acceptance-policy.json") or {}
        replay_files = ["acceptance-policy.json", "test-design.json"]
        for name in ("baseline/source-reference.json", "baseline/target-regression.json",
                     "baseline/source-hits.json", "baseline/semantics.json"):
            if name in record.get("files", {}):
                replay_files.append(name)
        report["engineering"]["replayInputsIntact"] = "designSha256" in policy and _intact(
            root, {name: record.get("files", {}).get(name) for name in replay_files})
    attempt = result.get("attempts", 0)
    # Runtime summaries and the changed file inventory live in the sealed result.
    # Ignore them if the result or the enclosing manifest no longer verifies.
    if signed and any(row["reason"] in {"RESULT", "MANIFEST"} for row in review["checklist"]):
        return _delivery(report, project)
    if signed and result.get("repairBudget") and record:
        if report["evidenceStatus"] == "CURRENT":
            report["repairBudget"] = result["repairBudget"]
        else:
            # A stale delivery cannot authorize another attempt or supply a trusted balance.
            report["engineering"]["repairEvidenceStale"] = True
    return _delivery(report, project, result.get("runtimeReview"), result.get("changed", []),
                     declared("baseline/target-regression.json"),
                     declared(f"attempt-{attempt:02d}/target-regression.json"),
                     declared("baseline/target-probes.json"))


def _external_blockers(state):
    for item in state["sliceStates"]:
        for blocker in item["externalBlockers"]:
            yield dict(blocker, sliceId=item["sliceId"], remediation="RESTORE_ENVIRONMENT")
    for item in replay.final_blockers(state):
        yield dict(acceptanceId=item["acceptanceId"], sliceId=item["ownerSlice"],
                   reason=item["reason"], remediation="RESTORE_ENVIRONMENT")


def slices(profile):
    context = Context(profile)
    root = context.root
    with gov.reader(root):
        return locked_slices(context)


def locked_slices(context):
    """Called under the existing controller read or write lock."""
    root = context.root
    head, state, events, _ = gov.timeline(root)
    snapshot = scenario_retrospect.slice_snapshot(root, state, events, context)
    plan, rounds = snapshot["plan"], snapshot["rounds"]
    specs = plan["paths"]
    project = plan.get("planning", {})
    locations = {}
    test_files = {a["target"] for p in specs for a in p["assets"] if "target" in a}
    for spec in specs:
        aid = spec["acceptanceId"]
        tasks = [t for t in plan["tasks"] if t["acceptanceId"] == aid]
        source = project.get("cases", {}).get(spec.get("plannedCaseId"), {})
        writes = {n for t in tasks for n in t["writeFiles"]}
        locations[spec["id"]] = dict(acceptanceId=aid, checkId=spec["acceptanceCheckId"],
            taskIds=[t["id"] for t in tasks], writeFiles=sorted(writes),
            targetFiles=sorted((writes - test_files) | gov.production_files(state, aid)),
            source=source.get("anchor"), sliceId=tasks[0]["sliceId"], requirement=tasks[0]["requirement"],
            factRefs=sorted({fid for t in tasks for fid in t.get("factRefs", [])}))
    coverage = {}
    stamp = state.get("coverageSha256")
    if stamp:
        name = "frozen/" + stamp + ".json"
        if _intact(root, {name: stamp}):
            coverage = _optional(root, name, {})
    repair_evidence = None
    if len(rounds) > 1:
        previous = [row for batch in rounds[:-1] for row in batch["outcomes"].values()
                    if row["status"] in ("FAIL", "PASS")]
        if any(row["status"] == "FAIL" for row in previous):
            repair_evidence = all(_intact(root, row["refs"]) for row in previous)
    report = _summarize("slices", snapshot["review"], context.route or {}, snapshot["summary"],
                        project, coverage, specs, rounds, head, state.get("auditFindings", {}), locations,
                        list(_external_blockers(state)), repair_evidence, latest=snapshot["latest"],
                        endpoints=joint.capture_capabilities(context.cfg))
    report.update(evidenceRoot=str(root), revision=state["revision"])
    if project and state["profileSha256"] == context.digest:
        from implementation_trace import task_writes
        _scope_delta(report, project, context.profile, task_writes(plan["tasks"]))
    if stamp := state.get("iterationSha256"):
        name = "frozen/" + stamp + ".json"
        if _intact(root, {name: stamp}):
            report["previousIteration"] = _optional(root, name, {}).get("iteration", {})
    report["engineering"]["sourceBaselines"] = (context.route or {}).get("sourceBaselines", {})
    report["engineering"]["sourceExtensions"] = (context.route or {}).get("sourceExtensions", [])
    receipts = active_baselines(context.route) if (context.route or {}).get("sourceBaselines") else {}
    if any("samples" in receipt for receipt in receipts.values()):
        report["engineering"]["sourceSampleCounts"] = {
            pid: len(receipt.get("samples", [receipt])) for pid, receipt in receipts.items()}
    report["scope"]["factCoverage"] = source_execution.summarize(
        project, report["paths"], {pid: row.get("sourceHits", []) for pid, row in receipts.items()},
        report["evidenceStatus"] == "CURRENT")
    _behavior(report, project, specs, {pid: row.get("semantics", {}) for pid, row in receipts.items()})
    report["engineering"]["domBaselines"] = receipts
    report["engineering"]["domInventory"] = state.get("domInventory", {})
    if state.get("workflowPlan"):
        decisions = {pid: item["effectDecision"] for pid, item in state.get("workflowFeedback", {}).items()
                     if "effectDecision" in item}
        if decisions:
            report["engineering"]["effectDecisions"] = decisions
        paths = {}
        for pid, item in state.get("workflowFeedback", {}).items():
            paths[pid] = {k: v for k, v in item.items() if k != "receipts"}
            effects = [r["reply"]["result"]["rows"][pid].get("effects", {}) for r in item.get("receipts", [])]
            timing = [{k: row[k] for k in ("timing", "captureTiming", "captureComparison", "probe") if k in row}
                      for receipt in item.get("receipts", []) for row in [receipt["reply"]["result"]["rows"][pid]]]
            if any(timing):
                paths[pid]["timingSamples"] = timing
            if any(effects):
                paths[pid]["effectSamples"] = effects
        report["engineering"]["requiredEvaluation"] = dict(skill="x2x-eval", paths=paths)
    if state.get("evaluation"):
        import slice_evaluation
        report["engineering"]["evaluation"] = slice_evaluation.report(state)
    if state.get("executionReceipts"):
        report["engineering"]["executionReceipts"] = state["executionReceipts"]
    report["engineering"]["sliceStates"] = state["sliceStates"]
    report["engineering"]["buildRecords"] = sorted({name for p in report["paths"]
                                                    for name in p["references"] if name.endswith(".receipt.json")})
    report["engineering"]["pendingReplays"] = state["pendingReplays"]
    original = project.get("target", {}).get("files", {})
    changed = [k for k, v in state["baseline"].items() if k in original and original[k] != v]
    return _delivery(report, project, state.get("runtimeReview"), changed,
                     state.get("targetBaseline"), state.get("targetRegression"), state.get("targetProbeKinds", {}))


def markdown(report):
    def show(value):
        if isinstance(value, dict):
            return "，".join(f"{show(k)} = {show(v)}" for k, v in value.items()) or "无"
        if isinstance(value, list):
            return "、".join(map(show, value)) or "无"
        return str(value if value is not None else "未核实").replace("\n", " ").replace(
            "|", "&#124;").replace("<", "&lt;").replace("`", "&#96;")

    scope, cases, paths = report["scope"], report["frozenCases"], report["frozenPaths"]
    lines = ["# 迁移整体评估报告", "",
             f"历史验收 **{report['historicalStatus']}**，当前证据 **{report['evidenceStatus']}**。",
             f"冻结用例通过 {cases['passed']} / {cases['declared']}，冻结路径通过 {paths['passed']} / {paths['declared']}。",
             "结论仅适用于冻结范围。未声明的业务范围仍需复核。", "", "## 双端与范围", ""]
    if window := report["engineering"].get("captureWindow"):
        lines += ["## 采集窗口未稳定", "",
                  f"已采集 {window['samples']} 帧，连续满足条件 {window['consecutive']} 帧。",
                  "- 变化统计 " + show(window["changes"]), ""]
        if "retryFramesUsed" in window:
            lines.append(f"- 已用补采帧 {window['retryFramesUsed']}")
        for area in window.get("motionRegions", []):
            lines.append(f"- 内容区 XYWH {show(area['bounds'])} px，变化 {area['pixels']} 像素，"
                         f"单像素最多变化 {area['peakTransitions']} 次")
            if area.get("attribution"):
                lines.append("  - 源端归因候选 " + show(area["attribution"]))
        if window.get("captureTiming"):
            lines.append("- 采集窗口（毫秒） " + show(window["captureTiming"]))
    if candidates := report["engineering"].get("candidateReview"):
        lines += ["## 源码候选复核", "", show(candidates["events"]), ""]
        if candidates.get("review"):
            lines += ["### 退回父候选后的独立复测", "", show(candidates["review"]), ""]
    if drift := report["engineering"].get("sourceDrift"):
        lines += ["## 源端复采差异", ""]
        for cid, reasons in drift.items():
            details = report["engineering"].get("sourceDriftDetails", {}).get(cid, {})
            lines.append(f"- {show(cid)} {show(reasons)} {show(details) if details else ''}")
        lines.append("")
    if decisions := report["engineering"].get("effectDecisions"):
        lines += ["## 局部效果复验", ""]
        for cid, item in decisions.items():
            lines.append(f"- {show(cid)} · {show(item['decision'])} · 未满足 {show(item['failed'])}"
                         f" · 恢复 {show(item['restored'])} · 退化 {show(item['regressed'])}")
    if required := report["engineering"].get("requiredEvaluation"):
        lines += ["## 必需评估", "", "x2x-eval 逐路径核验，交付结论另计。", ""]
        for index, rows in enumerate(required.get("rows", [required.get("paths", {})]), 1):
            for pid, row in rows.items():
                lines.append(f"- {show(pid)} · {index} · {show(row['status'])} · {show(row['route'] or '通过')}")
                if trace := row.get("captureComparison"):
                    lines.append(f"  - 目标减源端窗口差 {trace['windowDeltaMs']} ms，"
                                 f"图树观测时差累计差 {trace['skewSumDeltaMs']} ms。"
                                 + ("业务耗时单独核验。" if trace["businessMeasured"] else "业务响应耗时未独立测量。"))
                for key in ("timing", "captureTiming", "timingSamples", "probe"):
                    if row.get(key):
                        lines.append(f"  - {key}（毫秒） {show(row[key])}")
                samples = row.get("effectSamples", [row.get("effects", {})])
                for number, checks in enumerate(samples, 1):
                    for name, effect in checks.items():
                        step = effect.get("step", name)
                        lines.append(f"  - {show(name)} · {show(effect['kind'])} · {show(step)} · "
                                     f"样本 {number if 'effectSamples' in row else index} · "
                                     f"预期 {show(effect['expected'])} · 实测 {show(effect['observed'])} · "
                                     f"{show(effect['status'])}")
    if extra := report["engineering"].get("evaluation"):
        lines += ["## 可选评估", "", f"模式 {show(extra['mode'])}。原生验收仍独立生效。", ""]
        for key in ("unavailable", "excluded", "error", "pending"):
            if extra.get(key):
                lines.append(f"- {key} {show(extra[key])}")
        for pid, row in extra.get("paths", {"本轮": extra}).items():
            lines.append(f"- {show(pid)} {show(row['status'])}，样本 {row.get('samples', 0)}，"
                         f"指标记录 {row.get('measurements', 0)}")
            for cid, case_coverage in row.get("coverage", {}).items():
                for dim, counts in case_coverage["dimensions"].items():
                    lines.append(f"  - {show(cid)} {dim} 测得 {counts['measured']}/{counts['planned']}，"
                                 f"必测达标 {counts['requiredPassed']}/{counts['required']}，"
                                 f"全部通过项 {counts['passed']}，失败 {counts['failed']}，"
                                 f"待补证 {counts['missing']}，预警 {counts['warning']}，诊断 {counts['diagnostic']}")
                for step in case_coverage.get("stepResults", []):
                    lines.append(f"  - {show(cid)} 样本 {step['sampleIndex']}，步骤 {show(step['stepId'])}，"
                                 f"字段断言（源 / 目标）{step['source']} / {step['target']}，"
                                 f"录屏变化 {step['stepEffect']} {show(step.get('reason', ''))}")
                for field in ("uncoveredSteps", "missingDimensions", "nativeOnlyGoals"):
                    if case_coverage.get(field):
                        lines.append(f"  - {show(cid)} {field} {show(case_coverage[field])}")
            for k in ("issues", "trend"):
                lines.extend("  - " + show(i) for i in row.get(k, []))
        lines.append("")
    if metrics := report["engineering"].get("metricCoverage"):
        lines += ["## 工程指标覆盖与收敛", "",
                  f"必测 {metrics['required']}，已测 {metrics['measured']}，达标 {metrics['met']}，"
                  f"超限 {metrics['over']}，缺测 {metrics['missing']}，退化 {metrics['regressed']}，"
                  f"正式复验通过 {metrics['verified']}。", "",
                  "| 路径 | 指标 | 单位 | 判定 | 阈值 | 初测 | 本次 | 超限量 | 状态 | 后续动作 |",
                  "|---|---|---|---|---|---|---|---|---|---|"]
        for row in metrics["rows"]:
            lines.append("| " + " | ".join(show(row[k]) for k in (
                "pathId", "goalId", "unit", "operator", "threshold", "initial", "value", "excess", "status", "action")) + " |")
        lines += ["", "涉及分片 " + show(metrics["affectedSlices"]), ""]
        for row in metrics["rows"]:
            if states := row.get("stateSamples"):
                for name, series in states.items():
                    mark = ("退化" if name in row["regressedStates"] else
                            "改善" if name in row["improvedStates"] else "实测")
                    lines.append(f"- {show(row['pathId'])} / {show(row['goalId'])} "
                                 f"{show(name)} {mark} {show(series)}。")
            if row.get("requiresResampling"):
                action = "已实测超限，修复后重新构建并完整补采" if row["status"] == "OVER" else "按冻结次数补采"
                lines.append(f"- {show(row['pathId'])} / {show(row['goalId'])} {action}。")
            if sample := row.get("stability"):
                lines.append(f"- {show(row['pathId'])} / {show(row['goalId'])} 目标采样 "
                             f"{sample['validSamples']}/{sample['requiredSamples']} 有效，"
                             f"波动范围 {show(sample['spread'])}，失败序号 {show(sample['failedSamples'])}，"
                             f"判定 {sample['status']}。")
    if counts := report["engineering"].get("sourceSampleCounts"):
        lines.append("- 源端独立采样次数 " + show(counts))
    lines.insert(3, "项目交付 " + show(report.get("projectDelivery", "未评估")))
    for side, label in (("source", "源端"), ("target", "目标端")):
        endpoint = report["environments"].get(side, {})
        lines.append("- " + label + " " + show({k:v for k,v in endpoint.items() if v} or None))
    lines.extend(["- 源码范围 " + scope["status"], "- 源码事实统计 " + show(scope["summary"]),
                  "- 未核实文件 " + show(scope["unverifiedFiles"]), "- 未归属文件 " + show(scope["unassignedFiles"]),
                  "- 未提取到事实的文件 " + show(scope.get("filesWithoutFacts", "未评估")),
                  "- 运行时待复核 " + show(scope.get("reviewCandidates", "未评估")),
                  "- 运行时已排除 " + show(scope.get("excludedControls", "未评估")),
                  "- 范围缺口 " + show(scope["gaps"]), "- 规格与用例 " + show(scope["requirements"]),
                  "", "## 三维还原度", "", "|维度|适用|通过|差异|缺证|未测|待复核|不适用|",
                  "|---|---:|---:|---:|---:|---:|---:|---:|"])
    for dim, row in report["dimensions"].items():
        lines.append("|" + dim + "|" + "|".join(str(v) for v in row.values()) + "|")
    lines += ["", "## 需求、路径与证据", "", "证据目录 " + show(report["evidenceRoot"]), ""]
    for path in report["paths"]:
        lines += ["### " + show(path["id"]) + " · " + path["status"], "",
                  " · ".join(k + " " + v["status"] + ("（另有缺证）" if v.get("missingEvidence") else "")
                             for k, v in path["dimensions"].items()), "",
                  "- 需求 " + show(path.get("requirementId") or path.get("requirement")),
                  "- 分片 " + show(path["sliceId"]) + "，检查点 " + show(path["steps"]),
                  "- 路径检查 " + show(path.get("pathChecks", path["dimensions"])),
                  "- 分步验证 " + show(path.get("checkpoints", [])),
                  "- 源端 " + show(path["source"]) + "，目标文件 " + show(path.get("targetFiles", [])),
                  "- 差异与分流 " + show(path["issues"]), "- 证据 " + show(path["references"]), ""]
        if "goalHistory" in path:
            lines += ["- 验收指标 " + show(path["acceptanceGoals"]),
                      "- 构建预览与指标趋势 " + show(path["goalHistory"]), ""]
    data = report["engineering"]
    lines += ["## 工程与存量回归", "", "- 目标工程 " + show(data["targetMode"]),
              "- 迁移策略 " + show(data["strategies"]), "- 复用保护 " + show(data["protected"]),
              "- 分片与依赖 " + show(data["slices"]), "- 存量回归 " + show(data["regression"]),
              "- 目标端独立回归 " + show(data.get("targetRegression", "未评估")),
              "- 分步补证计划 " + show(data.get("checkpointPlan", {})),
              "- 入口清单待核实 " + show(report["scope"].get("incompleteInventories", [])),
              "- 候选用例 " + show(report["scope"].get("entryCandidates", [])),
              "- 工程范围对账 " + show(scope.get("scopeAudit", {})),
              "- 跨轮次范围变化 " + show(scope.get("scopeDelta", {})),
              "- 风险场景 " + show(scope.get("riskScenarios", [])),
              "- 双端行为核验 " + show(scope.get("behaviorCoverage", [])),
              "- 业务副作用核验 " + show(scope.get("effectCoverage", [])),
              "- 源端事实执行 " + show(report["scope"].get("factCoverage", [])),
              "- 未归属源端入口 " + show(report["scope"].get("unmappedEntries", [])),
              "- 存量入口变化 " + show(data.get("entryChanges", {})),
              "- 待核实动态导出 " + show(data.get("unresolvedExports", [])),
              "- 存量能力待验证 " + show(data.get("unverifiedCapabilities", [])),
              "- 存量变更待验证 " + show(data.get("unverifiedChanges", "未评估")),
              "- 工程检查 " + show(data["checks"]),
              "- 集成检查 " + show(data["integrationChecks"]), "- 资源检查 " + show(data["resourceChecks"]),
              "- 双端构建摘要齐备的路径数 " + str(data["buildBindings"]),
              "- 构建与命令回执 " + show(data["buildRecords"]), "", "## 审计与复审", ""]
    if not report["auditFindings"]:
        lines.append("未记录退回项。")
    for item in report["auditFindings"].values():
        lines.append("- " + show(item["id"]) + " · " + item["status"] + " · " + show(item["reason"]))
        if "closure" in item:
            fix = item["closure"]
            lines.append("  - " + show(fix["repairedBy"]) + " 完成 " + show(fix["repair"]) +
                         "，复审人 " + show(fix["reviewer"]))
    for name, title in (("blockers", "阻塞项"), ("checklist", "材料复核"), ("nextActions", "后续处理")):
        lines += ["", "## " + title, "", show(report[name])]
    if report.get("iterationProgress"):
        lines += ["", "## 原问题处理进展", "", show(report["iterationProgress"])]
    if report.get("repairBudget"):
        lines += ["", "## 未销项修复预算", "", show(report["repairBudget"])]
    if report.get("recovery"):
        lines += ["", "## 失败后复测", "", show(report["recovery"])]
    if report.get("iteration"):
        lines += ["", "## 下一轮复测", "", show(report["iteration"])]
    lines += ["", "待人工复核的经验候选数 " + str(len(report["knowledgeCandidates"])), ""]
    return "\n".join(lines)


def main(argv):
    parser = argparse.ArgumentParser(description=__doc__)
    inputs = parser.add_mutually_exclusive_group(required=True)
    inputs.add_argument("run", nargs="?", type=Path)
    inputs.add_argument("--profile", type=Path, help="分片项目配置")
    parser.add_argument("--out", type=Path, help="新建报告目录")
    parser.add_argument("--require-ready", action="store_true", help="Require project delivery readiness")
    args = parser.parse_args(argv)
    report = run(args.run.resolve()) if args.run else slices(args.profile.resolve())
    text = json.dumps(report, ensure_ascii=False, allow_nan=False, indent=2)
    if args.out:
        out = args.out.resolve()
        protected = [args.run.resolve()] if args.run else [Context(args.profile).target, Context(args.profile).source]
        gov.require(not any(d == out or d in out.parents for d in protected), "report must be outside evidence")
        out.mkdir(parents=True, exist_ok=False)
        (out / "assessment.json").write_text(text + "\n", encoding="utf-8")
        (out / "assessment.md").write_text(markdown(report), encoding="utf-8")
    print(text)
    if args.require_ready:
        return 0 if report["projectDelivery"]["status"] == "READY" else 2
    return 0 if report["evidenceStatus"] == "CURRENT" else 2
