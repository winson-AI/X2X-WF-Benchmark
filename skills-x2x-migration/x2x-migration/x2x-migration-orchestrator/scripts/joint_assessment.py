"""按原验收通道归集三维结果，不产生新的通过条件，也不保留原始业务载荷。"""
from collections import Counter

import audit_findings
from observation_sources import MEDIA_FILES, media_channels

DIMENSIONS = ("UI", "DOM", "Path")
_MEDIA = MEDIA_FILES | {"visualChecks", "resources", "targetMedia"}
_TREE_CHANNELS = {"tree", "components"}
_STRUCTURE = _TREE_CHANNELS | {"layoutChecks", "interactionCoverage", "interactions",
                               "fields", "sourceFields", "targetFields"}
_ROLES = {"REPAIR_VISUAL": "x2x-visual-aligner", "REPAIR_LAYOUT": "x2x-target-implementer",
          "REPAIR_BEHAVIOR": "x2x-target-implementer", "COLLECT_SOURCE": "x2x-source-analyst",
          "COLLECT_TARGET": "x2x-target-implementer", "REVIEW_TEST": "x2x-test-designer",
          "REANALYZE": "x2x-spec-designer", "REVIEW": "x2x-migration-auditor",
          "RESTORE_ENVIRONMENT": "x2x-migration-orchestrator", "REPLAN": "x2x-migration-orchestrator"}


def issue(channel, route, detail=None, category=None):
    action = audit_findings.route(dict(channel=channel, route=route, **({"category": category} if category else {})))
    dimension = {"REPAIR_VISUAL": "UI", "REPAIR_LAYOUT": "DOM",
                 "REPAIR_BEHAVIOR": "Path"}.get(action)
    if not dimension:
        dimension = "UI" if channel in _MEDIA else "DOM" if channel in _STRUCTURE else "Path"
    result = dict(dimension=dimension, channel=channel, route=route, remediation=action, role=_ROLES[action])
    if isinstance(detail, dict):
        for key in ("kind", "id", "stepId", "step", "component", "region", "frame", "phase", "findingId", "factRef"):
            if isinstance(detail.get(key), str):
                result[key] = detail[key]
        for key in ("goal", "geometry", "other", "sourceMs", "targetMs", "stateValue", "stateExcess"):
            if key in detail and channel in ("visualChecks", "layoutChecks", "actionTiming"):
                result[key] = detail[key]
        if channel == "layoutChecks" and detail.get("kind") == "business-collection":
            result.update({k: detail[k] for k in ("missingKeys", "extraKeys", "changedKeys", "reordered") if k in detail})
        if channel == "layoutChecks" and isinstance(detail.get("attribute"), str):
            result["attribute"] = detail["attribute"]
        if channel == "visualChecks" and "diffBounds" in detail:
            result.update(diffBounds=detail["diffBounds"], sourceComponents=detail.get("sourceComponents", []),
                          rectFormat=detail.get("rectFormat", "ltrb"), unit="px")
    return result


def differences(gap):
    channel = gap.get("channel", "verification")
    details = gap.get("actual") if channel in ("visualChecks", "layoutChecks", "actionTiming", "actions", "behavior",
                                               "fields", "interactionCoverage") else None
    # Arbitrary observation channels may share these names with check results.
    if "expected" in gap or not isinstance(details, list):
        details = None
    rows = [issue(channel, gap["route"], detail, gap.get("category")) for detail in (details or [gap])]
    for row in rows:
        if "sampleIndex" in gap:
            row["sampleIndex"] = gap["sampleIndex"]
        if channel == "evaluation" and "metricId" in gap:
            row["metricId"] = gap["metricId"]
    return rows


def measured(finding):
    if not finding or not finding.get("route"):
        return []
    # The route applies to the path, each measurement has its own verdict.
    issues = [dict(issue(channel, finding["route"], detail, category), measurement=status)
              for channel, detail, category, status in audit_findings.measured(finding)]
    return issues or [issue("verification", finding["route"])]


def _checks(spec, kind, single):
    # Only checks consumed by this execution mode can establish a dimension.
    # Arbitrary channel names may also coincide with internal diagnostic keys.
    channels = set(spec.get("channels", ())) if single or "plannedCaseId" in spec else set()
    facets = {} if single else spec.get("facets", {})
    visual = bool(channels & MEDIA_FILES or "visualChecks" in spec or "visual" in facets)
    structure = bool(channels & _TREE_CHANNELS or kind in {"ui-structure", "window-insets"}
                     or {"layoutChecks", "interactionCoverage", "fieldChecks", "actionChecks"} & spec.keys())
    functional = bool(channels - MEDIA_FILES - _TREE_CHANNELS - {"resources"}
                      or {"actionChecks", "behaviorEvidence"} & spec.keys()
                      or facets.keys() & {"api", "data", "telemetry"} or (not single and spec.get("testIds"))
                      or kind in {"unit-test", "integration-test"})
    return {"UI": visual, "DOM": structure, "Path": functional}


def _failed(issues):
    return any(i["measurement"] == "FAIL" if "measurement" in i
               else i.get("remediation", "").startswith("REPAIR_") for i in issues)


def dimensions(spec, current, issues, *, single=None):
    if single is None:
        single = "acceptanceId" not in spec
    kind = None if single else spec.get("kind")
    checks = _checks(spec, kind, single)
    interaction = (single or "plannedCaseId" in spec) and "interaction" in spec.get("channels", ())
    ui = checks["UI"] or checks["DOM"] or spec.get("ui") or (interaction and spec.get("actions")) or kind in {
        "ui-runtime", "window-fullscreen-transition"}
    result = {}
    for dim, checked in checks.items():
        relevant = [item for item in issues if item["dimension"] == dim]
        # A per-check verdict takes priority over the fallback repair routing.
        failed = _failed(relevant)
        if current in ("INVALIDATED", "BLOCKED") and spec.keys() == {"id"} and not failed:
            status = "MISSING"
        elif not ui and dim != "Path" and not relevant:
            status = "N/A"
        elif current == "INVALIDATED":
            status = "MISSING"
        elif failed and current in {"BLOCKED", "FAIL"}:
            status = "DIFFERENCE"
        elif current == "BLOCKED" or relevant:
            status = "MISSING"
        elif not checked or current == "UNTESTED":
            status = "UNTESTED"
        elif current == "PASS":
            status = "PASS"
        else:
            status = "PROVISIONAL"
        result[dim] = dict(status=status)
        if status == "DIFFERENCE" and any(i.get("measurement") == "BLOCKED" for i in relevant):
            result[dim]["missingEvidence"] = True
        if status == "N/A":
            result[dim]["reason"] = "冻结路径未声明界面或结构检查"
    return result


def _schedule(spec, single):
    """The plan and the verdict must agree on exactly which step a check covers."""
    actions = spec.get("actions", [])
    channels = spec.get("channels", []) if single else media_channels(spec)
    checks = spec.get("actionChecks", [])
    frames = {r["step"] for r in spec.get("visualChecks", {}).get("frames", [])}
    layouts = {r.get("step") for r in spec.get("layoutChecks", {}).get("components", [])}
    for index in range(len(actions)):
        step = checks[index]["id"] if index < len(checks) else None
        final = index == len(actions) - 1
        measured = {"UI": step in frames or (final and "after" in channels),
                    "DOM": step is not None and step in layouts, "Path": step is not None}
        yield index, step, final, measured


def capture_capabilities(cfg):
    """Keep only public capture capabilities for the plan, packet and reassessment."""
    return {side: dict(capabilities=sorted({"tree", "after", "video", "screenshot"}.intersection(
            cfg[side]["capabilities"]))) for side in ("source", "target") if "capabilities" in cfg.get(side, {})}


def checkpoint_plan(specs, endpoints, *, single):
    """Propose capture obligations without inventing selectors, payloads or expected results."""
    plan = {}
    for spec in specs:
        if not spec.get("actions"):
            continue
        dims = dimensions(spec, "UNTESTED", [], single=single)
        if dims["UI"]["status"] == dims["DOM"]["status"] == "N/A":
            continue
        rows = plan[spec["id"]] = []
        timed = {frame["step"] for frame in spec.get("visualChecks", {}).get("frames", [])}
        for index, step, final, measured in _schedule(spec, single):
            action = spec["actions"][index]
            needs = {"UI": "after" if final else "visualChecks.frames",
                     "DOM": "layoutChecks.components", "Path": "actionChecks.after"}
            required = {"tree", "after" if final else "video"}
            if step in timed:
                required.add("video")
            if index == 0 and "visualChecks" in spec:
                required.add("screenshot")
            row = dict(index=index, stepId=step or f"step-{index+1}",
                       missing={d: needs[d] for d in DIMENSIONS if not measured[d]},
                       capture=sorted(required), role="x2x-test-designer", endpoints={})
            if isinstance(action, dict) and action.get("factRef"):
                row["factRef"] = action["factRef"]
            for side in ("source", "target"):
                caps = endpoints.get(side, {}).get("capabilities")
                row["endpoints"][side] = dict(role=_ROLES["COLLECT_" + side.upper()],
                    unsupported=sorted(required - set(caps)) if caps is not None else None)
            rows.append(row)
    return plan


def checkpoints(spec, status, dimensions, issues, *, single=None):
    """A final screen cannot demonstrate what happened between UI actions."""
    if single is None:
        single = "acceptanceId" not in spec
    if not spec.get("actions") or all(dimensions.get(k, {}).get("status", "N/A") == "N/A" for k in ("UI", "DOM")):
        return []
    rows = []
    for index, step, final, measured in _schedule(spec, single):
        values = {}
        for dim, checked in measured.items():
            details = [i for i in issues if i["dimension"] == dim and (
                (step is not None and step in (i.get("stepId"), i.get("step")))
                or (final and "after" in (i.get("frame"), i.get("channel"))))]
            if _failed(details) and dimensions[dim]["status"] == "DIFFERENCE":
                values[dim] = "DIFFERENCE"
            elif details or status in ("BLOCKED", "INVALIDATED"):
                values[dim] = "MISSING"
            elif not checked or status == "UNTESTED":
                values[dim] = "UNTESTED"
            else:
                values[dim] = "PASS" if status == "PASS" and dimensions[dim]["status"] == "PASS" else "PROVISIONAL"
        rows.append(dict(index=index, stepId=step, dimensions=values))
    return rows


def with_checkpoints(dimensions, rows):
    result = dimensions.copy()
    for dim in dimensions:
        if dimensions[dim]["status"] == "PASS" and any(r["dimensions"][dim] != "PASS" for r in rows):
            result[dim] = dict(status="UNTESTED", reason="缺少逐步实测")
    return result


def totals(paths):
    counts = {}
    for dim in DIMENSIONS:
        rows = Counter(p["dimensions"][dim]["status"] for p in paths)
        counts[dim] = dict(applicable=len(paths) - rows["N/A"], passed=rows["PASS"],
                           differences=rows["DIFFERENCE"], missing=rows["MISSING"],
                           untested=rows["UNTESTED"], provisional=rows["PROVISIONAL"],
                           notApplicable=rows["N/A"])
    return counts
