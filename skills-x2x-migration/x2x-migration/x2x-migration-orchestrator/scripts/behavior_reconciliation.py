"""Join validated source events with reviewed facts and migration work. No acceptance credit."""
from action_evidence import dispatch_requirements
import governance as gov
from migration_geometry import matches_viewport
import runtime_inventory
import source_plan
import scenario_inputs
from interaction_coverage import ACTION_FLAGS


def _actions(case):
    return [{k: v for k, v in action.items() if k != "factRef"} if isinstance(action, dict) else action
            for action in case.get("actions", [])]


def _checks(case):
    """Ignore labels and target conventions. Preserve step order and source assertions."""
    checks = case.get("actionChecks", [])
    steps = {s["id"]: i for i, s in enumerate(checks)}
    result = []
    for check in checks:
        fields = sorted(gov.digest({k: v for k, v in field.items() if k != "target"})
                        for field in check["after"].values())
        links = sorted(gov.digest({k: v for k, v in link.items() if k != "target"})
                       for link in check.get("effectLinks", []))
        result.append([dispatch_requirements(check, "source"), fields, links, check.get("event")])
    behavior = case.get("behaviorEvidence", {}).copy()
    if "windows" in behavior:
        behavior["windows"] = [dict(w, stepId=steps[w["stepId"]]) for w in behavior["windows"]]
    return gov.digest([result, behavior])


def impact(tasks, owners, acceptances, project):
    """Include downstream work even when several acceptance items share a slice."""
    selected = {t["id"] for t in tasks if t["id"] in owners or t["acceptanceId"] in acceptances}
    upstream = source_plan.dependencies(project) if project else {}
    while True:
        cases = {t["acceptanceId"] for t in tasks if t["id"] in selected}
        more = {t["id"] for t in tasks if selected.intersection(t.get("dependsOn", []))
                or cases.intersection(upstream.get(t["acceptanceId"], ()))} - selected
        if not more:
            break
        selected.update(more)
    return dict(taskIds=sorted(selected), sliceIds=sorted({t["sliceId"] for t in tasks if t["id"] in selected}))


def _compatible(path, case, record, project):
    """A matching operation cannot replace a different frozen source context."""
    original = (project or {}).get("cases", {}).get(path.get("plannedCaseId"), {})
    for spec in (path, original):
        build = spec.get("inputBinding", {}).get("sourceBuildSha256")
        if build is not None and build != record["buildSha256"]:
            return False
        viewport = spec.get("viewport", spec.get("interactionCoverage", {}).get("viewport"))
        if viewport and not matches_viewport(viewport, case.get("interactionCoverage", {}).get("viewport")):
            return False
        if "when" in spec:
            scenario_inputs.conditions(spec)
        if "runtimeSession" in spec:
            session = spec["runtimeSession"]
            if record.get("entry") != session["entry"]["source"] or record.get("initialState") != session["initialState"]:
                return False
    return True


def reconcile(draft, record, plan, coverage):
    case, frames = draft["case"], record["frames"]
    paths = plan["paths"] if isinstance(plan, dict) else plan
    tasks = plan.get("tasks", []) if isinstance(plan, dict) else []
    project = plan.get("planning") if isinstance(plan, dict) else None
    gov.require(isinstance(paths, list) and len({p["id"] for p in paths}) == len(paths), "invalid path inventory")
    gov.require(isinstance(tasks, list) and len({t["id"] for t in tasks}) == len(tasks), "invalid task inventory")
    viewport = case.get("interactionCoverage", {}).get("viewport")
    entries, invalid = runtime_inventory.observe(runtime_inventory.fact_index(coverage), [], {}, viewport,
        [(i, frame["tree"]) for i, frame in enumerate(frames)], {})
    gov.require(not invalid, "invalid source control inventory")
    facts = coverage.get("facts", [])
    gov.require(len({f["id"] for f in facts}) == len(facts), "duplicate source facts")
    owners, bindings, used = set(), [], set()
    for i, action in enumerate(case["actions"]):
        refs = sorted(f["id"] for f in facts if f["kind"] == "interaction" and
                      f["receiver"] == action["target"] and f["action"] == action["type"])
        item = gov.digest(action["itemKey"]) if "itemKey" in action else None
        matches = [n for n, e in enumerate(entries) if e["frame"] == i and e["itemSha256"] == item
                   and e["capability"] in ACTION_FLAGS.get(action["type"], ())
                   and e["factRefs"] == refs and e["status"] == "undeclared"]
        unique = len(refs) == len(matches) == 1
        if unique:
            used.add(matches[0])
        groups = [coverage.get("mappings", {}).get(ref, []) for ref in refs]
        gov.require(all(isinstance(group, list) and all(isinstance(k, str) and k.strip() for k in group)
                        for group in groups), "invalid source fact owners")
        mapped = sorted({owner for group in groups for owner in group})
        owners.update(mapped)
        bindings.append(dict(step=case["actionChecks"][i]["id"], factRefs=refs, owners=mapped,
                             status="BOUND" if unique and mapped else "REVIEW"))
    same_path = [p for p in paths if gov.same(_actions(p), _actions(case))
                 and "input" in p and gov.same(p["input"], case["input"]) and p.get("stateId") == case.get("stateId")]
    equivalent = [p for p in same_path if _checks(p) == _checks(case)]
    acceptances = {p["acceptanceId"] for p in same_path if "acceptanceId" in p}

    def assigned(path):
        if not _compatible(path, case, record, project):
            return False
        ids = {path["id"]} if isinstance(plan, list) else {t["id"] for t in tasks if t["acceptanceId"] == path["acceptanceId"]}
        return all(b["status"] == "BOUND" and ids.intersection(b["owners"])
                   and action.get("factRef") == b["factRefs"][0]
                   for action, b in zip(path["actions"], bindings))

    matches = [p["id"] for p in equivalent if assigned(p)]
    action = "ADD_PATH" if not same_path else "STRENGTHEN" if not equivalent else "REVIEW_BINDING"
    if len(matches) == len(equivalent) == 1:
        action = "REPLAY"
    return dict(action=action, matchedPathIds=sorted(matches), relatedPathIds=sorted(p["id"] for p in same_path),
                steps=bindings, candidates=[e for i, e in enumerate(entries) if i not in used],
                planSha256=gov.digest(plan), coverageSha256=gov.digest(coverage), **impact(tasks, owners, acceptances, project))
