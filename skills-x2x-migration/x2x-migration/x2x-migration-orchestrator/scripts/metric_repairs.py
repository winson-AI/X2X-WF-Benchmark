"""Join controller measurements to repair obligations within a frozen path."""
from collections import defaultdict

import metric_history
import metric_policy
import governance as gov
import stability


def checkpoint(issue):
    step = issue.get("step") or issue.get("stepId")
    frame = issue.get("frame")
    if frame and frame not in ("screenshot", "after"):
        return "frame:" + frame
    if step:
        return stability.state_key(step)
    return "before" if issue.get("phase") == "before" or frame == "screenshot" else "after"


def _key(goal, state):
    # The containing path owns the ID. Changing a reading must not rename the task.
    return gov.digest([goal["id"], state if "phase" in goal else None])


def bind(target):
    issue = target["issue"]
    point = target["checkpoint"] = checkpoint(issue)
    goal = issue.get("goal")
    if goal:
        target["repairId"] = _key(goal, point)
        target["recheck"] = _plan(target, goal, point)


def _plan(target, goal, point):
    refs = {link["targetRef"] for link in target["anchors"]}
    if ref := goal.get("repair", {}).get("targetRef"):
        refs.add(ref)
    return dict(goalId=goal["id"], checkpoint=point, threshold=goal.get("threshold"), operator=metric_policy.operator(goal),
                sourceBasis=goal.get("sourceBasis"), targetRefs=sorted(refs),
                replayStates=sorted(goal.get("stateSamples", {})) or [point],
                binding="TRACE" if refs else "COMPONENT" if target["components"] else "PATH")


def _mapped(target, goal, point, value):
    issue = target["issue"]
    location = checkpoint(issue)
    if (location != target.get("checkpoint") or point is not None and point != location
            or not metric_history.comparable(issue.get("goal", {}), goal)
            or not gov.same(target.get("recheck"), _plan(target, goal, location))):
        return False
    if any(goal[k] != issue.get(k) for k in ("component", "frame", "region") if k in goal):
        return False
    if "step" in goal and goal["step"] != issue.get("step", issue.get("stepId")):
        return False
    if point is None:
        return (gov.same(issue["goal"].get("value"), value)
                and metric_policy.reading(issue["goal"]) == metric_policy.reading(goal))
    excess = None if value is None else metric_policy.gap(goal, value)
    return ("stateValue" in issue and "stateExcess" in issue
            and gov.same([issue["stateValue"], issue["stateExcess"]], [value, excess]))


def _basis(row, goal):
    # Bind the source and replay inputs independently of the target build and sample count.
    sample = row.get("sampleIdentity") or row.get("metricIdentity") or row.get("identity")
    return gov.digest([row.get("source"), row.get("oracle"), sample, metric_history.identity(goal),
                       sorted(goal.get("stateSamples", {}))])


def _representatives(entries, combined, point):
    # Preserve duplicates within a single observation and contract mismatches for review.
    if (len({gap["sampleIndex"] for gap, _ in entries}) != len(entries)
            or any(not metric_history.comparable(issue["goal"], combined) for _, issue in entries)):
        return entries
    peak = stability.state_peaks(combined).get(point) if point is not None else metric_policy.reading(combined)
    for gap, issue in entries:
        actual = issue.get("stateValue") if point is not None else metric_policy.reading(issue["goal"])
        if peak == actual:
            return [(gap, issue)]
    return entries


def repeated_gaps(samples, reports):
    """One repair per failing selector. Keep the actual worst observation, never the last by default."""
    grouped, items = defaultdict(list), []
    for index, gaps in enumerate(samples, 1):
        for gap in gaps:
            item = dict(gap, sampleIndex=index)
            details = gap.get("actual")
            scoped = ("expected" not in gap and gap["channel"] in ("visualChecks", "layoutChecks", "actionTiming")
                      and isinstance(details, list) and bool(details))
            items.append((item, scoped))
            if not scoped:
                continue
            item["actual"] = []
            for issue in details:
                goal = issue.get("goal") if isinstance(issue, dict) else None
                if goal:
                    state = checkpoint(issue) if "phase" in goal else None
                    grouped[gap["id"], goal["id"], state].append((item, issue))
                else:
                    item["actual"].append(issue)
    for (cid, gid, point), entries in grouped.items():
        for gap, issue in _representatives(entries, reports[cid][gid], point):
            gap["actual"].append(issue)
    seen, result = {}, []
    for gap, scoped in items:
        if scoped and not gap["actual"]:
            continue
        key = gov.digest({k: v for k, v in gap.items() if k != "sampleIndex"})
        if seen.setdefault(key, gap["sampleIndex"]) == gap["sampleIndex"]:
            result.append(gap)
    return result


def review(previous, row, replayed):
    """A disappearing finding alone cannot close a repair. Require its measured counterpart."""
    proof = row["preview"]
    prior = (previous or {}).get("preview", {}).get("repairReview", {}).get("open", {})
    if not prior and "repairTargets" not in row and not any(d.get("goal") for d in row.get("differences", [])):
        return
    targets = defaultdict(list)
    for target in row.get("repairTargets", []):
        if "repairId" in target:
            targets[target["repairId"]].append(target)
    pending, added, regressed, unmapped, conflicts = dict(prior), [], [], [], []
    for key, goal in row["goals"].items():
        points = stability.state_peaks(goal) if "phase" in goal else {None: goal["value"]}
        basis = _basis(row, goal)
        for point, value in points.items():
            rid = _key(goal, point)
            if rid in prior and (prior[rid].get("basis") != basis or not metric_policy.retains_bound(prior[rid], goal)):
                conflicts.append(rid)
                continue
            if metric_policy.passes(goal, metric_policy.reading(goal) if point is None else value):
                if rid in prior and replayed and stability.valid(goal):
                    del pending[rid]
                continue
            matches = targets.get(rid, [])
            mapped = len(matches) == 1 and _mapped(matches[0], goal, point, value)
            if not mapped:
                unmapped.append(rid)
            if rid not in prior:
                added.append(rid)
            pending[rid] = dict(goalId=key, checkpoint=matches[0]["checkpoint"] if mapped else point,
                                sourceBasis=goal.get("sourceBasis"), basis=basis, value=value,
                                threshold=goal["threshold"], operator=metric_policy.operator(goal),
                                requiresResampling=key in proof.get("partial", []))
            if point in proof.get("regressedStates", {}).get(key, []) or (
                    point is None and key in proof.get("regressed", [])):
                regressed.append(rid)
    if prior or pending or targets:
        proof["repairReview"] = dict(open=pending, resolved=sorted(prior.keys() - pending.keys()),
                                     regressed=sorted(regressed), unmapped=sorted(unmapped),
                                     conflicts=sorted(conflicts), added=sorted(added))
