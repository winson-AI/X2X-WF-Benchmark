"""Bounded state polling shared by adapters and independent receipt verification."""
import hashlib
from copy import deepcopy

from interaction_coverage import visible_nodes
import source_sampling
import action_evidence
import app_content
from migration_geometry import viewport_size
import governance as gov


def validate(spec):
    rule = spec["liveExecution"]
    limits = {"minFrames", "quietMs", "timeoutMs", "maxSkewMs", "maxFrames"}
    gov.require("executionChecks" in spec and isinstance(rule, dict)
                and rule.keys() == limits | {"ready", "dispatch"}
                and all(type(rule[k]) is int and rule[k] > 0 for k in limits)
                and 2 <= rule["minFrames"] <= rule["maxFrames"] <= 128
                and rule["quietMs"] <= rule["timeoutMs"]
                and rule["maxSkewMs"] <= rule["timeoutMs"], "invalid live sampling limits")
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
    rule = {k: v[side] if side and isinstance(v, dict) else v for k, v in spec["liveExecution"].items()}
    if side == "source" and "sourceNoise" in spec["visualChecks"]:
        rule["sourceNoise"] = spec["visualChecks"]["sourceNoise"]
    return rule


def dispatch(check, tree, viewport, perform):
    """Check the live receiver immediately before calling the platform driver."""
    action_evidence.guard(check, tree, viewport)
    return perform(deepcopy(check["command"]))


class Unsettled(ValueError):
    """Only a complete, verified capture series can diagnose failure to settle."""
    def __init__(self, side, window):
        self.side = side
        self.details = dict(samples=window.total, consecutive=window.count, changes=window.changes)
        super().__init__(f"{side} unsettled final capture: {self.details}")


class Window:
    def __init__(self, rule, start, viewport=None):
        self.rule, self.start, self.last = rule, start, start
        self.viewport = viewport
        self.key = None
        self.count = self.total = 0
        self.changes = dict(readiness=0, structure=0, pixels=0, noiseBudget=0)

    def add_image(self, at, tree_at, tree, data, space):
        image = app_content.frame(data, space)
        if self.viewport:
            gov.require(image.size == tuple(viewport_size(self.viewport)),
                        "changed live viewport")
        noise = self.rule.get("sourceNoise")
        region = None
        if noise:
            edges = app_content.pixel_bounds(noise)
            region = image.crop(edges)
            image.paste((0, 0, 0, 0), tuple(edges))
        return self.add(at, tree_at, tree, hashlib.sha256(image.tobytes()).hexdigest(), region)

    def add(self, at, tree_at, tree, pixels, region=None):
        r = self.rule
        self.total += 1
        gov.require(type(at) is int and type(tree_at) is int and min(at, tree_at) > self.last
                    and abs(at-tree_at) <= r["maxSkewMs"] and self.total <= r["maxFrames"]
                    and max(at, tree_at)-self.start <= r["timeoutMs"], "invalid live capture interval")
        self.last = max(at, tree_at)
        key = gov.digest(tree), pixels
        matches = [n for n in visible_nodes(tree, self.viewport, public_only=True) if n.get("id") == r["ready"]]
        if len(matches) != 1:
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
    for sample in samples:
        gov.require(isinstance(sample, dict) and isinstance(sample.get("tree"), dict), "invalid live sample")
        path = gov.artifact(root, sample.get("image"))
        claim(path)
        ready = window.add_image(sample.get("atMs"), sample.get("treeAtMs"), sample["tree"],
                                 path.read_bytes(), space)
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
        raise Unsettled(side, window)
