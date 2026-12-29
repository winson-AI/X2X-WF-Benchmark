"""Source-defined readiness predicates shared by live replay and host polling."""
from copy import deepcopy
import governance as gov
import geometry_contract as geometry
from migration_geometry import viewport_size


def validate(rule):
    gov.require(isinstance(rule, dict) and {"expect"} <= rule.keys() <= {"expect","protect"},
                "invalid runtime gate")
    facts = rule["expect"]
    gov.require(isinstance(facts, dict) and facts, "missing source state")
    for name, value in facts.items():
        gov.text(name, "state field")
        gov.require(type(value) in (bool, int, str), "invalid state value")
        if name in ("imeVisible","imeRequested","foreground","composing"):
            gov.require(type(value) is bool, "invalid runtime flag")
        if name == "focus":
            gov.text(value, "focus identity")
    if "protect" in rule:
        names = rule["protect"]
        gov.require(isinstance(names, list) and names and all(isinstance(n,str) for n in names)
                    and len(set(names)) == len(names),
                    "invalid protected nodes")
        for name in names:
            gov.text(name, "protected node")


def inspect(rule, state, nodes=(), viewport=None):
    """Occlusions are observed App Content XYWH pixels. Never crop them out of the screenshot."""
    gov.require(isinstance(state, dict) and set(state) == {"facts","occlusions","extraActions"}
                and isinstance(state["facts"], dict) and state["facts"].keys() == rule["expect"].keys()
                and isinstance(state["occlusions"], list), "incomplete runtime observation")
    gov.require(state["extraActions"] == [], "unexpected action while settling")
    facts = state["facts"]
    for name, expected in rule["expect"].items():
        gov.require(type(facts[name]) is type(expected), "runtime state type mismatch")
    missing = [k for k,v in rule["expect"].items() if not gov.same(facts[k],v)]
    # A platform mapping may supply focus when the public tree lacks it. Explicit
    # contradictions, including a second focused owner, cannot be normalized away.
    focus = facts.get("focus")
    if focus and focus == rule["expect"]["focus"]:
        def marked(node):
            return node.get("attrs", {}).get("focused")
        active = [n for n in nodes if marked(n) in (True, "true")]
        owners = [n for n in nodes if n.get("id") == focus]
        if (len(active) > 1 or active and active[0]["id"] != focus or len(owners) > 1 or
                any(marked(n) in (False, "false") or n["disabled"] or n["obscured"] or n["private"]
                    for n in owners) or focus in ("unknown","unconfirmed")):
            missing.append("focus")
    boxes = []
    for item in state["occlusions"]:
        gov.require(set(item) == {"kind","bounds"}, "invalid occlusion")
        gov.text(item["kind"], "overlay")
        w,h = viewport_size(viewport)
        x,y,a,b = geometry.ltrb(geometry.xywh(item["bounds"], pixels=True))
        gov.require(0 <= x < a <= w and 0 <= y < b <= h, "overlay outside App Content")
        boxes.append((x,y,a,b))
    if "imeVisible" in facts:
        gov.require(facts["imeVisible"] == any(i["kind"] == "ime" for i in state["occlusions"]),
                    "IME visibility disagrees with window bounds")
    for name in rule.get("protect", []):
        hits = [n for n in nodes if n["id"] == name and not n["obscured"] and not n["private"]]
        if len(hits) != 1 or not hits[0]["edges"] or hits[0]["disabled"]:
            missing.append("unavailable:"+name)
            continue
        l,t,r,b = hits[0]["edges"]
        w,h = viewport_size(viewport)
        if not (0 <= l < r <= w and 0 <= t < b <= h):
            missing.append("clipped:"+name)
        if any(x < r and a > l and y < b and v > t for x,y,a,v in boxes):
            missing.append("obscured:"+name)
    return missing


def poll(rule, observe, *, start, timeout, limit, consecutive, quiet, viewport=None):
    """The host supplies observations and monotonic timestamps, never an implicit input action."""
    validate(rule)
    gov.require(all(type(v) is int for v in (start,timeout,limit,consecutive,quiet))
                and 0 <= start and 0 < quiet <= timeout and 2 <= consecutive <= limit <= 128,
                "invalid readiness budget")
    history = []
    first = start
    previous, last, count = None, start, 0
    for _ in range(limit):
        stamp, state, nodes = observe()
        gov.require(type(stamp) is int and stamp > last, "stale runtime observation")
        if stamp-start > timeout:
            break
        last = stamp
        nodes = list(nodes)
        state = deepcopy(state)
        missing = inspect(rule, state, nodes, viewport)
        protected = {n["id"]:geometry.xywh(n["edges"], "ltrb") for n in nodes
                     if n["id"] in rule.get("protect", []) and n["edges"]}
        key = gov.digest([state,protected])
        history.append(dict(atMs=stamp,state=state,unmet=missing,protectedBounds=protected))
        if missing or key != previous:
            count, first = 0, stamp
        previous = None if missing else key
        count += int(not missing)
        if count >= consecutive and stamp-first >= quiet:
            return dict(ready=True, observations=history)
    return dict(ready=False, observations=history)
