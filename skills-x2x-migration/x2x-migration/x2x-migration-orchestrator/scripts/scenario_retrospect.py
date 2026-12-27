"""按冻结场景汇总业务判定。统计只描述已执行的检查，不参与验收和重试。"""
from collections import Counter

import delivery_review
import evidence
import joint_assessment as joint
import governance as gov
import replay
import repair_context

_MISSING = (OSError, ValueError, TypeError, KeyError, AttributeError, RuntimeError)


def _identity(spec, state):
    return gov.digest([state["profileSha256"], state["contractSha256"], spec])


def _outcome(identity, route, files=None, source=None, build=None, *, spec=None, links=()):
    # Only attributable implementation differences are negative business verdicts.
    status = "FAIL" if route == "IMPLEMENTATION" else "BLOCKED" if route else "PASS"
    row = dict(identity=identity, status=status, route=route)
    if spec and spec.get("acceptanceGoals"):
        row["sampleIdentity"] = gov.digest({k: spec.get(k) for k in (
            "id", "input", "actions", "stateId", "anchor", "when", "runtimeSession", "buildGroups", "viewport")})
        row["metricIdentity"] = gov.digest({k: v for k, v in spec.items() if k != "acceptanceGoals"})
    if spec and "implementationTrace" in spec:
        tracked = {link["implementation"]["path"] for link in links if link["pathId"] == spec["id"]}
        row["implementation"] = gov.digest({f: files[f] for f in tracked if f in files})
        files = _code(spec, files, links)
        if repair_context.tracked(spec):
            row["spans"] = {link["targetRef"]: dict(path=link["implementation"]["path"],
                             snippet=files[link["targetRef"]], file=link["implementation"]["sha256"])
                            for link in links if link["pathId"] == spec["id"] and link["targetRef"] in files}
    if files and all(files.values()):
        row.update(files=gov.digest(sorted(files)), code=gov.digest(files))
    # A project can bind only one endpoint. Never discard a known source change.
    if source:
        row["source"] = source
    if build:
        row["build"] = build
    return row


def _verdicts(inventory, rounds):
    """A local pass cannot replace a failed full check, even in the current view."""
    needs_final = set()
    for number, batch in enumerate(rounds):
        for pid, row in batch["outcomes"].items():
            if inventory.get(pid) != row["identity"]:
                continue
            if batch["final"]:
                if row["status"] == "FAIL":
                    needs_final.add(pid)
                elif row["status"] == "PASS":
                    needs_final.discard(pid)
            elif pid in needs_final and row["status"] == "PASS":
                continue
            yield number, pid, row, batch["final"]


def summarize(inventory, rounds, *, audited=False, invalid=(), complete=True):
    """Count a transition once per current frozen scenario and a repair once per round."""
    counts, causes = Counter(), Counter()
    first, latest, valid = {}, {}, {}
    repaired, regressed, effective = set(), set(), set()
    missing = set()
    for number, pid, row, final in _verdicts(inventory, rounds):
        status = row["status"]
        latest[pid] = (status, final)
        if row["route"]:
            causes[row["route"]] += 1
        if status == "BLOCKED":
            continue
        first.setdefault(pid, status)
        previous = valid.get(pid)
        if previous and all(previous.get(k) == row.get(k) for k in ("source", "oracle")):
            if previous["status"] == "FAIL" and status == "PASS":
                repaired.add(pid)
                change = repair_context.verified(previous, row)
                if change is None:
                    missing.add(number)
                elif change:
                    effective.add(number)
            elif previous["status"] == "PASS" and status == "FAIL":
                regressed.add(pid)
        valid[pid] = row

    scenarios = []
    for pid in sorted(inventory):
        status, final = latest.get(pid, ("UNTESTED", False))
        if pid in latest and pid in invalid:
            status = "INVALIDATED"
        elif status == "PASS" and not (audited and final):
            status = "PROVISIONAL"
        counts[status] += 1
        scenarios.append(dict(id=pid, current=status, first=first.get(pid) if complete else None,
                              failedThenPassed=pid in repaired if complete else None,
                              regressed=pid in regressed if complete else None))
    passed = sum(status == "PASS" for status in first.values())
    return dict(current=dict(declared=len(inventory), passed=counts["PASS"],
                             provisional=counts["PROVISIONAL"], failed=counts["FAIL"],
                             blocked=counts["BLOCKED"], untested=counts["UNTESTED"],
                             invalidated=counts["INVALIDATED"],
                             passRate=counts["PASS"] / len(inventory) if inventory else None),
                history=dict(complete=complete, firstTested=len(first) if complete else None,
                             firstPassed=passed if complete else None,
                             firstPassRate=passed / len(first) if first and complete else None,
                             failedThenPassed=len(repaired) if complete else None,
                             regressed=len(regressed) if complete else None,
                             effectiveRounds=len(effective) if complete and not (missing - effective) else None,
                             causes=dict(causes) if complete else None), scenarios=scenarios)


def _code(spec, files, links):
    if "implementationTrace" not in spec:
        return files
    return {link["targetRef"]: link["implementation"]["snippetSha256"] for link in links
            if link["pathId"] == spec["id"] and link["implementation"]["path"] in files
            and link["implementation"]["sha256"] == files[link["implementation"]["path"]]}


def run_round(cases, gaps, mapping, manifest, builds, links=()):
    """Summarize a completed comparison without retaining observations or answers."""
    failures = {gap["id"]: gap["route"] for gap in gaps}
    outcomes = {}
    for case in cases:
        pid = case["id"]
        files = {f: manifest[f] for f in mapping[pid]}
        outcomes[pid] = _outcome(gov.digest(case), failures.get(pid), files,
                                 builds.get((pid, "source")), builds.get((pid, "target")),
                                 spec=case, links=links)
        if repair_context.tracked(case):
            outcomes[pid]["fileBasis"] = repair_context.file_basis(files)
    for gap in gaps:
        outcomes[gap["id"]].setdefault("differences", []).extend(joint.differences(gap))
    for case in cases:
        outcome = outcomes[case["id"]]
        if (outcome.get("spans") or case.get("acceptanceGoals")) and outcome.get("differences"):
            outcome["repairTargets"] = repair_context.targets(case, outcome["differences"], links)
    return dict(final=True, outcomes=outcomes)


def run_summary(cases, rounds, result):
    inventory = {c["id"]: gov.digest(c) for c in cases}
    if result["status"] not in ("PASS", "NEEDS_REPLAN"):
        reason = result.get("route", "ENVIRONMENT")
        affected = {}
        # A single unverified assertion routes the whole preflight to review.
        # Keep independent capability gaps and skipped cases assigned to TEST.
        for issue in result.get("issues", []):
            if isinstance(issue, dict) and issue.get("caseId") in inventory:
                pid = issue["caseId"]
                if affected.get(pid) != "REVIEW":
                    affected[pid] = issue.get("route", "TEST")
        for item in result.get("sourceConflicts", []):
            affected[item["id"] if isinstance(item, dict) else item] = "SOURCE"
        if "caseId" in result:
            affected[result["caseId"]] = reason
        blocked = {pid: _outcome(stamp, affected.get(pid, reason)) for pid, stamp in inventory.items()
                   if not affected or pid in affected}
        rounds = [*rounds, dict(final=True, outcomes=blocked)]
    return summarize(inventory, rounds, audited=result["status"] == "PASS")


def _evidence(root, check, cache):
    """Read only the files bound by this command. A shared command may cover many paths."""
    name = check["logPath"]
    if name not in cache:
        receipt = name + ".receipt.json"
        refs = {name: check["logSha256"]}
        records = {}
        file = gov.local(root, receipt)
        if file.is_file():
            refs[receipt] = gov.sha(file)
            ref = gov.read(file).get("observations")
            if ref and ref.get("sha256"):
                refs[ref["path"]] = ref["sha256"]
                records = gov.read(gov.artifact(root, ref))
        junit = gov.local(root, name + ".junit.json")
        if junit.is_file():
            refs[name + ".junit.json"] = gov.sha(junit)
            refs.update(gov.read(junit)["reports"])
        cache[name] = refs, records
    return cache[name]


def _interaction_oracle(tree, options):
    """Use the comparator's active control inventory, excluding capture metadata."""
    from interaction_coverage import source_expectations
    return gov.digest(sorted(map(gov.digest, source_expectations(tree, options))))


def _measure(root, check, path, cache):
    refs, records = _evidence(root, check, cache)
    refs = refs.copy()
    builds = {}
    pair = records[path["id"]] if "input" in path else {}
    source_tree = fidelity = None
    inferred = {}
    observations = [(side, raw) for side, raw in pair.items() if side != "targetRepeats"]
    observations.extend(("target", raw) for raw in pair.get("targetRepeats", []))
    for side, raw in observations:
        data, files = evidence.resolve_sources(root, path, side, raw)
        refs.update(files)
        if "visualChecks" in path:
            for ref in evidence.fidelity_checks.references(data):
                refs[ref["path"]] = ref["sha256"]
        channels = evidence.media_channels(path) | evidence.tree_names(path, data)
        if ("plannedCaseId" in path or "visualChecks" in path) and side == "target" and "mediaComparison" in data:
            channels.add("mediaComparison")
        if side == "source":
            source_tree = data.get("tree")
            fidelity = evidence.fidelity_checks.oracle(path, data, root)
            if repair_context.tracked(path) and path.get("actionChecks"):
                if path.get("acceptanceGoals"):
                    fidelity = gov.digest([fidelity, evidence.acceptance_goals.timings(path, data)])
                fidelity = gov.digest([fidelity, [frame["tree"] for frame in data["actionEvidence"]["frames"]]])
            if "plannedCaseId" in path:
                # Unasserted values use the actual source observation as the oracle.
                # Changing that value alone must never create a verified repair.
                for channel in set(path["channels"]) - path["expected"].keys():
                    if channel in ("screenshot", "after", "tree"):
                        if channel == "tree" or not evidence.app_content.policy(path):
                            inferred[channel] = data[channel]["sha256"]
                    elif channel != "video":
                        inferred[channel] = data["observations"][channel]
        for key in channels:
            ref = data[key]
            refs[ref["path"]] = ref["sha256"]
        if evidence.requires_build(path, side):
            ref = data["build"]
            gov.require(builds.setdefault(side, ref["sha256"]) == ref["sha256"], "changed repeated build")
            refs[ref["path"]] = ref["sha256"]
    # Interaction expectations come from the measured source tree, which may
    # change even when the application binary and the plan have not changed.
    oracle = None
    if "interactionCoverage" in path:
        source = gov.read(gov.artifact(root, source_tree))
        oracle = _interaction_oracle(source, path["interactionCoverage"])
    if fidelity:
        oracle = gov.digest([oracle, fidelity])
    if inferred:
        oracle = gov.digest([oracle, inferred])
    return refs, builds, oracle


def slice_round(root, state, plan, document, findings, passed):
    """Keep the verdict with its journal event, never in the retry or approval state."""
    rows = {row["acceptanceId"]: row for row in document["acceptanceResults"]}
    outcomes, cache, unchanged = {}, {}, {}
    tests = {a["target"] for p in plan["paths"] for a in p["assets"] if "target" in a}
    ledger = gov.read(gov.local(root, "implementation_ledger.json"))
    targets = {e["acceptanceId"]: e.get("targets", []) for e in ledger["entries"]
               if e["status"] == "implemented"}
    facets = None
    links = []
    if state.get("implementationTraceSha256"):
        stamp = state["implementationTraceSha256"]
        file = gov.local(root, "frozen/" + stamp + ".json")
        if gov.sha(file) == stamp:
            links = gov.read(file)["links"]
    for path in plan["paths"]:
        pid, aid = path["id"], path["acceptanceId"]
        if aid not in rows:
            continue
        row = rows[aid]
        checks = replay.checks_for(path, row, document["checks"])
        if pid in findings:
            route = findings[pid]["route"]
        elif checks and all(c["executed"] and c["exitCode"] == 0 for c in checks) and (
                passed or ("input" in path and row["status"] == "PASS")):
            route = None
        else:
            # An unscoped command error alone cannot establish a business defect.
            route = "ENVIRONMENT" if row["status"] == "BLOCKED" else "TEST"
        if route is None and not passed and (path["facets"] or path["testIds"]):
            # Facets and JUnit membership are only verified for an approved submission.
            route = "TEST"
        allowed = {f for t in plan["tasks"] if t["acceptanceId"] == aid for f in t["writeFiles"]}
        files = {r["path"]: r["sha256"] for r in targets.get(aid, []) if isinstance(r, dict)
                 and r.get("path") in allowed
                 and r["path"] not in tests and r.get("sha256") == state["baseline"].get(r["path"])}
        mixed = repair_context.tracked(path) and repair_context.mixed_failure(findings.get(pid, {}))
        if not passed and (route == "IMPLEMENTATION" or mixed) and files:
            # Rejections do not run the controller's approval-time baseline check.
            if aid not in unchanged:
                actual = gov.baseline(plan, root.parent, [aid])
                unchanged[aid] = all(state["baseline"].get(k) == v for k, v in actual.items())
            if not unchanged[aid]:
                files = {}
        refs = {c["logPath"]: c["logSha256"] for c in checks if c["executed"]}
        builds, oracle = {}, None
        if route in (None, "IMPLEMENTATION") or mixed:
            for check in checks:
                if not check["executed"]:
                    continue
                bound, builds, oracle = _measure(root, check, path, cache)
                refs.update(bound)
        if route is None and path["facets"]:
            name = f"observations-r{state['revision']}.json"
            if facets is None:
                file = gov.local(root, name)
                facets = gov.sha(file), gov.read(file)["paths"]
            refs[name] = facets[0]
            ref = facets[1][pid]["evidence"]
            refs[ref["path"]] = ref["sha256"]
        if "implementationTrace" in path and state.get("implementationTraceSha256"):
            refs["frozen/" + stamp + ".json"] = stamp
        item = _outcome(_identity(path, state), route, files, builds.get("source"), builds.get("target"),
                        spec=path, links=links)
        if mixed:
            item["measuredDefect"] = True
        if oracle:
            item["oracle"] = oracle
        differences = joint.measured(findings.get(pid))
        if differences:
            item["differences"] = differences
            if repair_context.tracked(path):
                item["repairTargets"] = repair_context.targets(path, differences, links)
        outcomes[pid] = dict(item, refs=refs)
    return dict(final=state["workflowStatus"] == "final_validating", outcomes=outcomes)


def record(root, state, model, document, findings, passed):
    # Failure to enrich an event must not change the outcome of validation.
    try:
        model["scenarioRound"] = slice_round(root, state, model["plan"], document, findings, passed)
        for pid, goals in model.get("goalReports", {}).items():
            model["scenarioRound"]["outcomes"][pid]["goals"] = goals
    except _MISSING:
        model["scenarioRound"] = None


def _recorded(batch):
    """An absent or partial measurement is unknown, never a historical zero."""
    if not isinstance(batch, dict) or type(batch.get("final")) is not bool:
        return False
    rows = batch.get("outcomes")
    if not isinstance(rows, dict) or not rows:
        return False
    for row in rows.values():
        if not isinstance(row, dict) or not row.get("identity") or not isinstance(row.get("refs"), dict):
            return False
        if "route" not in row or row["route"] not in (
                None, "IMPLEMENTATION", "ENVIRONMENT", "TEST", "DATA", "REVIEW", "SOURCE"):
            return False
        if row.get("status") != _outcome(row["identity"], row["route"])["status"]:
            return False
        if row.get("code") and not row.get("files"):
            return False
    return True


def _review_bindings(root, state, plan, latest, issues, adapter):
    """Require the recorded final references to cover the original command observations."""
    final = gov.read(gov.local(root, "validation_result.json"))
    rows = {r["acceptanceId"]: r for r in final["acceptanceResults"]}
    cache = {}
    for path in plan["paths"]:
        pid = path["id"]
        if pid in issues:
            continue
        try:
            recorded = latest[pid][0]["refs"]
            checks = replay.checks_for(path, rows[path["acceptanceId"]], final["checks"])
            gov.require(checks, "missing final checks")
            for check in checks:
                if adapter == "generic":
                    gov.require(check["logPath"] + ".receipt.json" in recorded, "missing command receipt")
                if path["testIds"]:
                    gov.require(check["logPath"] + ".junit.json" in recorded, "missing test receipt")
                refs, builds, oracle = _measure(root, check, path, cache)
                if path.get("acceptanceGoals"):
                    row = latest[pid][0]
                    gov.require(row.get("source") == builds.get("source") and row.get("build") == builds.get("target")
                                and row.get("oracle") == oracle, "metric evidence differs from final observation")
                gov.require(all(recorded.get(k) == v for k, v in refs.items()), "partial final references")
            if path["facets"]:
                name = f"observations-r{state['revision'] - 1}.json"
                ref = gov.read(gov.local(root, name))["paths"][pid]["evidence"]
                gov.require(name in recorded and recorded.get(ref["path"]) == ref["sha256"], "missing facet")
            if "implementationTrace" in path and state.get("implementationTraceSha256"):
                stamp = state["implementationTraceSha256"]
                gov.require(recorded.get("frozen/" + stamp + ".json") == stamp, "missing trace")
        except _MISSING:
            issues[pid] = dict(reason="HISTORY")


def _timeline(state, plan, events):
    """Use only measurements bound to the current plan and retain gaps in history."""
    inventory = {p["id"]: _identity(p, state) for p in plan["paths"]}
    owners = {t["acceptanceId"]: t["sliceId"] for t in plan["tasks"]}
    slices = {p["id"]: owners[p["acceptanceId"]] for p in plan["paths"]}
    rounds, baselines, reopened = [], [], {}
    complete, unknown_before = True, 0
    for batch, baseline in events:
        if isinstance(batch, dict) and isinstance(batch.get("reopened"), set):
            reopened.update(dict.fromkeys(batch["reopened"], len(rounds)))
            continue
        if not _recorded(batch):
            complete = False
            unknown_before = len(rounds)
            continue
        rounds.append(dict(batch, outcomes={pid: row for pid, row in batch["outcomes"].items()
                                           if row["identity"] == inventory.get(pid)}))
        baselines.append(baseline)
    audited = state["workflowStatus"] == "complete"
    last = {pid: (number, row, final) for number, pid, row, final in _verdicts(inventory, rounds)}
    latest = {}
    for pid, (number, row, final) in last.items():
        if number < unknown_before or (audited and (not final or number != len(rounds) - 1)):
            continue
        if row["status"] == "PASS" and number < reopened.get(slices[pid], 0):
            continue
        latest[pid] = (row, baselines[number])
    if audited and latest.keys() != inventory.keys():
        complete = False
    return inventory, rounds, latest, complete


def _delivery(root, state, context, plan, latest, issues, complete):
    if context is None:
        return delivery_review.unknown(state["workflowStatus"], "INPUT")
    if state["workflowStatus"] == "complete" and complete and len(issues) < len(plan["paths"]):
        try:
            _review_bindings(root, state, plan, latest, issues, context.adapter)
        except _MISSING:
            return delivery_review.unknown(state["workflowStatus"], "HISTORY")
    return delivery_review.slice_report(state, plan, latest, issues.copy(), complete)


def slice_snapshot(root, state, events, context, *, review=True):
    """Keep freshness, verdicts, references and candidate repairs on the same revision."""
    try:
        plan = gov.plan_for(root, state)
    except _MISSING:
        return dict(plan={"paths": []}, rounds=[], latest={},
                    review=delivery_review.unknown(state["workflowStatus"], "PLAN"),
                    summary=dict(current=None, history=dict(complete=False), scenarios=[]))
    inventory, rounds, latest, complete = _timeline(state, plan, events)
    issues = delivery_review.slice_issues(root, context, state, plan, latest)
    verdict = _delivery(root, state, context, plan, latest, issues, complete) if review else None
    summary = summarize(inventory, rounds, audited=state["workflowStatus"] == "complete",
                        invalid=issues.keys() | (inventory.keys() - latest.keys()), complete=complete)
    return dict(plan=plan, rounds=rounds, latest={k: row for k, (row, _) in latest.items()},
                review=verdict, summary=summary)


def slice_summary(root, state, events, context=None, *, delivery=False):
    """Read only the verified event chain and current inputs. No controller transitions."""
    data = slice_snapshot(root, state, events, context, review=delivery)
    return data["review" if delivery else "summary"]
