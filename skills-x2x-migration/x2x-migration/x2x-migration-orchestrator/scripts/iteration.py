"""Bind a follow-up to a live assessment without inheriting any pass verdict."""
from pathlib import Path

import dom_coverage
import dom_knowledge
import capability_plan
import branch_witnesses
import case_quality
import metric_policy
import metric_coverage
import failure_recovery
import governance as gov
import joint_assessment
import scope_audit
from governance import require
from observation_sources import MEDIA_FILES, matches_baseline


def _outstanding(report):
    """Stable obligations, independent of run paths, clocks and execution IDs."""
    scope = report["scope"]
    engineering = report["engineering"]
    gaps = [["delivery", r] for r in report["projectDelivery"]["reasons"]]
    for path in report["paths"]:
        for dim, value in path["dimensions"].items():
            if value["status"] not in ("PASS", "N/A"):
                gaps.append([path["id"], dim])
        for row in path["checkpoints"]:
            gaps.extend([path["id"], row["index"], dim] for dim, verdict in row["dimensions"].items()
                        if verdict != "PASS")
    for item in scope.get("factCoverage", []):
        if item["status"] != "VERIFIED":
            gaps.append(["source-execution", item["pathId"], item["factRef"]])
    for row in scope.get("behaviorCoverage", []):
        if row["status"] != "VERIFIED":
            gaps.append(["behavior", row["pathId"], row["factRef"]])
    for row in scope.get("effectCoverage", []):
        if row["status"] != "VERIFIED":
            identity = ["effect", row["pathId"], row["channel"], row["key"]]
            gaps.append(identity)
            prior = report.get("previousIteration", {}).get("pendingEffects", [])
            width = max([len(row.get("calls", []))] + [len(r.get("calls", [])) for r in prior
                        if [r["pathId"], r["channel"], r["key"]] == identity[1:]])
            calls = row.get("calls", [])
            gaps.extend(identity + [i] for i in range(width) if i >= len(calls) or calls[i] != "VERIFIED")
    for row in scope.get("riskScenarios", []):
        if row["status"] == "UNVERIFIED":
            gaps.append(["risk", row["sampleSha256"]])
    if delta := scope.get("scopeDelta"):
        gaps.append(["replan", delta["source"], delta["target"]])
    for side in ("source", "target"):
        gaps.extend(["scope", side, name] for name in scope.get("scopeAudit", {}).get(side, {}).get("unselected", []))
    for key in ("unmappedEntries", "unassignedFiles", "filesWithoutFacts", "gaps", "incompleteInventories"):
        gaps.extend([key, row] for row in scope.get(key) or [])
    for key in ("unverifiedChanges", "unverifiedCapabilities"):
        gaps.extend([key, row] for row in engineering.get(key, []))
    for item in scope["reviewCandidates"]:
        gaps.append(["control", item["id"]])
    return sorted({gov.digest(row) for row in gaps})


def _effect_indices(rows):
    return {gov.digest([row["pathId"], row["channel"], row["key"], index])
            for row in rows for index, value in enumerate(row.get("calls", [])) if value == "VERIFIED"}


def progress(report):
    previous = set(report.get("previousIteration", {}).get("outstanding", []))
    if previous:
        pending = set(_outstanding(report))
        required = set(report["previousIteration"].get("verifiedEffects", []))
        retained = required <= _effect_indices(report["scope"].get("effectCoverage", []))
        resolved = previous - pending if retained and report["evidenceStatus"] == "CURRENT" else set()
        report["iterationProgress"] = dict(resolved=sorted(resolved), remaining=sorted(previous - resolved),
                                           added=sorted(pending - previous))


def proposal(report):
    if (report.get("historicalStatus") not in ("complete", "PASS") or not report.get("proof")
            or report["evidenceStatus"] not in ("CURRENT", "STALE")
            or report["projectDelivery"]["status"] == "READY" or not report["paths"]
            or report["engineering"].get("repairEvidenceStale")
            or (report["mode"] == "run" and not report["engineering"].get("replayInputsIntact"))
            or any(row["reason"] in {"RESULT", "MANIFEST", "HISTORY", "PLAN", "CONTRACT"}
                   for row in report["checklist"])):
        return None
    if budget := report.get("repairBudget"):
        if not budget["remaining"] or (Path(report["evidenceRoot"]) / "recovery-use.json").exists():
            report["nextActions"] = sorted(set(report["nextActions"]) | {"REPLAN"})
            return None
    candidates = report["scope"]["reviewCandidates"]
    pending_hits = [r for r in report["scope"].get("factCoverage", [])
                    if r["basis"] == "trace" and r["status"] == "UNVERIFIED"]
    behavior = [r for r in report["scope"].get("behaviorCoverage", []) if r["status"] in ("MISSING", "DIFFERENCE")]
    risks = [r for r in report["scope"].get("riskScenarios", []) if r["status"] == "UNVERIFIED"]
    effects = [r for r in report["scope"].get("effectCoverage", []) if r["status"] != "VERIFIED"]
    affected = {row["pathId"] for row in candidates + pending_hits + behavior + effects}
    risk_cases = {r["caseId"] for r in risks}
    risk_cases.update(h["replacementCaseId"] for r in risks for h in r.get("correctionHistory", []))
    risk_cases.update(r["correction"]["replacementCaseId"] for r in risks if "correction" in r)
    affected.update(p["id"] for p in report["paths"] if p["caseId"] in risk_cases)
    dom_paths = {r["pathId"] for r in candidates if r.get("reason", "").endswith("-dom")}
    dom_files = {name for p in report["paths"] if p["id"] in dom_paths or any(
        issue.get("dimension") == "DOM" for issue in p.get("issues", [])) for name in p.get("targetFiles", [])}
    affected.update(p["id"] for p in report["paths"] if dom_files.intersection(p.get("targetFiles", [])))
    files = set(report["engineering"].get("unverifiedChanges", []))
    affected.update(p["id"] for p in report["paths"] if files.intersection(p["targetFiles"]))
    affected.update(p["id"] for p in report["paths"] if p["status"] != "PASS"
                    or any(v["status"] not in ("PASS", "N/A") for v in p["dimensions"].values()))
    paths = [p for p in report["paths"] if p["id"] in affected] or report["paths"]
    # A single-run adapter always replays the whole original suite.
    if report["mode"] == "run":
        paths = report["paths"]
    root = Path(report["evidenceRoot"])
    target = root.parent if report["mode"] == "slices" else root / "target"
    current = {}
    for name in sorted({n for path in paths for n in path["targetFiles"]}):
        try:
            current[name] = gov.sha(gov.local(target, name))
        except (ValueError, OSError, RuntimeError):
            current[name] = None
    pending = _outstanding(report)
    progress = report.get("iterationProgress", {})
    verified = set(report.get("previousIteration", {}).get("verifiedEffects", []))
    verified.update(_effect_indices(report["scope"].get("effectCoverage", [])))
    stalled = (bool(progress) and not progress["resolved"]) or any(
        r.get("conflictingCaseIds") and (not r.get("correction") or
            r["correction"]["replacementCaseId"] in r["conflictingCaseIds"]) for r in risks)
    if stalled:
        report["nextActions"] = sorted(set(report["nextActions"]) | {"REPLAN"})
    return dict(parent=report["proof"], currentTargetSha256=gov.digest(current),
                outstanding=pending, requiresChange=stalled, verifiedEffects=sorted(verified),
                pendingBehavior=behavior, pendingRisks=risks, pendingEffects=effects,
                regressionFiles=sorted(files), regressionCapabilities=report["engineering"].get("unverifiedCapabilities", []),
                checkpointPlan=report["engineering"]["checkpointPlan"], pendingHits=pending_hits,
                entryCandidates=report["scope"].get("entryCandidates", []),
                incompleteInventories=report["scope"].get("incompleteInventories", []),
                pathIds=sorted(p["id"] for p in paths),
                acceptanceIds=sorted({p.get("acceptanceId", p["caseId"]) for p in paths}),
                taskIds=sorted({t for p in paths for t in p.get("taskIds", [])}),
                actions=report["nextActions"], reviewCandidates=candidates)


def effect_progress(link, observed):
    """Only a newly verified occurrence of the original field counts as progress."""
    prior = set(link.get("verifiedEffects", []))
    now = _effect_indices(dict(pathId=cid, channel="fact:" + fid, key=key, calls=calls)
                          for cid, facts in observed.items() for fid, effects in facts.items()
                          for key, calls in effects.items())
    if not prior <= now:
        return False
    advanced = False
    for row in link.get("pendingEffects", []):
        if not row["channel"].startswith("fact:"):
            continue
        calls = observed.get(row["caseId"], {}).get(row["channel"][5:], {}).get(row["key"], [])
        previous = row.get("calls", [])
        if any(value == "VERIFIED" and (i >= len(calls) or calls[i] != value)
               for i, value in enumerate(previous)):
            return False
        advanced |= any(value == "VERIFIED" and (i >= len(previous) or previous[i] != value)
                        and gov.digest([row.get("pathId", row["caseId"]), row["channel"], row["key"], i]) not in prior
                        for i, value in enumerate(calls))
    return advanced


def source_refresh(link, paths):
    """Select only frozen paths lacking source evidence. Target-only gaps never move a baseline."""
    refresh = {row["pathId"] for row in link["pendingHits"]}
    refresh.update(r["pathId"] for r in link.get("reviewCandidates", [])
                   if r["reason"] in dom_coverage.REPAIRS and r.get("remediation") == "COLLECT_SOURCE")
    refresh.update(row["pathId"] for row in link["pendingBehavior"] if row.get("needsSource"))
    branches = {cid for row in link["pendingRisks"] if row.get("branches") and not row.get("branchVerified")
                for cid in branch_witnesses.participants(row) if cid not in row.get("conflictingCaseIds", [])}
    refresh.update(path["id"] for path in paths if path.get("plannedCaseId") in branches)
    return refresh


def verify(report, actual):
    require(gov.same(report, actual), "stale or modified assessment")
    require(actual.get("iteration"), "no eligible iteration from this assessment")
    return dict(actual["iteration"], assessmentSha256=gov.digest(actual))


def _basis(project):
    """Keep the prior requirement, cited inputs and resolved assertion for each case."""
    requirements = {row["id"]: row for row in project.get("requirements", [])}
    basis = {}
    for cid, trace in project.get("trace", {}).items():
        row = requirements[trace["requirementId"]]
        documents = {name: project["documents"][name]["sha256"] for name in row.get("documentRefs", [])}
        assertions = {k: v.get("recordSha256", v["sha256"]) for k, v in trace.get("assertions", {}).items()}
        basis[cid] = dict(requirement=gov.digest([row["id"], row.get("knowledge", {}), documents]),
                          assertions=assertions)
    return basis


def _retained(old, new, key):
    """Additional links may expand the suite without replacing earlier associations."""
    if key == "basis":
        return old["requirement"] == new["requirement"] and _includes(old["assertions"], new["assertions"])
    if key not in ("capabilities", "decisions"):
        return gov.same(old, new)
    links = "sourceCaseIds" if key == "capabilities" else "regressionCaseIds"
    before, after = old.copy(), new.copy()
    return set(before.pop(links, [])).issubset(after.pop(links, [])) and gov.same(before, after)


def _includes(before, after):
    return all(k in after and gov.same(v, after[k]) for k, v in before.items())


def _retains_step(before, after):
    # Existing selectors, dispatch guards and event tolerances stay frozen.
    optional = {"after", "event", "effectLinks"}
    if not gov.same({k: v for k, v in before.items() if k not in optional},
                    {k: v for k, v in after.items() if k not in optional}):
        return False
    if "event" in before and ("event" not in after or
                             before["event"] and not gov.same(before["event"], after["event"])):
        return False
    return (_includes(before["after"], after["after"]) and
            set(map(gov.digest, before.get("effectLinks", []))) <= set(map(gov.digest, after.get("effectLinks", []))))


def retains(before, after, *, partial=False):
    """Only add checks. Business values, actions, selectors and thresholds stay atomic."""
    if ("visualChecks" not in before and set(before.get("channels", [])) & MEDIA_FILES
            and after.get("visualChecks", {}).get("statusBarPx")):
        return False
    allowed = {"acceptanceGoals", "channels", "expected", "fieldChecks", "actionChecks", "layoutChecks",
               "visualChecks", "behaviorEvidence", "interactionCoverage", "assertionBasis"}
    if not partial and not (after.keys() - before.keys()) <= allowed:
        return False
    for key, old in before.items():
        if key not in after:
            return False
        new = after[key]
        if gov.same(old, new):
            continue
        if key == "acceptanceGoals" and metric_policy.retains(old, new):
            continue
        if key == "channels" and set(old) < set(new):
            continue
        if key in ("expected", "assertionBasis", "fieldChecks") and _includes(old, new):
            continue
        if key == "actionChecks" and len(old) == len(new) and all(
                _retains_step(a, b) for a, b in zip(old, new)):
            continue
        if key in ("layoutChecks", "visualChecks"):
            if case_quality.retains_fidelity(key, old, new):
                continue
        return False
    return True


def source_values(row):
    # Raw media is freshly captured and independently compared on every run.
    return gov.digest({k: v for k, v in row.items() if k not in MEDIA_FILES})


def conflicts(link, baseline):
    lost = []
    for cid, stamp in link.get("sourceValues", {}).items():
        actual = baseline.get(cid, {})
        keys = link["sourceKeys"][cid]
        if not matches_baseline(actual, keys, stamp):
            lost.append(cid)
    return lost


def constraints(cfg):
    """Retain existing requirements, evaluation policy and project boundaries."""
    project = cfg.get("_planning", {})
    target = project.get("target", {})
    facts = (cfg.get("_coverage") or {}).get("facts", [])
    guidance = cfg.get("_route", {}).get("domKnowledge", {})
    checks = cfg.get("_executionChecks", [])
    return dict(scope=cfg["scope"], metricScopes=metric_coverage.scopes(cfg),
                **({"executionChecks": checks} if checks else {}), **({"domKnowledge": guidance} if guidance else {}),
                scopeAudit=scope_audit.boundary(project.get("scopeAudit")),
                targetBindings=project.get("targetBindings", {}),
                sourceConditions=cfg.get("planning", {}).get("sourceConditions", []),
                riskScenarios=gov.digest(cfg.get("planning", {}).get("riskScenarios", [])), designSha256=gov.digest(cfg["design"]),
                sourceDecisions=(cfg.get("_coverage") or {}).get("decisions", []),
                sourceEntries=cfg.get("planning", {}).get("sourceEntries", {}),
                targetEntries=target.get("entryInventory", {}),
                pair=cfg["_route"]["artifactPair"], basis=_basis(project),
                facts={r["id"]: gov.digest({k: v for k, v in r.items() if k != "id"}) for r in facts},
                policy=cfg.get("policy", {}), maxAttempts=cfg["maxAttempts"],
                requirements={r["id"]: r.get("text") for r in project.get("requirements", [])},
                files=target.get("files", {}), decisions=target.get("decisions", {}),
                protected=target.get("protected", []), regressions=target.get("regressions", {}),
                capabilities=target.get("capabilities", {}))


def _checks(cases, facts=None):
    """Count independent assertions on the same input, action sequence and entry."""
    for row in cases.values():
        anchor = row.get("anchor") or {}
        sample = {k: row[k] for k in ("input", "stateId", "buildGroups") if k in row}
        sample["entry"] = [anchor.get("file"), anchor.get("symbol")]
        sample["actions"] = [{k: v for k, v in action.items() if k != "factRef"}
                             if isinstance(action, dict) else action for action in row.get("actions", [])]
        if session := row.get("runtimeSession"):
            sample["session"] = [session["entry"], session["initialState"]]
        key = gov.digest(sample)
        yield key
        spec = dict(row, plannedCaseId=row.get("id"), expected=row.get("expected", {}),
                    channels=row.get("channels", []))
        for claim in case_quality.measurement_claims(spec, include_implicit=True):
            if claim[0] in ("channel", "expected") and claim[1].startswith("fact:"):
                fid = claim[1][5:]
                claim = (claim[0], "fact", (facts or {}).get(fid, fid), *claim[2:])
            yield key, gov.digest(claim)


def _probe_claims(row):
    payload = {k: v for k, v in row.items() if k not in ("id", "files", "capabilityIds")}
    payload.setdefault("input", None)
    key = gov.digest(payload)
    for name in row.get("files", []):
        yield key, "file", name
    for cid in row.get("capabilityIds", []):
        yield key, "capability", cid


def _probe_signatures(policy):
    return {claim for row in policy["regressions"].values() for claim in _probe_claims(row)}


def _relevant_probes(link, old, new):
    known = _probe_signatures(old)
    missing = {"file": set(link["regressionFiles"]), "capability": set(link["regressionCapabilities"])}
    # A known consumer takes precedence over a coarser file-level obligation.
    for cid in missing["capability"]:
        capability = old["capabilities"].get(cid)
        if capability:
            missing["file"].difference_update([capability["file"], *capability.get("dependencies", [])])
    return sorted(key for key, probe in new["regressions"].items() if any(
        name in missing[kind] for _, kind, name in set(_probe_claims(probe)) - known))


def _fills_gap(path, case):
    """A missing intermediate frame must be filled at that step and dimension."""
    dims = joint_assessment.dimensions(case, "PASS", [], single=True)
    steps = joint_assessment.checkpoints(case, "PASS", dims, [], single=True)
    by_step = {step["index"]: step["dimensions"] for step in steps}
    for step in path.get("checkpoints", []):
        for dim, status in step["dimensions"].items():
            if status != "PASS" and by_step.get(step["index"], {}).get(dim) == "PASS":
                return True
    measured = joint_assessment.with_checkpoints(dims, steps)
    return any(v["status"] not in ("PASS", "N/A") and measured[dim]["status"] == "PASS"
               for dim, v in path["dimensions"].items())


def _has_additions(previous, current, old, new):
    """A copy or subset of an existing sample cannot restart a stalled run."""
    if set(_checks(current, new["facts"])) - set(_checks(previous, old["facts"])):
        return True
    if _probe_signatures(new) - _probe_signatures(old):
        return True
    if any(new[key].keys() - old[key].keys() for key in ("sourceEntries", "targetEntries")):
        return True
    return bool(set(new["facts"].values()) - set(old["facts"].values()))


def _addresses(report, previous, current, old, new, project):
    """A new measurement must address a specific outstanding obligation."""
    if not _has_additions(previous, current, old, new):
        return False
    link = report["iteration"]
    for row in link["pendingBehavior"] + link.get("pendingEffects", []):
        cid, channel = row["caseId"], row["channel"]
        if channel in current[cid]["channels"] and channel not in previous[cid]["channels"]:
            return True
    wanted = {r["sampleSha256"]: set(r["matchingCaseIds"]) for r in link["pendingRisks"]}
    for row in project.get("riskScenarios", []):
        key = row["sampleSha256"]
        if key in wanted and set(row["matchingCaseIds"]) - wanted[key]:
            return True
    for path in report["paths"]:
        cid = path["caseId"]
        if _fills_gap(path, current[cid]) and (
                set(_checks({cid: current[cid]}, new["facts"])) - set(_checks({cid: previous[cid]}, old["facts"]))):
            return True
    scope = report["scope"]
    if set(scope.get("incompleteInventories", [])) & (new["sourceEntries"].keys() - old["sourceEntries"].keys()):
        return True
    if set(report["engineering"].get("unresolvedExports", [])) & (new["targetEntries"].keys() - old["targetEntries"].keys()):
        return True
    uncovered = {(row["file"], row["symbol"]) for row in scope.get("unmappedEntries", [])}
    remaining = {(row["file"], row["symbol"]) for row in project.get("unmappedEntries", [])}
    if uncovered - remaining or set(scope.get("filesWithoutFacts", [])) & {
            fact["file"] for rows in project.get("factChecks", {}).values() for fact in rows.values()}:
        return True
    for row in link["reviewCandidates"]:
        if row.get("reason", "").endswith("-dom"):
            cid = row.get("caseId")
            if cid in current and dom_coverage.addressed(row, current[cid]):
                return True
            continue
        refs = set(row.get("factRefs", []))
        for cid in current.keys() - previous.keys():
            case = current[cid]
            if refs.intersection(case.get("factRefs", [])) and (
                    set(_checks({cid: case}, new["facts"])) - set(_checks(previous, old["facts"]))):
                return True
    return False


def _retain_checks(prior, current):
    """A path ID cannot vouch for an altered test command, oracle or independent gate."""
    def indexed(rows):
        return {row["id"]: row for row in rows}

    def owners(contract):
        return {aid: group for group in contract["slices"] for aid in group["acceptanceIds"]}

    before, after = owners(prior), owners(current)
    items = indexed(current["acceptanceItems"])
    for item in prior["acceptanceItems"]:
        cid = item["id"]
        require(cid in items and cid in after, "lost acceptance: " + cid)
        candidate = items[cid]
        for key, value in item.items():
            if key in ("validation", "sourceEvidenceIds"):
                continue
            require(key in candidate and gov.same(value, candidate[key]), "changed acceptance: " + cid)
        require(set(item["sourceEvidenceIds"]) <= set(candidate["sourceEvidenceIds"])
                and _includes(indexed(item["validation"]), indexed(candidate["validation"])),
                "lost validation or source evidence: " + cid)
        require(set(map(gov.digest, before[cid]["gates"])) <= set(map(gov.digest, after[cid]["gates"])),
                "lost slice gate: " + cid)
    require(_includes(indexed(prior.get("behaviorContracts", [])), indexed(current.get("behaviorContracts", []))),
            "lost behavior contract")


def _retain_risks(prior, current, report=None):
    if report is not None:
        old = {r["sampleSha256"]: r for r in prior.get("riskScenarios", [])}
        reviewed = {r["sampleSha256"]: r for r in report.get("scope", {}).get("riskScenarios", [])}
        for risk in current.get("riskScenarios", []):
            key = risk["sampleSha256"]
            if key not in old or "correction" not in risk or old[key].get("correction") == risk["correction"]:
                continue
            previous = old[key].get("correction")
            last = previous["replacementCaseId"] if previous else risk["correction"]["caseId"]
            attempts = len(old[key].get("correctionHistory", [])) + int(bool(previous))
            require(len(risk.get("correctionHistory", [])) == attempts
                    and last in reviewed.get(key, {}).get("conflictingCaseIds", []),
                    "missing prior branch conflict")

    for cid, links in prior.get("dataLinks", {}).items():
        require(all(link in current.get("dataLinks", {}).get(cid, []) for link in links),
                "lost data link")
    for cid, groups in prior.get("causalGroups", {}).items():
        require(all(group in current.get("causalGroups", {}).get(cid, []) for group in groups),
                "lost causal order obligation")
    for cid, facts in prior.get("factChecks", {}).items():
        for fid, check in facts.items():
            now = current.get("factChecks", {}).get(cid, {}).get(fid)
            require(now and gov.same(dict(check, sha256=now["sha256"]), now), "lost fact check: " + fid)

    def obligations(project):
        for cid, checks in project.get("effectChecks", {}).items():
            for check in checks:
                yield cid, gov.digest({k: v for k, v in check.items() if k != "sha256"})
        for row in project.get("riskScenarios", []):
            if row["required"]:
                yield row["sampleSha256"], None
                for label in row.get("businessClasses", []):
                    yield row["sampleSha256"], ("domain", label)
                if "correction" in row:
                    for index, entry in enumerate([*row.get("correctionHistory", []), row["correction"]]):
                        yield row["sampleSha256"], (index, gov.digest(entry))
                for key, site in row.get("branches", {}).items():
                    yield row["sampleSha256"], (key, site["outcome"])
    require(set(obligations(prior)) <= set(obligations(current)), "lost required risks")


def _apply_supplement(context, impact, *, single=False):
    """Re-measure affected paths under the approved adapter while keeping all frozen obligations."""
    context["knowledgeSupplement"] = impact
    for pid in impact["affected"]:
        context.get("metricHistory", {}).pop(pid, None)
        previous = context.get("evaluationHistory", {})
        if single and previous:
            previous["history"] = {k: v for k, v in previous["history"].items() if v["caseId"] != pid}
        else:
            previous.pop(pid, None)


def _passed_metrics(batch):
    fields = {"identity", "metricIdentity", "sampleIdentity", "goals", "source", "build", "code",
              "files", "spans", "implementation", "oracle", "status", "preview"}
    return {cid: dict({k: v for k, v in row.items() if k in fields}, inherited=True)
            for cid, row in batch["outcomes"].items() if row.get("goals") and row.get("status") == "PASS"}


def bind_slices(context, plan, contract, prior_profile, report, approval, max_attempts):
    """Start a separate project with the same obligations. Never reopen a stale control tree."""
    import assessment
    import slice_context
    parent = slice_context.Context(prior_profile)
    require(context.target != parent.target and context.target not in parent.target.parents
            and parent.target not in context.target.parents and context.pair == parent.pair,
            "replan requires a separate target and the same migration direction")
    with gov.reader(parent.root):
        link = verify(report, assessment.locked_slices(parent))
        _, state, events, _ = gov.timeline(parent.root)
        require(state["workflowStatus"] == "complete" and max_attempts == state["maxAttemptsPerFailure"],
                "incomplete workflow or changed retry budget")
        old = gov.plan_for(parent.root, state)
        if report.get("evidenceStatus") == "CURRENT" and events:
            final = events[-1][0] or {}
            if final.get("final"):
                retained = _passed_metrics(final)
                if retained:
                    context.route["metricHistory"] = retained
                if state.get("effectHistory"):
                    context.route["effectHistory"] = state["effectHistory"]
                entry = state.get("evaluation", {})
                if entry.get("mode") == "optimize":
                    context.route["evaluationHistory"] = {
                        pid: dict(history=summary["history"]) for pid, summary in entry["paths"].items()
                        if summary.get("history") and summary["status"] == "PASS"}
        stamp = state["contractSha256"]
        frozen = gov.local(parent.root, "frozen/" + stamp + ".json")
        require(gov.sha(frozen) == stamp, "changed parent contract")
        _retain_checks(gov.read(frozen), contract)
        require(_includes(state["shards"], gov.shard_hashes(context.root, contract)), "lost contract shard")
        route = slice_context.frozen_route(parent.root, state)
        baselines = slice_context.baseline_constraints(parent.root, route, {p["id"]: p for p in old["paths"]})
    prior, current = old["planning"], plan["planning"]
    scope_audit.approve(report, approval, prior, current)
    metric_coverage.retain_scopes(metric_coverage.scopes(parent.cfg), metric_coverage.scopes(context.cfg))
    require(gov.same(context.cfg.get("policy", {}), parent.cfg.get("policy", {})), "changed slice policy")
    for field in ("targetBindings", "sourceBaseline"):
        require(_includes(prior.get(field, {}), current.get(field, {})), "lost " + field)
    for field in ("regressions", "capabilities", "decisions", "files"):
        require(_includes(prior["target"].get(field, {}), current["target"].get(field, {})),
                "lost target obligations: " + field)
    require(set(prior["target"]["protected"]) <= set(current["target"]["protected"]),
            "lost protected targets")
    _retain_risks(prior, current, report)
    require(gov.same(capability_plan.contracts(parent.cfg, parent.base, route),
                     capability_plan.contracts(context.cfg, context.base, context.route)), "changed execution checks")
    impact = dom_knowledge.supplement(prior.get("domKnowledge", {}), current.get("domKnowledge", {}),
                                      context.route, plan["paths"], context.cfg.get("routing", {}).get("knowledgeSupplement"))
    if impact:
        _apply_supplement(context.route, impact)
    old_basis, new_basis = _basis(prior), _basis(current)
    for cid, case in prior["cases"].items():
        require(cid in current["cases"] and retains(case, current["cases"][cid])
                and _retained(old_basis[cid], new_basis[cid], "basis"), "lost case: " + cid)
    paths = {p["id"]: p for p in plan["paths"]}
    require(all(p["id"] in paths and retains(p, paths[p["id"]]) for p in old["paths"]),
            "lost frozen path")
    return dict(link, baselines=baselines, usedObservations=state.get("usedObservations", []),
                targetBaseline=state.get("targetBaseline", {}))


def _repin_sources(policy, modified, facts):
    """Only renew file digests in the approved delta, never the claims they support."""
    def renew(row, name):
        return dict(row, sha256=modified[name]) if name in modified else row

    policy["sourceConditions"] = [renew(row, row["file"]) for row in policy["sourceConditions"]]
    policy["sourceEntries"] = {name: renew(row, name) for name, row in policy["sourceEntries"].items()}
    for fact in facts:
        if fact["file"] in modified:
            updated = renew(fact, fact["file"])
            key = updated.pop("id")
            policy["facts"][key] = gov.digest(updated)


def bind_run(path, cfg, cases, base, out, *, approval=None, strategy=None):
    import assessment
    report = gov.read(path)
    require(report["mode"] == "run", "expected a single-run assessment")
    parent = Path(report["runRoot"]).resolve()
    require(out != parent and parent not in out.parents, "iteration must use a separate run")
    actual = assessment.run(parent)
    root = Path(report["evidenceRoot"])
    if "recovery" in actual:
        require(gov.same(report, actual), "stale or modified assessment")
        require(approval is None, "recovery requires unchanged scope")
        link, record = failure_recovery.bind(report, root, strategy, _outstanding(report))
        target = (base / cfg["target"]["root"]).resolve()
        require(record["targetBefore"] == {name: gov.sha(gov.local(target, name)) for name in cfg["target"]["files"]},
                "recovery target baseline changed")
    else:
        require(strategy is None, "recovery strategy requires a failed run")
        link = verify(report, actual)
        record = gov.read(gov.local(root, "delivery.json"))
        require(gov.sha(gov.local(root, "delivery.json")) == link["parent"], "changed parent delivery")
        if budget := gov.read(gov.local(root, "result.json")).get("repairBudget"):
            require(gov.same(budget, report.get("repairBudget")) and budget["remaining"] > 0,
                    "unverified or exhausted repair budget")
            link.update(recovery=budget, recoveryRoot=str(root))

    def sealed(name):
        file = gov.local(root, name)
        require(gov.sha(file) == record["files"].get(name), "changed parent evidence: " + name)
        return gov.read(file)

    design = sealed("test-design.json")
    summaries = sorted(k for k in record["files"] if k.startswith("attempt-")
                       and k.count("/") == 1 and k.endswith("/evaluation-summary.json"))
    trusted = "recovery" in actual or report.get("evidenceStatus") == "CURRENT"
    effects = sorted(k for k in record["files"] if k.startswith("attempt-")
                     and k.count("/") == 1 and k.endswith("/effect-decisions.json"))
    if trusted:
        history = gov.read(gov.local(root, "result.json")).get("candidateReview")
        if history:
            link["candidateHistory"] = history["seen"]
            if history.get("strategyHistory"):
                link["strategyHistory"] = history["strategyHistory"]
            link["searchSpent"] = history.get("spent", {})
    if trusted and effects:
        link["effectHistory"] = sealed(effects[-1])
    elif trusted and "iteration.json" in record["files"]:
        prior_effects = sealed("iteration.json").get("effectHistory")
        if prior_effects:
            link["effectHistory"] = prior_effects
    if trusted and summaries:
        latest = max(summaries, key=lambda name: int(name.split("/")[0].split("-")[1]))
        link["evaluationHistory"] = dict(history=sealed(latest)["history"])
    elif trusted and "iteration.json" in record["files"]:
        inherited = sealed("iteration.json")
        if "evaluationHistory" in inherited:
            link["evaluationHistory"] = inherited["evaluationHistory"]
    if "verification-history.json" in record["files"] and any(c.get("acceptanceGoals") for c in cases):
        rounds = sealed("verification-history.json")["rounds"]
        if rounds and report.get("evidenceStatus") == "CURRENT":
            link["metricHistory"] = _passed_metrics(rounds[-1])
    if "baseline/semantics.json" in record["files"]:
        link["semantics"] = sealed("baseline/semantics.json")
    if "baseline/source-hits.json" in record["files"]:
        link["sourceHits"] = sealed("baseline/source-hits.json")
    if "baseline/source-reference.json" in record["files"]:
        link.update(sourceReference=sealed("baseline/source-reference.json"), sourceRoot=str(root))
    else:
        require(not any(MEDIA_FILES.intersection(c["channels"]) or "actionChecks" in c
                        for c in design["cases"]), "missing source reference, replan")
    previous = {c["id"]: c for c in design["cases"]}
    current = {c["id"]: c for c in cases}
    frozen_ids = set(record["caseIds"]) if "recovery" in actual else record["mapping"].keys()
    require(previous.keys() == frozen_ids and all(
            cid in current and retains(case, current[cid]) for cid, case in previous.items()),
            "iteration cannot remove or replace a frozen case")
    source = (base / cfg["source"]["root"]).resolve()
    stamps = {"source/" + name: gov.sha(gov.local(source, name)) for name in cfg["source"]["files"]}
    if "planning.json" in record["files"]:
        prior = sealed("planning.json")
        _retain_risks(prior, cfg.get("_planning", {}), report)
    if approval is not None:
        require("planning.json" in record["files"] and "_planning" in cfg, "scope approval requires planning")
        link["scopeDelta"] = scope_audit.approve(report, approval, prior, cfg["_planning"])
        require(gov.same(stamps, {"source/" + k: v for k, v in cfg["_planning"]["sources"].items()}),
                "scope changed after approval")
    else:
        require(not scope_audit.changed_since_freeze(report["scope"]) and
                stamps == {k: v for k, v in record["files"].items() if k.startswith("source/")},
                "iteration source changed, replan or approve scope delta")
    old, new = sealed("acceptance-policy.json"), constraints(cfg)
    metric_coverage.retain_scopes(old.pop("metricScopes", {}), new.pop("metricScopes"))
    require("designSha256" in old, "missing design constraints, replan")
    if old["regressions"]:
        link["targetBaseline"] = sealed("baseline/target-regression.json")
        require(link["targetBaseline"].keys() == old["regressions"].keys(), "incomplete target baseline")
    strengthened = sorted(cid for cid, case in previous.items() if not gov.same(current[cid], case))
    for gap in link.get("recovery", {}).get("pending", []):
        if gap["route"] == "REVIEW_TEST":
            cid = gap["caseId"]
            require(set(_checks({cid: current[cid]}, new["facts"])) -
                    set(_checks(previous, old["facts"])), "strengthen audited test: " + cid)
    old.setdefault("targetBindings", {})
    old.setdefault("sourceConditions", [])
    if approval is not None:
        old["scopeAudit"] = new["scopeAudit"]
        require(_includes(old["files"], new["files"]), "target baseline changed, replan")
        old["files"] = new["files"]
        if modified := link["scopeDelta"]["source"]["modified"]:
            _repin_sources(old, modified, sealed("source-coverage.json")["facts"] if old["facts"] else [])
    require(set(map(gov.digest, old["sourceConditions"])) <= set(map(gov.digest, new["sourceConditions"])),
            "lost source conditions")
    old["sourceConditions"] = new["sourceConditions"]
    if link["requiresChange"] and not _addresses(report, previous, current, old, new, cfg.get("_planning", {})):
        probes = _relevant_probes(link, old, new)
        link["requiredTargetHits"] = [r for r in link["pendingBehavior"] if r.get("targetSites") == []]
        # A newly mapped adapter witness still has to execute before the target replay.
        matched = {r["sampleSha256"]: r["matchingCaseIds"] for r in cfg.get("_planning", {}).get("riskScenarios", [])}
        pending = {r["sampleSha256"]: r for r in link["pendingRisks"]}
        for risk in cfg.get("_planning", {}).get("riskScenarios", []):
            key = risk["sampleSha256"]
            if "correction" in risk and key in pending:
                cid = risk["correction"]["replacementCaseId"]
                matched[key] = [cid]
                before = pending[key]
                if cid != before.get("correction", {}).get("replacementCaseId"):
                    before["newCorrection"] = cid
        link["pendingRisks"] = [dict(r, matchingCaseIds=matched.get(r["sampleSha256"], r["matchingCaseIds"]))
                                for r in link["pendingRisks"]]
        branches = any(r.get("branches") and not r.get("branchVerified") and r["matchingCaseIds"]
                       for r in link["pendingRisks"])
        require(probes or link["pendingHits"] or link["requiredTargetHits"] or branches,
                "no progress; strengthen checks or replan")
        link["requiredProbes"] = probes
    for key in ("requirements", "capabilities", "regressions", "decisions", "facts", "basis",
                "sourceEntries", "targetEntries", "targetBindings"):
        retained, proposed = old.pop(key), new.pop(key)
        require(all(k in proposed and _retained(v, proposed[k], key) for k, v in retained.items()),
                "lost iteration obligations: " + key)
    impact = dom_knowledge.supplement(old.pop("domKnowledge", {}), new.pop("domKnowledge", {}),
                                      cfg["_route"], cases, cfg.get("routing", {}).get("knowledgeSupplement"))
    if impact:
        require("recovery" not in link, "recovery requires unchanged DOM knowledge")
        _apply_supplement(link, impact, single=True)
    require(gov.same(old, new), "iteration acceptance policy changed")
    require(previous.keys() == design["source"].keys(), "incomplete parent source observations")
    return dict(link, addedCaseIds=sorted(current.keys() - previous.keys()), strengthenedCaseIds=strengthened,
                sourceKeys={cid: sorted(row.keys() - MEDIA_FILES) for cid, row in design["source"].items()},
                sourceValues={cid: source_values(row) for cid, row in design["source"].items()})
