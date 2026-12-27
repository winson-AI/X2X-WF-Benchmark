"""Project public source components into review obligations without retaining their content."""
from collections import Counter

import governance as gov
from interaction_coverage import ACTIONS, visible_nodes


def selector(row):
    return gov.digest([row.get("id"), row.get("itemKey")])


def bindings(case, project):
    """Only use existing source facts and reviewed target decisions as code anchors."""
    cid = case["id"]
    rule = case.get("layoutChecks", {})
    result = []
    for kind in ("components", "transitions"):
        for item in rule.get(kind, []):
            fact = project.get("factChecks", {}).get(cid, {}).get(item.get("factRef"))
            anchor = fact or case.get("anchor") or {}
            decision = project.get("target", {}).get("decisions", {}).get(cid, {})
            result.append(dict(item, kind=kind,
                               sourceAnchor={k: anchor[k] for k in ("file", "line", "symbol") if k in anchor},
                               targetDecision={k: decision[k] for k in ("strategy", "file", "symbol") if k in decision},
                               targetSites=project.get("targetBindings", {}).get(item.get("factRef"), [])))
    return result


def _applicable(rule, phase, step):
    for component in rule.get("components", []):
        if (component["step"] == step if "step" in component else phase == "after"):
            yield component
    yield from rule.get("transitions", [])


def inventory(spec, frames, viewport):
    rule = spec.get("layoutChecks", {})
    steps = [r["id"] for r in spec.get("actionChecks", [])]
    fields = ("text", "value", "label", "contentDescription")
    rows, previous = [], None
    for index, (phase, tree) in enumerate(frames):
        if tree is None:
            continue
        step = steps[index - 1] if steps and index and index <= len(steps) else None
        mapped = {selector(node): c["id"] for c in _applicable(rule, phase, step) for node in c["source"]}
        opaque = []
        try:
            nodes = list(visible_nodes(tree, viewport, public_only=True, opaque_paths=opaque))
        except (ValueError, TypeError, RecursionError):
            previous = None
            rows.append(dict(frame=phase, step=step, reason="invalid-dom", locator=None))
            continue
        for path in opaque:
            rows.append(dict(frame=phase, step=step, reason="opaque-dom", locator=None, treePath=path))
        current = {}
        keys = [gov.digest([node["id"], node["item"]]) for node in nodes]
        counts = Counter(keys)
        for node, key in zip(nodes, keys):
            attrs = node["attrs"]
            display = node["role"] in {"text", "heading", "label", "status", "alert"} or any(
                attrs.get(k) is not None and str(attrs[k]).strip() for k in fields)
            action = any(node["flags"][k] for k in ACTIONS)
            if not (display or action or attrs.get("business") is True or key in mapped):
                continue
            entry = dict(frame=phase, step=step, locator=key, role=node["role"],
                         state=spec.get("stateId", spec["id"]),
                         treePath=node["path"], component=mapped.get(key))
            if node["id"] and counts[key] == 1:
                # Compare locally. Never publish labels, field values or hashes of field values.
                state = {"content": [attrs.get(k) for k in fields], "state": node["flags"],
                         "geometry": node["box"]}
                current[key] = state
                if previous is not None:
                    entry["changes"] = (["appeared"] if key not in previous else
                                        [k for k, v in state.items() if not gov.same(v, previous[key][k])])
            if (display and not action) or attrs.get("business") is True:
                if not node["id"] or counts[key] > 1:
                    entry["reason"] = "ambiguous-dom"
                elif key not in mapped:
                    entry["reason"] = "unmapped-dom"
            rows.append(entry)
        for key in sorted((previous or {}).keys() - set(keys)):
            rows.append(dict(frame=phase, step=step, locator=key, changes=["disappeared"],
                             component=mapped.get(key)))
        previous = current
    return rows


def review(spec, entries):
    for entry in entries:
        if "reason" in entry:
            item = dict(entry, pathId=spec["id"], state=spec.get("stateId", spec["id"]),
                        factRefs=spec.get("factRefs", []))
            identity = [item["pathId"], item["state"], entry["frame"], entry["step"], entry["reason"], entry["locator"]]
            if entry["reason"] in ("ambiguous-dom", "opaque-dom"):
                identity.append(entry["treePath"])
            yield dict(item, id=gov.digest(identity), observations=[dict(side="source", frame=entry["frame"])])


def addressed(candidate, spec):
    """A supplement must select the missing source component on the affected frame."""
    if (candidate["reason"] != "unmapped-dom" or candidate.get("caseId", candidate.get("pathId")) != spec["id"]
            or candidate.get("state") != spec.get("stateId", candidate.get("pathId"))):
        return False
    rule = spec.get("layoutChecks", {})
    eligible = _applicable(rule, candidate["frame"], candidate.get("step"))
    return any(selector(node) == candidate["locator"] and node["role"].lower() == candidate["role"]
               for component in eligible for node in component["source"])


REPAIRS = {"unmapped-dom": "REVIEW_TEST", "ambiguous-dom": "COLLECT_SOURCE",
           "invalid-dom": "COLLECT_SOURCE", "opaque-dom": "COLLECT_SOURCE"}


def obligations(spec, entries):
    """Create source obligations before implementation, without exposing display values."""
    for item in review(spec, entries):
        yield dict(item, remediation=REPAIRS[item["reason"]], dimensions=["UI", "DOM", "Path"])


def _witness(candidate, entries):
    for entry in entries:
        if (entry.get("reason") or not entry.get("component") or not entry.get("treePath")
                or any(candidate.get(k) != entry.get(k) for k in ("frame", "step", "state"))):
            continue
        if candidate["reason"] == "unmapped-dom":
            if entry["locator"] != candidate["locator"]:
                continue
        elif candidate.get("treePath") and entry["treePath"] != candidate["treePath"]:
            continue
        if candidate.get("role") and entry["role"] != candidate["role"]:
            continue
        return True
    return False


def reconcile(report, inventory, baselines=None):
    """A missing candidate alone is not proof of a repair."""
    scope = report["scope"]
    pending = scope["reviewCandidates"]
    paths = {p["id"]: p for p in report["paths"]}
    prior = report.get("previousIteration", {}).get("reviewCandidates", [])
    frozen = [item for receipt in (baselines or {}).values() for item in receipt.get("domObligations", [])]
    known = {row["id"] for row in pending if row["reason"] in REPAIRS}
    for item in [*prior, *frozen]:
        if item["reason"] not in REPAIRS or item["id"] in known:
            continue
        pid = item["pathId"]
        path = paths.get(pid, {})
        dimensions = path.get("dimensions", {})
        verified = (report["evidenceStatus"] == "CURRENT" and path.get("status") == "PASS"
                    and dimensions.get("DOM", {}).get("status") == "PASS"
                    and all(d["status"] in ("PASS", "N/A") for d in dimensions.values())
                    and _witness(item, inventory.get(pid, [])))
        if not verified:
            pending.append(dict(item, **{k: path.get(k, item.get(k)) for k in ("caseId", "requirementId", "sliceId")}))
            known.add(item["id"])
    for item in pending:
        if item["reason"] in REPAIRS:
            item.update(remediation=REPAIRS[item["reason"]], dimensions=["UI", "DOM", "Path"])
