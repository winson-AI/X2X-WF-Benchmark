"""按原条件追踪审计问题，复测和独立复审同时成立才销项。"""
import case_quality
import governance as gov


_ACTIONS = {
    "UI": "REPAIR_VISUAL", "DOM": "REPAIR_LAYOUT", "PATH": "REPAIR_BEHAVIOR",
    "SOURCE": "COLLECT_SOURCE", "TARGET": "COLLECT_TARGET", "TEST": "REVIEW_TEST",
    "SPEC": "REANALYZE", "SCOPE": "REANALYZE", "ENVIRONMENT": "RESTORE_ENVIRONMENT",
    "REVIEW": "REVIEW",
}


def route(gap):
    """Refine the action without overriding the controller's failure attribution."""
    if "category" in gap:
        return _ACTIONS[gap["category"]]
    layer = gap.get("route")
    if layer in {"NEEDS_REPLAN", "REPLAN"}:
        return "REPLAN"
    if layer in {"SOURCE", "TARGET", "TEST", "ENVIRONMENT", "REVIEW"}:
        return _ACTIONS[layer]
    if layer in {"DATA", "MODEL"}:
        return "REVIEW"
    return _ACTIONS[_channel_category(gap.get("channel", ""))]


def _channel_category(channel):
    channel = channel.lower()
    if channel in {"ui", "screenshot", "before", "after", "video", "recording", "visual",
                   "visualchecks", "media", "targetmedia", "resources"}:
        return "UI"
    if channel in {"dom", "tree", "components", "layout", "layoutchecks", "structure",
                   "interactioncoverage", "interactions", "fields", "sourcefields", "targetfields"}:
        return "DOM"
    return "REVIEW" if channel == "audit" else "PATH"


def interrupt(gaps):
    actions = {route(gap) for gap in gaps}
    if actions & {"REANALYZE", "REVIEW_TEST"}:
        return "NEEDS_REPLAN"
    if actions & {"RESTORE_ENVIRONMENT", "COLLECT_SOURCE"}:
        return "BLOCKED"


def measured(finding):
    """Use the same observations for scheduling and assessment, without copying raw data."""
    layer = finding.get("route")
    if layer == "TEST" and finding.get("side") in ("source", "target"):
        for channel in finding.get("missingChannels") or ["verification"]:
            yield channel, {}, finding["side"].upper(), "BLOCKED"
    for key, result in finding.get("results", {}).items():
        if result["status"] == "PASS":
            continue
        for detail in result.get("issues") or [{}]:
            # Field, action and interaction checks can contain both a measured
            # failure and missing observations under a single blocked verdict.
            status = result["status"]
            if status == "BLOCKED" and isinstance(detail, dict) and detail.get("status") == "FAIL":
                status = "FAIL"
            channel = key
            if key in {"sourceChannels", "targetChannels", "targetMedia", "localEffects"} and isinstance(detail, dict):
                channel = detail.get("channel", key)
            category = detail.get("category") if key == "localEffects" and isinstance(detail, dict) else None
            if status == "BLOCKED" and layer != "ENVIRONMENT" and key.startswith(("source", "target")):
                category = key[:6].upper()
            elif status == "FAIL" and layer in {"TEST", "ENVIRONMENT"}:
                category = "SOURCE" if key.startswith("source") else _channel_category(channel)
            yield channel, detail, category, status


def annotate(state, findings):
    """Expose per-path work in the original repair groups, retaining every failed channel."""
    for row in state["pendingReplays"]:
        if row["lastFailure"] != state["revision"]:
            continue
        actions = {_ACTIONS[category] if category else route(dict(channel=channel, route=row["route"]))
                   for channel, _, category, _ in measured(findings.get(row["pathId"], {}))}
        row["remediations"] = sorted(actions or {route(row)})


def _index(rows):
    gov.require(isinstance(rows, list), "audit findings must be an array")
    indexed = {}
    for row in rows:
        gov.require(isinstance(row, dict), "invalid audit finding")
        fid = gov.text(row["id"], "finding id")
        gov.require(fid not in indexed, "duplicate finding id: " + fid)
        indexed[fid] = row
    return indexed


def _open(ledger, row, owners, conditions, revision, reviewer, stamp):
    fid = row["id"]
    category = row.get("category", "REVIEW")
    gov.require(category in _ACTIONS, "unknown audit category")
    gov.require(case_quality.has_evidence(row.get("evidence")), "missing finding evidence")
    issue = dict(id=fid, category=category, remediation=_ACTIONS[category],
                 reason=gov.text(row.get("reason", row["evidence"]), "finding reason"),
                 regression=gov.text(row["regression"], "regression"),
                 acceptanceIds=sorted(row["acceptanceIds"]))
    if fid in ledger:
        prior = ledger[fid]
        gov.require(prior["status"] == "OPEN" and all(prior[k] == v for k, v in issue.items()),
                    "finding identity changed: " + fid)
        gov.require(revision > prior["lastReportedAt"], "stale audit finding: " + fid)
        issue = dict(prior, conditions=conditions, attempts=prior["attempts"] + 1)
    else:
        issue.update(status="OPEN", openedAt=revision, attempts=1, owners=owners,
                     conditions=conditions, reviewer=reviewer, evidence=row["evidence"],
                     reportSha256=stamp)
    history = issue.get("reports", [])
    report = dict(revision=revision, reviewer=reviewer, sha256=stamp)
    issue.update(lastReportedAt=revision, lastReportSha256=stamp, reports=[*history, report])
    ledger[fid] = issue


def _resolve(ledger, audit, revision, reviewer, result_sha, validate):
    fixes = _index(audit.get("resolvedFindings", []))
    gov.require(fixes.keys() == ledger.keys(), "resolvedFindings must cover every audit finding exactly")
    closed = {}
    for fid, issue in ledger.items():
        fix = fixes[fid]
        case_quality.completed(fix)
        gov.require(fix["status"] == "PASS" and revision > issue["lastReportedAt"],
                    "independent re-audit after repair required")
        for field in ("cause", "repair", "repairedBy"):
            gov.text(fix.get(field), field)
        gov.require(fix["repairedBy"].strip() != reviewer.strip(), "auditor cannot approve own repair")
        retest = validate(issue, fix)
        closure = dict(fix, reviewer=reviewer, reviewedAt=revision, resultSha256=result_sha,
                       retest=retest)
        gov.require(all(gov.same(value, closure[key]) for key, value in fix.items()),
                    "conflicting audit closure")
        if issue["status"] == "CLOSED":
            gov.require(gov.same(issue["closure"], closure), "audit closure changed")
        closed[fid] = dict(issue, status="CLOSED", closure=closure)
    return closed


def context(ledger):
    return {"openFindings": list(ledger.values())} if ledger else {}


def resume(previous, samples, freeze):
    """Keep open findings across a new freeze. Report revision numbers are local to a run."""
    ledger = {}
    for fid, issue in previous.items():
        gov.require(issue["status"] == "OPEN", "unexpected closed finding")
        conditions = {}
        for cid, original in issue["conditions"].items():
            gov.require(samples.get(cid) == original["inputSha256"], "changed original audit sample: " + cid)
            conditions[cid] = dict(original, freeze=freeze)
        ledger[fid] = dict(issue, conditions=conditions, priorFindingSha256=gov.digest(issue),
                           openedAt=0, lastReportedAt=0, reports=[])
    return ledger


def single(ledger, audit, attempt, samples, mapping, after, observed, *, freeze=None):
    reviewer = gov.text(audit.get("auditor", "audit"), "auditor")
    if "reviewed" in audit:
        covered = audit["reviewed"]
        gov.require(isinstance(covered, list) and len(covered) == len(mapping)
                    and set(covered) == mapping.keys(), "audit case coverage")
    gov.require(case_quality.has_evidence(audit.get("evidence")), "missing audit evidence")
    gov.require(audit.get("openFindings", []) == [], "use findings for a single audit")
    for issue in ledger.values():
        for cid, original in issue["conditions"].items():
            gov.require(original == dict(inputSha256=samples[cid], freeze=freeze),
                        "changed original audit sample: " + cid)
    if audit["findings"]:
        gov.require(not audit.get("resolvedFindings"), "resolve only after successful full review")
        gaps, opened = [], []
        for finding in audit["findings"]:
            cid = finding.get("id")
            gov.require(cid in mapping and finding.get("reason"), "unscoped finding")
            fid = finding.get("findingId", gov.digest([cid, finding["reason"]]))
            gaps.append(dict(finding, findingId=fid, channel="audit"))
            opened.append(dict(finding, id=fid, acceptanceIds=[cid],
                               evidence=finding.get("evidence", audit["evidence"]),
                               regression=finding.get("regression", cid)))
        updated = ledger.copy()
        stamp = gov.digest(audit)
        for row in _index(opened).values():
            cid, = row["acceptanceIds"]
            conditions = {cid: dict(inputSha256=samples[cid], freeze=freeze)}
            _open(updated, row, mapping[cid], conditions, attempt, reviewer, stamp)
        ledger.update(updated)
        return gaps

    def validate(issue, fix):
        case_quality.evidence_text(fix.get("evidence"), "re-audit evidence")
        cid, = issue["acceptanceIds"]
        return dict(inputSha256=samples[cid], observationSha256=gov.digest(observed[cid]),
                    targets={path: after[path] for path in mapping[cid]})

    ledger.update(_resolve(ledger, audit, attempt, reviewer, gov.digest(observed), validate))
    return []


def _conditions(plan, aids):
    return {p["id"]: dict(pathSha256=gov.digest(p), inputSha256=case_quality.sample(p))
            for p in plan["paths"] if p["acceptanceId"] in aids}


def retain(state, plan, root=None):
    checked = set()
    for issue in state.get("auditFindings", {}).values():
        current = _conditions(plan, issue["acceptanceIds"])
        for pid, original in issue["conditions"].items():
            gov.require(current.get(pid) == original, "retain original audit path: " + pid)
        if root is not None:
            stamps = {issue["reportSha256"], issue["lastReportSha256"]}
            stamps.update(row["sha256"] for row in issue.get("reports", []))
            for stamp in stamps - checked:
                gov.require(stamp in state["records"], "unrecorded audit finding")
                gov.artifact(root, dict(path="frozen/" + stamp + ".json", sha256=stamp))
                checked.add(stamp)


def record(state, model, report, stamp):
    rows = _index(report["openFindings"])
    gov.require(rows and not report.get("resolvedFindings"), "return only open findings")
    ledger = state.get("auditFindings", {}).copy()
    affected = set()
    for row in rows.values():
        aids = row["acceptanceIds"]
        gov.require(isinstance(aids, list) and aids and len(set(aids)) == len(aids)
                    and set(aids) <= model["ownerByAcceptance"].keys(), "invalid findings")
        gov.text(row["evidence"], "finding evidence")
        owners = sorted({model["ownerByAcceptance"][aid] for aid in aids})
        _open(ledger, row, owners, _conditions(model["plan"], aids),
              state["revision"], report["auditor"], stamp)
        affected.update(aids)
    state["auditFindings"] = ledger
    return affected


def work(state):
    aids = set(state["activeAcceptanceIds"])
    return {fid: row for fid, row in state.get("auditFindings", {}).items()
            if row["status"] == "OPEN" and aids.intersection(row["acceptanceIds"])}


def _test_missing(row, plan):
    # Compare obligations across all original paths. Dropping checks or regrouping
    # existing tests must not turn a duplicate into additional coverage.
    paths = [p for p in plan["paths"] if p["acceptanceId"] in row["acceptanceIds"]]
    original = {claim for p in paths if p["id"] in row["conditions"]
                for claim in case_quality.coverage_claims(p, include_implicit=True)}
    added = {p["acceptanceId"] for p in paths
             if p["id"] not in row["conditions"]
             and any(claim not in original for claim in case_quality.coverage_claims(p))}
    return not added.issuperset(row["acceptanceIds"])


def replan(state, plan):
    """A scope change needs a fresh analysis. A test omission needs an approved additional path."""
    due = {}
    for row in work(state).values():
        if row["category"] in {"SPEC", "SCOPE"}:
            due[row["id"]] = "REANALYZE"
        elif row["category"] == "TEST" and _test_missing(row, plan):
            due[row["id"]] = "REVIEW_TEST"
        elif (row["attempts"] >= state["maxAttemptsPerFailure"]
              and state.get("activeSliceId") not in row.get("replannedOwners", [])):
            due[row["id"]] = "REPLAN"
    return due


def review(plan, state, root, audit):
    retain(state, plan, root)

    def validate(issue, fix):
        gov.require(issue["category"] not in {"SCOPE", "SPEC"}, "new scope requires new analysis")
        if issue["category"] == "TEST":
            gov.require(not _test_missing(issue, plan),
                        "test omission requires a reviewed additional path")
        gov.artifact(root, fix["evidence"])
        tasks = gov.scope(plan, issue["acceptanceIds"])["tasks"]
        owners = {t["author"] for t in tasks}
        if issue["category"] == "TEST":
            owners.add(plan["testDesigner"])
        gov.require(fix["repairedBy"] in owners,
                    "repair must be attributed to the affected work")
        return dict(planSha256=state["planSha256"], pathIds=sorted(_conditions(plan, issue["acceptanceIds"])),
                    regression=audit["regression"])

    return _resolve(state.get("auditFindings", {}), audit, state["revision"], audit["auditor"],
                    audit["resultSha256"], validate)
