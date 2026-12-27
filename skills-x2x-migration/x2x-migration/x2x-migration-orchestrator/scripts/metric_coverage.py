"""Expand source checkpoints before freezing the plan and audit live interactive nodes."""
from collections import Counter

import governance as gov
from dom_coverage import selector
from interaction_coverage import ACTIONS, ROLE_ACTIONS, visible_nodes


def _applies(case, dimension):
    if dimension == "Path":
        return bool(case.get("actions") or case.get("actionChecks"))
    channels = set(case.get("channels", [])) | set(case.get("expected", {}))
    if dimension == "UI":
        return case.get("ui") or "visualChecks" in case or bool(channels & {"screenshot", "after", "video"})
    return case.get("ui") or "layoutChecks" in case or "tree" in channels or "interactionCoverage" in case


def _points(case, dimension):
    if dimension == "Path":
        checks = case.get("actionChecks", [])
        gov.require(len(checks) == len(case.get("actions", [])), "uncovered source actions: " + case["id"])
        for check in checks:
            yield dict(step=check["id"])
    elif dimension == "UI":
        gov.require(isinstance(case.get("visualChecks"), dict), "missing source visual checks: " + case["id"])
        if "video" in case.get("channels", []) or "video" in case.get("expected", {}):
            gov.require(case["visualChecks"].get("frames"), "missing source video frames: " + case["id"])
        yield dict(frame="screenshot")
        if case.get("actions"):
            yield dict(frame="after")
        for frame in case["visualChecks"].get("frames", []):
            yield dict(frame=frame["id"])
    else:
        components = case.get("layoutChecks", {}).get("components")
        gov.require(components, "missing source components: " + case["id"])
        for component in components:
            point = dict(component=component["id"])
            if "step" in component:
                point["step"] = component["step"]
            yield point
        for component in case["layoutChecks"].get("transitions", []):
            yield dict(component=component["id"], phase="timeline")


def scopes(cfg):
    return {rule["id"]: sorted(rule.get("select", {}).get("caseIds", []))
            for rule in cfg.get("metricPolicy", {}).get("coverage", [])}


def retain_scopes(before, after):
    # An unfiltered rule also covers future cases added by an approved scope change.
    for key, ids in before.items():
        gov.require(key in after and (not after[key] or ids and set(ids) <= set(after[key])),
                    "narrowed coverage rule: " + key)


def expand(rules, cases, providers, metrics):
    gov.require(isinstance(rules, list), "invalid coverage rules")
    output, names = {}, set()
    for rule in rules:
        gov.require(isinstance(rule, dict) and rule.keys() <= {"id", "select", "metric", "threshold",
                    "minImprovement", "repair", "operator"} and "threshold" in rule, "invalid coverage rule")
        key = gov.text(rule.get("id"), "coverage id")
        name = gov.text(rule.get("metric"), "coverage metric")
        metric = next(iter(providers[name]["weights"])) if name in providers else name
        gov.require(metric in metrics and key not in names, "unknown or duplicate coverage rule")
        names.add(key)
        dimension = metrics[metric][0]
        select = rule.get("select", {})
        gov.require(isinstance(select, dict) and select.keys() <= {"dimension", "scope", "caseIds", "interactive"}
                    and select.get("dimension", dimension) == dimension and select.get("scope", "all") == "all"
                    and ("interactive" not in select or dimension == "DOM" and select["interactive"] is True),
                    "invalid coverage selector")
        ids = select.get("caseIds")
        if "caseIds" in select:
            gov.require(isinstance(ids, list) and ids and all(isinstance(k, str) for k in ids)
                        and len(set(ids)) == len(ids) and set(ids) <= {c["id"] for c in cases}, "unknown coverage case")
        matched = False
        for case in cases:
            if ids is not None and case["id"] not in ids:
                continue
            if ids is None and not _applies(case, dimension):
                continue
            if select.get("interactive") and case.get("actions"):
                gov.require(len(case.get("actionChecks", [])) == len(case["actions"]),
                            "missing source interaction checkpoints: " + case["id"])
            points = list(_points(case, dimension))
            gov.require(points or ids is None, "empty coverage case")
            for point in points:
                matched = True
                goal = {k: v for k, v in rule.items() if k != "select"}
                goal.update(point, id=key + "-" + gov.digest(point)[:16], dimension=dimension,
                            coverage=dict(rule=key, interactive=select.get("interactive", False)))
                output.setdefault(case["id"], []).append(goal)
        gov.require(matched, "empty source coverage: " + key)
    return output


class CoverageGap(ValueError):
    def __init__(self, gaps):
        self.gaps = gaps
        first = gaps[0]
        super().__init__(first["reason"] + ": " + first["caseId"] + "/" + str(first["step"] or first["phase"]))


def _states(spec, tree, row):
    steps = [c["id"] for c in spec.get("actionChecks", [])]
    gov.require(not spec.get("actions") or len(steps) == len(spec["actions"]),
                "missing source interaction checkpoints")
    if steps:
        frames = row.get("actionEvidence", {}).get("frames", [])
        gov.require(len(frames) == len(steps)+1, "incomplete source coverage checkpoints")
        yield "before", None, frames[0]["tree"]
        for step, frame in zip(steps, frames[1:]):
            yield "transition", step, frame["tree"]
    yield "after", None, tree


def reconcile(spec, tree, row, viewport):
    rules = sorted({g["coverage"]["rule"] for g in spec.get("acceptanceGoals", [])
                    if g.get("coverage", {}).get("interactive")})
    if not rules:
        return
    layout = spec["layoutChecks"]
    gaps = []
    last = next((c["id"] for c in reversed(spec.get("actionChecks", []))), None)
    for phase, step, current in _states(spec, tree, row):
        # Only the last checkpoint and its identical final tree share mappings.
        bindings = set() if phase == "before" else {step}
        same_end = (last and step in (None, last) and phase != "before"
                    and gov.same(tree, row["actionEvidence"]["frames"][-1]["tree"]))
        if same_end:
            bindings.update((None, last))
        components = [c for c in layout["components"] if c.get("step") in bindings]
        if phase != "after" or same_end:
            components.extend(layout.get("transitions", []))
        mapped = {selector(node) for c in components for node in c["source"]}
        opaque = []
        nodes = list(visible_nodes(current, viewport, public_only=True, opaque_paths=opaque))
        locators = [gov.digest([node["id"], node["item"]]) for node in nodes]
        counts = Counter(locators)
        state = dict(caseId=spec["id"], phase=phase, step=step, rules=rules)
        for node, locator in zip(nodes, locators):
            if node["role"] in ROLE_ACTIONS or any(node["flags"][k] for k in ACTIONS):
                if not node["id"] or counts[locator] != 1 or locator not in mapped:
                    gaps.append(dict(state, reason="uncovered source interaction", treePath=node["path"],
                                     action="REVIEW_MAPPING"))
        for path in opaque:
            gaps.append(dict(state, reason="opaque source coverage", treePath=path, action="COLLECT_SOURCE"))
    if gaps:
        raise CoverageGap(gaps)
