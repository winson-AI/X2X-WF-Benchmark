"""Evaluate verified slice observations before approval and reconcile additional metrics."""
import evidence
import governance as gov
import stability
import workflow_evaluation
import workflow_slices


def _plan(root, entry):
    stamp = entry["planSha256"]
    path = gov.local(root, "frozen/" + stamp + ".json")
    gov.require(gov.sha(path) == stamp, "changed evaluation plan")
    return gov.read(path)


def freeze(context, state, plan, write):
    import application_probe
    for spec in plan["paths"]:
        application_probe.preflight(spec, context.cfg, context.base)
    state["workflowPlan"] = workflow_evaluation.prepare(context.cfg, plan["paths"], context.base, single=False)
    state.pop("workflowFeedback", None)
    if context.route.get("effectHistory"):
        state.setdefault("effectHistory", context.route["effectHistory"])
    policy = context.cfg.get("policy", {})
    if "evaluation" not in policy:
        return
    import evaluation
    frozen = evaluation.preflight(policy, plan["paths"], context.base, routing=context.cfg.get("routing"),
                                  single=False)
    if not frozen:
        return
    cases = frozen["cases"]
    entry = state.setdefault("evaluation", dict(paths={}, offsets={}, pending={}))
    if frozen["mode"] == "optimize":
        gov.require(not frozen.get("error"), "evaluation preflight: " + str(frozen.get("error")))
        gov.require(entry.get("cases", {}).keys() <= cases.keys(), "retain required evaluation paths")
    if context.route.get("evaluationHistory"):
        entry["inherited"] = {k: v for k, v in context.route["evaluationHistory"].items() if k in cases}
    if "planSha256" in entry:
        previous = _plan(context.root, entry)
        for pid in list(entry["paths"]):
            if pid not in cases or not gov.same(previous["obligations"].get(pid), frozen["obligations"].get(pid)):
                gov.require(pid not in entry["pending"], "retain unresolved evaluation path: " + pid)
                del entry["paths"][pid], entry["offsets"][pid]
    file = gov.local(context.root, "evaluation/plan-r%d.json" % state["revision"])
    write(file, frozen)
    entry.update(mode=frozen["mode"], cases=cases, coverage=frozen["coverage"], planSha256=gov.snapshot(context.root, file),
                 excluded=frozen["excluded"], unavailable=frozen["unavailable"], error=frozen.get("error"))
    gov.require(gov.same(frozen, _plan(context.root, entry)), "evaluation plan changed during preflight")


def report(state):
    """Publish diagnostics and artifact offsets, leaving raw proof in the committed state."""
    import evaluation_feedback
    entry = state["evaluation"]
    result = {k: v for k, v in entry.items() if k not in ("paths", "inherited", "coverage")}
    result["paths"] = {}
    for pid in entry["cases"]:
        summary = entry["paths"].get(pid)
        item = result["paths"][pid] = evaluation_feedback.describe(entry, summary, pid)
        if summary:
            item["artifacts"] = [_folder_name(entry["offsets"][pid], pid, index) + "/record.json"
                                 for index, record in enumerate(summary["records"], 1) if "proof" in record]
    return result


def work(state, plan):
    entry = state.get("evaluation")
    if entry:
        cases = {p["id"]: entry["cases"][p["id"]] for p in plan["paths"]
                 if p["acceptanceId"] in state["activeAcceptanceIds"] and p["id"] in entry["cases"]}
        if cases:
            return dict(mode=entry["mode"], planSha256=entry["planSha256"], cases=cases,
                        pending={k: v for k, v in entry["pending"].items() if k in cases})


def exhausted(state, *, reset=False):
    due = set()
    for item in state.get("evaluation", {}).get("pending", {}).values():
        if item["attempts"] >= state["maxAttemptsPerFailure"] and not item.get("awaitingFinal"):
            due.add(item["acceptanceId"])
            if reset and item["acceptanceId"] in state["activeAcceptanceIds"]:
                item["attempts"] = 0
    return due


def _folder_name(revision, pid, index):
    return "evaluation/r%d/%s/%d" % (revision, gov.digest(pid), index)


def _code(state, spec, outcome):
    files = state.get("productionBindings", {}).get(spec["acceptanceId"], {}).get("files", {})
    return outcome.get("code") or (gov.digest(files) if files else None)


def verify(root, state, spec, outcome, count):
    """Check the persisted record, never invoke the evaluator during delivery review."""
    import evaluation
    entry, pid, revision = state["evaluation"], spec["id"], state["revision"] - 1
    plan = _plan(root, entry)
    gov.require(plan["obligations"][pid]["specSha256"] == gov.digest(spec), "changed evaluation path")
    summary = entry["paths"][pid]
    gov.require(pid not in entry["pending"] and entry["offsets"][pid] == revision
                and summary["status"] == "PASS" and not summary["route"] and len(summary["records"]) == count,
                "missing final evaluation: " + pid)
    for index, record in enumerate(summary["records"], 1):
        ctx = record["context"]
        gov.require(record["caseId"] == pid and record["mode"] == "optimize" and ctx["final"] is True
                    and record["status"] == "PASS" and record["targetBuild"] == outcome["build"]
                    and ctx["targetCode"] == _code(state, spec, outcome)
                    and ctx["attempt"] == revision and ctx["sampleIndex"] == index and ctx["requiredSamples"] == count,
                    "stale evaluation record: " + pid)
        evaluation.verify(plan, gov.local(root, _folder_name(revision, pid, index)), record)


def _samples(root, frozen, revision, spec, raw, count, final, code):
    import evaluation
    pid = spec["id"]
    records = []
    source = evidence.resolve_sources(root, spec, "source", raw["source"])[0]
    bindings = {side: dict(caseId=pid, inputSha256=gov.digest(spec["input"])) for side in ("source", "target")}
    for index, row in enumerate(stability.targets(raw, count), 1):
        pair = dict(source=source, target=evidence.resolve_sources(root, spec, "target", row)[0])
        context = dict(attempt=revision, sampleIndex=index, requiredSamples=count,
                       final=final, targetCode=code)
        folder = gov.local(root, _folder_name(revision, pid, index))
        item = evaluation.evaluate(frozen, folder, spec, pair, dict(source=root, target=root),
                                   bindings=bindings, context=context)
        if item is not None:
            records.append(item)
    return records


def _record(state, entry, spec, summary, final, passed):
    pid, aid = spec["id"], spec["acceptanceId"]
    entry["paths"][pid] = summary
    entry["offsets"][pid] = state["revision"]
    if not passed or entry["mode"] != "optimize":
        return
    pending = entry["pending"]
    prior = pending.get(pid, {})
    if summary.get("route"):
        pending[pid] = dict(acceptanceId=aid, attempts=prior.get("attempts", 0) + 1,
                            final=final or prior.get("final", False), route=summary["route"],
                            issues=summary["issues"])
        if summary["route"] == "IMPLEMENTATION":
            pending[pid]["targets"] = state.get("productionBindings", {}).get(aid, {}).get("files", {})
        return aid
    if not final and prior.get("final"):
        prior["awaitingFinal"] = True
    else:
        pending.pop(pid, None)


def assess(root, state, model, document, *, passed):
    """Keep native outcomes unchanged. Only an approved transition can be reopened by goals."""
    workflow_slices.assess(root, state, model, document, passed)
    entry = state.get("evaluation")
    if not entry or not entry["cases"]:
        if passed:
            _unchanged(root, state, model, document)
        return set()
    try:
        affected = _assess(root, state, model, document, entry, passed)
    except (ValueError, OSError, KeyError, TypeError) as exc:
        if passed and entry["mode"] == "optimize":
            raise
        entry["error"] = str(exc)
        affected = set()
    if passed:
        _unchanged(root, state, model, document)
    return affected


def _unchanged(root, state, model, document):
    # Advisory failures are isolated. Changes to the native proof always invalidate approval.
    active = {r["acceptanceId"] for r in document["acceptanceResults"]}
    gov.require(gov.baseline(model["plan"], root.parent, active) == state["baseline"],
                "code changed during evaluation")
    outcomes = (model.get("scenarioRound") or {}).get("outcomes", {})
    for row in outcomes.values():
        for name, stamp in row["refs"].items():
            gov.require(gov.sha(gov.local(root, name)) == stamp, "changed native evaluation evidence: " + name)


def _assess(root, state, model, document, entry, passed):
    import evaluation
    plan = evidence.routed_plan(root, state, model["plan"])
    frozen = _plan(root, entry)
    count = plan.get("targetSamples", 1)
    final = state["workflowStatus"] == "final_validating"
    outcomes = (model.get("scenarioRound") or {}).get("outcomes", {})
    active = {r["acceptanceId"] for r in document["acceptanceResults"]}
    remaining = {p["id"] for p in plan["paths"] if p["acceptanceId"] in active and p["id"] in entry["cases"]}
    if not remaining:
        return set()
    if not passed:
        # Native verification may stop at the first failed sample or before a
        # command even produces observations. Never dispatch unchecked repeats.
        remaining &= {pid for pid, row in outcomes.items() if row["status"] == "PASS"
                      or (count == 1 and row["route"] == "IMPLEMENTATION")}
    affected = set()
    for check in document["checks"]:
        specs = [p for p in evidence.matching_paths(plan, check) if p["id"] in remaining and "input" in p]
        if not specs or not check["executed"]:
            continue
        receipt = gov.command_receipt(root, state, check)
        rows = gov.read(gov.artifact(root, receipt["observations"]))
        for spec in specs:
            pid = spec["id"]
            outcome = outcomes.get(pid, {})
            records = _samples(root, frozen, state["revision"], spec, rows[pid], count, final,
                               _code(state, spec, outcome))
            if len(records) != count:
                continue
            previous = entry["paths"].get(pid) or entry.get("inherited", {}).get(pid)
            summary = evaluation.summarize(records, previous=previous)
            remaining.remove(pid)
            aid = _record(state, entry, spec, summary, final, passed)
            if aid:
                entry["pending"][pid]["sourceEvidenceIds"] = model["acceptanceById"][aid].get("sourceEvidenceIds", [])
                affected.add(aid)
    if passed and entry["mode"] == "optimize":
        gov.require(not remaining, "missing required evaluation paths: " + str(sorted(remaining)))
    return affected
