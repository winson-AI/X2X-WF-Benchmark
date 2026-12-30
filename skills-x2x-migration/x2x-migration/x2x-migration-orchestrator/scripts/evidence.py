"""从冻结路径与实际观测重算验收项。采集器不提供判定。"""
from contextlib import contextmanager
from pathlib import Path
import uuid

import action_evidence
import behavior_evidence
import build_groups
import fidelity_checks
import acceptance_goals
import dom_knowledge
import capability_plan
import app_content
import knowledge_router
import repair_context
from fidelity_checks import validate_viewport
from migration_geometry import matches_viewport
import runtime_session
import case_quality
import governance as gov
import live_capture
import timing_evidence
import state_effects
import execution_receipt
import stability
import metric_coverage
from image_evidence import PNG, image_format
import field_checks
import interaction_coverage
import observation_sources
import scenario_inputs
import slice_context
import source_reference
import source_sampling
import source_execution
import joint_assessment
from observation_sources import MEDIA_FILES, media_channels
from runtime_coverage import action_facts, Coverage


def source_report(cfg, base, owners, pinned=None):
    if "sourceCoverage" not in cfg:
        gov.require(not any("factRefs" in row or any(isinstance(a, dict) and "factRef" in a
                        for a in row.get("actions", [])) for row in owners or []),
                    "source facts require sourceCoverage")
        return None
    from source_coverage import analyze
    return analyze(cfg["sourceCoverage"], base, (base / cfg["source"]["root"]).resolve(),
                   owners, pinned=pinned)


def validate(spec, *, single=False):
    if not single and "plannedCaseId" in spec:
        gov.text(spec["plannedCaseId"], "planned case ID")
        channels, expected = spec.get("channels"), spec.get("expected")
        gov.require(isinstance(spec.get("actions"), list) and isinstance(channels, list)
                    and all(isinstance(k, str) and k.strip() for k in channels)
                    and len(set(channels)) == len(channels) and isinstance(expected, dict)
                    and expected.get("logic") is not None
                    and required_channels(spec, {}) <= set(channels), "invalid planned observations")
        gov.require(expected.keys() <= set(observation_sources.value_channels(spec, single=True)),
                    "explicit media expectations require a single-run comparison")
    build_groups.validate(spec)
    action_evidence.validate(spec)
    runtime_session.validate(spec)
    fidelity_checks.validate(spec)
    gov.require("motionBindings" not in spec or "liveExecution" in spec, "motion bindings require live capture")
    execution_receipt.validate(spec)
    state_effects.validate(spec)
    if not single and "plannedCaseId" not in spec:
        gov.require(not spec.get("applicationProbe"), "application probe requires a planned path")
        # Command assertions cannot carry an arbitrary unverified observations object.
        actual = media_channels(spec)
        gov.require(all(r["channel"] in actual and r["kind"] not in {"semantic-dynamic", "render-noise"}
                        for r in spec.get("dynamicContent", []))
                    and all(rule["kind"] == "node" or rule["kind"] == "region" and {"screenshot", "after"} <= actual
                            for rule in spec.get("localEffects", [])),
                    "business or media effects require a planned observation path")
    if not single and app_content.policy(spec):
        gov.require(validate_viewport(spec), "freeze app content viewport")
    observation_sources.validate(spec, single=single)
    if "stateId" in spec:
        gov.text(spec["stateId"], "state ID")
    if "behaviorEvidence" in spec:
        behavior_evidence.validate(spec["behaviorEvidence"])
    if "interactionCoverage" in spec:
        interaction_coverage.validate(spec["interactionCoverage"])
    if "viewport" in spec and ("visualChecks" in spec or "layoutChecks" in spec
                               or not single and "plannedCaseId" in spec):
        validate_viewport(spec, spec["viewport"])
    if enhanced(spec) or spec.get("responseTiming"):
        gov.require("input" in spec, "evidence requires frozen input")


def enhanced(spec):
    return bool(state_effects.control_tasks(spec)) or any(key in spec for key in ("responseTiming", "interactionCoverage", "behaviorEvidence", "fieldChecks",
                                       "actionChecks", "observationSources", "plannedCaseId",
                                       "runtimeSession", "visualChecks", "layoutChecks"))


def requires_build(spec, side):
    return bool(state_effects.control_tasks(spec)) or (any(k in spec for k in ("responseTiming", "behaviorEvidence", "fieldChecks", "actionChecks",
                                    "runtimeSession", "visualChecks", "layoutChecks"))
            or side in spec.get("buildGroups", {}) or side in spec.get("observationSources", {}))


def required_channels(spec, policy):
    """Channel requirements shared by static planning and strict execution checks."""
    required = set(policy.get("requiredChannels", [])) | {"logic"} | set(spec.get("expected", {}))
    required.update(media_channels(spec))
    if spec.get("ui"):
        required.update(("tree", "components", "interaction", "screenshot"))
        if spec.get("actions"):
            required.add("after")
    return required


def _channel_gaps(spec, endpoints, single):
    if single or "plannedCaseId" in spec:
        required = required_channels(spec, endpoints.get("policy", {}))
        channels = set(spec.get("channels", []))
        if "logic" not in spec.get("expected", {}):
            yield dict(caseId=spec["id"], field="logic", reason="missing-assertion")
        for key in sorted(required - channels):
            yield dict(caseId=spec["id"], field=key, reason="missing-case-channel")
    else:
        channels = media_channels(spec)
    for side in ("source", "target"):
        endpoint = endpoints.get(side, {})
        if not single and "capabilities" not in endpoint:
            continue
        for key in sorted(channels - set(endpoint.get("capabilities", []))):
            if key == "tree" and "fieldChecks" in spec and "capabilities" in endpoint:
                continue  # already attributed by the field checker
            yield dict(caseId=spec["id"], side=side, field=key, reason="unsupported-channel")


def preflight(specs, endpoints, root, pinned=None, *, single=False, source_only=False):
    """Evaluate frozen input constraints and declared capabilities without running hooks."""
    samples = []
    gov.require(isinstance(specs, list) and specs, "empty scenario inventory")
    seen = set()
    for spec in specs:
        cid = spec["id"]
        gov.require(isinstance(cid, str) and cid.strip(), "missing case or path ID")
        gov.require(cid not in seen, "duplicate case or path ID")
        seen.add(cid)
        validate(spec, single=single)
        if single or "plannedCaseId" in spec:
            source_sampling.require_replicas(spec, source_reference.sample_count(endpoints))
        if not source_only and stability.policy(endpoints)["finalSamples"] > 1:
            gov.require(requires_build(spec, "target"), "target sampling requires build-bound observations: " + cid)
        if ("visualChecks" in spec or "layoutChecks" in spec) and "viewport" in endpoints.get("policy", {}):
            validate_viewport(spec, endpoints["policy"]["viewport"])
        sample = scenario_inputs.validate(spec, root, pinned)
        if sample:
            samples.append(sample)
    report = field_checks.preflight(specs, endpoints)
    planned = capability_plan.checks(endpoints, specs, root if single else None, pinned, source_only=source_only)
    if planned:
        report["executionChecks"] = []
        for check in planned:
            entry = {k: check[k] for k in ("id", "side", "pathIds", "required")}
            if "binding" in check:
                if endpoints.get("_route"):
                    capability_plan.adapter_for(check, specs, endpoints["_route"], preview=True)
                entry.update(check["binding"], requirements=check["requirements"])
            report["executionChecks"].append(entry)
    for spec in specs:
        if endpoints.get("_route", {}).get("domKnowledge"):
            dom_knowledge.select(endpoints["_route"], spec, preview=True, source_only=source_only)
    for key, items in action_evidence.preflight(specs, endpoints).items():
        report[key].extend(items)
    for spec in specs:
        report["issues"].extend(case_quality.issues(spec, single=single))
        report["issues"].extend(_channel_gaps(spec, endpoints, single))
    report["caseWarnings"] = list(case_quality.warnings(specs))
    report["checkpointPlan"] = joint_assessment.checkpoint_plan(specs, endpoints, single=single)
    if report["issues"]:
        report["status"] = "GAPS"
    return dict(report, samples=samples, suggestions=scenario_inputs.suggestions(specs))


def require_ready(paths):
    """Recheck declarations on restored plans before execution or accepting evidence."""
    for spec in paths:
        validate(spec)
        for issue in case_quality.issues(spec, single=False):
            raise ValueError(f"{issue.get('route', 'TEST')}: {spec['id']} {issue['reason']}")


def session_rule(spec, side):
    return runtime_session.request(spec, side, set(spec.get("channels", [])) | media_channels(spec))


def request(spec, side=None, *, snapshot_before=False):
    """Expose collection requirements without disclosing expected payloads or counts."""
    rule = spec.get("behaviorEvidence", {})
    result = dict(caseId=spec["id"], inputSha256=gov.digest(spec["input"]),
                  tree="tree" in media_channels(spec), **behavior_evidence.request(rule))
    result.update(fidelity_checks.request(spec))
    if side == "source" and state_effects.control_tasks(spec):
        result["valueControls"] = state_effects.control_tasks(spec)
    if "applicationProbe" in spec:
        if "sampling" in spec["applicationProbe"]:
            result["probeSampling"] = dict(spec["applicationProbe"]["sampling"])
        result["probeSites"] = (spec["applicationProbe"][side] if side else
                                {s:spec["applicationProbe"][s] for s in ("source","target")})
    if "responseTiming" in spec:
        result["timingMetrics"] = {k:v["metric"] for k,v in spec["responseTiming"].items()}
    if "executionChecks" in spec:
        if "liveExecution" in spec:
            result["liveExecution"] = live_capture.request(spec, side)
            if side == "source" and spec.get("motionBindings"):
                controls = {k:v["intervention"] for k,v in spec["motionBindings"].items() if "intervention" in v}
                if controls:
                    result["motionInterventions"] = controls
                result["motionSites"] = {k: v["site"] for k,v in spec["motionBindings"].items() if "site" in v}
        result["executionDevice"] = spec["executionChecks"][side] if side else spec["executionChecks"]
    if rules := spec.get("layoutChecks", {}).get("collections"):
        result["collections"] = [dict(role=r[side] if side else {s:r[s] for s in ("source", "target")},
                                      fields=r["fields"], timeline=r.get("timeline", False)) for r in rules]
    if "runtimeSession" in spec:
        result["runtimeSession"] = session_rule(spec, side)
        result["actions"] = spec.get("actions", [])
    if "stateId" in spec:
        result["stateId"] = spec["stateId"]
    if "plannedCaseId" in spec:
        result.update(actions=spec["actions"], observationChannels=observation_sources.value_channels(spec))
    if "plannedCaseId" in spec or "visualChecks" in spec or "layoutChecks" in spec:
        media = MEDIA_FILES & media_channels(spec)
        if media:
            result["mediaChannels"] = sorted(media)
        if media or "layoutChecks" in spec:
            viewport = validate_viewport(spec)
            if viewport is not None:
                result["viewport"] = viewport
    if "buildGroups" in spec:
        result["buildGroups"] = spec["buildGroups"]
    sources = spec.get("observationSources", {})
    if sources and (side is None or side in sources):
        result["observationSources"] = sources if side is None else sources[side]
    if "actionChecks" in spec:
        result["actionChecks"] = action_evidence.request(spec, side)
    if snapshot_before and result["capture"] and spec.get("actions") and (
            "fieldChecks" in spec or "actionChecks" in spec or "layoutChecks" in spec):
        result["afterTree"] = True
    if "fieldChecks" in spec:
        result["beforeTree"] = field_checks.needs_before(spec)
        result["fieldChecks"] = (field_checks.request(spec, side) if side else
                                 {s: field_checks.request(spec, s) for s in ("source", "target")})
    actions = list(action_facts(spec))
    if actions:
        result["actionFacts"] = actions
        mapping = spec.get("interactionCoverage", {}).get("idMap", {})
        mapped = {a["target"]: mapping[a["target"]] for a in actions if a["target"] in mapping}
        if mapped and side != "source":
            result["interactionIdMap"] = mapped
    return result


def context(spec, side, token, build, media=None):
    ctx = dict(caseId=spec["id"], verificationId=token, side=side,
               inputSha256=gov.digest(spec["input"]), buildSha256=build)
    if media is not None:
        ctx["media"] = media
    return ctx


def claim_run(run_id, used):
    marker = gov.digest(["runId", gov.text(run_id, "runId")])
    gov.require(marker not in used, "reused runId")
    used.add(marker)


def bind_run(spec, row, used, *, inline=False):
    """Use one execution identity for all measurements in this observation."""
    if "behaviorEvidence" in spec:
        # The behavior verifier claims this ID along with the event window and capture.
        run = row.get("behaviorEvidence", {}).get("runId")
    else:
        if inline and "fieldChecks" in spec:
            run = row["fieldContext"]["runId"]
        elif inline and "actionChecks" in spec:
            run = row["actionEvidence"]["runId"]
        elif inline and any(k in spec for k in ("runtimeSession", "visualChecks", "layoutChecks", "responseTiming")):
            run = row["runId"]
        elif inline and "observationRefs" not in row:
            run = row["buildContext"]["runId"]
        else:
            run = row["runId"]
        claim_run(run, used)
    gov.require(row.get("runId", run) == run, "mixed execution IDs")
    return run


def inline_trees(row, observations, collection, snapshot_before):
    """Keep a pre-action capture paired with its screenshot, even with post-action assertions."""
    tree = observations.get("tree")
    if "actionChecks" in collection:
        gov.require("tree" not in observations or tree is not None, "empty tree")
        for name in ("beforeTree", "afterTree"):
            gov.require(name not in row or row[name] is not None, "empty " + name)
    if snapshot_before and collection.get("capture"):
        if collection.get("afterTree"):
            gov.require("beforeTree" not in row or gov.same(row["beforeTree"], tree),
                        "capture and initial tree disagree")
            gov.require("afterTree" in row, "missing afterTree")
        return tree, row.get("afterTree")
    if "actionChecks" in collection and "afterTree" in row:
        gov.require(tree is None or gov.same(row["afterTree"], tree), "conflicting final trees")
        tree = row["afterTree"]
    return row.get("beforeTree"), tree


def fields(spec, side, row, tree, before, ctx, run, viewport=None):
    if "fieldContext" in row:
        binding = row["fieldContext"]
        gov.require(gov.same(binding, dict(ctx, runId=run)), "stale field context: " + spec["id"])
    if "fieldValues" in row:
        gov.require(isinstance(row["fieldValues"], dict), "invalid fieldValues")
    viewport = viewport or spec.get("interactionCoverage", {}).get("viewport")
    return field_checks.verify(spec, side, tree, before, row.get("fieldValues"), viewport)


def field_route(result):
    return ("DATA" if any(i["kind"] == "initial-state-mismatch" for i in result["issues"])
            else "TEST")


def behavior(spec, actual, ctx, used):
    result = behavior_evidence.verify(spec["behaviorEvidence"], actual, ctx, used=used)
    if isinstance(actual, dict):
        capture = actual.get("capture")
        run_id = actual.get("runId")
        if isinstance(run_id, str) and run_id:
            claim_run(run_id, used)
        capture_id = capture.get("captureId") if isinstance(capture, dict) else None
        if isinstance(capture_id, str) and capture_id:
            marker = gov.digest(["captureId", capture_id])
            gov.require(marker not in used, "reused captureId")
            used.add(marker)
    return result


def interactions(spec, source, target):
    return interaction_coverage.compare(source, target, spec["interactionCoverage"])


def matching_paths(plan, check):
    for path in plan["paths"]:
        if (path["acceptanceId"] in check["acceptanceIds"]
                and path["acceptanceCheckId"] in check["acceptanceCheckIds"]
                and path["kind"] == check["kind"] and path["target"] == check["target"]
                and (enhanced(path) or "input" in path)):
            yield path


def routed_plan(root, state, plan):
    """Use the same sealed endpoint bindings in the runner and independent replay."""
    if "routeSha256" in state:
        route = slice_context.frozen_route(root, state)
        if "targetSampling" in route:
            phase = "finalSamples" if state.get("workflowStatus") == "final_validating" else "targetSamples"
            plan = dict(plan, targetSamples=route["targetSampling"][phase])
        guidance = route.get("domKnowledge", {})
        if "planning" in plan:
            gov.require(gov.same(plan["planning"].get("domKnowledge", {}), guidance),
                        "changed DOM knowledge in plan")
        probes = state.get("executionReceipts", route.get("executionReceipts", []))
        if probes:
            plan = dict(plan, executionReceipts=probes)
        if guidance or route.get("documents"):
            bound = dict(plan, domKnowledge=guidance, snapshotDocuments=route.get("documents", []))
            if "planning" in plan:
                bound["planning"] = dict(plan["planning"], snapshotDocuments=route.get("documents", []))
            return bound
    return plan


def _dom_request(plan, spec):
    guidance = dom_knowledge.select(plan.get("planning", plan), spec)
    result = {"domKnowledge": guidance} if guidance else {}
    adapters = {s: binding for s in ("source", "target") if (binding := capability_plan.select(plan, spec, s))}
    if adapters:
        result["executionAdapters"] = adapters
    docs = plan.get("snapshotDocuments", [])
    if docs:
        result["knowledgeBySide"] = {s: knowledge_router.assignment(docs, spec, "verification", s)
                                     for s in ("source", "target")}
    return result


def prepare(root, state, check, log_path):
    plan = routed_plan(root, state, gov.plan_for(root, state))
    require_ready(p for p in plan["paths"] if p["acceptanceId"] in check["acceptanceIds"])
    paths = list(matching_paths(plan, check))
    if not paths:
        return None
    for spec in paths:
        scenario_inputs.validate(spec, root)
        gov.require(plan.get("targetSamples", 1) == 1 or requires_build(spec, "target"),
                    "target sampling requires build-bound observations")
    output = str(log_path) + ".observations.json"
    gov.require(not Path(output).exists() and not Path(output).is_symlink(), "use fresh observations")
    token = uuid.uuid4().hex
    sampling = {"targetSamples": plan["targetSamples"]} if "targetSamples" in plan else {}
    return dict(verificationId=token, output=output, root=str(root),
                paths=[dict(request(p), input=p["input"], **sampling, **_dom_request(plan, p),
                            **source_execution.target_request(plan.get("planning"), p, token)) for p in paths])


def media_path_id(root, path):
    return gov.digest(["media", path.relative_to(root).as_posix()])


def claim_media(root, path, used):
    stat = path.stat()
    for marker in (media_path_id(root, path), gov.digest(["media", [stat.st_dev, stat.st_ino]])):
        gov.require(marker not in used, "reused media file")
        used.add(marker)
    return path


def _media(root, ref, used):
    return claim_media(root, gov.artifact(root, ref), used)


def tree_names(spec, row):
    """Formal verification and delivery review must account for the same slice files."""
    required = media_channels(spec) & {"tree"}
    if field_checks.needs_before(spec):
        required.add("beforeTree")
    if "actionChecks" in spec:
        required.update({"tree", "beforeTree", "afterTree"}.intersection(row))
    return required


def _slice_trees(root, spec, row, used):
    trees = {}
    for name in sorted(tree_names(spec, row)):
        # An explicit final tree may repeat the normal channel reference.
        if name == "tree" and "afterTree" in trees and gov.same(row[name], row["afterTree"]):
            trees[name] = trees["afterTree"]
        else:
            trees[name] = gov.read(_media(root, row[name], used))
    if "afterTree" in trees and "tree" in trees:
        gov.require(gov.same(trees["tree"], trees["afterTree"]), "conflicting final trees")
    return trees.get("beforeTree"), trees.get("afterTree", trees.get("tree"))


def _slice_context(root, spec, side, row, artifacts=None):
    if not requires_build(spec, side):
        return None
    if artifacts is None:
        gov.artifact(root, row["build"])
    else:
        artifacts.check(row["build"])
    return context(spec, side, row["verificationId"], row["build"]["sha256"])


def resolve_sources(root, spec, side, row):
    """Reopen a recorded probe for history without claiming another run or file."""
    ctx = _slice_context(root, spec, side, row) if side in spec.get("observationSources", {}) else None
    return observation_sources.resolve(root, spec, side, row, ctx)


def prepare_observation(root, spec, side, row, used, *, folder=None, ctx=None, dispatches=None, artifacts=None):
    """Check the original execution and sample before interpreting probe disagreements."""
    case_quality.observation(spec, row)
    inline = folder is not None
    gov.require((not inline or row["id"] == spec["id"]) and gov.same(row["consumedInput"], spec["input"]),
                "incomparable input: " + spec["id"])
    if inline or "plannedCaseId" in spec or ("actionChecks" in spec and "actions" in row) or "runtimeSession" in spec:
        gov.require(gov.same(row["actions"], spec.get("actions", [])), "incomparable actions: " + spec["id"])
    if not inline:
        ctx = _slice_context(root, spec, side, row, artifacts)
    row, _ = observation_sources.resolve(
        folder if inline else root, spec, side, row, ctx, inline=inline,
        claim=lambda path: claim_media(root, path, used))
    run = bind_run(spec, row, used, inline=inline) if not inline or ctx is not None else None
    if ctx and "buildSha256" in row:
        gov.require(row["buildSha256"] == ctx["buildSha256"], "mismatched observation build")
    if inline and ("visualChecks" in spec or "layoutChecks" in spec):
        bound = ({"actionChecks", "behaviorEvidence", "fieldChecks", "runtimeSession"} & spec.keys()
                 or side in spec.get("buildGroups", {}) or "observationRefs" in row)
        gov.require(all(row.get(k, v if bound else None) == v for k, v in ctx.items()),
                    "mismatched visual or layout execution")
    if "runtimeSession" in spec:
        step = runtime_session.verify(row["runtimeSession"], dict(ctx, runId=gov.text(run, "session run")),
                                      session_rule(spec, side), row)
        if step is not None and dispatches is not None:
            if side == "source":
                dispatches[spec["id"]] = step
            else:
                gov.require(dispatches.get(spec["id"]) == step, "incomparable actions: business trigger step")
    state_effects.verify_controls(spec, side, row, ctx, run)
    timing_evidence.verify(spec, side, row, ctx, run)
    for control in row.get("valueControls", {}).values():
        for trial in control["runs"]:
            claim_run(trial["runId"], used)
    if "sampling" in spec.get("applicationProbe", {}):
        for extra in row["applicationTrace"]["samples"]:
            claim_run(extra["trace"]["runId"], used)
    execution_receipt.verify(folder if inline else root, spec, side, row, ctx, run, inline,
                             lambda path: claim_media(root, path, used))
    return row, ctx, run


def measurement_key(side, channel):
    """Keep the same check identity across single runs and slice receipts."""
    return side if channel == "behavior" else side + channel.title()


def measurements(spec, side, row, ctx, run, used, *, before, tree, media, viewport=None, transitions=None):
    """Apply the same independent checks to either transport's normalized observations."""
    if "fieldChecks" in spec:
        yield "fields", fields(spec, side, row, tree, before, ctx, run, viewport)
    if "actionChecks" in spec:
        yield "actions", action_evidence.verify(
            spec, side, row, ctx, run, before=before, after=tree, viewport=viewport, used=used,
            transitions=transitions)
    if "behaviorEvidence" in spec:
        binding = dict(ctx, media=media) if media else ctx
        yield "behavior", behavior(spec, row.get("behaviorEvidence"), binding, used)


def collect_channels(values, channels):
    """Separate declared values from missing probes without treating false or zero as absent."""
    gov.require(isinstance(values, dict), "missing observations")
    measured, missing = {}, []
    for key in channels:
        value = values.get(key)
        if key.startswith(("fact:", "effect:")) and case_quality.measurement_strength(
                value, named=key.startswith("effect:")) != "behavior":
            missing.append(key)
            continue
        if value is None or (key in ("tree", "components", "interaction", "resources", "api") and not value):
            missing.append(key)
        else:
            measured[key] = value
    return measured, missing


def check_values(measured, expected, *, partial=False):
    """Retain only mismatched channel names. Partial measurements cannot establish a pass."""
    missing = expected.keys() - measured.keys()
    gov.require(partial or not missing, "incomplete comparison")
    issues = [dict(channel=k, kind="value-mismatch") for k in sorted(expected.keys() - missing)
              if not gov.same(measured[k], expected[k])]
    return dict(status="FAIL" if issues else "BLOCKED" if missing else "PASS", issues=issues)


def validate_video(path):
    """Reject obvious substitutions in bounded memory. Actual decoding belongs to the adapter."""
    with path.open("rb") as stream:
        header = stream.read(len(PNG))
        gov.require(header, "empty video")
        gov.require(not header.startswith(PNG), "still image is not a recording")
        if header.startswith(b"\xff\xd8"):
            stream.seek(-2, 2)
            gov.require(stream.read(2) != b"\xff\xd9", "still image is not a recording")
    try:
        with path.open(encoding="utf-8-sig") as stream:
            for block in iter(lambda: stream.read(65536), ""):
                if any(not c.isprintable() and not c.isspace() for c in block):
                    return
    except UnicodeDecodeError:
        return
    raise ValueError("text is not a recording")


def video_samples(row):
    return {frame["at"]: frame["image"]["sha256"] for frame in row.get("visualFrames", [])}


def _video_proof(probes, captures, required):
    gov.require(isinstance(probes, dict) and probes.keys() == captures.keys(), "missing video probes")
    for side, probe in probes.items():
        gov.require(isinstance(probe, dict), "invalid video probe")
        case_quality.completed(probe)
        duration = probe.get("durationMs")
        samples = probe.get("frames")
        gov.require(probe.get("sha256") == captures[side]["video"] and probe.get("decoded") is True
                    and type(duration) in (int, float) and duration > 0
                    and isinstance(samples, list) and samples, "unverified video decode")
        last = -1
        decoded = {}
        for frame in samples:
            gov.require(isinstance(frame, dict), "invalid decoded video frame")
            case_quality.completed(frame)
            at, stamp = frame.get("atMs"), frame.get("sha256")
            gov.require(type(at) in (int, float) and 0 <= at <= duration and last < at
                        and isinstance(stamp, str) and len(stamp) == 64
                        and all(c in "0123456789abcdef" for c in stamp)
                        and stamp != probe["sha256"], "invalid decoded video frame")
            decoded[at] = stamp
            last = at
        gov.require(all(decoded.get(at) == sha for at, sha in required.get(side, {}).items()),
                    "decoded frames disagree with visual samples")


def media_decisions(comparison, token, captures, *, path_id=None, samples=None, spaces=None):
    """A comparator must cover the complete case/channel matrix in either execution mode."""
    rows = comparison.get("decisions")
    case_quality.completed(comparison, verdict=isinstance(rows, list) and any(
        isinstance(d, dict) and d.get("status") == "FAIL" for d in rows))
    gov.require(comparison.get("comparable") is True and case_quality.has_evidence(comparison.get("evidence")),
                "pair is not comparable")
    if captures or "verificationId" in comparison or "captures" in comparison:
        gov.require(comparison.get("verificationId") == token and gov.same(comparison.get("captures"), captures),
                    "stale or mismatched media comparison")
    matrix = {path_id: captures} if path_id is not None else captures
    pairs = {(cid, key) for cid, capture in matrix.items() for key in capture["source"]}
    gov.require(isinstance(rows, list) and len(rows) == len(pairs)
                and {(d["id"], d["channel"]) for d in rows} == pairs, "incomplete media evaluation")
    for decision in rows:
        case_quality.completed(decision, verdict=True)
        gov.require(decision["status"] in ("PASS", "FAIL") and case_quality.has_evidence(decision.get("evidence")),
                    "missing media verdict")
        key = decision["channel"]
        pair = matrix[decision["id"]]
        # Never let a fresh envelope mask a decision for a different run, sample or file.
        expected = dict(verificationId=token, caseId=decision["id"], channel=key,
                        sourceSha256=pair["source"][key], targetSha256=pair["target"][key])
        for proof in (decision, decision["evidence"]):
            if isinstance(proof, dict):
                gov.require(all(proof.get(k, v) == v for k, v in expected.items()),
                            "contradictory media binding")
        if decision["id"] in (spaces or {}):
            geometry = spaces[decision["id"]]
            gov.require(gov.same(decision.get("captureSpaces"), geometry)
                        and (not isinstance(decision["evidence"], dict)
                             or gov.same(decision["evidence"].get("captureSpaces", geometry), geometry)),
                        "unbound app content comparison")
        if key == "video":
            _video_proof(decision.get("videoProbes"), pair, (samples or {}).get(decision["id"], {}))
    return rows


def _compare_media(root, spec, pair, token, captures, used, visual=None):
    spaces = (visual or {}).get("captureSpaces")
    source, target = captures["source"], captures["target"]
    if "mediaComparison" not in pair["target"]:
        gov.require("video" not in source, "video requires a semantic comparator")
        if spaces:
            exact = app_content.exact_stills(visual)
            return check_values(exact, {k: True for k in source})
        return check_values(target, source)
    report = gov.read(_media(root, pair["target"]["mediaComparison"], used))
    samples = {spec["id"]: {side: video_samples(row) for side, row in pair.items()}} if "visualChecks" in spec else {}
    decisions = media_decisions(report, token, captures, path_id=spec["id"], samples=samples,
                                spaces={spec["id"]: spaces} if spaces else None)
    issues = [dict(channel=d["channel"], kind="media-mismatch") for d in decisions if d["status"] == "FAIL"]
    return dict(status="FAIL" if issues else "PASS", issues=issues)


def _slice_capture(root, row, key, used, viewport):
    file = _media(root, row[key], used)
    if key == "video":
        validate_video(file)
    else:
        image_format(file.read_bytes(), viewport)
    return row[key]["sha256"]


def _capture_viewport(spec, row, reference):
    viewport = row["viewport"]
    gov.require(row.get("stable") is True, "unstable capture")
    if reference is None:
        validate_viewport(spec, viewport)
        if "viewport" in spec:
            gov.require(matches_viewport(viewport, spec["viewport"], allow_extra=True),
                        "capture differs from frozen viewport")
    else:
        gov.require(matches_viewport(viewport, reference), "incompatible capture viewport")
    return viewport


_OBSERVATION_ERRORS = (OSError, ValueError, TypeError, AttributeError, KeyError)


class IncompleteCollection(ValueError):
    def __init__(self, side, cause, results, channels=()):
        super().__init__(str(cause))
        self.side = side
        self.channels = list(channels)
        # A late collection error cannot certify a partial pass or erase a measured defect.
        self.failures = {k: v for k, v in results.items() if v["status"] != "PASS"}


@contextmanager
def _collect(side, results, *channels):
    try:
        yield
    except IncompleteCollection:
        raise
    except _OBSERVATION_ERRORS as exc:
        if blocked_route(exc) == "TEST":
            raise IncompleteCollection(side, exc, results, channels) from exc
        raise


def _planned_observations(root, spec, side, row, used, expected, results):
    """Compare independent values and the verified file tree together, even on partial input."""
    # The required logic channel keeps a missing observations object blocked.
    inline = row.get("observations", {})
    values, missing = collect_channels(inline, observation_sources.value_channels(spec))
    gov.require(MEDIA_FILES.isdisjoint(inline), "submit media as independent files")
    error = None
    try:
        before, tree = _slice_trees(root, spec, row, used)
        if "tree" in spec["channels"]:
            gov.require(tree and ("tree" not in inline or gov.same(tree, inline["tree"])),
                        "empty or conflicting planned tree")
            values["tree"] = tree
    except _OBSERVATION_ERRORS as exc:
        if blocked_route(exc) != "TEST":
            raise
        error = exc
        missing.append("tree")
    verdict = check_values(values, expected, partial=bool(missing))
    if not missing or verdict["status"] == "FAIL":
        results[side + "Channels"] = verdict
    if missing:
        reason = error or "missing observation: " + ", ".join(missing)
        raise IncompleteCollection(side, reason, results, missing) from error
    return values, before, tree


def _collect_sides(root, spec, pair, token, used, tracker, *, prior=None, baseline_request=None, guidance=None, source_claims=None, artifacts=None):
    results, trees, builds, agreements = {}, {}, {}, {}
    captures, fidelity, dispatches, transitions = {}, {}, {}, {}
    channels = media_channels(spec)
    media_keys = channels & MEDIA_FILES
    planned = "plannedCaseId" in spec
    expected = spec.get("expected", {})
    viewport = None
    initial = used.copy() if source_claims is not None else None
    for side in ("source", "target") if "target" in pair else ("source",):
        if side == "target" and source_claims is not None:
            source_claims.update(used - initial)
        with _collect(side, results):
            row = pair[side]
            gov.require(row["verificationId"] == token and row["side"] == side
                        and row["caseId"] == spec["id"], "stale or mismatched observation")
            row, ctx, run = prepare_observation(root, spec, side, row, used, dispatches=dispatches, artifacts=artifacts)
            if side in spec.get("buildGroups", {}):
                builds[side] = build_groups.verify_binding(spec, row, ctx, run)
            if planned:
                values, before, tree = _planned_observations(root, spec, side, row, used, expected, results)
                if side == "source":
                    # Only unasserted channels inherit their reference from source measurements.
                    expected = {**values, **spec["expected"]}
                    if prior is not None:
                        keys, stamp = prior
                        gov.require(observation_sources.matches_baseline(values, keys, stamp),
                                    "changed source observation during revision: " + spec["id"])
                    results["sourceChannels"]["observedSha256"] = gov.digest(values)
                    if baseline_request is not None:
                        semantic = results["sourceChannels"].setdefault("semantics", {})
                        results["sourceChannels"]["sourceHits"] = source_execution.collect(
                            root, baseline_request, row, semantic)
            else:
                with _collect(side, results, "tree"):
                    before, tree = _slice_trees(root, spec, row, used)
            if media_keys and (planned or "visualChecks" in spec):
                with _collect(side, results, *sorted(media_keys)):
                    viewport = _capture_viewport(spec, row, viewport)
            elif "layoutChecks" in spec:
                viewport = spec.get("viewport", spec.get("interactionCoverage", {}).get("viewport"))
            elif media_keys:
                viewport = validate_viewport(spec, *([row["viewport"]] if "viewport" in row else []))
            if planned or "visualChecks" in spec:
                gov.require("mediaComparison" not in row or (side == "target" and media_keys),
                            "unexpected media comparison")
            binding = baseline_request.get("domKnowledge") if baseline_request else (guidance or {}).get(side)
            dom_knowledge.verify_capture(binding, spec, row, tree, viewport, before=before)
            captures[side] = {}
            for key in sorted(media_keys):
                with _collect(side, results, key):
                    captures[side][key] = _slice_capture(
                        root, row, key, used, app_content.raw_viewport(spec, side, viewport))
            if spec.keys() & {"visualChecks", "layoutChecks", "acceptanceGoals"}:
                fidelity[side] = fidelity_checks.observe(root, spec, side, row, tree, viewport,
                                                          claim=lambda path: claim_media(root, path, used))
            # The behavior snapshot binds the tree and screenshot from that instant.
            # Subsequent screens and video belong to the full path comparison.
            media = {k: v for k, v in captures[side].items() if k == "screenshot"}
            if "tree" in channels:
                trees[side] = tree
                media["tree"] = row["tree"]["sha256"]
            measured = dict(measurements(spec, side, row, ctx, run, used, before=before, tree=tree,
                                         media=media, viewport=viewport, transitions=transitions))
            for key, result in measured.items():
                results[measurement_key(side, key)] = result
            if planned and side == "source" and all(r["status"] == "PASS" for r in measured.values()):
                reference = source_reference.snapshot(spec, row, captures[side], fidelity.get(side, {}),
                                                      viewport=viewport)
                if reference:
                    results["sourceChannels"]["reference"] = reference
            if ctx and not any(r["status"] == "BLOCKED" for r in measured.values()):
                mark = observation_sources.fingerprint(spec, side, row, ctx["buildSha256"])
                if mark:
                    agreements[side] = mark
            if tracker is not None:
                tracker.observe(spec, side, row, tree, measured.get("behavior"), before,
                                actions=measured.get("actions"), viewport=viewport)
    return results, trees, builds, agreements, captures, fidelity


def source_baseline(root, spec, row, token, used, *, prior=None, request=None):
    tracker = Coverage([spec])
    results, _, _, _, _, _ = _collect_sides(root, spec, {"source": row}, token, used, tracker, prior=prior,
                                               baseline_request=request)
    gov.require(results and all(item["status"] == "PASS" for item in results.values()),
                "source baseline conflicts with case: " + spec["plannedCaseId"])
    inventory = tracker.observed.get((spec["id"], "source"), {}).get("dom")
    if inventory:
        results["sourceChannels"]["domInventory"] = inventory
    return results["sourceChannels"]


def _pair(root, spec, pair, token, used, tracker=None, *, guidance=None, source_claims=None, artifacts=None):
    gov.require(set(pair) == {"source", "target"}, "paired observations required")
    results, trees, builds, agreements, captures, fidelity = _collect_sides(root, spec, pair, token, used, tracker, guidance=guidance, source_claims=source_claims, artifacts=artifacts)
    media_keys = media_channels(spec) & MEDIA_FILES
    planned = "plannedCaseId" in spec
    if fidelity:
        results.update(fidelity_checks.compare(spec, fidelity["source"], fidelity["target"]))
    if media_keys and (planned or "visualChecks" in spec and (
            "video" in media_keys or "mediaComparison" in pair["target"])):
        with _collect("target", results, "targetMedia"):
            results["targetMedia"] = _compare_media(
                root, spec, pair, token, captures, used, results.get("visualChecks"))
    if "interactionCoverage" in spec:
        results["interactions"] = interactions(spec, trees["source"], trees["target"])
        if tracker is not None:
            tracker.issues[spec["id"]] = results["interactions"]["issues"]
    return results, builds, agreements


def _series(root, plan, path, raw, token, used, tracker, samples=None, artifacts=None):
    count = plan.get("targetSamples", 1)
    targets = stability.targets(raw, count)
    guidance = dom_knowledge.select(plan.get("planning", plan), path)
    source_claims = set() if count > 1 else None
    reports = []
    first = None
    if count > 1:
        gov.require(requires_build(path, "target"), "unbound repeated build")
    for target in targets:
        pair = dict(source=raw["source"], target=target)
        for side in pair:
            capability_plan.verify(capability_plan.select(plan, path, side), pair[side])
        for side, binding in guidance.items():
            dom_knowledge.verify(binding, pair[side])
        # Re-read only the same source. Never release a previously claimed target file or run.
        claims = used - source_claims if source_claims else used
        try:
            results, builds, agreements = _pair(root, path, pair, token, claims, tracker, guidance=guidance,
                                                source_claims=source_claims, artifacts=artifacts)
        finally:
            if claims is not used:
                used.update(claims)
        if first is None:
            first = builds, agreements
        if samples is not None:
            # Record only the verified prefix, before aggregation mutates the last goal report.
            samples.setdefault(path["id"], []).append(dict(
                checks={k: v["status"] for k, v in results.items()}, proof=gov.digest(results)))
        if state_effects.enabled(path):
            signals = {}
            for side, raw_row in pair.items():
                try:
                    data = resolve_sources(root, path, side, raw_row)[0]
                    signals[side] = state_effects.project(path, side, data, root)
                except _OBSERVATION_ERRORS as exc:
                    if side == "target":
                        raise IncompleteCollection(side, exc, results, ["localEffects"]) from exc
                    raise state_effects.Incomplete(side, path["id"], str(exc)) from exc
            failures = state_effects.compare(path, signals)
            if samples is not None:
                samples[path["id"]][-1]["signals"] = signals
            results["localEffects"] = dict(status="FAIL" if failures else "PASS",
                                           issues=[state_effects.detail(state_effects.obligations(path), k, v)
                                                   for k, v in failures.items()])
        reports.append(acceptance_goals.collect(results))
        if any(r["status"] != "PASS" for r in results.values()):
            break
        gov.require(first == (builds, agreements), "inconsistent repeated observations")
    stability.combine(reports, count)
    if count == 1 and "targetSamples" in plan:
        # Ordinary validation may follow a final replay with a larger sample count.
        for goal in reports[-1].values():
            goal["requiredSamples"] = count
    return results, builds, agreements


def blocked_route(error):
    if isinstance(error, (live_capture.Unsettled, state_effects.Incomplete)):
        return "SOURCE" if error.side == "source" else "TEST"
    if isinstance(error, (observation_sources.Conflict, metric_coverage.CoverageGap)):
        return "REVIEW"
    if isinstance(error, (TimeoutError, FileNotFoundError, runtime_session.Unavailable)):
        return "ENVIRONMENT"
    if str(error).startswith(("incomparable input", "incomparable actions")):
        return "DATA"
    return "TEST"


def evaluate(root, plan, check, token, raw, used, tracker=None, *, samples=None):
    """Both the runner and the controller derive the same result from the raw files."""
    paths = {p["id"]: p for p in matching_paths(plan, check)}
    gov.require(set(raw) == paths.keys(), "missing or extraneous evidence paths")
    report = {}
    artifacts = build_groups.BuildArtifacts(root)
    for pid, path in paths.items():
        try:
            scenario_inputs.validate(path, root)
        except (ValueError, OSError) as exc:
            report[pid] = dict(route="DATA", reason=str(exc))
            continue
        try:
            results, builds, agreements = _series(root, plan, path, raw[pid], token, used, tracker, samples, artifacts)
            route = None
            if any(r["status"] == "BLOCKED" for r in results.values()):
                route = "REVIEW" if results.get("interactions", {}).get("status") == "BLOCKED" else "TEST"
                for key in ("sourceFields", "targetFields", "sourceActions", "targetActions"):
                    if results.get(key, {}).get("status") == "BLOCKED" and route == "TEST":
                        route = field_route(results[key])
            elif any(v["status"] == "FAIL" for k, v in results.items() if k.startswith("source")):
                both = any(v["status"] == "FAIL" for k, v in results.items() if k.startswith("target"))
                route = "REVIEW" if both else "SOURCE"
            elif any(r["status"] == "FAIL" for r in results.values()):
                route = "IMPLEMENTATION"
            report[pid] = dict(route=route, results=results)
            if builds:
                report[pid]["builds"] = builds
            if agreements:
                report[pid]["agreements"] = agreements
        except _OBSERVATION_ERRORS as exc:
            report[pid] = dict(route=blocked_route(exc), reason=str(exc))
            if isinstance(exc, metric_coverage.CoverageGap):
                report[pid]["sourceMetricGaps"] = exc.gaps
            if isinstance(exc, IncompleteCollection):
                report[pid]["side"] = exc.side
                if exc.channels:
                    report[pid]["missingChannels"] = exc.channels
                if exc.failures:
                    report[pid]["results"] = exc.failures
    artifacts.finish()
    observation_sources.reconcile(report)
    build_groups.reconcile(report)
    return report


def measure(root, plan, check, token, name, used, tracker=None, *, samples=None):
    """Bind the exact probe output, including an absent or incomplete collection."""
    file = gov.local(root, name)
    ref = dict(path=name, sha256=gov.sha(file) if file.is_file() else None)
    try:
        gov.require(ref["sha256"], "probe produced no observations")
        report = evaluate(root, plan, check, token, gov.read(file), used, tracker, samples=samples)
    except (ValueError, OSError) as exc:
        report = {p["id"]: dict(route="TEST", reason=str(exc)) for p in matching_paths(plan, check)}
    return ref, report


def exit_code(command_code, report):
    routes = {d["route"] for d in report.values()} - {None}
    if command_code or not routes:
        return command_code
    return 2 if routes - {"IMPLEMENTATION"} else 1


def verify_paths(root, state, plan, document, aids, tracker=None, *, verified_builds=None, goal_reports=None, samples=None):
    """Validate every frozen sample even when one command covers multiple paths."""
    rows = {r["acceptanceId"]: r for r in document["acceptanceResults"]}
    passing = {aid for aid in aids if rows[aid]["status"] == "PASS"}
    require_ready(p for p in plan["paths"] if p["acceptanceId"] in passing)
    owners = {p["id"]: p["acceptanceId"] for p in plan["paths"]
              if p["acceptanceId"] in aids and "input" in p}
    required = set(owners)
    if not required:
        return {}
    plan = routed_plan(root, state, plan)
    used = set(state.get("usedObservations", []))
    findings = {}
    grouped = {}
    baselines = None
    if "sourceBaseline" in plan.get("planning", {}):
        baselines = slice_context.active_baselines(slice_context.frozen_route(root, state))
    for check in document["checks"]:
        paths = list(matching_paths(plan, check))
        if not paths or not check["executed"]:
            continue
        receipt = gov.command_receipt(root, state, check)
        token = gov.text(receipt["verificationId"], "verificationId")
        ref, report = measure(root, plan, check, token, check["logPath"] + ".observations.json", used, tracker, samples=samples)
        gov.require(ref == receipt["observations"], "invalid raw evidence: " + ref["path"])
        gov.require(type(receipt["commandExitCode"]) is int and type(check["exitCode"]) is int
                    and check["exitCode"] == exit_code(receipt["commandExitCode"], report)
                    and gov.digest(report) == receipt["reportSha256"],
                    "unresolved observation: measurements disagree with command receipt")
        measured_failure = any(r["route"] for r in report.values())
        for path in paths:
            pid = path["id"]
            gov.require(pid in required and check["id"] in gov.check_ids(rows[path["acceptanceId"]]),
                        "unscoped or repeated sample: " + pid)
            required.remove(pid)
            item = report[pid]
            if goal_reports is not None and path.get("acceptanceGoals") and item["route"] in (None, "IMPLEMENTATION"):
                goal_reports[pid] = acceptance_goals.collect(item["results"])
            compare_source = not item["route"] or (item["route"] == "IMPLEMENTATION" and repair_context.tracked(path))
            if "plannedCaseId" in path and baselines is not None and compare_source:
                gov.require(pid in baselines and baselines[pid]["observedSha256"]
                            == item["results"]["sourceChannels"]["observedSha256"],
                            "source observation changed since dispatch: " + pid)
                if baselines[pid].get("signals") and samples is not None:
                    gov.require(all(gov.same(state_effects.semantic_reference(s["signals"]["source"]), baselines[pid]["signals"])
                                    for s in samples[pid]), "changed source effect: " + pid)
                if baselines[pid].get("reference"):
                    folder = gov.local(root, baselines[pid]["path"]).parent
                    reference = item["results"]["sourceChannels"].get("reference", {})
                    drift = source_reference.differences(baselines[pid]["reference"], reference, folder, root)
                    gov.require(not drift, "source reference changed since dispatch: " + pid + str(drift))
            if "builds" in item or "agreements" in item:
                grouped[pid] = {k: item[k] for k in ("builds", "agreements", "route") if k in item}
            if (measured_failure and receipt["commandExitCode"] == 0) or item["route"]:
                findings[pid] = item
            if item["route"]:
                gov.require(rows[path["acceptanceId"]]["status"] != "PASS",
                            "unresolved observation: " + pid + " " + item["route"])
    for pid in required:
        aid = owners[pid]
        gov.require(rows[aid]["status"] != "PASS", "missing replay: " + pid)
        route = "ENVIRONMENT" if rows[aid]["status"] == "BLOCKED" else "TEST"
        findings[pid] = dict(route=route, reason="missing replay")
    # Per-command receipts cannot detect a split across different checks.
    observation_sources.reconcile(grouped)
    builds, conflicts = build_groups.reconcile(grouped)
    if conflicts:
        gov.require(not any(owners[pid] in passing for c in conflicts for pid in c["paths"]),
                    f"TEST: mixed builds for {conflicts}")
    for pid, item in grouped.items():
        if "observationConflicts" in item:
            gov.require(owners[pid] not in passing, "REVIEW: conflicting observations: " + pid)
        if "buildConflicts" in item or "observationConflicts" in item:
            findings.setdefault(pid, {}).update(item)
    if verified_builds is not None:
        verified_builds.update(builds)
    state["usedObservations"] = sorted(used)
    return findings
