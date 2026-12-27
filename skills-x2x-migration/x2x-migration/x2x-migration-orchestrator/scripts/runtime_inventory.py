"""Trace visible capabilities back to frozen facts without extending the acceptance set."""
from collections import Counter, defaultdict

from governance import digest, same
from interaction_coverage import ACTIONS, ACTION_FLAGS, observed_controls


def fact_index(coverage):
    """Index once for all paths and retries, before applying case-specific aliases."""
    receivers = defaultdict(set)
    for fact in coverage.get("facts", []):
        if fact["kind"] == "interaction":
            for flag in ACTION_FLAGS.get(fact["action"], ()):
                receivers[fact["receiver"], flag].add(fact["id"])
    return receivers, {d["factRef"] for d in coverage.get("decisions", [])}


def frames(spec, row, actions, before, after, trigger):
    """Only use step trees from a measured sequence. A trace must identify its declared step."""
    if "actionChecks" in spec and actions and actions["status"] in ("PASS", "FAIL"):
        sequence = row["actionEvidence"]["frames"]
        for i, frame in enumerate(sequence):
            phase = "before" if not i else "after" if i == len(sequence) - 1 else f"step-{i}"
            if trigger and i < len(spec["actionChecks"]) and spec["actionChecks"][i].get("trigger"):
                phase = "trigger"
            yield phase, frame["tree"]
        return
    tree = trigger.get("triggerTree", before) if trigger and "actionChecks" not in spec else None
    if tree is not None and before is not None:
        try:
            if same(before, tree):
                before = None
        except (ValueError, RecursionError, OverflowError, TypeError):
            pass
    yield "before", before
    yield "trigger", tree
    yield "after", after


def _names(host):
    return host["aliases"] | ({host["id"]} if host["id"] else set())


def _status(host, flag, names, duplicated, refs, declared, decisions):
    if host["flags"]["enabled"] is False:
        return "disabled"
    if flag is None:
        return "unknown-action"
    if not names:
        return "anonymous"
    if host["duplicateRow"] or duplicated or len(refs) > 1:
        return "ambiguous"
    if not refs:
        return "unmapped"
    fid = refs[0]
    if fid in decisions:
        return "review-decision"
    if fid not in declared:
        return "undeclared"
    action = declared[fid]
    if action.get("itemKey") != host["item"]:
        return "row-mismatch"
    if sum(bool(host["flags"][k]) for k in ACTION_FLAGS[action["type"]]) > 1:
        return "ambiguous"
    return "matched"


def _frame(tree, viewport, lookup, declared, decisions):
    hosts = observed_controls(tree, viewport)
    claims = Counter((host["item"], name) for host in hosts for name in _names(host))
    for host in hosts:
        names, item = _names(host), host["item"]
        shared = {name for name in names if claims[item, name] > 1}
        flags = [key for key in ACTIONS if host["flags"][key]]
        for flag in flags or [None]:
            refs = lookup(names, flag)
            # A repeated decoration only competes if it can locate this action.
            if refs:
                duplicated = bool(shared and lookup(shared, flag))
            else:
                duplicated = host["id"] in shared or bool(shared and names == shared)
            status = _status(host, flag, names, duplicated, refs, declared, decisions)
            yield dict(path=host["path"], capability=flag, status=status, factRefs=refs,
                       declaredRefs=[fid for fid in refs if fid in declared],
                       itemSha256=digest(item) if item else None,
                       locatorSha256=digest(sorted(names)) if names else None)


def observe(index, bound, mapping, viewport, frames, controls):
    """Keep frame identities separate. Only a validated trigger frame can earn credit."""
    frames = [(phase, tree) for phase, tree in frames if tree is not None]
    if not frames:
        return [], []
    receivers, decisions = index
    declared = {fact["id"]: action for fact, action, _ in bound}
    reverse = {target: source for source, target in mapping.items()}

    def lookup(names, flag):
        # An explicit rename can collide with an unchanged receiver. Keep both claims.
        sources = {reverse[n] for n in names if n in reverse} | {n for n in names if n not in mapping}
        return sorted({fid for name in sources for fid in receivers.get((name, flag), ())})

    entries, invalid = [], []
    for phase, tree in frames:
        try:
            rows = list(_frame(tree, viewport, lookup, declared, decisions))
        except (ValueError, RecursionError, OverflowError, TypeError):
            invalid.append(phase)
            continue
        for row in rows:
            if row["status"] == "matched":
                result = controls.get(row["factRefs"][0], {})
                if (phase == result.get("triggerFrame", "trigger")
                        and result.get("visibility") == "visible" and result["triggered"]):
                    row["status"] = "triggered"
                    if "stepId" in result:
                        row["stepId"] = result["stepId"]
            entries.append(dict(row, frame=phase))
    return entries, invalid


def report(specs, observed, sides, actions):
    """Recompute credit on each review, including the pre-audit and repair reports."""
    triggers = defaultdict(list)
    entries, invalid = [], []
    for spec in specs:
        cid = spec["id"]
        for side in sides:
            meta = dict(caseId=cid, state=spec.get("stateId", cid), side=side)
            result = observed.get((cid, side), {})
            rows, failed = result.get("inventory", ([], []))
            invalid.extend(dict(meta, frame=frame) for frame in failed)
            for row in rows:
                entry = dict(row, **meta)
                if row["status"] == "triggered":
                    entry["behavior"] = "PASS" if result["passed"] else "FAIL"
                    triggers[cid, row["factRefs"][0]].append(entry)
                entries.append(entry)
    for action in actions:
        pair = triggers.get((action["caseId"], action["factRef"]), ())
        if action["verified"] and len(pair) == len(sides) and {e["side"] for e in pair} == set(sides):
            for entry in pair:
                entry["status"] = "verified"
    return dict(entries=entries, invalidFrames=invalid,
                counts=dict(Counter(row["status"] for row in entries)))
