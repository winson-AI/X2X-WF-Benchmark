"""Replay native-size samples using portable geometry and source-bound action receipts."""
import geometry_contract as geo
from handoff_rules import check_bound_receipt, check_receiver, file_digest, identity
import metric_contract as mc
from metric_plan import digest

_ENDS = ("source", "target")


def missing(reason, source=False):
    return dict(reason=reason, sourceValid=source, basis=dict(available=False))


def rgba(rule, images):
    """Native RGBA counts. Inputs must already be in the declared content space."""
    from PIL import ImageChops
    selector = rule["selector"]
    if images[0].size != images[1].size:
        return missing("NATIVE_VIEWPORT_MISMATCH", True)
    w, h = images[0].size
    rect = selector.get("region", [0, 0, w, h])
    box = geo.ltrb(rect)
    if box[2] > w or box[3] > h:
        return missing("REGION_OUTSIDE_VIEWPORT")
    r, g, b, a = ImageChops.difference(*[img.crop(box) for img in images]).split()
    maximum = ImageChops.lighter(ImageChops.lighter(r, g), ImageChops.lighter(b, a))
    basis = dict(viewport=[w, h], rect=rect, rectFormat="xywh", unit="px")
    if rule["metric"] == "maxDelta":
        return dict(value=maximum.getextrema()[1], basis=basis)
    off = sum(maximum.histogram()[selector["deltaThreshold"] + 1:])
    count = rect[2] * rect[3]
    n = off if rule["metric"] == "changedPixelRatio" else count - off
    return dict(value=n/count, basis=dict(basis, numerator=n, denominator=count))


def _matches(tree, name):
    return [n for n in tree["nodes"] if n.get("id") == name]


def component(rule, trees):
    selector, points = rule["selector"], []
    for end, key in zip(_ENDS, ("component", "targetComponent")):
        tree = trees.get(end)
        if tree is None:
            return missing("DOM_FREEZE_MISSING:" + end, bool(points))
        nodes = _matches(tree, selector[key])
        if len(nodes) != 1:
            return missing("UNRESOLVED_COMPONENT:" + end, bool(points))
        points.append(nodes[0]["bounds"])
        if end == "source":
            viewport = tree["viewport"]
        elif viewport != tree["viewport"]:
            return missing("NATIVE_VIEWPORT_MISMATCH", True)
    value = mc.component_delta(rule["metric"], points, viewport)
    return dict(value=float(value), basis=dict(viewport=viewport, bounds=points, unit="ratio", rectFormat="xywh"))


def _references(step, before, after):
    referenced = "before" in step or "after" in step
    for key, frame in (("before", before), ("after", after)):
        # A privacy-preserving projection can retain only the verified tree hash.
        ref = step.get(key)
        if "treeSha256" in frame:
            sha = frame["treeSha256"]
            if not file_digest(sha) or ("tree" in frame and digest(frame["tree"]) != sha):
                return False
            if "tree" not in frame and (not isinstance(ref, dict) or ref.get("sha256") != sha):
                return False
        if not referenced:
            continue
        if isinstance(ref, dict):
            if "sha256" in ref and ref["sha256"] != (frame.get("treeSha256") or digest(frame["tree"])):
                return False
            ref = ref["id"]
        if not identity(ref) or ref != frame["id"]:
            return False
    return True


def _executed(step, action, i, end, bound):
    command = step.get("command", {})
    native = command.get("action", action["action"])
    kind = (native.get("type") or native.get("action") or native.get("kind")) if isinstance(native, dict) else native
    if (type(step.get("index", i)) is not int or step.get("index", i) != i
            or step.get("stepId", step["id"]) != step["id"] or step.get("executed") is not True
            or step.get("action", action["action"]) != action["action"]
            or kind != action["action"]):
        return False
    if bound and ("action" not in command or
                  (end in action.get("receiverByEnd", {}) and "receiver" not in command)):
        return False
    if isinstance(native, dict):
        for key in ("target", "itemKey"):
            if key in action and native.get(key) != action[key]:
                return False
    if "actionSha256" in action and (bound or isinstance(native, dict)):
        if "action" not in command or digest(native) != action["actionSha256"]:
            return False
    for record in (command, step):
        if "receiver" in record:
            check_receiver(dict(action, receiver=record["receiver"]), end)
    return True


def step_component(rule, actions, receipts, bindings):
    """Only bound, verified post-trigger frames may attest a step's component geometry."""
    if not bindings:
        return missing("UNBOUND_STEP_LAYOUT")
    observed = checkpoint(rule, None, actions, receipts, bindings)
    if "reason" in observed and not observed["sourceValid"]:
        return observed
    step = rule["selector"]["stepId"]
    index = next(i for i, action in enumerate(actions) if action.get("stepId", str(i)) == step)
    trees = {}
    for end in _ENDS:
        if end == "target" and "reason" in observed:
            return observed
        try:
            receipt = receipts[end]
            frame = receipt["actionEvidence"]["frames"][index + 1]
            layout = frame["componentLayout"]
            viewport = geo.viewport(receipt["captureSpace"]["contentViewport"])
            if (layout["treeSha256"] != frame["treeSha256"] or layout["stepId"] != step
                    or geo.viewport(layout["viewport"]) != viewport or layout["unit"] != "ratio"
                    or layout["rectFormat"] != "xywh" or not isinstance(layout["nodes"], list)):
                raise ValueError("mismatched checkpoint geometry")
            for n in layout["nodes"]:
                box = geo.xywh(n["bounds"])
                if not identity(n["id"]) or min(box[:2]) < 0 or max(geo.ltrb(box)[2:]) > 1.00001:
                    raise ValueError("invalid checkpoint bounds")
            # A bad target trace must not mask the absence of the planned source node.
            if end == "source" and len(_matches(layout, rule["selector"]["component"])) != 1:
                return missing("UNRESOLVED_COMPONENT:source")
            trees[end] = layout
        except (ValueError, KeyError, TypeError, AttributeError):
            return missing("INVALID_STEP_LAYOUT:" + end, bool(trees))
    return component(rule, trees)


def checkpoint(rule, run_id, actions, receipts, bindings=None):
    state, target = rule["state"], rule["selector"]["stepId"]
    planned = [step.get("stepId", str(i)) for i, step in enumerate(actions)]
    if planned.count(target) != 1:
        return missing("UNPLANNED_CHECKPOINT")
    durations = []
    for end in _ENDS:
        try:
            receipt = receipts[end]
            if bindings is not None:
                check_bound_receipt(receipt, state, end, bindings[end])
            elif (receipt.get("runId") != run_id or receipt.get("state", receipt.get("stateId")) != state
                    or receipt.get("side", receipt.get("end")) != end):
                return missing("UNBOUND_CHECKPOINT:" + end, bool(durations))
            events = receipt["actionEvidence"]
            steps, frames = events["steps"], events["frames"]
            origin = receipt.get("clockOrigin", events.get("clockOrigin", "execution-start"))
            if (origin not in ("execution-start", "video-start", "relative")
                    or events.get("timeUnit", receipt.get("timeUnit")) != "ms" or len(frames) != len(planned)+1
                    or [s["id"] for s in steps] != planned):
                return missing("CHECKPOINT_SEQUENCE_MISMATCH:" + end, bool(durations))
            verification = receipt.get("verificationId", events.get("verificationId"))
            for part in (receipt, events, *steps, *frames):
                if (part.get("clockOrigin", origin) != origin or part.get("timeUnit", "ms") != "ms"
                        or part.get("triggered", True) is not True
                        or part.get("state", state) != state or part.get("stateId", state) != state
                        or part.get("verificationId", verification) != verification
                        or part.get("runId", receipt["runId"]) != receipt["runId"]
                        or part.get("side", end) != end or part.get("end", end) != end):
                    return missing("CONFLICTING_CHECKPOINT:" + end, bool(durations))
            for group, field in ((steps, "triggerId"), (frames, "id")):
                ids = [part[field] for part in group if field in part]
                if ids and (not all(map(identity, ids)) or len(set(ids)) != len(group)):
                    return missing("AMBIGUOUS_CHECKPOINT:" + end, bool(durations))
            for i, step in enumerate(steps):
                prev, post = frames[i], frames[i+1]
                if not _executed(step, actions[i], i, end, bindings is not None) or not _references(step, prev, post):
                    return missing("UNEXECUTED_CHECKPOINT:" + end, bool(durations))
                t0, at, t1 = map(mc.number, (prev["at"], step["triggerAt"], post["at"]))
                if not 0 <= t0 <= at < t1:
                    return missing("INVALID_CHECKPOINT_CLOCK:" + end, bool(durations))
                if step["id"] == target:
                    duration = t1 - at
            durations.append(duration)
        except (KeyError, TypeError, ValueError, AttributeError):
            return missing("MISSING_CHECKPOINT:" + end, bool(durations))
    exact = abs(durations[1] - durations[0])
    if exact != abs(mc.number(float(durations[0])) - mc.number(float(durations[1]))):
        return missing("INSUFFICIENT_CLOCK_PRECISION")
    return dict(value=float(exact), basis=dict(
        sourceMs=float(durations[0]), targetMs=float(durations[1]), clock="trigger-to-next-frame"))
