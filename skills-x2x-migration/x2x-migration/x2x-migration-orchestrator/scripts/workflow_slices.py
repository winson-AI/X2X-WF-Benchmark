"""Evaluate each verified slice path, including command assertions without a visual transport."""
import evidence
import governance as gov
import replay
import stability
import state_effects
import workflow_evaluation as workflow


def _project(root, spec, side, raw):
    row = evidence.resolve_sources(root, spec, side, raw)[0]
    values = dict(row.get("observations", {}))
    if "tree" in spec.get("channels", []) and "plannedCaseId" in spec:
        ref = row.get("afterTree") or row["tree"]
        values["tree"] = gov.read(gov.artifact(root, ref))
    return values


def assess(root, state, model, document, passed):
    plan = state["workflowPlan"]
    workflow.check(plan)
    cases = {c["id"]: c for c in plan["planning"]["request"]["cases"]}
    active = {r["acceptanceId"]: r for r in document["acceptanceResults"]}
    outcomes = (model.get("scenarioRound") or {}).get("outcomes", {})
    routed = evidence.routed_plan(root, state, model["plan"])
    final = state["workflowStatus"] == "final_validating"
    revision = state["revision"]
    feedback = dict(state.get("workflowFeedback", {})) if not final else {}
    for spec in model["plan"]["paths"]:
        pid, aid = spec["id"], spec["acceptanceId"]
        if aid not in active:
            continue
        case = cases[pid]
        gov.require(case["source"] == gov.digest(spec), "changed workflow path: " + pid)
        row = outcomes.get(pid)
        checks = replay.checks_for(spec, active[aid], document["checks"])
        if not passed and (not row or row["route"] not in (None, "IMPLEMENTATION")
                           or not checks or not all(c["executed"] for c in checks)):
            feedback[pid] = dict(status="BLOCKED", route=(row or {}).get("route") or "TEST")
            continue
        gov.require(row and checks and all(c["executed"] for c in checks), "missing workflow proof: " + pid)
        codes = [c["exitCode"] for c in checks]
        count = routed.get("targetSamples", 1) if "input" in spec else 1
        source, targets = {}, [{}]
        if "input" in spec:
            gov.require(len(checks) == 1, "ambiguous workflow path")
            receipt = gov.command_receipt(root, state, checks[0])
            raw = gov.read(gov.artifact(root, receipt["observations"]))[pid]
            # The command's effective exit includes all sibling paths. Only the original
            # process exit is shared. Attribute measured defects to the failing sample.
            codes = [receipt["commandExitCode"]]
            source = _project(root, spec, "source", raw["source"])
            targets = stability.targets(raw, count)
        samples = model["verifiedSamples"].get(pid, []) if "input" in spec else [dict(checks={})]
        gov.require(0 < len(samples) <= count and (not passed or len(samples) == count),
                    "incomplete workflow samples: " + pid)
        receipts = []
        for index, sample in enumerate(samples, 1):
            target = _project(root, spec, "target", targets[index-1]) if "input" in spec else {}
            route = row["route"] if index == len(samples) else None
            pair = workflow.pair(case, source, target, [row, checks, index, sample], route, codes,
                                 row.get("goals"), index - 1, verified=sample["checks"])
            if "signals" in sample:
                pair["signals"] = sample["signals"]
            record = workflow.assess(plan, {pid: pair}, revision, index, count, state["baseline"], final)
            receipts.append(record)
        if passed:
            gov.require(all(r["reply"]["result"]["accepted"] for r in receipts),
                        "required evaluation rejected path: " + pid)
        decisions = [r["reply"]["result"]["rows"][pid] for r in receipts]
        worst = next((d for d in decisions if d["route"]), decisions[-1])
        feedback[pid] = dict(receipts=receipts, status=worst["status"], route=worst["route"])
        prior = state.get("effectHistory", {}).get(pid)
        files = state.get("productionBindings", {}).get(aid, {}).get("files", {})
        report = state_effects.decision(receipts, pid, prior, files=files, build=row.get("build"))
        if report:
            state.setdefault("effectHistory", {})[pid] = report
            feedback[pid].update(effectDecision=report, effectRepairs=state_effects.guidance(spec, report))
            gov.require(not passed or report["decision"] not in state_effects.REVIEW,
                        "effect requires review before approval: " + pid)
    state["workflowFeedback"] = feedback


def verify(state, plan, count):
    frozen = state["workflowPlan"]
    paths = {p["id"]: p for p in plan["paths"]}
    feedback = state["workflowFeedback"]
    gov.require(set(frozen["planning"]["reply"]["result"]) == paths.keys() == feedback.keys(), "incomplete final evaluation")
    for pid, spec in paths.items():
        expected = workflow.descriptor(spec, False)
        gov.require(gov.same(frozen["planning"]["reply"]["result"][pid],
                             {k: v for k, v in expected.items() if k != "id"}),
                    "changed workflow path")
        gov.require(feedback[pid]["status"] == "PASS" and feedback[pid]["route"] is None,
                    "contradictory final workflow status")
        workflow.verify(frozen, feedback[pid]["receipts"], {pid}, state["revision"] - 1,
                        count if "input" in spec else 1, candidate=state["baseline"])


def work(state, plan):
    frozen = state["workflowPlan"]
    obligations = frozen["planning"]["reply"]["result"]
    active = {p["id"]:p for p in plan["paths"] if p["acceptanceId"] in state["activeAcceptanceIds"]}
    pending = {}
    for pid, entry in state.get("workflowFeedback", {}).items():
        if pid in active and entry["route"]:
            pending[pid] = dict(route=entry["route"], samples=[
                item["reply"]["result"]["rows"][pid] for item in entry.get("receipts", [])])
            pending[pid]["scope"] = dict(
                anchor=active[pid].get("anchor"),
                targets=state.get("productionBindings", {}).get(
                    active[pid]["acceptanceId"], {}).get("files", {}))
            if "effectDecision" in entry:
                pending[pid].update(effectDecision=entry["effectDecision"], effectRepairs=entry["effectRepairs"])
    return dict(plan=gov.digest(frozen), cases={pid: obligations[pid] for pid in sorted(active)}, pending=pending)
