"""Recompute frozen spatial and temporal checks independently of exact channels."""
from copy import deepcopy
from fractions import Fraction
import hashlib
from math import ceil, floor

import governance as gov
import app_content
import geometry_contract as geo
from migration_geometry import viewport_size
import source_sampling
import business_collections
import acceptance_goals
import metric_policy
import metric_coverage
from image_evidence import image_format
from behavior_evidence import timestamp
from governance import require
from interaction_coverage import ACTIONS, ROLE_ACTIONS, STATES, validate as validate_interactions, visible_nodes


def still_channels(spec):
    return ("screenshot", "after") if spec.get("actions") else ("screenshot",)


def required_channels(spec):
    channels = {"tree"} if "layoutChecks" in spec else set()
    if "visualChecks" in spec:
        channels.update(still_channels(spec))
        if isinstance(spec["visualChecks"], dict) and spec["visualChecks"].get("frames"):
            channels.add("video")
    return channels


def request(spec):
    """The host only needs the sampling schedule, never comparison rules."""
    frames = spec.get("visualChecks", {}).get("frames")
    result = {"visualFrames": deepcopy(frames)} if frames else {}
    timed = [g["step"] for g in spec.get("acceptanceGoals", []) if g["dimension"] == "Path"]
    if timed:
        result["timedCheckpoints"] = timed
    if app_content.policy(spec):
        result["captureSpace"] = "app-content"
    return result


def references(row):
    return [frame["image"] for frame in row.get("visualFrames", [])]


def oracle(spec, row, root=None):
    """Identify a slice's source reference independently of run IDs and file names."""
    expected = {key: row[key]["sha256"] for key in required_channels(spec) - {"video"}}
    if "visualChecks" in spec:
        expected["frames"] = [ref["sha256"] for ref in references(row)]
    if app_content.policy(spec):
        space = app_content.geometry(spec, "source", _receipt_viewport(spec, row))
        def stamp(ref):
            return app_content.digest(gov.artifact(root, ref).read_bytes(), space)
        expected.update({key: stamp(row[key]) for key in still_channels(spec)})
        expected.update(space=space, frames=[stamp(ref) for ref in references(row)])
    if "layoutChecks" in spec:
        expected["viewport"] = _layout_size(_receipt_viewport(spec, row))
    for component in spec.get("layoutChecks", {}).get("components", []):
        if "step" in component:
            step = component["step"]
            frame = row["actionEvidence"]["frames"][_steps(spec).index(step) + 1]
            expected.setdefault("steps", {})[step] = gov.digest(frame["tree"])
    if spec.get("layoutChecks", {}).get("transitions"):
        expected["timeline"] = [gov.digest(frame["tree"]) for frame in row["actionEvidence"]["frames"]]
    return gov.digest(expected) if expected else None


def validate(spec):
    viewport = validate_viewport(spec) if spec.keys() & {"layoutChecks", "visualChecks"} else None
    if "visualChecks" in spec:
        _validate_visual(spec)
        source_sampling.validate(spec, viewport)
        _validate_regions(spec, viewport)
    if "layoutChecks" in spec:
        _validate_layout(spec)
    acceptance_goals.validate(spec, still_channels(spec))


def validate_viewport(spec, *viewports):
    """A reported viewport must not override a frozen clipping boundary."""
    options = spec.get("interactionCoverage", {})
    validate_interactions(options)
    sizes = [item["viewport"] for item in (spec, options) if "viewport" in item]
    sizes.extend(viewports)
    for size in sizes:
        validate_interactions({"viewport": size})
        require(_layout_size(size) == _layout_size(sizes[0]), "capture and frozen viewports differ")
    return sizes[0] if sizes else None


def _receipt_viewport(spec, row, viewport=None):
    reported = [row["viewport"]] if "viewport" in row else []
    if viewport is not None:
        reported.append(viewport)
    return validate_viewport(spec, *reported)


def _layout_size(viewport):
    return tuple(viewport_size(viewport)) if viewport else None


def observe(root, spec, side, row, tree, viewport, *, inline=False, claim=None):
    """Only retain observations in memory until the comparison is complete."""
    result = {}
    if timings := acceptance_goals.timings(spec, row):
        result["timings"] = timings
    if not spec.keys() & {"visualChecks", "layoutChecks"}:
        return result
    viewport = _receipt_viewport(spec, row, viewport)
    if "visualChecks" in spec:
        result["visualChecks"] = _captures(root, spec, side, row, viewport, inline, claim)
        space = result["visualChecks"]["space"]
        if space:
            # The capture binds the whole path, including intermediate action trees.
            trees = [tree, *(frame.get("tree") for frame in row.get("actionEvidence", {}).get("frames", []))]
            for current in trees:
                if isinstance(current, dict):
                    for _ in visible_nodes(current, viewport, capture_space=space):
                        pass
    if "layoutChecks" in spec:
        if "collections" in spec["layoutChecks"]:
            result["collections"] = business_collections.observe(spec, side, tree, row, viewport)
        result["viewport"] = _layout_size(viewport)
        if side == "source":
            if "sourceNoise" in spec.get("visualChecks", {}):
                result["sourceTree"] = gov.digest(tree)
            metric_coverage.reconcile(spec, tree, row, viewport)
        result["layoutChecks"] = _layout(spec, side, tree, row, viewport)
        if spec["layoutChecks"].get("transitions"):
            result["timeline"] = _timeline(spec, side, row, viewport)
    return result


def compare(spec, source, target):
    results = {}
    if "visualChecks" in spec:
        results["visualChecks"] = _visual_result(spec, source, target)
    if "layoutChecks" in spec:
        require(source["viewport"] == target["viewport"], "incompatible layout viewports")
        results["layoutChecks"] = _layout_result(spec, source["layoutChecks"], target["layoutChecks"])
        if spec["layoutChecks"].get("transitions"):
            require("timeline" in source and "timeline" in target, "missing transition observations")
            report = results["layoutChecks"]
            report["issues"].extend(_timeline_diff(spec, source["timeline"], target["timeline"]))
            history = list(_identity_history(spec, source["timeline"]))
            if history:
                report["sourceIdentity"] = history
            if report["issues"]:
                report["status"] = "FAIL"
        if "collections" in spec["layoutChecks"]:
            report = results["layoutChecks"]
            rules = {r["id"]: r for r in spec["layoutChecks"]["collections"]}
            for diff in business_collections.differences(source["collections"], target["collections"]):
                if "factRef" in rules[diff["id"]]:
                    diff["factRef"] = rules[diff["id"]]["factRef"]
                report["issues"].append(diff)
            if report["issues"]:
                report["status"] = "FAIL"
    acceptance_goals.evaluate(spec, results, source, target)
    return results


def _locate(spec, source, issue, mask, origin):
    """Only attribute changed pixels to source groups visible at this checkpoint."""
    step = issue.get("step")
    final = issue["frame"] == "after" or not spec.get("actions")
    candidates = [(name, row) for (when, name), row in source.get("layoutChecks", {}).items()
                  if (when is None and final) or (when is not None and when == step)]
    if source.get("timeline"):
        index = -1 if final else _steps(spec).index(step)+1 if step else 0
        candidates.extend((name, row) for (_, name), row in source["timeline"][index].items())
    overlaps = set()
    for name, row in candidates:
        if not _overlap(geo.ltrb(issue["diffBounds"]), row["visible"]):
            continue
        x, y, right, bottom = row["visible"]
        area = (max(0, floor(x)-origin[0]), max(0, floor(y)-origin[1]),
                min(mask.width, ceil(right)-origin[0]), min(mask.height, ceil(bottom)-origin[1]))
        if mask.crop(area).getbbox():
            overlaps.add(name)
    if overlaps:
        issue["sourceComponents"] = sorted(overlaps)


def _name(value):
    return isinstance(value, str) and value and value.strip() == value


def _steps(spec):
    return [step["id"] for step in spec.get("actionChecks", [])]


def _nonempty(items):
    return isinstance(items, list) and items and all(isinstance(i, dict) for i in items)


def _check_anchor(spec, entry):
    if "factRef" in entry:
        require(_name(entry["factRef"]) and isinstance(spec.get("factRefs"), list)
                and entry["factRef"] in spec["factRefs"],
                "unbound fidelity source fact")


def _label(entry, name):
    return {name: entry["id"], **{k: entry[k] for k in ("step", "factRef") if k in entry}}


_LIMITS = {"deltaThreshold", "maxChangedPixelRatio"}


def distinct_regions(spec, *, include_implicit=False):
    """Count areas independently of thresholds, preserving the original screen's extent."""
    viewport = validate_viewport(spec)
    screen = [0, 0, *viewport_size(viewport)] if viewport else None
    if include_implicit and screen:
        # Dropping the viewport cannot turn an already measured screen into a new region.
        yield "unknown-viewport", screen
    for region in spec["visualChecks"].get("regions", []):
        bounds = app_content.pixel_bounds(region)
        if bounds == screen:
            continue
        # A declared region remains the same when a viewport is supplied or omitted.
        if include_implicit or screen:
            yield "crop", bounds
        if include_implicit or not screen:
            yield "unknown-viewport", bounds


def _limits(rule):
    delta, ratio = rule.get("deltaThreshold", 0), rule.get("maxChangedPixelRatio", 0)
    require(type(delta) is int and 0 <= delta < 255 and type(ratio) in (int, float) and 0 <= ratio < 1,
            "invalid visual tolerance")


def _validate_visual(spec):
    rule = spec["visualChecks"]
    require(isinstance(rule, dict) and rule.keys() <= _LIMITS | {"sourceNoise", "regions", "frames", "timeToleranceMs", "statusBarPx"},
            "invalid visual checks")
    app_content.validate(spec)
    _limits(rule)
    if "regions" in rule:
        require(_nonempty(rule["regions"]), "empty visual regions")
        ids = set()
        for region in rule["regions"]:
            area = app_content.pixel_bounds(region)
            require(region.keys() <= _LIMITS | {"id", "bounds", "factRef", "rectFormat", "unit", "coordinateSpace"}
                    and _name(region.get("id")) and region["id"] not in ids
                    and isinstance(area, list) and len(area) == 4 and all(type(n) is int for n in area)
                    and 0 <= area[0] < area[2] and 0 <= area[1] < area[3], "invalid visual region")
            _limits(region)
            _check_anchor(spec, region)
            ids.add(region["id"])
    if "frames" not in rule:
        require("timeToleranceMs" not in rule, "time tolerance requires frames")
        return
    require(_nonempty(rule["frames"]) and timestamp(rule.get("timeToleranceMs", 0)),
            "invalid visual timeline")
    steps, ids, previous = _steps(spec), {"screenshot", "after"}, (-1, 0)
    if app_content.policy(spec):
        ids.add("video")
    for frame in rule["frames"]:
        require(frame.keys() == {"id", "step", "offsetMs"} and _name(frame["id"])
                and frame["id"] not in ids and frame["step"] in steps and timestamp(frame["offsetMs"]),
                "invalid visual frame")
        order = (steps.index(frame["step"]), frame["offsetMs"])
        require(order > previous, "unordered visual timeline")
        previous = order
        ids.add(frame["id"])


def _timed_frames(spec, row, video):
    """Bind samples to the recording and the action interval in the same clock."""
    requested = spec["visualChecks"].get("frames", [])
    actual = row.get("visualFrames", [])
    require(isinstance(actual, list) and len(actual) == len(requested), "incomplete visual timeline")
    if not requested:
        return
    record = row["actionEvidence"]
    steps, frames = record["steps"], record["frames"]
    ids = _steps(spec)
    require(isinstance(steps, list) and isinstance(frames, list)
            and len(steps) == len(ids) and len(frames) == len(steps) + 1, "incomplete action timeline")
    for plan, before, step, after in zip(spec["actionChecks"], frames, steps, frames[1:]):
        times = before["at"], step["triggerAt"], after["at"]
        require(all(map(timestamp, times)) and times[0] <= times[1] < times[2], "invalid action timeline")
        if plan.get("trigger") and "windows" not in spec.get("behaviorEvidence", {}):
            require(row["behaviorEvidence"]["triggerAt"] == step["triggerAt"], "mismatched visual trigger time")
    previous = -1
    for request_frame, captured in zip(requested, actual):
        index = ids.index(request_frame["step"])
        step = steps[index]
        expected = dict(id=request_frame["id"], step=request_frame["step"], triggerId=step["triggerId"],
                        videoSha256=video, runId=record["runId"], verificationId=record["verificationId"])
        require(isinstance(captured, dict) and captured.keys() == expected.keys() | {"at", "image"}
                and step["id"] == request_frame["step"]
                and all(captured[k] == value for k, value in expected.items()), "mismatched visual frame")
        trigger, at, after = step["triggerAt"], captured["at"], frames[index+1]["at"]
        require(timestamp(at) and previous < at and trigger <= at <= after, "visual frame outside action interval")
        # Subtract decimal millisecond readings exactly, even at zero tolerance.
        moment, start, offset, tolerance = (Fraction(str(value)) for value in (
            at, trigger, request_frame["offsetMs"], spec["visualChecks"].get("timeToleranceMs", 0)))
        require(abs(moment - start - offset) <= tolerance, "visual frame outside action interval")
        previous = at
        yield captured


def _validate_regions(spec, viewport):
    if viewport is not None:
        w, h = viewport_size(viewport)
        for region in spec["visualChecks"].get("regions", []):
            _, _, right, bottom = app_content.pixel_bounds(region)
            require(right <= w and bottom <= h, "visual region outside viewport")


def _captures(root, spec, side, row, viewport, inline, claim):
    _validate_regions(spec, viewport)
    channels = required_channels(spec) - {"tree"}
    paths = {key: (gov.local(root, row["observations"][key]) if inline else gov.artifact(root, row[key]))
             for key in channels}
    video = gov.sha(paths.pop("video")) if "video" in paths else None
    samples = {}
    for frame in _timed_frames(spec, row, video):
        path = gov.artifact(root, frame["image"])
        if claim:
            claim(path)
        paths[frame["id"]] = path
        samples[frame["id"]] = frame["at"]
    captures = {}
    images = {}
    for key, path in paths.items():
        data = path.read_bytes()
        image_format(data, app_content.raw_viewport(spec, side, viewport), require_pixels=True)
        images[key] = data
        if app_content.policy(spec):
            captures[key] = hashlib.sha256(data).hexdigest()
    if video:
        captures["video"] = video
    space = app_content.verify(spec, side, row, viewport, captures)
    return dict(images=images, samples=samples, space=space)


def _bounds(spec, source, issue, area, cutoff, region, key, step):
    mask = area.point(lambda v: 255 if v > cutoff else 0)
    origin = region["bounds"][:2] if region else [0, 0]
    rect = geo.xywh(mask.getbbox(), "ltrb", pixels=True)
    issue.update(diffBounds=[rect[0] + origin[0], rect[1] + origin[1], *rect[2:]],
                 rectFormat="xywh", unit="px")
    issue["frame"] = key
    if step is not None:
        issue["step"] = step
    _locate(spec, source, issue, mask, origin)


def _visual_result(spec, observed, candidate):
    source, target = observed["visualChecks"], candidate["visualChecks"]
    rule = spec["visualChecks"]
    metrics, issues = [], []
    steps = {f["id"]: f["step"] for f in rule.get("frames", [])}
    for key in [*still_channels(spec), *steps]:
        left, right = (app_content.frame(side["images"][key], side.get("space")) for side in (source, target))
        require(left.size == right.size, "incompatible visual frames")
        from PIL import ImageChops
        diff = ImageChops.difference(left, right)
        red, green, blue, alpha = diff.split()
        maximum = ImageChops.lighter(ImageChops.lighter(red, green), ImageChops.lighter(blue, alpha))
        frame = dict(frame=key)
        if key in steps:
            frame.update(step=steps[key], sourceAt=source["samples"][key], targetAt=target["samples"][key])
        for region in [None, *rule.get("regions", [])]:
            area, label = maximum, frame
            if region:
                bounds = app_content.pixel_bounds(region)
                require(bounds[2] <= maximum.width and bounds[3] <= maximum.height,
                        "visual region outside viewport")
                area, label = maximum.crop(bounds), {**frame, **_label(region, "region")}
            limits = {**rule, **(region or {})}
            changed = sum(area.histogram()[limits.get("deltaThreshold", 0) + 1:])
            checked = area.width * area.height
            ratio = Fraction(changed, checked)
            metric = dict(label, changedPixelRatio=float(ratio), maxDelta=area.getextrema()[1],
                          changedPixels=changed, checkedPixels=checked)
            if any(g.get("frame") == key and g.get("region") == label.get("region")
                   for g in spec.get("acceptanceGoals", [])):
                pixels = left.crop(bounds) if region else left
                metric["sourceBasis"] = gov.digest([pixels.size, hashlib.sha256(pixels.tobytes()).hexdigest(),
                                                     limits.get("deltaThreshold", 0), frame.get("step"),
                                                     bounds if region else None])
            metrics.append(metric)
            for goal in spec.get("acceptanceGoals", []):
                if (goal.get("frame") == key and goal.get("region") == label.get("region")
                        and not metric_policy.passes(goal, metric_policy.measure(goal, metric))):
                    cutoff = limits.get("deltaThreshold", 0)
                    if "provider" in goal:
                        cutoff = 0
                    elif goal["metric"] == "maxDelta":
                        cutoff = ceil(goal["threshold"]) - 1 if metric_policy.operator(goal) == "<" else goal["threshold"]
                    _bounds(spec, observed, metric.setdefault("locations", {}).setdefault(goal["id"], {}),
                            area, cutoff, region, key, frame.get("step"))
            if ratio > Fraction(str(limits.get("maxChangedPixelRatio", 0))):
                issue = dict(metric, kind="visual-mismatch")
                _bounds(spec, observed, issue, area, limits.get("deltaThreshold", 0), region, key, frame.get("step"))
                issues.append(issue)
    report = dict(status="FAIL" if issues else "PASS", issues=issues, measurements=metrics)
    if app_content.policy(spec):
        require(source.get("space") and target.get("space"), "missing app content geometry")
        report["captureSpaces"] = dict(source=source["space"], target=target["space"])
    return report


def _mapping_claims(components):
    """The host is ordered, auxiliary members form a set within each side."""
    for component in components:
        groups = []
        for side in ("source", "target"):
            members = [(m["id"], m.get("itemKey"), m["role"].casefold()) for m in component[side]]
            groups.append((members[0], frozenset(members[1:])))
        for side in ("source", "target"):
            for member in component[side]:
                yield (side, member["id"], member.get("itemKey")), (groups, component)


def _validate_fields(component):
    """Resolve business fields only within the already validated component group."""
    fields = component.get("semanticFields", {})
    require(isinstance(fields, dict) and ("semanticFields" not in component or fields),
            "invalid semantic fields")
    sides = ("source", "target")
    claimed = {tuple((component[s][0]["id"], attr) for s in sides) for attr in component.get("attributes", [])}
    for name, pair in fields.items():
        require(_name(name) and name not in component.get("attributes", [])
                and isinstance(pair, dict) and pair.keys() == {"source", "target"}, "invalid semantic field")
        for side, ref in pair.items():
            require(isinstance(ref, dict) and ref.keys() == {"member", "attribute"}
                    and _name(ref["member"]) and ref["member"] in {m["id"] for m in component[side]}
                    and _name(ref["attribute"]) and ref["attribute"] not in {"children", "attributes"},
                    "invalid semantic member")
        key = tuple((pair[s]["member"], pair[s]["attribute"]) for s in sides)
        require(key not in claimed, "duplicate semantic member field")
        claimed.add(key)


def _field_bindings(component):
    """A shared logical field must use the same member at every overlapping checkpoint."""
    result = {attr: {side: dict(member=component[side][0]["id"], attribute=attr)
                     for side in ("source", "target")} for attr in component.get("attributes", [])}
    result.update(component.get("semanticFields", {}))
    return result


def _semantic_values(component, side, members):
    nodes = {node["id"]: node for node in members}
    for name, pair in component.get("semanticFields", {}).items():
        ref = pair[side]
        node = nodes[ref["member"]]
        key = ref["attribute"]
        value = node["flags"].get(key, node["attrs"].get(key))
        require(type(value) in (bool, str, float, int), "missing or invalid semantic value")
        if name in component.get("identityFields", []):
            require(type(value) is int or isinstance(value, str) and value.strip(), "invalid business identity")
        yield name, gov.digest(value)


def _identity_links(spec):
    rule = spec["layoutChecks"]
    if "identityLinks" not in rule:
        return
    links = rule["identityLinks"]
    require(_nonempty(links), "invalid identity links")
    groups = {c["id"]: c.get("identityFields", []) for c in rule.get("transitions", [])}
    steps, seen = [None, *_steps(spec)], set()
    for link in links:
        require(link.keys() == {"from", "to"}, "invalid identity link")
        endpoints = []
        for key in ("from", "to"):
            point = link[key]
            require(isinstance(point, dict) and point.keys() <= {"component", "step"}
                    and _name(point.get("component")) and groups.get(point["component"])
                    and ("step" not in point or point["step"] in steps[1:]), "invalid identity endpoint")
            endpoints.append((steps.index(point.get("step")), point["component"]))
        left, right = endpoints
        require(left[0] < right[0] and set(groups[left[1]]) == set(groups[right[1]])
                and (left, right) not in seen, "incompatible identity link")
        seen.add((left, right))
        yield left, right, groups[left[1]]


def _broken_links(spec, timeline):
    for start, end, fields in _identity_links(spec):
        a, b = [timeline[i].get((None, name), {}).get("attributes") for i, name in (start, end)]
        if not a or not b or any(a[k] != b[k] for k in fields):
            yield dict(kind="identity-link", phase="transition", component=end[1], step=_steps(spec)[end[0]-1])


def _validate_layout(spec, *, timeline=False):
    rule = spec["layoutChecks"]
    tolerance = rule.get("tolerancePx", 0) if isinstance(rule, dict) else None
    require(isinstance(rule, dict) and rule.keys() <= {"components", "tolerancePx", "transitions", "identityLinks", "collections"}
            and _nonempty(rule.get("components")) and type(tolerance) in (int, float)
            and 0 <= tolerance < float("inf"),
            "invalid layout checks")
    if "transitions" in rule:
        items = rule["transitions"]
        require(_steps(spec) and _nonempty(items) and all("step" not in r for r in items),
                "transitions require action checkpoints")
        _validate_layout(dict(spec, layoutChecks=dict(components=items)), timeline=True)
    if "collections" in rule:
        business_collections.validate(spec)
        for rule_item in rule["collections"]:
            _check_anchor(spec, rule_item)
    if "identityLinks" in rule:
        list(_identity_links(spec))
    taken, ids = set(), set()
    mapping = spec.get("interactionCoverage", {}).get("idMap", {})
    for component in rule["components"]:
        step = component.get("step")
        attrs = component.get("attributes", [])
        require(component.keys() <= {"id", "source", "target", "attributes", "step", "factRef", "semanticFields", "identityFields"}
                and _name(component.get("id")) and ("step" not in component or step in _steps(spec))
                and (step, component["id"]) not in ids and isinstance(attrs, list)
                and all(map(_name, attrs)) and len(set(attrs)) == len(attrs), "invalid layout component")
        ids.add((step, component["id"]))
        _check_anchor(spec, component)
        for side in ("source", "target"):
            require(_nonempty(component.get(side)), "missing layout selectors")
            for selector in component[side]:
                require({"id", "role"} <= selector.keys() <= {"id", "role", "itemKey"}
                        and all(map(_name, selector.values())), "invalid component selector")
                claim = (side, step, selector["id"], selector.get("itemKey"))
                require(claim not in taken, "duplicate layout selector")
                taken.add(claim)
        left, right = component["source"], component["target"]
        require(min(len(left), len(right)) == 1, "ambiguous many-to-many layout mapping")
        require(all(member.get("itemKey") == left[0].get("itemKey") for member in left + right),
                "inconsistent layout item")
        _validate_fields(component)
        if "identityFields" in component:
            fields = component["identityFields"]
            require(timeline and isinstance(fields, list) and fields and all(map(_name, fields))
                    and len(set(fields)) == len(fields) and set(fields) <= component.get("semanticFields", {}).keys(),
                    "business identity requires transition semantic fields")
        source, target = left[0]["id"], right[0]["id"]
        require(mapping.get(source, target) == target and (source in mapping or target not in mapping.values())
                and not any(s["id"] in mapping for s in left[1:])
                and not any(s["id"] in mapping.values() for s in right[1:]), "conflicting layout host")
    if "transitions" in rule:
        timeline = dict(_mapping_claims(rule["transitions"]))
        for key, (groups, component) in _mapping_claims(rule["components"]):
            if key not in timeline:
                continue
            expected, transition = timeline[key]
            require(expected == groups, "conflicting transition mapping")
            if key[0] == "source" and key[1] == component["source"][0]["id"]:
                left, right = _field_bindings(component), _field_bindings(transition)
                require(all(left[k] == right[k] for k in left.keys() & right.keys()),
                        "conflicting transition semantic field")


def _nodes(tree, viewport, items):
    """Use the interaction walk for visibility, inherited row keys and disabled state."""
    by_selector, rows = {}, set()
    for node in visible_nodes(tree, viewport):
        if "itemKey" in node["attrs"] and node["item"] in items:
            require(node["item"] not in rows, "ambiguous layout item")
            rows.add(node["item"])
        if node["id"]:
            by_selector.setdefault((node["id"], node["item"]), []).append(node)
    return by_selector


def _group(component, side, index):
    members = []
    for selector in component[side]:
        candidates = index.get((selector["id"], selector.get("itemKey")), [])
        require(len(candidates) <= 1, "ambiguous layout component")
        if not candidates:
            return None, "visibility"
        node = candidates[0]
        role = node["attrs"].get("role") or node["attrs"].get("type")
        require(not node["private"] and not node["obscured"] and node["box"] and _name(role),
                "unobservable layout component")
        if node["role"] != selector["role"].lower():
            return None, "role"
        actions = ROLE_ACTIONS.get(node["role"])
        if members and (actions or any(node["flags"][key] for key in ACTIONS)):
            return None, "owner"
        if actions:
            require(any(node["flags"][k] is not None for k in actions), "unknown layout action")
        if node["flags"]["checkable"]:
            require(node["flags"]["checked"] is not None, "unknown layout checked state")
        members.append(node)
    return members, None


def _parents(members, owners, component):
    parents = set()
    for node in members:
        path = node["path"]
        while "/" in path:
            path = path.rpartition("/")[0]
            if path in owners and owners[path] != component:
                parents.add(owners[path])
                break
        else:
            parents.add(None)
    return parents


def _box(members, bounds):
    boxes = [bounds(node) for node in members]
    return tuple(operation(values) for operation, values in zip((min, min, max, max), zip(*boxes)))


def _layout(spec, side, tree, row, viewport, *, frame_index=None):
    indexes, groups, owners, output = {}, {}, {}, {}
    components = spec["layoutChecks"]["components"]
    for component in components:
        step = component.get("step")
        if step not in indexes:
            current = tree
            if step is not None:
                frames = row["actionEvidence"]["frames"]
                require(isinstance(frames, list) and len(frames) == len(_steps(spec)) + 1,
                        "incomplete layout checkpoints")
                current = frames[_steps(spec).index(step) + 1]["tree"]
            items = {c[side][0].get("itemKey") for c in components if c.get("step") == step}
            indexes[step] = frame_index if frame_index is not None else _nodes(current, viewport, items)
            owners[step] = {}
        key = (step, component["id"])
        members, error = _group(component, side, indexes[step])
        if error:
            require(side == "target", "source layout rule mismatch: " + error)
            output[key] = dict(error=error)
            continue
        groups[key] = (members, component)
        owners[step].update({node["path"]: component["id"] for node in members})
    for (step, identifier), (members, component) in groups.items():
        host = members[0]
        parents = _parents(members, owners[step], identifier)
        require(side == "target" or len(parents) == 1, "ambiguous source layout hierarchy")
        attrs = {}
        for attr in component.get("attributes", []):
            require(attr in host["attrs"] and host["attrs"][attr] is not None,
                    "missing layout attribute")
            attrs[attr] = gov.digest(host["attrs"][attr])
        attrs.update(_semantic_values(component, side, members))
        output[step, identifier] = dict(
            parents=parents, attributes=attrs,
            bounds=_box(members, lambda n: n["edges"]),
            visible=_box(members, lambda n: n["box"]),
            hit=host["box"] if any(host["flags"][k] for k in ACTIONS) else None,
            state=[host["flags"][k] for k in STATES], owner=[host["flags"][k] for k in ACTIONS])
    return output


def _relations(a, b):
    """Signed gaps and alignments distinguish overlap, containment and ordering."""
    for axis in (0, 1):
        for i in (axis, axis + 2):
            for j in (axis, axis + 2):
                yield a[i] - b[j]


def _overlap(a, b):
    return all(max(a[i], b[i]) < min(a[i+2], b[i+2]) for i in (0, 1))


def _layout_result(spec, source, target):
    rule = spec["layoutChecks"]
    tolerance = rule.get("tolerancePx", 0)
    issues, previous, measurements = [], [], []
    for component in rule["components"]:
        step, identifier = component.get("step"), component["id"]
        label = _label(component, "component")
        key = step, identifier
        left, right = source[key], target[key]
        sample = dict(label)
        if spec.get("acceptanceGoals"):
            sample["sourceBasis"] = gov.digest(acceptance_goals.layout_basis(component, left))
        measurements.append(sample)
        if "error" in right:
            issues.append(dict(label, kind=right["error"]))
            continue
        if spec.get("acceptanceGoals"):
            sample.update(acceptance_goals.geometry_sample(left, right))
        for field in ("parents", "state", "owner"):
            if left[field] != right[field]:
                issues.append(dict(label, kind=field))
        for attr, digest in left["attributes"].items():
            if digest != right["attributes"].get(attr):
                kind = "business-identity" if attr in component.get("identityFields", []) else "attribute"
                issues.append(dict(label, kind=kind, attribute=attr))
        for field in ("bounds", "visible"):
            if any(abs(a-b) > tolerance for a, b in zip(left[field], right[field])):
                issues.append(dict(sample, kind=field))
        if left["hit"] and right["hit"] and any(
                abs(a-b) > tolerance for a, b in zip(left["hit"], right["hit"])):
            issues.append(dict(label, kind="hit-region"))
        for other in previous:
            if other[0] == step:
                a = left["bounds"], source[other]["bounds"]
                b = right["bounds"], target[other]["bounds"]
                if _overlap(*a) != _overlap(*b) or any(
                        abs(x-y) > tolerance or (x < 0 < y or y < 0 < x)
                        for x, y in zip(_relations(*a), _relations(*b))):
                    issues.append(dict(label, kind="relation", other=other[1]))
        previous.append(key)
    report = dict(status="FAIL" if issues else "PASS", issues=issues, components=len(rule["components"]))
    if spec.get("acceptanceGoals"):
        report["measurements"] = measurements
    return report


def _timeline(spec, side, row, viewport):
    """Measure each logical group on the initial tree and every bound action frame."""
    components = spec["layoutChecks"]["transitions"]
    steps = [None, *_steps(spec)]
    frames = row["actionEvidence"]["frames"]
    require(len(frames) == len(steps), "incomplete transition checkpoints")
    seen, timeline = set(), []
    items = {c[side][0].get("itemKey") for c in components}
    for frame in frames:
        tree = frame["tree"]
        index = _nodes(tree, viewport, items)
        present = [c for c in components if any(
            (member["id"], member.get("itemKey")) in index for member in c[side])]
        seen.update(c["id"] for c in present)
        timeline.append(_layout({"layoutChecks": {"components": present}}, side, tree, {}, viewport, frame_index=index))
    require(side == "target" or len(seen) == len(components), "unobserved source transition")
    if side == "source":
        require(not any(_broken_links(spec, timeline)), "source business identity conflict")
        for goal in spec.get("acceptanceGoals", []):
            if goal.get("phase") in ("before", "transition"):
                frame = timeline[steps.index(goal.get("step"))]
                require((None, goal["component"]) in frame, "unobserved source checkpoint")
    return timeline


def _identity_history(spec, timeline):
    """Classify source object changes without exposing business keys or their digests."""
    for component in spec["layoutChecks"]["transitions"]:
        fields = component.get("identityFields")
        if not fields:
            continue
        previous, seen = None, set()
        for step, frame in zip([None, *_steps(spec)], timeline):
            node = frame.get((None, component["id"]))
            current = tuple(node["attributes"][k] for k in fields) if node else None
            if current is None:
                event = "disappeared" if previous else "absent"
            elif current == previous:
                event = "retained"
            else:
                event = "returned" if current in seen else "replaced" if previous else "appeared"
                seen.add(current)
            yield dict(component=component["id"], step=step, event=event)
            previous = current


def _timeline_diff(spec, source, target):
    rule = spec["layoutChecks"]
    steps = [None, *_steps(spec)]
    require(len(source) == len(target) == len(steps), "incomplete transition comparison")
    yield from _broken_links(spec, target)
    for index, (left, right) in enumerate(zip(source, target)):
        labels = {"phase": "transition", "step": steps[index]} if index else {"phase": "before"}
        common = []
        for component in rule["transitions"]:
            key = None, component["id"]
            if (key in left) != (key in right):
                yield dict(_label(component, "component"), kind="visibility", **labels)
            elif key in left:
                common.append(component)
        diff = _layout_result({"layoutChecks": dict(rule, components=common)}, left, right)
        for issue in diff["issues"]:
            yield dict(issue, **labels)
        # A tolerated shift must not erase a measured movement between frames.
        if index:
            for component in common:
                key = None, component["id"]
                if key not in source[index-1] or key not in target[index-1]:
                    continue
                def delta(timeline):
                    return [b-a for a, b in zip(timeline[index-1][key]["bounds"], timeline[index][key]["bounds"])]
                if all("bounds" in frame[key] for frame in (left, right, source[index-1], target[index-1])):
                    if any(abs(a-b) > rule.get("tolerancePx", 0) for a,b in zip(delta(source), delta(target))):
                        yield dict(_label(component, "component"), kind="movement", **labels)
