"""A fixed application viewport plus a separately measured OS status strip."""
import hashlib

import geometry_contract as geo
from migration_geometry import viewport_size
import governance as gov
from image_evidence import pixels


def policy(spec):
    return spec.get("visualChecks", {}).get("statusBarPx")


def validate(spec):
    rule = spec["visualChecks"]
    if "statusBarPx" not in rule:
        return
    offsets = policy(spec)
    gov.require(isinstance(offsets, dict) and offsets.keys() == {"source", "target"}
                and all(type(n) is int and n >= 0 for n in offsets.values()), "invalid status bar geometry")
    gov.require("after" not in spec.get("channels", []) or spec.get("actions"),
                "app content after requires actions")
    gov.require("video" not in spec.get("channels", []) or rule.get("frames"),
                "app content video requires timed frames")


def geometry(spec, side, viewport):
    if not policy(spec):
        return None
    gov.require(viewport, "missing app content viewport")
    top = policy(spec)[side]
    w, h = viewport_size(viewport)
    return geo.capture_space([w, h + top], [0, top, w, h], pre_cropped=False, status_bar_px=top)


def normalize_space(space):
    return geo.normalize_window(space)


def raw_viewport(spec, side, viewport):
    space = geometry(spec, side, viewport)
    return space["rawViewport"] if space else viewport


def verify(spec, side, row, viewport, captures):
    space = geometry(spec, side, viewport)
    if space:
        expected = dict(space, source="runtime-window", stable=True, captures=captures)
        receipt = row.get("captureSpace")
        gov.require(isinstance(receipt, dict) and gov.same(normalize_space(receipt), expected),
                    "unverified app content geometry")
    return space


def frame(data, space):
    image = pixels(data)
    if not space:
        return image
    checked = normalize_space(space)
    gov.require(not checked["preCropped"] and image.size == tuple(checked["rawViewport"]),
                "changed raw viewport")
    return image.crop(geo.ltrb(checked["contentBounds"]))


def pixel_bounds(entry):
    """Return pixel edges for image APIs, preserving untagged historical regions."""
    gov.require(entry.get("unit", "px") == "px" and isinstance(entry.get("bounds"), list)
                and entry.get("coordinateSpace", "app-content") == "app-content",
                "invalid pixel bounds")
    rect = geo.xywh(entry["bounds"], entry.get("rectFormat", "ltrb"), pixels=True)
    return geo.ltrb(rect)


def exact_stills(report):
    """Preserve exact fallback equality within content, independent of pixel tolerances."""
    return {m["frame"]: m["maxDelta"] == 0 for m in report["measurements"]
            if "step" not in m and "region" not in m}


def digest(data, space):
    return hashlib.sha256(frame(data, space).tobytes()).hexdigest()


def content_digests(folder, artifacts, space):
    """Identity of measured RGBA content, separate from the immutable raw file digests."""
    if not space or space["mode"] != "app-content":
        return {}
    crop = None if space["preCropped"] else space
    return {key: digest(gov.local(folder, artifacts[key]).read_bytes(), crop)
            for key in ("screenshot", "after") if key in artifacts}
