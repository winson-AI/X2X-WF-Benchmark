"""Reconstruct effect evidence locally. Do not invoke adapters or trust the summary alone."""
import governance as gov
import observation_sources
import state_effects
import timing_evidence
import workflow_contract as contract


def _read(root, files, name):
    file = gov.local(root, name)
    gov.require(name in files and gov.sha(file) == files[name], "unsealed effect evidence: " + name)
    return gov.read(file)


def _project(root, files, prefix, spec, side, viewport):
    base = f"{prefix}/{side}/cases/{spec['id']}"
    folder = gov.local(root, base)
    request = _read(root, files, base + "/request.json")
    row = _read(root, files, base + "/response.json")
    row, _ = observation_sources.resolve(folder, spec, side, row, request.get("evidenceContext"), inline=True)
    if spec.get("responseTiming"):
        timing_evidence.verify(spec, side, row, request["evidenceContext"], row.get("runId") or row.get("actionEvidence", {}).get("runId")
                               or row.get("fieldContext", {}).get("runId") or row.get("behaviorEvidence", {}).get("runId"))
    return state_effects.project(spec, side, row, folder, inline=True, viewport=viewport)


def _history(root, files, seals, attempt, plan, cases, viewport):
    previous = {}
    if "iteration.json" in files:
        previous = _read(root, files, "iteration.json").get("effectHistory", {})
    # A final image is not evidence of the earlier defect. Verify each referenced
    # failed sample, including an early failure followed by a passing last sample.
    for number in range(1, attempt):
        prefix = f"attempt-{number:02d}"
        name = prefix + "/effect-decisions.json"
        if name not in seals:
            continue
        previous = _read(root, seals, name)
        for cid, report in previous.items():
            for key, detail in report["failed"].items():
                for sample in detail["samples"]:
                    index = sample["index"]
                    folder = prefix if index == 1 else f"{prefix}/sample-{index:02d}"
                    receipt = _read(root, seals, folder + "/workflow-feedback.json")
                    request, reply = receipt["request"], receipt["reply"]
                    ctx = request["context"]
                    gov.require(ctx["plan"] == plan and ctx["sample"] == index and ctx["attempt"] == number
                                and gov.same(contract.respond(request), reply)
                                and reply["requestSha256"] == sample["proof"]
                                and reply["result"]["rows"][cid]["local"][key] == sample["phase"],
                                "unverified historical effect")
                    target = _project(root, seals, folder, cases[cid], "target", viewport)
                    gov.require(gov.same(request["pairs"][cid]["signals"]["target"], target),
                                "changed historical effect preview")
    return previous


def verify_run(root, record, result, specs, receipts, policy):
    selected = [s for s in specs if state_effects.enabled(s)]
    if not selected:
        return
    files = record["files"]
    n = result["attempts"]
    current = f"attempt-{n:02d}"
    history = _read(root, files, "verification-history.json")
    prior = _history(root, files, history["previous"], n, result["requiredEvaluation"]["plan"],
                     {s["id"]: s for s in selected}, policy.get("viewport"))
    targets, builds = {}, {}
    for spec in selected:
        cid = spec["id"]
        viewport = policy.get("viewport")
        source = _project(root, files, "baseline", spec, "source", viewport)
        for index, receipt in enumerate(receipts, 1):
            sample = current if index == 1 else f"{current}/sample-{index:02d}"
            target = _project(root, files, sample, spec, "target", viewport)
            gov.require(gov.same(receipt["request"]["pairs"][cid]["signals"], dict(source=source, target=target)),
                        "effect receipt differs from measured execution: " + cid)
        targets[cid] = {key: files["target/" + key] for key in record["mapping"][cid]}
        builds[cid] = history["rounds"][-1]["outcomes"][cid].get("build")
    expected = state_effects.decisions(receipts, prior, targets, builds)
    gov.require(all(d["decision"] == "MET" and d["complete"] for d in expected.values()),
                "unresolved effect at delivery")
    gov.require(gov.same(expected, result.get("effectDecisions", {})), "stale effect decision")
    if expected:
        gov.require(gov.same(expected, _read(root, files, current + "/effect-decisions.json")),
                    "changed effect decisions")


def verify_slice(root, state, spec, item, count, outcome):
    if not state_effects.enabled(spec):
        return
    import evidence
    import replay
    import stability
    pid, aid = spec["id"], spec["acceptanceId"]
    final = gov.read(gov.local(root, "validation_result.json"))
    owners = [r for r in final["acceptanceResults"] if r["acceptanceId"] == aid]
    gov.require(len(owners) == 1, "missing effect owner")
    checks = replay.checks_for(spec, owners[0], final["checks"])
    gov.require(len(checks) == 1, "missing effect check")
    proof = gov.command_receipt(root, dict(state, revision=state["revision"]-1), checks[0])
    raw = gov.read(gov.artifact(root, proof["observations"]))[pid]

    def signals(side, row):
        resolved = evidence.resolve_sources(root, spec, side, row)[0]
        if spec.get("responseTiming"):
            ctx = evidence.context(spec, side, row["verificationId"], row["build"]["sha256"])
            timing_evidence.verify(spec, side, resolved, ctx, resolved.get("runId") or resolved.get("behaviorEvidence", {}).get("runId"))
        return state_effects.project(spec, side, resolved, root)

    source = signals("source", raw["source"])
    for receipt, target in zip(item["receipts"], stability.targets(raw, count)):
        gov.require(gov.same(receipt["request"]["pairs"][pid]["signals"], dict(source=source,
                    target=signals("target", target))), "changed slice effect evidence")
    files = state.get("productionBindings", {}).get(aid, {}).get("files", {})
    current = state_effects.decision(item["receipts"], pid, files=files, build=outcome.get("build"))
    report = item.get("effectDecision")
    if current:
        gov.require(gov.same(state["effectHistory"][pid], report) and not report["outstanding"]
                    and not report["stale"] and not report["regressed"]
                    and all(gov.same(current[k], report[k]) for k in (
                        "candidate", "build", "basis", "observedBasis", "decision", "failed", "complete",
                        "observedSamples", "requiredSamples", "protected", "timingWorst")), "inconsistent slice effect decision")
    else:
        gov.require(report is None, "no independent effect measurement")
