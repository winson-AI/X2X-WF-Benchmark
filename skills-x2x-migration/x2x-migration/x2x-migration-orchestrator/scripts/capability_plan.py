"""Scope knowledge and run explicitly configured readiness checks outside acceptance."""
from pathlib import Path, PurePosixPath
from uuid import uuid4

import governance as gov
import case_quality
import project_probe
import adapter_knowledge
import app_content
import runtime_session


def names(items):
    gov.require(isinstance(items, list) and items and all(isinstance(s, str) and s.strip() == s and s
                for s in items) and len(set(items)) == len(items), "invalid capability or scope list")
    return sorted(items)


def scope(raw):
    gov.require(isinstance(raw, dict) and raw.keys() <= {"caseIds", "stateIds", "modules"}, "invalid knowledge scope")
    result = {k: names(v) for k, v in raw.items()}
    for prefix in result.get("modules", []):
        path = PurePosixPath(prefix)
        gov.require(not path.is_absolute() and ".." not in path.parts and path.parts, "invalid module prefix")
    return result


def applies(rule, spec):
    limits = rule.get("scope", {})
    for key, value in (("caseIds", spec.get("plannedCaseId", spec.get("id"))), ("stateIds", spec.get("stateId"))):
        if key in limits and value not in limits[key]:
            return False
    if "modules" in limits:
        file = (spec.get("anchor") or {}).get("file")
        if not isinstance(file, str) or not file:
            return False
        path = PurePosixPath(file)
        gov.require(not path.is_absolute() and ".." not in path.parts, "invalid module anchor")
        return any(PurePosixPath(prefix) in path.parents for prefix in limits["modules"])
    return True


def _binding(rule, route):
    side = rule["side"]
    gov.require(route and "ends" in route, "missing execution knowledge route")
    docs = [*route["documents"], *(dict(d, deferred=True) for d in route.get("pending", []) if d.get("sha256"))]
    return adapter_knowledge.bind(side, rule, docs, "execution")


def adapter_for(check, specs, route, *, preview=False):
    side = check["side"]
    binding = _binding(dict(check["binding"], side=side), route)
    selected = [s for s in specs if s["id"] in check["pathIds"]]
    for doc in binding["documents"]:
        gov.require(preview or doc.get("path"), "missing execution knowledge snapshot")
        gov.require(all(applies(doc, s) for s in selected), "execution knowledge outside provider scope")
    return dict(binding, endpoint=route["ends"][side], requirements=check["requirements"])


def contracts(cfg, base, route=None):
    """Keep execution knowledge, command pins and endpoint identity across replans."""
    result = []
    for rule in cfg.get("routing", {}).get("executionChecks", []):
        item = dict(rule, pins=project_probe.pins(rule["command"], base))
        if "adapter" in rule:
            binding = _binding(rule, route)
            docs = [{k: v for k, v in doc.items() if k != "path"} for doc in binding["documents"]]
            item["knowledgeSha256"] = gov.digest([route["ends"][rule["side"]], docs])
        result.append(item)
    return result


def requirements(spec):
    """Translate path obligations into portable probe names, independent of host APIs."""
    from observation_sources import media_channels
    needs = {"build", "run"} | media_channels(spec)
    needs.update(set(spec.get("channels", [])) & {"tree", "screenshot", "video", "after"})
    if spec.get("ui") or "visualChecks" in spec:
        needs.update(("preview", "screenshot"))
    if spec.keys() & {"layoutChecks", "interactionCoverage", "fieldChecks", "actionChecks"}:
        needs.add("tree")
    if app_content.policy(spec):
        needs.add("captureSpace")
    if spec.get("visualChecks", {}).get("frames"):
        needs.add("videoFrames")
    if spec.get("actions"):
        needs.add("actions")
    if "actionChecks" in spec:
        needs.update(("actions", "dynamicFrames"))
        if (any("event" in step for step in spec["actionChecks"])
                or any(g.get("dimension") == "Path" for g in spec.get("acceptanceGoals", []))):
            needs.add("eventTiming")
    if "behaviorEvidence" in spec:
        needs.add("effects")
    if "runtimeSession" in spec:
        needs.add("session")
        channels = set(spec.get("channels", [])) | media_channels(spec)
        needs.update(runtime_session.request(spec, None, channels)["capabilities"])
    return needs


def checks(cfg, specs, base=None, pinned=None, *, source_only=False):
    rules = cfg.get("routing", {}).get("executionChecks", [])
    gov.require(isinstance(rules, list), "invalid execution checks")
    result, seen, assigned = [], set(), set()
    for rule in rules:
        keys = {"id", "side", "required", "command"}
        gov.require(isinstance(rule, dict) and keys <= rule.keys() <= keys | {"scope", "derive", "adapter", "refs"}, "invalid execution check")
        side = rule["side"]
        identifier = gov.text(rule["id"], "execution check")
        gov.require(identifier not in seen and side in ("source", "target"), "invalid execution check identity")
        seen.add(identifier)
        if source_only and side == "target":
            continue
        argv = rule["command"]
        gov.require(isinstance(argv, list) and argv and all(isinstance(a, str) and a.strip() for a in argv)
                    and any(a.startswith("{base}/") for a in argv), "use a pinned execution probe")
        match = scope(rule.get("scope", {}))
        selected = [s for s in specs if applies(dict(scope=match), s)]
        paths = sorted(s["id"] for s in selected)
        gov.require(paths, "execution check matches no paths: " + identifier)
        for key, values in match.items():
            for value in values:
                gov.require(any(applies(dict(scope={key: [value]}), s) for s in selected),
                            f"unmatched execution selector: {identifier}/{key}/{value}")
        gov.require(type(rule.get("derive", False)) is bool, "invalid execution capability derivation")
        required = set(names(rule["required"]))
        bound = "adapter" in rule or "refs" in rule
        if bound or rule.get("derive"):
            for spec in selected:
                required.update(requirements(spec))
        entry = dict(id=identifier, side=side, pathIds=paths, required=sorted(required))
        if bound:
            gov.require({"adapter", "refs"} <= rule.keys() and rule.get("derive", True),
                        "incomplete execution adapter")
            for pid in paths:
                gov.require((side, pid) not in assigned, "ambiguous execution adapter: " + pid)
                assigned.add((side, pid))
            entry["binding"] = {k: rule[k] for k in ("adapter", "refs")}
            entry["requirements"] = {s["id"]: sorted(requirements(s) | set(rule["required"])) for s in selected}
        if base is not None:
            pins = project_probe.pins(argv, base)
            if pinned is not None:
                for name, stamp in pins.items():
                    file = str(gov.local(base, name))
                    gov.require(pinned.setdefault(file, stamp) == stamp, "changed execution probe")
            entry.update(command=rule["command"], pins=pins)
        result.append(entry)
    return result


def probe(cfg, specs, base, pinned, *, source_only=False, route=None):
    results = []
    for check in checks(cfg, specs, base, pinned, source_only=source_only):
        request = {k: check[k] for k in ("id", "side", "required", "pathIds")}
        if "binding" in check:
            request["executionAdapter"] = adapter_for(check, specs, route)
        request["token"] = uuid4().hex
        proc = project_probe.execute(check, base, [], base, request)
        gov.require(proc.returncode == 0, "execution probe failed: " + check["id"])
        row = gov.strict_json(proc.stdout)
        gov.require(isinstance(row, dict) and all(gov.same(row.get(k), v) for k, v in request.items())
                    and row.get("ok") is True, "invalid execution receipt: " + check["id"])
        case_quality.completed(row)
        gov.require(not row.get("unavailable") and not row.get("limitations"), "incomplete execution probe")
        gov.require(project_probe.pins(check["command"], base) == check["pins"], "changed execution probe")
        if "binding" in check:
            gov.require(gov.same(request["executionAdapter"], adapter_for(check, specs, route)),
                        "changed execution knowledge")
        observed = [] if row.get("available") == [] else names(row.get("available"))
        missing = sorted(set(check["required"]) - set(observed))
        gov.require(not missing, "unavailable execution capabilities: " + ", ".join(missing))
        results.append(dict(request, available=observed, receiptSha256=gov.digest(row), pins=check["pins"]))
    return results


def select(route, spec, side):
    pid = spec["id"]
    for check in route.get("executionReceipts", []):
        if "executionAdapter" not in check or check["side"] != side or pid not in check["pathIds"]:
            continue
        binding = check["executionAdapter"]
        for doc in binding["documents"]:
            gov.require(gov.sha(Path(doc["path"])) == doc["sha256"], "changed execution knowledge")
        return dict(binding, requirements=binding["requirements"][pid], receiptSha256=check["receiptSha256"])


def verify(binding, row):
    if binding:
        expected = dict(adapter=binding["adapter"], receiptSha256=binding["receiptSha256"],
                        used=binding["requirements"])
        gov.require(gov.same(row.get("executionAdapter"), expected), "wrong execution adapter receipt")
