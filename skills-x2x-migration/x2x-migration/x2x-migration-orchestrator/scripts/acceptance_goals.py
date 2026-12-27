"""Frozen, additive bounds over controller measurements, shared by both execution modes."""
from fractions import Fraction

import governance as gov
import metric_policy
import metric_history
import stability
from behavior_evidence import timestamp


def _number(value):
    return type(value) in (int, float) and 0 <= value < float("inf")


def _schema(goal):
    name = goal.get("metric")
    gov.require(isinstance(name, str), "missing metric")
    if "provider" not in goal:
        gov.require(name in metric_policy.METRICS, "unknown acceptance metric")
        return metric_policy.METRICS[name]
    definition = goal["provider"]
    metric_policy.validate_provider(definition)
    keys = list(definition["weights"])
    gov.require(metric_policy.custom_name(name), "invalid metric inputs")
    dimension, channel, _, _, required, optional = metric_policy.METRICS[keys[0]]
    return dimension, channel, definition["unit"], metric_policy.upper_limit(goal), required, optional


def unit(goal):
    return _schema(goal)[2]


def validate(spec, stills):
    if "acceptanceGoals" not in spec:
        return
    goals = spec["acceptanceGoals"]
    gov.require(isinstance(goals, list) and goals, "empty acceptance goals")
    visual = spec.get("visualChecks", {})
    ids, bindings = set(), set()
    for goal in goals:
        gov.require(isinstance(goal, dict), "invalid goal")
        dimension, _, unit, _, required, optional = _schema(goal)
        name = gov.text(goal.get("id"), "acceptance goal id")
        gov.require(name not in ids and required <= goal.keys()
                    and goal.keys() <= required | optional | {"id", "metric", "threshold", "dimension",
                                                            "unit", "operator", "minImprovement", "required", "provider", "repair", "coverage"}
                    and goal.get("dimension") == dimension and goal.get("unit", unit) == unit
                    and metric_policy.valid_bound(goal) and goal.get("required", True) is True
                    and _number(goal.get("minImprovement", 0)),
                    "invalid acceptance goal: " + name)
        if "coverage" in goal:
            coverage = goal["coverage"]
            gov.require(isinstance(coverage, dict) and coverage.keys() == {"rule", "interactive"}
                        and type(coverage["interactive"]) is bool
                        and (dimension == "DOM" or not coverage["interactive"]), "invalid metric coverage")
            gov.text(coverage["rule"], "coverage rule")
        if "repair" in goal:
            metric_history.validate(goal["repair"], spec)
        ids.add(name)
        keys = (required | optional) & goal.keys()
        binding = (goal["metric"], tuple((k, gov.text(goal[k], "goal selector")) for k in sorted(keys)))
        gov.require(binding not in bindings, "duplicate goal binding")
        bindings.add(binding)
        if dimension == "UI":
            valid = "visualChecks" in spec and goal["frame"] in {*stills, *(r["id"] for r in visual.get("frames", []))}
            if "region" in goal:
                valid = valid and any(r["id"] == goal["region"] for r in visual.get("regions", []))
        elif dimension == "DOM":
            timeline = "phase" in goal
            gov.require(not timeline or goal["phase"] in ("timeline", "before") and "step" not in goal
                        or goal.get("phase") == "transition" and goal.get("step") in
                        {check["id"] for check in spec.get("actionChecks", [])},
                        "invalid timeline selector")
            group = "transitions" if timeline else "components"
            valid = any(r["id"] == goal["component"] and (timeline or r.get("step") == goal.get("step"))
                        for r in spec.get("layoutChecks", {}).get(group, []))
        else:
            valid = any(r["id"] == goal["step"] for r in spec.get("actionChecks", []))
        gov.require(valid, "unbound acceptance goal: " + name)


def timings(spec, row, *, available=False):
    """Bind durations to adjacent action frames. Optional history adds no timing requirement."""
    required = {g["step"] for g in spec.get("acceptanceGoals", []) if g["dimension"] == "Path"}
    if not required and not available:
        return {}
    record = row.get("actionEvidence", {})
    gov.require(isinstance(record, dict), "missing action timing evidence")
    checks = spec.get("actionChecks", [])
    steps, frames = record.get("steps"), record.get("frames")
    if not (isinstance(steps, list) and len(steps) == len(checks)
            and isinstance(frames, list) and len(frames) == len(steps) + 1):
        gov.require(not required, "incomplete action timing sequence")
        return {}
    # Native evidence without metadata historically uses execution-relative milliseconds.
    # An explicitly different unit or mixed origins cannot become a reusable source baseline.
    origin = row.get("clockOrigin", record.get("clockOrigin", "execution-start"))
    if origin not in ("relative", "execution-start", "video-start") or any(
            part.get("timeUnit", "ms") != "ms" or part.get("clockOrigin", origin) != origin
            for part in (row, record, *steps, *frames) if isinstance(part, dict)):
        gov.require(not required, "inconsistent checkpoint timing metadata")
        return {}
    durations = {}
    for i, check in enumerate(checks):
        key = check.get("id")
        if not key or (not available and key not in required):
            continue
        if not all(isinstance(r, dict) for r in (steps[i], frames[i], frames[i+1])):
            gov.require(key not in required, "incomplete action timing sequence")
            continue
        times = frames[i].get("at"), steps[i].get("triggerAt"), frames[i+1].get("at")
        if steps[i].get("id") == key and all(map(timestamp, times)) and times[0] <= times[1] < times[2]:
            durations[key] = str(Fraction(str(times[2])) - Fraction(str(times[1])))
    gov.require(required <= durations.keys(), "missing or invalid checkpoint timing")
    return durations


def geometry(left, right):
    """Subtract decimal layout coordinates before rounding a final measurement."""
    x, y, r, b = (Fraction(str(t)) - Fraction(str(s)) for s, t in zip(left, right))
    return dict(dx=float(x), dy=float(y), dw=float(r-x), dh=float(b-y))


def geometry_sample(left, right):
    delta = geometry(left["bounds"], right["bounds"])
    return dict(geometry=delta, maxPositionDelta=max(abs(delta["dx"]), abs(delta["dy"])),
                maxSizeDelta=max(abs(delta["dw"]), abs(delta["dh"])))


def layout_basis(component, node):
    return [component.get("source"), component.get("factRef"), node["bounds"], node["visible"],
            node["state"], node["owner"]]


def _timeline_sample(goal, source, target, spec):
    """Apply the provider per actual checkpoint, then take the worst source-visible state."""
    key = None, goal["component"]
    component = next(c for c in spec["layoutChecks"]["transitions"] if c["id"] == goal["component"])
    steps = [None, *(c["id"] for c in spec["actionChecks"])]
    gov.require(len(source) == len(target) == len(steps), "incomplete transition comparison")
    basis, points = [], []
    for step, left, right in zip(steps, source, target):
        if key not in left or goal["phase"] != "timeline" and step != goal.get("step"):
            continue
        node = left[key]
        basis.append([step, *layout_basis(component, node)])
        metrics = geometry_sample(node, right[key]) if key in right and "bounds" in right[key] else {}
        points.append(dict(metrics, phase="transition" if step else "before", step=step,
                           peak=metric_policy.measure(goal, metrics)))
    gov.require(points, "unobserved source transition")
    points.sort(key=lambda p: metric_policy.worst_key(goal, p["peak"]), reverse=True)
    return dict(peak=points[0]["peak"], points=points, sourceBasis=gov.digest(basis),
                stateSamples={stability.state_key(p["step"]): [p["peak"]] for p in points})


def evaluate(spec, results, source, target):
    for goal in spec.get("acceptanceGoals", []):
        dimension, channel, unit, _, required, optional = _schema(goal)
        report = results.setdefault(channel, dict(status="PASS", issues=[]))
        if dimension == "Path":
            step = goal["step"]
            left, right = [Fraction(side["timings"][step]) for side in (source, target)]
            duration = abs(left-right)
            # Providers combine exact durations before serialization, just as for pixel counts.
            value = duration if "provider" in goal else metric_policy.serialized(goal, duration)
            sample = dict(step=step, sourceBasis=gov.digest(str(left)), sourceMs=float(left), targetMs=float(right),
                          checkpointDeltaMs=value)
        elif "phase" in goal:
            sample = _timeline_sample(goal, source["timeline"], target["timeline"], spec)
        else:
            matches = [m for m in report["measurements"]
                       if all(m.get(k) == goal.get(k) for k in required | optional)]
            gov.require(len(matches) == 1, "missing or ambiguous goal measurement")
            sample = matches[0]
        value = sample["peak"] if "peak" in sample else metric_policy.measure(goal, sample)
        excess = None if value is None else metric_policy.gap(goal, value)
        passed = metric_policy.passes(goal, value)
        result = dict(goal, unit=unit, operator=metric_policy.operator(goal),
                      value=float(value) if isinstance(value, Fraction) else value,
                      status="PASS" if passed else "FAIL", excess=excess)
        if counts := metric_policy.counts(goal, sample):
            result["ratioSamples"] = [counts]
        if "stateSamples" in sample:
            result["stateSamples"] = sample["stateSamples"]
        if "sourceBasis" in sample:
            result["sourceBasis"] = sample["sourceBasis"]
        report.setdefault("goals", []).append(result)
        if not passed:
            report["status"] = "FAIL"
            for point in sample.get("points", [sample]):
                detail = {k: float(v) if isinstance(v, Fraction) else v
                          for k, v in point.items() if k not in {"sourceAt", "targetAt"}}
                if "points" in sample:
                    reading = point["peak"]
                    if metric_policy.passes(goal, reading):
                        continue
                    detail.update(component=goal["component"], stateValue=reading,
                                  stateExcess=None if reading is None else metric_policy.gap(goal, reading))
                detail.update(detail.pop("locations", {}).get(goal["id"], {}))
                report["issues"].append(dict(detail, kind="goal-mismatch", goal=result))


def collect(results):
    return {g["id"]: g for result in results.values() for g in result.get("goals", [])}


def history(rounds):
    """Expose only controller measurements, not raw observations or business payloads."""
    by_path = {}
    for i, batch in enumerate(rounds, 1):
        for pid, row in batch["outcomes"].items():
            if row.get("goals") or pid in by_path:
                # A later attempt without measurements must supersede an older pass.
                by_path.setdefault(pid, []).append(dict(round=i, goals=row.get("goals", {}),
                    preview=row.get("preview", {}), verdict=row["status"], final=batch["final"],
                    source=row.get("source"), build=row.get("build"), code=row.get("code")))
    return by_path


def _failures(item):
    # Distinguish obligations on the same component without comparing volatile measured values.
    selectors = ("phase", "id", "findingId", "other", "attribute")
    return {(d.get("dimension"), d.get("channel"), d.get("kind"), d.get("component"),
             d.get("step", d.get("stepId")), d.get("frame"), d.get("region"), d.get("factRef"),
             *((key, d[key]) for key in selectors if isinstance(d.get(key), str)))
            for d in item.get("differences", []) if not d.get("goal")}


def transitions(previous, row):
    def state(goal, value):
        if value is None:
            return "MISSING"
        return "MET" if metric_policy.passes(goal, value) else "OVER"

    old = (previous or {}).get("goals", {})
    history = (previous or {}).get("preview", {}).get("metricHistory", {})
    changes = {}
    for key, goal in row["goals"].items():
        before = None
        if key in old and metric_history.comparable(old[key], goal):
            value = metric_history.reading(history[key], "last") if key in history else metric_policy.reading(old[key])
            before = state(goal, value)
        changes[key] = dict(before=before, after=state(goal, metric_policy.reading(goal)))
    return changes


def failure_keys(row):
    keys = {gov.digest(f): f[1] for f in _failures(row)}
    keys.update({key: "layoutChecks" for key in business_failures(row)})
    return keys


def new_failures(previous, row):
    reference = previous.get("preview", {}).get("failureKeys")
    if reference is None:
        reference = failure_keys(previous)
    return [channel for key, channel in failure_keys(row).items() if key not in reference]


def measured_excess(row):
    return {k: g["excess"] for k, g in row.get("goals", {}).items() if g["value"] is not None}


def same_basis(previous, row):
    return bool(previous) and all(previous.get(k) == row.get(k) for k in ("source", "oracle")) and (
        previous.get("metricIdentity", previous.get("identity")) == row.get("metricIdentity", row.get("identity")))


def trend(previous, row, verified):
    """Compare only like-for-like, measured production candidates. Never grant acceptance."""
    goals = row["goals"]
    old = previous.get("goals", {}) if previous else {}

    if previous and not same_basis(previous, row):
        return dict(decision="UNVERIFIED", lastExcess=measured_excess(row) if row.get("status") != "BLOCKED" else {})
    if not old or not metric_history.same_contract(old, goals):
        if row.get("status") == "BLOCKED":
            return dict(decision="UNVERIFIED", lastExcess={})
        if verified and previous and (added := new_failures(previous, row)):
            # The first generation in a separate project still has its original repair budget.
            return dict(decision="BASELINE" if previous.get("inherited") else "REGRESSED",
                        lastExcess=measured_excess(row),
                        newFailures=sorted(set(filter(None, added))))
        return dict(decision="BASELINE", lastExcess=measured_excess(row))
    # Carry comparisons across gaps, without promoting a missing or unverified measurement.
    known = previous.get("preview", {}).get("lastExcess")
    if known is None:
        known = measured_excess(previous)
    if not verified or row.get("status") == "BLOCKED":
        return dict(decision="UNVERIFIED", lastExcess=known)
    improved, regressed, recovered, below = [], [], [], []
    gains = {}
    trusted = previous.get("preview", {}).get("metricHistory", {})
    for key, goal in goals.items():
        if goal["value"] is None:
            if key in known:
                regressed.append(key)
            continue
        if key not in known:
            recovered.append(key)
            continue
        local = metric_history.state_gains(trusted.get(key, {}), goal)
        if local:
            gains[key] = local
        before = metric_history.reading(trusted[key], "last") if key in trusted else metric_policy.reading(old[key])
        after = metric_policy.reading(goal)
        was_met = metric_policy.passes(goal, before)
        met = metric_policy.passes(goal, after)
        # Displayed excess can round either side of minImprovement. Use the trusted reading.
        gain = (metric_policy.progress(goal, before, after) if before is not None else
                Fraction(str(known[key])) - Fraction(str(goal["excess"])))
        if not met and (was_met or gain < 0):
            regressed.append(key)
        elif local or not was_met and (met or metric_policy.sufficient_gain(goal, gain)):
            improved.append(key)
        elif not was_met and gain > 0:
            below.append(key)
    missing = any(g["value"] is None for g in goals.values())
    added = new_failures(previous, row)
    if regressed or added:
        decision = "REGRESSED"
    elif missing:
        decision = "INCOMPLETE"
    elif improved:
        decision = "IMPROVED"
    elif recovered:
        decision = "RECOVERED"
    else:
        decision = "MET" if all(metric_policy.passes(g, metric_policy.reading(g)) for g in goals.values()) else "STALLED"
    return dict(decision=decision, improved=sorted(improved), regressed=sorted(regressed),
                improvedStates=gains, belowMinimum=sorted(below),
                recovered=sorted(recovered), lastExcess={**known, **measured_excess(row)},
                newFailures=sorted(set(filter(None, added))),
                previousBuild=previous["build"])


def business_failures(row):
    """Guard each identity, not just the number of broken collection checks."""
    failures = set()
    for issue in row.get("differences", []):
        if issue.get("channel") != "layoutChecks" or issue.get("kind") != "business-collection":
            continue
        state = [issue.get("id"), issue.get("phase")]
        for field in ("missingKeys", "extraKeys", "changedKeys"):
            failures.update(gov.digest([state, field, key]) for key in issue.get(field, []))
        if issue.get("reordered"):
            failures.add(gov.digest([state, "order"]))
    return failures


def _point(row):
    if not row or not row.get("source") or not row.get("build") or not row.get("code") or row.get("status") == "BLOCKED":
        return None
    values = {k: g["excess"] for k, g in row.get("goals", {}).items()}
    if not values or None in values.values():
        return None
    failures = sorted({gov.digest(f) for f in _failures(row)})
    point = dict(build=row["build"], code=row["code"], excess=values, failures=failures)
    if gaps := business_failures(row):
        point["businessFailures"] = sorted(gaps)
    states = {gov.digest([k, name]): metric_policy.gap(goal, value)
              for k, goal in row["goals"].items() for name, value in stability.state_peaks(goal).items()
              if value is not None}
    if states:
        point["states"] = states
    # A strict-boundary failure has zero numeric gap but cannot dominate a pass.
    unmet = [gov.digest([k, name]) for k, goal in row["goals"].items()
             for name, value in {None: metric_policy.reading(goal), **stability.state_peaks(goal)}.items()
             if metric_policy.operator(goal) in ("<", ">") and not metric_policy.passes(goal, value)]
    if unmet:
        point["strictFailures"] = sorted(unmet)
    return point


def _covers(a, b):
    return (set(a.get("strictFailures", [])) <= set(b.get("strictFailures", []))
            and set(a.get("businessFailures", [])) <= set(b.get("businessFailures", []))
            and set(a["failures"]) <= set(b["failures"]) and a["excess"].keys() == b["excess"].keys()
            and a.get("states", {}).keys() == b.get("states", {}).keys()
            and all(v <= b["states"][k] for k, v in a.get("states", {}).items())
            and all(v <= b["excess"][k] for k, v in a["excess"].items()))


def candidates(previous, row, report):
    """Keep nondominated whole builds. Never synthesize a candidate from per-metric minima."""
    current = _point(row)
    if report["decision"] == "BASELINE":
        if previous and not report["verifiedEdit"]:
            return []
        return [current] if current else []
    if not previous:
        return []
    prior = previous.get("preview", {}).get("candidates")
    if prior is None:
        original = _point(previous)
        prior = [original] if original else []
    if not current or not report["verifiedEdit"]:
        return prior
    gaps = set(current.get("businessFailures", []))
    # Compare the actual changed identities, even when two builds miss equally many rows.
    previous_gaps = business_failures(previous)
    if restored := previous_gaps - gaps:
        report["restoredBusinessKeys"] = sorted(restored)
    if gaps and any(gaps - set(p.get("businessFailures", [])) for p in prior):
        report.update(businessRegression=True, decision="REGRESSED")
        report.pop("candidate", None)
        return prior
    # Never recommend a build missing a restored identity.
    prior = [p for p in prior if not gaps < set(p.get("businessFailures", []))]
    better = next((p for p in prior if _covers(p, current)), None)
    if better:
        report["candidate"] = better["build"]
        if report["decision"] == "IMPROVED":
            report.update(lastDecision="IMPROVED", decision="BEHIND")
        return prior
    if report["decision"] == "STALLED" and prior:
        return prior
    kept = [p for p in prior if not _covers(current, p)]
    if kept and report["decision"] == "IMPROVED":
        report.update(lastDecision="IMPROVED", decision="TRADEOFF")
    return [*kept, current]


def strategies(row):
    """State a measurable prediction before the next edit."""
    tasks = {}
    for key, goal in row["goals"].items():
        if goal.get("status") != "FAIL" or goal.get("value") is None:
            continue
        rule = metric_history.strategies(goal)[0]
        tasks[key] = dict(rule, reduction=rule.get("reduction", goal["excess"]), neededReduction=goal["excess"],
                          before=goal["value"], code=row.get("code"),
                          build=row.get("build"), source=row.get("source"))
    return tasks


def effects(previous, row, verified, *, comparable=True):
    results = {}
    for key, task in previous.get("strategies", {}).items():
        value = row["goals"].get(key, {}).get("value")
        trusted = previous.get("preview", {}).get("metricHistory", {}).get(key)
        if (not comparable or value is None or row.get("status") == "BLOCKED"
                or trusted is not None and (trusted.get("last") != task["before"]
                                            or trusted.get("lastBuild") != previous.get("build")
                                            or trusted.get("lastMeasurement") != stability.measurement_stamp(
                                                previous["goals"][key]))
                or not metric_history.comparable(previous["goals"][key], row["goals"][key])):
            results[key] = dict(task, after=None, actualReduction=None, status="UNVERIFIED", action="REMEASURE")
            continue
        goal = row["goals"][key]
        before, after = metric_policy.reading(previous["goals"][key]), metric_policy.reading(goal)
        reduction = metric_policy.progress(goal, before, after)
        # An implicit forecast means reaching the bound, including its strictness.
        needed = metric_policy.progress(goal, before, goal.get("threshold", 0))
        predicted = Fraction(str(task["reduction"])) if "hypothesis" in task else needed
        meets_prediction = (reduction > 0 and reduction >= predicted
                            and (predicted < needed or metric_policy.passes(goal, after)))
        status = "SUPPORTED" if meets_prediction else "MISSED"
        if not verified:
            status = "UNVERIFIED"
        last = previous.get("preview", {}).get("effects", {}).get(key, {})
        misses = 0
        if status == "MISSED" and "hypothesis" in task:
            misses = 1 + (last.get("consecutiveMisses", 0) if last.get("methodKey") == task.get("methodKey") else 0)
        if not verified:
            action = "VERIFY_EDIT"
        elif row["goals"][key]["status"] == "PASS":
            action = "VERIFY_REGRESSION"
        elif misses >= 2:
            action = "CHANGE_STRATEGY"
        elif status == "MISSED":
            action = "CHECK_CAUSE"
        else:
            action = "CONTINUE"
        results[key] = dict(task, after=value, actualReduction=float(reduction) if verified else None,
                            status=status, consecutiveMisses=misses, action=action)
        ref = task.get("targetRef")
        if ref:
            results[key]["spanChanged"] = metric_history.changed_span(
                previous.get("spans", {}).get(ref), row.get("spans", {}).get(ref))
        report = row.get("preview", {})
        if key in report.get("regressedStates", {}):
            results[key].update(action="CHECK_CAUSE", reason="STATE_REGRESSION")
        elif report.get("decision") == "REGRESSED" and action == "CONTINUE":
            results[key].update(action="CHECK_CAUSE", reason="REGRESSION")
        if verified:
            results[key]["edit"] = [dict(code=r["code"], build=r["build"], span=r.get("spans", {}).get(ref))
                                    for r in (previous, row)]
    return results
