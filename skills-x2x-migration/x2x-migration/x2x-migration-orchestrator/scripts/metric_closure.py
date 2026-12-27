"""Join frozen metric obligations to a single execution and report outstanding work."""
from collections import Counter
import metric_policy

import acceptance_goals
import build_groups
import governance as gov
import stability


def _measurement(rule, result, *, diagnostic=False):
    """Recheck the resolved contract and bound without accepting a supplied verdict alone."""
    if not isinstance(result, dict) or not stability.valid(result, allow_partial=diagnostic):
        return "MISSING"
    unit = acceptance_goals.unit(rule)
    declared = dict(rule, unit=unit, operator=metric_policy.operator(rule))
    observed = {k: v for k, v in result.items() if k not in ("status", "value", "excess", "samples", "ratioSamples", "sourceBasis", "requiredSamples", "stateSamples")}
    value = result.get("value")
    if not gov.same(declared, observed) or type(value) not in (int, float) or not 0 <= value < float("inf"):
        return "MISSING"
    value = metric_policy.reading(result)
    excess = metric_policy.gap(rule, value)
    if type(result.get("excess")) not in (int, float) or result["excess"] != excess:
        return "MISSING"
    if not metric_policy.passes(rule, value):
        return "OVER" if result.get("status") == "FAIL" else "MISSING"
    return "MET" if result.get("status") == "PASS" else "MISSING"


def incomplete(specs, batch):
    """Only the last formal replay can discharge a goal. Distinct build groups may coexist."""
    invalid, groups = set(), {}
    for spec in specs:
        rules = spec.get("acceptanceGoals")
        if not rules:
            continue
        pid = spec["id"]
        row = (batch or {}).get("outcomes", {}).get(pid, {})
        goals = row.get("goals", {})
        proof = row.get("preview", {})
        if (not batch or batch.get("final") is not True or row.get("status") != "PASS"
                or row.get("route") or not isinstance(proof, dict) or proof.get("partial") or not isinstance(goals, dict)
                or len(goals) != len(rules) or set(goals) != {r["id"] for r in rules}
                or not all(isinstance(row.get(k), str) and row[k] and row[k] == proof.get(field) for k, field in (
                    ("source", "sourceBuild"), ("build", "targetBuild"), ("code", "targetCode")))
                or proof.get("repairReview", {}).get("open")
                or not stability.consistent(goals, proof)
                or any(_measurement(r, goals.get(r["id"])) != "MET" for r in rules)):
            invalid.add(pid)
            continue
        groups[pid] = dict(builds={side: dict(group=name, sha256=row["source" if side == "source" else "build"])
                                   for side, name in spec.get("buildGroups", {}).items()})
    _, conflicts = build_groups.reconcile(groups)
    for conflict in conflicts:
        invalid.update(conflict["paths"])
    return sorted(invalid)


def _latest(paths):
    """Rebuild one formal batch from history instead of merging per-path best attempts."""
    latest = {p["id"]: p["goalHistory"][-1] for p in paths if p.get("goalHistory")}
    number = max((event["round"] for event in latest.values()), default=0)
    outcomes = {pid: dict(event, status=event["verdict"]) for pid, event in latest.items()
                if event["round"] == number and event.get("final") is True}
    return set(incomplete(paths, dict(final=True, outcomes=outcomes)))


def _diagnostic(rule, goal, last):
    """A truncated series can establish a defect, never a pass. Verify each metric independently."""
    key = rule["id"]
    proof = last.get("preview", {})
    partial = key in proof.get("partial", [])
    state = _measurement(rule, goal, diagnostic=partial)
    if state == "MISSING" or not all(last.get(k) and last[k] == proof.get(field) for k, field in (
            ("source", "sourceBuild"), ("build", "targetBuild"), ("code", "targetCode"))):
        return "MISSING"
    count = len(goal.get("samples", [goal["value"]]))
    required = goal.get("requiredSamples", count)
    if partial != (count < required) or partial and state != "OVER":
        return "MISSING"
    stamps = proof.get("measurementStamps", {})
    recorded = proof.get("stability", {})
    if ("samples" in goal or "stateSamples" in goal or "ratioSamples" in goal or key in stamps) and (
            stamps.get(key) != stability.measurement_stamp(goal)):
        return "MISSING"
    if ("samples" in goal or key in recorded or "sampleLayer" in proof) and (
            proof.get("sampleLayer") != str(required) or not gov.same(recorded.get(key), stability.summary(goal))):
        return "MISSING"
    return state


def matrix(paths, current):
    """One row per path and goal, with prior values for diagnosis only."""
    paths = [p for p in paths if p.get("acceptanceGoals")]
    if not paths:
        return None
    invalid = _latest(paths) if current else set()
    rows, affected = [], set()
    for path in paths:
        history = path.get("goalHistory", [])
        last = history[-1] if history else {}
        preview = last.get("preview", {})
        for rule in path.get("acceptanceGoals", []):
            key = rule["id"]
            series = [event["goals"].get(key, {}) for event in history]
            goal = series[-1] if series else {}
            state = _measurement(rule, goal)
            partial = key in preview.get("partial", [])
            if path["status"] in ("INVALIDATED", "BLOCKED", "UNTESTED") or last.get("verdict") == "BLOCKED":
                state = "MISSING"
            elif path["status"] == last.get("verdict") == "FAIL":
                state = _diagnostic(rule, goal, last)
            elif partial or path["id"] in invalid:
                state = "MISSING"
            verified = (current and last.get("final") and path["status"] == last.get("verdict") == "PASS"
                        and state == "MET")
            if not verified and path.get("sliceId"):
                affected.add(path["sliceId"])
            effect = preview.get("effects", {}).get(key, {})
            strategy = preview.get("strategies", {}).get(key, {})
            action = strategy.get("action", effect.get("action"))
            if state == "MISSING":
                action = "REMEASURE"
            elif state == "OVER" and partial:
                action = "REPAIR_AND_REMEASURE"
            elif state == "OVER" and not action:
                action = "CHECK_CAUSE"
            baseline = preview.get("metricHistory", {}).get(key)
            initial = baseline.get("first") if baseline is not None else next(
                (g["value"] for g in series if _measurement(rule, g) != "MISSING"), None)
            rows.append(dict(pathId=path["id"], sliceId=path.get("sliceId"), goalId=key,
                             dimension=rule["dimension"], metric=rule["metric"], unit=acceptance_goals.unit(rule),
                             threshold=rule["threshold"], operator=metric_policy.operator(rule),
                             initial=initial, best=(baseline or {}).get("best"),
                             bestBuild=(baseline or {}).get("bestBuild"), coverage=rule.get("coverage"),
                             samples=goal.get("samples"), ratioSamples=goal.get("ratioSamples"),
                             sourceBasis=goal.get("sourceBasis"),
                             stability=preview.get("stability", {}).get(key), requiresResampling=partial,
                             improvedStates=preview.get("improvedStates", {}).get(key, []),
                             repairIds=sorted(rid for rid, task in preview.get("repairReview", {}).get("open", {}).items()
                                              if task["goalId"] == key),
                             stateSamples=goal.get("stateSamples"),
                             regressedStates=preview.get("regressedStates", {}).get(key, []),
                             newFailures=preview.get("newFailures", []),
                             value=goal.get("value") if state != "MISSING" else None,
                             excess=goal.get("excess") if state != "MISSING" else None,
                             status=state, verified=bool(verified), trend=preview.get("decision"),
                             transition=preview.get("transitions", {}).get(key),
                             regressed=key in preview.get("regressed", []), action=action,
                             targetCode=preview.get("targetCode"), targetBuild=preview.get("targetBuild"),
                             sourceBuild=preview.get("sourceBuild")))
    counts = Counter(r["status"] for r in rows)
    verified = sum(r["verified"] for r in rows)
    return dict(required=len(rows), measured=len(rows)-counts["MISSING"], met=counts["MET"],
                over=counts["OVER"], missing=counts["MISSING"], verified=verified,
                requiresResampling=sum(r["requiresResampling"] for r in rows),
                regressed=sum(r["regressed"] for r in rows), affectedSlices=sorted(affected),
                converged=verified == len(rows), rows=rows)
