"""Per-goal comparisons never create a composite delivery candidate."""
from fractions import Fraction

import governance as gov
import stability
import metric_policy


def identity(goal):
    # A stricter cut changes the decision but not what was measured.
    data = {k: v for k, v in goal.items() if k not in
            ("value", "excess", "status", "threshold", "repair", "samples", "ratioSamples", "requiredSamples", "stateSamples")}
    if data.get("operator") in (">", "<"):
        data["operator"] += "="
    return gov.digest(data)


def comparable(before, after):
    """A changed bound retains numeric history but invalidates a prediction or transition."""
    return (before.get("threshold") == after.get("threshold")
            and metric_policy.operator(before) == metric_policy.operator(after)
            and identity(before) == identity(after))


def same_contract(old, current):
    return old.keys() == current.keys() and all(comparable(old[k], g) for k, g in current.items())


def state_gains(history, goal):
    # Reattaining a past best cannot renew the progress allowance.
    prior = history.get("states", {})
    return sorted(name for name, value in stability.state_peaks(goal).items()
                  if name in prior and value is not None and not metric_policy.passes(goal, prior[name]["best"])
                  and (metric_policy.passes(goal, value) or metric_policy.sufficient_gain(
                      goal, metric_policy.progress(goal, prior[name]["best"], value))))


def select_layer(previous, sampling):
    """Keep independent worst-of-N histories. Never nest snapshots or retain raw evidence."""
    counts = {s["requiredSamples"] for s in sampling.values()}
    gov.require(len(counts) <= 1, "inconsistent sample plan")
    count = str(next(iter(counts), 1))
    prior = (previous or {}).get("preview", {})
    active = prior.get("sampleLayer", "1")
    layers = dict(prior.get("metricLayers", {}))
    if previous and active != count:
        fields = ("source", "build", "code", "identity", "metricIdentity", "sampleIdentity", "oracle", "goals")
        snapshot = {k: previous[k] for k in fields if k in previous}
        snapshot["preview"] = {k: prior[k] for k in ("metricHistory", "lastExcess", "samples", "candidates",
                                                    "sampleLayer", "partial", "failureKeys") if k in prior}
        layers[active] = snapshot
        return layers.pop(count, None), count, layers
    return previous, count, layers


def _states(item, goal, verified, update):
    states = dict(item.get("states", {}))
    regressed, behind = [], []
    for name, value in stability.state_peaks(goal).items():
        point = states.get(name, {})
        if verified and point and not metric_policy.passes(goal, value):
            if value is None or metric_policy.progress(goal, point["last"], value) < 0:
                regressed.append(name)
            if value is not None and metric_policy.progress(goal, point["best"], value) < 0:
                behind.append(name)
        if update and value is not None:
            best = point.get("best", value)
            states[name] = dict(first=point.get("first", value), last=value,
                                best=value if metric_policy.progress(goal, best, value) > 0 else best)
    return states, sorted(regressed), behind


def shared_sample(previous, row):
    return bool(previous and row.get("source") and previous.get("source") == row["source"]
                and row.get("sampleIdentity") and previous.get("sampleIdentity") == row["sampleIdentity"]
                and previous.get("oracle") == row.get("oracle"))


def reading(entry, field):
    pair = entry.get(field + "Ratio")
    return Fraction(*pair) if pair else entry.get(field)


def _record(entry, field, value):
    if isinstance(value, Fraction):
        entry[field + "Ratio"] = [value.numerator, value.denominator]
        value = float(value)
    else:
        entry.pop(field + "Ratio", None)
    entry[field] = value


def history(previous, row, same, verified, report):
    prior = (previous or {}).get("preview", {})
    related = same and row.get("source") or shared_sample(previous, row)
    same_count = prior.get("sampleLayer", "1") == report.get("sampleLayer", "1")
    old = prior.get("metricHistory", {}) if related and same_count else {}
    # A wider contract can expose regressions in unchanged measurements, never earn edit credit.
    compare = verified or (not same and related and same_count and not report.get("partial")
                           and row.get("status") != "BLOCKED" and row.get("build") and row.get("code"))
    data, behind, regression = {}, [], []
    for key, goal in row["goals"].items():
        stamp = identity(goal)
        item = old.get(key, {})
        if item.get("identity") != stamp or not same and not goal.get("sourceBasis"):
            item = {}
        value = metric_policy.reading(goal)
        entry = data[key] = dict(item, identity=stamp)
        if "best" in item:
            entry["bestExcess"] = metric_policy.gap(goal, reading(item, "best"))
            if compare and not metric_policy.passes(goal, value):
                if value is not None and metric_policy.progress(goal, reading(item, "best"), value) < 0:
                    behind.append(key)
                if value is None or metric_policy.progress(goal, reading(item, "last"), value) < 0:
                    regression.append(key)
        eligible = (value is not None and row.get("status") != "BLOCKED"
                    and all(row.get(k) for k in ("source", "code", "build")) and not report.get("partial")
                    and (verified or not item or "last" not in item and previous.get("preview", {}).get("partial")))
        if "stateSamples" in goal:
            states, local, trailing = _states(item, goal, compare, eligible)
            entry["states"] = states
            if local:
                report.setdefault("regressedStates", {})[key] = local
            if trailing:
                behind.append(key)
        if not eligible:
            continue
        if "first" not in entry:
            _record(entry, "first", value)
        _record(entry, "last", value)
        entry.update(lastBuild=row["build"], lastCode=row["code"],
                     lastMeasurement=stability.measurement_stamp(goal))
        if "best" not in entry or metric_policy.progress(goal, reading(entry, "best"), value) > 0:
            _record(entry, "best", value)
            entry.update(bestBuild=row.get("build"), bestExcess=goal["excess"])
    # Every later comparison starts with the same trusted values, including after a goal extension.
    report["lastExcess"] = {key: metric_policy.gap(row["goals"][key], reading(item, "last"))
                            for key, item in data.items() if "last" in item}
    report.update(metricHistory=data, behindMetrics=sorted(set(behind)))
    if report.get("regressedStates") or regression:
        keys = set(report.get("regressed", [])) | set(report.get("regressedStates", {})) | set(regression)
        report.update(decision="REGRESSED", regressed=sorted(keys),
                      improved=sorted(set(report.get("improved", [])) - keys))
    # Contract extensions reset whole-build comparison only. Carry forward old risks.
    if report["decision"] == "IMPROVED" and behind:
        report.update(lastDecision="IMPROVED", decision="BEHIND")
    if report["decision"] == "BASELINE" and verified and old and behind:
        report.update(decision="BEHIND")


def changed_span(before, after):
    """A relocated selector or an unrelated edit in the same file does not suffice."""
    return bool(before and after and before["path"] == after["path"]
                and before["snippet"] != after["snippet"] and before["file"] != after["file"])


def strategies(goal):
    rule = goal.get("repair", {})
    return [{k: v for k, v in rule.items() if k != "alternatives"}, *rule.get("alternatives", [])]


def validate(rule, spec):
    gov.require(isinstance(rule, dict) and isinstance(rule.get("alternatives", []), list), "invalid repair plan")
    seen = set()
    for method in strategies(dict(repair=rule)):
        gov.require(isinstance(method, dict) and method.keys() <= {"method", "targetRef", "hypothesis", "reduction"}
                    and type(method.get("reduction")) in (int, float) and 0 < method["reduction"] < float("inf"),
                    "invalid repair hypothesis")
        gov.text(method.get("hypothesis"), "repair hypothesis")
        if rule.get("targetRef"):
            gov.require(method.get("targetRef") == rule["targetRef"], "changed repair target")
        if "targetRef" in method:
            ref = gov.text(method["targetRef"], "repair target")
            gov.require(any(link["targetRef"] == ref for link in spec.get("implementationTrace", [])),
                        "unbound repair target")
        if rule.get("alternatives") or "method" in method:
            key = gov.text(method.get("method"), "repair method").strip()
            gov.require(key not in seen and key == method["method"], "duplicate repair method")
            seen.add(key)


def _approach(method):
    # A new name or forecast alone is not a different intervention.
    return method.get("targetRef"), " ".join(method.get("hypothesis", "").casefold().split())


def _unused(methods, tried):
    return next((i for i, method in enumerate(methods)
                 if method and gov.digest(_approach(method)) not in tried), None)


def _retain_method(methods, old, tried):
    """Match the intervention first, preferring the same label when aliases exist."""
    if not old.get("hypothesis"):
        return 0
    matches = [i for i, method in enumerate(methods) if _approach(method) == _approach(old)]
    if not matches:
        return _unused(methods, tried)
    return next((i for i in matches if methods[i].get("method") == old.get("method")), matches[0])


def mapping_blocked(report):
    review = report.get("repairReview", {})
    return bool(review.get("unmapped") or review.get("conflicts"))


def _switches(row, effects, tried):
    report = row["preview"]
    stalled = report["decision"] == "STALLED"
    if mapping_blocked(report) or not report["verifiedEdit"] or report["decision"] not in (
            "STALLED", "IMPROVED", "RECOVERED", "BASELINE"):
        return {}
    choices = {}
    for key, goal in row["goals"].items():
        if goal.get("status") != "FAIL":
            continue
        effect = effects.get(key, {})
        if (effect.get("status") != "MISSED" or not effect.get("hypothesis")
                or effect["actualReduction"] <= 0 or key in report.get("behindMetrics", [])
                or not stalled and effect["action"] != "CHANGE_STRATEGY"
                and key not in report.get("belowMinimum", [])):
            continue
        index = _unused(strategies(goal), tried[key])
        if index is not None:
            choices[key] = index
    # A stalled batch must be actionable as a whole before advancing any method.
    if stalled and any(g.get("status") != "PASS" and k not in choices for k, g in row["goals"].items()):
        return {}
    return choices


def choose(previous, row, effects):
    previous = previous or {}
    prior = dict(previous.get("preview", {}).get("methodHistory", {}))
    prior.update(previous.get("strategies", {}))
    # An unchanged goal may temporarily pass or lack a reading while its path still needs work.
    prior = {k: v for k, v in prior.items() if k in row["goals"] and k in previous.get("goals", {})
             and identity(previous["goals"][k]) == identity(row["goals"][k])}
    memory = {k: v for k, v in prior.items() if k not in row["strategies"] and row.get("status") != "PASS"}
    tried = {}
    for key in row["strategies"]:
        old = prior.get(key, {})
        tried[key] = set(old.get("triedApproaches", []))
        if old.get("hypothesis") and effects.get(key, {}).get("status") in ("MISSED", "SUPPORTED"):
            tried[key].add(gov.digest(_approach(old)))
    choices = _switches(row, effects, tried)
    for key, task in row["strategies"].items():
        methods = strategies(row["goals"][key])
        old = prior.get(key, {})
        effect = effects.get(key, {})
        plan = gov.digest(methods)
        index = _retain_method(methods, old, tried[key])
        if index is None:
            task.update(action="CHANGE_STRATEGY", reason="NO_UNUSED_METHOD",
                        plan=plan, triedApproaches=sorted(tried[key]))
            if effect:
                effect.update(action=task["action"], reason=task["reason"])
            continue
        if key in choices:
            index = choices[key]
            below = key in row["preview"].get("belowMinimum", [])
            effect.update(action="SWITCH_METHOD", reason="BELOW_MINIMUM" if below else "MISSED_PREDICTIONS")
        method = methods[index]
        task.update(method, plan=plan, methodIndex=index, triedApproaches=sorted(tried[key]))
        if "targetRef" not in method:
            task.pop("targetRef", None)
        if effect:
            if effect["action"] == "CONTINUE" and _approach(old) != _approach(method):
                effect.update(action="CHECK_CAUSE", reason="METHOD_REVISED")
            task["action"] = effect["action"]
        if "hypothesis" in task:
            task["methodKey"] = gov.digest(method)
            task["approachKey"] = gov.digest(_approach(method))
    if memory:
        fields = ("method", "targetRef", "hypothesis", "triedApproaches")
        row["preview"]["methodHistory"] = {k: {f: v[f] for f in fields if f in v} for k, v in memory.items()}
