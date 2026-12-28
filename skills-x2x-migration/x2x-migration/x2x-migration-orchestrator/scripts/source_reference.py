"""Compare independent source runs using the earlier path and its visual tolerances."""

import tempfile
from pathlib import Path

import acceptance_goals
import fidelity_checks
import metric_policy
import app_content
from migration_geometry import viewport_identity
import source_sampling
import governance as gov
from image_evidence import pixels


def sample_count(cfg):
    count = cfg.get("policy", {}).get("sourceSamples", 1)
    gov.require(type(count) is int and count >= 1, "invalid sourceSamples")
    return count


def witness(root, ref, values, hits, semantics, build):
    """Compare independent source observations without paths, clock origins or OS chrome."""
    content = {}
    for key, image in ref.get("images", {}).items():
        data = gov.artifact(root, image).read_bytes()
        if "visualChecks" in ref:
            content[key] = app_content.digest(data, ref.get("space"))
        else:
            content[key] = image["sha256"]
    return dict(channels=values, build=build, facts=gov.digest([hits, semantics]),
                content=gov.digest(content), frameDigests=content,
                structure=gov.digest({k: v for k, v in ref.items() if k not in ("images", "timings", "availableTimings")}),
                timing=gov.digest(ref.get("timings", {})),
                optionalTimings=ref.get("availableTimings", {}))


def pin_evaluation_timing(stamp, policy, spec):
    """A required step duration must be stable even when the native goal set omits it."""
    options = policy.get("evaluation", {})
    if not isinstance(options, dict) or options.get("mode") != "optimize":
        return
    ids = {spec["id"], spec.get("plannedCaseId", spec["id"])}
    required = {g.get("stepId", g.get("step")) for g in options.get("goals", [])
                if g.get("caseId") in ids and g.get("metric") == "checkpointDeltaMs"}
    if required:
        observed = stamp["optionalTimings"]
        gov.require(required <= observed.keys(), "missing required evaluation timing")
        stamp["evaluationTiming"] = {step: observed[step] for step in sorted(required)}


def instability(first, current):
    return sorted(k for k in first if k not in ("optionalTimings", "frameDigests")
                  and not gov.same(first[k], current.get(k)))


def drift_details(first, current, changes):
    """Localize a rejected replica without exposing pixels, commands or business data."""
    def changed(field):
        a, b = first.get(field, {}), current.get(field, {})
        return sorted(k for k in a.keys() | b.keys() if a.get(k) != b.get(k))

    result = {}
    if "signals" in changes:
        for group in ("facts", "effects"):
            old = first.get("signals", {}).get(group, {})
            new = current.get("signals", {}).get(group, {})
            result[group] = sorted(k for k in old.keys() | new.keys() if old.get(k) != new.get(k))
    if "content" in changes:
        result["frames"] = changed("frameDigests")
    if "evaluationTiming" in changes:
        result["steps"] = [dict(stepId=k, firstMs=first["evaluationTiming"].get(k),
                                currentMs=current["evaluationTiming"].get(k)) for k in changed("evaluationTiming")]
    return result


def seal_timings(ref, witnesses):
    """Never promote an arbitrary replica's optional duration into a future timing baseline."""
    samples = [w.get("optionalTimings", {}) for w in witnesses]
    keys = {key for sample in samples for key in sample}
    uncertain = {key for key in keys if len({s.get(key) for s in samples}) > 1}
    if uncertain:
        ref["unstableTimings"] = sorted(uncertain | set(ref.get("unstableTimings", [])))


def snapshot(spec, row, captures, measurement, *, inline=False, viewport=None):
    """Keep artifact references, never pixels, volatile execution IDs or recording timestamps."""
    ref = {}
    viewport = viewport_identity(viewport)
    if captures:
        ref["viewport"] = viewport
    for key in ("screenshot", "after"):
        if key in captures:
            path = row["observations"][key] if inline else row[key]["path"]
            ref.setdefault("images", {})[key] = dict(path=path, sha256=captures[key])
    if "visualChecks" in spec:
        ref["visualChecks"] = spec["visualChecks"]
        if measurement.get("visualChecks", {}).get("space"):
            ref["space"] = measurement["visualChecks"]["space"]
        for frame in row.get("visualFrames", []):
            ref["images"][frame["id"]] = frame["image"]
    if "video" in captures and not spec.get("visualChecks", {}).get("frames"):
        ref["unsampledVideo"] = captures["video"]
    if "sourceNoise" in spec.get("visualChecks", {}):
        ref["sourceTree"] = measurement["sourceTree"]
    if "collections" in measurement:
        ref["collections"] = measurement["collections"]
    if "layoutChecks" in measurement:
        ref.update(viewport=viewport, layoutChecks=spec["layoutChecks"],
                   layout=[[step, name, dict(value, parents=list(value["parents"]))]
                           for (step, name), value in measurement["layoutChecks"].items()])
    if spec.get("acceptanceGoals"):
        ref["goals"] = spec["acceptanceGoals"]
    if "timings" in measurement:
        ref["timings"] = measurement["timings"]
    if "actionChecks" in spec:
        if available := acceptance_goals.timings(spec, row, available=True):
            ref["availableTimings"] = available
        ref["steps"] = [gov.digest(frame["tree"]) for frame in row["actionEvidence"]["frames"]]
    return ref


def _images(folder, ref, keys):
    return {key: gov.artifact(folder, ref["images"][key]).read_bytes() for key in keys}


def _layout(ref):
    return {(step, name): row for step, name, row in ref["layout"]}


def inherit(previous, current, old_root, new_root):
    """Keep first measurements for old checks so tolerance cannot accumulate across runs.

    Only the reference index is extended. Raw observations stay local to their own execution.
    """
    issues = differences(previous, current, old_root, new_root)
    if issues:
        return issues
    if "availableTimings" in previous:
        current.setdefault("availableTimings", {}).update(previous["availableTimings"])
    if "unstableTimings" in previous:
        current["unstableTimings"] = sorted(set(previous["unstableTimings"]) | set(current.get("unstableTimings", [])))
    if "layout" in previous:
        original = _layout(previous)
        for component in current["layout"]:
            key = tuple(component[:2])
            if key in original:
                fields = {**component[2]["attributes"], **original[key]["attributes"]}
                component[2] = dict(original[key], attributes=fields)
    if "visualChecks" in previous:
        for key, ref in previous["images"].items():
            if current["images"][key]["sha256"] == ref["sha256"]:
                continue
            # Keep the child independently auditable after archiving the parent.
            data = gov.artifact(old_root, ref).read_bytes()
            with tempfile.NamedTemporaryFile(dir=new_root, prefix="reference-", delete=False) as file:
                file.write(data)
                name = Path(file.name)
            gov.require(gov.sha(name) == ref["sha256"], "source reference changed during copy")
            current["images"][key] = dict(path=name.name, sha256=ref["sha256"])
    return []


def _pixel_drift(goals, previous, current, left, right):
    """Inspect raw content only on the named frame. A new region must not rescope other frames."""
    bounds = {r["id"]: app_content.pixel_bounds(r) for ref in (current, previous)
              for r in ref.get("visualChecks", {}).get("regions", [])}
    frames = {}
    for goal in goals:
        if goal["dimension"] != "UI" or goal["frame"] not in left:
            continue
        key = goal["frame"]
        if key not in frames:
            frames[key] = tuple(app_content.frame(data[key], previous.get("space")) for data in (left, right))
        a, b = frames[key]
        if "region" in goal:
            box = bounds[goal["region"]]
            a, b = a.crop(box), b.crop(box)
        if a.tobytes() != b.tobytes():
            return True
    return False


def differences(previous, current, old_root, new_root):
    """Bind every comparable goal to the original source before extending the reference."""
    # A target tolerance cannot authorize movement of its own source reference.
    prior_noise = previous.get("visualChecks", {}).get("sourceNoise")
    if prior_noise and not gov.same(prior_noise, current.get("visualChecks", {}).get("sourceNoise")):
        return ["sourceNoise"]
    fixed = previous.get("goals", [])
    issues = []
    if any(not gov.same(series, current.get("collections", {}).get(key))
           for key, series in previous.get("collections", {}).items()):
        issues.append("collections")
    if fixed and not metric_policy.retains(fixed, current.get("goals", [])):
        issues.append("goals")
    # Newly declared selectors on existing evidence must also agree before live comparisons.
    goals = current.get("goals", []) if not issues else fixed
    timings = dict(previous.get("timings", {}))
    for key, duration in previous.get("availableTimings", {}).items():
        if key in current.get("timings", {}):
            timings.setdefault(key, duration)
    if (set(previous.get("unstableTimings", ())) & current.get("timings", {}).keys()
            or any(current.get("timings", {}).get(k) != value for k, value in timings.items())):
        issues.append("timings")
    for key, normalize in (("viewport", viewport_identity), ("space", app_content.normalize_space)):
        if key in previous:
            old, new = previous[key], current.get(key)
            if not gov.same(old, new) and (old is None or new is None or not gov.same(normalize(old), normalize(new))):
                issues.append(key)
    for key in ("steps", "sourceTree"):
        if key in previous and not gov.same(previous[key], current.get(key)):
            issues.append(key)
    if "layout" in previous and "viewport" not in issues:
        left = _layout(previous)
        right = _layout(current) if "layout" in current else {}
        if not left.keys() <= right.keys():
            issues.append("layout")
        else:
            viewport = previous["viewport"]
            # The complete step trees above already bind transition evidence.
            rule = {k: v for k, v in previous["layoutChecks"].items() if k not in ("transitions", "identityLinks", "collections")}
            layout_goals = [dict(g, threshold=0, operator="<=") for g in goals if g["dimension"] == "DOM" and "phase" not in g
                            and (g.get("step"), g["component"]) in left]
            result = fidelity_checks.compare({"layoutChecks": rule, "acceptanceGoals": layout_goals}, dict(layoutChecks=left, viewport=viewport),
                                             dict(layoutChecks=right, viewport=viewport))
            if result["layoutChecks"]["status"] != "PASS":
                issues.append("layout")
    keys = previous.get("images", {})
    if keys and not keys.keys() <= current.get("images", {}).keys():
        issues.append("missing-frame")
    elif keys and any(keys[k]["sha256"] != current["images"][k]["sha256"] for k in keys):
        left, right = _images(old_root, previous, keys), _images(new_root, current, keys)
        if "visualChecks" in previous:
            rule = previous["visualChecks"]
            spec = dict(visualChecks=rule, actions=["after"] if "after" in keys else [])
            # Both recordings have already met the step and time constraints independently.
            samples = {f["id"]: f["offsetMs"] for f in rule.get("frames", [])}
            verdict = fidelity_checks.compare(spec, *[dict(visualChecks=dict(images=data, samples=samples, space=previous.get("space")))
                                                     for data in (left, right)])
            # A loose target tolerance must never absorb source changes outside the approved area.
            if prior_noise and "space" not in issues and "viewport" not in issues:
                replicas = []
                source_sampling.compare(replicas, old_root, previous, [], {})
                if source_sampling.compare(replicas, new_root, dict(current, images={k: current["images"][k] for k in keys}), [], {}):
                    issues.append("sourceNoise")
            if verdict["visualChecks"]["status"] != "PASS" or _pixel_drift(goals, previous, current, left, right):
                issues.append("visual")
        else:
            for key in keys:
                if left[key] == right[key]:
                    continue
                a, b = pixels(left[key]), pixels(right[key])
                if a.size != b.size or a.tobytes() != b.tobytes():
                    issues.append(key)
    if ("unsampledVideo" in previous and not current.get("visualChecks", {}).get("frames")
            and previous["unsampledVideo"] != current.get("unsampledVideo")):
        issues.append("needs-video-samples")
    return issues
