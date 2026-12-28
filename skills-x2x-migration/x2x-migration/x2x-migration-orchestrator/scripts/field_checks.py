"""Check declared observation support, then measure fields from the actual visible trees."""
from math import isfinite

import behavior_evidence
from governance import digest, require, same
from interaction_coverage import visible_nodes


_SIDES = ("source", "target")
_LISTS = {"attributes", "actions", "probes", "nodeIds"}
_SWITCHES = {"beforeTree", "navigation"}


def _name(value):
    return isinstance(value, str) and value and value.strip() == value


def _scalar(value):
    return (value is None or isinstance(value, (bool, str, int))
            or (isinstance(value, float) and isfinite(value)))


def validate(spec):
    """Validate the frozen oracle separately from runtime evidence."""
    if "fieldChecks" not in spec:
        return
    checks = spec["fieldChecks"]
    require(isinstance(checks, dict) and checks, "expected nonempty fieldChecks")
    for field, rule in checks.items():
        require(_name(field) and isinstance(rule, dict) and "expected" in rule
                and rule.keys() <= {"source", "target", "kind", "attribute", "expected", "before"},
                "invalid field assertion")
        kind = rule.get("kind", "value")
        require(kind in ("value", "list", "exists", "count"), "invalid field kind")
        if kind in ("value", "list"):
            require(_name(rule.get("attribute", "text")), "invalid field attribute")
        else:
            require("attribute" not in rule, "count and exists do not read attributes")
        for side in _SIDES:
            sel = rule.get(side)
            require(isinstance(sel, dict) and "id" in sel and sel.keys() <= {"id", "itemKey", "within"}
                    and all(map(_name, sel.values())), f"{side} needs a field selector")
        for key in ("expected", "before"):
            if key not in rule:
                continue
            value = rule[key]
            if kind == "list":
                require(isinstance(value, list) and all(map(_scalar, value)), "expected list of scalars")
            elif kind == "exists":
                require(type(value) is bool, "expected boolean for exists")
            elif kind == "count":
                require(type(value) is int and value >= 0, "expected nonnegative integer for count")
            else:
                require(_scalar(value), "expected a finite scalar")
            if kind != "value" and not value:
                require(all("within" in rule[side] for side in _SIDES),
                        "absence needs a visible container on each side")


def needs_before(spec):
    return any("before" in rule for rule in spec.get("fieldChecks", {}).values())


def request(spec, side):
    """Only selection and collection instructions may reach an observation hook."""
    require(side in _SIDES, "invalid side")
    fields = {}
    for name, rule in spec.get("fieldChecks", {}).items():
        read = dict(selector=dict(rule[side]), kind=rule.get("kind", "value"), beforeTree="before" in rule)
        if read["kind"] in ("value", "list"):
            read["attribute"] = rule.get("attribute", "text")
        fields[name] = read
    return fields


def _requirements(spec, side):
    """Yield logical field, capability family and requested member (None for switches)."""
    if "fieldChecks" in spec:
        yield "tree", "capabilities", "tree"
    for name, read in request(spec, side).items():
        sel = read["selector"]
        for key in ("id", "itemKey"):
            if key in sel:
                yield name, "attributes", key
        for key in ("id", "within"):
            if key in sel:
                yield name, "nodeIds", sel[key]
        if "attribute" in read:
            yield name, "attributes", read["attribute"]
        if read["beforeTree"]:
            yield name, "beforeTree", None
    live = spec.get("liveExecution", {})
    if "conditions" in live:
        for check in live["conditions"][side]:
            for key in ("id", "within"):
                if key in check:
                    yield "readiness", "nodeIds", check[key]
            if "itemKey" in check:
                yield "readiness", "attributes", "itemKey"
            if "attribute" in check:
                yield "readiness", "attributes", check["attribute"]
    actions = spec.get("actions")
    for i, action in enumerate(actions if isinstance(actions, list) else []):
        kind = action.get("type") if isinstance(action, dict) else action
        if _name(kind):
            yield f"actions[{i}]", "actions", kind
    behavior = behavior_evidence.request(spec.get("behaviorEvidence", {}))
    for name in behavior["channels"]:
        yield name, "probes", name
    if behavior["navigation"]:
        yield "navigation", "navigation", None


def preflight(specs, endpoints):
    """No device actions. Partial declarations cannot demonstrate actual observability."""
    issues, pending = [], []
    details = any("fieldCapabilities" in endpoints.get(s, {}) for s in _SIDES)
    for spec in specs:
        validate(spec)
    for side in _SIDES:
        endpoint = endpoints.get(side, {})
        caps = endpoint.get("fieldCapabilities", {})
        require(isinstance(caps, dict) and caps.keys() <= _LISTS | _SWITCHES,
                f"invalid {side} fieldCapabilities")
        for key, value in caps.items():
            require((isinstance(value, list) and all(map(_name, value))) if key in _LISTS
                    else type(value) is bool, f"invalid {side} fieldCapabilities.{key}")
        for spec in specs:
            if "fieldChecks" not in spec and not details:
                continue
            for field, family, member in dict.fromkeys(_requirements(spec, side)):
                support = endpoint.get(family) if family == "capabilities" else caps.get(family)
                item = dict(caseId=spec["id"], side=side, field=field, capability=family)
                if family in ("attributes", "capabilities"):
                    item["attribute"] = member
                if support is None:
                    pending.append(dict(item, reason="undeclared"))
                elif not (support if member is None else member in support):
                    issues.append(dict(item, reason="unsupported"))
                else:
                    pending.append(dict(item, reason="needs-observation"))
    return dict(status="GAPS" if issues else "READY", issues=issues, pending=pending)


def _subtree(nodes, root):
    path = root["path"]
    return [n for n in nodes if n is root or n["path"].startswith(path + "/")]


def _read(nodes, read, *, implicit=False, allow_absence=False):
    sel = read["selector"]
    if "within" in sel:
        roots = [n for n in nodes if n["id"] == sel["within"]]
        if implicit and not roots:
            require(not any(n["obscured"] for n in nodes), "opaque-surface")
            raise ValueError("missing-field")
        require(len(roots) == 1 and not roots[0]["private"], "unresolved-container")
        require(not roots[0]["obscured"], "opaque-surface")
        nodes = _subtree(nodes, roots[0])[1:]
    if "itemKey" in sel:
        rows = [n for n in nodes if "itemKey" in n["attrs"] and n["item"] == sel["itemKey"]]
        if allow_absence and not rows and read["kind"] in ("count", "exists"):
            require(not any(n["obscured"] for n in nodes), "opaque-surface")
            return 0 if read["kind"] == "count" else False
        if implicit and not rows:
            require(not any(n["obscured"] for n in nodes), "opaque-surface")
            raise ValueError("missing-field")
        require(len(rows) == 1 and not rows[0]["private"], "unresolved-row")
        nodes = [n for n in _subtree(nodes, rows[0]) if n["item"] == sel["itemKey"]]
    require(not any(n["obscured"] for n in nodes), "opaque-surface")
    matches = [n for n in nodes if n["id"] == sel["id"]]
    require(matches or "within" in sel or allow_absence, "missing-field")
    require(not any(n["private"] for n in matches), "private-field")
    kind = read["kind"]
    if kind == "count":
        return len(matches)
    if kind == "exists":
        require(len(matches) <= 1, "ambiguous-field")
        return bool(matches)
    if kind == "value":
        require(len(matches) == 1, "ambiguous-field" if matches else "missing-field")
    values = []
    key = read["attribute"]
    for node in matches:
        attrs = node["attrs"]
        require(key in attrs and _scalar(attrs[key]), "missing-or-invalid-attribute")
        values.append(False if key == "enabled" and node["forced_disabled"] else attrs[key])
    return values if kind == "list" else values[0]


def state_value(nodes, selector, kind, attribute=None):
    """Explicit state checks have an independently bound frame as their root."""
    require(any(n["id"] and not n["private"] and not n["obscured"] for n in nodes),
            "no observable state anchor")
    return _read(nodes, dict(selector=selector, kind=kind, attribute=attribute), allow_absence=True)


def receiver_value(nodes, receiver, attribute):
    return _read(nodes, dict(selector=receiver, kind="value", attribute=attribute))


def source_value(tree, rule, viewport):
    return _read(list(visible_nodes(tree, viewport)), dict(selector=rule["source"],
                 kind=rule.get("kind", "value"), attribute=rule.get("attribute", "text")))


def transition(spec, side, tree, viewport, baseline):
    """Bind implicit preconditions to observed logical fields, never to platform node IDs."""
    fields = {key: read for key, read in request(spec, side).items() if not read["beforeTree"]}
    if not fields:
        return []
    nodes = list(visible_nodes(tree, viewport))
    require(nodes and any(n["id"] for n in nodes), "missing visible identifiers")
    issues = []
    for key, read in fields.items():
        try:
            state = digest(["present", _read(nodes, read, implicit=True)])
        except ValueError as exc:
            # A control may be created by this step. An ambiguous/private surface is not absence.
            if str(exc) != "missing-field":
                issues.append(dict(field=key, phase="before", kind=str(exc), status="BLOCKED"))
                continue
            state = digest(["absent"])
        if side == "source":
            baseline[key] = state
        elif key not in baseline:
            issues.append(dict(field=key, phase="before", kind="missing-source-state", status="BLOCKED"))
        elif baseline[key] != state:
            issues.append(dict(field=key, phase="before", kind="initial-state-mismatch", status="BLOCKED"))
    return issues


def verify(spec, side, tree, before=None, reported=None, viewport=None):
    """Recompute frozen fields. Diagnostics contain no selector, raw or expected values."""
    validate(spec)
    fields = request(spec, side)
    issues = []
    if reported is not None and (not isinstance(reported, dict) or reported.keys() != fields.keys()):
        issues.append(dict(status="BLOCKED", kind="incomplete-field-report"))
        reported = None
    for key, frame in (("before", before), ("expected", tree)):
        phase = "before" if key == "before" else "after"
        active = [name for name in fields if key in spec["fieldChecks"][name]]
        if not active:
            continue
        try:
            nodes = list(visible_nodes(frame, viewport))
            require(nodes and any(n["id"] for n in nodes), "missing visible identifiers")
        except (ValueError, OverflowError, RecursionError):
            issues.append(dict(status="BLOCKED", kind="invalid-tree", phase=phase))
            continue
        for name in active:
            where = dict(field=name, phase=phase)
            try:
                value = _read(nodes, fields[name])
                if phase == "after" and reported is not None:
                    require(same(value, reported[name]), "field-report-conflict")
            except ValueError as exc:
                issues.append(dict(status="BLOCKED", kind=str(exc), **where))
                continue
            if not same(value, spec["fieldChecks"][name][key]):
                if phase == "before":
                    issues.append(dict(status="BLOCKED", kind="initial-state-mismatch", **where))
                else:
                    issues.append(dict(status="FAIL", kind="field-mismatch", **where))
    blocked = any(row["status"] == "BLOCKED" for row in issues)
    return dict(status="BLOCKED" if blocked else "FAIL" if issues else "PASS", issues=issues)
