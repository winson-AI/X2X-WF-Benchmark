"""Bind an implementation retry to its failed sample, edits and fresh preview."""
import event_path
import acceptance_goals
import metric_history
import metric_repairs
import stability
import governance as gov
import joint_assessment


def tracked(spec):
    """These paths already require actual builds and replayable endpoint observations."""
    return event_path.tracked(spec) or bool(spec.keys() & {"layoutChecks", "visualChecks", "acceptanceGoals"}) or (
        "implementationTrace" in spec and bool(spec.keys() & {"actionChecks", "behaviorEvidence", "fieldChecks"}))


def targets(spec, differences, links):
    layout = spec.get("layoutChecks", {})
    result = []
    for issue in differences:
        names = set(issue.get("sourceComponents", []))
        if "component" in issue:
            names.add(issue["component"])
        if "other" in issue:
            names.add(issue["other"])
        facts = {issue["factRef"]} if "factRef" in issue else set()
        step = issue.get("stepId", issue.get("step"))
        if issue.get("dimension") == "Path":
            for check, action in zip(spec.get("actionChecks", []), spec.get("actions", [])):
                if check["id"] == step and isinstance(action, dict) and "factRef" in action:
                    facts.add(action["factRef"])
        visual = issue.get("channel") == "visualChecks"
        transition = issue.get("phase") in ("before", "transition")
        selected = []
        if visual or transition:
            selected.extend(c for c in layout.get("transitions", []) if c["id"] in names)
        initial = visual and issue.get("frame") == "screenshot" and spec.get("actions")
        if not initial and not transition:
            selected.extend(c for c in layout.get("components", []) if c["id"] in names and c.get("step") == step)
        if issue.get("channel", "").startswith("fact:"):
            facts.add(issue["channel"][5:])
        facts.update(c["factRef"] for c in selected if "factRef" in c)
        anchors = [dict(factRef=e["factRef"], targetRef=e["targetRef"], source=e["source"], target=e["implementation"])
                   for e in links if e["pathId"] == spec["id"] and e["factRef"] in facts]
        target = dict(issue=issue, components=selected, anchors=anchors, factRefs=sorted(facts))
        if spec.get("acceptanceGoals"):
            metric_repairs.bind(target)
            target["inspect"] = _diagnosis(spec, issue, differences, names, selected)
        result.append(target)
    return result


def _diagnosis(spec, issue, differences, names, selected):
    """Correlate evidence at a checkpoint; candidates do not authorize a wider edit."""
    def checkpoint(detail):
        point = metric_repairs.checkpoint(detail)
        return "after" if point == "before" and not spec.get("actions") else point

    step = issue.get("step") or issue.get("stepId")
    point = checkpoint(issue)
    related, window = [], []
    for detail in differences:
        if detail is issue:
            continue
        if not (detail.get("component") in names or names.intersection(detail.get("sourceComponents", []))
                or step and "Path" in (issue.get("dimension"), detail.get("dimension"))):
            continue
        if checkpoint(detail) == point:
            related.append(detail)
        elif step and step == (detail.get("step") or detail.get("stepId")):
            window.append(detail)
    geometry = [d["geometry"] for d in [issue, *related] if d.get("geometry")]
    checks = []
    if any(g["dx"] or g["dy"] for g in geometry):
        checks.append("parent-position-and-spacing")
    if any(g["dw"] or g["dh"] for g in geometry):
        checks.append("size-and-constraints")
    if issue["dimension"] == "UI" and not checks:
        checks.append("rendering-and-resources")
    if issue["dimension"] == "Path" or any(d.get("dimension") == "Path" for d in related):
        checks.append("dispatch-and-state")
    return dict(checks=checks or ["structure-and-state"], uniqueComponent=len(selected) == 1,
                relatedGoals=sorted({d["goal"]["id"] for d in related if d.get("goal")}),
                windowGoals=sorted({d["goal"]["id"] for d in window if d.get("goal")}),
                evidenceFrames=[dict(frame=f["id"], offsetMs=f.get("offsetMs"),
                                     relation="FRAME" if f["id"] == issue.get("frame") else "ACTION_WINDOW")
                                for f in spec.get("visualChecks", {}).get("frames", [])
                                if step and f["step"] == step])


def bind_samples(task, folder, cid, count):
    """Retain the concrete preview behind each failure, even if the last sample passed."""
    target = task["observations"]["target"]
    refs = []
    for index in range(1, count + 1):
        base = folder if index == 1 else folder / f"sample-{index:02d}"
        path = base / "target" / "cases" / cid / "response.json"
        response = gov.read(path)
        refs.append(dict(path=str(path), sha256=gov.sha(path), sampleIndex=index,
                         buildSha256=target["buildSha256"], runId=response.get("runId")))
    gov.require(refs[-1]["sha256"] == target["sha256"], "wrong repair sample series")
    task["targetSamples"] = refs
    first = next((i["sampleIndex"] for i in task["differences"] if "sampleIndex" in i), count)
    task["observations"]["target"] = refs[first - 1]


def context(root, folder, cases, gaps, anchors, mapping, files, builds, references, links=()):
    """Use controller-owned references. A diagnosis plugin cannot replace the baseline."""
    affected = {g["id"] for g in gaps}
    tasks = {}
    for case in cases:
        cid = case["id"]
        if cid not in affected:
            continue
        task = dict(inputSha256=gov.digest(case["input"]), source=case["anchor"], target=anchors[cid],
                    targetFiles={key: files[key] for key in mapping[cid]},
                    differences=[issue for g in gaps if g["id"] == cid for issue in joint_assessment.differences(g)],
                    reference=references.get(cid, {}), observations={})
        for side, base in (("source", root / "baseline"), ("target", folder)):
            response = base / side / "cases" / cid / "response.json"
            task["observations"][side] = dict(path=str(response), sha256=gov.sha(response),
                                              buildSha256=builds.get((cid, side)))
        task["repairTargets"] = targets(case, task["differences"], links)
        task["replayCaseIds"] = sorted(k for k, paths in mapping.items() if set(paths).intersection(mapping[cid]))
        tasks[cid] = task
    return tasks


def mixed_failure(finding):
    """Require a trusted source and an independently measured target defect."""
    if finding.get("route") != "TEST":
        return False
    results = finding.get("results", {})
    if any(k.startswith("source") and r["status"] != "PASS" for k, r in results.items()):
        return False
    return any((key.startswith("target") or key in ("layoutChecks", "visualChecks", "actionTiming", "interactions"))
               and (result["status"] == "FAIL" or
               any(isinstance(issue, dict) and issue.get("status") == "FAIL" for issue in result.get("issues", [])))
               for key, result in results.items())


def file_basis(files):
    return dict(names=gov.digest(sorted(files)), contents=gov.digest(files))


def interrupted(spec, finding, files, builds, pending):
    # A blocked observer may have completed an independent business check before
    # target analysis. Record the mapped files without inventing a symbol trace.
    if tracked(spec) and mixed_failure(finding):
        pid = spec["id"]
        current = dict(interrupted=True, fileBasis=file_basis(files), source=builds[pid, "source"],
                       build=builds[pid, "target"], differences=joint_assessment.measured(finding))
        previous = pending.get(pid)
        if previous:
            gov.require(previous.get("source") == current["source"], "changed interrupted source: " + pid)
        # Preserve any stronger localized obligations from a completed comparison.
        pending[pid] = dict(previous or current, failedIdentities=_failed_identities(previous, current))


def _span_obligations(row):
    """Retain each localized failure until its own production span has changed."""
    yield from row.get("outstandingSpans", [])
    spans = row.get("spans", {})
    for strategy in row.get("strategies", {}).values():
        if ref := strategy.get("targetRef"):
            gov.require(ref in spans, "missing repair target evidence: " + ref)
            yield {ref: spans[ref]}
    for item in row.get("repairTargets", []):
        refs = {a["targetRef"] for a in item["anchors"]} & spans.keys()
        if refs:
            yield {k: spans[k] for k in sorted(refs)}


def _unchanged(previous, row):
    after = row.get("spans", {})
    for before in _span_obligations(previous):
        if not any(metric_history.changed_span(value, after.get(k)) for k, value in before.items()):
            yield before


def _identities(row):
    # Compare each production identity independently. Repackaging failed code is not an edit.
    for key in ("code", "build", "implementation"):
        if row.get(key):
            yield gov.digest([key, row[key]])
    if row.get("fileBasis"):
        yield gov.digest(["fileBasis", row["fileBasis"]])


def _failed_identities(previous, current):
    prior = previous or {}
    return sorted(set(prior.get("failedIdentities", ())).union(_identities(prior), _identities(current)))


def verified(previous, row):
    if set(previous.get("failedIdentities", ())).intersection(_identities(row)):
        return False
    if previous.get("interrupted"):
        original, current = previous["fileBasis"], row.get("fileBasis", {})
        return bool(previous.get("build") and row.get("build") and previous["build"] != row["build"]
                    and original["names"] == current.get("names") and original["contents"] != current["contents"])
    if not all(previous.get(k) and row.get(k) for k in ("code", "build")):
        return None
    # Selecting another span in unchanged files does not demonstrate a code edit.
    if "implementation" in row or "implementation" in previous:
        if "implementation" not in row or "implementation" not in previous:
            return None
        if previous["implementation"] == row["implementation"]:
            return False
    # A changed unrelated helper cannot discharge a localized implementation defect.
    if any(_unchanged(previous, row)):
        return False
    return (previous["files"] == row["files"] and previous["code"] != row["code"]
            and previous["build"] != row["build"])


def _sampling(previous, goals):
    prior = (previous or {}).get("preview", {}).get("stability", {})
    old = (previous or {}).get("goals", {})
    # One execution plan covers all goals, including a newly added goal without a count.
    planned = {g["requiredSamples"] for g in goals.values() if "requiredSamples" in g}
    gov.require(len(planned) <= 1, "inconsistent sample plan")
    count = next(iter(planned), None)
    summaries = {}
    for key, goal in goals.items():
        before = prior.get(key, old.get(key, {}))
        if count or before.get("requiredSamples") or "samples" in before or "samples" in goal:
            summaries[key] = stability.summary(goal, dict(requiredSamples=count) if count else before)
    return summaries


def _verified_measurement(previous, reference, row, partial):
    if (not reference or partial or not row.get("source") or not row.get("code") or row.get("status") == "BLOCKED"
            or not verified(previous, row)):
        return False
    # Intermediate interruptions must not turn a replay or repackaging into an edit.
    trusted = reference.get("preview", {}).get("metricHistory", {})
    return (reference.get("code") != row["code"] and reference.get("build") != row["build"]
            and not any(item.get("lastBuild") == row["build"] or item.get("lastCode") == row["code"]
                        for item in trusted.values()))


def preview(previous, row, *, pending=None):
    adjacent = acceptance_goals.same_basis(previous, row)
    related = adjacent or metric_history.shared_sample(previous, row)
    sampling = _sampling(previous if related else None, row["goals"])
    partial = sorted(k for k, item in sampling.items() if not item["complete"])
    reference, layer, layers = metric_history.select_layer(previous if related else None, sampling)
    switched = related and reference is not previous
    if not related:
        reference = previous
    same = related and acceptance_goals.same_basis(reference, row)
    old = reference.get("goals", {}) if same else {}
    base = reference.get("preview", {}) if same else {}
    changed = bool(same and adjacent and _verified_measurement(previous, reference, row, partial))
    row["strategies"] = acceptance_goals.strategies(row)
    row["preview"] = dict(acceptance_goals.trend(reference, row, changed),
                          sourceBuild=row.get("source"), targetBuild=row.get("build"),
                          targetCode=row.get("code"), verifiedEdit=changed)
    report = row["preview"]
    if sampling or layers:
        report.update(sampleLayer=layer, metricLayers=layers, stability=sampling)
    if switched:
        report["samplingChanged"] = True
    stamps = {k: stability.measurement_stamp(g) for k, g in row["goals"].items()
              if "stateSamples" in g or "samples" in g or "ratioSamples" in g}
    if stamps:
        report["measurementStamps"] = stamps
    if (switched or related and not adjacent) and not partial:
        # Functional obligations survive changes to the numeric measurement plan.
        added = acceptance_goals.new_failures(previous, row)
        if added and row.get("status") == "FAIL":
            report["newFailures"] = sorted(set(report.get("newFailures", [])) | set(filter(None, added)))
            if not previous.get("inherited"):
                report["decision"] = "REGRESSED"
    if changed or not same and not partial and row.get("status") != "BLOCKED":
        report["failureKeys"] = acceptance_goals.failure_keys(row)
    elif same:
        report["failureKeys"] = base.get("failureKeys", acceptance_goals.failure_keys(reference or {}))
    if partial:
        report.update(decision="UNVERIFIED", partial=partial)
    current = gov.digest({k: [v.get("ratioSamples", v["value"]), stability.state_peaks(v)] for k, v in row["goals"].items()})
    comparable = same and metric_history.same_contract(old, row["goals"])
    report["transitions"] = acceptance_goals.transitions(reference if same else None, row)
    history = base if comparable else {}
    seen = history.get("samples", [])
    if changed:
        if current in seen[:-1] and report["decision"] == "IMPROVED":
            report["decision"] = "OSCILLATING"
        if report["decision"] in ("REGRESSED", "OSCILLATING", "STALLED"):
            report["candidate"] = history.get("candidate", reference["build"])
    report["samples"] = seen if report["decision"] == "UNVERIFIED" or same and not changed else [*seen[-7:], current]
    report["candidates"] = acceptance_goals.candidates(reference if comparable else None, row, report)
    if not comparable and same and reference and not changed:
        report["candidates"] = []
    metric_history.history(reference, row, same, changed, report)
    if "candidate" in report and not any(p["build"] == report["candidate"] for p in report["candidates"]):
        report.pop("candidate")
    if previous:
        comparable_effect = (adjacent and not switched and not partial and not base.get("partial")
                             and previous.get("status") != "BLOCKED")
        report["effects"] = acceptance_goals.effects(previous, row, changed, comparable=comparable_effect)
    # A sibling retry may follow a passing preview. Verify against the outstanding failure
    # while retaining the latest measurement as the reference for progress.
    failure = pending or previous
    replayed = bool(failure and failure.get("source") and failure["source"] == row.get("source")
                    and failure.get("oracle") == row.get("oracle")
                    and failure.get("preview", {}).get("repairReview")
                    and _verified_measurement(failure, failure, row, partial))
    if failure and acceptance_goals.same_basis(failure, row) and failure.get("spans"):
        before, after = failure["spans"], row.get("spans", {})
        affected = {ref for group in _span_obligations(failure) for ref in group}
        report["attribution"] = []
        for ref in sorted(affected):
            edited = metric_history.changed_span(before.get(ref), after.get(ref))
            report["attribution"].append(dict(
                targetRef=ref, previousBuild=failure.get("build"), build=row.get("build"),
                before=before.get(ref), after=after.get(ref), changed=edited,
                verified=bool(edited and (replayed or changed and failure is reference))))
    metric_repairs.review(failure, row, replayed)
    metric_history.choose(previous if adjacent else None, row, report.get("effects", {}))
    if row["strategies"]:
        report["strategies"] = row["strategies"]
        for key, strategy in row["strategies"].items():
            if partial:
                strategy["action"] = "REMEASURE"
                if key in partial and stability.valid(row["goals"][key], allow_partial=True):
                    strategy["repairRequired"] = True
            elif report["decision"] in ("REGRESSED", "OSCILLATING", "BEHIND", "TRADEOFF", "STALLED"):
                if strategy.get("action") not in ("CHANGE_STRATEGY", "SWITCH_METHOD"):
                    strategy["action"] = "CHECK_CAUSE"


def needs_diagnosis(row):
    if row.get("status") != "FAIL":
        return False
    report = row.get("preview", {})
    if metric_history.mapping_blocked(report):
        return True
    if any(e.get("action") == "CHANGE_STRATEGY" for group in ("effects", "strategies")
           for e in report.get(group, {}).values()):
        return True
    decision = report.get("decision")
    if decision == "STALLED":
        # Only a measured reduction and an unused alternative permit the next budgeted edit.
        failed = [k for k, g in row.get("goals", {}).items() if g.get("status") != "PASS"]
        return not failed or any(report.get("effects", {}).get(k, {}).get("reason") != "BELOW_MINIMUM"
                                 for k in failed)
    return decision in ("REGRESSED", "OSCILLATING", "BEHIND", "TRADEOFF")


def reconcile(specs, batch, pending, *, accepted):
    """Keep implementation obligations across interruptions and recheck edits against the same baseline."""
    updated = pending.copy()
    for spec in specs:
        if not tracked(spec):
            continue
        pid = spec["id"]
        row = batch["outcomes"].get(pid)
        label = "event path" if event_path.tracked(spec) else "implementation"
        gov.require(row, "missing " + label + " outcome: " + pid)
        previous = pending.get(pid)
        if "goals" in row and "preview" not in row:
            preview(previous, row)
        failed = row["status"] == "FAIL" or row.get("measuredDefect")
        if previous and (failed or accepted):
            gov.require(previous.get("source") and previous["source"] == row.get("source")
                        and previous.get("oracle") == row.get("oracle"), "changed event source baseline: " + pid)
        if failed:
            row["failedIdentities"] = _failed_identities(previous, row)
            prior = {gov.digest(group): group for group in _span_obligations(previous or {})}
            updated[pid] = dict(row, outstandingSpans=list(prior.values())) if prior else row
        elif accepted and previous:
            gov.require(row["status"] == "PASS" and verified(previous, row) is True,
                        "unverified " + label + " repair: " + pid)
            required = previous.get("preview", {}).get("repairReview", {}).get("open", {})
            review = row.get("preview", {}).get("repairReview", {})
            gov.require(not review.get("open") and required.keys() <= set(review.get("resolved", [])),
                        "unresolved metric repair: " + pid)
            del updated[pid]
    # An interrupted comparison cannot clear earlier siblings in the same batch.
    pending.clear()
    pending.update(updated)
