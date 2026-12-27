"""Bind file-backed measurements to one execution before normal verification."""
from collections import defaultdict

import action_evidence
import behavior_evidence
import field_checks
import governance as gov
from governance import require


class Conflict(ValueError):
    """Contradictory measurements cannot establish an implementation defect."""

    def __init__(self, side, affected):
        self.issues = [dict(caseId=pid, side=side, route="REVIEW", slot=slot,
                            reason="conflicting-observations") for pid, slot in sorted(affected)]
        ids = sorted({item["caseId"] for item in self.issues})
        slots = sorted({item["slot"] for item in self.issues})
        super().__init__(f"{side} conflicting observations: {ids} {slots}")


MEDIA_FILES = frozenset({"screenshot", "video", "after"})
_PRESENTATION = MEDIA_FILES | {"tree", "components", "interaction", "resources"}


def media_channels(spec):
    import fidelity_checks
    channels = fidelity_checks.required_channels(spec)
    if "plannedCaseId" in spec:
        channels.update((MEDIA_FILES | {"tree"}).intersection(spec.get("channels", [])))
    if spec.get("behaviorEvidence", {}).get("capture"):
        channels.update(("tree", "screenshot"))
    if "fieldChecks" in spec or "interactionCoverage" in spec:
        channels.add("tree")
    return channels


def matches_baseline(values, keys, stamp):
    """Compare the old channels exactly while allowing independently measured additions."""
    return values.keys() >= set(keys) and gov.digest({key: values[key] for key in keys}) == stamp


def value_channels(spec, *, single=False):
    """Slices bind the actual tree as a separate file. Media always has its own verifier."""
    return [key for key in spec.get("channels", []) if isinstance(key, str)
            and key not in MEDIA_FILES and (single or key != "tree")]


def _slots(spec, single):
    if single or "plannedCaseId" in spec:
        yield from ("channel:" + key for key in value_channels(spec, single=single))
    if not single:
        yield from media_channels(spec)
    for key, slot in (("behaviorEvidence", "behaviorEvidence"), ("actionChecks", "actionEvidence"),
                      ("fieldChecks", "fieldValues")):
        if key in spec:
            yield slot
    if field_checks.needs_before(spec) or "actionChecks" in spec:
        yield "beforeTree"
    if "actionChecks" in spec:
        yield "afterTree"


def validate(spec, *, single):
    if "observationSources" not in spec:
        require("observationAgreement" not in spec, "agreement requires observationSources")
        return
    sources = spec["observationSources"]
    require(isinstance(sources, dict) and sources and sources.keys() <= {"source", "target"}
            and "input" in spec, "invalid observationSources")
    field_checks.validate(spec)
    allowed = set(_slots(spec, single))
    for probes in sources.values():
        require(isinstance(probes, dict) and probes, "expected observation probes")
        for name, slots in probes.items():
            require(gov.text(name, "probe").strip() == name and isinstance(slots, list) and slots
                    and all(isinstance(k, str) for k in slots) and len(slots) == len(set(slots)),
                    "invalid observation slots")
            keys = set(slots)
            if "treeOrigin" in keys:
                require(("channel:tree" if single else "tree") in keys, "treeOrigin requires a tree")
                keys.remove("treeOrigin")
            require(keys <= allowed, "undeclared observation slot")
    if "observationAgreement" in spec:
        rule = spec["observationAgreement"]
        require(isinstance(rule, dict) and rule.keys() == {"group", "slots"}, "invalid observationAgreement")
        require(gov.text(rule["group"], "agreement group").strip() == rule["group"],
                "invalid agreement group")
        comparable = {"fieldValues", "behaviorEvidence", "channel:logic", "channel:api"}
        if single or "plannedCaseId" in spec:
            # Project-specific business outputs must also have an independent oracle.
            comparable.update("channel:" + k for k in spec.get("expected", {}) if k not in _PRESENTATION)
        keys = rule["slots"]
        require(isinstance(keys, list) and keys and all(isinstance(k, str) for k in keys)
                and len(set(keys)) == len(keys) and set(keys) <= comparable
                and all(set(keys) <= set().union(*probes.values()) for probes in sources.values()),
                "agreement requires declared business observations")


def _file(root, ref, files, claim):
    require(isinstance(ref, dict) and ref.keys() == {"path", "sha256"}, "invalid observation reference")
    path = gov.artifact(root, ref)
    require(ref["path"] not in files, "reused observation file")
    if claim:
        claim(path)
    files[ref["path"]] = ref["sha256"]
    return path


def _slot(row, key):
    if key.startswith("channel:"):
        return row["observations"], key.partition(":")[2]
    return row, key


def resolve(root, spec, side, row, ctx, *, inline=False, claim=None):
    """Rebuild the row without mutating raw evidence or importing collection verdicts."""
    probes = spec.get("observationSources", {}).get(side)
    if not probes:
        require("observationRefs" not in row, "unexpected observationRefs")
        return row, {}
    refs = row.get("observationRefs")
    require(isinstance(refs, dict) and refs.keys() == probes.keys(), "missing or unexpected observation probe")
    binding = dict(ctx, runId=gov.text(row.get("runId"), "runId"))
    require(all(row.get(k, v) == v for k, v in binding.items()), "mixed observation context")
    for key in ("buildContext", "fieldContext"):
        require(key not in row or gov.same(row[key], binding), "mixed observation context")
    merged, files = dict(row), {}
    if inline or "plannedCaseId" in spec:
        require(isinstance(row.get("observations", {}), dict), "invalid observations")
        merged["observations"] = dict(row.get("observations", {}))
    conflicts = set()
    for name, slots in probes.items():
        doc = gov.read(_file(root, refs[name], files, claim))
        values = doc.pop("values", None)
        require(gov.same(doc, dict(binding, probe=name)), "stale or mixed observation: " + name)
        require(isinstance(values, dict) and values.keys() == set(slots), "missing or unexpected probe value")
        if "treeOrigin" in values:
            origin = values.pop("treeOrigin")
            require(isinstance(origin, dict) and origin.keys() == {"raw", "treeSha256"},
                    "invalid tree origin")
            raw = _file(root, origin["raw"], files, claim)
            if inline:
                tree = values["channel:tree"]
            else:
                normalized = gov.artifact(root, values["tree"])
                require(not raw.samefile(normalized), "raw and normalized tree must be distinct")
                tree = gov.read(normalized)
            require(gov.digest(tree) == origin["treeSha256"], "unbound normalized tree")
        for key, value in values.items():
            target, field = _slot(merged, key)
            if field not in target:
                target[field] = value
            elif gov.same(target[field], value):
                continue
            elif not inline and key in MEDIA_FILES | {"tree", "beforeTree", "afterTree"}:
                # Keep the first reference for the normal media checks. Bind every extra copy.
                original = gov.artifact(root, target[field])
                other = _file(root, value, files, claim)
                matches = (target[field]["sha256"] == value["sha256"] if key in MEDIA_FILES
                           else gov.same(gov.read(original), gov.read(other)))
                if not matches:
                    conflicts.add(key)
            else:
                conflicts.add(key)
    if conflicts:
        raise Conflict(side, [(spec["id"], slot) for slot in conflicts])
    return merged, files


def fingerprint(spec, side, row, build):
    """Compare only opted-in, deterministic projections. Each path still needs its own run."""
    rule = spec.get("observationAgreement")
    if not rule or side not in spec["observationSources"]:
        return None
    basis = {k: spec[k] for k in ("input", "stateId", "actions", "steps", "when")
             if k in spec}
    if "runtimeSession" in spec:
        session = spec["runtimeSession"]
        basis["session"] = [session["entry"][side], session["initialState"]]
    if "actionChecks" in spec:
        basis["receivers"] = [action_evidence.dispatch_requirements(step, side) for step in spec["actionChecks"]]
        if any(step.get("event") for step in spec["actionChecks"]):
            basis["intervals"] = [step["event"].get("intervalMs") for step in spec["actionChecks"]]
    if isinstance(spec.get("when"), dict):
        # Conjuncts have no order. The order of actions and event payloads still matters.
        rules = spec["when"].get("all", [spec["when"]])
        basis["when"] = sorted({gov.digest(clause) for clause in rules})
    basis.update(group=rule["group"], build=build, side=side)
    values = {}
    for key in rule["slots"]:
        source, field = _slot(row, key)
        value = source[field]
        if key == "behaviorEvidence":
            value = behavior_evidence.fingerprint(value)
        values[key] = gov.digest(value)
    return dict(basis=gov.digest(basis), values=values)


def reconcile(report):
    """Mark all observations in a conflicting group, including across validation commands."""
    groups = defaultdict(dict)
    for pid, item in report.items():
        for side, mark in item.get("agreements", {}).items():
            for slot, value in mark["values"].items():
                groups[side, mark["basis"], slot][pid] = value
    for (side, _, slot), values in groups.items():
        if len(set(values.values())) > 1:
            for pid in sorted(values):
                item = report[pid]
                if item.get("route") not in ("TEST", "DATA", "ENVIRONMENT"):
                    item["route"] = "REVIEW"
                item.setdefault("observationConflicts", []).append(dict(
                    side=side, slot=slot, paths=sorted(values)))
