"""Geometry at the capture boundary. Public boxes are half-open XYWH.

Kept local to each independently installable skill. No platform or runtime imports.
"""
import math
import re


def _numbers(values, count, label, *, integers=False):
    if not isinstance(values, (list, tuple)) or len(values) != count or not all(
        type(v) is int or (not integers and type(v) is float and math.isfinite(v))
        for v in values
    ):
        raise ValueError(f"invalid {label}")
    return list(values)


def viewport(value):
    w, h = _numbers(value, 2, "viewport", integers=True)
    if w <= 0 or h <= 0:
        raise ValueError("expected positive viewport")
    return [w, h]


def xywh(rect, rect_format="xywh", *, pixels=False, allow_empty=False):
    x, y, w, h = _numbers(rect, 4, "bounds", integers=pixels)
    if rect_format == "ltrb":
        w, h = w - x, h - y
    elif rect_format != "xywh":
        raise ValueError("unknown rectFormat")
    if w < 0 or h < 0 or (not allow_empty and (not w or not h)):
        raise ValueError("invalid rectangle extent")
    _numbers([x + w, y + h, w, h], 4, "rectangle edges")
    return [x, y, w, h]


def ltrb(rect):
    x, y, w, h = xywh(rect, allow_empty=True)
    return [x, y, x + w, y + h]


def clip_to_content(box, bounds):
    """Translate an XYWH box into content pixels, clipping opposite edges."""
    x, y, w, h = bounds
    l, t, r, b = ltrb(box)
    return xywh([max(0, min(w, l-x)), max(0, min(h, t-y)),
                          max(0, min(w, r-x)), max(0, min(h, b-y))], 'ltrb', allow_empty=True)


def map_point(point, viewport_in, destination, *, rotation=0):
    """Project from local (logical, pixel or unit) viewport into a target XYWH box.

    Rotation is clockwise in screen coordinates. Clipping/rounding is a consumer
    decision: input controllers must reject off-screen points, not clamp them.
    """
    x, y = _numbers(point, 2, "point")
    w, h = _numbers(viewport_in, 2, "input viewport")
    if w <= 0 or h <= 0 or type(rotation) is not int or rotation not in (0, 90, 180, 270):
        raise ValueError("invalid viewport or rotation")
    u, v = x / w, y / h
    u, v = ((u, v), (1-v, u), (1-u, 1-v), (v, 1-u))[rotation // 90]
    dx, dy, dw, dh = xywh(destination)
    mapped = _numbers([dx + u * dw, dy + v * dh], 2, "projected point")
    # A projected edge such as (0.1 + 0.2) * 100 is one ULP above 30.
    # Snap numerical noise only, without rounding genuine subpixel geometry.
    return [round(v) if abs(v - round(v)) <= min(1e-9, 8 * math.ulp(float(span))) else v
            for v, span in zip(mapped, (dw, dh))]


def map_rect(rect, viewport_in, destination, *, rotation=0, clip=False):
    """Project opposite edges together, avoiding per-axis rounding of width."""
    x, y, right, bottom = ltrb(rect)
    a = map_point([x, y], viewport_in, destination, rotation=rotation)
    b = map_point([right, bottom], viewport_in, destination, rotation=rotation)
    left, top = map(min, a, b)
    right, bottom = map(max, a, b)
    if clip:
        x0, y0, x1, y1 = ltrb(destination)
        left, right = [min(x1, max(x0, x)) for x in (left, right)]
        top, bottom = [min(y1, max(y0, y)) for y in (top, bottom)]
    return xywh([left, top, right, bottom], "ltrb", allow_empty=True)


def capture_space(raw, bounds, *, pre_cropped, status_bar_px=0, mode="app-content"):
    rw, rh = viewport(raw)
    x, y, w, h = xywh(bounds, pixels=True)
    if x < 0 or y < 0 or x + w > rw or y + h > rh:
        raise ValueError("contentBounds outside rawViewport")
    if type(pre_cropped) is not bool or mode not in ("app-content", "full-screen"):
        raise ValueError("invalid capture mode or preCropped")
    if type(status_bar_px) is not int or not 0 <= status_bar_px <= rh:
        raise ValueError("invalid statusBarPx")
    if mode == "full-screen":
        if pre_cropped or [x, y, w, h] != [0, 0, rw, rh]:
            raise ValueError("full-screen must describe the complete raw viewport")
    elif y < status_bar_px:
        raise ValueError("contentBounds includes status bar")
    return dict(mode=mode, preCropped=pre_cropped, statusBarPx=status_bar_px,
                rawViewport=[rw, rh], contentBounds=[x, y, w, h], contentViewport=[w, h],
                artifactViewport=[w, h] if pre_cropped else [rw, rh],
                coordinateSpace="app-content" if pre_cropped else "raw-screen",
                unit="px", rectFormat="xywh")


def validate_space(cs):
    """Enrich historical XYWH handoffs, rejecting contradictory declarations."""
    if not isinstance(cs, dict):
        raise ValueError("invalid captureSpace")
    standard = capture_space(cs.get("rawViewport"), cs.get("contentBounds"),
                             pre_cropped=cs.get("preCropped"), mode=cs.get("mode"),
                             status_bar_px=cs.get("statusBarPx", 0))
    for name in ("artifactViewport", "contentViewport"):
        if name in cs and viewport(cs[name]) != standard[name]:
            raise ValueError(f"inconsistent {name}")
    for name in ("coordinateSpace", "unit", "rectFormat"):
        if name in cs and cs[name] != standard[name]:
            raise ValueError(f"inconsistent captureSpace.{name}")
    if type(cs.get("rotation", 0)) is not int or cs.get("rotation", 0) != 0:
        raise ValueError("captureSpace must describe the encoded orientation")
    captures = cs.get("captures", {})
    if not isinstance(captures, dict) or any(
            not isinstance(k, str) or not k.strip() or not isinstance(v, str)
            or not re.fullmatch("[a-f0-9]{64}", v) for k, v in captures.items()):
        raise ValueError("invalid captureSpace.captures")
    return {**cs, **standard}


def normalize_window(space):
    """Translate native window receipts only. A public handoff is already XYWH."""
    if not isinstance(space, dict):
        raise ValueError("invalid captureSpace")
    data = dict(space)
    raw = data.get("rawViewport")
    legacy = isinstance(raw, dict) and "mode" not in data
    if isinstance(raw, dict):
        if set(raw) != {"width", "height"}:
            raise ValueError("invalid rawViewport")
        raw = [raw["width"], raw["height"]]
    w, h = viewport(raw)
    fmt = data.get("rectFormat", "ltrb" if legacy else "xywh")
    area = xywh(data.get("contentBounds"), fmt, pixels=True)
    data.update(rawViewport=[w, h], contentBounds=area, rectFormat="xywh")
    data.setdefault("mode", "app-content")
    data.setdefault("preCropped", False)
    # Only the old full-width top strip implied a measured status bar.
    top = area[1] if legacy and area[0] == 0 and area[2] == w and area[1] + area[3] == h else 0
    data.setdefault("statusBarPx", top)
    return validate_space(data)


def check_receipt_viewport(receipt, space, size):
    """Native execution freezes content. Capture files describe their actual pixels."""
    observed = receipt.get("viewport")
    if observed is None:
        return
    window = receipt.get("captureSpace", {})
    if not isinstance(window, dict):
        raise ValueError("invalid capture receipt space")
    native = isinstance(observed, dict) or (
        isinstance(observed, list) and window.get("source") == "runtime-window")
    if native:
        expected = validate_space(space)["contentViewport"] if space else size
        if isinstance(observed, dict):
            observed = [observed.get("width"), observed.get("height")]
        if viewport(observed) != expected:
            raise ValueError("receipt content viewport mismatch")
    elif isinstance(observed, str):
        if observed != f"{size[0]}x{size[1]}":
            raise ValueError("receipt artifact viewport mismatch")
    elif viewport(observed) != size:
        raise ValueError("receipt artifact viewport mismatch")


def verify_png(path, cs=None):
    """Validate the actual encoded artifact, even if a digest already matched."""
    from PIL import Image
    try:
        with Image.open(path) as img:
            if img.format != "PNG":
                raise ValueError("expected PNG screenshot")
            size = list(img.size)
            img.verify()
        with Image.open(path) as img:
            img.load()
    except (OSError, SyntaxError, Image.DecompressionBombError) as exc:
        raise ValueError(f"invalid PNG: {path}") from exc
    if cs is not None and size != validate_space(cs)["artifactViewport"]:
        raise ValueError(f"PNG size {size} does not match artifactViewport")
    return size
