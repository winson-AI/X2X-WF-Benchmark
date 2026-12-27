"""Compile observed source events and check DOM-to-effect identity on each replay."""
import behavior_evidence
import field_checks
import governance as gov
from interaction_coverage import visible_nodes


def require_complete(record):
    """Absence of optional metadata is allowed, an explicit capture gap is not."""
    gov.require(record.get("stable", True) is True and record.get("complete", True) is True
                and record.get("coverage", "complete") == "complete"
                and not record.get("limitations") and not record.get("unavailable")
                and str(record.get("status", "")).strip().lower() not in ("partial", "truncated"),
                "incomplete event capture")


def _value(payload, path):
    for key in path:
        gov.require((isinstance(key, str) and key and isinstance(payload, dict) and key in payload)
                    or (type(key) is int and isinstance(payload, list) and 0 <= key < len(payload)),
                    "unresolved event payload")
        payload = payload[key]
    gov.require(type(payload) is int or isinstance(payload, str) and payload.strip(), "invalid event identity")
    return payload


def tracked(spec):
    return any("event" in step or "effectLinks" in step for step in spec.get("actionChecks", []))


def validate(spec):
    checks = spec.get("actionChecks", [])
    if not tracked(spec):
        return
    timed = any("event" in step for step in checks)
    rule = spec.get("behaviorEvidence", {})
    gov.require(isinstance(rule, dict), "invalid event behavior")
    windows = {w["stepId"]: w for w in rule.get("windows", [])}
    for i, step in enumerate(checks):
        if timed:
            event = step.get("event")
            gov.require(isinstance(event, dict) and (not event or i and event.keys() == {"intervalMs", "toleranceMs"}
                        and all(behavior_evidence.timestamp(v) for v in event.values()) and event["intervalMs"] > 0),
                        "invalid event timing")
        if "effectLinks" not in step:
            continue
        links = step["effectLinks"]
        effects = windows.get(step["id"], {}).get("effects", [])
        gov.require(isinstance(links, list) and links and len({gov.digest(r) for r in links}) == len(links),
                    "invalid event links")
        for link in links:
            gov.require(isinstance(link, dict) and link.keys() == {"source", "target", "effect", "payload"}
                        and all(isinstance(link[s], str) and link[s].strip() for s in ("source", "target"))
                        and type(link["effect"]) is int and 0 <= link["effect"] < len(effects)
                        and isinstance(link["payload"], list) and 0 < len(link["payload"]) <= 32,
                        "invalid event link")
            _value(effects[link["effect"]]["payload"], link["payload"])


def check(step, side, record, index, window, viewport, transitions):
    """Run after dispatch, receiver and trigger binding. Never publish raw business values."""
    before = record["frames"][index]
    observed = record["steps"][index]
    if timing := step.get("event"):
        delta = observed["triggerAt"] - record["steps"][index-1]["triggerAt"]
        references = [timing["intervalMs"]]
        if transitions is not None:
            key = ("event", step["id"])
            if side == "source":
                transitions[key] = delta
            else:
                gov.require(key in transitions, "missing source event interval")
                references.append(transitions[key])
        if any(abs(delta - value) > timing["toleranceMs"] for value in references):
            yield "event-interval-mismatch"
    if "effectLinks" in step:
        events = window["events"]
        gov.require(isinstance(events, list), "invalid event collection")
        nodes = list(visible_nodes(before["tree"], viewport))
        for link in step["effectLinks"]:
            value = field_checks.receiver_value(nodes, observed["command"]["receiver"], link[side])
            if link["effect"] >= len(events):
                yield "missing-linked-effect"
                continue
            effect = events[link["effect"]]
            gov.require(effect["runId"] == record["runId"] and effect["triggerId"] == observed["triggerId"],
                        "unrelated business event")
            payload = effect["payload"]
            gov.require(isinstance(payload, dict) and payload, "missing effect payload")
            try:
                identity = _value(payload, link["payload"])
            except ValueError:
                # A measured wrong payload is a business difference, not a lost recording.
                yield "invalid-effect-identity"
                continue
            if not gov.same(value, identity):
                yield "receiver-effect-mismatch"


def _normalize(row):
    """Accept normalized recorder events without requiring a prewritten action plan."""
    if "domEvents" not in row:
        return row
    gov.require("actionEvidence" not in row, "ambiguous event recorder")
    record = row["domEvents"]
    gov.require("steps" not in record and isinstance(record["events"], list), "invalid DOM events")
    steps = []
    for item in record["events"]:
        gov.require(isinstance(item, dict) and item.keys() <= {
            "runId", "verificationId", "side", "buildSha256", "caseId", "inputSha256", "id", "type",
            "receiver", "parameters", "triggerId", "at", "before", "after", "executed", "triggered",
            "status", "ok", "skipped", "skip", "blocked", "stable", "complete", "coverage", "unavailable",
            "limitations"}, "ambiguous event command")
        params = item.get("parameters", {})
        gov.require(isinstance(params, dict) and not params.keys() & {"type", "target", "itemKey"},
                    "conflicting event parameters")
        receiver = item["receiver"]
        action = dict(params, type=item["type"], target=receiver["id"])
        if "itemKey" in receiver:
            action["itemKey"] = receiver["itemKey"]
        steps.append(dict(item, triggerAt=item["at"], command=dict(action=action, receiver=receiver)))
    return dict(row, actionEvidence=dict(record, steps=steps))


def draft(data, *, plan=None, coverage=None):
    """Derive actions from a source recorder, using explicit selectors for public assertions."""
    import evidence

    row = _normalize(data["observation"])
    gov.text(data["id"], "source case ID")
    record = row["actionEvidence"]
    for observed in (row, record):
        if "stateId" in observed:
            gov.require(observed["stateId"] == data.get("stateId"), "conflicting source state")
    spec = dict(id=data["id"], input=data["input"], actions=[], actionChecks=[])
    if "behaviorEvidence" in data:
        behavior_evidence.validate(data["behaviorEvidence"])
        gov.require("windows" in data["behaviorEvidence"], "event draft requires step windows")
    for key in ("behaviorEvidence", "interactionCoverage", "stateId"):
        if key in data:
            spec[key] = data[key]
    viewport = spec.get("interactionCoverage", {}).get("viewport")
    for observed in (row, record):
        if "viewport" in observed:
            from fidelity_checks import validate_viewport
            viewport = validate_viewport(spec, observed["viewport"])
            spec["interactionCoverage"] = dict(spec.get("interactionCoverage", {}), viewport=viewport)
    mapping = spec.get("interactionCoverage", {}).get("idMap", {})
    checkpoints = data["checkpoints"]
    steps = record["steps"]
    gov.require(isinstance(steps, list) and steps and isinstance(record["frames"], list)
                and isinstance(checkpoints, dict)
                and set(checkpoints) == {s["id"] for s in steps} and len(record["frames"]) == len(steps)+1,
                "incomplete source event path")
    tolerance = data.get("toleranceMs")
    gov.require("toleranceMs" not in data or behavior_evidence.timestamp(tolerance), "invalid event tolerance")
    for i, step in enumerate(steps):
        name = step["id"]
        command = step["command"]
        receiver = command["receiver"]
        action = command["action"]
        gov.require(isinstance(action, dict) and action.get("target") == receiver["id"], "unbound event target")
        target = dict(receiver, id=mapping.get(receiver["id"], receiver["id"]))
        checkpoint = checkpoints[name]
        gov.require(isinstance(checkpoint, dict) and checkpoint.keys() <= {"after", "effectLinks"},
                    "invalid event checkpoint")
        after = {}
        for key, read in checkpoint["after"].items():
            gov.require("expected" not in read, "derive checkpoint values from source")
            after[key] = dict(read, expected=field_checks.source_value(record["frames"][i+1]["tree"], read, viewport))
        event = {}
        if i and tolerance is not None:
            now, prior = step["triggerAt"], steps[i-1]["triggerAt"]
            gov.require(all(map(behavior_evidence.timestamp, (now, prior))), "invalid source event time")
            event.update(intervalMs=now-prior, toleranceMs=tolerance)
        check = dict(id=name, source=receiver, target=target, after=after, event=event)
        if "effectLinks" in checkpoint:
            check["effectLinks"] = checkpoint["effectLinks"]
        if any(w["stepId"] == name for w in spec.get("behaviorEvidence", {}).get("windows", [])):
            check["trigger"] = True
        spec["actions"].append(action)
        spec["actionChecks"].append(check)
    evidence.validate(spec, single=True)
    ctx = evidence.context(spec, "source", record["verificationId"], record["buildSha256"])
    run = evidence.bind_run(spec, row, set(), inline=True)
    gov.require(gov.same(row.get("consumedInput", spec["input"]), spec["input"]), "wrong captured input")
    before, tree = evidence.inline_trees(row, row.get("observations", {}), evidence.request(spec, "source"), False)
    results = dict(evidence.measurements(spec, "source", row, ctx, run, set(), before=before, tree=tree,
                                         media=None, viewport=viewport))
    gov.require(all(r["status"] == "PASS" for r in results.values()), "invalid source event evidence")
    result = dict(status="DRAFT", sourceSha256=gov.digest(data["observation"]), case=spec)
    if plan is not None:
        import behavior_reconciliation
        result["reconciliation"] = behavior_reconciliation.reconcile(result, record, plan, coverage or {})
    return result
