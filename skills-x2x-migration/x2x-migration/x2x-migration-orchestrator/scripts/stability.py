"""Repeated executions share one build and source. A failing sample always wins."""
import governance as gov
import metric_contract as contract
import metric_policy


def policy(cfg):
    settings = cfg.get("policy", {})
    count = settings.get("targetSamples", 1)
    final = settings.get("finalSamples", count)
    gov.require(type(count) is int and type(final) is int and 1 <= count <= final,
                "invalid targetSamples or finalSamples")
    return dict(targetSamples=count, finalSamples=final)


def targets(raw, count):
    """Validate the entire submitted series before an early failure can stop evaluation."""
    extra = raw.get("targetRepeats", [])
    gov.require(type(count) is int and count > 0 and isinstance(extra, list) and len(extra) == count - 1
                and raw.keys() - {"targetRepeats"} == {"source", "target"}, "incomplete target samples")
    runs = [raw["target"], *extra]
    if extra:
        stamp = raw["target"]["build"]["sha256"]
        for run in runs:
            gov.require(run["build"]["sha256"] == stamp and run.get("buildSha256", stamp) == stamp,
                        "changed repeated build")
    return runs


def _contract(goal):
    return {k: v for k, v in goal.items() if k not in ("value", "excess", "status", "stateSamples", "ratioSamples")}


def combine(reports, required=None):
    if required is None:
        required = len(reports)
    gov.require(type(required) is int and 0 < len(reports) <= required, "invalid sample count")
    if required == 1:
        return
    last = reports[-1]
    gov.require(all(r.keys() == last.keys() for r in reports), "incomplete repeated measurements")
    for key, goal in last.items():
        series = [r[key] for r in reports]
        basis = _contract(goal)
        gov.require(all(gov.same(_contract(g), basis) and "samples" not in g for g in series),
                    "inconsistent repeated metric basis")
        values = [g["value"] for g in series]
        counts = [g.get("ratioSamples") for g in series]
        if any("ratioSamples" in g for g in series):
            gov.require(all(_valid_counts(g, [g["value"]]) and c for g, c in zip(series, counts))
                        and len({c[0][1] for c in counts}) == 1, "inconsistent repeated pixel counts")
        worst = max(series, key=lambda g: metric_policy.worst_key(goal, metric_policy.reading(g)))
        states = goal.get("stateSamples", {})
        gov.require(all(g.get("stateSamples", {}).keys() == states.keys()
                        and all(isinstance(v, list) and len(v) == 1 for v in g.get("stateSamples", {}).values())
                        for g in series), "changed source checkpoints")
        combined = {k: [g["stateSamples"][k][0] for g in series] for k in states}
        goal.update(worst, samples=values, requiredSamples=required)
        if combined:
            goal["stateSamples"] = combined
        if counts[0]:
            goal["ratioSamples"] = [c[0] for c in counts]


def matches(goal, series, count):
    """Recompute the delivered worst sample from the sealed per-execution reports."""
    if not valid(goal, count) or len(series) != count:
        return False
    expected = _contract(goal)
    expected.pop("samples", None)
    expected.pop("requiredSamples", None)
    return all(valid(sample, 1) and gov.same(expected, _contract(sample))
               and sample.get("status") == "PASS" and sample.get("excess") == 0
               and metric_policy.passes(sample, metric_policy.reading(sample))
               and sample.get("ratioSamples") == ([goal["ratioSamples"][i]] if "ratioSamples" in goal else None)
               and gov.same(sample["value"], value)
               and gov.same(sample.get("stateSamples", {}), {k: [v[i]] for k, v in goal.get("stateSamples", {}).items()})
               for i, (sample, value) in enumerate(zip(series, goal.get("samples", [goal["value"]]))))


def state_key(step):
    return "before" if step is None else "step:" + step


def state_peaks(goal):
    return {name: contract.worst(series, metric_policy.operator(goal)) if series and None not in series else None
            for name, series in goal.get("stateSamples", {}).items()}


def measurement_stamp(goal):
    """Preserve sample order and source binding even when the aggregate is unchanged."""
    data = [goal.get("sourceBasis"), goal.get("samples", [goal.get("value")]), goal.get("stateSamples")]
    if "ratioSamples" in goal:
        data.append(goal["ratioSamples"])
    return gov.digest(data)


def _valid_counts(goal, values):
    """A historical numeric-only measurement remains readable. Never infer counts from a float."""
    if "ratioSamples" not in goal:
        return True
    pairs = goal["ratioSamples"]
    return (goal.get("metric") in ("changedPixelRatio", "pixelAgreementRatio")
            and isinstance(pairs, list) and len(pairs) == len(values)
            and all(isinstance(pair, list) and len(pair) == 2 and all(type(i) is int for i in pair)
                    and 0 <= pair[0] <= pair[1] and pair[1] > 0 and pair[0] / pair[1] == value
                    for pair, value in zip(pairs, values))
            and len({pair[1] for pair in pairs}) == 1)


def _valid_states(goal, values):
    if "phase" not in goal:
        return "stateSamples" not in goal
    states = goal.get("stateSamples")
    if not isinstance(states, dict) or not states:
        return False
    phase = goal["phase"]
    if phase == "timeline":
        if any(not isinstance(k, str) or k != "before" and not (k.startswith("step:") and k[5:].strip())
               for k in states):
            return False
    elif phase == "before":
        if "step" in goal or set(states) != {"before"}:
            return False
    elif phase != "transition" or not isinstance(goal.get("step"), str) or set(states) != {state_key(goal["step"])}:
        return False
    return (all(isinstance(v, list) and len(v) == len(values)
                and all(metric_policy.valid_reading(goal, x) for x in v) for v in states.values())
            and [contract.worst(point, metric_policy.operator(goal)) for point in zip(*states.values())] == values)


def valid(goal, required=None, *, allow_partial=False):
    if not isinstance(goal, dict) or type(goal.get("value")) not in (int, float) or not metric_policy.valid_operator(goal):
        return False
    values = goal.get("samples", [goal["value"]])
    count = goal.get("requiredSamples", len(values) if isinstance(values, list) else None)
    return (isinstance(values, list) and bool(values)
            and type(count) is int and (count == len(values) or allow_partial and count > len(values))
            and (required is None or type(required) is int and count == required)
            and all(metric_policy.valid_reading(goal, v) for v in values) and _valid_counts(goal, values)
            and contract.worst(values, metric_policy.operator(goal)) == goal.get("value") and _valid_states(goal, values))


def consistent(goals, proof):
    """Recheck recorded stability against the delivered measurements."""
    recorded = proof.get("stability", {})
    if not isinstance(recorded, dict) or not recorded.keys() <= goals.keys():
        return False
    evidence = proof.get("measurementStamps", {})
    if not isinstance(evidence, dict) or not evidence.keys() <= goals.keys():
        return False
    for key, goal in goals.items():
        if not valid(goal):
            return False
        count = len(goal.get("samples", [goal["value"]]))
        if "sampleLayer" in proof and proof["sampleLayer"] != str(count):
            return False
        if "stateSamples" in goal or "ratioSamples" in goal or key in evidence:
            if evidence.get(key) != measurement_stamp(goal):
                return False
        if key in recorded and not gov.same(recorded[key], summary(goal)):
            return False
    return True


def summary(goal, previous=None):
    values = goal.get("samples", [goal.get("value")])
    if not isinstance(values, list):
        values = []
    prior = previous or {}
    required = goal.get("requiredSamples", prior.get("requiredSamples", len(prior.get("samples", values))))
    if "samples" in goal and "requiredSamples" not in goal:
        required = max(required, len(values))
    numbers = [v for v in values if metric_policy.valid_reading(goal, v)]
    exact = metric_policy.readings(goal) if _valid_counts(goal, values) else values
    failed = [i for i, v in enumerate(values, 1)
              if not metric_policy.valid_reading(goal, v) or not metric_policy.passes(goal, exact[i-1])]
    complete = valid(goal, required)
    status = ("PARTIAL" if not complete else "PASS" if not failed else
              "OVER" if len(failed) == required else "INTERMITTENT")
    best, worst = (max, min) if contract.higher(metric_policy.operator(goal)) else (min, max)
    return dict(requiredSamples=required, completedSamples=len(values), validSamples=len(numbers), status=status,
                best=best(numbers, default=None), worst=worst(numbers, default=None),
                spread=max(numbers)-min(numbers) if numbers else None, failedSamples=failed,
                complete=complete)
