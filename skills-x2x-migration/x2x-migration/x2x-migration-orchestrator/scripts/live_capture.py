"""Bounded state polling shared by adapters and independent receipt verification."""
import hashlib
import motion_attribution
import runtime_readiness
import timing_evidence
from copy import deepcopy

from interaction_coverage import visible_nodes
import source_sampling
import action_evidence
import field_checks
import app_content
from migration_geometry import viewport_size
import governance as gov


def validate(spec):
    rules = spec.get("motionBindings", {})
    gov.require(isinstance(rules, dict), "invalid source motion bindings")
    for key, info in rules.items():
        gov.text(key, "motion node")
        gov.require(isinstance(info, dict) and info.keys() - {"site","intervention"} == {"symbol","kind"}, "invalid motion hypothesis")
        for key in ("symbol", "kind"):
            gov.text(info[key], "motion hypothesis")
        if "intervention" in info:
            gov.require("site" in info, "control requires a source site")
            gov.text(info["intervention"], "control strategy")
        if "site" in info:
            site = info["site"]
            gov.require(isinstance(site, dict) and site.get("role") in ("render", "state", "effect")
                        and site.get("symbol") == info["symbol"], "invalid motion source site")
    rule = spec["liveExecution"]
    limits = {"minFrames", "quietMs", "timeoutMs", "maxSkewMs", "maxFrames"}
    gov.require("executionChecks" in spec and isinstance(rule, dict)
                and rule.keys() - {"conditions", "retryFrames", "runtimeState"} == limits | {"ready", "dispatch"}
                and all(type(rule[k]) is int and rule[k] > 0 for k in limits)
                and 2 <= rule["minFrames"] <= rule["maxFrames"] <= 128
                and rule["quietMs"] <= rule["timeoutMs"]
                and rule["maxSkewMs"] <= rule["timeoutMs"], "invalid live sampling limits")
    if "runtimeState" in rule:
        runtime_readiness.validate(rule["runtimeState"])
    retry = rule.get("retryFrames", 0)
    gov.require(type(retry) is int and 0 <= retry <= rule["maxFrames"] and
                rule["maxFrames"] + retry <= 128, "invalid recapture budget")
    if "conditions" in rule:
        sides = rule["conditions"]
        gov.require(isinstance(sides, dict) and set(sides) == {"source", "target"}, "missing readiness conditions")
        for side, checks in sides.items():
            requirements = {}
            gov.require(isinstance(checks, list) and checks, "empty readiness conditions")
            for check in checks:
                gov.require(isinstance(check, dict) and check.keys() <= {"id", "itemKey", "within", "count", "attribute", "equals"}
                            and type(check.get("count", 1)) is int and check.get("count", 1) >= 0
                            and ("attribute" in check) == ("equals" in check), "invalid readiness condition")
                for name in ("id", "itemKey", "within", "attribute"):
                    if name == "id" or name in check:
                        gov.text(check[name], "ready selector")
                if "attribute" in check:
                    gov.require(check.get("count", 1) and type(check["equals"]) in (int, float, bool, str),
                                "invalid ready attribute")
                scope = (check["id"], check.get("within"), check.get("itemKey"))
                count = check.get("count", 1)
                gov.require(requirements.setdefault(scope, count) == count,
                            "conflicting readiness counts")
                if "attribute" in check:
                    key = (*scope, check["attribute"])
                    gov.require(gov.same(requirements.setdefault(key, check["equals"]), check["equals"]),
                                "conflicting readiness values")
                if isinstance(rule["ready"], dict) and rule["ready"].get(side) == check["id"] and not any(scope[1:]):
                    gov.require(count == 1, "conflicting ready node count")
    for k in ("ready", "dispatch"):
        gov.require(isinstance(rule[k], dict) and rule[k].keys() == {"source", "target"},
                    "missing live " + k)
    for side, commands in rule["dispatch"].items():
        gov.text(rule["ready"][side], "ready node")
        gov.require(isinstance(commands, list) and len(commands) == len(spec.get("actions", [])),
                    "missing physical action mapping")
        for kind in commands:
            gov.text(kind, "physical action kind")


def request(spec, side):
    rule = {k: v[side] if k != "runtimeState" and side and isinstance(v, dict) else v for k, v in spec["liveExecution"].items()}
    if rule.get("retryFrames"):
        rule["initialFrames"] = rule["maxFrames"]
        rule["maxFrames"] += rule["retryFrames"]
    if side == "source" and "sourceNoise" in spec["visualChecks"]:
        rule["sourceNoise"] = spec["visualChecks"]["sourceNoise"]
    return deepcopy(rule)


def dispatch(check, tree, viewport, perform):
    """Check the live receiver immediately before calling the platform driver."""
    action_evidence.guard(check, tree, viewport)
    return perform(deepcopy(check["command"]))


def _ready(nodes, check):
    selector = {k: check[k] for k in ("id", "itemKey", "within") if k in check}
    try:
        if field_checks.state_value(nodes, selector, "count") != check.get("count", 1):
            return False
        if "attribute" not in check:
            return True
        values = field_checks.state_value(nodes, selector, "list", check["attribute"])
        return all(gov.same(value, check["equals"]) for value in values)
    except ValueError:
        # A hidden or unobservable subtree cannot prove absence or readiness.
        return False


def _regions(heat, limit=16):
    """Split a diagnostic mask on empty rows/columns. Never discard a changed pixel."""
    if heat is None or heat.getbbox() is None:
        return []
    areas = [heat.getbbox()]
    while len(areas) < limit:
        best = None
        for i, rect in enumerate(areas):
            for axis, projection in enumerate(heat.crop(rect).getprojection()):
                start = None
                for j, present in enumerate(projection):
                    if not present and start is None:
                        start = j
                    elif present and start is not None:
                        if j-start >= 4 and (best is None or j-start > best[0]):
                            best = j-start, i, axis, start, j
                        start = None
        if best is None:
            break
        _, i, axis, start, end = best
        rect = areas.pop(i)
        for low, high in ((rect[axis], rect[axis]+start), (rect[axis]+end, rect[axis+2])):
            half = list(rect)
            half[axis], half[axis+2] = low, high
            box = heat.crop(half).getbbox()
            areas.append(tuple(v + half[j % 2] for j, v in enumerate(box)))
    result = []
    for x, y, r, b in sorted(areas, key=lambda a: (a[1], a[0])):
        histogram = heat.crop((x, y, r, b)).histogram()
        result.append(dict(bounds=[x, y, r-x, b-y], rectFormat="xywh", coordinateSpace="app-content",
                           unit="px", pixels=sum(histogram[1:]), peakTransitions=max(i for i,n in enumerate(histogram) if n)))
    return result


class Unsettled(ValueError):
    """Only a complete, verified capture series can diagnose failure to settle."""
    def __init__(self, side, window):
        self.side = side
        self.details = dict(samples=window.total, consecutive=window.count, changes=window.changes)
        if hasattr(window, "unmet"):
            self.details["runtimeUnmet"] = window.unmet
        if window.motion:
            self.details["motionBounds"] = window.motion
            self.details["motionRegions"] = _regions(window.heat)
        if window.rule.get("initialFrames"):
            self.details["retryFramesUsed"] = max(0, window.total - window.rule["initialFrames"])
        super().__init__(f"{side} unsettled final capture: {self.details}")


class Window:
    def __init__(self, rule, start, viewport=None):
        self.rule, self.start, self.last = rule, start, start
        self.viewport = viewport
        self.previous = self.motion = self.heat = None
        self.key = None
        self.count = self.total = 0
        self.changes = dict(readiness=0, structure=0, pixels=0, noiseBudget=0)

    def add_image(self, at, tree_at, tree, data, space, state=None):
        image = app_content.frame(data, space)
        if self.viewport:
            gov.require(image.size == tuple(viewport_size(self.viewport)),
                        "changed live viewport")
        if self.previous is not None:
            from PIL import ImageChops
            # A diagnostic union of observed changes, never a tolerance or a mask.
            mask = source_sampling.delta_mask(image, self.previous)
            if mask.getbbox():
                hit = mask.point([0]+[1]*255)
                self.heat = hit if self.heat is None else ImageChops.add(self.heat, hit)
                x, y, r, b = self.heat.getbbox()
                self.motion = dict(rectFormat="xywh", unit="px", coordinateSpace="app-content",
                                   bounds=[x, y, r-x, b-y])
        self.previous = image.copy()
        noise = self.rule.get("sourceNoise")
        region = None
        if noise:
            edges = app_content.pixel_bounds(noise)
            region = image.crop(edges)
            image.paste((0, 0, 0, 0), tuple(edges))
        return self.add(at, tree_at, tree, hashlib.sha256(image.tobytes()).hexdigest(), region, state)

    def add(self, at, tree_at, tree, pixels, region=None, state=None):
        r = self.rule
        self.total += 1
        gov.require(type(at) is int and type(tree_at) is int and min(at, tree_at) > self.last
                    and abs(at-tree_at) <= r["maxSkewMs"] and self.total <= r["maxFrames"]
                    and max(at, tree_at)-self.start <= r["timeoutMs"], "invalid live capture interval")
        self.last = max(at, tree_at)
        key = gov.digest(tree), pixels
        nodes = list(visible_nodes(tree, self.viewport))
        if "runtimeState" in r:
            self.unmet = runtime_readiness.inspect(r["runtimeState"], state, nodes, self.viewport)
            key = (*key, gov.digest(state))
        anchors = [n for n in nodes if n["id"] == r["ready"] and not n["private"] and not n["obscured"]]
        if getattr(self, "unmet", []) or len(anchors) != 1 or not all(_ready(nodes, c) for c in r.get("conditions", [])):
            self.changes["readiness"] += 1
            self.key, self.count = None, 0
            return False
        if self.key != key:
            if self.key:
                self.changes["structure"] += int(self.key[0] != key[0])
                self.changes["pixels"] += int(self.key[1] != key[1])
            self.key, self.first, self.count = key, (at, tree_at), 0
            self.regions = []
        if region is not None:
            # Keep a contiguous suffix with pairwise bounds, never accumulate small shifts.
            for i in range(len(self.regions)-1, -1, -1):
                _, changed, peak = source_sampling.differences(self.regions[i][1], region)
                if changed > r["sourceNoise"]["maxPixels"] or peak > r["sourceNoise"]["maxDelta"]:
                    self.changes["noiseBudget"] += 1
                    self.regions = self.regions[i+1:]
                    break
            self.regions.append(((at, tree_at), region))
            self.first, self.count = self.regions[0][0], len(self.regions)-1
        self.count += 1
        return (self.count >= r["minFrames"]
                and min(at-self.first[0], tree_at-self.first[1]) >= r["quietMs"])


def verify(root, spec, side, receipt, row, media, inline, claim):
    r = request(spec, side)
    events = receipt["events"]
    for i, kind in enumerate(r["dispatch"]):
        event = events[i+1]
        step = row["actionEvidence"]["steps"][i]
        raw = gov.artifact(root, event.get("dispatch"))
        claim(raw)
        data = gov.strict_json(raw.read_bytes())
        expected = dict(device=receipt["device"], runId=receipt["runId"], step=event["step"],
                        kind=kind, atMs=event["atMs"], command=step.get("command"), executed=True)
        gov.require(step.get("command") and isinstance(data, dict)
                    and all(gov.same(data.get(k), v) for k, v in expected.items()),
                    "physical action mismatch")
        gov.text(data.get("operation"), "physical operation")
        for field in ("verificationId", "buildSha256", "caseId", "side", "inputSha256"):
            gov.require(field not in data or gov.same(data[field], receipt[field]), "conflicting physical binding")
        frames = row["actionEvidence"]["frames"]
        gov.require(gov.same(step.get("triggerAt"), event["atMs"])
                    and type(frames[i].get("at")) is int and type(frames[i+1].get("at")) is int,
                    "missing physical action timing")
    samples = receipt.get("window")
    gov.require(isinstance(samples, list) and 0 < len(samples) <= r["maxFrames"], "missing live window")
    viewport = row.get("viewport") or spec.get("viewport")
    window = Window(r, events[-2]["atMs"], viewport)
    space = app_content.geometry(spec, side, viewport)
    settled = False
    for sample in samples:
        gov.require(not (settled and window.total >= r.get("initialFrames", r["maxFrames"])),
                    "unnecessary live capture retry")
        gov.require(isinstance(sample, dict) and isinstance(sample.get("tree"), dict), "invalid live sample")
        path = gov.artifact(root, sample.get("image"))
        claim(path)
        ready = window.add_image(sample.get("atMs"), sample.get("treeAtMs"), sample["tree"],
                                 path.read_bytes(), space, sample.get("runtimeState"))
        settled = settled or ready
    tree = row["observations"]["tree"] if inline else gov.strict_json(gov.artifact(root, row["tree"]).read_bytes())
    if r["dispatch"]:
        final = row["actionEvidence"]["frames"][-1]
        gov.require(final["at"] == sample["treeAtMs"] and gov.same(final["tree"], tree),
                    "physical action ended outside final state")
    gov.require(window.last == events[-1]["atMs"] and gov.same(sample["tree"], tree)
                and sample["image"]["sha256"] == media.get("after", media["screenshot"]),
                "unsettled or mismatched final capture")
    if not ready:
        gov.require(window.total == r["maxFrames"], "incomplete live window before final capture")
        problem = Unsettled(side, window)
        problem.details["captureTiming"] = timing_evidence.capture(samples, events[-2]["atMs"])
        try:
            if side == "source":
                gov.require(len({"motionEvidence" in s for s in samples}) == 1, "mixed attribution sources")
            views = ([motion_attribution.supplement(root, s, receipt, claim) for s in samples]
                     if side == "source" else samples)
            motion_attribution.diagnose(problem.details, spec, views, events[-2]["atMs"], viewport, space, side)
            if side == "source":
                motion_attribution.correlate(problem.details, spec, views, receipt, root, claim, space)
        except (KeyError, ValueError, TypeError, OSError, AttributeError):
            for area in problem.details.get("motionRegions", []):
                area.pop("attribution", None)
            problem.details["attributionStatus"] = "UNVERIFIED"
        raise problem
