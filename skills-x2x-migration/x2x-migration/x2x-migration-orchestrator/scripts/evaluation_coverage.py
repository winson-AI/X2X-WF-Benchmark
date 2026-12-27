"""Account for every frozen case, action and metric, including unmeasured observations."""
from collections import Counter, defaultdict

import metric_plan
from governance import require, same

DIMENSIONS = ("UI", "DOM", "Path")


def plan_case(plan, cid, rules, required, steps, available, native_only, checks):
    entry = plan["coverage"][cid]
    def missing_channels(channel):
        if channel == "dom" and "beforeTree" in available:
            return set()
        native = {"dom": {"tree"}, "afterDom": {"tree", "after"}}.get(channel, {channel})
        missing = native - available
        # An action-free capture has only its initial tree. An extra PNG is not a second DOM.
        if channel == "afterDom" and not steps and "afterTree" not in available:
            missing.add("afterTree")
        return missing

    rows = {}
    for key, rule in rules.items():
        channel = metric_plan.evidence_channel(rule)
        rows[key] = dict(dimension=rule["dimension"], metric=rule["metric"], required=key in required,
                         selector=rule["selector"], channels=sorted(metric_plan.evidence_channels(rule)),
                         missingNative=sorted(missing_channels(channel)))
    paths = {r["selector"]["stepId"] for r in required.values() if r["dimension"] == "Path"}
    dimensions = {r["dimension"] for r in required.values()}
    entry.update(rules=rows, steps=steps, uncoveredSteps=[s for s in steps if s not in paths],
                 missingDimensions=sorted(set(plan["requiredDimensions"]) - dimensions),
                 nativeOnlyGoals=native_only, nativeChannels=sorted(available))
    missing = set().union(*(r["missingNative"] for r in rows.values() if r["required"]))
    for frame in checks:
        missing.update(missing_channels("afterDom" if frame == "after" else "dom"))
    if plan["mode"] == "optimize":
        require(not missing, "missing native channel: " + ", ".join(sorted(missing)))
        require(not entry["missingDimensions"], "uncovered evaluation dimensions: " + cid)
        require("Path" not in plan["requiredDimensions"] or not entry["uncoveredSteps"],
                "uncovered source steps: " + cid)


def provider(entry, caps, checks):
    channels = set(caps["channels"])
    missing = set()
    for row in entry["rules"].values():
        unavailable = set(row["channels"]) - channels
        if not metric_plan.supports_selector(row, caps.get("metricSelectors", {})):
            unavailable.add("selector")
        if row["metric"] not in caps["metrics"] or unavailable:
            row["missingProvider"] = sorted(unavailable) or [row["metric"]]
            if row["required"]:
                missing.add(row["metric"])
    for frame in checks:
        dom = "dom" if frame == "screenshot" else "afterDom"
        if caps.get("pageChecks") is not True or not {frame, dom, "captureReceipt"} <= channels:
            missing.add("pageChecks")
    return missing


def consistent_samples(samples):
    if not samples:
        return False
    first = samples[0]
    ctx = first["context"]
    count = ctx.get("requiredSamples", 1)
    if type(count) is not int or count != len(samples):
        return False
    ids = {r.get("targetRun") for r in samples}
    if count > 1 and (len(ids) != count or not all(ids) or
                      first.get("mode") == "optimize" and not first.get("targetBuild")):
        return False
    for index, record in enumerate(samples, 1):
        item = record["context"]
        if (record.get("mode") != first.get("mode") or record.get("caseId") != first.get("caseId")
                or record.get("targetBuild") != first.get("targetBuild")
                or record.get("planSha256") != first.get("planSha256")
                or type(item.get("sampleIndex", 1)) is not int or item.get("sampleIndex", 1) != index
                or not same(dict(item, sampleIndex=index), dict(ctx, sampleIndex=index))):
            return False
    return True


def measurements(samples, expected=()):
    """Require exactly one reading per planned selector in each sample, on a single basis."""
    grouped, invalid = defaultdict(list), set()
    for rec in samples:
        seen = set()
        for row in rec["rows"]:
            key = row["id"]
            if key in seen:
                invalid.add(key)
            seen.add(key)
            grouped[key].append(row)
    invalid.update(set(expected) - grouped.keys())
    for key, rows in grouped.items():
        bases = {row.get("basisSha256") for row in rows if row["status"] != "N/A"}
        if (len(rows) != len(samples) or len(bases) > 1
                or any(r.get("required") != rows[0].get("required") for r in rows)):
            invalid.add(key)
    return grouped, invalid


def _steps(steps, samples):
    # A successful field check cannot turn a low-motion video into a measured step effect.
    for rec in samples:
        video = {row["selector"]["stepId"]: row for row in rec["rows"] if row["metric"] == "stepEffect"}
        for step in steps:
            entry = dict(stepId=step, sampleIndex=rec["context"].get("sampleIndex", 1))
            for end in ("source", "target"):
                field = rec.get("stepFields", {}).get(end, {}).get(step, {})
                entry[end] = field.get("status", "UNMEASURED")
                if field:
                    entry["fieldCount"] = field["count"]
            effect = video.get(step, {})
            entry["stepEffect"] = effect.get("status", "UNMEASURED")
            if effect.get("reason"):
                entry["reason"] = effect["reason"]
            yield entry


def report(plan, records, case_id=None):
    """Worst status per selector. A partial or duplicate series never counts as a passed selector."""
    groups = defaultdict(list)
    for rec in records:
        groups[rec["caseId"]].append(rec)
    result = {}
    for cid, entry in plan.get("coverage", {}).items():
        if case_id is not None and cid != case_id:
            continue
        summary = result[cid] = {k: v for k, v in entry.items() if k != "rules"}
        samples = groups[cid]
        count = samples[0]["context"].get("requiredSamples", 1) if samples else None
        planned = entry.get("rules", {})
        readings, invalid = measurements(samples, planned)
        complete = consistent_samples(samples) and not any(r["status"] == "BLOCKED" for r in samples)
        summary.update(samples=len(samples), requiredSamples=count,
                       completeSeries=complete and not invalid, dimensions={})
        if invalid and samples:
            summary["inconsistentSelectors"] = sorted(invalid)
        if entry.get("steps"):
            summary["stepResults"] = list(_steps(entry["steps"], samples))
        for dim in DIMENSIONS:
            tally = Counter(planned=0, required=0, requiredMeasured=0, requiredPassed=0,
                            measured=0, passed=0, failed=0, warning=0,
                            missing=0, sourceInvalid=0, diagnostic=0)
            for key, rule in planned.items():
                if rule["dimension"] != dim:
                    continue
                tally["planned"] += 1
                tally["required"] += int(rule["required"])
                rows = readings[key]
                statuses = {row["status"] for row in rows}
                if any(not r.get("sourceValid", True) for r in rows):
                    tally["sourceInvalid"] += 1
                if not complete or key in invalid or "N/A" in statuses:
                    tally["missing"] += 1
                    continue
                tally["measured"] += 1
                if rule["required"]:
                    tally["requiredMeasured"] += 1
                    tally["requiredPassed"] += int(statuses == {"PASS"})
                field = ("failed" if "FAIL" in statuses else "warning" if "WARN" in statuses else
                         "passed" if statuses == {"PASS"} else "diagnostic")
                tally[field] += 1
            summary["dimensions"][dim] = dict(tally)
    return result
