"""Translate checked measurements into scoped work, independently of native verdicts."""
from collections import defaultdict
from fractions import Fraction

import governance as gov
import metric_contract as metrics
import metric_plan
import evaluation_coverage


def _subset(obj, keys):
    return {k: obj[k] for k in keys if k in obj}


def _basis(state, row, tool):
    # Receipts contain per-run nonces. Bind the actual source sample and measurement conditions.
    channel = metric_plan.evidence_channel(row)
    basis = row["basis"]
    source = state["digests"]["source"].get(channel) if channel != "captureReceipt" else basis.get("sourceMs")
    evidence = state.get("evidence", {}).get("source", {})
    if channel in ("screenshot", "after"):
        source = evidence.get("contentDigests", {}).get(channel, source)
    if "stepId" in row["selector"]:
        steps = evidence.get("stepBasis", {})
        source = [source, steps.get(row["selector"]["stepId"], {}).get(channel)]
    conditions = _subset(basis, ("viewport", "rect", "mode", "normalization", "clock", "sampleFps"))
    crop = _subset(basis.get("crop", {}), ("selection", "box", "comparisonViewport", "compare"))
    native = state.get("executionBindings", {}).get("source", {})
    checks = state.get("pageChecks", {})
    if checks:
        # A change to the post-action page rule does not invalidate an unrelated initial reading.
        final = row["selector"].get("frame") == "after"
        source = [source, checks.get("screenshot"), checks.get("after") if final else None]
    return gov.digest([source, _subset(native, ("inputSha256", "buildSha256")), state.get("captureSpace"),
                       row["algorithm"], row["unit"], conditions, crop, tool])


def _route(row):
    if row["action"] == "supplement":
        return "SOURCE" if not row["sourceValid"] else "TEST"
    return {"repair": "IMPLEMENTATION", "review": "REVIEW", "none": None}[row["action"]]


def _decision(mode, issues):
    active = [i for i in issues if i.get("required", True) or mode == "advisory"]
    routes = {i["route"] for i in active}
    route = next((r for r in ("REVIEW", "SOURCE", "ENVIRONMENT", "TEST", "IMPLEMENTATION") if r in routes), None)
    status = ("BLOCKED" if any(i["status"] == "BLOCKED" for i in active) else
              "INCOMPLETE" if route and route != "IMPLEMENTATION" else "FAIL" if route else "PASS")
    return dict(status=status, route=route if mode == "optimize" else None)


def reconcile(plan, cid, state, checked, context, request):
    required = plan["obligations"][cid]["required"]
    mode = plan["mode"]
    # Optional models becoming available must not reset unrelated pixel or DOM history.
    tool = (plan["capabilities"]["artifactSha256"] if "scripts" in plan
            else gov.digest([plan["files"], plan["command"], plan["capabilities"].get("artifactSha256")]))
    rows, issues = [], []
    for raw in checked["rows"]:
        row = _subset(raw, ("id", "metric", "selector", "dimension", "status", "action", "unit", "direction",
                            "algorithm", "operator", "threshold", "bands", "value", "gap", "sourceValid",
                            "reason", "verdictRule"))
        row.update(caseId=cid, required=row["id"] in required, route=_route(raw))
        if "coverage" in plan:
            row.setdefault("sourceValid", True)
        name = plan["obligations"][cid].get("names", {}).get(row["id"])
        if name:
            row["goalId"] = name
        if raw["status"] == "N/A" and raw["metric"] not in plan["capabilities"]["metrics"]:
            row["route"] = "ENVIRONMENT"
        if row["route"]:
            issues.append(dict(row, sampleIndex=context.get("sampleIndex", 1)))
        row.update(minImprovement=required.get(row["id"], 0), basisSha256=_basis(state, raw, tool),
                   counts=_subset(raw["basis"], ("numerator", "denominator", "ssim")))
        rows.append(row)
    target = state.get("executionBindings", {}).get("target", {})
    record = dict(caseId=cid, mode=mode, context=context, request=request, planSha256=gov.digest(plan),
                  targetBuild=target.get("buildSha256"), targetRun=target.get("runId"), rows=rows, issues=issues,
                  coverage=checked["coverage"], **_decision(mode, issues))
    if "coverage" in plan:
        record["stepFields"] = {end: state.get("evidence", {}).get(end, {}).get("stepFields", {})
                                for end in ("source", "target")}
    return record


def _score(row):
    counts = row["counts"]
    value = (Fraction(counts["numerator"], counts["denominator"])
             if row["metric"] in metrics.COUNT_RATIOS else metrics.number(row["value"]))
    return value if row["direction"] == "higher" else -value


def improvement(old, current):
    """Use exact counted pixels when computing feedback, not rounded display values."""
    return _score(current) - _score(old)


def _compare(old, current):
    if not old:
        return "INITIAL"
    if old["basisSha256"] != current["basisSha256"]:
        return "INCOMPARABLE"
    failed = old.get("unresolved")
    rejected = old.get("rejected", {})
    reused = rejected and any(not current[k] or current[k] in rejected[k] for k in ("code", "build"))
    if reused and current["status"] == "PASS":
        return "UNVERIFIED_REPAIR"
    # Retain the failed build as rejected, but a partial series is not a numeric baseline.
    if old.get("partial"):
        return "RESOLVED" if current["status"] == "PASS" else "INITIAL"
    delta = improvement(old, current)
    if old["status"] == "FAIL" and current["status"] == "PASS":
        return "RESOLVED"
    if delta < 0 or old["status"] == "PASS" and current["status"] != "PASS":
        return "REGRESSED"
    if failed and current["status"] == "PASS":
        return "RESOLVED"
    if delta > 0 and delta >= metrics.number(current["minImprovement"]):
        if reused:
            return "STALLED"
        return "IMPROVED"
    return "STABLE" if current["status"] == "PASS" else "STALLED"


def _remember_failures(history, records):
    # Incomplete series cannot earn progress. Their verified failures still disqualify a replay.
    for sample in records:
        for row in sample["rows"]:
            if not row["required"] or row["status"] != "FAIL":
                continue
            key = row["id"]
            candidate = dict(code=sample["context"].get("targetCode"), build=sample["targetBuild"])
            best = history.get(key) or dict(row, partial=True, **candidate)
            prior = best.get("rejected", {})
            rejected = {k: sorted(set(prior.get(k, [])) | ({v} if v else set())) for k, v in candidate.items()}
            history[key] = dict(best, unresolved=True, rejected=rejected)


def summarize(records, previous=None, *, expected_cases=()):
    """Every sample must clear its own goals. Track the best comparable reading per selector."""
    mode = records[0]["mode"]
    history = dict((previous or {}).get("history", {}))
    issues = [issue for rec in records for issue in rec["issues"]]
    trend, cases, measured = [], defaultdict(list), {}
    for record in records:
        cases[record["caseId"]].append(record)

    def invalid(cid, reason, **details):
        issues.append(dict(caseId=cid, route="REVIEW", action="review", status="BLOCKED", reason=reason, **details))

    for cid in sorted(set(expected_cases) - cases.keys()):
        invalid(cid, "MISSING_EVALUATION_CASE")
    for cid, samples in cases.items():
        if any(rec["status"] == "BLOCKED" for rec in samples):
            continue
        first = samples[0]
        ctx = first["context"]
        count = ctx.get("requiredSamples", 1)
        if not evaluation_coverage.consistent_samples(samples):
            invalid(cid, "INCONSISTENT_SAMPLES")
            continue
        goals, inconsistent = evaluation_coverage.measurements(samples)
        for key, rows in goals.items():
            if not any(r["required"] for r in rows):
                continue
            if key in inconsistent:
                invalid(cid, "INCOMPARABLE_SAMPLES", id=key)
                continue
            if any(r["status"] not in ("PASS", "FAIL") for r in rows):
                continue
            # The joint pixel rule can fail even when another sample has a larger raw ratio.
            index, worst = min(enumerate(rows, 1), key=lambda pair: (pair[1]["status"] == "PASS", _score(pair[1])))
            current = dict(worst, code=ctx.get("targetCode"), build=first["targetBuild"], sampleIndex=index)
            old = history.get(key)
            change = _compare(old, current)
            if "goalId" in current:
                measured.setdefault(cid, {})[current["goalId"]] = dict(
                    current, change=change, requiredSamples=count, targetRun=samples[index-1]["targetRun"],
                    samples=[r["value"] for r in rows])
            trend.append(dict(caseId=cid, id=key, metric=worst["metric"], selector=worst["selector"],
                              change=change, sampleIndex=index, value=worst["value"],
                              previous=None if not old or old.get("partial") else old["value"]))
            if change in ("UNVERIFIED_REPAIR", "INCOMPARABLE", "REGRESSED"):
                invalid(cid, change, id=key, metric=worst["metric"], selector=worst["selector"])
            elif change not in ("STALLED", "STABLE"):
                history[key] = dict(current, rejected=(old or {}).get("rejected", {}))
    _remember_failures(history, records)
    decision = _decision(mode, issues)
    if decision["route"] == "IMPLEMENTATION" and any(t["change"] == "STALLED" for t in trend):
        decision["route"] = "REVIEW"
    return dict(mode=mode, issues=issues, records=records, history=history, trend=trend, measured=measured, **decision)


def describe(plan, summary=None, case_id=None):
    result = dict(mode=plan["mode"], status="NOT_RUN", excluded=plan["excluded"],
                  unavailable=plan["unavailable"], error=plan.get("error"))
    result["coverage"] = evaluation_coverage.report(plan, (summary or {}).get("records", []), case_id)
    if summary:
        result.update(_subset(summary, ("status", "route", "trend", "issues")))
        result["samples"] = len(summary["records"])
        result["measurements"] = sum(len(r["rows"]) for r in summary["records"])
    return result


def task(summary, cid, report):
    local = [i for i in summary["issues"] if i["caseId"] == cid and i.get("required")]
    if not local:
        return
    item = dict(issues=local, report=str(report))
    if summary["route"] == "IMPLEMENTATION" and summary["mode"] == "optimize":
        item["goals"] = {name: row for name, row in summary["measured"].get(cid, {}).items()
                         if row["status"] == "FAIL" and row["change"] in ("INITIAL", "IMPROVED")}
    return item


def repairs(summary):
    """Keep the native gap signature stable across new sample IDs and artifact paths."""
    if summary and summary["route"] == "IMPLEMENTATION":
        grouped = defaultdict(list)
        for issue in summary["issues"]:
            if issue.get("required") and issue["route"] == "IMPLEMENTATION":
                grouped[issue["caseId"], issue["id"]].append(issue)
        for (cid, key), failures in grouped.items():
            issue = min(failures, key=lambda i: metrics.number(i["value"]) *
                        (1 if i["direction"] == "higher" else -1))
            yield dict(id=cid, channel="evaluation", category=issue["dimension"].upper(),
                       metricId=key, sampleIndex=issue["sampleIndex"],
                       actual=_subset(issue, ("metric", "selector", "value", "unit", "threshold", "bands")),
                       **_subset(issue["selector"], ("component", "stepId", "frame", "region")))
