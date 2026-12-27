"""Ordered business identities and values from visible, public normalized DOM rows."""
import governance as gov
from interaction_coverage import visible_nodes


def validate(spec):
    rules = spec["layoutChecks"]["collections"]
    gov.require(isinstance(rules, list) and rules, "empty DOM collections")
    ids = set()
    for rule in rules:
        gov.require(isinstance(rule, dict) and rule.keys() <= {"id", "source", "target", "fields", "timeline", "factRef", "containers"},
                    "invalid DOM collection")
        key = gov.text(rule.get("id"), "collection id")
        fields = rule.get("fields")
        gov.require(key not in ids and isinstance(fields, list) and fields and
                    all(isinstance(f, str) and f.strip() for f in fields) and len(set(fields)) == len(fields),
                    "invalid collection fields")
        ids.add(key)
        if "containers" in rule:
            gov.require(isinstance(rule["containers"], dict) and rule["containers"].keys() == {"source", "target"},
                        "invalid collection containers")
        for side in ("source", "target"):
            role = gov.text(rule.get(side), "collection role")
            gov.require(role.strip() == role, "invalid collection role")
            if "containers" in rule:
                gov.text(rule["containers"][side], "collection container")
        gov.require(type(rule.get("timeline", False)) is bool and
                    (not rule.get("timeline") or spec.get("actionChecks")), "collection requires checkpoints")


def _members(nodes, rule, side):
    container = rule.get("containers", {}).get(side)
    if container:
        paths = [node["path"] for node in nodes if node["id"] == container]
        gov.require(len(paths) <= 1, "ambiguous collection container")
        if not paths:
            return
        prefix = paths[0] + "/"
    for node in nodes:
        if node["role"] == rule[side].lower() and (not container or node["path"].startswith(prefix)):
            yield node


def observe(spec, side, tree, row, viewport):
    result, indexes = {}, {}
    for rule in spec["layoutChecks"]["collections"]:
        states = {"final": tree}
        if rule.get("timeline"):
            frames = row["actionEvidence"]["frames"]
            names = ["before"] + ["step:" + a["id"] for a in spec["actionChecks"]]
            gov.require(len(frames) == len(names) and gov.same(tree, frames[-1]["tree"]),
                        "incomplete collection timeline")
            states = dict(zip(names, [f["tree"] for f in frames]))
        series = result[rule["id"]] = {}
        for state, root in states.items():
            entries = series[state] = []
            seen = set()
            if state not in indexes:
                indexes[state] = list(visible_nodes(root, viewport, public_only=True))
            for node in _members(indexes[state], rule, side):
                key = gov.text(node["item"], "business itemKey")
                values = [node["attrs"].get(f) for f in rule["fields"]]
                gov.require(key not in seen and all(type(v) in (str, bool, int, float) and
                            (not isinstance(v, str) or v.strip()) for v in values),
                            "ambiguous or incomplete business row")
                seen.add(key)
                entries.append([key, gov.digest(values)])
        gov.require(side != "source" or any(series.values()), "unobserved source collection")
    return result


def differences(source, target):
    for name, states in source.items():
        for state, rows in states.items():
            actual = target[name][state]
            if gov.same(rows, actual):
                continue
            expected, received = dict(rows), dict(actual)
            issue = dict(kind="business-collection", id=name, phase=state,
                         missingKeys=sorted(expected.keys()-received.keys()),
                         extraKeys=sorted(received.keys()-expected.keys()),
                         changedKeys=sorted(k for k in expected.keys() & received.keys() if expected[k] != received[k]),
                         reordered=[k for k in expected if k in received] != [k for k in received if k in expected])
            if state.startswith("step:"):
                issue["step"] = state[5:]
            yield issue
