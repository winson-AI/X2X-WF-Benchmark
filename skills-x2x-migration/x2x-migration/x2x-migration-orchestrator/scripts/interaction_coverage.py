"""Compare exported interaction hosts in two normalized, same-state trees."""

from collections import Counter, defaultdict
from migration_geometry import NodeGeometry, viewport_size


ACTIONS = ("clickable", "longClickable", "editable", "scrollable", "checkable")
ACTION_FLAGS = {
    "click": ("clickable",), "tap": ("clickable",), "itemClick": ("clickable",),
    "longClick": ("longClickable",), "itemLongClick": ("longClickable",),
    "input": ("editable",), "scroll": ("scrollable",), "change": ("editable", "checkable"),
}
STATES = ("enabled", "selected", "checked")
ROLE_ACTIONS = {
    "button": ("clickable",), "link": ("clickable",), "tab": ("clickable",),
    "menuitem": ("clickable",), "combobox": ("clickable", "editable"),
    "input": ("editable",), "textbox": ("editable",), "slider": ("editable",),
    "checkbox": ("clickable", "checkable"), "radio": ("clickable", "checkable"),
    "switch": ("clickable", "checkable"),
}


def _flag(attrs, key):
    value = attrs.get(key)
    if value is None or type(value) is bool:
        return value
    if isinstance(value, str) and value.lower() in ("true", "false"):
        return value.lower() == "true"
    raise ValueError(f"invalid boolean for {key}")


def _string(value, field):
    if not isinstance(value, str) or not value.strip():
        raise ValueError(f"expected nonempty {field}")
    return value.strip()


def validate(options):
    """Reject invalid mappings and viewport dimensions before collecting evidence."""
    if not isinstance(options, dict) or set(options) - {"viewport", "idMap"}:
        raise ValueError("expected interactionCoverage with optional viewport and idMap")
    if "viewport" in options:
        viewport_size(options["viewport"])
    mapping = options.get("idMap", {})
    if not isinstance(mapping, dict) or any(
        _string(v, "idMap entry") != v for pair in mapping.items() for v in pair
    ) or len(set(mapping.values())) != len(mapping):
        raise ValueError("expected a one-to-one idMap")


def _box(edges, viewport):
    left, top, right, bottom = edges
    if viewport:
        width, height = viewport_size(viewport)
        left, top = max(left, 0), max(top, 0)
        right, bottom = min(right, width), min(bottom, height)
    return (left, top, right, bottom) if right > left and bottom > top else None


def visible_nodes(root, viewport=None, *, public_only=False, opaque_paths=None, capture_space=None):
    """Walk raw nodes in display order with inherited row, privacy and disabled state."""
    if viewport is not None:
        validate({"viewport": viewport})

    def visit(node, path, geometry, item=None, disabled=False, private=False, obscured=False):
        if not isinstance(node, dict):
            raise ValueError("expected a node object")
        attrs = node.get("attributes", node)
        children = node.get("children", [])
        if not isinstance(attrs, dict) or not isinstance(children, list):
            raise ValueError("invalid attributes or children")
        if "attributes" in node and (set(node) - {"attributes", "children"}):
            raise ValueError("mixed flat and nested attributes")
        if _flag(attrs, "visible") is False or _flag(attrs, "hidden"):
            return
        geometry = geometry.child(attrs)
        edges = box = None
        if attrs.get("bounds") is not None:
            geometry.verify_capture(capture_space)
            edges = geometry.edges(attrs["bounds"], viewport)
            box = _box(edges, viewport)
            if not box:
                return
        role = str(attrs.get("role") or attrs.get("type") or "").lower()
        opaque = bool(_flag(attrs, "opaque") or (role in {"canvas", "surface"} and not children))
        obscured = obscured or opaque
        private = private or _flag(attrs, "password") or role == "password"
        if opaque and not private and opaque_paths is not None:
            opaque_paths.append(path)
        if public_only and (private or obscured):
            return
        if "itemKey" in attrs:
            item = _string(attrs["itemKey"], "itemKey")
        flags = {key: _flag(attrs, key) for key in ACTIONS + STATES}
        if "long-clickable" in attrs:
            long_press = _flag(attrs, "long-clickable")
            if "longClickable" in attrs and flags["longClickable"] != long_press:
                raise ValueError("conflicting long press properties")
            flags["longClickable"] = long_press
        forced_disabled = disabled and flags["enabled"] is True
        if disabled:
            flags["enabled"] = False
        identifier = attrs.get("id")
        if identifier is not None and identifier != "":
            identifier = _string(identifier, "id")
        disabled = flags["enabled"] is False
        yield dict(path=path, attrs=attrs, item=item, role=role, edges=edges, box=box, private=private,
                   opaque=opaque, obscured=obscured, disabled=disabled, forced_disabled=forced_disabled,
                   id=identifier, flags=flags)
        for index, child in enumerate(children):
            yield from visit(child, f"{path}/{index}", geometry, item, disabled, private, obscured)

    yield from visit(root, "0", NodeGeometry())


def _inventory(root, viewport, side, issues, *, public_only=False):
    """Attach passive labels to their nearest action host, preserving nested controls."""
    records = []
    owners = {}
    rows = Counter()
    for node in visible_nodes(root, viewport, public_only=public_only):
        path, identifier, item = node["path"], node["id"], node["item"]
        role, flags, attrs = node["role"], node["flags"], node["attrs"]
        if public_only and "itemKey" in attrs:
            rows[item] += 1
        if node["opaque"]:
            issues.append(dict(status="BLOCKED", kind="opaque-surface", **{side: path}))
        owner = owners.get(path.rpartition("/")[0])
        actions = {key for key in ACTIONS if flags[key]}
        active = bool(actions or flags["selected"] or flags["checked"] or role in ROLE_ACTIONS)
        if active or owner is None or owner["item"] != item:
            record = dict(path=path, id=identifier, aliases=set(), labels=[], item=item, role=role,
                          flags=flags, active=active, box=node["box"])
            records.append(record)
            # Scrolling a region does not make every label in it a button.
            owner = record if active and actions != {"scrollable"} else None
        else:
            record = owner
            if identifier and not (public_only and node["disabled"]):
                record["aliases"].add(identifier)
        if not public_only and not node["private"]:
            label = attrs.get("label") or attrs.get("text")
            if isinstance(label, str) and label.strip():
                record["labels"].append("".join(label.split()))
        if owner is not None:
            owners[path] = owner
    if public_only:
        for record in records:
            record["duplicateRow"] = rows[record["item"]] > 1
    return records


def observed_controls(tree, viewport):
    """Use the same host boundaries without retaining labels or private subtrees."""
    return [r for r in _inventory(tree, viewport, "observed", [], public_only=True) if r["active"]]


def _active_sources(tree, viewport, issues):
    return [r for r in _inventory(tree, viewport, "source", issues) if r["active"]]


def source_expectations(tree, options):
    """Project source controls onto the fields used for matching and comparison."""
    for row in _active_sources(tree, options.get("viewport"), []):
        host = {key: row[key] for key in ("item", "role", "flags", "box", "id")}
        host["aliases"] = sorted(row["aliases"])
        if not row["id"] and not row["aliases"]:
            host["label"] = "".join(row["labels"])
        yield host


def _candidates(source, target, mapping):
    """Generate all claims before accepting a match. Order never breaks ties."""
    ids, labels = defaultdict(set), defaultdict(set)
    for row in target:
        for identifier in row["aliases"] | {row["id"]}:
            if identifier:
                ids[row["item"], identifier].add(row["path"])
        if row["labels"]:
            labels[row["item"], "".join(row["labels"])].add(row["path"])
    claims = {}
    for row in source:
        item, name = row["item"], row["id"]
        names = row["aliases"] | ({name} if name else set())
        mapped = names & mapping.keys()
        if mapped:
            # Every explicitly mapped child must resolve to the same action host.
            matches = set.intersection(*(ids[item, mapping[k]] for k in mapped))
        elif name and ids.get((item, name)):
            matches = ids[item, name]
        elif names:
            matches = set().union(*(ids[item, key] for key in names))
        else:
            matches = labels[item, "".join(row["labels"])]
        claims[row["path"]] = matches
    return claims


def _differences(source, target):
    refs = dict(source=source["path"], target=target["path"])
    left, right = source["flags"], target["flags"]
    for row in (source, target):
        if row["active"] and not any(row["flags"][k] is not None
                                     for k in ROLE_ACTIONS.get(row["role"], ACTIONS)):
            yield dict(status="BLOCKED", kind="action-unknown", **refs)
            break
    for key in ACTIONS + STATES:
        a, b = left[key], right[key]
        if a == b:
            if key == "checked" and a is None and left["checkable"] and right["checkable"]:
                yield dict(status="BLOCKED", kind="attribute-unknown", attribute=key, **refs)
            continue
        detail = dict(attribute=key, expected=a, actual=b, **refs)
        if a is None or b is None:
            yield dict(status="BLOCKED", kind="attribute-unknown", **detail)
        elif key in STATES:
            yield dict(status="FAIL", kind="state-conflict", **detail)
        elif a:
            yield dict(status="FAIL", kind="capability-lost", **detail)
        else:
            yield dict(status="BLOCKED", kind="additional-capability", **detail)
    a, b = source["box"], target["box"]
    if a and (not b or max(a[0], b[0]) >= min(a[2], b[2])
              or max(a[1], b[1]) >= min(a[3], b[3])):
        yield dict(status="BLOCKED", kind="hit-region", **refs)


def compare(source_tree, target_tree, options=None):
    """Check every visible host. A pass only covers properties exported in this frame."""
    issues, matches = [], []
    counts = {}
    options = {} if options is None else options
    try:
        validate(options)
        viewport = options.get("viewport")
        mapping = options.get("idMap", {})
        source = _active_sources(source_tree, viewport, issues)
        target = {r["path"]: r for r in _inventory(target_tree, viewport, "target", issues)}
        names = {r["id"] for r in source}
        for row in source:
            names.update(row["aliases"])
        if mapping.keys() - names:
            issues.append(dict(status="BLOCKED", kind="unknown-source-mapping"))
        claims = _candidates(source, target.values(), mapping)
        counts = dict(source=len(source), target=sum(r["active"] for r in target.values()))
        if not source:
            issues.append(dict(status="BLOCKED", kind="no-source-controls"))
        claimed = Counter(path for paths in claims.values() for path in paths)
        for record in source:
            path = record["path"]
            candidates = claims[path]
            if not candidates:
                issues.append(dict(status="BLOCKED", kind="unmatched-source", source=path))
            elif len(candidates) != 1 or claimed[next(iter(candidates))] != 1:
                issues.append(dict(status="BLOCKED", kind="ambiguous-match", source=path,
                                   candidates=sorted(candidates)))
            else:
                other = target[next(iter(candidates))]
                matches.append(dict(source=path, target=other["path"]))
                issues.extend(_differences(record, other))
        for path, record in target.items():
            if record["active"] and path not in claimed:
                issues.append(dict(status="BLOCKED", kind="unmatched-target", target=path))
    except (ValueError, RecursionError, OverflowError) as exc:
        issues.append(dict(status="BLOCKED", kind="invalid-evidence", reason=str(exc)))
    failures = sum(issue["status"] == "FAIL" for issue in issues)
    status = "BLOCKED" if failures < len(issues) else "FAIL" if failures else "PASS"
    return dict(status=status, matches=matches, issues=issues,
                summary=dict(**counts, matched=len(matches), failed=failures,
                             blocked=len(issues) - failures))
