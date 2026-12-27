"""Resolve source obligations and recheck a diagnostic result. No scorer dependency."""
from copy import deepcopy
from fractions import Fraction
import hashlib
import json

import geometry_contract as geo
import metric_contract as mc
from handoff_rules import file_digest, identity, require

_SIDES = ("source", "target")
_BANDS = {"pixelmatch", "pixelmatchWarnRatio", "pixelmatchFailRatio", "ssim", "lpips"}


def digest(value):
    data = json.dumps(value, allow_nan=False, sort_keys=True, ensure_ascii=False, separators=(",", ":"))
    return hashlib.sha256(data.encode()).hexdigest()


def contract_digest():
    """Portable declaration for capability negotiation, independent of the provider's install path."""
    return digest(dict(metrics=mc.METRICS, defaults=mc.thresholds({}), countRatios=sorted(mc.COUNT_RATIOS)))


# Negotiate optional selectors separately. Extending the addressable frames does not
# change the units, threshold semantics or algorithms of existing measurements.
SELECTORS = {"state": ["after"], "component": ["after", "stepId"]}


def supports_selector(goal, capabilities):
    scope = mc.METRICS[goal["metric"]]["scope"]
    selector = goal.get("selector", goal)
    if scope == "component" and "stepId" in selector:
        return "stepId" in capabilities.get(scope, ())
    if scope in ("state", "component") and selector.get("frame") == "after":
        return "after" in capabilities.get(scope, ())
    return True


def uses_final_state(rule, item):
    """An explicit final-page identity check also governs the last action's outcome."""
    selector = rule["selector"]
    steps = item.get("actionTimeline", {}).get("steps", [])
    return selector.get("frame") == "after" or bool(
        steps and "stepId" in selector and selector["stepId"] == steps[-1].get("stepId", str(len(steps)-1)))


def evidence_channel(rule):
    """Keep initial, final and step-local measurements on their own source artifacts."""
    selector = rule["selector"]
    if rule["scope"] == "component" and "stepId" in selector:
        return "captureReceipt"
    if selector.get("frame") == "after":
        return "afterDom" if rule["dimension"] == "DOM" else "after"
    return rule["evidence"]


def evidence_channels(rule):
    channel = evidence_channel(rule)
    return {"video": {"video", "captureReceipt"}, "afterDom": {"after", "afterDom"}}.get(channel, {channel})


def _selector(goal, item, spec):
    scope = spec["scope"]
    out = {}
    if scope in ("state", "component") and "frame" in goal:
        require(goal["frame"] == "after" and "stepId" not in goal, "invalid post-action selector")
        out["frame"] = "after"
    if scope == "step" or (scope == "component" and "stepId" in goal):
        step = goal.get("stepId")
        steps = item.get("actionTimeline", {}).get("steps", [])
        require(identity(step) and step in [s.get("stepId", str(i)) for i, s in enumerate(steps)],
                "unplanned metric step")
        out["stepId"] = step
    if scope == "component":
        source = goal.get("component")
        target = goal.get("targetComponent", source)
        require(identity(source) and identity(target), "missing metric component")
        out.update(component=source, targetComponent=target)
    if scope == "frame/region":
        frame = goal.get("frame", "screenshot")
        require(frame in ("screenshot", "after"), "unbound frame")
        out["frame"] = frame
        if "region" in goal:
            rect = geo.xywh(goal["region"], pixels=True)
            require(min(rect[:2]) >= 0, "negative region origin")
            out["region"] = rect
        if goal["metric"] != "maxDelta":
            cutoff = goal.get("deltaThreshold", 0)
            require(type(cutoff) is int and 0 <= cutoff <= 255, "invalid deltaThreshold")
            out["deltaThreshold"] = cutoff
    return out


def _rule(item, goal, limits):
    name = goal.get("metric")
    spec = mc.METRICS.get(name) if identity(name) else None
    require(spec and spec["evidence"] not in ("ocr", "functional"), "unsupported handoff metric")
    selector = _selector(goal, item, spec)
    require(goal.keys() <= {"state", "metric", "dimension", "unit", "operator", "threshold"} | selector.keys()
            and all(goal.get(k, spec[k]) == spec[k] for k in ("dimension", "unit")), "invalid metric binding")
    row = dict(state=item["state"], metric=name, selector=selector, **spec)
    op = goal.get("operator", spec["operator"])
    require(mc.higher(op) == mc.higher(spec["operator"]), "wrong metric direction")
    if name == "pixelmatch.ratio":
        require("operator" not in goal and "threshold" not in goal, "PixelMatch requires joint policy")
        row.update(bands={k: limits[k] for k in _BANDS if k != "lpips"})
        del row["operator"]
    else:
        default = limits[name] if name in ("ssim", "lpips") else 1 if name == "stepEffect" else None
        threshold = goal.get("threshold", default)
        if threshold is None:
            require("threshold" not in goal and "operator" not in goal and spec["role"] != "goal",
                    "missing metric threshold")
        else:
            mc.validate_bound(name, op, threshold)
            require(default is None or mc.tighter(op, threshold, spec["operator"], default),
                    "cannot weaken metric threshold")
            row.update(threshold=threshold, operator=op, role="goal")
    row["aggregation"] = "single"
    row["id"] = digest([row["state"], name, selector])
    return row


def policy_limits(policy):
    """Validate the same policy before collection and against the frozen handoff."""
    require(isinstance(policy, dict) and policy.keys() <= {"thresholds", "goals"}
            and isinstance(policy.get("goals", []), list) and isinstance(policy.get("thresholds", {}), dict)
            and policy.get("thresholds", {}).keys() <= _BANDS, "invalid metricPlan")
    limits = mc.thresholds(policy)
    defaults = mc.thresholds({})
    # A higher color cutoff can make differences vanish even with the same ratio rule.
    for k in _BANDS:
        require(mc.tighter(mc.operator_for(k), limits[k], mc.operator_for(k), defaults[k])
                if k in ("ssim", "lpips") else limits[k] <= defaults[k], "cannot weaken " + k)
    return limits


def resolve_rules(states, goals, limits):
    """Resolve only declared obligations. This needs no fabricated artifact digests."""
    rules = {}
    for goal in goals:
        require(isinstance(goal, dict) and identity(goal.get("state")) and goal["state"] in states,
                "unplanned metric state")
        rule = _rule(states[goal["state"]], goal, limits)
        require(rule["id"] not in rules, "duplicate metric selector")
        rules[rule["id"]] = rule
    return rules


def compile_plan(doc):
    """The target cannot add, remove or coalesce obligations. Scope is frozen before measurement."""
    policy = doc["metricPlan"]
    limits = policy_limits(policy)
    states = {i["state"]: i for i in doc["states"]}
    require(states and len(states) == len(doc["states"]), "empty or duplicate metric states")
    rules = resolve_rules(states, policy.get("goals", []), limits)
    evidence = {}
    for st, item in states.items():
        hashes = item.get("digests", {})
        require(isinstance(hashes, dict) and all(isinstance(hashes.get(end), dict)
                and "screenshot" in hashes[end] and all(map(file_digest, hashes[end].values()))
                for end in _SIDES), "metricPlan requires bound artifacts")
        evidence[st] = dict(fixtureId=item.get("fixtureId", st), digests=deepcopy(hashes), stateSha256=digest(item))
        auto = [dict(metric="pixelmatch.ratio")]
        if "dom" in hashes["source"]:
            auto.append(dict(metric="boundsMatchRatio"))
        for i, step in enumerate(item.get("actionTimeline", {}).get("steps", [])):
            auto.append(dict(metric="stepEffect", stepId=step.get("stepId", str(i))))
        for goal in auto:
            rule = _rule(item, goal, limits)
            rules.setdefault(rule["id"], rule)
    return dict(runId=doc["runId"], evidence=evidence, thresholds=limits, rules=list(rules.values()))


def _check_crop(rule, basis, value):
    crop = basis.get("crop")
    require(isinstance(crop, dict) and crop.get("selection") == "min-ssim"
            and crop.get("coordinateSpace") == "comparison" and crop.get("rectFormat") == "xywh"
            and crop.get("unit") == "px", "invalid measurement crop")
    width, height = geo.viewport(crop.get("comparisonViewport"))
    compare = crop.get("compare")
    require(isinstance(compare, dict), "missing measured viewport")
    w, h = geo.viewport([compare.get("w"), compare.get("h")])
    require(w <= width and h <= height, "invalid measured viewport")
    boxes = crop.get("perBox")
    require(isinstance(boxes, list) and boxes and all(isinstance(b, dict) for b in boxes),
            "missing candidate boxes")
    chosen = min(boxes, key=lambda b: mc.number(mc.checked_value("ssim", b.get("ssim"))))
    require(chosen.get("box") == crop.get("box"), "wrong candidate selection")
    if rule["role"] == "joint":
        pm = chosen.get("pixelmatch")
        require(isinstance(pm, dict) and mc.number(pm.get("threshold")) == mc.number(rule["bands"]["pixelmatch"])
                and all(type(pm.get(k)) is int for k in ("diffPixels", "checkedPixels", "aaIgnored"))
                and pm["checkedPixels"] == w*h and 0 <= pm["aaIgnored"] <= w*h-pm["diffPixels"]
                and type(basis.get("aaIgnored")) is int
                and pm.get("diffPixels") == basis.get("numerator")
                and pm.get("checkedPixels") == basis.get("denominator")
                and pm.get("aaIgnored") == basis.get("aaIgnored")
                and pm.get("ratio") == value and chosen["ssim"] == basis.get("ssim"),
                "inconsistent PixelMatch evidence")
    else:
        require(chosen.get(rule["metric"]) == value, "inconsistent selected measurement")


def _evaluate(rule, sample):
    require(isinstance(sample, dict) and isinstance(sample.get("basis"), dict) and sample["basis"],
            "missing metric basis")
    if "reason" in sample:
        require(sample.keys() == {"basis", "reason", "sourceValid"} and identity(sample["reason"])
                and type(sample["sourceValid"]) is bool, "invalid missing metric")
        require(sample["basis"] == {"available": False} and sample["basis"]["available"] is False,
                "invalid missing basis")
        return dict(status="N/A", action="supplement")
    name = rule["metric"]
    require(sample.keys() == {"basis", "value"}, "invalid measurement fields")
    value = mc.checked_value(name, sample["value"])
    basis = sample["basis"]
    if rule["scope"] == "state" and rule["dimension"] == "UI":
        _check_crop(rule, basis, value)
    if rule["scope"] == "frame/region":
        w, h = geo.viewport(basis.get("viewport"))
        rect = geo.xywh(basis.get("rect"), pixels=True)
        require(rect == rule["selector"].get("region", [0, 0, w, h])
                and rect[0]+rect[2] <= w and rect[1]+rect[3] <= h
                and basis.get("rectFormat") == "xywh" and basis.get("unit") == "px"
                and (type(value) is int if name == "maxDelta" else basis.get("denominator") == rect[2]*rect[3]),
                "inconsistent measured area")
    if rule["scope"] == "state" and rule["dimension"] == "DOM":
        coverage = basis.get("coverage")
        require(isinstance(coverage, dict) and coverage.get("minIoU") == .3
                and all(type(coverage.get(k)) is int and coverage[k] >= 0
                        for k in ("source", "target", "matched", "unmatchedSource", "unmatchedTarget"))
                and coverage["matched"] + coverage["unmatchedSource"] == coverage["source"]
                and coverage["matched"] + coverage["unmatchedTarget"] == coverage["target"],
                "invalid DOM coverage")
        if name == "boundsMatchRatio":
            require((coverage["matched"], coverage["source"]) == (basis.get("numerator"), basis.get("denominator")),
                    "invalid match counts")
        if name == "matchedIoUMean":
            require(coverage["matched"] > 0 and value >= .3, "missing DOM matches")
        if name == "textDomF1":
            sources = basis.get("textSource")
            require(isinstance(sources, dict) and sources.keys() == {"a", "b"}
                    and all(map(identity, sources.values())) and basis.get("mode") ==
                    ("char-bigram(ocr)" if "ocr" in sources.values() else "element-multiset"),
                    "invalid text measurement mode")
    if name in mc.COUNT_RATIOS:
        n, d = basis.get("numerator"), basis.get("denominator")
        require(type(n) is int and type(d) is int and 0 <= n <= d and d > 0
                and float(Fraction(n, d)) == value, "inconsistent measurement counts")
        value = Fraction(n, d)
    if rule["evidence"] == "video":
        coverage = basis.get("coverage")
        require(isinstance(coverage, dict) and coverage.get("sourceValid") is True
                and coverage.get("comparable") is True and type(coverage.get("matched")) is bool
                and coverage.get("stepId") == rule["selector"]["stepId"]
                and type(basis.get("sampleFps")) is int and basis["sampleFps"] > 0
                and basis.get("effect") in ("BOTH_CHANGED", "SOURCE_ONLY")
                and (not coverage["matched"] or basis["effect"] == "BOTH_CHANGED" and not coverage.get("reason")),
                "invalid step coverage")
    if name == "stepEffect":
        require(value in (0, 1) and coverage["matched"] is bool(value),
                "invalid effect")
    if name == "motionDeltaMs":
        counts, fps = basis.get("movingFrames"), basis.get("sampleFps")
        require(isinstance(counts, list) and len(counts) == 2 and type(fps) is int and fps > 0
                and all(type(n) is int and n >= 0 for n in counts), "invalid motion counts")
        duration = Fraction(abs(counts[0] - counts[1]) * 1000, fps)
        require(float(duration) == value, "inconsistent motion duration")
        value = duration
    if name == "checkpointDeltaMs":
        durations = [mc.number(basis.get(end + "Ms")) for end in _SIDES]
        exact = abs(durations[0] - durations[1])
        require(basis.get("clock") == "trigger-to-next-frame" and min(durations) > 0
                and float(exact) == value, "inconsistent checkpoint")
        value = exact
    if name in ("maxPositionDelta", "maxSizeDelta"):
        width, height = geo.viewport(basis.get("viewport"))
        points = basis.get("bounds")
        require(isinstance(points, list) and len(points) == 2 and basis.get("unit") == "ratio"
                and basis.get("rectFormat") == "xywh", "invalid component bounds")
        left, right = [geo.xywh(rect) for rect in points]
        for box in (left, right):
            require(min(box[:2]) >= 0 and max(geo.ltrb(box)[2:]) <= 1.00001, "invalid component ratio")
        exact = mc.component_delta(name, (left, right), (width, height))
        require(float(exact) == value, "inconsistent component delta")
        value = exact
    if rule["role"] == "joint":
        bands = rule["bands"]
        status, code = mc.pixel_verdict(value, mc.checked_value("ssim", basis.get("ssim")),
                                        bands["ssim"], bands["pixelmatchWarnRatio"], bands["pixelmatchFailRatio"])
        return dict(status=status, verdictRule=code, action={"PASS": "none", "FAIL": "repair", "WARN": "review"}[status])
    if "threshold" not in rule:
        return dict(status="MEASURED", action="none")
    op, limit = rule["operator"], rule["threshold"]
    ok = mc.passes(value, op, limit)
    return dict(status="PASS" if ok else "FAIL", action="none" if ok else "repair",
                gap=mc.gap(value, op, limit))


def _check_shared_basis(row, seen):
    """Goals measured on one observation may differ in verdict, never in input."""
    if row["status"] == "N/A":
        return
    basis, selector = row["basis"], row["selector"]
    channel = evidence_channel(row)
    needed = evidence_channels(row)
    require(all(needed <= row["binding"]["digests"][end].keys() for end in _SIDES),
            "measurement without bound evidence")
    if row["dimension"] == "UI" and row["scope"] == "state":
        group, data = ("crop", channel), basis["crop"]
    elif channel == "video":
        group = ("step", selector["stepId"])
        data = [basis[k] for k in ("sampleFps", "effect", "coverage")]
    elif channel in ("dom", "afterDom") and row["scope"] == "state":
        group, data = ("tree", channel), [basis["coverage"], basis.get("normalization")]
    elif row["scope"] == "component":
        group, data = ("component", digest(selector)), basis
    elif row["metric"] in ("changedPixelRatio", "pixelAgreementRatio"):
        group = ("pixels", channel, tuple(basis["rect"]), selector["deltaThreshold"])
        changed = basis["numerator"]
        if row["metric"] == "pixelAgreementRatio":
            changed = basis["denominator"] - changed
        data = [basis["viewport"], changed]
    else:
        return
    key, value = (row["state"], group), digest(data)
    require(seen.setdefault(key, value) == value, "inconsistent measurement basis")


def reconcile(plan, samples):
    """Exactly one record per source obligation. Missing data never becomes a numeric zero."""
    require(isinstance(samples, dict) and samples and len(samples) == len(plan["rules"])
            and samples.keys() == {r["id"] for r in plan["rules"]},
            "metric coverage mismatch")
    rows, counts, seen = [], {}, {}
    for rule in plan["rules"]:
        sample = samples[rule["id"]]
        row = dict(**rule, **sample, **_evaluate(rule, sample))
        row["binding"] = plan["evidence"][rule["state"]]
        _check_shared_basis(row, seen)
        rows.append(row)
        group = counts.setdefault(rule["dimension"], dict(planned=0, sourceValid=0, comparable=0,
                                                          passed=0, failed=0, warning=0, diagnostic=0, missing=0))
        group["planned"] += 1
        group["sourceValid"] += int(sample.get("sourceValid", True))
        group["comparable"] += int(row["status"] != "N/A")
        group[{"N/A": "missing", "PASS": "passed", "FAIL": "failed", "WARN": "warning",
               "MEASURED": "diagnostic"}[row["status"]]] += 1
    report = dict(runId=plan["runId"], planSha256=digest(plan), diagnosticOnly=True, coverage=counts, rows=rows)
    return dict(deepcopy(report), resultSha256=digest(report))


def review(doc, report):
    """Rebuild the plan from the original handoff and replay all decisions, never trust a status."""
    plan = compile_plan(doc)
    require(doc.get("metricPlanSha256") == digest(plan), "unbound metric plan")
    require(isinstance(report, dict) and isinstance(report.get("rows"), list)
            and len(report["rows"]) == len(plan["rules"]), "invalid result coverage")
    samples = {}
    for row in report["rows"]:
        require(isinstance(row, dict) and identity(row.get("id")), "invalid result row")
        samples[row["id"]] = {k: row[k] for k in ("basis", "value", "sourceValid", "reason") if k in row}
    rebuilt = reconcile(plan, samples)
    require(digest(rebuilt) == digest(report), "result or plan changed")
    return rebuilt
