"""A failed run may supply frozen replay inputs, never a delivery verdict."""
import json
import re
from pathlib import Path

import audit_findings
import delivery_review
import governance as gov


def signature(gaps):
    return gov.digest(sorted(gov.digest([g["id"], g["channel"], g.get("actual"), g.get("reason")])
                             for g in gaps))


def _pending(root, files, result, history):
    # An interruption before a complete comparison cannot discharge a previous failure.
    rounds = {int(match[1]): name for name in files
              if (match := re.fullmatch(r"attempt-([0-9]{2,})/gaps\.json", name))}
    last = max(rounds, default=0)
    if rounds:
        gaps = gov.strict_json(gov.local(root, rounds[last]).read_text())
        pending = [dict(caseId=g["id"], channel=g["channel"], route=g["remediation"]) for g in gaps]
    else:
        pending = list(history.get("pending", []))
    # A later failed collection may have prevented writing the aggregate gaps. Recover
    # already verified native failures without treating a partial series as progress.
    for path in sorted(files):
        # A comparator can stop after the current attempt wrote only a partial gaps file.
        # Files under an adapter's case directory must never supply controller decisions.
        match = re.fullmatch(r"attempt-([0-9]{2,})/(?:sample-[0-9]{2,}/)?sample-gaps\.json", path)
        if match and int(match[1]) >= last:
            for gap in gov.strict_json(gov.local(root, path).read_bytes()):
                item = dict(caseId=gap["id"], channel=gap["channel"],
                            route=audit_findings.route(dict(gap, route="IMPLEMENTATION")))
                if item not in pending:
                    pending.append(item)
    for cid, repair in result.get("eventRepairs", {}).items():
        for issue in repair.get("differences", []):
            if issue.get("measurement") == "FAIL":
                pending.append(dict(caseId=cid, channel=issue["channel"], route=issue["remediation"]))
    for issue in result.get("auditFindings", {}).values():
        for cid in issue["acceptanceIds"]:
            item = dict(caseId=cid, channel="audit", route=issue["remediation"])
            if item not in pending:
                pending.append(item)
    evaluation = result.get("evaluation", {})
    if evaluation.get("mode") == "optimize":
        for issue in evaluation.get("issues", []):
            if not issue.get("required", True):
                continue
            attribution = issue
            if issue["route"] == "IMPLEMENTATION":
                attribution = dict(category=issue["dimension"].upper())
            elif issue["route"] == "TEST" and issue["action"] == "supplement":
                # A missing capture is not an independent audit requiring a stronger test.
                attribution = dict(route="TARGET")
            action = dict(caseId=issue["caseId"], channel="evaluation", route=audit_findings.route(attribution))
            if action not in pending:
                pending.append(action)
    return pending


def pending_calls(history, tracked):
    return {(item["caseId"], item["channel"][5:]) for item in history.get("pending", [])
            if item["channel"].startswith("fact:")} & tracked


def update_calls(open_calls, gaps, verified, tracked):
    """An equal return value alone cannot retire a previously different call."""
    open_calls.difference_update(verified)
    open_calls.update(tracked.intersection((gap["id"], gap["channel"][5:]) for gap in gaps
                                           if gap["channel"].startswith("fact:")))


def budget(history, attempt, limit, signatures, pending, calls):
    items = {(r["caseId"], r["channel"], r["route"]) for r in pending}
    items.update((cid, "fact:" + fid, "REPAIR_BEHAVIOR") for cid, fid in calls)
    consumed = history.get("consumed", 0) + attempt
    gov.require(0 < consumed <= limit, "invalid repair budget")
    return dict(limit=limit, consumed=consumed, remaining=limit-consumed,
                strategies=history.get("strategies", []), signatures=sorted(signatures),
                pending=[dict(caseId=cid, channel=channel, route=route) for cid, channel, route in sorted(items)])


def capture(root, result, cases, stamps, attempt, link, previous, limit, before, calls):
    files = {}
    for name, stamp in stamps.items():
        file = Path(name)
        if file.is_relative_to(root):
            key = file.relative_to(root).as_posix()
            gov.require(gov.sha(gov.local(root, key)) == stamp, "changed recovery evidence")
            files[key] = stamp
    gov.require({"freeze.json", "test-design.json", "acceptance-policy.json"} <= files.keys(),
                "incomplete freeze")
    history = link.get("recovery", {})
    signatures = set(previous)
    if result.get("gaps"):
        signatures.add(signature(result["gaps"]))
    pending = _pending(root, files, result, history)
    return dict(root=str(root), files=files, resultSha256=gov.digest(result),
                targetBefore=before, targetAfter=gov.manifest(root / "target"),
                caseIds=sorted(c["id"] for c in cases), parent=link.get("parent"),
                **budget(history, attempt, limit, signatures, pending, calls))


def verify(root, result):
    file = gov.local(root, "recovery.json")
    gov.require(gov.sha(file) == result["recoverySha256"], "changed recovery record")
    record = gov.read(file)
    actual = {k: v for k, v in result.items() if k not in {"recoverySha256", "runRoot", "artifactPair"}}
    if result.keys() & {"runRoot", "artifactPair"}:
        route = gov.read(gov.local(root, "route.json"))
        gov.require(result.get("runRoot") == route["runRoot"] == str(root)
                    and gov.same(result.get("artifactPair"), route["artifactPair"]), "changed recovery workspace")
    sources = {k[7:]: v for k, v in record["files"].items() if k.startswith("source/")}
    gov.require(record["root"] == str(root) and gov.digest(actual) == record["resultSha256"]
                and gov.manifest(root / "source") == sources
                and (root / "target").is_dir() and gov.manifest(root / "target") == record["targetAfter"]
                and all(gov.sha(gov.local(root, k)) == v for k, v in record["files"].items()
                        if not k.startswith("source/")),
                "changed failed run")
    return record


def describe(report, root, result):
    if not result.get("recoverySha256") or result.get("fallback"):
        return
    try:
        record = verify(root, result)
    except (OSError, ValueError, KeyError, TypeError, RuntimeError):
        report["recovery"] = dict(status="INVALID")
        return
    remaining = record["limit"] - record["consumed"]
    state = "AVAILABLE" if remaining > 0 else "EXHAUSTED"
    if any(row["route"] == "REANALYZE" for row in record["pending"]):
        state = "REPLAN"
    if (root / "recovery-use.json").exists():
        state = "CLAIMED"
    report["recovery"] = dict(status=state, parent=result["recoverySha256"], remaining=remaining,
                              consumed=record["consumed"], pending=record["pending"], caseIds=record["caseIds"])
    if state == "AVAILABLE":
        report["nextActions"] = sorted(set(report["nextActions"]) | {"REPLAN"})


def bind(report, root, strategy, outstanding):
    state = report.get("recovery", {})
    gov.require(state.get("status") == "AVAILABLE", "no eligible iteration from this assessment")
    strategy = " ".join(gov.text(strategy, "recovery strategy").split())
    result = gov.read(gov.local(root, "result.json"))
    record = verify(root, result)
    gov.require(state["parent"] == result["recoverySha256"] and strategy not in record["strategies"],
                "stale recovery or repeated strategy")
    recovery = dict(state, strategies=[*record["strategies"], strategy], signatures=record["signatures"])
    link = dict(parent=state["parent"], recovery=recovery, recoveryRoot=str(root), requiresChange=False,
                openFindings=result.get("auditFindings", {}),
                outstanding=outstanding, assessmentSha256=gov.digest(report), actions=report["nextActions"])
    if result.get("eventRepairs"):
        link["eventRepairs"] = result["eventRepairs"]
    tasks = sorted(k for k in record["files"] if k.startswith("attempt-") and k.endswith("/repair-tasks.json")
                   and k.count("/") == 1)
    if tasks:
        link["repairTasks"] = gov.read(gov.local(root, tasks[-1]))
    return link, record


def claim(link, out):
    """Exclusively consume a checkpoint only once the new source freeze has succeeded."""
    if "recovery" in link:
        root = Path(link["recoveryRoot"])
        result = gov.read(gov.local(root, "result.json"))
        if "repairBudget" in result:
            proof = gov.local(root, "delivery.json")
            gov.require(gov.sha(proof) == link["parent"] == result.get("deliverySha256")
                        and gov.same(result["repairBudget"], link["recovery"])
                        and delivery_review.run_report(root)["evidenceStatus"] == "CURRENT",
                        "changed review parent")
        else:
            gov.require(result["recoverySha256"] == link["parent"], "changed recovery parent")
            verify(root, result)
        with (root / "recovery-use.json").open("x") as stream:
            json.dump(dict(child=str(out), parent=link["parent"]), stream)
