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
    samples = []
    if "sampling" in rules.get("probe", {}) and source is not target:
        runs = set()
        for side, signals in (("source",source), ("target",target)):
            trace = signals["probe"]
            samples.append(probe_series(rules["probe"], side, trace, signals["timing"]))
            ids = {trace["runId"]} | {v["trace"]["runId"] for v in trace["samples"]}
            require(runs.isdisjoint(ids))
            runs.update(ids)
    for name, rule in timings.items():
        ends = [durations(side["timing"][name], rule) for side in (source, target)]
        a,b = [v[rule["metric"]] for v in ends]
        delta = abs(b-a) if rule["mode"] == "absolute" else max(0,b-a)
        result[name] = dict(rule, source=ends[0], target=ends[1], signedDeltaMs=b-a, value=delta,
                            status="PASS" if delta <= rule["limitMs"] else "FAIL")
        if samples:
            left, right = [series[name] for series in samples]
            delta = [abs(y-x) if rule["mode"] == "absolute" else max(0,y-x) for x,y in zip(left,right)]
            index = delta.index(max(delta))
            # Every diagnostic attached to the verdict must describe the same pair.
            measured = []
            for signals in (source, target):
                trace = signals["probe"]
                steps = signals["timing"] if not index else trace["samples"][
                    rules["probe"]["sampling"]["warmup"] + index - 1]["timing"]
                measured.append(durations(steps[name], rule))
            result[name].update(sourceSeries=distribution(left), targetSeries=distribution(right),
                                source=measured[0], target=measured[1], worstPair=index+1,
                                signedDeltaMs=right[index]-left[index], primaryDeltaMs=delta[0],
                                pairedDeltaMs=delta, value=delta[index],
                                sourceReview=any(x-y > rule["limitMs"] for x,y in zip(left,right))
                                             and rule["mode"] == "absolute",
                                status="PASS" if delta[index] <= rule["limitMs"] else "FAIL")
    return result


ROLES = {"entry", "action", "state", "render", "effect"}


def validate_probe(plan, steps):
    require(isinstance(plan, dict) and set(plan) - {"sampling"} == {"source", "target", "maxOverheadMs"})
    if "sampling" in plan:
        policy = plan["sampling"]
        require(isinstance(policy, dict) and set(policy) == {"count","warmup","mode"})
        require(type(policy["count"]) is int and 2 <= policy["count"] <= 128)
        require(type(policy["warmup"]) is int and 0 <= policy["warmup"] <= 16)
        require(policy["mode"] in ("cold", "warm", "steady"))
        require(all(v["metric"] == "businessResponseMs" for v in steps.values()))
    require(type(plan["maxOverheadMs"]) is int and plan["maxOverheadMs"] >= 0)
    for side in ("source", "target"):
        require(plan[side].keys() == steps.keys() and steps)
        for name, chain in plan[side].items():
            require(isinstance(chain, list) and len(chain) >= 2)
            require(chain[0]["role"] == "action" and chain[-1]["role"] in {"effect", "state", "render"})
            for site in chain:
                require(set(site) == {"role", "file", "symbol", "line", "sha256"})
                require(site["role"] in ROLES and _name(site["symbol"]) and _name(site["file"]))
                require(type(site["line"]) is int and site["line"] > 0)
                stamp(site["sha256"])


def distribution(values):
    from statistics import median
    middle = median(values)
    result = dict(count=len(values), medianMs=middle, maxMs=max(values),
                  madMs=median(abs(x-middle) for x in values))
    if len(values) >= 20:
        result["p95Ms"] = sorted(values)[(95*len(values)-1)//100]
    return result


def probe_series(plan, side, trace, steps):
    """The primary measurement remains mandatory. Never trim an outlier or pool runs across builds."""
    policy = plan["sampling"]
    extra = trace.get("samples")
    require(isinstance(extra, list) and len(extra) == policy["warmup"] + policy["count"] - 1)
    primary = {k:v for k,v in trace.items() if k != "samples"}
    ordered = any(isinstance(v,dict) and "ordinal" in v for v in extra)
    main = dict(trace=primary, timing=steps)
    if ordered:
        main["ordinal"] = policy["warmup"]
    records = extra[:policy["warmup"]] + [main] + extra[policy["warmup"]:]
    identifiers, triggers, verifications = set(), set(), set()
    fixed = ("caseId","inputSha256","buildSha256","controlBuild","controlOutcome","probeOutcome")
    values = {name:[] for name in steps}
    for i, entry in enumerate(records):
        require(isinstance(entry, dict) and entry.keys() == main.keys())
        if ordered:
            require(type(entry["ordinal"]) is int and entry["ordinal"] == i)
        obs, timing = entry["trace"], entry["timing"]
        require(all(obs[k] == primary[k] for k in fixed) and timing.keys() == steps.keys())
        _verify_events(plan, side, obs, timing)
        require(all(_name(event["triggerId"]) for event in timing.values()))
        require(obs["runId"] not in identifiers)
        identifiers.add(obs["runId"])
        require(obs["verificationId"] not in verifications)
        verifications.add(obs["verificationId"])
        for name,event in timing.items():
            require(_name(event["triggerId"]) and event["triggerId"] not in triggers)
            triggers.add(event["triggerId"])
            ms = durations(event, {"metric":"businessResponseMs"})["businessResponseMs"]
            if i >= policy["warmup"]:
                values[name].append(ms)
    return values


def verify_probe(plan, side, trace, timings):
    if "sampling" not in plan:
        return _verify_events(plan, side, trace, timings)
    values = probe_series(plan, side, trace, timings)
    result = _verify_events(plan, side, {k:v for k,v in trace.items() if k != "samples"}, timings)
    result["maxOverheadMs"] = max([result["maxOverheadMs"]] + [
        max(entry["trace"]["overheadMs"]) for entry in trace["samples"]])
    result.update(traceSha256=digest(trace), statistics={k:distribution(v) for k,v in values.items()})
    return result


def _verify_events(plan, side, trace, timings):
    """Replay ordered application events. Calibration never adjusts the measured duration."""
    if "sampling" in plan:
        require(trace.get("mode") == plan["sampling"]["mode"])
        trace = {k:v for k,v in trace.items() if k != "mode"}
    require(set(trace) == {"side","caseId","verificationId","inputSha256","buildSha256","runId","unit","clock",
                           "controlBuild","probeBuild","controlOutcome","probeOutcome","overheadMs","events"})
    require(_name(trace["runId"]) and _name(trace["verificationId"]) and _name(trace["caseId"]))
    stamp(trace["inputSha256"])
    require(trace["probeBuild"] == trace["buildSha256"])
    require(trace["side"] == side and trace["unit"] == "ms" and trace["clock"] == "monotonic")
    require(trace["events"].keys() == plan[side].keys() == timings.keys())
    require(stamp(trace["controlBuild"]) != stamp(trace["probeBuild"]))
    require(stamp(trace["controlOutcome"]) == stamp(trace["probeOutcome"]))
    calibration = trace["overheadMs"]
    require(isinstance(calibration, list) and len(calibration) >= 3 and
            all(type(v) is int and 0 <= v <= plan["maxOverheadMs"] for v in calibration))
    ids = {v["triggerId"] for v in timings.values()}
    for step, chain in plan[side].items():
        events = trace["events"][step]
        measurement = timings[step]
        require(len(events) == len(chain) and "businessCompletedAt" in measurement)
        parent = measurement["triggerId"]
        previous = measurement["receivedAt"]
        for site,event in zip(chain,events):
            require(set(event) == {"site","id","parent","atMs"})
            require(event["site"] == digest(site) and event["parent"] == parent)
            require(_name(event["id"]) and event["id"] not in ids and event["id"] != measurement["triggerId"])
            require(type(event["atMs"]) is int and event["atMs"] >= previous)
            ids.add(event["id"])
            previous, parent = event["atMs"], event["id"]
        require(events[0]["atMs"] == measurement["receivedAt"] and previous == measurement["businessCompletedAt"])
    return dict(verifiedSteps=sorted(timings), maxOverheadMs=max(calibration),
                traceSha256=digest(trace), controlBuild=trace["controlBuild"], probeBuild=trace["probeBuild"])


def _validate_signals(case):
    signals = case.get("signals", {})
    require(isinstance(signals, dict) and set(signals) <= {"effects", "facts", "content", "timing", "capture", "probe"})
    require(all(isinstance(v, dict) for v in signals.values()))
    require(case["basis"] == "paired" or not any(signals.values()))
    validate_timing(signals.get("timing", {}))
    if signals.get("probe"):
        validate_probe(signals["probe"], signals["timing"])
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
        require(isinstance(side, dict) and set(side) <= {"effects", "facts", "media", "timing", "capture", "probe"})
        require(("probe" in side) == bool(rules.get("probe")))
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
            findings["timing:" + name] = "source-review" if result.get("sourceReview") else "response"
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
        if "source-review" in local.values() and route in (None, "IMPLEMENTATION"):
            route = "SOURCE"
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
        if rule["signals"].get("probe"):
            require(signals["source"] is not signals["target"])
            traces = [signals[s]["probe"] for s in ("source", "target")]
            require(all(t["caseId"] == cid for t in traces)
                    and traces[0]["inputSha256"] == traces[1]["inputSha256"]
                    and traces[0]["runId"] != traces[1]["runId"])
            for s in ("source", "target"):
                require("logic" in pair[s] and pair[s]["logic"] == signals[s]["probe"]["probeOutcome"])
            rows[cid]["probe"] = {s:verify_probe(rule["signals"]["probe"],s,signals[s]["probe"],signals[s]["timing"])
                                  for s in ("source","target")}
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
