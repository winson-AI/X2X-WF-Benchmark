"""Resolve additional metric measurements and freeze source obligations before target observations exist."""
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile

import eval_handoff
import evidence
import evaluation_projection as projection
import evaluation_coverage as coverage
import handoff_rules
import governance as gov
from governance import require
import metric_contract as metrics
import metric_plan
import skill_paths


def invoke(plan, cwd, *args):
    check_tool(plan)
    result = subprocess.run([*plan["command"], *map(str, args)], cwd=cwd, stdin=subprocess.DEVNULL,
                            stdout=subprocess.PIPE, stderr=subprocess.PIPE, timeout=plan["timeoutSeconds"],
                            env=dict(os.environ, PYTHONDONTWRITEBYTECODE="1"))
    require(result.returncode == 0, "evaluator failed (exit %d)" % result.returncode)
    check_tool(plan)
    return result.stdout


def check_tool(plan):
    for link, dest in plan.get("links", {}).items():
        require(str(Path(link).resolve()) == dest, "changed evaluator path")
    for path, fingerprint in plan["files"].items():
        require(gov.sha(Path(path)) == fingerprint, "changed evaluator: " + path)
    if plan.get("scripts"):
        require(_scripts_digest(Path(plan["scripts"])) == plan["capabilities"]["artifactSha256"],
                "changed evaluation implementation")


def _scripts_digest(root):
    return gov.digest({p.name: gov.sha(p) for p in root.glob("*.py")})


def _adapter(options, base, routing, plan):
    files = plan["files"]
    if "command" in options:
        args = options["command"]
        require("skill" not in options and isinstance(args, list) and args
                and all(isinstance(a, str) and a.strip() for a in args), "invalid evaluation command")
        cmd = [a.replace("{base}", str(base)).replace("{python}", sys.executable) for a in args]
    else:
        name = options.get("skill", "x2x-eval")
        info = skill_paths.locate(dict(skill=name, index="scripts/evaluation_adapter.py"), routing, base, files)
        require(info, "evaluation skill unavailable: " + name)
        cmd = [sys.executable, "-B", info["index"]]
    exe = shutil.which(cmd[0])
    require(exe, "evaluation executable unavailable")
    cmd[0] = os.path.abspath(exe)
    for arg in cmd:
        if os.path.isabs(arg) and Path(arg).is_file():
            resolved = Path(arg).resolve()
            if arg != str(resolved):
                plan.setdefault("links", {})[arg] = str(resolved)
            files[str(resolved)] = gov.sha(resolved)
    plan["command"] = cmd
    with tempfile.TemporaryDirectory() as tmp:
        caps = gov.strict_json(invoke(plan, tmp, "--describe"))
    require(isinstance(caps, dict) and caps.get("protocol") == eval_handoff.PROTOCOL
            and caps.get("diagnosticOnly") is True and caps.get("ready") is True,
            "incompatible or unavailable evaluator")
    for k in ("metrics", "channels"):
        require(isinstance(caps.get(k), list) and all(isinstance(v, str) and v for v in caps[k])
                and len(set(caps[k])) == len(caps[k]),
                "invalid evaluation capabilities")
    require("screenshot" in caps["channels"] and "pixelmatch.ratio" in caps["metrics"],
            "missing core evaluation capabilities")
    if "metricContractSha256" in caps:
        require(caps["metricContractSha256"] == metric_plan.contract_digest(), "incompatible metric contract")
    selectors = caps.get("metricSelectors", {})
    require(isinstance(selectors, dict) and all(isinstance(values, list) and all(
        isinstance(v, str) and v for v in values) and len(set(values)) == len(values)
        for values in selectors.values()), "invalid metric selector capabilities")
    unavailable = caps.get("unavailable", {})
    require(isinstance(unavailable, dict) and not set(caps["metrics"]).intersection(unavailable),
            "contradictory metric availability")
    require("captureReceipt" in caps["channels"] or plan["mode"] != "optimize",
            "missing execution receipt capability")
    plan["capabilities"] = caps
    modules = [Path(arg).resolve().parent for arg in cmd if Path(arg).name == "evaluation_adapter.py"]
    if "artifactSha256" in caps and modules:
        plan["scripts"] = str(modules[0])
        check_tool(plan)
        for script in modules[0].glob("*.py"):
            require(not script.is_symlink(), "symlink in evaluation modules")
            files[str(script)] = gov.sha(script)


def _scope(plan, specs, goals):
    require(isinstance(goals, list) and (goals or plan["mode"] != "optimize"),
            "optimize needs explicit evaluation goals")
    selected = {}
    require(len({spec["id"] for spec in specs}) == len(specs), "duplicate evaluation path")
    require(len({projection.state_name(spec) for spec in specs}) == len(specs), "ambiguous evaluation state")
    for goal in goals:
        require(isinstance(goal, dict) and isinstance(goal.get("caseId"), str)
                and "state" not in goal, "evaluation goal needs caseId")
        ids = [s["id"] for s in specs if goal["caseId"] in (s["id"], s.get("plannedCaseId"))]
        require(ids, "unplanned evaluation case: " + goal["caseId"])
        for cid in ids:
            selected.setdefault(cid, []).append({k: v for k, v in goal.items() if k != "caseId"})
    for spec in specs:
        cid = spec["id"]
        plan["coverage"][cid] = {}
        if goals and cid not in selected:
            plan["excluded"][cid] = "NO_EXPLICIT_GOAL"
            continue
        available = projection.native_channels(spec, single=plan["single"])
        if "screenshot" not in available and not goals:
            plan["excluded"][cid] = "NO_SCREENSHOT_CHANNEL"
            continue
        plan["cases"][cid] = selected.get(cid, [])
        if "screenshot" not in available:
            plan["unavailable"][cid] = "missing screenshot channel"


def _resolve(plan, spec, limits, requested, *, selectors=None):
    cid = spec["id"]
    raw = [{k: v for k, v in g.items() if k not in ("minImprovement", "id")} for g in requested]
    name = projection.state_name(spec)
    steps = [dict(stepId=key) for key in projection.step_ids(spec)]
    states = {name: dict(state=name, actionTimeline=dict(steps=steps))}
    explicit, projected, native_only = projection.obligations(spec, raw, capabilities=selectors,
                                                              single=plan["single"])
    required = metric_plan.resolve_rules(states, explicit, limits)
    if plan["mode"] == "optimize":
        require("input" in spec and all(evidence.requires_build(spec, side) for side in ("source", "target")),
                "evaluation requires build-bound source and target observations")
    rules = metric_plan.resolve_rules(states, projected, limits)
    require(len(required) == len(requested) and all(rules.get(k) == r for k, r in required.items()),
            "incomplete evaluation obligations")
    names, minima = {}, {}
    checks = plan["pageChecks"].get(cid, {})
    if cid in plan["pageChecks"]:
        handoff_rules.page_anchors(checks)
    coverage.plan_case(plan, cid, rules, required, [s["stepId"] for s in steps],
                       projection.native_channels(spec, single=plan["single"]),
                       native_only, checks)
    for goal, (key, rule) in zip(requested, required.items()):
        minimum = goal.get("minImprovement", 0)
        require(metrics.number(minimum) >= 0, "invalid minimum improvement")
        if plan["mode"] == "optimize":
            require(rule["role"] in ("goal", "joint"), "optimization goal requires a threshold")
        if "id" in goal:
            label = gov.text(goal["id"], "evaluation goal id")
            require(label not in names.values() and all(g["id"] != label for g in spec.get("acceptanceGoals", [])),
                    "ambiguous evaluation goal id")
            names[key] = label
        minima[key] = minimum
    plan["obligations"][cid] = dict(goals=projected, required=minima, specSha256=gov.digest(spec),
                                    planned=sorted(rules), names=names)
    if checks:
        plan["obligations"][cid]["pageChecks"] = checks
    plan["cases"][cid] = raw


def preflight(policy, specs, base, pinned=None, *, routing=None, single=True):
    options = policy.get("evaluation", {})
    require(isinstance(options, dict), "invalid evaluation policy")
    mode = options.get("mode", "disabled")
    if mode == "disabled":
        return None
    require(mode in ("advisory", "optimize"), "invalid evaluation mode")
    plan = dict(mode=mode, single=single, cases={}, obligations={}, coverage={}, excluded={}, unavailable={}, files={},
                thresholds=options.get("thresholds", {}), timeoutSeconds=options.get("timeoutSeconds", 180))
    route = "TEST"
    try:
        dims = plan["requiredDimensions"] = options.get("requiredDimensions", [])
        checks = plan["pageChecks"] = options.get("pageChecks", {})
        require(isinstance(dims, list) and all(d in coverage.DIMENSIONS for d in dims)
                and len(set(dims)) == len(dims) and isinstance(checks, dict), "invalid evaluation coverage")
        require(options.keys() <= {"mode", "goals", "thresholds", "timeoutSeconds", "command", "skill",
                                   "requiredDimensions", "pageChecks"}
                and type(plan["timeoutSeconds"]) is int and 1 <= plan["timeoutSeconds"] <= 1800,
                "invalid evaluation options")
        limits = metric_plan.policy_limits(dict(thresholds=plan["thresholds"]))
        _scope(plan, specs, options.get("goals", []))
        require(checks.keys() <= plan["cases"].keys(), "page checks outside evaluation scope")
        if mode == "optimize":
            require(not dims or not plan["excluded"], "required dimensions missing for excluded cases")
        requested = dict(plan["cases"])
        for spec in specs:
            if spec["id"] in plan["cases"]:
                try:
                    _resolve(plan, spec, limits, requested[spec["id"]])
                except (ValueError, KeyError, TypeError, AttributeError) as exc:
                    plan["unavailable"][spec["id"]] = str(exc)
        if not plan["cases"]:
            return plan
        if mode == "optimize":
            require(not plan["unavailable"], "evaluation preflight: " + str(plan["unavailable"]))
        route = "ENVIRONMENT"
        _adapter(options, Path(base).resolve(), routing or {}, plan)
        caps = plan["capabilities"]
        selectors = caps.get("metricSelectors", {})
        for spec in specs:
            cid = spec["id"]
            if cid not in plan["obligations"]:
                continue
            # A native-only measurement remains enforced by the controller. Never
            # silently drop an explicit external goal on a less capable provider.
            if any(not g["required"] and not metric_plan.supports_selector(g, selectors)
                   for g in plan["coverage"][cid]["rules"].values()):
                _resolve(plan, spec, limits, requested[cid], selectors=selectors)
            missing = coverage.provider(plan["coverage"][cid], caps, checks.get(cid, {}))
            if missing:
                plan["unavailable"][cid] = "unavailable metrics: " + ", ".join(sorted(missing))
        if mode == "optimize":
            require(not plan["unavailable"], "evaluation preflight: " + str(plan["unavailable"]))
            if pinned is not None:
                pinned.update(plan["files"])
    except (ValueError, OSError, KeyError, TypeError, AttributeError, RuntimeError, subprocess.TimeoutExpired) as exc:
        plan.update(error=str(exc), errorRoute=route)
    return plan
