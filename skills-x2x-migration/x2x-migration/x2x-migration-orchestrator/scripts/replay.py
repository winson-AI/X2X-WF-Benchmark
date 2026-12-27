"""按验收项、冻结路径与原输入保留复测义务。"""
import audit_findings
from case_quality import sample
import governance as gov


def final_blockers(state):
    """Read final prerequisites separately from repairs, including archived waiting states."""
    if "finalBlockers" in state:
        return state["finalBlockers"]
    if state["workflowStatus"] == "waiting_external" and all(
            item["status"] == "implemented" for item in state["sliceStates"]):
        return state["reopenQueue"]
    return []


def ensure_retained(state, plan, root=None):
    paths = {p["id"]: p for p in plan["paths"]}
    originals = {state["planSha256"]: paths}
    for row in state.get("pendingReplays", []):
        pid = row["pathId"]
        stamp = row["planSha256"]
        if root is not None and stamp not in originals:
            original = gov.plan_for(root, row)
            originals[stamp] = {p["id"]: p for p in original["paths"]}
        if root is not None:
            gov.require(originals[stamp].get(pid) == paths.get(pid), "changed original path: " + pid)
        gov.require(pid in paths and row["pathSha256"] == gov.digest(paths[pid]),
                    "retain original failed path and input for replay: " + pid)


def _route(row, checks):
    if row["status"] == "BLOCKED":
        return "ENVIRONMENT"
    if any(not c["executed"] or c["exitCode"] is None for c in checks):
        return "TEST"
    layer = (row.get("responsibleLayer") or "").lower()
    if layer in {"source", "test", "data", "environment", "review", "model"}:
        return layer.upper()
    return "IMPLEMENTATION" if any(c["exitCode"] for c in checks) else "REVIEW"


def checks_for(path, row, checks):
    """Resolve a frozen path the same way in replay obligations and read-only history."""
    return [c for c in checks if c["id"] in gov.check_ids(row)
            and path["acceptanceId"] in c["acceptanceIds"]
            and path["acceptanceCheckId"] in c["acceptanceCheckIds"]
            and path["target"] == c["target"] and path["kind"] == c["kind"]]


def _retry_kinds(route, finding):
    """Count each responsibility once, retaining failures measured before a collection error."""
    if route != "TEST":
        return {route}
    missing, failed = set(), set()
    for _, _, category, status in audit_findings.measured(finding):
        if status == "BLOCKED":
            missing.add(category if category in {"SOURCE", "TARGET"} else "TEST")
        elif status == "FAIL":
            failed.add("SOURCE" if category == "SOURCE" else "IMPLEMENTATION")
    return (missing or {"TEST"}) | failed


def exhausted(state):
    """Keep implementation, collection and verification budgets local to the original sample."""
    limit = state["maxAttemptsPerFailure"]
    return {p["acceptanceId"] for p in state["pendingReplays"]
            if p["attempts"] >= limit or any(n >= limit for n in p.get("retryCounts", {}).values())}


def reset_exhausted(state, aids):
    """A new strategy renews exhausted budgets only. The original replay remains required."""
    limit = state["maxAttemptsPerFailure"]
    for row in state["pendingReplays"]:
        if row["acceptanceId"] not in aids:
            continue
        if row["attempts"] >= limit:
            row["attempts"] = 0
        if "retryCounts" in row:
            row["retryCounts"] = {k: n for k, n in row["retryCounts"].items() if n < limit}


def _failures(plan, rows, checks, findings):
    """Attribute failures to frozen paths, retaining the entire item when attribution fails."""
    unassigned = {aid: [] for aid, row in rows.items() if row["status"] == "FAIL"}
    failed = {aid: [c for c in checks if c["id"] in gov.check_ids(rows[aid]) and c.get("exitCode") != 0]
              for aid in unassigned}
    for path in plan["paths"]:
        aid, pid = path["acceptanceId"], path["id"]
        row = rows.get(aid)
        if not row or row["status"] == "PASS":
            continue
        if aid in unassigned:
            unassigned[aid].append(path)
        matched = checks_for(path, row, checks)
        if (failed.get(aid) and matched and pid not in findings
                and all(c["executed"] and c["exitCode"] == 0 for c in matched)):
            continue
        route = findings[pid]["route"] if pid in findings else _route(row, matched)
        if not route:
            continue
        unassigned.pop(aid, None)
        yield path, matched, route
    for aid, paths in unassigned.items():
        gov.require(paths, "failed acceptance has no frozen path: " + aid)
        for path in paths:
            yield path, failed[aid], "TEST"


def record(state, plan, document, findings, *, passed):
    """An unscoped failure retains all samples of the affected check. Only full validation clears it."""
    rows = {r["acceptanceId"]: r for r in document["acceptanceResults"]}
    pending = {r["pathId"]: r for r in state.get("pendingReplays", [])}
    if passed:
        ensure_retained(state, plan)
        state["pendingReplays"] = [r for r in pending.values() if r["acceptanceId"] not in rows
                                   or (r["final"] and state["workflowStatus"] != "final_validating")]
        return False
    for path, checks, route in _failures(plan, rows, document.get("checks", []), findings):
        aid, pid = path["acceptanceId"], path["id"]
        kinds = _retry_kinds(route, findings.get(pid, {}))
        gov.require(rows[aid]["status"] != "BLOCKED" or "IMPLEMENTATION" not in kinds,
                    "BLOCKED contradicts measured IMPLEMENTATION failure: " + pid)
        original = pending.setdefault(pid, dict(
            acceptanceId=aid, pathId=pid, pathSha256=gov.digest(path),
            inputSha256=sample(path), planSha256=state["planSha256"],
            firstFailure=state["revision"], attempts=0, final=False))
        if state["workflowStatus"] == "final_validating":
            original["final"] = True
        original.update(route=route, checkIds=[c["id"] for c in checks],
                        lastFailure=state["revision"])
        if rows[aid]["status"] == "FAIL":
            if "IMPLEMENTATION" in kinds:
                original["attempts"] += 1
            for kind in sorted(kinds - {"IMPLEMENTATION"}):
                counts = original.setdefault("retryCounts", {})
                counts[kind] = counts.get(kind, 0) + 1
    state["pendingReplays"] = list(pending.values())
    return bool(exhausted(state).intersection(rows))


def groups(state, aids):
    """Compatible failures can share a repair, never a proof."""
    groups = {}
    for item in state.get("pendingReplays", []):
        if item["acceptanceId"] in aids:
            key = (item["acceptanceId"], item["inputSha256"], item["route"])
            group = groups.setdefault(key, dict(acceptanceId=key[0], inputSha256=key[1],
                                                 route=key[2], paths=[]))
            group["paths"].append(item)
    return list(groups.values())
