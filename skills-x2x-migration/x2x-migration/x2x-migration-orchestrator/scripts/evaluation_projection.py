"""Freeze source obligations and project native observations into portable, per-end evidence."""
from copy import deepcopy
import hashlib
import json
from pathlib import Path
import re
import shutil

import app_content
import case_quality
import field_checks
import eval_handoff
import geometry_contract as geo
import governance as gov
import handoff_rules as rules
import image_evidence
from interaction_coverage import visible_nodes
import metric_contract as mc
import metric_plan
import evidence as native_evidence
from migration_geometry import viewport_size


_SIDES = ("source", "target")
_BINDINGS = ("runId", "verificationId", "caseId", "buildSha256", "inputSha256")


def state_name(spec):
    name = gov.text(spec.get("id"), "case id")
    return name if re.fullmatch(r"[\w-][\w.:-]*", name) else "case-" + gov.digest(name)


def _plan(spec):
    return dict(state=state_name(spec), actionTimeline=eval_handoff.to_eval_timeline(spec) or {})


def step_ids(spec):
    return [step["stepId"] for step in _plan(spec)["actionTimeline"].get("steps", [])]


def _identity(name, item=None):
    gov.text(name, "component")
    if item is not None:
        return "item:" + gov.digest([name, gov.text(item, "itemKey")])
    return "node:" + gov.digest(name) if name.startswith(("item:", "node:")) else name


def _components(spec, goal):
    name = goal.get("component")
    mapped = [c for c in spec.get("layoutChecks", {}).get("components", []) if c["id"] == name]
    if not mapped:
        mapping = spec.get("interactionCoverage", {}).get("idMap", {})
        other = goal.get("targetComponent", mapping.get(name, name))
        gov.require(mapping.get(name, other) == other, "conflicting target component")
        key = goal.pop("itemKey", None)
        goal.update(component=_identity(name, key), targetComponent=_identity(other, key))
        return
    step = goal.get("stepId")
    mapped = [c for c in mapped if c.get("step") == step]
    gov.require(not spec.get("actions") or step or goal.get("frame") == "after",
                "final component unavailable in initial DOM")
    gov.require(len(mapped) == 1 and all(len(mapped[0][s]) == 1 for s in _SIDES),
                "ambiguous component or unsupported checkpoint")
    component = mapped[0]
    for side, field in zip(_SIDES, ("component", "targetComponent")):
        member = component[side][0]
        gov.require(side != "target" or goal.get(field, member["id"]) == member["id"],
                    "conflicting target component")
        goal[field] = _identity(member["id"], member.get("itemKey"))


def _resolve(spec, item, raw):
    gov.require(isinstance(raw, dict) and raw.get("state", item["state"]) == item["state"],
                "unplanned metric state")
    goal = dict(raw, state=item["state"])
    name = mc.canonical(goal.get("metric"))
    scope = mc.METRICS[name]["scope"]
    if scope == "frame/region":
        limits = spec.get("visualChecks", {})
        if isinstance(goal.get("region"), str):
            regions = [r for r in limits.get("regions", []) if r["id"] == goal["region"]]
            gov.require(len(regions) == 1, "unplanned visual region")
            goal["region"] = geo.xywh(app_content.pixel_bounds(regions[0]), "ltrb", pixels=True)
            limits = {**limits, **regions[0]}
        if name != "maxDelta":
            goal.setdefault("deltaThreshold", limits.get("deltaThreshold", 0))
    elif scope in ("step", "component") and "step" in goal:
        gov.require("stepId" not in goal, "conflicting step selectors")
        goal["stepId"] = goal.pop("step")
    if scope == "component":
        _components(spec, goal)
    key, = metric_plan.resolve_rules({item["state"]: item}, [goal], mc.thresholds({}))
    return key, goal


def _explicit(spec, item, goals):
    result = {}
    for raw in goals:
        key, goal = _resolve(spec, item, raw)
        gov.require(key not in result, "duplicate metric selector")
        result[key] = goal
    return result


def resolve_goals(spec, goals):
    """Return only explicitly requested obligations, bound to this source case."""
    return list(_explicit(spec, _plan(spec), goals).values())


def _defaults(spec, item, available):
    yield dict(metric="pixelmatch.ratio")
    if available & {"tree", "beforeTree"}:
        yield dict(metric="boundsMatchRatio")
    for step in item["actionTimeline"].get("steps", []):
        yield dict(metric="stepEffect", stepId=step["stepId"])
    if "visualChecks" in spec:
        visual = spec["visualChecks"]
        for frame in ("screenshot", "after"):
            if frame == "after" and not (spec.get("actions") or "after" in spec.get("channels", [])):
                continue
            for region in [{}, *visual.get("regions", [])]:
                limits = {**visual, **region}
                goal = dict(metric="changedPixelRatio", frame=frame, threshold=limits.get("maxChangedPixelRatio", 0))
                if region:
                    goal["region"] = region["id"]
                yield goal


def _native(spec, item, capabilities, available):
    """Provider-specific goals, grouped components and video samples remain native obligations."""
    mapped, native_only = {}, []
    for native in spec.get("acceptanceGoals", []):
        try:
            gov.require("provider" not in native and "phase" not in native, "native measurement")
            goal = {k: native[k] for k in ("metric", "dimension", "unit", "operator", "threshold",
                                           "frame", "component", "step", "region") if k in native}
            if "component" in goal and spec.get("actions") and "step" not in goal:
                gov.require("after" in available, "missing final frame")
                goal["frame"] = "after"
            key, rule = _resolve(spec, item, goal)
            gov.require(metric_plan.supports_selector(rule, capabilities), "unsupported native selector")
            mapped[key] = rule
        except ValueError:
            native_only.append(native["id"])
    return mapped, native_only


def obligations(spec, goals, *, capabilities=None, single=True):
    """Resolve explicit, automatically projected and native-only goals on the same source plan."""
    item = _plan(spec)
    explicit = _explicit(spec, item, goals)
    available = native_channels(spec, single=single)
    native, native_only = _native(spec, item, metric_plan.SELECTORS if capabilities is None else capabilities,
                                  available)
    result = dict(explicit)
    for key, goal in native.items():
        result.setdefault(key, goal)
    for raw in _defaults(spec, item, available):
        key, goal = _resolve(spec, item, raw)
        result.setdefault(key, goal)
    return list(explicit.values()), list(result.values()), native_only


def plan_goals(spec, goals):
    return obligations(spec, goals)[1]


def native_channels(spec, *, single):
    """Use the host's verified media set. Slice business observations are not media references."""
    available = native_evidence.media_channels(spec)
    available.update(native_evidence.tree_names(spec, {"tree", "beforeTree", "afterTree"}))
    if single:
        available.update((native_evidence.MEDIA_FILES | {"tree"}).intersection(spec.get("channels", [])))
    if spec.get("actionChecks"):
        available.add("captureReceipt")
    return available


def _raw(root, row, paths, inline, available):
    """Resolve references under the native end root before creating any derived artifacts."""
    values = row["observations"] if inline else row
    for key in ("screenshot", "after", "video"):
        if key in available and key in values:
            paths[key] = (rules.artifact_path(root, values[key]) if inline else gov.artifact(root, values[key]))
    gov.require("screenshot" in paths, "missing screenshot")
    trees = {}
    for key in ("tree", "beforeTree", "afterTree"):
        owner = values if key == "tree" else row
        if key in available and key in owner:
            if inline:
                trees[key] = owner[key]
            else:
                paths[key] = gov.artifact(root, owner[key])
                trees[key] = gov.read(paths[key])
    if "executionReceipt" in row:
        paths["executionReceipt"] = gov.artifact(root, row["executionReceipt"])
    raw = {k: gov.sha(path) for k, path in paths.items()}
    if inline:
        raw.update({k: gov.digest(tree) for k, tree in trees.items()})
    execution = gov.read(paths["executionReceipt"]) if "executionReceipt" in paths else {}
    for name, value in execution.get("captures", {}).items():
        gov.require(raw.get(name) == value, "execution capture mismatch")
    return raw, trees, execution


def _binding(spec, side, row, execution, supplied, single):
    binding = dict(supplied)
    gov.require(binding.keys() <= set(_BINDINGS), "unknown execution binding")
    gov.require(not single or row.get("id", spec["id"]) == spec["id"], "wrong case")
    case_quality.observation(spec, row)
    gov.require(row.get("stable", True) is True, "unstable capture")
    if "consumedInput" in row:
        gov.require(gov.same(spec["input"], row["consumedInput"]), "wrong execution input")
    gov.require(gov.same(row.get("actions", spec.get("actions", [])), spec.get("actions", [])), "wrong actions")
    contexts = [row, execution, row.get("actionEvidence", {}), row.get("buildContext", {}),
                row.get("behaviorEvidence", {}), row.get("fieldContext", {})]
    for part in (row.get("evidence"), execution.get("evidence")):
        if isinstance(part, dict) and "videoTimeline" in part:
            contexts.append(part)
    for part in contexts:
        gov.require(isinstance(part, dict) and part.get("side", side) == part.get("end", side) == side,
                    "wrong execution side")
        for key in _BINDINGS:
            if key in part:
                gov.require(binding.setdefault(key, part[key]) == part[key], "inconsistent " + key)
    build = row.get("build")
    if isinstance(build, dict) and "sha256" in build:
        gov.require(binding.setdefault("buildSha256", build["sha256"]) == build["sha256"], "wrong build digest")
    gov.require(binding.get("caseId", spec["id"]) == spec["id"], "wrong execution case")
    if "inputSha256" in binding:
        gov.require(binding["inputSha256"] == gov.digest(spec["input"]), "wrong execution input digest")
    if "installedSha256" in execution:
        gov.require(execution["installedSha256"] == binding.get("buildSha256"), "wrong installed build")
    return binding


def _capture_space(spec, side, row, raw, size):
    viewports = [viewport_size(owner["viewport"]) for owner in
                 (spec, spec.get("interactionCoverage", {}), row) if "viewport" in owner]
    space = eval_handoff.to_eval_capture_space(row.get("captureSpace"), viewport=size)
    gov.require(space["artifactViewport"] == size and all(v == space["contentViewport"] for v in viewports),
                "inconsistent capture viewport")
    expected = app_content.geometry(spec, side, space["contentViewport"])
    if expected:
        gov.require(all(space[k] == v for k, v in expected.items()) and space.get("stable") is True
                    and space.get("source") == "runtime-window", "unverified app content geometry")
    gov.require(space.get("stable", True) is True, "unstable capture space")
    captures = space.get("captures", {})
    for key in ("screenshot", "after", "video"):
        if key in captures or expected and key in raw:
            gov.require(key in raw and raw[key] == captures.get(key), "wrong capture digest: " + key)
    # Derived PNGs can have a different digest. Keep original digests separately.
    return geo.capture_space(space["rawViewport"], space["contentBounds"], mode=space["mode"],
                             status_bar_px=space["statusBarPx"], pre_cropped=space["preCropped"])


def _endpoints(spec, row, trees, single):
    tree, before, after = (trees.get(k) for k in ("tree", "beforeTree", "afterTree"))
    if not spec.get("actions"):
        return tree if tree is not None else before, after
    if single and row.get("snapshotBefore", False):
        gov.require(before is None or gov.same(before, tree), "conflicting initial DOM")
        before = tree
    else:
        gov.require(after is None or tree is None or gov.same(after, tree), "conflicting final DOM")
        after = tree if after is None else after
    frames = row.get("actionEvidence", {}).get("frames", []) if spec.get("actionChecks") else []
    if frames:
        gov.require(len(frames) == len(spec["actions"]) + 1, "missing action frames")
        first, last = frames[0].get("tree"), frames[-1].get("tree")
        gov.require((before is None or gov.same(first, before)) and (after is None or gov.same(last, after)),
                    "action endpoint mismatch")
        before, after = first, last
    return before, after


def _dom(tree, space, name):
    size = space["contentViewport"]
    nodes = []
    for item in visible_nodes(tree, size, public_only=True, capture_space=space):
        if not item["box"]:
            continue
        attrs = item["attrs"]
        bounds = geo.xywh(item["box"], "ltrb")
        node = dict(role=item["role"] or "container", text=str(attrs.get("text") or attrs.get("label") or ""),
                    clickable=item["flags"]["clickable"] is True, depth=item["path"].count("/"),
                    bounds=[v / extent for v, extent in zip(bounds, size * 2)])
        if list(item["edges"]) != list(item["box"]):
            # Partly visible nodes participate in visible layout but cannot attest native size/position.
            node["fullBoundsPx"] = geo.xywh(item["edges"], "ltrb")
        elif item["id"]:
            node["id"] = _identity(item["id"], item["item"])
        nodes.append(node)
    if nodes:
        return dict(version=1, stateId=name, viewport=size, rectFormat="xywh", unit="ratio", nodes=nodes,
                    coordinateSpace="app-content" if space["mode"] == "app-content" else "raw-screen",
                    capabilities=dict(text=any(n["text"] for n in nodes)))


def _video_windows(spec, row, execution):
    """Only observed, video-relative windows are usable. Planned delays never become observations."""
    windows = []
    for part in (row, execution):
        for record in (part, part.get("evidence")):
            if not isinstance(record, dict) or "videoTimeline" not in record:
                continue
            gov.require(record.get("timeUnit", "ms") == "ms" and record.get("clockOrigin", "video-start")
                        == "video-start", "invalid video timeline clock")
            current = record["videoTimeline"]
            gov.require(isinstance(current, list) and current and (not windows or gov.same(windows, current)),
                        "conflicting video timelines")
            windows = current
    if execution.get("events"):
        events = [e for e in execution["events"] if e.get("kind") == "action"]
        if events and all("startMs" in e and "endMs" in e for e in events):
            measured = eval_handoff.to_eval_timeline(spec, execution)
            if measured["clockOrigin"] == "video-start":
                keys = ("index", "stepId", "action", "startMs", "endMs")
                actual = [{k: step[k] for k in keys} for step in measured["steps"]]
                if windows:
                    gov.require(gov.same(actual, [{k: step[k] for k in keys} for step in windows]),
                                "conflicting video timelines")
                else:
                    windows = actual
    if windows:
        steps = _plan(spec)["actionTimeline"].get("steps", [])
        gov.require(len(windows) == len(steps), "incomplete video timeline")
        last = 0
        for step, entry in zip(steps, windows):
            start, stop = entry.get("startMs"), entry.get("endMs")
            gov.require(all(gov.same(entry.get(k), step[k]) for k in ("index", "stepId", "action"))
                        and entry.get("clockOrigin", "video-start") == "video-start"
                        and entry.get("timeUnit", "ms") == "ms"
                        and type(start) is int and type(stop) is int and last <= start < stop,
                        "unbound video action")
            last = stop
    return windows


def _presentations(receipt, row, root):
    """Keep the native and video clocks separate unless the recorder explicitly unified them."""
    if not row.get("visualFrames") or receipt.get("clockOrigin") != "video-start":
        return
    space = receipt["captureSpace"]
    crop = space if space["mode"] == "app-content" and not space["preCropped"] else None
    samples = []
    for sample in row["visualFrames"]:
        data = gov.artifact(root, sample["image"]).read_bytes()
        samples.append(dict(id=sample["id"], stepId=sample["step"], atMs=sample["at"],
                            videoSha256=sample["videoSha256"], rgbaSha256=app_content.digest(data, crop)))
    receipt["evidence"]["presentations"] = samples


def _step_fields(spec, side, row, space):
    """Expose only checkpoint assertion status. Do not treat a video change as a business outcome."""
    trace = row.get("actionEvidence", {})
    result = {}
    for check, action, step, before, after in zip(spec["actionChecks"], spec["actions"],
            trace.get("steps", []), trace.get("frames", []), trace.get("frames", [])[1:]):
        fields = check.get("after")
        if not fields:
            continue
        if (step.get("id") != check["id"] or step.get("executed") is not True
                or not gov.same(step.get("command", {}).get("action"), action)):
            continue
        verified = field_checks.verify(dict(fieldChecks=fields), side, after.get("tree"), before.get("tree"),
                                       viewport=space["contentViewport"])
        result[check["id"]] = dict(status=verified["status"], count=len(fields),
                                   beforeSha256=gov.digest(before["tree"]), afterSha256=gov.digest(after["tree"]))
    return result


def _actions(receipt, row, components):
    trace = row.get("actionEvidence")
    if not trace:
        return
    # Native traces have an execution-relative millisecond clock unless explicitly tagged.
    # Reconcile references by digest without sending the private checkpoint trees.
    origin = row.get("clockOrigin", trace.get("clockOrigin", "execution-start"))
    units = row.get("timeUnit", trace.get("timeUnit", "ms"))
    projected = deepcopy(trace)
    for i, frame in enumerate(projected.get("frames", [])):
        gov.require("componentLayout" not in frame, "reserved checkpoint projection")
        if "tree" not in frame:
            continue
        tree = frame.pop("tree")
        digest = gov.digest(tree)
        gov.require(frame.setdefault("treeSha256", digest) == digest, "checkpoint tree digest mismatch")
        step = projected["steps"][i - 1]["id"] if i else None
        if step in components:
            # Send just the requested public geometry. Never forward checkpoint text or private nodes.
            space = receipt["captureSpace"]
            dom = _dom(tree, space, receipt["state"]) or {}
            nodes = [dict(id=n["id"], bounds=n["bounds"]) for n in dom.get("nodes", [])
                     if n.get("id") in components[step]]
            frame["componentLayout"] = dict(stepId=step, treeSha256=digest, viewport=space["contentViewport"],
                                            unit="ratio", rectFormat="xywh", nodes=nodes)
    receipt.update(clockOrigin=origin, timeUnit=units, actionEvidence=projected)


def _source_steps(spec, receipt, page_checks=None):
    """Bind the source observation for each step, excluding transient run and frame IDs."""
    trace = receipt.get("actionEvidence", {})
    frames = trace.get("frames", [])
    windows = receipt.get("evidence", {}).get("videoTimeline", [])
    result = {}
    for i, (step, action) in enumerate(zip(step_ids(spec), spec.get("actions", []))):
        command = trace["steps"][i]["command"] if trace else dict(action=action)
        fields = {}
        if frames:
            endpoints = [frame.get("treeSha256") for frame in frames[i:i+2]]
            fields["captureReceipt"] = gov.digest([command, receipt["clockOrigin"], endpoints])
        if windows:
            fields["video"] = gov.digest([command, windows[i]["startMs"], windows[i]["endMs"]])
        if i == len(spec["actions"]) - 1 and (page_checks or {}).get("after"):
            # Freeze the identity check at collection, never infer extra constraints on re-open.
            fields = {key: gov.digest([value, page_checks["after"]]) for key, value in fields.items()}
        result[step] = fields
    return result


def _json(folder, name, data):
    with (folder / name).open("x", encoding="utf-8") as stream:
        json.dump(data, stream, ensure_ascii=False, sort_keys=True, allow_nan=False)
    return name


def _png(folder, key, path, digest):
    data = path.read_bytes()
    name = key + ".png"
    gov.require(hashlib.sha256(data).hexdigest() == digest, "changed capture: " + key)
    with (folder / name).open("xb") as stream:
        if image_evidence.image_format(data, require_pixels=True) == "png":
            stream.write(data)
        else:
            image_evidence.pixels(data).save(stream, format="PNG")
    return name


def _project_side(folder, item, spec, row, side, paths, original, binding, run_id, channels, single, components, root):
    raw, trees, execution = original
    files = item["artifacts"][side] = {}
    evidence = item["evidence"][side] = dict(nativeDigests=raw)
    if "consumedInput" in row:
        evidence["fixtureBound"] = True
    out = gov.local(folder, "ends/" + side)
    out.mkdir(parents=True, exist_ok=True)
    for key in ("screenshot", "after"):
        if key in paths:
            files[key] = _png(out, key, paths[key], raw[key])
    size = geo.verify_png(out / files["screenshot"])
    space = item["captureSpace"][side] = _capture_space(spec, side, row, raw, size)
    if "after" in files:
        geo.verify_png(out / files["after"], space)
    if side == "source" and space["mode"] == "app-content":
        evidence["contentDigests"] = app_content.content_digests(out, files, space)
    before, after = _endpoints(spec, row, trees, single)
    for key, source, suffix in (("dom", before, ""), ("afterDom", after, "#after")):
        if source is not None and (not suffix or "after" in files):
            doc = _dom(source, space, item["state"] + suffix)
            if doc:
                files[key] = _json(out, key + ".json", doc)
    receipt = dict(binding, state=item["state"], side=side, status="OBSERVED", captureSpace=space,
                   viewport=size, nativeDigests=raw)
    # An unbound diagnostic batch can attest files, not a native action execution.
    if "runId" in binding:
        if spec.get("actionChecks"):
            _actions(receipt, row, components)
            if fields := _step_fields(spec, side, row, space):
                evidence["stepFields"] = fields
    else:
        receipt["runId"] = run_id
    if "video" in paths and (channels is None or "video" in channels):
        with paths["video"].open("rb") as src, (out / "video.mp4").open("xb") as dst:
            shutil.copyfileobj(src, dst)
        gov.require(gov.sha(out / "video.mp4") == raw["video"], "changed video")
        files["video"] = "video.mp4"
        windows = _video_windows(spec, row, execution)
        if windows:
            receipt["evidence"] = dict(clockOrigin="video-start", timeUnit="ms", videoTimeline=windows)
            _presentations(receipt, row, root)
    if side == "source" and spec.get("actions"):
        evidence["stepBasis"] = _source_steps(spec, receipt, item.get("pageChecks"))
    receipt["captures"] = {k: gov.sha(out / name) for k, name in files.items()}
    files["captureReceipt"] = _json(out, "capture.json", receipt)
    if "runId" in binding:
        rules.check_bound_receipt(receipt, item["state"], side, binding)


def project(folder, spec, pair, base_dirs, *, run_id, goals, bindings, channels=None, single=True,
            capabilities=None, page_checks=None):
    """Project one paired case in a fresh evaluation folder, preserving native end ownership."""
    try:
        plan = _plan(spec)
        _, selectors, native_only = obligations(spec, goals, capabilities=capabilities, single=single)
        item = dict(state=plan["state"], unit="page", kind="page", captureSpace={}, artifacts={}, evidence={})
        if page_checks:
            item["pageChecks"] = page_checks
        if plan["actionTimeline"]:
            item["actionTimeline"] = plan["actionTimeline"]
        for field in ("stateBucket", "bucketReason", "fixtureId"):
            if field in spec:
                item[field] = spec[field]
        paths, original, resolved = {s: {} for s in _SIDES}, {}, {}
        available = native_channels(spec, single=single)
        for side in _SIDES:
            row = pair[side]
            original[side] = _raw(Path(base_dirs[side]).resolve(), row, paths[side], single, available)
            resolved[side] = _binding(spec, side, row, original[side][2], bindings.get(side, {}), single)
        rules.independent_files(paths)
        if any("runId" in binding for binding in resolved.values()):
            item["executionBindings"] = resolved
            if spec.get("actionChecks"):
                for step, action in zip(plan["actionTimeline"].get("steps", []), spec.get("actions", [])):
                    step["actionSha256"] = gov.digest(action)
        for side in _SIDES:
            components = {}
            field = "component" if side == "source" else "targetComponent"
            for goal in selectors:
                if "stepId" in goal and field in goal:
                    components.setdefault(goal["stepId"], set()).add(goal[field])
            _project_side(Path(folder), item, spec, pair[side], side, paths[side], original[side],
                          resolved[side], run_id, channels, single, components, Path(base_dirs[side]).resolve())
        rules.check_execution_bindings(item, {})
        item["evidence"]["source"]["nativeOnlyGoals"] = native_only
        return item
    except (KeyError, TypeError, AttributeError, OSError, IndexError) as exc:
        raise ValueError("invalid evaluation evidence: " + str(exc)) from exc
