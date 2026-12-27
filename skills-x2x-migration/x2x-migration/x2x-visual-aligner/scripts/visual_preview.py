#!/usr/bin/env python3
"""用同一场景的参考帧和当前候选帧定位局部差异。只向标准输出提供诊断。"""

import argparse
from hashlib import sha256
import json
from math import ceil, floor, isfinite
from pathlib import Path
import re
import sys


DISPLAY_FIELDS = {"text", "label", "role", "type", "value", "color", "backgroundColor",
                  "fontSize", "fontWeight", "padding", "margin", "style", "resourceSha256"}


def check_context(context):
    from governance import require, text
    from interaction_coverage import validate

    for key in ("caseId", "state", "locale", "theme"):
        text(context[key], key)
    require(re.fullmatch("[a-f0-9]{64}", context["inputSha256"]), "invalid input digest")
    validate({"viewport": context["viewport"]})
    scroll = context["scroll"]
    require(isinstance(scroll, list) and len(scroll) == 2 and
            all(type(n) in (int, float) and isfinite(n) for n in scroll), "invalid scroll offset")
    for key in ("density", "fontScale"):
        n = context[key]
        require(type(n) in (int, float) and isfinite(n) and n > 0, "invalid scale")


def frame(path, side, plan, build, used, capture=None):
    from governance import local, require, same, strict_json, text
    from migration_geometry import viewport_identity

    content = path.read_bytes()
    signature = sha256(content).hexdigest()
    if side == "source":
        require(signature == plan["sourceFrameSha256"], "reference frame changed")
    manifest = strict_json(content)
    require(manifest["side"] == side and manifest["stable"] is True, "unexpected or unstable frame")
    def context(value):
        return dict(value, viewport=viewport_identity(value["viewport"]))
    require(same(context(plan["context"]), context(manifest["context"])), "incomparable frame context")
    require(re.fullmatch("[a-f0-9]{64}", build) and build == manifest["buildSha256"],
            "unexpected build")
    if side == "target":
        require(text(capture, "target capture") == manifest["captureId"], "stale candidate capture")
    for field in ("runId", "captureId"):
        claim = field, text(manifest[field], field)
        require(claim not in used, "reused " + field)
        used.add(claim)

    def read(name):
        ref = manifest[name]
        require(ref["captureId"] == manifest["captureId"], "mixed capture")
        try:
            media = local(path.parent, ref["path"])
        except ValueError:
            raise ValueError("invalid frame artifact path") from None
        require(media.is_file(), "missing " + name)
        stat = media.stat()
        identity = stat.st_dev, stat.st_ino
        require(identity not in used, "reused frame artifact")
        used.add(identity)
        raw = media.read_bytes()
        require(sha256(raw).hexdigest() == ref["sha256"], "modified " + name)
        return raw

    tree = strict_json(read("tree"))
    import app_content
    import image_evidence

    viewport = plan["context"]["viewport"]
    spec = {"visualChecks": plan.get("visualChecks", {})}
    app_content.validate(spec)
    raw = read("screenshot")
    space = app_content.verify(spec, side, manifest, viewport, {"screenshot": manifest["screenshot"]["sha256"]})
    image_evidence.image_format(raw, app_content.raw_viewport(spec, side, viewport), require_pixels=True)
    return signature, tree, app_content.frame(raw, space), dict(images={"screenshot": raw}, space=space)


def pixels(diff):
    count = diff.width * diff.height
    changed = count - diff.histogram()[0]
    return dict(changed=changed, total=count, ratio=changed / count, maxDelta=diff.getextrema()[1])


def component(left, right, diff, required):
    """Measure the union of original and candidate bounds in physical pixels."""
    from governance import same
    import geometry_contract as geo

    result = dict(source=left["path"], target=right["path"])
    a, b = left["attrs"], right["attrs"]
    if left["private"] or right["private"] or left["obscured"] or right["obscured"]:
        return dict(result, gap="unreadable-component")
    if not left["box"] or not right["box"]:
        return dict(result, gap="missing-bounds")
    fields = (DISPLAY_FIELDS & (a.keys() | b.keys())) | set(required)
    missing = sorted(fields - (a.keys() & b.keys()))
    if missing:
        result.update(gap="missing-attributes", missing=missing)
    elif any(node[key] is None for key in required for node in (a, b)):
        result.update(gap="empty-required-attribute")
    elif "resourceSha256" in fields and any(not isinstance(node["resourceSha256"], str)
            or not re.fullmatch("[a-f0-9]{64}", node["resourceSha256"]) for node in (a, b)):
        result.update(gap="invalid-resource-digest")
    changed = sorted(k for k in fields - set(missing) if not same(a[k], b[k]))
    delta = [y - x for x, y in zip(left["edges"], right["edges"])]
    region = [floor(min(x, y)) if i < 2 else ceil(max(x, y))
              for i, (x, y) in enumerate(zip(left["box"], right["box"]))]
    metrics = pixels(diff.crop(region))
    return dict(result, region=geo.xywh(region, "ltrb"), rectFormat="xywh", unit="px",
                deltaPx=delta, changedAttributes=changed, pixels=metrics,
                different=bool(any(delta) or changed or metrics["changed"]))


def locate(nodes, selector, mapping):
    """Never select a repeated row by its display position."""
    from governance import text

    identifier = text(selector["id"], "component id")
    key = text(selector["itemKey"], "item key") if "itemKey" in selector else None
    hits = [n for n in nodes if n["id"] == mapping.get(identifier, identifier)
            and (key is None or n["item"] == key)]
    return hits[0] if len(hits) == 1 else None


def neighbors(nodes, selected):
    parent = selected["path"].rpartition("/")[0]
    siblings = [n for n in nodes if n["path"].rpartition("/")[0] == parent]
    index = siblings.index(selected)
    return (siblings[index - 1] if index else None,
            siblings[index + 1] if index + 1 < len(siblings) else None)


def inspect(plan, trees, diff, spaces):
    from collections import Counter
    from governance import require
    from interaction_coverage import compare, validate, visible_nodes

    viewport = plan["context"]["viewport"]
    mapping = plan.get("idMap", {})
    validate(dict(idMap=mapping, viewport=viewport))
    source, target = [list(visible_nodes(t, viewport, capture_space=cs)) for t, cs in zip(trees, spaces)]

    def mapped_key(node):
        return node["item"], mapping.get(node["id"], node["id"])

    # An explicit rename may collide with a different component retaining its ID.
    claims = Counter(map(mapped_key, source))
    available = Counter((n["item"], n["id"]) for n in target)

    def unique_pair(a, b):
        if not a or not b or not a["id"]:
            return False
        identity = mapped_key(a)
        return identity == (b["item"], b["id"]) and claims[identity] == available[identity] == 1

    def pair(selector):
        a = locate(source, selector, {})
        b = locate(target, selector, mapping)
        if unique_pair(a, b):
            return a, b

    anchor = pair(plan["anchor"])
    require(set(plan["anchor"]) <= {"id", "itemKey"}, "invalid anchor selector")
    require(anchor and not any(n["private"] or n["obscured"] for n in anchor),
            "missing or ambiguous state anchor")
    selected = plan["components"]
    require(isinstance(selected, list) and selected, "select at least one component")
    details, seen = [], set()
    for index, selector in enumerate(selected):
        require(set(selector) <= {"id", "itemKey", "attributes"}, "invalid component selector")
        fields = selector.get("attributes", [])
        require(isinstance(fields, list) and set(fields) <= DISPLAY_FIELDS, "invalid display fields")
        match = pair(selector)
        if not match:
            details.append(dict(index=index, gap="missing-or-ambiguous-component"))
            continue
        a, b = match
        require(all(node is not fixed for node, fixed in zip(match, anchor)), "use a separate state anchor")
        require(all((side, node["path"]) not in seen for side, node in enumerate(match)),
                "duplicate component pairing")
        seen.update((side, node["path"]) for side, node in enumerate(match))
        details.append(dict(component(a, b, diff, fields), index=index))
        adjacent = zip(neighbors(source, a), neighbors(target, b))
        for direction, (u, v) in zip(("previous", "next"), adjacent):
            if not u and not v:
                continue
            if not unique_pair(u, v):
                row = dict(gap="neighbor-identity")
            else:
                row = component(u, v, diff, [])
            details.append(dict(row, neighborOf=index, direction=direction))
    interactions = compare(*trees, dict(viewport=viewport, idMap=plan.get("interactionIdMap", {})))
    return details, interactions


def preview(args):
    from PIL import ImageChops
    from governance import digest, strict_json

    plan = strict_json(args.plan.read_bytes())
    check_context(plan["context"])
    used = set()
    left, source, a, original = frame(args.source, "source", plan, plan["sourceBuildSha256"], used)
    right, target, b, candidate = frame(args.target, "target", plan, args.target_build, used, args.target_capture)
    red, green, blue, alpha = ImageChops.difference(a, b).split()
    maximum = ImageChops.lighter
    diff = maximum(maximum(red, green), maximum(blue, alpha))
    import geometry_contract as geo
    box = diff.getbbox()
    screen = dict(pixels(diff), region=geo.xywh(box, "ltrb") if box else None, rectFormat="xywh", unit="px")
    rows, interactions = inspect(plan, (source, target), diff, (original["space"], candidate["space"]))
    incomplete = any("gap" in row for row in rows) or interactions["status"] == "BLOCKED"
    different = (screen["changed"] or any(row.get("different") for row in rows)
                 or interactions["summary"]["failed"])
    extra = {}
    if "acceptanceGoals" in plan:
        import acceptance_goals
        import fidelity_checks
        spec = dict(acceptanceGoals=plan["acceptanceGoals"], viewport=plan["context"]["viewport"],
                    visualChecks=plan.get("visualChecks", {}))
        if spec["visualChecks"].get("frames"):
            raise ValueError("single preview cannot measure video frames")
        if "layoutChecks" in plan:
            spec["layoutChecks"] = plan["layoutChecks"]
        fidelity_checks.validate(spec)
        sides = []
        for side, tree, image in (("source", source, original), ("target", target, candidate)):
            layout = {k: spec[k] for k in ("layoutChecks", "viewport") if k in spec}
            sample = fidelity_checks.observe(None, layout, side, {}, tree, spec["viewport"])
            sides.append(dict(sample, visualChecks=image))
        comparison = fidelity_checks.compare(spec, *sides)
        extra["goals"] = acceptance_goals.collect(comparison)
        different = different or any(r["status"] != "PASS" for r in comparison.values())
    return dict(**extra, status="INCOMPLETE" if incomplete else "DIFFERENCES" if different else "NO_DIFFERENCES",
                planSha256=digest(plan), sourceFrameSha256=left, targetFrameSha256=right,
                screen=screen, components=rows, interactions=interactions)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    default = Path(__file__).resolve().parent.parent.parent / "x2x-migration-orchestrator"
    parser.add_argument("--entry", type=Path, default=default, help="installed orchestrator directory")
    for flag in ("plan", "source", "target"):
        parser.add_argument("--" + flag, type=Path, required=True)
    parser.add_argument("--target-build", required=True, help="expected build digest")
    parser.add_argument("--target-capture", required=True, help="fresh host capture id")
    args = parser.parse_args()
    try:
        scripts = args.entry.resolve() / "scripts"
        if not all((scripts / name).is_file() for name in
                   ("governance.py", "geometry_contract.py", "migration_geometry.py", "interaction_coverage.py", "image_evidence.py", "app_content.py")):
            raise ValueError("locate the installed orchestrator with --entry")
        sys.path.insert(0, str(scripts))
        report = preview(args)
    except ImportError:
        report = dict(status="INCOMPLETE", reason="install Pillow and locate the orchestrator with --entry")
    except (OSError, KeyError, TypeError, ValueError, OverflowError, AttributeError, RuntimeError) as exc:
        report = dict(status="INCOMPLETE", reason=str(exc) if type(exc) is ValueError else "invalid preview evidence")
    print(json.dumps(dict(report, diagnosticOnly=True, formal=False), ensure_ascii=False))
    return 2 if report["status"] == "INCOMPLETE" else 0


if __name__ == "__main__":
    raise SystemExit(main())
