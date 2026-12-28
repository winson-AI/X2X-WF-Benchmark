"""Bound source-only rendering variation without masking any acceptance pixels."""
import governance as gov
import app_content
import geometry_contract as geo
from migration_geometry import viewport_identity, viewport_size


def validate(spec, viewport):
    rule = spec["visualChecks"]
    if "sourceNoise" not in rule:
        return
    policy = rule["sourceNoise"]
    gov.require(isinstance(policy, dict) and policy.keys() - {"rectFormat", "unit", "coordinateSpace"}
                == {"bounds", "reason", "maxPixels", "maxDelta"}
                and viewport and "layoutChecks" in spec and "executionChecks" in spec,
                "source noise requires frozen viewport, DOM and execution evidence")
    gov.text(policy["reason"], "source noise justification")
    box = policy["bounds"]
    gov.require(isinstance(box, list) and len(box) == 4 and all(type(n) is int for n in box),
                "invalid source noise bounds")
    x, y, r, b = app_content.pixel_bounds(policy)
    w, h = viewport_size(viewport)
    gov.require(0 <= x < r <= w and 0 <= y < b <= h and (r-x)*(b-y)*50 <= w*h
                and type(policy["maxPixels"]) is int and 0 < policy["maxPixels"] <= (r-x)*(b-y)
                and type(policy["maxDelta"]) is int and 0 <= policy["maxDelta"] <= 255,
                "invalid source noise budget")


def require_replicas(spec, count):
    if any(item["kind"] == "semantic-dynamic" for item in spec.get("dynamicContent", [])):
        gov.require(count >= 2, "semantic dynamic content requires repeated source measurements")
    if "sourceNoise" in spec.get("visualChecks", {}):
        gov.require(count >= 3, "source noise requires three samples")


def compare(history, folder, ref, changes, receipt):
    """Compare fresh raw samples pairwise. No cumulative drift, no replacement of originals."""
    policy = ref.get("visualChecks", {}).get("sourceNoise")
    if not policy:
        return changes
    images = ref.get("images", {})
    gov.require("screenshot" in images, "source noise requires screenshot")
    files = {k: gov.artifact(folder, v) for k, v in images.items()}
    space = app_content.normalize_space(ref["space"]) if ref.get("space") else None
    basis = gov.digest([policy, viewport_identity(ref["viewport"]), space])
    current = (files, {k: image["sha256"] for k, image in images.items()}, basis)
    comparisons = []
    for index, (prior, hashes, previous_basis) in enumerate(history):
        gov.require(basis == previous_basis and files.keys() == prior.keys(), "changed source sampling basis")
        for name, file in files.items():
            gov.require(gov.sha(prior[name]) == hashes[name], "changed source replica")
            if hashes[name] == images[name]["sha256"]:
                continue
            left, right = [app_content.frame(f.read_bytes(), ref.get("space")) for f in (prior[name], file)]
            gov.require(left.size == right.size == tuple(viewport_size(ref["viewport"])),
                        "source sample size mismatch")
            bounds, count, peak = differences(left, right)
            if not bounds:
                continue
            x, y, r, b = app_content.pixel_bounds(policy)
            ok = (name in ("screenshot", "after") and x <= bounds[0] and y <= bounds[1]
                  and r >= bounds[2] and b >= bounds[3] and count <= policy["maxPixels"]
                  and peak <= policy["maxDelta"])
            comparisons.append(dict(sample=index+1, frame=name, bounds=geo.xywh(bounds, "ltrb"),
                                    rectFormat="xywh", unit="px", pixels=count,
                                    maxDelta=peak, withinBudget=ok))
    gov.require(history or not changes, "invalid initial source sample")
    gov.require("content" not in changes or comparisons, "unexplained source content drift")
    history.append(current)
    receipt["sourceNoise"] = dict(policy=policy, comparisons=comparisons)
    if any(not item["withinBudget"] for item in comparisons):
        return sorted(set(changes) | {"content"})
    return [key for key in changes if key != "content"]


def delta_mask(left, right):
    """Maximum per-pixel difference over all bands, including alpha."""
    from PIL import ImageChops
    bands = ImageChops.difference(left, right).split()
    mask = bands[0]
    for band in bands[1:]:
        mask = ImageChops.lighter(mask, band)
    return mask


def differences(left, right):
    mask = delta_mask(left, right)
    bounds = mask.getbbox()
    return bounds, sum(mask.histogram()[1:]), mask.getextrema()[1]
