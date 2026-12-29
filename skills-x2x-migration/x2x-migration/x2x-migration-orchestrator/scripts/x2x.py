#!/usr/bin/env python3
"""X2X 双端迁移运行器，根据配置在独立工作副本中调用已审核的 JSON 插件。"""
from __future__ import annotations

import argparse
from copy import deepcopy
import hashlib
import json
from pathlib import Path
import re
import shutil
import subprocess
import sys
import uuid

import audit_findings
import browser_bridge
import build_groups
import case_quality
import delivery_review
import evidence
import evaluation
import workflow_evaluation as workflow
import evaluation_feedback
import fidelity_checks
import preview_control
import candidate_repair
import candidate_set
import application_probe
import acceptance_goals
import metric_policy
import metric_coverage
import stability
import metric_closure
import metric_repairs
import live_capture
import state_effects
import dom_knowledge
import capability_plan
import app_content
from migration_geometry import matches_viewport, viewport_size
import dom_coverage
import governance as gov
from governance import manifest
import image_evidence
import implementation_trace
import iteration
import failure_recovery
import repair_context
import scope_audit
import joint_assessment
import entry_inventory
import source_execution
import source_reference
import source_sampling
import knowledge_router as router
import migration_planning as planning
import observation_sources
import runtime_session
import risk_scenarios
import scenario_retrospect
import skill_paths
import target_plan
import target_regression
from runtime_coverage import Coverage, review_candidates, write_report


class BrowserUnavailable(Exception):
    """Only a typed failure before navigation can switch verification providers."""


class IncompleteObservation(ValueError):
    def __init__(self, case_id, side, channel, measured, *, reason=None, route="TEST"):
        result = measured[channel]
        if channel in ("channels", "effects"):
            super().__init__(reason or "missing observation: " + case_id)
        elif channel == "behavior":
            super().__init__(f"{side} behavior evidence missing or stale: {case_id}")
        else:
            super().__init__(f"{side} {channel.removesuffix('s')} evidence incomplete: {case_id}")
            route = evidence.field_route(result)
        self.details = dict(caseId=case_id, side=side, route=route, issues=result["issues"],
                            results=_failed_checks(side, measured))


def _failed_checks(side, measured):
    return {evidence.measurement_key(side, k): v for k, v in measured.items() if v["status"] != "PASS"}


def _interrupted_channels(case, values, expected, missing=()):
    """Retain verified value differences without certifying an incomplete collection."""
    # Media needs its own comparator. A blocked interaction check cannot validate a raw tree.
    keys = observation_sources.value_channels(case, single=True)
    reference = {k: expected[k] for k in keys if k in expected
                 and not (k == "tree" and "interactionCoverage" in case)}
    available = {k: values[k] for k in reference if k not in missing}
    result = evidence.check_values(available, reference, partial=True)
    if missing:
        issues = [dict(channel=k, kind="missing-observation", status="BLOCKED") for k in missing]
        issues.extend(dict(issue, status="FAIL") for issue in result["issues"])
        return dict(status="BLOCKED", issues=issues)
    return result


_RUN_ERRORS = (KeyError, ValueError, TypeError, AttributeError, OSError, subprocess.TimeoutExpired)


def _error_route(exc):
    return "ENVIRONMENT" if isinstance(exc, subprocess.TimeoutExpired) else evidence.blocked_route(exc)


def _interrupted_comparison(cases, independent, route):
    """Keep verified failures and block every channel awaiting a trusted media decision."""
    reports = {}
    for case in cases:
        media = observation_sources.MEDIA_FILES.intersection(case["channels"])
        reports[case["id"]] = {key: dict(status="BLOCKED") for key in sorted(media) or ["verification"]}
    return _partial_findings(reports, independent, route)


def _partial_findings(reports, independent, route):
    """Keep independent differences when a comparison or consumer probe lacks evidence."""
    blocked = set(reports)
    for gap in independent:
        # The gap may contain raw business values. Only project the failed check.
        row = reports.setdefault(gap["id"], {}).setdefault("targetChannels", dict(status="FAIL", issues=[]))
        kind = "value-mismatch" if "expected" in gap else "check-failed"
        row["issues"].append(dict(channel=gap["channel"], kind=kind))
    return [dict(caseId=cid, route=route if cid in blocked else "IMPLEMENTATION", results=results)
            for cid, results in reports.items()]


def need(test, message):
    if not test:
        raise ValueError(message)


def encoded(obj):
    return json.dumps(obj, sort_keys=True, ensure_ascii=False, allow_nan=False).encode()


def sha(data):
    return hashlib.sha256(data).hexdigest()


def media_digest(path, key, *, host, viewport, capture=None):
    """Validate all images, including callers that do not request a capture binding."""
    if key == "video":
        evidence.validate_video(path)
        return gov.sha(path)
    data = path.read_bytes()
    need(host or data.startswith(image_evidence.PNG), "invalid media: " + key)
    image_evidence.image_format(data, viewport)
    return sha(data)


def save(path, obj):
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(encoded(obj) + b"\n")


def confined(root, name):
    p = Path(name)
    need(name and not p.is_absolute() and ".." not in p.parts and p.parts, "invalid file path")
    dst = root / p
    need(dst.resolve() == dst, "symlink or noncanonical path: " + name)
    return dst


def read_cases(cfg, base, pinned=None):
    sources = [item for item in cfg.get("inputs", []) if item["kind"] == "cases"]
    need(len(sources) == 1 or (not sources and cfg.get("scenarios")),
         "supply a normalized case inventory or profile scenarios compiled from evidence")
    if sources:
        item = sources[0]
        file = (base / item["path"]).resolve()
        data = file.read_bytes()
        checksum = sha(data)
        need(item.get("sha256", checksum) == checksum
             and (pinned is None or pinned[str(file)] == checksum), "pinned input changed")
        cases = gov.strict_json(data)
    else:
        cases = cfg["scenarios"]
    need(isinstance(cases, list) and cases, "empty cases")
    return metric_policy.apply(cfg, [planning.source_case(row) for row in cases], base, pinned)


def read_profile(config, *, exploring=False):
    base = config.parent
    raw = config.read_bytes()
    cfg = gov.strict_json(raw)
    need("_planning" not in cfg and "_iteration" not in cfg, "reserved profile field")
    source_reference.sample_count(cfg)
    need(cfg["scope"] and cfg["design"], "scope and design required")
    pinned = {str(config): sha(raw)}
    bootstrap = False
    sides = ("source",) if exploring else ("source", "target")
    if "planning" in cfg:
        project, cases, route, coverage = planning.build(cfg, base, pinned)
        cfg.update(_planning=project, _route=route, _coverage=coverage)
        cfg.setdefault("inputs", [])
        if exploring:
            project["issues"] = discovery_blockers(project)
        if project["issues"]:
            return cfg, cases, pinned
        cfg["target"].setdefault("files", list(project["target"]["files"]))
        cfg["source"].setdefault("files", list(project["sources"]))
        bootstrap = project["target"]["mode"] == "empty"
    for side in sides:
        end = cfg[side]
        root = (base / end["root"]).resolve()
        need(root.is_dir() and end["framework"] and end["platform"], "missing end profile")
        need(isinstance(end["files"], list) and (end["files"] or side == "target" and bootstrap),
             "explicit file inventory required")
        for name in end["files"]:
            f = confined(root, name)
            stamp = gov.sha(f)
            if side == "target" and "_planning" in cfg:
                need(stamp == project["target"]["files"][name], "target changed during planning")
            need(pinned.setdefault(str(f), stamp) == stamp, "project changed during planning")
    for item in cfg["inputs"] + cfg.get("knowledge", []):
        f = (base / item["path"]).resolve()
        stamp = gov.sha(f)
        need(pinned.setdefault(str(f), stamp) == stamp, "planning material changed")
        if "sha256" in item:
            need(item["sha256"] == pinned[str(f)], "pinned input changed")
    if "planning" not in cfg:
        cases = read_cases(cfg, base, pinned)
        cfg["_route"] = router.resolve(cfg, cases, base, pinned, strict=True)
        cfg["_coverage"] = evidence.source_report(cfg, base, cases, pinned)
    known = {"source.analyze","target.analyze","generate","audit","compare","diagnose","propose","browser.fallback"}
    known.update(f"{side}.{step}" for side in ("source","target")
                 for step in ("build","run","observe","prepare","session"))
    need(set(cfg["plugins"]) <= known, "unknown plugin role")
    stability.policy(cfg)
    policy = cfg.get("policy", {})
    if "strategySearch" in policy:
        names = policy["strategySearch"]
        need("propose" in cfg["plugins"] and isinstance(names,list) and 1 <= len(names) <= 16
             and all(isinstance(n,str) and n and n.strip()==n for n in names)
             and len(set(names)) == len(names), "invalid strategy search")
    if "searchBudget" in policy:
        need("propose" in cfg["plugins"], "search budget requires proposal provider")
        candidate_set.Budget(policy)
    if "propose" in cfg["plugins"]:
        candidate_set.validate(policy, {c["id"] for c in cases})
        allowed = policy.get("proposalFiles")
        need(not policy.get("metricRepairs") and isinstance(allowed, list) and allowed
             and all(isinstance(n, str) and Path(n).parts and not gov.is_control_path(n) and n
                     and not Path(n).is_absolute() and ".." not in Path(n).parts for n in allowed)
             and cfg["plugins"]["propose"] != cfg["plugins"].get("audit"), "invalid proposal scope or auditor")
    browser = policy.get("browserVerification", {})
    mode = browser.get("mode", "cli")
    need(mode in ("cli", "auto", "computer-use"), "unknown browser verification mode")
    if mode != "cli":
        need(all(c.get("ui") for c in cases), "browser verification needs UI cases")
        need(1 <= browser.get("timeoutSeconds", 180) <= 1800, "invalid browser timeout")
        if "browser.fallback" not in cfg["plugins"]:
            if "adapter" in browser:
                adapter = confined(base, browser["adapter"])
                pinned[str(adapter)] = sha(adapter.read_bytes())
            helper = Path(__file__).resolve().with_name("computer_use.js")
            pinned[str(helper)] = sha(helper.read_bytes())
            for side in sides:
                browser_bridge.preview_files((base / cfg[side]["root"]).resolve(), cfg[side]["preview"])
    preview_control.validate(policy, cases, mode)
    required_channels = policy.get("requiredChannels", [])
    need(isinstance(required_channels, list), "requiredChannels must be a list")
    cfg["_preflight"] = evidence.preflight(cases, cfg, base, pinned, single=True, source_only=exploring)
    cfg["_executionChecks"] = [] if exploring else capability_plan.contracts(cfg, base, cfg["_route"])
    if exploring:
        checks = cfg["_preflight"]
        checks["issues"] = [i for i in checks["issues"] if i["reason"] != "missing-assertion"
                            and i.get("side") != "target"]
    for c in cases:
        cid = c["id"]
        need(re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9_.-]*", cid), "invalid case ID")
        need(c["feature"] and c["requirement"] and c["anchor"]["file"] in cfg["source"]["files"]
             and c["anchor"]["symbol"], "case needs requirement and source anchor")
        need(isinstance(c["actions"], list) and "input" in c and isinstance(c["expected"], dict)
             and (exploring or c["expected"]), "case lacks executable oracle")
        need(isinstance(c["channels"],list) and len(c["channels"]) == len(set(c["channels"])),
             "invalid channels")
        channels = set(c["channels"])
        need(all(isinstance(k, str) and k for k in channels), "invalid channel name")
        need(set(required_channels) <= channels, "missing policy channels: " + cid)
        need(exploring or "logic" in c["expected"], "explicit logic assertion required: " + cid)
        missing = evidence.required_channels(c, policy) - channels
        need(not missing, f"missing observation channels for {cid}: {sorted(missing)}")
        if "video" in channels and not exploring:
            need("compare" in cfg["plugins"], "video requires a semantic comparator")
        if c.get("ui") or "visualChecks" in c:
            viewport_size(policy.get("viewport"))
        for side in sides:
            need(channels <= set(cfg[side]["capabilities"]), side + " lacks required channels")
    need(type(cfg["maxAttempts"]) is int and 1 <= cfg["maxAttempts"] <= 20
         and 0 < cfg["timeoutSeconds"] <= 3600, "invalid budget")
    need(cfg.get("onConflict", "block") in ("ask", "block"), "invalid conflict policy")
    required = {"source.analyze", "target.analyze", "generate", "audit"}
    for side in sides:
        required.add(side + ".build")
        if any("runtimeSession" in c for c in cases):
            required.add(side + ".session")
        if mode != "computer-use":
            required.update(side + "." + s for s in ("run", "observe"))
    roles = required | set(cfg["plugins"])
    if exploring:
        roles = {r for r in roles if r.startswith("source.") or r == "browser.fallback"}
    for role in roles:
        cmd = cfg["plugins"].get(role)
        need(isinstance(cmd, list) and cmd and all(isinstance(arg, str) and arg for arg in cmd),
             "missing plugin: " + role)
        for arg in cmd:
            if arg.startswith("{base}/"):
                f = confined(base, arg[7:])
                pinned[str(f)] = sha(f.read_bytes())
        binary = sys.executable if cmd[0] == "{python}" else cmd[0].replace("{base}", str(base))
        if mode == "cli" or role not in ("source.run","source.observe","target.run","target.observe"):
            need(shutil.which(binary), "tool unavailable: " + binary)
    need(exploring or cfg["plugins"]["audit"] != cfg["plugins"]["generate"], "independent audit hook required")
    for spec in cases:
        application_probe.preflight(spec, cfg, base, source_only=exploring)
    implementation_trace.declarations(cases, cfg["_coverage"])
    if cfg["_coverage"] is not None:
        need(cfg["_coverage"]["sources"].keys() <= set(cfg["source"]["files"]),
             "include scanned files in source.files")
    return cfg, cases, pinned


def openspec(root, cfg, cases, baseline):
    spec = root / "openspec" / "changes" / "migration"
    capability = spec / "specs" / "migration"
    capability.mkdir(parents=True)
    draft = baseline is None
    label = "（待复核草稿）" if draft else ""
    (spec / "proposal.md").write_text("# 迁移提案" + label + "\n\n" + cfg["scope"] + "\n")
    design = ["# 设计说明", ", ".join(router.values(cfg["source"]["framework"])) + " → " +
              ", ".join(router.values(cfg["target"]["framework"])), cfg["design"]]
    project = cfg.get("_planning")
    inventory = cfg.get("_domInventory", (project or {}).get("domInventory", {}))
    if project:
        design.extend(planning.design(project))
    (spec / "design.md").write_text("\n\n".join(design) + "\n")
    lines = ["## ADDED Requirements", ""]
    tasks = ["# 迁移任务" + label, ""]
    for c in cases:
        if project:
            binding = project["trace"][c["id"]]
            lines += ["需求 " + binding["requirementId"] + " · 分片 " + binding.get("sliceId", "待划分"), ""]
        # A missing sample in a draft is distinct from an intentional JSON null.
        feature = c.get("feature", "待补场景")
        symbol = (c.get("anchor") or {}).get("symbol") or "待补源码符号"
        lines += ["### Requirement: " + c["id"] + " " + c.get("requirement", "待补需求"), "",
                  "#### Scenario: " + feature, "",
                  "- **GIVEN** " + (encoded(c["input"]).decode() if "input" in c else "待补输入"),
                  "- **WHEN** " + encoded(c["actions"]).decode(),
                  "- **THEN** " + (encoded(c["expected"]).decode() if c["expected"] else "待补独立预期"), ""]
        if project:
            for binding in project.get("componentBindings", {}).get(c["id"], []):
                lines.append("- 核验组件 " + binding["id"] + " · " + binding["kind"])
                tasks.append("- [ ] " + c["id"] + " 还原组件 " + binding["id"])
        entries = inventory.get(c["id"], [])
        for item in dom_coverage.obligations(c, entries):
            lines.append(f"- 结构复验 {item['id']} · {item['frame']} · {item['reason']}")
            tasks.append(f"- [ ] {c['id']} {item['remediation']} · {item['id']} · UI / DOM / Path")
        for entry in entries:
            if not entry.get("component") and "treePath" in entry and not entry.get("reason"):
                tasks.append(f"- [ ] {c['id']} 核实源端节点 {entry['frame']} · {entry['treePath']}")
        tasks.append("- [ ] " + c["id"] + " " + feature + " — " + symbol)
    (capability / "spec.md").write_text("\n".join(lines))
    (spec / "tasks.md").write_text("\n".join(tasks) + "\n")
    (spec / "checklist.md").write_text("# 复核清单\n\n" + "\n".join(
        "- [ ] " + c["id"] + " " + ", ".join(c["channels"]) for c in cases) + "\n")
    save(root / "test-design.json", dict(cases=cases, source=baseline) if baseline is not None
         else dict(cases=cases, status="DRAFT"))
    return spec


def execute(config, out=None, *, workspace=None, from_assessment=None, approve_scope=None, recovery_strategy=None):
    need((out is None) != (workspace is None), "choose exactly one output mode")
    cfg, cases, pinned = read_profile(config)
    pair = cfg["_route"]["artifactPair"]
    if workspace is not None:
        root = confined(workspace.resolve(), pair["directory"])
        out = root / uuid.uuid4().hex
    out = out.resolve()
    cfg["_route"]["runRoot"] = str(out)
    need(approve_scope is None or from_assessment, "scope approval requires an assessment")
    need(recovery_strategy is None or from_assessment, "recovery requires an assessment")
    if from_assessment:
        cfg["_iteration"] = iteration.bind_run(from_assessment, cfg, cases, config.parent, out,
                                                approval=approve_scope, strategy=recovery_strategy)
    result = run_with_fallback(config, out, cfg, cases, pinned)
    if "scenarioRetrospect" not in result:
        result["scenarioRetrospect"] = scenario_retrospect.run_summary(cases, [], result)
        save(out / "result.json", result)
    if workspace is not None:
        result.update(runRoot=str(out), artifactPair=pair)
        save(out / "result.json", result)
    return result


def run_with_fallback(config, out, cfg, cases, pinned, *, exploring=False):
    mode = cfg.get("policy", {}).get("browserVerification", {}).get("mode", "cli")
    budget = candidate_set.Budget(cfg.get("policy", {}), cfg.get("_iteration", {}).get("searchSpent"))
    try:
        return run_pipeline(config, out, cfg, cases, pinned, mode, exploring=exploring, budget=budget)
    except BrowserUnavailable as exc:
        # Recollect both ends in a clean run, including failures after the source was frozen.
        if mode != "auto":
            raise
        detail = {"from":"cli", "to":"computer-use", "reason":str(exc)}
        save(out / "fallback.json", detail)
        retry = out / "computer-use"
        try:
            result = run_pipeline(config, retry, cfg, cases, pinned, "computer-use", exploring=exploring, budget=budget)
        except (ValueError, OSError) as error:
            result = dict(status="BLOCKED", reason=str(error))
        result.update(fallback=detail, evidenceRoot=retry.name)
        save(out / "result.json", result)
        return result


def run_pipeline(config, out, cfg, cases, pinned, mode, *, exploring=False, budget=None):
    budget = budget or candidate_set.Budget(cfg.get("policy", {}))
    pinned = pinned.copy()
    browser = cfg.get("policy", {}).get("browserVerification", {})
    use_host = mode == "computer-use"
    host_timeout = browser.get("timeoutSeconds", 180)
    base = config.parent
    for protected in [base] + [(base / cfg[s]["root"]).resolve() for s in ("source", "target")]:
        need(out != protected and protected not in out.parents, "output must be outside input trees")
    out.mkdir(parents=True, exist_ok=False)
    plan = cfg["_route"]
    project = cfg.get("_planning")
    if project and project["issues"]:
        save(out / "planning.json", project)
        result = planning.blocker(cfg, project)
        save(out / "result.json", result)
        return result
    checks = cfg["_preflight"]
    if checks.get("executionChecks") or checks["samples"] or checks["pending"] or checks["issues"] or checks["caseWarnings"]:
        summary = out / "preflight.json"
        save(summary, checks)
        pinned[str(summary)] = gov.sha(summary)
        if checks["issues"]:
            route = "REVIEW" if any(i.get("route") == "REVIEW" for i in checks["issues"]) else "TEST"
            result = dict(status="BLOCKED", route=route, issues=checks["issues"])
            save(out / "result.json", result)
            return result
    coverage = cfg["_coverage"]
    if coverage is not None:
        report = out / "source-coverage.json"
        save(report, coverage)
        if coverage["status"] != "ACCOUNTED":
            result = dict(status="BLOCKED", route="SOURCE", reason="unresolved source facts",
                          coverage=report.name, gaps=coverage["gaps"])
            save(out / "result.json", result)
            return result
        pinned[str(report)] = gov.sha(report)
    try:
        router.materialize(plan, cfg, base, out, pinned, source_only=exploring)
        for spec in cases:
            dom_knowledge.select(plan, spec, source_only=exploring)
        probes = capability_plan.probe(cfg, cases, base, pinned, source_only=exploring, route=plan)
        if probes:
            plan["executionReceipts"] = probes
        if impact := cfg.get("_iteration", {}).get("knowledgeSupplement"):
            plan["knowledgeSupplement"] = impact
    except (ValueError, OSError) as exc:
        result = dict(status="BLOCKED", reason=str(exc))
        save(out / "route.json", plan)
        save(out / "result.json", result)
        return result
    required = None
    if not exploring:
        try:
            required = workflow.prepare(cfg, cases, base)
        except _RUN_ERRORS as exc:
            result = dict(status="BLOCKED", route="ENVIRONMENT", reason=str(exc))
            save(out / "result.json", result)
            return result
        path = out / "workflow-plan.json"
        save(path, required)
        pinned.update(required["files"])
        pinned[str(path)] = gov.sha(path)
    evaluator = None if exploring else evaluation.preflight(
        cfg.get("policy", {}), cases, base, pinned, routing=cfg.get("routing"))
    if evaluator:
        path = out / "evaluation-plan.json"
        save(path, evaluator)
        if evaluator["mode"] == "optimize":
            if evaluator.get("error"):
                result = dict(status="BLOCKED", route=evaluator["errorRoute"], reason=evaluator["error"],
                              evaluation=evaluation_feedback.describe(evaluator))
                save(out / "result.json", result)
                return result
            pinned[str(path)] = gov.sha(path)
    save(out / "route.json", dict(plan, activeBrowser=mode,
                                  captureCapabilities=joint_assessment.capture_capabilities(cfg)))
    pinned[str(out / "route.json")] = router.fingerprint(out / "route.json")
    save(out / "inputs.json", pinned)
    trees = {s: out / s for s in (("source",) if exploring else ("source", "target"))}
    for side, tree in trees.items():
        tree.mkdir()
        original = (base / cfg[side]["root"]).resolve()
        for name in cfg[side]["files"]:
            dest = confined(tree, name)
            dest.parent.mkdir(parents=True, exist_ok=True)
            shutil.copy2(confined(original, name), dest)
    source_hash = manifest(trees["source"])
    context = dict(protocol="x2x.migration", source=str(trees["source"]), target=str(out / "target"),
                   scope=cfg["scope"], design=cfg["design"], artifactPair=plan["artifactPair"],
                   ends={s:cfg[s] for s in trees}, inputs=pinned,
                   policy={k: v for k, v in cfg.get("policy", {}).items() if k not in ("metricRepairs", "evaluation")},
                   documents=[dict(it, path=str((base / it["path"]).resolve()))
                              for it in cfg["inputs"] + cfg.get("knowledge", [])])
    frozen, receipts = {}, {}
    proposals = not exploring and "propose" in cfg["plugins"]
    strategies = cfg.get("policy", {}).get("strategySearch", [])
    inherited_search = cfg.get("_iteration", {}).get("strategyHistory", []) if strategies else []
    candidates = candidate_repair.Candidates(out / "target", cfg.get("_iteration", {}).get("candidateHistory", []))
    spec = None
    tracker = Coverage(cases, coverage)
    scenario_rounds, builds = [], {}
    ledger, fidelity, video_samples = {}, {}, {}
    generation = None
    event_repairs = dict(cfg.get("_iteration", {}).get("eventRepairs", {}))
    attempt = 0
    active_case = active_side = None
    collected = {}
    captures_by_case = {}
    signals, effect_history, effect_round = {}, dict(cfg.get("_iteration", {}).get("effectHistory", {})), {}
    workflow_samples = []
    terminal_review = None
    evaluation_round = None
    external_samples = []
    evaluation_previous = cfg.get("_iteration", {}).get("evaluationHistory")
    source_hits, references, semantics, transitions = {}, {}, {}, {}
    sample_paths = {c["inputBinding"]["path"] for c in cases if "inputBinding" in c}
    diagnostic = out / "runtime-coverage.json"
    published = None

    def freeze_folder(folder):
        frozen.update({str(folder / k): v for k, v in manifest(folder).items()})

    def save_evidence(file, data):
        save(file, data)
        frozen[str(file)] = gov.sha(file)

    def record_samples(folder, series, passed):
        if repeats > 1:
            save_evidence(folder / "stability.json", dict(required=repeats, samples=series, passed=passed))
            for cid in series[-1]:
                stability.combine([sample[cid] for sample in series], repeats)

    def record_effects():
        if effect_round or not signals or not workflow_samples:
            return
        files = {cid: {name: after[name] for name in mapping[cid]} for cid in signals}
        effect_round.update(state_effects.decisions(workflow_samples, effect_history, files,
                                                    {cid: builds.get((cid, "target")) for cid in signals}))
        if effect_round:
            save_evidence(attempt_folder / "effect-decisions.json", effect_round)
            effect_history.update(effect_round)

    def record_defects(folder, gaps, target, links):
        """Persist independently measured defects even if a later comparison cannot finish."""
        record_effects()
        for gap in gaps:
            gap.update(inputSha256=samples[gap["id"]])
            gap.setdefault("route", "REVIEW" if gap["channel"] == "audit" else "IMPLEMENTATION")
            gap["remediation"] = audit_findings.route(gap)
        batch = scenario_retrospect.run_round(cases, gaps, mapping, after, builds, links)
        for cid, goals in goal_reports.items():
            row = batch["outcomes"][cid]
            row["goals"] = goals
            previous = event_repairs.get(cid) or link.get("metricHistory", {}).get(cid)
            if scenario_rounds:
                last = scenario_rounds[-1]["outcomes"].get(cid)
                if last and (not previous or last["status"] == "PASS"):
                    previous = last
            repair_context.preview(previous, row, pending=event_repairs.get(cid))
        tasks = {}
        save_evidence(folder / "gaps.json", gaps)
        if gaps:
            repair_context.reconcile(cases, batch, event_repairs, accepted=False)
            tasks = repair_context.context(out, observation_folder, cases, gaps, target["anchors"],
                                           mapping, after, builds, references, links)
            for cid in tasks.keys() & goal_reports.keys():
                tasks[cid]["preview"] = batch["outcomes"][cid]["preview"]
                tasks[cid]["goals"] = goal_reports[cid]
            for cid, task in tasks.items():
                optimize = evaluator and evaluator["mode"] == "optimize"
                if len(series) > 1 and (optimize or cid in effect_round):
                    repair_context.bind_samples(task, folder, cid, len(series))
                if optimize and evaluation_round:
                    detail = evaluation_feedback.task(evaluation_round, cid, folder / "evaluation-summary.json")
                    if detail:
                        task["evaluation"] = detail
                failures = [r["reply"]["result"]["rows"][cid] for r in workflow_samples
                            if r["reply"]["result"]["rows"][cid]["route"]]
                if failures:
                    task["requiredEvaluation"] = failures
                if cid in effect_round:
                    task["effectDecision"] = effect_round[cid]
                    task["effectRepairs"] = state_effects.guidance(by_case[cid], effect_round[cid])
                    targets = task.get("targetSamples", [task["observations"]["target"]])
                    for repair in task["effectRepairs"]:
                        repair["observations"] = [targets[s["index"] - 1] for s in repair["samples"]]
            save_evidence(folder / "repair-tasks.json", tasks)
        return batch, tasks

    def unchanged():
        need(manifest(trees["source"]) == source_hash, "source workspace modified")
        if project and not exploring:
            target_plan.verify_protected(project["target"], trees["target"])
        for name in sample_paths:
            # The bytes are pinned below. A new symlink may resolve to identical bytes.
            gov.local(base, name)
        for file, checksum in {**pinned, **frozen}.items():
            need(gov.sha(Path(file)) == checksum, "frozen input changed: " + file)

    def record_evaluation():
        nonlocal evaluation_round, evaluation_previous
        if not external_samples or evaluation_round is not None:
            return
        evaluation_round = evaluation.summarize(external_samples, evaluation_previous,
                                                expected_cases=evaluator["cases"])
        evaluation_previous = evaluation_round
        writer = save_evidence if evaluator["mode"] == "optimize" else save
        writer(attempt_folder / "evaluation-summary.json", evaluation_round)

    def finish(status, **detail):
        # A later native interruption must retain failures from already checked samples.
        record_evaluation()
        if workflow_samples and not effect_round and status == "BLOCKED" and len(workflow_samples) < repeats:
            record_effects()
        result = dict(status=status, **detail)
        if proposals:
            if candidates.pending:
                try:
                    candidates.restore()
                except (OSError, ValueError) as exc:
                    result.update(status="BLOCKED", route="REVIEW", reason=str(exc))
                    status = "BLOCKED"
            result["candidateReview"] = dict(events=candidates.events, seen=sorted(candidates.seen), spent=budget.report())
            if terminal_review:
                result["candidateReview"]["review"] = terminal_review
            if strategies:
                result["candidateReview"]["strategyHistory"] = inherited_search + candidates.events
        if required:
            result["requiredEvaluation"] = dict(skill="x2x-eval", plan=gov.digest(required),
                                                samples=len(workflow_samples), attempt=attempt,
                                                receipts=[gov.digest(r) for r in workflow_samples])
            if workflow_samples:
                result["requiredEvaluation"]["rows"] = [r["reply"]["result"]["rows"] for r in workflow_samples]
        if effect_round:
            result["effectDecisions"] = effect_round
        if evaluator:
            result["evaluation"] = evaluation_feedback.describe(evaluator, evaluation_round)
        if project and "attempts" in detail:
            result.setdefault("changed", changed)
        if ledger:
            result["auditFindings"] = ledger
        if "attempts" in detail and generation != detail["attempts"]:
            result["generationAttempt"] = generation
        if active_case:
            result.update(caseId=active_case, side=active_side)
        if status == "BLOCKED" and "caseId" in result:
            # A later interruption cannot erase earlier discrepancies or certify an incomplete round.
            prior_issues = []
            for cid, (case, row, expected, checks) in collected.items():
                if cid == result["caseId"]:
                    continue
                values = _interrupted_channels(case, row, expected)
                failures = _failed_checks(active_side, dict(checks, channels=values))
                if failures:
                    route = "SOURCE" if active_side == "source" else "IMPLEMENTATION"
                    prior_issues.append(dict(caseId=cid, route=route, results=failures))
            if prior_issues:
                result["issues"] = [*result.get("issues", []), *prior_issues]
        result["scenarioRetrospect"] = scenario_retrospect.run_summary(cases, scenario_rounds, result)
        if tracker.enabled:
            passed = {c["id"] for c in cases} if status == "PASS" else set()
            diagnostic_data = tracker.report(passed)
            result["runtimeReview"] = review_candidates(diagnostic_data)
            report = published or write_report(diagnostic, diagnostic_data)
            if report:
                result["runtimeCoverage"] = str(report.relative_to(out))
        if browser:
            result["browserProvider"] = "computer-use" if use_host else "cli"
        if status == "PASS":
            if open_calls:
                result["repairBudget"] = failure_recovery.budget(
                    recovery, attempt, cfg["maxAttempts"], prior, [], open_calls)
            previous = {}
            for name, stamp in {**frozen, **receipts}.items():
                relative = Path(name).relative_to(out)
                if relative.parts[0].startswith("attempt-") and relative.parts[0] != f"attempt-{attempt:02d}":
                    previous[relative.as_posix()] = stamp
            save_evidence(out / "verification-history.json", dict(rounds=scenario_rounds, previous=previous))
            delivery_review.capture(out, result, mapping, pinned, {**frozen, **receipts}, source_hash, after,
                                    config if project else None)
        elif attempt and status in {"NEEDS_REPLAN", "BLOCKED"} and not exploring:
            try:
                unchanged()
                stamps = {**pinned, **frozen, **receipts, **{str(out / "source" / k): v for k, v in source_hash.items()}}
                if event_repairs:
                    result["eventRepairs"] = event_repairs
                if measured := acceptance_goals.history(scenario_rounds):
                    result["goalHistory"] = measured
                record = failure_recovery.capture(out, result, cases, stamps, attempt, link, prior, cfg["maxAttempts"], before, open_calls)
                save(out / "recovery.json", record)
                result["recoverySha256"] = gov.sha(out / "recovery.json")
            except (ValueError, OSError, RuntimeError):
                result["recoveryUnavailable"] = True
        save(out / "result.json", result)
        if spec:
            (spec / "status.md").write_text("# 运行状态\n\n" + status + "\n")
        return result

    def hook(role, folder, **args):
        unchanged()
        if proposals:
            budget.check({"target.build":"builds","target.run":"deployments"}.get(role))
        cmd = [a.replace("{base}", str(base)).replace("{python}", sys.executable)
               for a in cfg["plugins"][role]]
        folder.mkdir(parents=True, exist_ok=False)
        channel = args["side"] + ".observe" if role == "browser.fallback" else role
        if role in ("generate", "audit", "diagnose", "propose"):
            if project:
                args["planning"] = str(out / "planning.json")
            if "_iteration" in cfg:
                args["iteration"] = str(out / "iteration.json")
        request = dict(router.for_hook(context, plan, channel, args.get("case"), cases=cases), role=role, output=str(folder), **args)
        save(folder / "request.json", request)
        receipts[str(folder / "request.json")] = gov.sha(folder / "request.json")
        switchable = mode == "auto" and role in ("source.run","source.observe","target.run","target.observe")
        try:
            proc = subprocess.run(cmd, input=encoded(request), cwd=folder, capture_output=True,
                                  shell=False, timeout=host_timeout if role == "browser.fallback" else cfg["timeoutSeconds"])
        except FileNotFoundError as exc:
            if not switchable:
                raise
            (folder / "stderr.log").write_text(str(exc))
            raise BrowserUnavailable(f"{role}: {exc}") from exc
        (folder / "stderr.log").write_bytes(proc.stderr)
        (folder / "response.json").write_bytes(proc.stdout)
        receipts[str(folder / "response.json")] = sha(proc.stdout)
        unchanged()
        if switchable and proc.returncode == 75:
            signal = json.loads(proc.stdout)
            if (signal.get("ok") is False and signal.get("code") == "BROWSER_UNAVAILABLE"
                    and signal.get("phase") in ("module","launch")):
                raise BrowserUnavailable(f"{role}: {signal['phase']}: {signal['reason']}")
        need(proc.returncode == 0, role + " failed; inspect " + str(folder))
        result = gov.strict_json(proc.stdout)
        need(isinstance(result, dict) and result.get("ok") is True, role + " did not succeed")
        if role == "audit":
            case_quality.completed(result, verdict=bool(result.get("findings")))
            if result.get("findings") or ledger:
                for name in ("request.json", "response.json"):
                    file = str(folder / name)
                    frozen[file] = receipts[file]
        elif role.endswith((".prepare", ".build", ".run")):
            case_quality.completed(result)
        return result

    used_observations = set()
    delivery = {}
    dispatches = {}

    traced = {}
    measured_builds = set()
    policy = cfg.get("policy", {})

    def observe(side, folder, *, repeat=False):
        nonlocal active_case, active_side
        collected.clear()
        if proposals:
            extra_runs = sum(sample_policy["count"] + sample_policy["warmup"] - 1 for case in cases
                             if (sample_policy := case.get("applicationProbe", {}).get("sampling")))
            budget.check(side+"Samples", 1 + extra_runs)
        for case in cases:
            for sites in case.get("applicationProbe", {}).get(side, {}).values():
                for site in sites:
                    application_probe.check_site(trees[side], site)
        token = uuid.uuid4().hex
        groups = sorted({c["buildGroups"][side] for c in cases if side in c.get("buildGroups", {})})
        build_args = {"buildGroups": groups} if groups else {}
        default_build = None
        findings = []
        end = folder / side
        stages = ["build"] if use_host else ["build", "run"]
        if repeat:
            stages.remove("build")
            default_build = next((builds[c["id"], side] for c in cases if side not in c.get("buildGroups", {})), None)
            build_args = dict(builds=delivery[side]) if groups else dict(buildSha256=default_build)
        for stage in stages:
            trace = side in policy.get("traceBuilds", [])
            if trace:
                if stage == "build":
                    build_args["buildRequest"] = dict(verificationId=token, inputs=manifest(trees[side]))
                else:
                    build_args["deployRequest"] = dict(traced[side], verificationId=token,
                                                        device=cases[0]["executionChecks"][side])
            response = hook(side + "." + stage, end / stage, **build_args)
            if trace:
                if stage == "build":
                    need(manifest(trees[side]) == build_args["buildRequest"]["inputs"], "changed build inputs")
                    traced[side] = preview_control.build(end / stage, build_args["buildRequest"],
                                                        response, traced.get(side))
                    if side == "target":
                        digest = traced[side]["buildSha256"]
                        need(not edit or digest not in measured_builds, "reused pre-repair build")
                        measured_builds.add(digest)
                else:
                    preview_control.deployed(end / stage, build_args["deployRequest"], response)
            need(case_quality.has_evidence(response.get("evidence")), side + "." + stage + " lacks execution evidence")
            freeze_folder(end / stage)
            if stage == "run" and any("executionChecks" in c and side not in c.get("buildGroups", {}) for c in cases):
                need(default_build and response.get("buildSha256") == default_build,
                     "live run must confirm the measured build")
            if stage == "build":
                default_build = response.get("buildSha256")
                if groups:
                    delivery[side] = build_groups.manifest(end / stage, response.get("builds"), groups)
                    build_args = dict(builds=delivery[side])
            elif side == "target" and repeats > 1 and not groups:
                need(response.get("buildSha256", default_build) == default_build, "changed repeated build")
            elif groups:
                build_groups.confirm(response, delivery[side], "running")
                if len(groups) == 1 and all(side in c.get("buildGroups", {}) for c in cases):
                    stamp = delivery[side][groups[0]]["sha256"]
                    need(response.get("buildSha256", stamp) == stamp, "running build differs from measured build")
        observed, agreements = {}, {}
        for c in cases:
            active_side = side
            active_case = cid = c["id"]
            hidden = {"expected", "behaviorEvidence", "fieldChecks", "when", "inputBinding",
                      "actionChecks", "observationSources", "observationAgreement",
                      "assertionBasis", "implementationTrace", "runtimeSession", "executionChecks", "liveExecution", "motionBindings", "dynamicContent", "localEffects", "applicationProbe", "responseTiming", "visualChecks", "layoutChecks", "acceptanceGoals"}
            test = {k:v for k,v in c.items() if k not in hidden}
            args = dict(case=test)
            if side == "source":
                args.update(source_execution.request(project, c, token))
            else:
                args.update(source_execution.target_request(project, c, token))
            snapshot_before = bool(browser and c.get("ui") and c["actions"])
            group = c.get("buildGroups", {}).get(side)
            build = delivery[side][group]["sha256"] if group else default_build
            bound = evidence.requires_build(c, side)
            if bound or (side == "source" and count > 1 and build is not None):
                need(isinstance(build, str) and re.fullmatch("[0-9a-f]{64}", build),
                     side + " needs a buildSha256")
            if side == "source" and count > 1:
                sample_builds[cid] = build
            if bound:
                builds[cid, side] = build
                args.update(evidenceContext=evidence.context(c, side, token, build),
                            collection=evidence.request(c, side, snapshot_before=snapshot_before))
            adapter = capability_plan.select(plan, c, side)
            if adapter:
                args["executionAdapter"] = adapter
            guidance = dom_knowledge.select(plan, c, source_only=exploring).get(side)
            if guidance:
                args["domKnowledge"] = guidance
            dest = end / "cases" / cid
            session_dir = end / "sessions" / cid
            with runtime_session.managed(hook, session_dir, side, args) as session:
                if session is not None:
                    freeze_folder(session_dir / "open")
                if not use_host:
                    response = hook(side + ".observe", dest, **args)
                elif "browser.fallback" in cfg["plugins"]:
                    response = hook("browser.fallback", dest, side=side, **args)
                else:
                    unchanged()
                    dest.mkdir(parents=True, exist_ok=False)
                    request = dict(router.for_hook(context, plan, side + ".observe", c), role=side + ".observe", output=str(dest), **args)
                    save(dest / "request.json", request)
                    response = browser_bridge.capture(request, host_timeout)
                    save(dest / "response.json", response)
                    unchanged()
                if session is not None:
                    # The cleanup hook must not be able to replace a captured frame.
                    freeze_folder(dest)
            if session is not None:
                need("runtimeSession" not in response, "unexpected embedded session")
                response["runtimeSession"] = session
                freeze_folder(session_dir)
            if use_host:
                need(case_quality.has_evidence(response.get("evidence")), "browser host lacks execution evidence")
                save(end / "run" / (cid + ".json"), response["evidence"])
            capability_plan.verify(adapter, response)
            dom_knowledge.verify(guidance, response)
            response, ctx, run_id = evidence.prepare_observation(
                out, c, side, response, used_observations, folder=dest, ctx=args.get("evidenceContext"),
                dispatches=dispatches)
            if group:
                build_groups.verify_binding(c, response, ctx, run_id, inline=True)
            values = response["observations"]
            # Only after input, actions, session and build have been bound may values be compared.
            expected = c["expected"] if side == "source" else baseline[cid]
            row, missing = evidence.collect_channels(values, c["channels"])
            viewport = None
            unstable = False
            if c.get("ui") or "visualChecks" in c:
                viewport = cfg["policy"]["viewport"]
                unstable = not matches_viewport(response.get("viewport"), viewport) or response.get("stable") is not True
            elif "layoutChecks" in c:
                viewport = cfg.get("policy", {}).get("viewport") or args["collection"].get("viewport")
            if unstable:
                # Layout-dependent observations cannot be compared across unstable viewports.
                dependent = observation_sources.MEDIA_FILES | {"tree", "components", "interaction"}
                missing.extend(k for k in c["channels"] if k in dependent and k not in missing)
            if missing or unstable:
                reason = "unstable or incompatible viewport" if unstable else None
                summary = _interrupted_channels(c, values, expected, missing or ["visualChecks"])
                raise IncompleteObservation(cid, side, "channels", {"channels": summary}, reason=reason)
            for key in c["channels"]:
                if key not in observation_sources.MEDIA_FILES:
                    continue
                try:
                    file = confined(dest, row[key])
                    evidence.claim_media(out, file, used_observations)
                    sizes = [entry["viewport"] for entry in (cfg.get("policy", {}), response) if "viewport" in entry]
                    row[key] = media_digest(file, key, host=use_host,
                                            viewport=app_content.raw_viewport(c, side, fidelity_checks.validate_viewport(c, *sizes)))
                except (ValueError, TypeError, OSError) as exc:
                    summary = _interrupted_channels(c, values, expected, [key])
                    raise IncompleteObservation(cid, side, "channels", {"channels": summary},
                                                reason=f"invalid media: {key}",
                                                route=evidence.blocked_route(exc)) from exc
            # Extra endpoint observations constrain a step trace but cannot add comparison channels.
            frames = values if "actionChecks" in c else row
            before_tree, after_tree = evidence.inline_trees(response, frames, args.get("collection", {}),
                                                           snapshot_before)
            dom_knowledge.verify_capture(guidance, c, response, after_tree, viewport, before=before_tree)
            media = None
            if c.get("behaviorEvidence", {}).get("capture"):
                media = {"screenshot": row["screenshot"], "tree": gov.digest(row["tree"])}
            measured = {}
            blocked = None
            for channel, result in evidence.measurements(
                    c, side, response, ctx, run_id, used_observations, before=before_tree, tree=after_tree,
                    media=media, viewport=viewport, transitions=transitions.setdefault(cid, {})):
                measured[channel] = result
                save_evidence(end / "verification" / cid / (channel + ".json"), result)
                if result["status"] == "BLOCKED":
                    # Incomparable starting states invalidate subsequent measurements.
                    if channel != "behavior" and evidence.field_route(result) == "DATA":
                        raise IncompleteObservation(cid, side, channel, measured)
                    blocked = blocked or channel
                if result["status"] == "FAIL":
                    findings.append(dict(id=cid, channel=channel, actual=result["issues"]))
            if blocked:
                measured["channels"] = _interrupted_channels(c, values, expected)
                error = IncompleteObservation(cid, side, blocked, measured)
                if side == "target":
                    repair_context.interrupted(c, error.details, {k: after[k] for k in mapping[cid]},
                                               builds, event_repairs)
                raise error
            if c.keys() & {"visualChecks", "layoutChecks", "acceptanceGoals"}:
                fidelity[cid, side] = fidelity_checks.observe(
                    dest, c, side, response, after_tree, viewport, inline=True,
                    claim=lambda path: evidence.claim_media(out, path, used_observations))
                if c.get("visualChecks", {}).get("frames"):
                    video_samples.setdefault(cid, {})[side] = evidence.video_samples(response)
            mark = observation_sources.fingerprint(c, side, response, build)
            if mark:
                agreements[cid] = dict(agreements={side: mark})
            tracker.observe(c, side, response, after_tree, measured.get("behavior"), before_tree,
                            actions=measured.get("actions"), viewport=viewport)
            if side == "source":
                captures = {k: row[k] for k in observation_sources.MEDIA_FILES.intersection(row)}
                reference = source_reference.snapshot(c, response, captures, fidelity.get((cid, side), {}),
                                                      inline=True, viewport=viewport)
                if reference:
                    references[cid] = reference
            if side == "source" and args.keys() & {"sourceTrace", "branchTrace"}:
                source_hits[cid] = source_execution.collect(dest, args, response, semantics.setdefault(cid, {}))
            if session is None:
                freeze_folder(dest)
            if evaluator and cid in evaluator["cases"]:
                binding = {k: v for k, v in (ctx or {}).items() if k not in ("side", "media")}
                if run_id:
                    binding["runId"] = run_id
                captures_by_case.setdefault(cid, {})[side] = (dict(response, snapshotBefore=snapshot_before),
                                                              dest, binding)
            if state_effects.enabled(c):
                try:
                    signals.setdefault(cid, {})[side] = state_effects.project(
                        c, side, response, dest, inline=True, viewport=viewport)
                except (KeyError, ValueError, TypeError, OSError) as exc:
                    measured["channels"] = _interrupted_channels(c, values, expected)
                    measured["effects"] = dict(status="BLOCKED", issues=[dict(kind="incomplete-effect")])
                    error = IncompleteObservation(cid, side, "effects", measured, reason=str(exc),
                                                  route="SOURCE" if side == "source" else "TEST")
                    if side == "target":
                        repair_context.interrupted(c, error.details, {k: after[k] for k in mapping[cid]},
                                                   builds, event_repairs)
                    raise error from exc
            observed[cid] = row
            collected[cid] = (c, row, expected, measured)
        active_case = None
        if agreements:
            observation_sources.reconcile(agreements)
            conflicts = [(cid, issue["slot"]) for cid, item in agreements.items()
                         for issue in item.get("observationConflicts", [])]
            if conflicts:
                raise observation_sources.Conflict(side, conflicts)
        save_evidence(end / "observations.json", observed)
        if use_host:
            freeze_folder(end / "run")
        return observed, findings

    try:
        save_evidence(out / "acceptance-policy.json", iteration.constraints(cfg))
        if "_iteration" in cfg:
            save_evidence(out / "iteration.json", cfg["_iteration"])
        before = {} if exploring else manifest(trees["target"])
        if project and not exploring:
            need(before == project["target"]["files"], "target changed after planning")
            save_evidence(out / "planning.json", project)
        for side in trees:
            role = side + ".prepare"
            if role in cfg["plugins"]:
                preparation = hook(role, out / "environment" / side)
                need(case_quality.has_evidence(preparation.get("evidence")), role + " lacks execution evidence")
        existing = project["target"] if project and not exploring else {}
        checks = existing.get("regressions", {})
        levels = {}
        if checks:
            target_before = target_regression.measure(existing, trees["target"], base, levels=levels)
            save_evidence(out / "baseline/target-probes.json", levels)
            save_evidence(out / "baseline/target-regression.json", target_before)
            previous = cfg.get("_iteration", {}).get("targetBaseline", {})
            need(all(target_before.get(key) == stamp for key, stamp in previous.items()),
                 "target regression baseline changed across runs")
        repeats = stability.policy(cfg)["finalSamples"]
        need(exploring or repeats == 1 or all(evidence.requires_build(c, "target") for c in cases),
             "target sampling requires build-bound observations")
        count = source_reference.sample_count(cfg)
        source_samples = []
        by_case = {c["id"]: c for c in cases}
        replicas = {}
        for case in cases:
            source_sampling.require_replicas(case, count)
        for index in range(count):
            # Keep the canonical run in the original folder, with its own live session and trace.
            folder = out / ("baseline" if index == count-1 else f"sample-{index+1:02d}")
            sample_builds = {}
            baseline, source_findings = observe("source", folder)
            if count == 1:
                break
            if source_findings:
                return finish("BLOCKED", route="SOURCE", sourceConflicts=source_findings)
            current = {}
            for cid, values in baseline.items():
                root = folder / "source" / "cases" / cid
                stamp = source_reference.witness(root, references.get(cid, {}), iteration.source_values(values),
                    source_hits.get(cid, []), semantics.get(cid, {}), sample_builds[cid])
                source_reference.pin_evaluation_timing(stamp, policy, by_case[cid])
                if cid in signals:
                    stamp["signals"] = state_effects.semantic_reference(signals[cid]["source"])
                current[cid] = dict(witness=stamp, responseSha256=gov.sha(root / "response.json"))
            source_samples.append(dict(folder=folder.name, cases=current))
            drift, drift_details = {}, {}
            for cid, sample in current.items():
                changes = source_reference.instability(source_samples[0]["cases"][cid]["witness"], sample["witness"])
                changes = source_sampling.compare(replicas.setdefault(cid, []), folder / "source" / "cases" / cid,
                                                  references.get(cid, {}), changes, sample)
                if changes:
                    drift[cid] = changes
                    detail = source_reference.drift_details(source_samples[0]["cases"][cid]["witness"],
                                                           sample["witness"], changes)
                    if detail:
                        drift_details[cid] = dict(detail, sampleIndex=index + 1)
            if drift or index == count-1:
                save_evidence(out / "baseline/source-samples.json", dict(samples=source_samples, drift=drift))
                if drift:
                    return finish("BLOCKED", route="SOURCE", sourceConflicts=sorted(drift),
                                  sourceDrift=drift, sourceDriftDetails=drift_details,
                                  reason="unstable source sample")
                for cid, reference in references.items():
                    source_reference.seal_timings(reference, (s["cases"][cid]["witness"] for s in source_samples))
            else:
                # Never pool successful facts or action states across separate runs.
                tracker = Coverage(cases, coverage)
                source_hits, references, semantics, transitions = {}, {}, {}, {}
                builds, fidelity, video_samples, dispatches = {}, {}, {}, {}
        if source_hits:
            save_evidence(out / "baseline/source-hits.json", source_hits)
        if semantics:
            save_evidence(out / "baseline/semantics.json", semantics)
        if source_findings:
            return finish("NEEDS_DECISION" if cfg.get("onConflict") == "ask" else "BLOCKED",
                          route="SOURCE", sourceConflicts=source_findings)
        source_cases = [{k: v for k, v in c.items() if k not in ("expected", "assertionBasis")}
                        for c in cases] if exploring else cases
        analysis = hook("source.analyze", out / "analysis-source", cases=source_cases)
        for c in cases:
            need(analysis["anchors"][c["id"]] == c["anchor"], "source location unresolved")
            need(c["anchor"]["symbol"].encode() in confined(trees["source"], c["anchor"]["file"]).read_bytes(),
                 "missing source symbol")
        conflicts = [c["id"] for c in cases if any(encoded(baseline[c["id"]][k]) != encoded(v)
                     for k,v in c["expected"].items())]
        conflicts = sorted(set(conflicts).union(iteration.conflicts(cfg.get("_iteration", {}), baseline)))
        link = cfg.get("_iteration", {})
        for cid, required_hits in link.get("sourceHits", {}).items():
            need(set(required_hits) <= set(source_hits.get(cid, [])), "lost source execution hits: " + cid)
        for cid, previous in link.get("semantics", {}).items():
            source_execution.retain(previous, semantics.get(cid, {}), cid)
        if "requiredProbes" in link:
            new_hit = any(item["factRef"] in source_hits.get(item["caseId"], []) for item in link["pendingHits"])
            new_probe = any(levels.get(key) == "behavior" for key in link["requiredProbes"])
            for risk in link.get("pendingRisks", []):
                if not risk.get("branchVerified") and (branches := risk.get("branches")):
                    if cid := risk.get("newCorrection"):
                        # A fresh counterexample may extend history, never resolve the original gap.
                        hits = semantics.get(cid, {}).get("branches", {})
                        new_hit |= any(k in hits and hits[k] is not v["outcome"] for k, v in branches.items())
                    new_hit |= any(all(semantics.get(cid, {}).get("branches", {}).get(k) is v["outcome"]
                                       for k, v in branches.items()) for cid in risk["matchingCaseIds"])
            need(new_hit or new_probe or link.get("requiredTargetHits"),
                 "no progress; missing source hits or target behavior")
            if new_hit or new_probe:
                link = dict(link, requiredTargetHits=[])
        drift = {}
        for cid, previous in link.get("sourceReference", {}).items():
            folder = Path("baseline/source/cases") / cid
            changes = source_reference.inherit(previous, references.get(cid, {}),
                                               Path(link["sourceRoot"]) / folder, out / folder)
            if changes:
                drift[cid] = changes
        if drift:
            return finish("BLOCKED", route="SOURCE", sourceConflicts=sorted(set(conflicts).union(drift)),
                          sourceDrift=drift, reason="source reference changed, verify environment or replan")
        if conflicts:
            return finish("NEEDS_DECISION" if cfg.get("onConflict") == "ask" else "BLOCKED",
                          route="SOURCE", sourceConflicts=conflicts)
        if not exploring:
            drift = [cid for cid, prior in effect_history.items() if cid in by_case and
                     (cid not in signals or prior["basis"] != state_effects.source_basis(
                         state_effects.obligations(by_case[cid]), signals[cid]["source"]))]
            if drift:
                return finish("BLOCKED", route="SOURCE", sourceConflicts=drift,
                              reason="source effect baseline changed, review before generation")
        if references:
            save_evidence(out / "baseline/source-reference.json", references)
        inventory = {cid: data["dom"] for (cid, side), data in tracker.observed.items()
                     if side == "source" and data.get("dom")}
        if exploring:
            unchanged()
            return discovery_draft(out, cfg, dict(project, domInventory=inventory), cases, baseline)
        if inventory:
            save_evidence(out / "baseline/dom-inventory.json", inventory)
        spec = openspec(out, dict(cfg, _domInventory=inventory), cases, baseline)
        for directory in (spec, out / "baseline", out / "analysis-source", out / "environment"):
            freeze_folder(directory)
        frozen[str(out / "test-design.json")] = sha((out / "test-design.json").read_bytes())
        freeze_digest = sha(encoded(frozen))
        save_evidence(out / "freeze.json", frozen)
        context.update(freeze=freeze_digest, testDesign=str(out / "test-design.json"),
                       openSpec=str(spec))
        need(manifest(trees["target"]) == before, "target edited before freeze")
        gaps = []
        recovery = link.get("recovery", {})
        prior = set(recovery.get("signatures", []))
        tracked = {(cid, fid) for cid, facts in (project or {}).get("factChecks", {}).items()
                   for fid, fact in facts.items() if fact["kind"] == "trace"}
        open_calls = failure_recovery.pending_calls(recovery, tracked)
        samples = {c["id"]: gov.digest(c["input"]) for c in cases}
        pending = {}
        diagnosis = None
        repair_tasks = link.get("repairTasks", {})
        ledger = audit_findings.resume(link.get("openFindings", {}), samples, freeze_digest)
        inherited = [dict(id=r["caseId"], channel=r["channel"], remediation=r["route"])
                     for r in recovery.get("pending", [])]
        failure_recovery.claim(link, out)
        used_rules = set()
        options, prior_reports = {}, {}
        for next_attempt in range(1, recovery.get("remaining", cfg["maxAttempts"]) + 1):
            recollect = gaps and all(g["channel"] == "audit" and g["remediation"] == "COLLECT_TARGET"
                                      for g in gaps)
            edit = None
            feedback = None
            replaying = candidates.replay is not None
            if proposals and not replaying and not recollect and next_attempt > 1 and not options:
                return finish("NEEDS_REPLAN", attempts=attempt, gaps=gaps, reason="no scoped repair proposal")
            if not recollect and next_attempt > 1 and policy.get("metricRepairs"):
                unchanged()
                need(manifest(trees["target"]) == after, "changed repair inputs")
                edit = preview_control.repair(trees["target"], policy["metricRepairs"], repair_tasks, used_rules)
                if not edit:
                    return finish("NEEDS_REPLAN", attempts=attempt, gaps=gaps)
            attempt = next_attempt
            workflow_samples.clear()
            effect_round.clear()
            folder = out / f"attempt-{attempt:02d}"
            goal_reports = {}
            tracker.next_attempt()
            diagnostic = folder / "runtime-coverage.json"
            published = None
            if replaying:
                after = manifest(trees["target"])
                need(gov.digest(after) == candidates.replay["candidate"], "changed restoration")
                save_evidence(folder / "restore-replay.json", candidates.replay)
                save_evidence(folder / "generate/request.json", dict(role="generate", provider="restore", attempt=attempt))
                save_evidence(folder / "generate/response.json", dict(ok=True, mapping=mapping))
                candidates.replay = None
                generation = attempt
            elif recollect:
                need(manifest(trees["target"]) == after, "target changed before recollection")
            elif proposals and attempt > 1:
                unchanged()
                need(manifest(trees["target"]) == after, "changed repair inputs")
                search = candidate_set.search_context(strategies, inherited_search + candidates.events,
                                                      gov.digest(after), options) if strategies else None
                extra = {"strategySearch":search} if search else {}
                if candidates.alternatives:
                    # Replay has re-established the parent. Revalidate every remaining
                    # proposal against today's eligible findings and unchanged files.
                    reply = dict(candidates=candidates.alternatives)
                    save_evidence(folder / "proposal/request.json", dict(provider="retained-pool",
                                  origin=candidates.origin, baseDigest=gov.digest(after), findings=options, **extra))
                    save_evidence(folder / "proposal/response.json", reply)
                else:
                    candidates.origin = folder.name
                    staging = folder / "proposal-input"
                    shutil.copytree(trees["target"], staging, symlinks=True)
                    need(manifest(staging) == after, "changed proposal copy")
                    reply = hook("propose", folder / "proposal", target=str(staging), attempt=attempt,
                                 findings=options, repairTasks=repair_tasks, diagnosis=diagnosis,
                                 baseDigest=gov.digest(after), triedCandidates=sorted(candidates.seen), **extra)
                    unchanged()
                    need(manifest(staging) == after, "provider must return a proposal without edits")
                if not reply.get("patch") and not reply.get("candidates"):
                    return finish("NEEDS_REPLAN", attempts=attempt-1, gaps=gaps, reason="no verified repair proposal")
                pool = candidate_set.select(trees["target"], after, options, reply, candidates.seen, search)
                if not pool:
                    return finish("NEEDS_REPLAN", attempts=attempt-1, gaps=gaps, reason="no untried candidate")
                candidates.alternatives = pool[1:]
                budget.check("candidates")
                proposal = pool[0]
                prior_mapping = deepcopy(mapping)
                previous_files = set(after)
                after = candidates.apply(folder, options, proposal, after, gaps, prior_reports)
                owner = options[proposal["finding"]]["caseId"]
                mapping[owner].extend(sorted(after.keys() - previous_files))
                generation = attempt
                save_evidence(folder / "generate/request.json", dict(role="generate", provider="proposal",
                              attempt=attempt, proposal=proposal, repairTasks=repair_tasks))
                save_evidence(folder / "generate/response.json", dict(ok=True, mapping=mapping))
                freeze_folder(folder / "prior-source")
            elif edit:
                save_evidence(folder / "metric-edit.json", edit)
                save_evidence(folder / "generate/request.json",
                              dict(role="generate", provider="controller", attempt=attempt, repairTasks=repair_tasks))
                save_evidence(folder / "generate/response.json",
                              dict(ok=True, provider="controller", mapping=mapping, edit=edit))
                generation, after = attempt, manifest(trees["target"])
            else:
                result = hook("generate", folder / "generate", attempt=attempt,
                              repairTasks=repair_tasks,
                              gaps=inherited if attempt == 1 else gaps, analysis=analysis, diagnosis=diagnosis)
                generation, mapping = attempt, result["mapping"]
                after = manifest(trees["target"])
            changed = sorted(k for k in before.keys() | after.keys() if before.get(k) != after.get(k))
            need(set(mapping) == {c["id"] for c in cases}, "incomplete case mapping")
            files = set()
            for refs in mapping.values():
                need(isinstance(refs, list) and refs and set(refs) <= after.keys(), "invalid target files")
                files.update(refs)
            need(set(changed) <= files, "unmapped code change")
            if project:
                target_plan.validate_changes(project["target"], mapping, changed)
            attempt_folder = folder
            evaluation_round = None
            external_samples = []
            series = []
            sample_gaps = []
            for index in range(repeats):
                if index:
                    folder = attempt_folder / f"sample-{index+1:02d}"
                    tracker.next_attempt()
                    goal_reports = {}
                    need(manifest(trees["target"]) == after, "target changed before repeated preview")
                observation_folder = folder
                observed, gaps = observe("target", folder, repeat=bool(index))
                verified_calls, observed_effects = set(), {}
                for case in cases:
                    cid = case["id"]
                    if not semantics.get(cid, {}).get("counts"):
                        continue
                    differences = set()
                    try:
                        hits = source_execution.single_hits(trees["target"], mapping[cid],
                            folder / "target/cases" / cid, case, semantics[cid], differences,
                            observed_effects.setdefault(cid, {}))
                    except (ValueError, OSError, KeyError, TypeError, AttributeError, RuntimeError):
                        # Unbound receipts are reviewed separately from measured differences.
                        continue
                    verified_calls.update((cid, fid) for fid in hits)
                    for fid in sorted(differences):
                        gaps.append(dict(id=cid, channel="fact:" + fid, reason="call sequence differs from source",
                                         expected="source calls", actual="different target calls"))
                if link.get("requiredTargetHits") and not gaps:
                    need(iteration.effect_progress(link, observed_effects) or any(
                        (r["caseId"], r["factRef"]) in verified_calls for r in link["requiredTargetHits"]),
                         "no progress; missing target trace")
                target = hook("target.analyze", folder / "analysis", mapping=mapping)
                trace = None
                if coverage:
                    trace_data = implementation_trace.single(cases, coverage, mapping, target, trees["target"],
                                                             manifest=after)
                    path = write_report(folder / "implementation-trace.json", trace_data)
                    if trace_data["links"]:
                        trace = path
                        need(trace, "could not save implementation trace")
                        frozen[str(trace)] = gov.sha(trace)
                need(target.get("anchors") and set(mapping) <= target["anchors"].keys(), "missing target anchors")
                if project:
                    target_plan.validate_reuse(project["target"], target["anchors"])
                links = trace_data["links"] if trace else ()
                spaces = {}
                for c in cases:
                    cid = c["id"]
                    anchor = target["anchors"][cid]
                    if project and existing["decisions"][cid]["strategy"] == "ADAPT":
                        need(target_plan.matches_implementation(existing["decisions"][cid], anchor, trees["target"]),
                             "target adaptation anchor mismatch: " + cid)
                    need(isinstance(anchor, dict) and anchor.get("file") in mapping[cid]
                         and isinstance(anchor.get("symbol"), str) and anchor["symbol"]
                         and anchor["symbol"].encode() in confined(trees["target"], anchor["file"]).read_bytes(),
                         "unresolved target symbol: " + cid)
                    if (cid, "source") in fidelity:
                        comparison = fidelity_checks.compare(c, fidelity[cid, "source"], fidelity.pop((cid, "target")))
                        if c.get("acceptanceGoals"):
                            goal_reports[cid] = acceptance_goals.collect(comparison)
                        if app_content.policy(c):
                            spaces[cid] = comparison["visualChecks"]["captureSpaces"]
                        for channel, result in comparison.items():
                            save_evidence(folder / "target" / "verification" / cid / (channel + ".json"), result)
                            if result["status"] != "PASS":
                                gaps.append(dict(id=cid, channel=channel, actual=result["issues"],
                                                 source=c["anchor"], target=anchor))
                    if "interactionCoverage" in c:
                        result = evidence.interactions(c, baseline[cid]["tree"], observed[cid]["tree"])
                        tracker.issues[cid] = result["issues"]
                        save_evidence(folder / "target" / "verification" / cid / "interactions.json", result)
                        if result["status"] == "BLOCKED":
                            results = {g["channel"]: dict(status="FAIL", issues=g["actual"])
                                       for g in gaps if g["id"] == cid}
                            results["interactions"] = dict(status="BLOCKED", issues=result["issues"])
                            values = _interrupted_channels(c, observed[cid], baseline[cid])
                            if values["status"] == "FAIL":
                                results["targetChannels"] = values
                            return finish("BLOCKED", route="REVIEW", caseId=cid, issues=result["issues"],
                                          results=results)
                        if result["status"] == "FAIL":
                            gaps.append(dict(id=cid, channel="interactionCoverage", actual=result["issues"]))
                    for k in c["channels"]:
                        a,b = baseline[cid][k], observed[cid][k]
                        if cid in spaces and k in fidelity_checks.still_channels(c) and k not in c["expected"]:
                            if app_content.exact_stills(comparison["visualChecks"])[k]:
                                continue
                        if encoded(a) != encoded(b):
                            gaps.append(dict(id=cid, channel=k, expected=a, actual=b,
                                             source=c["anchor"], target=target["anchors"][cid]))
                series.append(goal_reports)
                failure_recovery.update_calls(open_calls, gaps, verified_calls, tracked)
                if "compare" in cfg["plugins"]:
                    # A media comparator can replace byte equality only for media without an explicit oracle.
                    media = observation_sources.MEDIA_FILES
                    by_id = {c["id"]: c for c in cases}
                    gaps = [g for g in gaps if g["channel"] not in media or
                            g["channel"] in by_id[g["id"]]["expected"]]
                    token = uuid.uuid4().hex
                    captures = {cid: {side: {k: rows[cid][k] for k in case["channels"] if k in media}
                                      for side, rows in (("source", baseline), ("target", observed))}
                                for cid, case in by_id.items() if media.intersection(case["channels"])}
                    try:
                        comparison = hook("compare", folder / "compare", baseline=baseline, observed=observed,
                                          verificationId=token, captures=captures, **({"captureSpaces": spaces} if spaces else {}),
                                          sourceEvidence=str(out / "baseline/source"), targetEvidence=str(folder / "target"))
                        decisions = evidence.media_decisions(comparison, token, captures, samples=video_samples, spaces=spaces)
                    except _RUN_ERRORS as exc:
                        route = _error_route(exc)
                        partial = [*sample_gaps, deepcopy(gaps)] if sample_gaps else []
                        record_samples(attempt_folder, series, False)
                        if partial:
                            gaps = metric_repairs.repeated_gaps(partial, goal_reports)
                        record_defects(attempt_folder, gaps, target, links)
                        return finish("BLOCKED", route=route, reason=str(exc),
                                      issues=_interrupted_comparison(cases, gaps, route))
                    for d in decisions:
                        if d["status"] == "FAIL":
                            # A media verdict cannot reclassify its own failure as an audit request.
                            gaps.append({k: v for k, v in d.items() if k != "category"})
                if evaluator:
                    unchanged()
                    for case in cases:
                        cid = case["id"]
                        if cid not in evaluator["cases"]:
                            continue
                        pair = captures_by_case[cid]
                        directory = folder / "evaluation" / cid
                        item = evaluation.evaluate(
                            evaluator, directory, case, {s: p[0] for s, p in pair.items()},
                            {s: p[1] for s, p in pair.items()}, bindings={s: p[2] for s, p in pair.items()},
                            context=dict(attempt=attempt, final=True, sampleIndex=index + 1, requiredSamples=repeats,
                                         targetCode=gov.digest({f: after[f] for f in mapping[cid]})))
                        external_samples.append(item)
                        if evaluator["mode"] == "optimize" and item.get("proof"):
                            freeze_folder(directory)
                    unchanged()
                    need(manifest(trees["target"]) == after, "target changed during evaluation")
                try:
                    receipt, gaps = workflow.compare(required, baseline, observed, gaps, attempt,
                                                     index + 1, repeats, after, goal_reports, signals)
                except _RUN_ERRORS as exc:
                    route = "ENVIRONMENT" if isinstance(exc, (workflow.Unavailable, OSError)) else "REVIEW"
                    record_evaluation()
                    record_samples(attempt_folder, series, False)
                    if sample_gaps:
                        gaps = metric_repairs.repeated_gaps([*sample_gaps, gaps], goal_reports)
                    gaps.extend(evaluation_feedback.repairs(evaluation_round))
                    record_defects(attempt_folder, gaps, target, links)
                    missing = {c["id"]: dict(requiredEvaluation=dict(status="BLOCKED")) for c in cases}
                    return finish("BLOCKED", route=route, reason=str(exc), attempts=attempt,
                                  issues=_partial_findings(missing, gaps, route), gaps=gaps)
                save_evidence(folder / "workflow-feedback.json", receipt)
                workflow_samples.append(receipt)
                if repeats > 1 and (signals or evaluator and evaluator["mode"] == "optimize"):
                    # Finish the same-build series after measured differences. Keep every failure,
                    # including those seen only before an otherwise successful last observation.
                    if gaps:
                        save_evidence(folder / "sample-gaps.json", gaps)
                    sample_gaps.append(deepcopy(gaps))
                elif gaps:
                    break
            folder = attempt_folder
            record_evaluation()
            record_samples(folder, series, not any(sample_gaps) and not gaps)
            if sample_gaps:
                gaps = metric_repairs.repeated_gaps(sample_gaps, goal_reports)
            if checks:
                unavailable = {}
                actual = target_regression.measure(existing, trees["target"], base, writes=after,
                                                   baseline=target_before, unavailable=unavailable)
                save_evidence(folder / "target-regression.json", actual)
                for key in target_regression.failures(target_before, actual):
                    for cid in target_regression.owners(checks[key], mapping):
                        gaps.append(dict(id=cid, channel="targetRegression", reason="target regression: " + key,
                                         actual=key))
                if unavailable:
                    blocked = {cid: dict(targetRegression=dict(status="BLOCKED"))
                               for key in unavailable for cid in target_regression.owners(checks[key], mapping)}
                    route = _error_route(next(iter(unavailable.values())))
                    record_defects(folder, gaps, target, links)
                    return finish("BLOCKED", route=route, attempts=attempt, changed=changed,
                                  reason="target regression unavailable: " + ", ".join(unavailable),
                                  issues=_partial_findings(blocked, gaps, route))
            impact = entry_inventory.impact(existing, trees["target"], changed)
            for key, name in target_regression.uncovered(existing, changed, checks, impact).items():
                for cid in target_regression.owners({"files": [name]}, mapping):
                    gaps.append(dict(id=cid, channel="targetRegression",
                                     reason="unverified target capability: " + key, actual=key))
            record_effects()
            for cid, decision in effect_round.items():
                if decision["decision"] in ("RECHECK_SOURCE", "RECHECK_EXECUTION"):
                    gaps.append(dict(id=cid, channel="effectReview", actual=decision["decision"],
                                     route="SOURCE" if decision["decision"] == "RECHECK_SOURCE" else "REVIEW"))
            next_ledger = ledger.copy()
            audited = not gaps
            if audited:
                workflow.verify(required, workflow_samples, set(baseline), attempt, repeats,
                                candidate=after, baseline=baseline)
                need(evidence.source_report(cfg, base, cases) == coverage, "changed source coverage")
                review = {"builds": delivery} if delivery else {}
                if tracker.enabled:
                    report = write_report(folder / "coverage-review.json", tracker.report(set()))
                    if report:
                        review["runtimeCoverage"] = str(report)
                        frozen[str(report)] = gov.sha(report)
                if trace:
                    review["implementationTrace"] = str(trace)
                if checks:
                    review["targetRegression"] = dict(before=target_before, after=actual)
                review.update(audit_findings.context(ledger))
                audit = hook("audit", folder / "audit", changed=changed, mapping=mapping,
                             sourceCoverage=str(out / "source-coverage.json") if coverage else None,
                             observations=observed, anchors=target["anchors"], **review)
                if delivery:
                    build_groups.confirm(audit, delivery, "audited")
                need(audit.get("reviewed") and set(audit["reviewed"]) == set(mapping)
                     and case_quality.has_evidence(audit.get("evidence"))
                     and isinstance(audit["findings"], list), "audit incomplete")
                gaps.extend(audit_findings.single(next_ledger, audit, attempt, samples, mapping, after,
                                                   observed, freeze=freeze_digest))
            # Keep the native audit and sampling independent, then apply only explicit extra goals.
            gaps.extend(evaluation_feedback.repairs(evaluation_round))

            # All cases were rerun against the same frozen inputs. A different input
            # returns BLOCKED above, before it can retire any outstanding sample.
            comparison_round, repair_tasks = record_defects(folder, gaps, target, links)
            if terminal_review:
                # A restored workspace is not delivery evidence. Never let its results retire
                # the rejected candidate's mandatory review or trigger another proposal.
                unchanged()
                scenario_rounds.append(comparison_round)
                need(gov.digest(after) == terminal_review["restored"], "changed replay parent")
                terminal_review.update(replayAttempt=attempt, replaySamples=len(workflow_samples),
                                       replayCandidate=gov.digest(after))
                return finish("BLOCKED", attempts=attempt, route="REVIEW",
                              reason="restored parent replayed; rejected candidate still requires review",
                              issues=terminal_review["issues"] + (evaluation_round or {}).get("issues", []),
                              gaps=gaps)
            if any(r["decision"] in state_effects.REVIEW for r in effect_round.values()):
                scenario_rounds.append(comparison_round)
                return finish("NEEDS_REPLAN", attempts=attempt, gaps=gaps, effectDecisions=effect_round)
            if edit:
                feedback = preview_control.feedback(edit, goal_reports, builds.get((edit["caseId"], "target")),
                                                    evaluation_round, history=scenario_rounds)
                save_evidence(folder / "metric-feedback.json", feedback)
            if evaluation_round and evaluation_round["route"] not in (None, "IMPLEMENTATION"):
                unchanged()
                outcome = candidate_repair.review_replay(
                    evaluation_round, gaps, len(workflow_samples), repeats,
                    recovery.get("remaining", cfg["maxAttempts"]) - attempt)
                if strategies and candidates.pending and outcome:
                    candidates.pending["outcome"] = outcome
                    candidates.restore()
                    mapping = prior_mapping
                    terminal_review = dict(rejectedAttempt=attempt, outcome=outcome,
                                           issues=evaluation_round["issues"], trend=evaluation_round["trend"],
                                           restored=candidates.events[-1]["prior"])
                    candidates.replay = dict(candidate=terminal_review["restored"], **{"from":folder.name})
                    scenario_rounds.append(comparison_round)
                    continue
                return finish("BLOCKED", attempts=attempt, route=evaluation_round["route"],
                              reason="required evaluation needs evidence or review",
                              issues=evaluation_round["issues"], gaps=gaps)
            options = candidate_repair.plan(gaps, repair_tasks)
            if proposals:
                options = candidate_set.authorize(options, repair_tasks, policy, trees["target"],
                                                  (project or {}).get("target", {}).get("protected", []))
            if gaps:
                save_evidence(folder / "repair-plan.json", options)
            failed = {g["id"] for g in gaps}
            pending = {cid: dict(inputSha256=samples[cid], firstFailure=pending.get(cid, {}).get(
                "firstFailure", attempt), attempts=pending.get(cid, {}).get("attempts", 0) + 1,
                channels=sorted({g["channel"] for g in gaps if g["id"] == cid}))
                       for cid in sorted(failed)}
            save_evidence(folder / "replays.json", pending)
            if gaps:
                if tracker.enabled:
                    published = write_report(diagnostic, tracker.report(set()))
                    if published:
                        frozen[str(published)] = gov.sha(published)
                diagnosis = {"affected":sorted({g["id"] for g in gaps}),
                             "channels":sorted({g["channel"] for g in gaps})}
                if "diagnose" in cfg["plugins"]:
                    diagnosis.update(hook("diagnose", folder / "diagnose", gaps=gaps, mapping=mapping,
                                          repairTasks=repair_tasks))
                # Diagnosis is advisory. Hand the next generator only controller-owned decisions.
                diagnosis["requiredEvaluation"] = [r["reply"]["result"]["rows"] for r in workflow_samples]
                diagnosis["repairPlan"] = options
                if effect_round:
                    diagnosis["effectDecisions"] = effect_round
                diagnosis["pendingReplays"] = pending
                save_evidence(folder / "diagnosis.json", diagnosis)
            unchanged()
            need(manifest(trees["target"]) == after, "target changed outside generation")
            # New findings survive concurrent evaluation failures. A closure is valid
            # only for the build that can actually be handed off.
            if audited and next_ledger and (audit["findings"] or not gaps):
                save_evidence(folder / "audit-findings.json", next_ledger)
                ledger = next_ledger
            if feedback and feedback["regressions"]:
                scenario_rounds.append(comparison_round)
                return finish("NEEDS_REPLAN", attempts=attempt, gaps=gaps, regressions=feedback["regressions"])
            if proposals:
                budget.check()
            if proposals and gaps and not candidates.consider(gaps, evaluation_round, builds, goal_reports, effect_round):
                scenario_rounds.append(comparison_round)
                if ((candidates.alternatives or strategies and candidates.pending.get("outcome") != "unverified") and attempt+2 <= recovery.get("remaining", cfg["maxAttempts"])
                        and all(g["route"] == "IMPLEMENTATION" for g in gaps)):
                    candidates.restore()
                    if strategies:
                        # Replan from the observed failure and remeasured parent; stale alternatives cannot drive a new edit.
                        candidates.alternatives = []
                    mapping = prior_mapping
                    candidates.replay = dict(candidate=candidates.events[-1]["prior"], **{"from": folder.name})
                    continue
                return finish("NEEDS_REPLAN", attempts=attempt, gaps=gaps, reason="proposal stalled or regressed")
            if not replaying:
                candidates.alternatives = []
            prior_reports = goal_reports
            if not gaps:
                if project:
                    scope_audit.verify(cfg, base, project)
                repair_context.reconcile(cases, comparison_round, event_repairs, accepted=True)
                need(not metric_closure.incomplete(cases, comparison_round), "incomplete final metric evidence")
            scenario_rounds.append(comparison_round)
            if not gaps:
                if proposals and not candidates.consider(gaps, evaluation_round, builds, goal_reports, effect_round):
                    return finish("NEEDS_REPLAN", attempts=attempt, reason="unverified candidate build")
                return finish("PASS", attempts=attempt, caseCount=len(cases), changed=changed)
            interrupt = audit_findings.interrupt(gaps)
            if interrupt:
                return finish(interrupt, attempts=attempt, gaps=gaps)
            if any(repair_context.needs_diagnosis(row)
                   for row in comparison_round["outcomes"].values()):
                return finish("NEEDS_REPLAN", attempts=attempt, gaps=gaps)
            signature = failure_recovery.signature(gaps)
            improved_timing = all(g["channel"] in effect_round.get(g["id"], {}).get("timingImproved", ())
                                  for g in gaps)
            if signature in prior and not improved_timing and not replaying:
                return finish("NEEDS_REPLAN", attempts=attempt, gaps=gaps)
            prior.add(signature)
        return finish("NEEDS_REPLAN", attempts=attempt, gaps=gaps)
    except candidate_set.Exhausted as exc:
        return finish("NEEDS_REPLAN", attempts=attempt, reason="search budget exhausted: " + str(exc))
    except metric_coverage.CoverageGap as exc:
        return finish("BLOCKED", route="REVIEW", reason=str(exc), sourceMetricGaps=exc.gaps)
    except live_capture.Unsettled as exc:
        return finish("BLOCKED", route=_error_route(exc), reason=str(exc), captureWindow=exc.details)
    except IncompleteObservation as exc:
        return finish("BLOCKED", reason=str(exc), **exc.details)
    except observation_sources.Conflict as exc:
        return finish("BLOCKED", reason=str(exc), route="REVIEW", issues=exc.issues)
    except BrowserUnavailable as exc:
        finish("BROWSER_UNAVAILABLE", reason=str(exc))
        raise
    except KeyboardInterrupt:
        return finish("BLOCKED", reason="interrupted before verification completed")
    except _RUN_ERRORS as exc:
        route = _error_route(exc)
        return finish("BLOCKED", route=route, reason=str(exc))


def discovery_blockers(project):
    """Target decisions are still required for migration, but not for a source-only sample."""
    return [row for row in project["issues"] if row not in project["target"]["issues"]
            and not (row.get("reason") == "incomplete-case" and row.get("fields") == ["expected.logic"])]


def discovery_draft(out, cfg, project, cases, baseline):
    """Produce reviewable priors. Never create a delivery, freeze or substitute target values."""
    rows, proposals = [], []
    for case in cases:
        cid = case["id"]
        actual = baseline[cid]["logic"]
        need(actual is not None, "no source logic observation: " + cid)
        if "logic" not in case["expected"]:
            rows.append(dict(id=cid, kind="source-run", field="expected:logic", caseId=cid,
                             executed=True, value=actual, sourceSha256=gov.digest(project["sources"]),
                             sampleSha256=risk_scenarios.sample(case),
                             inputSha256=gov.digest(case["input"]), actionsSha256=gov.digest(case["actions"]),
                             evidence=dict(observationSha256=gov.digest(baseline[cid]))))
            case = dict(case, expected=dict(case["expected"], logic=actual),
                        assertionBasis={**case.get("assertionBasis", {}), "expected:logic": dict(
                            kind="source-run", ref="source-assertions.json#" + cid)})
        proposals.append(case)
    save(out / "source-assertions.json", dict(assertions=rows))
    save(out / "cases.json", proposals)
    trace = {c["id"]: dict(project["trace"][c["id"]], caseSha256=gov.digest(c)) for c in proposals}
    draft = dict(project, status="REVIEW", issues=project["target"]["issues"], trace=trace)
    save(out / "planning.json", draft)
    openspec(out, dict(cfg, _planning=draft), proposals, None)
    result = dict(status="DRAFT", proposedCaseIds=[r["id"] for r in rows], actions=["REVIEW", "RETEST"])
    save(out / "result.json", result)
    return result


def explore(path, out):
    cfg = gov.read(path)
    need("planning" in cfg, "explore requires planning")
    out = out.resolve()
    if "sourceBaseline" in cfg["planning"]:
        import slice_planning
        pinned = {str(path): gov.sha(path)}
        project, cases, route, _ = planning.build(cfg, path.parent, pinned)
        need(cases and not discovery_blockers(project), "resolve planning conflicts first")
        for root in [path.parent] + [(path.parent / cfg[s]["root"]).resolve() for s in ("source", "target")]:
            need(out != root and root not in out.parents, "output must be outside input trees")
        out.mkdir(parents=True, exist_ok=False)
        router.materialize(route, {"timeoutSeconds": 60, **cfg}, path.parent, out, pinned, source_only=True)
        probes = capability_plan.probe(cfg, cases, path.parent, pinned, source_only=True, route=route)
        if probes:
            route["executionReceipts"] = probes
            save(out / "execution-receipts.json", probes)
        baseline = slice_planning.explore_source(path.parent, out, cfg, project, cases, route=route)
        need(all(gov.sha(Path(name)) == stamp for name, stamp in pinned.items()),
             "source discovery input changed")
        for side in ("source", "target"):
            cfg[side].setdefault("framework", route["artifactPair"][side])
        cfg.setdefault("scope", "待核对迁移范围")
        cfg.setdefault("design", "待核对双端约束")
        return discovery_draft(out, cfg, project, cases, baseline)
    cfg, cases, pinned = read_profile(path, exploring=True)
    cfg["_route"]["runRoot"] = str(out)
    return run_with_fallback(path, out, cfg, cases, pinned, exploring=True)


def preview_plan(path, out):
    cfg = gov.read(path)
    cfg.setdefault("planning", {})
    project, cases, route, _ = planning.build(cfg, path.parent, {})
    inventory = cases + project["drafts"]
    if out:
        out = out.resolve()
        for root in [path.parent] + [(path.parent / cfg[s]["root"]).resolve() for s in ("source", "target")]:
            need(out != root and root not in out.parents, "output must be outside input trees")
        out.mkdir(parents=True, exist_ok=False)
        save(out / "planning.json", project)
        save(out / "cases.json", inventory)
        if inventory:
            cfg.setdefault("scope", "待核对迁移范围")
            cfg.setdefault("design", "待核对双端约束")
            for side in ("source", "target"):
                cfg[side].setdefault("framework", route["artifactPair"][side])
            openspec(out, dict(cfg, _planning=project), inventory, None)
    return dict(project, cases=cases, artifactPair=route["artifactPair"])


def main():
    if sys.argv[1:2] == ["event-path"]:
        import event_path
        parser = argparse.ArgumentParser(description="从源端实际事件与 DOM 帧生成路径草案")
        parser.add_argument("record", type=Path)
        parser.add_argument("--plan", type=Path, help="冻结分片计划或用例数组")
        parser.add_argument("--coverage", type=Path, help="源端事实与归属报告")
        args = parser.parse_args(sys.argv[2:])
        if args.coverage and not args.plan:
            parser.error("--coverage requires --plan")
        draft = event_path.draft(gov.read(args.record), plan=gov.strict_json(args.plan.read_bytes()) if args.plan else None,
                                 coverage=gov.read(args.coverage) if args.coverage else None)
        print(json.dumps(draft, ensure_ascii=False, indent=2))
        return 0
    if sys.argv[1:2] == ["assess"]:
        import assessment
        return assessment.main(sys.argv[2:])
    if sys.argv[1:2] == ["delivery-review"]:
        return delivery_review.main(sys.argv[2:])
    if sys.argv[1:2] == ["slices"]:
        import migration_loop
        return migration_loop.main(sys.argv[2:])
    parser = argparse.ArgumentParser(description=__doc__, epilog="分片迁移入口 x2x.py slices --profile PROFILE COMMAND，详见 slices --help。事件路径草案使用 x2x.py event-path RECORD。")
    parser.add_argument("mode", choices=["route","check","run","coverage","preflight","plan","explore"])
    parser.add_argument("profile", type=Path)
    coverage_mode = parser.add_mutually_exclusive_group()
    coverage_mode.add_argument("--discover", action="store_true", help="仅列出源码事实与待补场景")
    coverage_mode.add_argument("--plan", type=Path, help="按指定分片计划预检或对账")
    parser.add_argument("--query", default="", help="仅在 route 时追加的检索主题")
    parser.add_argument("--approve-scope", help="仅在复核范围差量后填写对应 approvalSha256")
    parser.add_argument("--recovery-strategy", help="失败复测所采用的新修复策略")
    parser.add_argument("--from-assessment", type=Path, help="从上轮评估启动独立复测")
    output = parser.add_mutually_exclusive_group()
    output.add_argument("--out", type=Path, help="本次运行新目录的完整路径")
    output.add_argument("--workspace", type=Path, help="按双端方向分组，为本次运行创建独立目录")
    parser.add_argument("--install-from", type=Path, help="仅供 route 使用的单个缺失技能解包目录")
    parser.add_argument("--approve-install", metavar="SKILL", help="本次已获明确安装授权的技能名称")
    args = parser.parse_args()
    if args.recovery_strategy is not None and not args.from_assessment:
        parser.error("--recovery-strategy requires --from-assessment")
    if args.approve_scope is not None and not args.from_assessment:
        parser.error("--approve-scope requires --from-assessment")
    if args.from_assessment and args.mode != "run":
        parser.error("--from-assessment requires run")
    if args.install_from and args.mode != "route":
        parser.error("installation is only available during route")
    if args.approve_install and not args.install_from:
        parser.error("--approve-install requires --install-from")
    path = args.profile.resolve()
    if args.query and args.mode != "route":
        parser.error("--query is only valid for route")
    if args.discover and args.mode != "coverage":
        parser.error("--discover requires coverage")
    if args.plan and args.mode not in ("coverage", "preflight"):
        parser.error("--plan requires coverage or preflight")
    if args.mode == "explore":
        if not args.out:
            parser.error("explore requires --out")
        result = explore(path, args.out)
        print(json.dumps(result, ensure_ascii=False, indent=2))
        return 0 if result["status"] == "DRAFT" else 2
    if args.mode == "plan":
        if args.workspace:
            parser.error("use --out for optional planning drafts")
        result = preview_plan(path, args.out)
        print(json.dumps(result, ensure_ascii=False, indent=2))
        return 0 if result["status"] == "PLANNED" else 2
    if args.mode == "preflight":
        cfg = gov.read(path)
        project, route = {}, None
        if args.plan:
            document = gov.read(args.plan)
            cases, project = document["paths"], document.get("planning", {})
            from slice_context import Context
            root = Context(path).root
        else:
            if "planning" in cfg:
                project, cases, route, _ = planning.build(cfg, path.parent, {})
                if project["issues"]:
                    print(json.dumps(planning.blocker(cfg, project), ensure_ascii=False, indent=2))
                    return 2
            else:
                cases = read_cases(cfg, path.parent)
            root = path.parent
        routing = cfg.get("routing", {})
        if any(isinstance(c, dict) and "adapter" in c for c in routing.get("executionChecks", [])):
            cfg["_route"] = route or router.resolve(cfg, cases, path.parent, {})
        elif routing.get("domKnowledge"):
            cfg["_route"] = project if project.get("domKnowledge") else router.resolve(cfg, cases, path.parent, {})
        result = evidence.preflight(cases, cfg, root, single=not args.plan)
        try:
            result["requiredEvaluation"] = workflow.prepare(cfg, cases, path.parent, single=not args.plan)
        except _RUN_ERRORS as exc:
            result["issues"].append(dict(route="ENVIRONMENT", reason=str(exc)))
        for spec in cases:
            application_probe.preflight(spec, cfg, path.parent)
        evaluator = evaluation.preflight(cfg.get("policy", {}), cases, path.parent, routing=routing,
                                         single=not args.plan)
        if evaluator:
            result["evaluation"] = evaluator
            if evaluator["mode"] == "optimize" and evaluator.get("error"):
                result["issues"].append(dict(route=evaluator["errorRoute"], reason=evaluator["error"]))
        result.update({k: project[k] for k in ("scopeStatus", "entryCandidates", "incompleteInventories",
                                              "factChecks") if k in project})
        print(json.dumps(result, ensure_ascii=False, indent=2))
        return 2 if result["issues"] else 0
    if args.mode == "coverage":
        cfg = gov.read(path)
        need("sourceCoverage" in cfg, "missing sourceCoverage")
        if "planning" in cfg and not args.discover and not args.plan:
            _, _, result = planning.source_inventory(cfg, path.parent, {})
        else:
            owners = None
            if not args.discover:
                owners = gov.read(args.plan)["tasks"] if args.plan else read_cases(cfg, path.parent)
            result = evidence.source_report(cfg, path.parent, owners)
        print(json.dumps(result, ensure_ascii=False, indent=2))
        return 0 if args.discover or result["status"] == "ACCOUNTED" else 2
    if args.mode == "route":
        cfg = gov.read(path)
        def preview():
            if "planning" in cfg:
                return dict(status="READY", **planning.preview_route(cfg, path.parent, router.values(args.query)))
            cases = cfg.get("scenarios", [])
            for item in cfg.get("inputs", []):
                if item["kind"] == "cases":
                    cases = json.loads((path.parent / item["path"]).read_bytes())
            return dict(status="READY", **router.resolve(cfg, cases, path.parent, {}, query=args.query))

        try:
            result = preview()
        except skill_paths.NeedsInstall as exc:
            if not args.install_from:
                raise
            requests = exc.result["missingSkills"]
            name = args.approve_install or args.install_from.name
            request = next((r for r in requests if r["skill"] == name), None)
            if not request:
                raise ValueError("installation must name a missing skill")
            if not skill_paths.install(request, args.install_from, args.approve_install):
                raise
            result = preview()
    elif args.mode == "check":
        cfg, cases, pinned = read_profile(path)
        if cfg.get("_planning", {}).get("issues"):
            print(json.dumps(planning.blocker(cfg, cfg["_planning"]), ensure_ascii=False, indent=2))
            return 2
        try:
            required = workflow.prepare(cfg, cases, path.parent)
        except _RUN_ERRORS as exc:
            print(json.dumps(dict(status="BLOCKED", route="ENVIRONMENT", reason=str(exc))))
            return 2
        result = dict(status="READY", requiredEvaluation=required, cases=len(cases), pinnedFiles=len(pinned), route=cfg["_route"], hooks=sorted(cfg["plugins"]))
        if "_planning" in cfg:
            result["planning"] = cfg["_planning"]
        checks = cfg["_preflight"]
        if checks.get("executionChecks") or checks["samples"] or checks["pending"] or checks["issues"] or checks["caseWarnings"]:
            result["preflight"] = checks
            if checks["issues"]:
                result["status"] = "BLOCKED"
        if cfg["_coverage"] is not None:
            result["sourceCoverage"] = cfg["_coverage"]["summary"]
            if cfg["_coverage"]["status"] != "ACCOUNTED":
                result.update(status="BLOCKED", gaps=cfg["_coverage"]["gaps"])
    else:
        if not args.out and not args.workspace:
            parser.error("run needs --workspace or a new --out directory")
        result = execute(path, args.out.resolve() if args.out else None, workspace=args.workspace,
                         from_assessment=args.from_assessment, approve_scope=args.approve_scope,
                         recovery_strategy=args.recovery_strategy)
    print(json.dumps(result, ensure_ascii=False, indent=2))
    return 0 if result["status"] in ("PASS","READY") else 2


if __name__ == "__main__":
    try:
        sys.exit(main())
    except skill_paths.NeedsInstall as exc:
        print(json.dumps(exc.result, ensure_ascii=False, indent=2))
        sys.exit(3)
    except (ValueError, KeyError, TypeError, AttributeError, OSError) as exc:
        print("x2x:", exc, file=sys.stderr)
        sys.exit(2)
