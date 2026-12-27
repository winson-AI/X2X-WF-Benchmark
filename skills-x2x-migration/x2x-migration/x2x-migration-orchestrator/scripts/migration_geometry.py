"""Translate adapter geometry to the pixel edges used by the migration verifier."""
from dataclasses import dataclass, replace

import geometry_contract as geo
from governance import same


def viewport_size(value):
    """Accept the original migration viewport object only at the adapter boundary."""
    if isinstance(value, dict):
        value = [value.get("width"), value.get("height")]
    return geo.viewport(value)


def viewport_identity(value):
    """Normalize only the container. Preserve every frozen non-size property."""
    if value is None:
        return None
    pair = viewport_size(value)
    return value if isinstance(value, dict) and value.keys() - {"width", "height"} else pair


def matches_viewport(value, expected, *, allow_extra=False):
    """A receipt may add details to a plan but cannot drop its declared conditions."""
    try:
        current, frozen = viewport_identity(value), viewport_identity(expected)
    except ValueError:
        return False
    if current is None or frozen is None:
        return False
    if allow_extra and isinstance(current, dict):
        if isinstance(frozen, dict):
            current = {k: current[k] for k in frozen if k in current}
        else:
            current = viewport_size(current)
    return same(current, frozen)


@dataclass(frozen=True)
class NodeGeometry:
    """Geometry declarations are inherited, original node attributes remain intact."""
    format: str = "ltrb"
    space: str = "app-content"
    unit: str = None
    logical: list = None
    raw: list = None
    content: list = None
    rotation: int = 0

    def child(self, attrs):
        if not (attrs.keys() & {"rectFormat", "coordinateSpace", "boundsUnit", "logicalViewport",
                                "rawViewport", "contentBounds"} or
                ("rotation" in attrs and self.space != "app-content")):
            return self
        # Keep unrelated business metadata named 'unit' out of geometry.
        units = attrs.get("boundsUnit", self.unit)
        if "unit" in attrs and ("rectFormat" in attrs or "coordinateSpace" in attrs):
            if "boundsUnit" in attrs and attrs["boundsUnit"] != attrs["unit"]:
                raise ValueError("conflicting bounds units")
            units = attrs["unit"]
        child = replace(self, format=attrs.get("rectFormat", self.format),
                        space=attrs.get("coordinateSpace", self.space), unit=units,
                        logical=attrs.get("logicalViewport", self.logical),
                        raw=attrs.get("rawViewport", self.raw), content=attrs.get("contentBounds", self.content),
                        rotation=attrs.get("rotation", self.rotation))
        if child.format not in ("xywh", "ltrb") or child.space not in (
                "app-content", "raw-screen", "normalized", "logical"):
            raise ValueError("invalid tree geometry")
        if type(child.rotation) is not int or child.rotation not in (0, 90, 180, 270):
            raise ValueError("invalid bounds rotation")
        return child

    def verify_capture(self, capture):
        """The DOM and screenshot must describe the same physical window."""
        if self.space != "raw-screen" or not capture:
            return
        window = geo.capture_space(self.raw, self.content, pre_cropped=False)
        raw = window["rawViewport"]
        rotated = raw[::-1] if self.rotation in (90, 270) else raw
        bounds = geo.map_rect(window["contentBounds"], raw, [0, 0, *rotated], rotation=self.rotation)
        if rotated != capture["rawViewport"] or bounds != capture["contentBounds"]:
            raise ValueError("raw tree and captured window differ")

    def edges(self, bounds, viewport):
        """Keep offscreen edges for layout checks. Clip only the visible/hit projection."""
        if not isinstance(bounds, list):
            raise ValueError("invalid bounds")
        rect = geo.xywh(bounds, self.format, allow_empty=True)
        if self.space in ("app-content", "raw-screen"):
            if self.unit == "ratio":
                base = self.raw if self.space == "raw-screen" else viewport
                rect = geo.map_rect(rect, [1, 1], [0, 0, *viewport_size(base)])
            elif self.unit not in (None, "px"):
                raise ValueError("expected physical pixels or viewport ratio")
            if self.space == "app-content":
                if self.rotation:
                    raise ValueError("unexpected content rotation")
                # Retain exact floating-point edges of legacy trees.
                return bounds[:] if self.format == "ltrb" and self.unit != "ratio" else geo.ltrb(rect)
            cs = geo.capture_space(self.raw, self.content, pre_cropped=False)
            src = cs["contentViewport"]
            if viewport_size(viewport) != (src[::-1] if self.rotation in (90, 270) else src):
                raise ValueError("raw tree and frozen content viewport differ")
            rect[0] -= self.content[0]
            rect[1] -= self.content[1]
            if not self.rotation:
                return geo.ltrb(rect)
        elif self.space == "normalized":
            if self.unit not in (None, "ratio"):
                raise ValueError("expected normalized bounds")
            src = [1, 1]
        else:
            if self.unit not in (None, "logical", "dp", "vp", "pt", "css-px"):
                raise ValueError("unknown logical bounds unit")
            src = viewport_size(self.logical)
        return geo.ltrb(geo.map_rect(rect, src, [0, 0, *viewport_size(viewport)], rotation=self.rotation))
