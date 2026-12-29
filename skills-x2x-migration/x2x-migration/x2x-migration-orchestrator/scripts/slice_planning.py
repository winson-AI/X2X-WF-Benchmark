"""把双端规划投影到现有分片契约、任务、路径与台账。"""
import json
from pathlib import Path
import tempfile
import uuid

import evidence
import state_effects
import governance as gov
from implementation_trace import file_ids, task_writes, test_files
import migration_planning
import iteration
import branch_witnesses
import source_execution
import source_plan
import dom_knowledge
import knowledge_router
import dom_coverage
import capability_plan
import source_reference
import source_sampling
import joint_assessment
import project_probe
import slice_context
from observation_sources import MEDIA_FILES
import target_plan


def prepare(ctx, contract):
    """No deployment, command discovery by execution, or target writes during planning."""
    count = source_reference.sample_count(ctx.cfg)
    project, cases, ctx.route, _ = migration_planning.build(
        ctx.cfg, ctx.base, ctx.pinned, query=ctx.knowledge_tags(contract))
    gov.require(not project["issues"], "resolve planning issues before slices: " +
                json.dumps(project["issues"], ensure_ascii=False))
    for case in cases:
        source_sampling.require_replicas(case, count)
    for name in project["target"]["protected"]:
        ctx.pinned[str(gov.local(ctx.target, name))] = project["target"]["files"][name]
    ctx.project = dict(project, cases={c["id"]: c for c in cases})
    if "sourceBaseline" in ctx.cfg["planning"]:
        command = ctx.cfg["planning"]["sourceBaseline"]
        pins = project_probe.pins(command, ctx.base)
        ctx.project["sourceBaseline"] = dict(command=command, pins=pins)
        for name, stamp in pins.items():
            ctx.pinned[str(gov.local(ctx.base, name))] = stamp
    if contract and "checks" in ctx.cfg["planning"]:
        gov.require(gov.same(contract, contract_from(ctx)), "contract differs from planning.checks")


def _sample(base, source, root, project, probe, spec, used, pinned, prior=None, *, route=None, repeat=False):
    pid = spec["id"]
    token = uuid.uuid4().hex
    folder = Path(tempfile.mkdtemp(prefix="source-baseline-", dir=root))
    request = dict(evidence.request(spec, "source"), input=spec["input"], side="source",
                   plannedCaseId=spec["plannedCaseId"], verificationId=token,
                   outputRoot=str(folder), sourceSha256=gov.digest(project["sources"]))
    request.update(source_execution.request(project, spec, token))
    guidance = dom_knowledge.select(route or project, spec, source_only=True).get("source")
    if route and route.get("documents"):
        request["knowledge"] = knowledge_router.assignment(route["documents"], spec, "verification", "source")
    adapter = capability_plan.select(route or {}, spec, "source")
    if adapter:
        request["executionAdapter"] = adapter
    if guidance:
        request["domKnowledge"] = guidance
    proc = project_probe.execute(dict(probe, id=pid), source, project["sources"], base,
                                request, expected=project["sources"])
    gov.require(proc.returncode == 0, "source baseline failed: " + pid)
    row = gov.strict_json(proc.stdout)
    capability_plan.verify(adapter, row)
    dom_knowledge.verify(guidance, row)
    gov.require(row.get("sourceSha256") == request["sourceSha256"], "wrong source inventory: " + pid)
    claimed = set()
    measured = evidence.source_baseline(folder, spec, row, token, claimed, request=request,
                                        prior=prior[pid]["values"] if prior and pid in prior else None)
    if state_effects.enabled(spec):
        resolved = evidence.resolve_sources(folder, spec, "source", row)[0]
        measured["signals"] = state_effects.semantic_reference(
            state_effects.project(spec, "source", resolved, folder))
    if repeat:
        # Inheritance may replace tolerated differences with the old canonical assets.
        # Compare fresh observations before that happens.
        if "build" in row and not evidence.requires_build(spec, "source"):
            gov.artifact(folder, row["build"])
        measured["witness"] = source_reference.witness(folder, measured.get("reference", {}),
            measured["observedSha256"], measured["sourceHits"], measured["semantics"],
            row.get("build", {}).get("sha256"))
        if "signals" in measured:
            measured["witness"]["signals"] = measured["signals"]
        if "sourceNoise" in spec.get("visualChecks", {}):
            # Inheritance rewrites image references. Preserve only the fresh sampling inputs.
            fresh = measured["reference"]
            measured["_fresh"] = dict(fresh, images=fresh["images"].copy())
    if prior and pid in prior:
        original = prior[pid]["receipt"]
        if "signals" in original:
            gov.require(gov.same(original["signals"], measured.get("signals")), "changed source effect")
        previous_root = gov.local(prior[pid]["root"], original["path"]).parent
        drift = source_reference.inherit(original.get("reference", {}), measured.get("reference", {}),
                                          previous_root, folder)
        gov.require(not drift, "source reference changed during revision: " + pid + str(drift))
        source_execution.retain(original.get("semantics", {}), measured["semantics"], pid)
        gov.require(set(original.get("sourceHits", [])) <= set(measured["sourceHits"]), "lost source execution hits: " + pid)
    record = folder / "observation.json"
    with record.open("xb") as stream:
        stream.write(proc.stdout)
    for file in folder.rglob("*"):
        gov.require(not file.is_symlink(), "unsafe source observation")
        if file.is_file():
            pinned[str(file)] = gov.sha(file)
            # Local media filenames may repeat across independent probe folders.
            claimed.discard(evidence.media_path_id(folder, file))
    gov.require(used.isdisjoint(claimed), "reused source baseline execution or evidence")
    used.update(claimed)
    return record, measured


def _series(cfg, base, source, root, project, probe, spec, used, pinned, prior=None, *, route=None):
    count = source_reference.sample_count(cfg)
    samples, replicas = [], []
    source_sampling.require_replicas(spec, count)
    for index in range(count):
        record, measured = _sample(base, source, root, project, probe, spec, used, pinned, prior, route=route, repeat=count > 1)
        if count == 1:
            return record, measured
        witness = measured.pop("witness")
        source_reference.pin_evaluation_timing(witness, cfg.get("policy", {}), spec)
        if not index:
            original = record, measured
        drift = source_reference.instability(samples[0]["witness"], witness) if samples else []
        sample = dict(path=record.relative_to(root).as_posix(), sha256=pinned[str(record)], witness=witness)
        drift = source_sampling.compare(replicas, record.parent, measured.pop("_fresh", {}),
                                        drift, sample)
        if drift:
            detail = source_reference.drift_details(samples[0]["witness"], witness, drift)
            raise ValueError("unstable source sample: " + spec["id"] + str(drift) + (str(detail) if detail else ""))
        samples.append(sample)
    source_reference.seal_timings(original[1].get("reference", {}), (s["witness"] for s in samples))
    original[1]["samples"] = samples
    return original


def explore_source(base, out, cfg, project, cases, *, route=None):
    command = cfg["planning"]["sourceBaseline"]
    probe = dict(command=command, pins=project_probe.pins(command, base))
    results, used = {}, set()
    for case in cases:
        spec = dict(_path(case, project), id=case["id"])
        record, measured = _series(cfg, base, base / cfg["source"]["root"], out, project, probe, spec, used, {}, route=route)
        row, _ = evidence.resolve_sources(record.parent, spec, "source", gov.read(record))
        results[case["id"]] = row["observations"]
        if measured.get("domInventory"):
            project.setdefault("domInventory", {})[case["id"]] = measured["domInventory"]
    return results


def _measure_source(ctx, project, paths, used, *, prior=None):
    """Collect only new paths. The source adapter never sees an expected result."""
    probe = project.get("sourceBaseline")
    gov.require(probe, "configure planning.sourceBaseline before dispatch")
    receipts = {}
    for spec in paths:
        pid = spec["id"]
        record, measured = _series(ctx.cfg, ctx.base, ctx.source, ctx.root, project, probe, spec, used, ctx.pinned, prior, route=ctx.route)
        receipts[pid] = dict(path=record.relative_to(ctx.root).as_posix(), sha256=ctx.pinned[str(record)],
                             observedSha256=measured["observedSha256"], sourceHits=measured["sourceHits"],
                             reference=measured.get("reference", {}), semantics=measured["semantics"],
                             caseSha256=project["trace"][spec["plannedCaseId"]]["caseSha256"])
        if "samples" in measured:
            receipts[pid]["samples"] = measured["samples"]
        if measured.get("domInventory"):
            receipts[pid]["domInventory"] = measured["domInventory"]
            receipts[pid]["domObligations"] = list(dom_coverage.obligations(spec, measured["domInventory"]))
    return receipts


def measure_source(ctx, plan, *, parent=None):
    """Freeze independent source-only runs before issuing any implementation packet."""
    used = set(parent["usedObservations"]) if parent else set()
    paths = [p for p in plan["paths"] if "plannedCaseId" in p]
    receipts = _measure_source(ctx, plan["planning"], paths, used, prior=parent["baselines"] if parent else None)
    gov.require(receipts, "missing source baselines")
    ctx.route["sourceBaselines"] = receipts
    return sorted(used)


def supplement_source(ctx, state, plan, *, refresh=()):
    """Extend a frozen route through the revision journal, never in place."""
    if "sourceBaseline" not in plan["planning"]:
        return
    prior = ctx.route["sourceBaselines"]
    paths = {p["id"]: p for p in plan["paths"] if "plannedCaseId" in p}
    for pid, record in prior.items():
        gov.require(pid in paths and record["caseSha256"] ==
                    plan["planning"]["trace"][paths[pid]["plannedCaseId"]]["caseSha256"],
                    "retain frozen planned path: " + pid)
    frozen = {p["id"]: p for p in gov.plan_for(ctx.root, state)["paths"]}
    for pid in prior:
        gov.require(iteration.retains(frozen[pid], paths[pid]), "retain frozen path checks: " + pid)
    pending = [p for pid, p in paths.items()
               if pid in refresh or pid not in prior or not gov.same(frozen[pid], p)]
    if not pending:
        return
    used = set(state["usedObservations"])
    constraints = slice_context.baseline_constraints(ctx.root, ctx.route, frozen)
    added = _measure_source(ctx, plan["planning"], pending, used, prior=constraints)
    ctx.verify(state)
    extensions = list(ctx.route.get("sourceExtensions", []))
    for pid in sorted(prior.keys() & added.keys()):
        extensions.append(dict(pathId=pid, pathSha256=gov.digest(paths[pid]), receipt=added.pop(pid)))
    supplement = dict(sourceBaselines={**prior, **added}, sourceExtensions=extensions,
                      pinnedFiles={**ctx.route["pinnedFiles"], **ctx.pinned})
    with tempfile.NamedTemporaryFile(dir=ctx.root) as stream:
        stream.write(json.dumps(supplement, ensure_ascii=False).encode())
        stream.flush()
        state["sourceSupplementSha256"] = gov.snapshot(ctx.root, Path(stream.name))
    state["usedObservations"] = sorted(used)
    ctx.verify(state)


def contract_from(ctx):
    """Generate the generic command matrix only from explicitly supplied project checks."""
    gov.require(ctx.adapter == "generic", "provide the adapter-specific contract")
    project = ctx.project
    checks = ctx.cfg["planning"].get("checks", {})
    gov.require(isinstance(checks, dict) and checks.keys() == project["cases"].keys(),
                "supply planning.checks per case or provide migration_contract.json")
    files = {path: dict(id="src-" + gov.digest(path)[:20], path=path, sha256=stamp)
             for path, stamp in project["sources"].items()}
    slices, items = [], []
    for group in project["slices"]:
        commands = {}
        for cid in group["caseIds"]:
            case = project["cases"][cid]
            gov.require(isinstance(checks[cid], list) and checks[cid], "missing checks for " + cid)
            validation = []
            for check in checks[cid]:
                gov.require(check.keys() == {"id", "kind", "requiredTargets", "command"},
                            "invalid planning check")
                commands[gov.text(check["command"], "check command")] = None
                validation.append(dict(check, oracle=dict(type="scenario", expected=case["expected"])))
            items.append(dict(id=cid, kind="ui" if case.get("ui") else "logic", validation=validation,
                              sourceEvidenceIds=[files[name]["id"] for name in group["files"]]))
        slices.append(dict(id=group["id"], dependsOn=group["dependsOn"], acceptanceIds=group["caseIds"],
                           gates=[dict(command=cmd) for cmd in commands]))
    return dict(artifactKind="migration_contract", sourceEvidence=list(files.values()),
                slices=slices, acceptanceItems=items)


def _bindings(project, model):
    owners = model["ownerByAcceptance"]
    gov.require(owners.keys() == project["cases"].keys(), "case and acceptance IDs must agree")
    for cid, case in project["cases"].items():
        checks = model["acceptanceById"][cid]["validation"]
        expected = case["expected"]
        gov.require(any(v["oracle"]["type"] != "exit_code" and
                        (gov.same(v["oracle"]["expected"], expected) or
                         (set(expected) == {"logic"} and gov.same(v["oracle"]["expected"], expected["logic"])))
                        for v in checks), "contract oracle differs from planned case: " + cid)
        if MEDIA_FILES.intersection(case["channels"]):
            gov.require("visual" in case.get("facets", {}) and any(v["kind"] == "ui-runtime" for v in checks),
                        "supply a visual facet and ui-runtime check: " + cid)
    assigned = {}
    for group in project["slices"]:
        destinations = {owners[cid] for cid in group["caseIds"]}
        gov.require(len(destinations) == 1, "split a dependent planning group")
        sid = assigned[group["id"]] = destinations.pop()
        dependencies = {assigned[parent] for parent in group["dependsOn"]} - {sid}
        gov.require(dependencies.issubset(model["sliceById"][sid]["dependsOn"]),
                    "missing planned slice dependency")


def _task(case, project):
    cid = case["id"]
    fields = dict(requirement=case["requirement"], scenario=case["feature"],
                  requirementId=project["trace"][cid]["requirementId"])
    if "factRefs" in case:
        fields.update(factRefs=case["factRefs"], actions=case["actions"])
    return fields


def _path(case, project):
    # The case inputBinding is verified against its original ID and pinned with the
    # profile. Each path replays that exact input under its own verification ID.
    fields = {key: case[key] for key in (
        "actions", "input", "expected", "channels", "factRefs", "ui", "assertionBasis", "when", "stateId",
        "buildGroups", "interactionCoverage", "runtimeSession", "executionChecks", "liveExecution", "motionBindings", "dynamicContent", "localEffects", "applicationProbe", "responseTiming", "visualChecks", "layoutChecks", "acceptanceGoals",
        "fieldChecks", "behaviorEvidence", "actionChecks", "observationSources", "observationAgreement",
        "facets") if key in case}
    fields["plannedCaseId"] = case["id"]
    if case["id"] in project.get("routeAnchors", {}):
        fields["anchor"] = project["routeAnchors"][case["id"]]
    if MEDIA_FILES.intersection(case["channels"]) or "layoutChecks" in case:
        viewport = project.get("viewport", case.get("viewport"))
        if viewport is not None:
            fields["viewport"] = viewport
    if "observationSources" in case:
        fields["observationSources"] = {
            side: {name: ["tree" if s == "channel:tree" else s for s in slots]
                   for name, slots in probes.items()}
            for side, probes in case["observationSources"].items()}
    fields["assertion"] = json.dumps(case["expected"], sort_keys=True, ensure_ascii=False)
    if "implementationTrace" in case:
        fields["implementationTrace"] = [dict(link, taskId="TASK-" + case["id"])
                                         for link in case["implementationTrace"]]
    return fields


def check_contract(project, contract):
    sources = {row["id"]: row for row in contract["sourceEvidence"]}
    for item in contract["acceptanceItems"]:
        cid = item["id"]
        gov.require(cid in project["cases"], "case and acceptance IDs must agree")
        name = project["cases"][cid]["anchor"]["file"]
        gov.require(any(sources[ref]["path"] == name and sources[ref]["sha256"] == project["sources"][name]
                        for ref in item["sourceEvidenceIds"]), "missing planned source evidence: " + cid)


def _dependencies(plan, project, *, draft=False):
    # A custom contract may put several planning groups in one execution slice.
    # Project their DAG onto local tasks as well as retaining explicit case edges.
    upstream = source_plan.dependencies(project)
    owners = {}
    for task in plan["tasks"]:
        owners.setdefault((task["sliceId"], task["acceptanceId"]), set()).add(task["id"])
    for task in plan["tasks"]:
        dependencies = upstream[task["acceptanceId"]]
        required = {tid for dep in dependencies
                    for tid in owners.get((task["sliceId"], dep), ())}
        missing = required.difference(task["dependsOn"])
        if draft:
            task["dependsOn"].extend(sorted(missing))
        else:
            gov.require(not missing, "missing planned task dependency: " + task["id"])


def populate(plan, project, model, contract):
    check_contract(project, contract)
    _bindings(project, model)
    plan["planning"] = project
    _dependencies(plan, project, draft=True)
    for task in plan["tasks"]:
        case = project["cases"][task["acceptanceId"]]
        task.update(_task(case, project))
    for path in plan["paths"]:
        case = project["cases"][path["acceptanceId"]]
        path.update(_path(case, project))
        path["steps"] = [json.dumps(a, sort_keys=True, ensure_ascii=False) for a in case["actions"]] or [case["feature"]]
        evidence.validate(path)


def protected_files(plan):
    """An adaptation outside every task's write set is a read-only dependency."""
    snapshot = plan["planning"]["target"]
    writes = task_writes(plan["tasks"])
    return set(snapshot["protected"]) | {row["file"] for row in snapshot["decisions"].values()
                                        if row["strategy"] == "ADAPT" and row["file"] not in writes}


def verify_inputs(plan, target):
    snapshot = plan["planning"]["target"]
    # Freeze the inventoried files outside the approved write set as well as explicit reuse.
    readonly = set(snapshot["files"]) - task_writes(plan["tasks"])
    target_plan.verify_protected(dict(snapshot, protected=sorted(protected_files(plan) | readonly)), target)


def validate(plan, project, model, target):
    """An approved revision may add paths but cannot erase a planned case or its evidence."""
    gov.require(gov.same(plan.get("planning"), project), "planning baseline changed")
    _bindings(project, model)
    _dependencies(plan, project)
    protected = protected_files(plan)
    if protected:
        writes = task_writes(plan["tasks"])
        gov.require(protected.isdisjoint(writes) and
                    file_ids(target, protected).isdisjoint(file_ids(target, writes)),
                    "protected file in task writes")
    tasks, paths = {}, {}
    for task in plan["tasks"]:
        tasks.setdefault(task["acceptanceId"], []).append(task)
    for path in plan["paths"]:
        if "plannedCaseId" in path:
            gov.require(path["plannedCaseId"] == path["acceptanceId"], "wrong planned path owner")
            case = project["cases"][path["plannedCaseId"]]
            gov.require(iteration.retains(_path(case, project), path, partial=True),
                        "missing planned test path: " + case["id"])
        paths.setdefault(gov.key(path), []).append(path)
    for cid, case in project["cases"].items():
        expected = _task(case, project)
        gov.require(any(_matches(t, expected) for t in tasks[cid]),
                    "task no longer covers planned requirement: " + cid)
        required = _path(case, project)
        checks = model["acceptanceById"][cid]["validation"]
        for check in checks:
            for endpoint in check["requiredTargets"]:
                key = (cid, check["id"], check["kind"], endpoint)
                gov.require(any(iteration.retains(required, p, partial=True) for p in paths.get(key, [])),
                            "missing planned test path: " + cid)


def _matches(row, required):
    return all(key in row and gov.same(row[key], value) for key, value in required.items())


def verify_targets(plan, target, entries, aids, root):
    """Read both ledger shapes without accepting a test asset as a production mapping."""
    verify_inputs(plan, target)
    snapshot = plan["planning"]["target"]
    tests = test_files(root, target, plan)
    aliases = file_ids(target, tests)
    writes = {}
    for task in plan["tasks"]:
        writes.setdefault(task["acceptanceId"], set()).update(task["writeFiles"])
    for cid in aids:
        decision = snapshot["decisions"][cid]
        matched = False
        for ref in entries[cid]["targets"]:
            name, item = gov.production_target(ref)
            if decision["strategy"] in ("REUSE", "ADAPT"):
                eligible = target_plan.matches_implementation(decision, dict(item, file=name), target)
            else:
                eligible = name in writes[cid]
            if not eligible or name in tests or gov.is_control_path(name):
                continue
            if gov.local(target, name).is_file() and file_ids(target, [name]) - aliases:
                matched = True
                break
        gov.require(matched, "target decision not implemented: " + cid)


def work(plan, aids, owner, documents_by_stage=()):
    project = plan["planning"]
    target = project["target"]
    requirements = {r["id"]: r for r in project["requirements"]}
    rows = {}
    for cid in aids:
        trace = project["trace"][cid]
        requirement = requirements[trace["requirementId"]]
        documents = requirement.get("documentRefs", [])
        knowledge = requirement.get("knowledge", {})
        rows[cid] = dict(trace, sliceId=owner, planningGroupId=trace["sliceId"],
                         factChecks=project.get("factChecks", {}).get(cid, {}),
                         componentBindings=project.get("componentBindings", {}).get(cid, []),
                         dataLinks=project.get("dataLinks", {}).get(cid, []),
                         causalGroups=project.get("causalGroups", {}).get(cid, []),
                         effectChecks=project.get("effectChecks", {}).get(cid, []),
                         branchChecks=branch_witnesses.checks(project, cid),
                         entryCandidates=[item for item in project.get("entryCandidates", [])
                                          if cid in item["relatedCaseIds"]],
                         target=target["decisions"][cid], knowledge=knowledge, documentRefs=documents,
                         documents={key: project["documents"][key] for key in documents},
                         knowledgeFiles={key: project["knowledge"][key] for key in knowledge
                                         if key in project["knowledge"]})
    summary = dict(cases=rows, protectedFiles=sorted(protected_files(plan)))
    if project.get("domKnowledge"):
        summary["domKnowledge"] = project["domKnowledge"]
    paths = [p for p in plan["paths"] if p["acceptanceId"] in rows]
    for path in paths:
        assigned = {stage: docs for stage in knowledge_router.STAGES
                    if (docs := knowledge_router.assignment(documents_by_stage, path, stage))}
        if assigned:
            rows[path["acceptanceId"]].setdefault("knowledgeByPath", {})[path["id"]] = assigned
    schedule = joint_assessment.checkpoint_plan(paths, project.get("captureCapabilities", {}), single=False)
    if schedule:
        summary["checkpointPlan"] = schedule
    if "bootstrap" in target:
        summary["bootstrap"] = target["bootstrap"]
    return summary
