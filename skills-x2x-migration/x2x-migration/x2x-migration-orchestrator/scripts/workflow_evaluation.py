"""Issue and replay mandatory evaluator receipts. Only fingerprints leave the controller."""
import json
from pathlib import Path
import subprocess
import sys

import governance as gov
import observation_sources
import skill_paths
import state_effects
import workflow_contract as contract


class Unavailable(ValueError):
    """A provider outage must not be attributed to application code."""


def check(plan):
    adapter = Path(plan["adapter"])
    files = {adapter.parent.parent / "SKILL.md", adapter, adapter.with_name("workflow_contract.py"),
             adapter.with_name("metric_contract.py")}
    gov.require(adapter.name == "workflow_adapter.py" and adapter.parent.name == "scripts"
                and set(map(str, files)) == plan["files"].keys(), "incomplete required evaluator identity")
    for name, sha in plan["files"].items():
        file = Path(name)
        gov.require(file.resolve() == file and gov.sha(file) == sha, "changed required evaluator: " + name)


def invoke(plan, action, **payload):
    # Snapshot the exact wire payload. The controller reuses per-case dictionaries
    # when it acquires the next target sample, but previous receipts are immutable.
    encoded = json.dumps(dict(protocol=contract.PROTOCOL, action=action, **payload), allow_nan=False).encode()
    request = gov.strict_json(encoded)
    check(plan)
    try:
        proc = subprocess.run([sys.executable, "-I", "-B", plan["adapter"]],
                              input=encoded, capture_output=True, timeout=30)
    except subprocess.TimeoutExpired as exc:
        raise Unavailable("x2x-eval timeout") from exc
    check(plan)
    if proc.returncode:
        raise Unavailable("required x2x-eval failed")
    reply = gov.strict_json(proc.stdout)
    gov.require(gov.same(reply, contract.respond(request)), "inconsistent x2x-eval receipt")
    return dict(request=request, reply=reply)


def descriptor(spec, single, comparator=False):
    channels = spec.get("channels", [])
    media = observation_sources.MEDIA_FILES
    exact = observation_sources.value_channels(spec, single=True) if single or "plannedCaseId" in spec else []
    if single:
        import app_content
        import fidelity_checks
        cropped = fidelity_checks.still_channels(spec) if app_content.policy(spec) else ()
        exact.extend(k for k in channels if k in media and
                     (k in spec["expected"] or not comparator and k not in cropped))
    dimensions = ["functional"]
    declared = set(channels) | observation_sources.media_channels(spec)
    if media.intersection(declared) or "visualChecks" in spec:
        dimensions.append("ui")
    if "tree" in declared:
        dimensions.append("dom")
    if spec.get("actions") or any(k in spec for k in ("actionChecks", "behaviorEvidence", "interactionCoverage")):
        dimensions.append("path")
    import acceptance_goals
    import metric_policy
    goals = {}
    for g in spec.get("acceptanceGoals", []):
        goals[g["id"]] = dict(metric=g["metric"], dimension=g["dimension"], unit=acceptance_goals.unit(g),
                              operator=metric_policy.operator(g), threshold=g["threshold"])
        if "provider" in g:
            goals[g["id"]]["provider"] = gov.digest(g["provider"])
        if g["dimension"].lower() not in dimensions:
            dimensions.append(g["dimension"].lower())
    state_effects.validate(spec)
    if any(r["kind"] == "node" for r in spec.get("localEffects", [])) and "dom" not in dimensions:
        dimensions.append("dom")
    if (spec.get("localEffects") or spec.get("responseTiming")) and "path" not in dimensions:
        dimensions.append("path")
    return dict(id=spec["id"], signals=state_effects.obligations(spec), goals=goals, source=gov.digest(spec), exact=exact, dimensions=dimensions,
                basis="paired" if single or "input" in spec else "assertion")


def prepare(cfg, specs, base, *, single=True):
    files = {}
    info = skill_paths.locate(dict(skill="x2x-eval", index="scripts/workflow_adapter.py"),
                              cfg.get("routing", {}), base, files)
    gov.require(info, "required x2x-eval unavailable: run x2x-skills install")
    for name in ("workflow_contract.py", "metric_contract.py"):
        rules = skill_paths.asset(Path(info["root"]), "scripts/" + name)
        files[str(rules)] = gov.sha(rules)
        gov.require(files[str(rules)] == gov.sha(Path(__file__).with_name(name)),
                    "incompatible x2x-eval workflow contract")
    plan = dict(adapter=info["index"], files=files, comparator="compare" in cfg.get("plugins", {}))
    cases = [descriptor(spec, single, "compare" in cfg.get("plugins", {})) for spec in specs]
    plan["planning"] = invoke(plan, "plan", cases=cases)
    return plan


def pair(case, source, target, proof, route=None, codes=(), goals=None, index=0, failed=(), verified=None):
    def project(values):
        return {key: gov.digest(values[key]) for key in case["exact"]}
    readings = {}
    for key in case["goals"]:
        goal = (goals or {}).get(key, {})
        readings[key] = dict(value=goal["samples"][index] if "samples" in goal else goal.get("value"))
        if "ratioSamples" in goal:
            readings[key]["ratio"] = goal["ratioSamples"][index]
    return dict(failedChecks=list(failed), verifiedChecks=verified or {}, readings=readings,
                source=project(source), target=project(target), proof=gov.digest(proof),
                route=route, exitCodes=list(codes))


def assess(plan, pairs, attempt, sample, count, candidate, final=True):
    cases = [case for case in plan["planning"]["request"]["cases"] if case["id"] in pairs]
    context = dict(attempt=attempt, sample=sample, count=count, candidate=gov.digest(candidate), final=final,
                   plan=gov.digest(plan))
    return invoke(plan, "evaluate", cases=cases, pairs=pairs, context=context)


def compare(plan, baseline, observed, gaps, attempt, sample, count, candidate, reports, signals=None):
    pairs, differences = {}, {}
    for case in plan["planning"]["request"]["cases"]:
        cid = case["id"]
        # A trace can disagree on call order despite returning the expected channel value.
        differences[cid] = {key for key in case["exact"] if not gov.same(baseline[cid][key], observed[cid][key])}
        issues = [g for g in gaps if g["id"] == cid and g["channel"] not in differences[cid]]
        pairs[cid] = pair(case, baseline[cid], observed[cid], [baseline[cid], observed[cid], issues],
                          failed=[g["channel"] for g in issues], goals=reports.get(cid))
        if signals and cid in signals:
            pairs[cid]["signals"] = signals[cid]
            for key, stamp in signals[cid]["source"].get("media", {}).items():
                gov.require(baseline[cid][key] == stamp and observed[cid][key] == signals[cid]["target"]["media"][key],
                            "dynamic media changed after verification")
                if key not in case["exact"]:
                    failed = any(g["id"] == cid and g["channel"] == key for g in gaps)
                    pairs[cid]["verifiedChecks"][key] = "FAIL" if failed else "PASS"
    receipt = assess(plan, pairs, attempt, sample, count, candidate)
    # The independent verifier must agree before any repair can consume the evaluator's differences.
    for cid, row in receipt["reply"]["result"]["rows"].items():
        for key, phase in row["local"].items():
            detail = state_effects.detail(plan["planning"]["reply"]["result"][cid]["signals"], key, phase)
            gaps.append(dict(id=cid, actual=phase, reason="source effect mismatch", **detail))
        native = {g["channel"] for g in gaps if g["id"] == cid}
        if row["route"] and not any(g["id"] == cid for g in gaps):
            raise ValueError("incomplete or conflicting x2x-eval measurements: " + cid)
        if row["route"] == "SOURCE" and "source-review" in row["local"].values():
            gov.require(not row["repairChannels"] and differences[cid] == set(row["differences"])
                        and native == set(pairs[cid]["failedChecks"]) | set(row["local"]) | differences[cid],
                        "unreconciled source review")
            continue
        gov.require(differences[cid] == set(row["differences"]) and native == set(row["repairChannels"]), "x2x-eval/native mismatch: " + cid)
    # Resolve the scoped repair request back to trusted local evidence, never provider-supplied paths.
    decisions = receipt["reply"]["result"]["rows"]
    repairs = [dict(g, route=decisions[g["id"]]["route"]) for g in gaps
               if decisions[g["id"]]["route"] == "SOURCE" or g["channel"] in decisions[g["id"]]["repairChannels"]]
    gov.require(len(repairs) == len(gaps), "incomplete x2x-eval repair coverage")
    return receipt, repairs


def verify(plan, receipts, ids, attempt, count, *, candidate=None, baseline=None):
    check(plan)
    planning = plan["planning"]
    gov.require(planning["request"]["action"] == "plan" and gov.same(planning["reply"], contract.respond(planning["request"]))
                and len(receipts) == count and count > 0, "incomplete required evaluation")
    cases = [case for case in planning["request"]["cases"] if case["id"] in ids]
    gov.require(set(c["id"] for c in cases) == ids, "workflow case scope mismatch")
    signals = {}
    references = {}
    if baseline is not None:
        references = {c["id"]: {k: gov.digest(baseline[c["id"]][k]) for k in c["exact"]} for c in cases}
    for index, item in enumerate(receipts, 1):
        request, reply = item["request"], item["reply"]
        ctx = request["context"]
        for cid, pair_data in request["pairs"].items():
            source = pair_data.get("signals", {}).get("source", {})
            gov.require(gov.same(signals.setdefault(cid, source), source), "changed effect reference")
            gov.require(references.setdefault(cid, pair_data["source"]) == pair_data["source"],
                        "changed source in required evaluation")
        gov.require(gov.same(request["cases"], cases) and request["pairs"].keys() == ids
                    and ctx["plan"] == gov.digest(plan) and ctx["attempt"] == attempt and ctx["final"]
                    and ctx["sample"] == index and ctx["count"] == count
                    and (candidate is None or ctx["candidate"] == gov.digest(candidate))
                    and ctx["candidate"] == receipts[0]["request"]["context"]["candidate"]
                    and gov.same(reply, contract.respond(request)) and reply["result"]["accepted"],
                    "stale or failed required evaluation")
