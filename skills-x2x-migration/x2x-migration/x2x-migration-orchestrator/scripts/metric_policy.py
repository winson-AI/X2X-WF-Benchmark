"""Resolve project defaults and pinned, declarative measurement providers before freezing cases."""
from copy import deepcopy
from fractions import Fraction
import hashlib

import governance as gov
import metric_coverage
import metric_contract as contract


# Only controller measurements can become acceptance goals. Keep the evidence
# selectors local while the portable catalogue owns units, direction and range.
_CHANNELS = {
    "UI": ("visualChecks", {"frame"}, {"region"}),
    "DOM": ("layoutChecks", {"component"}, {"step", "phase"}),
    "Path": ("actionTiming", {"step"}, set()),
}


def _schema(definition):
    dimension = definition["dimension"]
    channel, required, optional = _CHANNELS[dimension]
    return dimension, channel, definition["unit"], definition["range"][1], required, optional


METRICS = {key: _schema(d) for key, d in contract.METRICS.items() if d["role"] == "goal"}


def _natural(value):
    return type(value) in (int, float) and 0 <= value < float("inf")


def _input(goal):
    provider = goal.get("provider")
    names = provider.get("weights") if isinstance(provider, dict) else None
    return next(iter(names)) if isinstance(names, dict) and names else goal.get("metric")


def _default(goal):
    name = _input(goal)
    return contract.operator_for(name) if isinstance(name, str) and name in METRICS else "<="


def operator(goal):
    return goal.get("operator", _default(goal))


def valid_operator(goal):
    default = _default(goal)
    return operator(goal) in (default, default[0])


def custom_name(name):
    """The portable catalogue reserves both canonical names and public aliases."""
    try:
        contract.canonical(name)
    except ValueError:
        return True
    return False


def _maximum(provider):
    maxima = {k: METRICS[k][3] for k in provider["weights"]}
    return None if None in maxima.values() else _aggregate(provider, maxima)


def valid_bound(goal):
    value, op = goal.get("threshold"), operator(goal)
    if not _natural(value) or not valid_operator(goal):
        return False
    if "provider" not in goal:
        try:
            contract.validate_bound(goal.get("metric"), op, value)
        except ValueError:
            return False
        return True
    limit = upper_limit(goal)
    if (limit is not None and value > limit) or (op == "<" and value == 0):
        return False
    # A positive weighted gain may never reach the upper limit of its unit.
    peak = _maximum(goal["provider"]) if contract.higher(op) else None
    return peak is None or passes(goal, peak)


def valid_reading(goal, value):
    if not _natural(value):
        return False
    if "provider" in goal:
        try:
            validate_provider(goal["provider"])
        except ValueError:
            return False
        peak = _maximum(goal["provider"])
        # Measures are serialized once, so a rounded representation of the peak is valid.
        return peak is None or value <= peak or value == float(peak)
    limit = upper_limit(goal)
    return limit is None or value <= limit


def upper_limit(goal):
    provider = goal.get("provider")
    if isinstance(provider, dict) and "normalization" in provider:
        return None
    name = _input(goal)
    return METRICS[name][3] if isinstance(name, str) and name in METRICS else None


def passes(goal, value):
    return value is not None and contract.passes(value, operator(goal), goal.get("threshold", 0))


def gap(goal, value):
    return contract.gap(value, operator(goal), goal.get("threshold", 0))


def progress(goal, before, after):
    change = contract.number(after) - contract.number(before)
    return change if contract.higher(operator(goal)) else -change


def sufficient_gain(goal, gain):
    """Use unrounded, direction-aware gains for preview, state and aggregate progress."""
    return gain is not None and gain > 0 and gain >= contract.number(goal.get("minImprovement", 0))


def worst_key(goal, value):
    """Missing evidence is worse than any reading for either direction."""
    return (value is None, None if value is None else -value if contract.higher(operator(goal)) else value)


def retains_bound(old, new):
    return (valid_bound(new) and contract.tighter(operator(new), new["threshold"], operator(old), old["threshold"]))


def validate_provider(definition):
    # Positive weights preserve the direction of every constituent.
    gov.require(isinstance(definition, dict)
                and definition.keys() - {"normalization"} == {"unit", "weights", "sha256"}
                and isinstance(definition["weights"], dict) and definition["weights"]
                and all(_natural(v) and v > 0 for v in definition["weights"].values()),
                "invalid metric provider")
    keys = definition["weights"]
    gov.require(all(k in METRICS for k in keys), "invalid metric inputs")
    gov.require(len({METRICS[k][0] for k in keys}) == 1, "mixed metric dimensions")
    gov.require(len({contract.higher(contract.operator_for(k)) for k in keys}) == 1, "mixed metric directions")
    if "normalization" in definition:
        bases = definition["normalization"]
        gov.require(isinstance(bases, dict) and bases.keys() == keys.keys()
                    and all(_natural(v) and v > 0 for v in bases.values()) and definition["unit"] == "score",
                    "invalid metric normalization")
    else:
        gov.require(all(METRICS[k][2] == definition["unit"] for k in keys),
                    "incompatible metric units")
        if METRICS[next(iter(keys))][3] is not None:
            gov.require(sum(map(contract.number, keys.values())) <= 1, "metric weights exceed unit range")
    gov.require(isinstance(definition["sha256"], str) and len(definition["sha256"]) == 64
                and all(c in "0123456789abcdef" for c in definition["sha256"]),
                "missing metric provider digest")


def counts(goal, sample):
    """Preserve the actual numerator and denominator for replay and future threshold changes."""
    name = goal.get("metric")
    if name in ("changedPixelRatio", "pixelAgreementRatio") and "changedPixels" in sample:
        n, d = sample["changedPixels"], sample["checkedPixels"]
        return [n if name == "changedPixelRatio" else d - n, d]


def readings(goal):
    if "ratioSamples" in goal:
        return [Fraction(n, d) for n, d in goal["ratioSamples"]]
    return goal.get("samples", [goal.get("value")])


def reading(goal):
    if "ratioSamples" in goal:
        return contract.worst(readings(goal), operator(goal))
    return goal.get("value")


def _reading(name, sample):
    if pair := counts(dict(metric=name), sample):
        return Fraction(*pair)
    if name == "pixelAgreementRatio" and sample.get("changedPixelRatio") is not None:
        return 1 - contract.number(sample["changedPixelRatio"])
    return sample.get(name)


def _aggregate(provider, inputs):
    weights = {k: contract.number(v) for k, v in provider["weights"].items()}
    bases = provider.get("normalization", {})
    total = sum(contract.number(inputs[k]) * w / contract.number(bases.get(k, 1)) for k, w in weights.items())
    return total / sum(weights.values()) if bases else total


def measure(goal, sample):
    if "provider" not in goal:
        return _reading(goal["metric"], sample)
    provider = goal["provider"]
    inputs = {k: _reading(k, sample) for k in provider["weights"]}
    if any(v is None for v in inputs.values()):
        return None
    return serialized(goal, _aggregate(provider, inputs))


def serialized(goal, total):
    """Reject an irreproducible boundary decision when no exact counts travel with the value."""
    gov.require(total <= Fraction("1.7976931348623157e308"), "metric overflow")
    value = float(total)
    # A serialized value must reproduce the exact boundary decision, including strict equality.
    gov.require(passes(goal, total) == passes(goal, value) and (not total or value > 0),
                "metric precision insufficient for threshold")
    return value


def _retained(old, new, revise):
    updated = dict(new, threshold=old["threshold"])
    if revise and isinstance(new.get("repair"), dict):
        if "repair" not in old:
            updated.pop("repair")
        elif old["repair"].get("targetRef") != new["repair"].get("targetRef"):
            return False
        else:
            updated["repair"] = old["repair"]
    updated.pop("operator", None)
    return gov.same({k: v for k, v in old.items() if k != "operator"}, updated)


def retains(previous, current, *, revise=True):
    """Retain measurement semantics and bound spans. A later repair may revise its hypothesis."""
    if not isinstance(current, list) or not all(isinstance(g, dict) for g in current):
        return False
    indexed = {g.get("id"): g for g in current if isinstance(g.get("id"), str)}
    return len(indexed) == len(current) and all(
        (new := indexed.get(old["id"])) and _retained(old, new, revise) and retains_bound(old, new)
        for old in previous)


def apply(cfg, cases, base, pinned):
    policy = cfg.get("metricPolicy", {})
    gov.require(isinstance(policy, dict) and policy.keys() <= {"rules", "providers", "coverage"}, "invalid metric policy")
    providers = {}
    gov.require(isinstance(policy.get("providers", []), list), "invalid provider list")
    for ref in policy.get("providers", []):
        gov.require(isinstance(ref, dict) and ref.keys() == {"path", "sha256"}, "invalid metric reference")
        path = gov.local(base, ref["path"])
        data = path.read_bytes()
        stamp = hashlib.sha256(data).hexdigest()
        gov.require(stamp == ref["sha256"] and (pinned is None or pinned.setdefault(str(path), stamp) == stamp),
                    "changed metric provider")
        catalog = gov.strict_json(data)
        gov.require(isinstance(catalog, dict) and catalog, "empty metric provider")
        for name, spec in catalog.items():
            gov.require(gov.text(name, "metric name") not in providers and custom_name(name)
                        and isinstance(spec, dict)
                        and spec.keys() - {"normalization"} == {"unit", "weights"}, "duplicate or invalid metric provider")
            providers[name] = dict(spec, sha256=stamp)
            validate_provider(providers[name])
    expanded = metric_coverage.expand(policy.get("coverage", []), cases, providers, METRICS)
    rules = policy.get("rules", [])
    ids = {c["id"] for c in cases} if rules else set()
    gov.require(isinstance(rules, list), "invalid metric rules")
    for rule in rules:
        gov.require(isinstance(rule, dict) and rule.keys() <= {"caseIds", "goals"}
                    and isinstance(rule.get("goals"), list) and rule["goals"], "invalid metric rule")
        if "caseIds" in rule:
            keys = rule["caseIds"]
            gov.require(isinstance(keys, list) and keys and all(isinstance(k, str) and k in ids for k in keys)
                        and len(set(keys)) == len(keys), "unbound metric scope")
    for case in cases:
        merged = {}
        layers = [r["goals"] for r in sorted(rules, key=lambda r: "caseIds" in r)
                  if "caseIds" not in r or case["id"] in r["caseIds"]]
        if case.get("id") in expanded:
            layers.insert(0, expanded[case["id"]])
        if "acceptanceGoals" in case:
            layers.append(case["acceptanceGoals"])
        for layer in layers:
            gov.require(isinstance(layer, list) and layer, "empty acceptance goals")
            seen = set()
            for item in layer:
                gov.require(isinstance(item, dict) and "provider" not in item and _natural(item.get("threshold")),
                            "invalid acceptance goal")
                name = gov.text(item.get("id"), "acceptance goal id")
                gov.require(name not in seen, "duplicate goal id")
                seen.add(name)
                goal = deepcopy(item)
                metric = gov.text(goal.get("metric"), "metric name")
                if metric in providers:
                    goal["provider"] = providers[metric]
                if name in merged:
                    gov.require(retains([merged[name]], [goal], revise=False), "cannot weaken or rebind goal: " + name)
                merged[name] = goal
        if merged:
            case["acceptanceGoals"] = list(merged.values())
    return cases
