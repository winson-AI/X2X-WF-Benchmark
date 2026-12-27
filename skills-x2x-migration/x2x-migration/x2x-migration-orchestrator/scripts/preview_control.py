"""Opt-in single-artifact deployment and constrained metric-guided edits."""
from pathlib import Path

import governance as gov
import metric_history
import metric_policy
import stability


def validate(policy, cases, mode):
    sides = policy.get("traceBuilds", [])
    gov.require(isinstance(sides, list) and all(s in ("source", "target") for s in sides)
                and len(set(sides)) == len(sides), "invalid traced sides")
    for side in sides:
        gov.require(mode == "cli" and all("executionChecks" in c and side not in c.get("buildGroups", {})
                    for c in cases) and len({c["executionChecks"][side] for c in cases}) == 1,
                    "tracing requires one live device and one build per side")
    rules = policy.get("metricRepairs", [])
    gov.require(isinstance(rules, list) and (not rules or "target" in sides), "repairs require target trace")
    if not rules:
        return
    goals = {(c["id"], g["id"]) for c in cases for g in c.get("acceptanceGoals", [])}
    options = policy.get("evaluation", {})
    if isinstance(options, dict) and options.get("mode") == "optimize":
        gov.require(isinstance(options.get("goals"), list), "invalid evaluation goals")
        for g in options["goals"]:
            if not isinstance(g, dict) or "id" not in g:
                continue
            label = gov.text(g["id"], "evaluation goal id")
            for c in cases:
                if g.get("caseId") in (c["id"], c.get("plannedCaseId", c["id"])):
                    key = c["id"], label
                    gov.require(key not in goals, "ambiguous metric repair goal")
                    goals.add(key)
    seen = set()
    for rule in rules:
        gov.require(isinstance(rule, dict) and rule.keys() == {"caseId","goalId","file","before","after"},
                    "invalid metric repair")
        for k, v in rule.items():
            gov.text(v, k)
        name = Path(rule["file"])
        gov.require(name.parts and not name.is_absolute() and ".." not in name.parts
                    and name.as_posix() == rule["file"] and gov.digest(rule) not in seen,
                    "unsafe or duplicate metric repair")
        seen.add(gov.digest(rule))
        gov.require((rule["caseId"], rule["goalId"]) in goals and rule["before"] != rule["after"]
                    and not gov.is_control_path(rule["file"]), "unbound metric repair")


def _file(folder, ref):
    path = gov.artifact(folder, ref)
    gov.require(path.name not in {"request.json", "response.json", "stderr.log"}
                and path.stat().st_nlink == 1, "controller file or aliased proof")
    return path


def build(folder, request, response, previous=None):
    proof = response.get("buildProof")
    gov.require(isinstance(proof, dict) and gov.same(proof.get("request"), request), "wrong build inputs")
    for k in ("variant", "toolchain", "command", "application"):
        gov.text(proof.get(k), k)
    artifact = _file(folder, proof.get("artifact"))
    log = _file(folder, proof.get("log"))
    digest = proof["artifact"]["sha256"]
    gov.require(response.get("buildSha256") == digest and not artifact.samefile(log)
                and digest != proof["log"]["sha256"], "wrong build artifact")
    identity = {k:proof[k] for k in ("application", "variant", "toolchain", "command")}
    gov.require(previous is None or previous["identity"] == identity, "changed build conditions")
    return dict(identity=identity, application=proof["application"], buildSha256=digest, proofSha256=gov.digest(proof))


def deployed(folder, request, response):
    proof = response.get("deployment")
    gov.require(isinstance(proof, dict) and gov.same(proof.get("request"), request)
                and proof.get("installedSha256") == request["buildSha256"]
                and proof.get("foreground") == request["application"], "wrong deployed preview")
    log = _file(folder, proof.get("log"))
    gov.require(gov.sha(log) != request["buildSha256"], "deployment log is the artifact")


def _observations(task, goal, external):
    observations = task["observations"]
    samples = task.get("targetSamples")
    if samples is None:
        return observations
    gov.require(isinstance(samples, list) and samples, "missing repair samples")
    if external:
        index = goal.get("sampleIndex")
    else:
        values = metric_policy.readings(goal)
        index = max(range(len(values)), key=lambda i: metric_policy.worst_key(goal, values[i])) + 1
    gov.require(type(index) is int and 1 <= index <= len(samples) == goal.get("requiredSamples"),
                "incomplete repair sample series")
    ref = samples[index - 1]
    gov.require(type(ref.get("sampleIndex")) is int and ref["sampleIndex"] == index
                and ref["buildSha256"] == observations["target"]["buildSha256"]
                and gov.sha(Path(ref["path"])) == ref["sha256"]
                and (not external or ref["runId"] and ref["runId"] == goal["targetRun"]),
                "stale or mismatched repair sample")
    return dict(observations, target=ref)


def repair(root, rules, tasks, used):
    for index, rule in enumerate(rules):
        cid, gid, name = rule["caseId"], rule["goalId"], rule["file"]
        task = tasks.get(cid, {})
        goal = task.get("goals", {}).get(gid, {})
        external = task.get("evaluation", {}).get("goals", {}).get(gid)
        if external is not None:
            gov.require(not goal and external.get("required") is True and external.get("caseId") == cid
                        and external.get("goalId") == gid and external.get("route") == "IMPLEMENTATION"
                        and external.get("sourceValid") is True and external.get("change") in ("INITIAL", "IMPROVED")
                        and external.get("code") == gov.digest(task["targetFiles"])
                        and external.get("build") == task["observations"]["target"]["buildSha256"]
                        and type(external.get("requiredSamples")) is int
                        and external["requiredSamples"] == len(external.get("samples", [])) > 0,
                        "unverified evaluation repair")
            goal = external
        if index in used or goal.get("status") != "FAIL" or goal.get("value") is None:
            continue
        file = gov.local(root, name)
        gov.require(name in task["targetFiles"] and gov.sha(file) == task["targetFiles"][name],
                    "unmapped or stale repair target")
        text = file.read_bytes().decode()
        if rule["before"] not in text:
            continue
        gov.require(text.count(rule["before"]) == 1 and file.stat().st_nlink == 1, "ambiguous repair")
        observations = _observations(task, goal, external is not None)
        file.write_bytes(text.replace(rule["before"], rule["after"], 1).encode())
        used.add(index)
        return dict(caseId=cid, goalId=gid, rule=index, file=name, before=task["targetFiles"][name],
                    after=gov.sha(file), observations=observations, measurement=goal,
                    **({"evaluation": True} if external is not None else {}))
    return None


def _external_feedback(edit, summary, build):
    from evaluation_feedback import improvement
    cid, gid, old = edit["caseId"], edit["goalId"], edit["measurement"]
    current = (summary or {}).get("measured", {}).get(cid, {}).get(gid)
    complete = bool(current and summary.get("mode") == "optimize"
                    and current["id"] == old["id"] and current["basisSha256"] == old["basisSha256"]
                    and current["requiredSamples"] == old["requiredSamples"] and current.get("sourceValid")
                    and current["build"] == build and build and build != old["build"]
                    and current["code"] and current["code"] != old["code"])
    gain = improvement(old, current) if complete else None
    return dict(caseId=cid, goalId=gid, evaluation=True, buildSha256=build, measurement=current,
                improvement=float(gain) if complete else None, complete=complete,
                effective=complete and current["change"] in ("RESOLVED", "IMPROVED"))


def feedback(edit, reports, build, evaluation=None, *, history=()):
    """Report the local gain separately from the joint decision for this preview."""
    result = (_external_feedback(edit, evaluation, build) if edit.get("evaluation")
              else _native_feedback(edit, reports, build))
    losses = regressions(history, reports)
    if evaluation and evaluation["mode"] == "optimize":
        losses.extend(dict(caseId=t["caseId"], metric=t["metric"], selector=t["selector"])
                      for t in evaluation["trend"] if t["change"] == "REGRESSED")
        if evaluation["route"] not in (None, "IMPLEMENTATION") or evaluation["status"] in ("BLOCKED", "INCOMPLETE"):
            result.update(effective=False, reviewRoute=evaluation["route"])
    if losses:
        result["effective"] = False
    return dict(result, regressions=losses)


def _native_feedback(edit, reports, build):
    cid, gid = edit["caseId"], edit["goalId"]
    current = reports.get(cid, {}).get(gid)
    gov.require(current and build and build != edit["observations"]["target"]["buildSha256"],
                "repair requires a new measured preview")
    before = edit["measurement"]
    gov.require(metric_history.comparable(before, current)
                and before.get("requiredSamples") == current.get("requiredSamples"),
                "changed repair measurement basis")
    gain = (metric_policy.progress(before, metric_policy.reading(before), metric_policy.reading(current))
            if current.get("value") is not None else None)
    complete = stability.valid(current, current.get("requiredSamples", 1))
    met = metric_policy.passes(current, metric_policy.reading(current))
    improved = metric_policy.sufficient_gain(before, gain)

    return dict(caseId=cid, goalId=gid, buildSha256=build, measurement=current,
                improvement=float(gain) if gain is not None else None,
                complete=complete, effective=complete and (met or improved))


def regressions(history, reports):
    """A previously met threshold must remain met across all replayed cases."""
    losses = set()
    for batch in history:
        for cid, outcome in batch["outcomes"].items():
            for gid, old in outcome.get("goals", {}).items():
                goal = reports.get(cid, {}).get(gid, {})
                if old["status"] == "PASS" and goal.get("status") != "PASS":
                    losses.add((cid, gid, ""))
                peaks = stability.state_peaks(goal)
                for state, value in stability.state_peaks(old).items():
                    if metric_policy.passes(old, value) and not metric_policy.passes(old, peaks.get(state)):
                        losses.add((cid, gid, state))
    return [dict(caseId=c, goalId=g, **({"state": s} if s else {})) for c, g, s in sorted(losses)]
