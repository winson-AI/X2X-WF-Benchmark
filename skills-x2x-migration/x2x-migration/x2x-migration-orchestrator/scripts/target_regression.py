"""Measure existing target behavior in disposable copies before and after migration."""
import case_quality
import governance as gov
import project_probe
import entry_inventory
from governance import require


def configure(options, files, base, catalog=None):
    """Only explicitly configured project probes run. Planning never executes them."""
    rows = options.get("regressions", [])
    require(isinstance(rows, list), "target regressions must be an array")
    checks = {}
    for row in rows:
        require(isinstance(row, dict) and {"id", "files", "command"} <= row.keys()
                <= {"id", "files", "command", "input", "capabilityIds"}, "invalid target regression")
        key = gov.text(row["id"], "target regression ID")
        names, command = row["files"], row["command"]
        require(key not in checks and isinstance(names, list) and names
                and all(isinstance(n, str) for n in names) and len(set(names)) == len(names)
                and set(names) <= files.keys(), "duplicate regression or unknown target dependency")
        pins = project_probe.pins(command, base)
        if "capabilityIds" in row:
            ids = row["capabilityIds"]
            require(isinstance(ids, list) and ids and all(isinstance(i, str) and i in (catalog or {})
                    and catalog[i]["file"] in names for i in ids) and len(ids) == len(set(ids)),
                    "invalid regression capability binding")
            require(not any(catalog[i].get("sourceCaseIds") for i in ids),
                    "use source cases for mapped capabilities, split target-only probes")
            names = sorted(set(names).union(*(catalog[i].get("dependencies", []) for i in ids)))
        checks[key] = dict(row, pins=pins, files=names)
    return checks


_strength = case_quality.measurement_strength


def _observe(check, tree, names, base, levels):
    request = dict(id=check["id"], input=check.get("input"))
    proc = project_probe.execute(check, tree, names, base, request)
    if proc.returncode:
        return None
    reply = gov.strict_json(proc.stdout)
    require(isinstance(reply, dict) and reply.get("ok") is True
            and reply.get("id", check["id"]) == check["id"]
            and case_quality.has_evidence(reply.get("observed"), named=True, allow_boolean=True),
            "missing or mismatched target regression observation: " + check["id"])
    case_quality.completed(reply)
    if check.get("capabilityIds"):
        values = reply["observed"]
        require(isinstance(values, dict) and all(case_quality.has_evidence(
            values.get(i), named=True, allow_boolean=True) for i in check["capabilityIds"]),
            "missing individual capability observations")
    if levels is not None:
        observations = [reply["observed"][i] for i in check.get("capabilityIds", [])] or [reply["observed"]]
        levels[check["id"]] = min(map(_strength, observations),
                                  key=("presence", "invocation", "behavior").index)
    return gov.digest(reply["observed"])


def measure(snapshot, tree, base, *, writes=(), baseline=None, affected=None, unavailable=None, levels=None):
    checks = snapshot.get("regressions", {})
    if baseline is not None:
        require(checks.keys() == baseline.keys(), "target regression baseline changed")
    names = set(snapshot["files"]) | set(writes)
    measured = {}
    for key, check in checks.items():
        if affected is not None and set(check["files"]).isdisjoint(affected):
            continue
        try:
            mark = _observe(check, tree, names, base, levels)
        except (ValueError, OSError) as exc:
            if baseline is None or unavailable is None:
                raise
            unavailable[key] = exc
            continue
        require(baseline is not None or mark, "target baseline failed: " + key)
        measured[key] = mark
    return measured


def owners(check, mapping):
    affected = set(check["files"])
    return [cid for cid, files in mapping.items() if affected.intersection(files)] or list(mapping)


def failures(baseline, measured):
    return [key for key, value in measured.items() if value is None or value != baseline[key]]


def uncovered(snapshot, changed, passed, impact=None):
    covered = {cid for key in passed for cid in snapshot["regressions"][key].get("capabilityIds", [])}
    missing = {}
    for key, cap in snapshot.get("capabilities", {}).items():
        affected = set(changed).intersection([cap["file"], *cap.get("dependencies", [])])
        if affected and not cap.get("sourceCaseIds") and key not in covered:
            missing[key] = sorted(affected)[0]
    for name, delta in (impact or {}).items():
        for symbol in delta["removed"]:
            missing[name + "#" + symbol] = name
    return missing


def verify_slice(state, ctx, plan, *, final=False):
    snapshot = plan.get("planning", {}).get("target", {})
    changed = {name for name, stamp in state["baseline"].items()
               if name in snapshot.get("files", {}) and stamp != snapshot["files"][name]}
    impact = entry_inventory.impact(snapshot, ctx.target, changed)
    missing = uncovered(snapshot, changed, snapshot.get("regressions", {}), impact)
    require(not missing, "unverified target capabilities: " + ", ".join(sorted(missing)))
    if not snapshot.get("regressions"):
        return
    writes = {name for task in plan["tasks"] for name in task["writeFiles"]}
    measured = measure(snapshot, ctx.target, ctx.base, writes=writes, baseline=state["targetBaseline"],
                       affected=None if final else state["baseline"])
    failed = failures(state["targetBaseline"], measured)
    require(not failed, "target regression failed: " + ", ".join(failed))
    state["targetRegression"] = measured


def _entry_coverage(target, name, passed, source_cases, delta):
    """An explicit capability binding can discharge only the corresponding obligation."""
    inventory = target["entries"][name]
    remaining = set(inventory["symbols"])
    if inventory.get("dynamic") or not remaining:
        return "review"  # Computed registrations require a reviewed inventory.

    def cover(row):
        if row.get("file") == name and inventory["symbols"].get(row["symbol"]) == row["line"]:
            remaining.discard(row["symbol"])

    for cap in target["capabilities"].values():
        if cap.get("sourceCaseIds") and source_cases.issuperset(cap["sourceCaseIds"]):
            cover(cap)
    if not remaining and inventory["complete"]:
        return "source"
    # Per-case decisions distinguish mapped symbols from independent consumers.
    for cid, row in target["decisions"].items():
        if cid in source_cases:
            cover(row)
    probes = [check for key, check in target.get("regressions", {}).items() if key in passed and name in check["files"]]
    for probe in probes:
        for ref in probe.get("capabilityIds", []):
            cover(target["capabilities"][ref])
    if remaining:
        # A file probe cannot identify one of several consumers or excuse a modified export.
        if (len(remaining) != 1 or not any("capabilityIds" not in p for p in probes)
                or not remaining.isdisjoint(delta.get("changedDeclarations", []))):
            return "review"
    return "regression" if probes else "review"


def behavioral_passes(results):
    return {r["id"] for r in results if r["status"] == "PASS" and r["evidenceKind"] == "behavior"}


def summary(target, changed, before, after, current, source_cases=(), impact=None, levels=None):
    """A changed file earns regression coverage only from matching, current measurements."""
    before, after = before or {}, after or {}
    checks = target.get("regressions", {})
    results = []
    covered = set()
    for key, check in checks.items():
        level = "behavior" if levels is None else levels.get(key, "unknown")
        status = "UNTESTED"
        if current and before.get(key) and after.get(key) == before[key]:
            status = "PASS"
            if level == "behavior":
                covered.update(check["files"])
        elif key in after and key in before and before[key] != after[key]:
            status = "FAIL"
        results.append(dict(id=key, files=check["files"], status=status, evidenceKind=level))
    passed = behavioral_passes(results)
    for name in set(changed).intersection(target.get("entries", {})):
        status = _entry_coverage(target, name, passed, set(source_cases) if current else set(),
                                 (impact or {}).get(name, {}))
        if status == "source":
            covered.add(name)
        elif status == "review":
            covered.discard(name)
    missing = sorted(set(changed).intersection(target.get("files", {})) - covered)
    return results, missing
