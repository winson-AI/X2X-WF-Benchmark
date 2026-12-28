"""Deterministic source obligations and replay rules for independent workflow receipts."""
from fractions import Fraction
import hashlib
import json
import re

import metric_contract as metrics

PROTOCOL = "x2x.workflow-evaluation"


def digest(value):
    data = json.dumps(value, sort_keys=True, separators=(",", ":"), ensure_ascii=False, allow_nan=False)
    return hashlib.sha256(data.encode()).hexdigest()


def require(condition):
    if not condition:
        raise ValueError("invalid workflow evaluation evidence")


def stamp(value):
    require(isinstance(value, str) and re.fullmatch("[0-9a-f]{64}", value))
    return value


MEDIA = frozenset({"screenshot", "after", "video"})


def _name(value):
    return isinstance(value, str) and bool(value.strip()) and value == value.strip()


# Event intervals are local to one monotonic clock. Different ends may have unrelated epochs.
INTERVALS = {
    "businessResponseMs": ("receivedAt", "businessCompletedAt"),
    "firstEffectMs": ("dispatchAt", "firstEffectAt"),
    "settleDurationMs": ("receivedAt", "settledAt"),
}
DIAGNOSTICS = {
    "dispatchLatencyMs": ("dispatchAt", "receivedAt"),
    "captureCostMs": ("captureStartedAt", "captureCompletedAt"),
    "treeCollectionMs": ("treeStartedAt", "treeCompletedAt"),
}


def validate_timing(rules):
    require(isinstance(rules, dict))
    for step, rule in rules.items():
        require(_name(step) and isinstance(rule, dict) and rule.keys() == {"metric", "mode", "limitMs"}
                and rule["metric"] in INTERVALS and rule["mode"] in ("absolute", "extra")
                and type(rule["limitMs"]) is int and rule["limitMs"] >= 0)


def durations(event, rule):
    require(isinstance(event, dict) and _name(event["triggerId"]))
    intervals = {**INTERVALS, **DIAGNOSTICS}
    allowed = {field for fields in intervals.values() for field in fields}
    require(event.keys() <= allowed | {"triggerId"} and "receivedAt" in event)
    require(all(type(t) is int and t >= 0 for field,t in event.items() if field != "triggerId"))
    result = {}
    for metric, (start, end) in intervals.items():
        if start in event and end in event:
            result[metric] = event[end] - event[start]
            require(result[metric] >= 0)
        elif metric in ("captureCostMs", "treeCollectionMs"):
            require(start not in event and end not in event)
    require(rule["metric"] in result)
    # A capture can overlap application work, but cannot be from a previous operation.
    origin = event.get("dispatchAt", event["receivedAt"])
    for key in ("captureStartedAt", "treeStartedAt"):
        require(key not in event or event[key] >= origin)
    if "firstEffectAt" in event:
        require("dispatchAt" in event and event["firstEffectAt"] >= event["receivedAt"])
    if "settledAt" in event:
        require(event.get("firstEffectAt", 0) <= event["settledAt"])
    return result


def timing_rows(rules, source, target):
    timings = rules.get("timing", {})
    for side in (source, target):
        require(side.get("timing", {}).keys() == timings.keys())
    for side in (source, target):
        ids = [event["triggerId"] for event in side.get("timing", {}).values()]
        require(len(ids) == len(set(ids)))
    result = {}
    for name, rule in timings.items():
        ends = [durations(side["timing"][name], rule) for side in (source, target)]
        a,b = [v[rule["metric"]] for v in ends]
        delta = abs(b-a) if rule["mode"] == "absolute" else max(0,b-a)
        result[name] = dict(rule, source=ends[0], target=ends[1], signedDeltaMs=b-a, value=delta,
                            status="PASS" if delta <= rule["limitMs"] else "FAIL")
    return result


def _validate_signals(case):
    signals = case.get("signals", {})
    require(isinstance(signals, dict) and set(signals) <= {"effects", "facts", "content", "timing", "capture"})
    require(all(isinstance(v, dict) for v in signals.values()))
    require(case["basis"] == "paired" or not any(signals.values()))
    validate_timing(signals.get("timing", {}))
    if signals.get("capture"):
        require(set(signals["capture"]) == {"window"})
        stamp(signals["capture"]["window"])
    facts = {}
    for name, item in signals.get("content", {}).items():
        require(_name(name) and isinstance(item, dict) and set(item) == {"kind", "binding", "channel"})
        kind, channel = item["kind"], item["channel"]
        require(_name(channel) and kind in {"deterministic", "semantic-dynamic", "transient",
                                          "render-noise", "replayable"})
        stamp(item["binding"])
        if channel in MEDIA:
            require("ui" in case["dimensions"] and kind != "semantic-dynamic")
            require(kind != "transient" or channel == "video")
            require(kind != "render-noise" or channel != "video")
        else:
            require(kind not in ("render-noise", "transient"))
            facts[name] = kind
    require(signals.get("facts", {}) == facts)
    for name, rule in signals.get("effects", {}).items():
        require(_name(name) and isinstance(rule, dict) and rule["expect"] in ("change", "unchanged"))
        kind = rule["kind"]
        fields = {"value": {"channel"}, "node": {"step"}, "region": {"step", "region"}}
        require(kind in fields and set(rule) == fields[kind] | {"kind", "expect", "binding"})
        require(all(_name(rule[f]) for f in fields[kind]))
        require(kind != "value" or rule["channel"] not in MEDIA)
        stamp(rule["binding"])
    return signals


def plan(cases):
    require(isinstance(cases, list) and cases)
    result = {}
    for case in cases:
        key = case["id"]
        require(isinstance(key, str) and key.strip() and key not in result)
        values = case["exact"]
        require(isinstance(values, list) and all(isinstance(k, str) and k for k in values)
                and len(set(values)) == len(values))
        require(case["basis"] in ("paired", "assertion"))
        require(case["basis"] == "paired" or not values)
        dimensions = case["dimensions"]
        require(isinstance(dimensions, list) and "functional" in dimensions and
                set(dimensions) <= {"functional", "ui", "dom", "path"})
        goals = case["goals"]
        require(isinstance(goals, dict))
        require(len(set(dimensions)) == len(dimensions))
        for goal_id, goal in goals.items():
            require(isinstance(goal_id, str) and goal_id.strip())
            require(goal["dimension"].lower() in dimensions and goal["unit"] and goal["metric"])
            name = goal["metric"]
            if name in metrics.METRICS:
                schema = metrics.METRICS[name]
                require(schema["role"] == "goal" and schema["unit"] == goal["unit"]
                        and schema["dimension"] == goal["dimension"])
                metrics.validate_bound(name, goal["operator"], goal["threshold"])
            else:
                # Custom providers are validated by the source planner and pinned by digest.
                stamp(goal["provider"])
                require(metrics.number(goal["threshold"]) >= 0)
                metrics.higher(goal["operator"])
        signals = _validate_signals(case)
        result[key] = dict(signals=signals, goals=goals, source=stamp(case["source"]), basis=case["basis"],
                           exact=values, dimensions=case["dimensions"])
    return result


def measure(goals, readings):
    require(readings.keys() == goals.keys())
    result = {}
    for key, goal in goals.items():
        item = readings[key]
        value = item["value"]
        if "ratio" in item:
            require(goal["metric"] in metrics.COUNT_RATIOS)
            n, d = item["ratio"]
            require(type(n) is int and type(d) is int and 0 <= n <= d and d > 0
                    and type(value) in (int, float) and value == n / d)
            value = Fraction(n, d)
        if value is not None:
            if goal["metric"] in metrics.METRICS:
                metrics.checked_value(goal["metric"], value)
            else:
                require(metrics.number(value) >= 0)
        met = value is not None and metrics.passes(value, goal["operator"], goal["threshold"])
        result[key] = "MET" if met else "OVER" if value is not None else "MISSING"
    return result


def effect_issues(rules, source, target):
    """A transition must start from the same object state and reproduce its observed result."""
    findings = {}
    media = {item["channel"] for item in rules.get("content", {}).values()} & MEDIA
    for side in (source, target):
        require(isinstance(side, dict) and set(side) <= {"effects", "facts", "media", "timing", "capture"})
        require(("capture" in side) == bool(rules.get("capture")))
        if "capture" in side:
            capture = side["capture"]
            require(set(capture) == {"frames", "windowMs", "skewSumMs"})
            frames = capture["frames"]
            require(isinstance(frames, list) and 1 <= len(frames) <= 128 and all(set(frame) == {"intervalBeforeMs","captureSkewMs"}
                    and all(type(n) is int and n >= 0 for n in frame.values()) and frame["intervalBeforeMs"] > 0
                    for frame in frames))
            require(type(capture["windowMs"]) is int and type(capture["skewSumMs"]) is int
                    and capture["windowMs"] == sum(sum(f.values()) for f in frames)
                    and capture["skewSumMs"] == sum(f["captureSkewMs"] for f in frames))
        require(side.get("media", {}).keys() == media)
        for channel in media:
            stamp(side["media"][channel])
        for key in ("effects", "facts"):
            require(side.get(key, {}).keys() == rules.get(key, {}).keys())
    for name, rule in rules.get("effects", {}).items():
        left, right = source["effects"][name], target["effects"][name]
        for pair in (left, right):
            require(isinstance(pair, list) and len(pair) == 2)
            for value in pair:
                stamp(value)
        require(rule["expect"] in ("change", "unchanged"))
        if (left[0] != left[1]) != (rule["expect"] == "change"):
            raise ValueError("source effect contradicts expectation: " + name)
        if left != right:
            findings["local:" + name] = "initial" if left[0] != right[0] else "outcome"
    for name in rules.get("facts", {}):
        if stamp(source["facts"][name]) != stamp(target["facts"][name]):
            findings["dynamic:" + name] = "business"
    for name, result in timing_rows(rules, source, target).items():
        if result["status"] == "FAIL":
            findings["timing:" + name] = "response"
    return findings


def evaluate(request):
    scope = plan(request["cases"])
    context = request["context"]
    for key in ("attempt", "sample", "count"):
        require(type(context[key]) is int and context[key] >= (0 if key == "attempt" else 1))
    require(context["sample"] <= context["count"] and type(context["final"]) is bool)
    stamp(context["candidate"])
    stamp(context["plan"])
    require(request["pairs"].keys() == scope.keys())
    rows = {}
    for cid, rule in scope.items():
        pair = request["pairs"][cid]
        stamp(pair["proof"])
        codes = pair["exitCodes"]
        require(isinstance(codes, list) and all(type(v) is int for v in codes))
        if rule["basis"] == "assertion":
            require(codes)
        else:
            require(rule["exact"] or rule["goals"] or rule["signals"].get("timing") or pair.get("verifiedChecks"))
        verified = pair.get("verifiedChecks", {})
        require(isinstance(verified, dict) and all(isinstance(k, str) and k and v in ("PASS", "FAIL")
                                                   for k, v in verified.items()))
        route = pair["route"]
        require(route is None or isinstance(route, str) and route.strip())
        reference, actual = pair["source"], pair["target"]
        require(reference.keys() == actual.keys() == set(rule["exact"]))
        differences = [k for k in rule["exact"] if stamp(reference[k]) != stamp(actual[k])]
        goals = measure(rule["goals"], pair["readings"])
        if "MISSING" in goals.values():
            route = route or "TEST"
        elif "OVER" in goals.values():
            route = route or "IMPLEMENTATION"
        if any(codes) and not pair["route"]:
            route = "TEST"
        checks = pair["failedChecks"]
        require(isinstance(checks, list) and all(isinstance(k, str) and k for k in checks))
        checks = checks + [k for k, v in verified.items() if v == "FAIL"]
        signals = pair.get("signals", {})
        if any(rule["signals"].values()):
            require(signals.keys() == {"source", "target"})
        else:
            require(not signals)
        local = effect_issues(rule["signals"], signals.get("source", {}), signals.get("target", {}))
        for key, item in rule["signals"].get("content", {}).items():
            channel = item["channel"]
            if channel not in MEDIA:
                continue
            if channel in rule["exact"]:
                for side in ("source", "target"):
                    require(pair[side][channel] == digest(signals[side]["media"][channel]))
            else:
                # Equivalence belongs to native verification, never to equality of raw files.
                require(channel in verified or "targetMedia" in verified or "visualChecks" in verified)
        checks.extend(local)
        if differences or checks:
            route = route or "IMPLEMENTATION"
        repairs = sorted(set(differences + checks))
        if route != "IMPLEMENTATION":
            repairs = []
        steps = {}
        for name, effect in rule["signals"].get("effects", {}).items():
            key = "local:" + name
            before, after = signals["target"]["effects"][name]
            steps[name] = dict(kind=effect["kind"], expected=effect["expect"],
                               observed="change" if before != after else "unchanged",
                               status="FAIL" if key in local else "PASS")
            if "step" in effect:
                steps[name]["step"] = effect["step"]
            if key in local:
                steps[name]["phase"] = local[key]
        rows[cid] = dict(local=local, repairChannels=repairs, goals=goals, differences=differences, route=route,
                         status="PASS" if not route else "FAIL" if route == "IMPLEMENTATION" else "BLOCKED")
        if rule["signals"].get("capture"):
            capture = rows[cid]["captureTiming"] = {s: signals[s]["capture"] for s in ("source","target")}
            left, right = capture["source"], capture["target"]
            rows[cid]["captureComparison"] = dict(
                windowDeltaMs=right["windowMs"]-left["windowMs"],
                skewSumDeltaMs=right["skewSumMs"]-left["skewSumMs"],
                frameCounts=[len(left["frames"]), len(right["frames"])],
                businessMeasured=any(t["metric"] == "businessResponseMs"
                                     for t in rule["signals"].get("timing", {}).values()))
        if rule["signals"].get("timing"):
            rows[cid]["timing"] = timing_rows(rule["signals"], signals["source"], signals["target"])
        if steps:
            rows[cid]["effects"] = steps
    return dict(rows=rows, accepted=all(not row["route"] for row in rows.values()))


def respond(request):
    require(request["protocol"] == PROTOCOL and request["action"] in ("plan", "evaluate"))
    output = plan(request["cases"]) if request["action"] == "plan" else evaluate(request)
    return dict(protocol=PROTOCOL, requestSha256=digest(request), result=output)
