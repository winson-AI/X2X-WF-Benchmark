"""Validate the frozen sample and report possible branch boundaries without changing cases."""
from collections import defaultdict
from copy import deepcopy
import hashlib
import operator
import re

from governance import digest, local, require, same, strict_json, text


_MISSING = object()
_ORDER = {"gt": operator.gt, "gte": operator.ge, "lt": operator.lt, "lte": operator.le}
_FIELD = re.compile(r"[\w-]+(?:\.[\w-]+)*")


def _lookup(value, path):
    require(isinstance(path, str) and _FIELD.fullmatch(path), "invalid input field path")
    parts = path.split(".")
    for index, part in enumerate(parts):
        if isinstance(value, dict):
            value = value.get(part, _MISSING)
            require(value is not _MISSING or index == len(parts) - 1, "missing input container")
        else:
            require(isinstance(value, list) and re.fullmatch(r"0|[1-9][0-9]*", part)
                    and int(part) < len(value), "invalid input container or array index")
            value = value[int(part)]
    return value


def has_input(spec, path):
    """A flow may also address the explicitly tested absence of a field."""
    require("input" in spec, "input required for data flow")
    return (_lookup(spec["input"], path) is not _MISSING
            or any(r["op"] == "missing" and r["path"] == path for r in conditions(spec)))


def _matches(value, rule):
    op = rule.get("op")
    require(op in ("eq", "ne", "gt", "gte", "lt", "lte", "missing", "exists", "nonblank"),
            "unknown input condition")
    keys = {"path", "op"} if op in ("missing", "exists", "nonblank") else {"path", "op", "value"}
    require(rule.keys() == keys, "invalid input condition fields")
    if op == "missing":
        return value is _MISSING
    if value is _MISSING:
        return False
    if op == "exists":
        return True
    if op == "nonblank":
        return isinstance(value, str) and bool(value.strip())
    expected = rule["value"]
    if op in _ORDER:
        return (type(value) in (int, float) and type(expected) in (int, float)
                and _ORDER[op](value, expected))
    return same(value, expected) == (op == "eq")


def conditions(spec):
    if "when" not in spec:
        return []
    condition = spec["when"]
    require(isinstance(condition, dict), "when requires a structured input condition")
    rules = condition["all"] if condition.keys() == {"all"} else [condition]
    require(isinstance(rules, list) and rules, "when needs at least one clause")
    for rule in rules:
        require(isinstance(rule, dict), "invalid input condition")
        actual = _lookup(spec["input"], rule.get("path"))
        require(_matches(actual, rule), f"input does not satisfy when: {spec['id']} / {rule['path']}")
    return rules


def _binding(spec, root, rules, pinned):
    ref = spec["inputBinding"]
    keys = {"path", "sha256", "source", "purpose", "fields"}
    require(isinstance(ref, dict) and keys <= ref.keys() <= keys | {"sourceBuildSha256"},
            "invalid inputBinding fields")
    path = local(root, ref["path"])
    require(path.is_file(), "missing external input")
    raw = path.read_bytes()
    stamp = hashlib.sha256(raw).hexdigest()
    require(stamp == ref["sha256"], "external input digest mismatch")
    record = strict_json(raw.decode("utf-8"))
    identity = dict(caseId=spec["id"], source=text(ref["source"], "input source"),
                    purpose=text(ref["purpose"], "input purpose"))
    if "sourceBuildSha256" in ref:
        build = text(ref["sourceBuildSha256"], "source build")
        require(re.fullmatch("[0-9a-f]{64}", build), "invalid source build digest")
        identity["sourceBuildSha256"] = build
    require(isinstance(record, dict) and record.keys() == identity.keys() | {"data"}
            and all(record[k] == v for k, v in identity.items()), "external input identity mismatch")
    fields = ref["fields"]
    require(isinstance(fields, dict) and fields, "inputBinding requires a field map")
    absent = {rule["path"] for rule in rules if rule["op"] == "missing"}
    projected = {}
    for name, source_path in fields.items():
        require(isinstance(name, str) and re.fullmatch(r"[\w-]+", name), "invalid input field name")
        value = _lookup(record["data"], source_path)
        if value is _MISSING:
            require(name in absent, "missing external input field")
        else:
            projected[name] = value
    require(same(projected, spec["input"]), "external input projection mismatch")
    if pinned is not None:
        require(pinned.setdefault(str(path), stamp) == stamp, "pinned external input changed")
    return dict(sha256=stamp, identitySha256=digest(identity), fieldCount=len(fields))


def validate(spec, root, pinned=None):
    """Check optional scenario/path rules against the exact input sent to both endpoints."""
    if "inputBinding" not in spec and "when" not in spec:
        return None
    require("input" in spec, "input conditions require frozen input")
    summary = dict(caseId=text(spec.get("id"), "case ID"), inputSha256=digest(spec["input"]))
    rules = conditions(spec)
    if rules:
        summary.update(whenSha256=digest(spec["when"]), conditionCount=len(rules))
    if "inputBinding" in spec:
        summary["binding"] = _binding(spec, root, rules, pinned)
    return summary


def _boundary(rule):
    path, op = rule["path"], rule["op"]
    if op in ("exists", "missing"):
        return dict(path=path, op="missing" if op == "exists" else "exists"), None
    if op == "nonblank":
        return dict(path=path, op="eq", value=""), "emptyString"
    if op == "eq" and type(rule["value"]) is bool:
        return dict(path=path, op="eq", value=not rule["value"]), "oppositeBoolean"
    return dict(path=path, op="ne" if op == "eq" else "eq", value=rule["value"]), "condition"


def boundary_inputs(spec):
    """Flip one known predicate, preserving the original containers and other conditions."""
    rules = conditions(spec)
    for rule in rules:
        path, op, value = rule["path"], rule["op"], rule.get("value")
        parts = path.split(".")
        sample = deepcopy(spec["input"])
        parent = _lookup(sample, ".".join(parts[:-1])) if len(parts) > 1 else sample
        key = int(parts[-1]) if isinstance(parent, list) else parts[-1]
        if any(other["path"].startswith(path + ".") for other in rules):
            continue
        if op == "exists" and isinstance(parent, dict):
            del parent[key]
        elif op in ("gt", "lt", "ne"):
            parent[key] = value
        elif op in ("gte", "lte") and type(value) is int:
            parent[key] = value + (-1 if op == "gte" else 1)
        elif op == "eq" and type(value) is bool:
            parent[key] = not value
        elif op == "nonblank":
            parent[key] = ""
        else:
            continue
        if all(_matches(_lookup(sample, other["path"]), other) for other in rules if other is not rule):
            yield path, sample


def suggestions(specs):
    """Compare conditions within a feature/acceptance and preserve the other predicates."""
    groups = defaultdict(list)
    for spec in specs:
        rules = conditions(spec)
        binding = spec.get("inputBinding", {})
        scope = [spec.get("acceptanceId") or spec.get("feature") or spec["id"],
                 spec.get("stateId"), spec.get("target"),
                 binding.get("source"), binding.get("purpose"), binding.get("fields"),
                 binding.get("sourceBuildSha256")]
        for index, rule in enumerate(rules):
            field = rule["path"]
            context = sorted(digest(r) for r in rules if r["path"] != field)
            key = digest([scope, field, context])
            groups[key].append((spec, index, rule))
    result = []
    for group in groups.values():
        seen = set()
        for spec, index, rule in group:
            candidate, value_from = _boundary(rule)
            field = candidate["path"]
            stamp = digest(candidate)
            if stamp in seen:
                continue
            seen.add(stamp)
            if any(_matches(_lookup(other["input"], field), candidate) for other, _, _ in group):
                continue
            # Refer back to the frozen clause. Do not echo business values in diagnostics.
            item = dict(caseId=spec["id"], conditionIndex=index, path=field, op=candidate["op"])
            if value_from:
                item["valueFrom"] = value_from
            result.append(item)
    return result
