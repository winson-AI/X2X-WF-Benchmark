"""在同一次验证中，分端核对同一交付组的实测构建与审计产物。"""
from collections import defaultdict

import governance as gov


def validate(spec):
    if "buildGroups" not in spec:
        return
    groups = spec["buildGroups"]
    gov.require(isinstance(groups, dict) and groups and groups.keys() <= {"source", "target"},
                "buildGroups must name source or target")
    for value in groups.values():
        gov.require(gov.text(value, "build group").strip() == value, "invalid build group")
    gov.require("input" in spec, "build groups require frozen input")


def manifest(root, refs, groups):
    """Read the files listed by a build hook or independent auditor."""
    gov.require(isinstance(refs, dict) and set(refs) == set(groups),
                "expected build groups: " + ", ".join(sorted(groups)))
    return {group: dict(path=str(gov.artifact(root, ref)), sha256=ref["sha256"])
            for group, ref in refs.items()}


def confirm(response, expected, stage):
    if "builds" in response:
        gov.require(gov.same(response["builds"], expected), stage + " builds differ from measured builds")


def verify_binding(spec, row, context, run_id, *, inline=False):
    stamp = context["buildSha256"]
    gov.require(row.get("buildSha256", stamp) == stamp, "conflicting observed build: " + spec["id"])
    # Field and behavior receipts already carry the execution binding.
    if "buildContext" in row or (inline and "behaviorEvidence" not in spec and "fieldChecks" not in spec):
        gov.require(gov.same(row.get("buildContext"), dict(context, runId=run_id)),
                    "stale observed build: " + spec["id"])
    return dict(group=spec["buildGroups"][context["side"]], sha256=stamp)


def reconcile(report):
    """Preserve per-path measurements, even for a group that needs recollection."""
    grouped = defaultdict(dict)
    for pid, entry in report.items():
        for side, ref in entry.get("builds", {}).items():
            grouped[side, ref["group"]][pid] = ref["sha256"]
    stamps, conflicts = {}, []
    for (side, group), paths in grouped.items():
        hashes = set(paths.values())
        if len(hashes) == 1:
            stamps.setdefault(side, {})[group] = hashes.pop()
            continue
        conflict = dict(side=side, group=group)
        conflicts.append(dict(conflict, paths=sorted(paths)))
        for pid in paths:
            entry = report[pid]
            entry["route"] = "TEST"
            entry.setdefault("buildConflicts", []).append(conflict)
    return stamps, conflicts


def check_audit(root, measured, audit):
    if not measured:
        return
    refs = audit.get("builds")
    gov.require(isinstance(refs, dict) and refs.keys() == measured.keys(),
                "missing audited builds for measured endpoints")
    for side, expected in measured.items():
        actual = manifest(root, refs[side], expected)
        for group, stamp in expected.items():
            gov.require(actual[group]["sha256"] == stamp, f"audited build differs: {side}/{group}")
