"""Verify an ordered sequence of actual operations against frozen state checks."""
from collections import Counter
from copy import deepcopy
import re

import behavior_evidence
import event_path
import case_quality
import field_checks
import governance as gov
from governance import require, same
from interaction_coverage import ACTION_FLAGS, visible_nodes

_SIDES = ("source", "target")


def _name(value):
    return isinstance(value, str) and bool(value) and value.strip() == value


def _kind(action):
    return action.get("type") if isinstance(action, dict) else action


def _flags(action):
    return ACTION_FLAGS.get(_kind(action), ("enabled",))


def validate(spec):
    rule = spec.get("behaviorEvidence")
    sequence = isinstance(rule, dict) and "windows" in rule
    if "actionChecks" not in spec:
        require(not sequence, "behavior windows require action checks")
        return
    checks, actions = spec["actionChecks"], spec.get("actions")
    require(isinstance(actions, list) and actions and isinstance(checks, list)
            and len(actions) == len(checks), "one action check per operation required")
    options = spec.get("interactionCoverage", {})
    require(isinstance(options, dict) and isinstance(options.get("idMap", {}), dict),
            "invalid interaction mapping")
    mapping = options.get("idMap", {})
    ids = set()
    for step, action in zip(checks, actions):
        require(isinstance(step, dict) and step.keys() <= {"id", "source", "target", "after", "trigger", "event", "effectLinks"}
                and _name(step.get("id")) and step["id"] not in ids
                and type(step.get("trigger", False)) is bool and _name(_kind(action)),
                "invalid action check or duplicate step ID")
        ids.add(step["id"])
        for side in _SIDES:
            sel = step.get(side)
            require(isinstance(sel, dict) and sel.keys() <= {"id", "itemKey", "required", "forbidden"}
                    and _name(sel.get("id")) and ("itemKey" not in sel or _name(sel["itemKey"])),
                    "invalid action receiver")
            for key in ("required", "forbidden"):
                group = sel.get(key, [])
                require(isinstance(group, list) and all(map(_name, group)) and len(group) == len(set(group)),
                        "invalid action guard")
            require(not set(sel.get("forbidden", [])).intersection([sel["id"], *sel.get("required", [])]),
                    "contradictory action guard")
        item = step["source"].get("itemKey")
        require(step["target"].get("itemKey") == item
                and (not isinstance(action, dict) or action.get("itemKey", item) == item),
                "inconsistent action item")
        source = step["source"]["id"]
        if source in mapping:
            require(step["target"]["id"] == mapping[source], "inconsistent mapped receiver")
        if isinstance(action, dict) and "target" in action:
            require(action["target"] == source, "inconsistent source receiver")
        if isinstance(action, dict) and "factRef" in action:
            require(action.get("target") == source and action.get("itemKey") == item
                    and step["target"]["id"] == mapping.get(source, source),
                    "action check differs from frozen receiver")
        field_checks.validate(dict(fieldChecks=step.get("after")))
    triggers = [s["id"] for s in checks if s.get("trigger")]
    if sequence:
        behavior_evidence.validate(rule)
        require(triggers == [w["stepId"] for w in rule["windows"]],
                "bind every behavior window to its declared action in order")
    else:
        require(len(triggers) == int("behaviorEvidence" in spec),
                "bind exactly one action to the declared behavior window")
    event_path.validate(spec)


def dispatch_requirements(step, side):
    """Normalize equivalent guard sets without changing the ordered sequence of operations."""
    sel = step[side]
    return dict(receiver={key: sel[key] for key in ("id", "itemKey") if key in sel},
                trigger=step.get("trigger", False), required=sorted(sel.get("required", [])),
                forbidden=sorted(sel.get("forbidden", [])))


def request(spec, side):
    """Disclose the action and selectors, never expected business values."""
    if side is None:
        return {s: request(spec, s) for s in _SIDES}
    require(side in _SIDES, "invalid action side")
    result = []
    for step, action in zip(spec["actionChecks"], spec["actions"]):
        guard = dispatch_requirements(step, side)
        command = dict(action=action, receiver=guard.pop("receiver"))
        if "event" in step:
            guard["event"] = {k: v for k, v in step["event"].items() if k == "intervalMs"}
        effects = [dict(selector=rule[side], attribute=rule["attribute"])
                   for rule in spec.get("localEffects", [])
                   if rule["kind"] == "node" and rule["step"] == step["id"]]
        if effects:
            guard["observeEffects"] = effects
        if "effectLinks" in step:
            guard["receiverAttributes"] = sorted({link[side] for link in step["effectLinks"]})
        result.append(dict(id=step["id"], command=command, **guard,
                           fields=field_checks.request(dict(fieldChecks=step["after"]), side)))
    # A host may retain or amend a command while dispatching. Keep the oracle independent.
    return deepcopy(result)


def _receiver_support(step, action, side, caps, effects=()):
    sel = step[side]
    ids = {sel["id"], *sel.get("required", []), *sel.get("forbidden", [])}
    attributes = set(caps.get("attributes", []))
    for rule in effects:
        if rule["kind"] != "node" or rule["step"] != step["id"]:
            continue
        selector = rule[side]
        ids.add(selector["id"])
        if "within" in selector:
            ids.add(selector["within"])
        if "itemKey" in selector:
            yield "attributes", "itemKey" in attributes
        if rule["attribute"] != "$exists":
            yield "attributes", rule["attribute"] in attributes
    if "long-clickable" in attributes:
        attributes.add("longClickable")
    if "effectLinks" in step:
        yield "attributes", all(link[side] in attributes for link in step["effectLinks"])
    yield "nodeIds", ids <= set(caps.get("nodeIds", []))
    yield "attributes", (bool(attributes.intersection(_flags(action)))
                         and ("itemKey" not in sel or "itemKey" in attributes))
    # Even a step with no explicit before value needs a live tree for the guard.
    yield "beforeTree", caps.get("beforeTree")


def preflight(specs, endpoints):
    """Check published field support. Step-local states do not add a final tree channel."""
    result = dict(issues=[], pending=[])
    for spec in specs:
        if "actionChecks" not in spec:
            continue
        for step, action in zip(spec["actionChecks"], spec["actions"]):
            item = dict(id=spec["id"], fieldChecks=step["after"])
            checks = field_checks.preflight([item], endpoints)
            for key in result:
                result[key].extend(dict(r, step=step["id"]) for r in checks[key]
                                   if r["capability"] not in ("capabilities", "beforeTree"))
            for side in _SIDES:
                caps = endpoints.get(side, {}).get("fieldCapabilities", {})
                for family, supported in _receiver_support(step, action, side, caps, spec.get("localEffects", [])):
                    reason = ("undeclared" if family not in caps else
                              "needs-observation" if supported else "unsupported")
                    bucket = "issues" if reason == "unsupported" else "pending"
                    result[bucket].append(dict(caseId=spec["id"], side=side, step=step["id"],
                                               field="receiver", capability=family, reason=reason))
    return result


def guard(step, tree, viewport=None):
    """Call with the latest normalized state before each operation. Never dispatch on error."""
    nodes = list(visible_nodes(tree, viewport))
    require(nodes and not any(n["obscured"] for n in nodes), "unobservable-action-state")
    protected = set(step["required"] + step["forbidden"])
    require(not any(n["private"] and n["id"] in protected for n in nodes), "private-action-guard")
    ids = Counter(n["id"] for n in nodes)
    require(all(ids[k] == 1 for k in step["required"])
            and all(not ids[k] for k in step["forbidden"]), "action-state-mismatch")
    receiver = step["command"]["receiver"]
    item = receiver.get("itemKey")
    hits = [n for n in nodes if n["id"] == receiver["id"] and (item is None or n["item"] == item)]
    if item is not None:
        require(sum(n["item"] == item and "itemKey" in n["attrs"] for n in nodes) == 1,
                "unresolved-action-row")
    require(len(hits) == 1 and hits[0]["item"] == item and not hits[0]["private"] and not hits[0]["disabled"],
            "unavailable-action-receiver")
    require(any(hits[0]["flags"][k] for k in _flags(step["command"]["action"])),
            "unconfirmed-action-capability")
    return True


def _bound(row, binding):
    case_quality.completed(row)
    require(row.get("triggered", True) is True, "untriggered-action")
    require(all(row.get(k) == binding[k] for k in ("runId", "verificationId"))
            and all(row[k] == v for k, v in binding.items() if k in row), "stale-action-evidence")


def _checkpoint(plan, step, before, after, windows, behavior, timeline):
    """Enforce a common clock when present. A sequence always requires complete timing."""
    window = None
    if plan["trigger"]:
        window = next(windows, None) if windows is not None else behavior
        require(window and window["triggerId"] == step["triggerId"], "wrong action trigger")
    timed = windows is not None or "event" in plan or "triggerAt" in step
    if not window and not timed:
        return
    trigger = step["triggerAt"] if timed else window["triggerAt"]
    require(behavior_evidence.timestamp(trigger), "invalid action time")
    if window:
        require(behavior_evidence.timestamp(window["triggerAt"]) and window["triggerAt"] == trigger,
                "wrong action time")
    start, end = before.get("at"), after.get("at")
    if windows is not None or "event" in plan or "at" in before:
        require(behavior_evidence.timestamp(start) and start <= trigger, "action before frame")
    if windows is not None or "event" in plan or "at" in after:
        require(behavior_evidence.timestamp(end) and trigger < end, "action after frame")
    if window:
        if windows is not None:
            require(window["stepId"] == plan["id"], "wrong action window")
        if timeline:
            require(behavior_evidence.within_interval(window, start, end), "recorder outside adjacent frames")
    return window


def _verify(spec, side, row, binding, before, after, viewport, used, transitions):
    case_quality.completed(row)
    require(row.get("triggered", True) is True and
            ("actions" not in row or same(row["actions"], spec["actions"])), "conflicting action receipt")
    record = row["actionEvidence"]
    _bound(record, binding)
    require(all(record.get(k) == v and row.get(k, v) == v for k, v in binding.items()),
            "missing or conflicting action binding")
    steps, frames = record["steps"], record["frames"]
    requests = request(spec, side)
    require(isinstance(steps, list) and isinstance(frames, list) and len(steps) == len(requests)
            and len(frames) == len(steps) + 1, "incomplete-action-sequence")
    require((before is None or same(frames[0]["tree"], before))
            and (after is None or same(frames[-1]["tree"], after)), "action-endpoint-mismatch")
    if event_path.tracked(spec):
        for part in (row, record, *frames, *steps):
            event_path.require_complete(part)
    refs = []
    for frame in frames:
        _bound(frame, binding)
        fid = gov.text(frame["id"], "frame ID")
        require(_name(fid), "invalid-action-frame-id")
        marker = gov.digest(["actionFrame", fid])
        require(marker not in used, "reused-action-frame")
        used.add(marker)
        refs.append(dict(id=fid, sha256=gov.digest(frame["tree"])))
    windows = None
    behavior = row.get("behaviorEvidence")
    if "behaviorEvidence" in spec:
        _bound(behavior, binding)
    if "windows" in spec.get("behaviorEvidence", {}):
        observed = behavior["windows"]
        require(isinstance(observed, list) and len(observed) == len(spec["behaviorEvidence"]["windows"]),
                "incomplete action windows")
        windows = iter(observed)
    timeline = windows is not None or any("at" in f for f in frames) or any("triggerAt" in s for s in steps)
    issues, triggers = [], set()
    for i, (step, plan) in enumerate(zip(steps, requests)):
        _bound(step, binding)
        require(step["id"] == plan["id"] and step["executed"] is True
                and same(step["command"], plan["command"]), "wrong-action-command")
        require(same(step["before"], refs[i]) and same(step["after"], refs[i+1]),
                "nonadjacent-action-frames")
        trigger = gov.text(step["triggerId"], "action trigger")
        require(_name(trigger) and trigger not in triggers, "invalid-action-trigger")
        triggers.add(trigger)
        try:
            window = _checkpoint(plan, step, frames[i], frames[i+1], windows, behavior, timeline)
        except (KeyError, TypeError, AttributeError, ValueError):
            return [*issues, dict(status="BLOCKED", step=plan["id"], kind="invalid-action-window")]
        try:
            guard(plan, frames[i]["tree"], viewport)
        except ValueError as exc:
            reason = str(exc)
            if i == 0 and reason == "action-state-mismatch":
                reason = "initial-state-mismatch"
            issues.append(dict(status="BLOCKED", step=plan["id"], kind=reason, phase="before"))
            break
        try:
            for reason in event_path.check(spec["actionChecks"][i], side, record, i, window, viewport, transitions):
                issues.append(dict(status="FAIL", step=plan["id"], kind=reason))
        except (ValueError, KeyError, IndexError, TypeError):
            issues.append(dict(status="BLOCKED", step=plan["id"], kind="invalid-event-evidence"))
        check = dict(fieldChecks=spec["actionChecks"][i]["after"])
        measured = field_checks.verify(check, side, frames[i+1]["tree"], frames[i]["tree"],
                                       viewport=viewport)
        if transitions is not None:
            measured["issues"].extend(field_checks.transition(
                check, side, frames[i]["tree"], viewport, transitions.setdefault(plan["id"], {})))
        for issue in measured["issues"]:
            # Only the first frame is supplied by setup. Later frames are observed results.
            if i and issue["kind"] == "initial-state-mismatch":
                issue = dict(issue, status="FAIL", kind="intermediate-state-mismatch")
            issues.append(dict(issue, step=plan["id"]))
    return issues


def verify(spec, side, row, ctx, run_id, *, before=None, after=None, viewport=None, used=None, transitions=None):
    """Recompute every intermediate assertion. Do not accept a host-supplied verdict."""
    validate(spec)
    try:
        binding = dict(ctx, runId=gov.text(run_id, "runId"))
        require(side == ctx["side"] and ctx["caseId"] == spec["id"] and _name(ctx["verificationId"])
                and _name(run_id)
                and re.fullmatch("[0-9a-f]{64}", ctx["buildSha256"])
                and ctx["inputSha256"] == gov.digest(spec["input"]), "wrong action context")
        issues = _verify(spec, side, row, binding, before, after,
                         viewport or spec.get("interactionCoverage", {}).get("viewport"),
                         used if used is not None else set(), transitions)
    except (KeyError, TypeError, AttributeError, ValueError, RecursionError, OverflowError):
        issues = [dict(status="BLOCKED", kind="invalid-action-evidence")]
    blocked = any(i["status"] == "BLOCKED" for i in issues)
    return dict(status="BLOCKED" if blocked else "FAIL" if issues else "PASS", issues=issues)
