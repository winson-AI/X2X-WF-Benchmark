"""冻结前的双端理解。只读取工程材料，草稿永远不是实测或批准记录。"""
from collections import defaultdict
from pathlib import Path
import hashlib
import re

import case_quality
import metric_policy
import evidence
import causal_order
import effect_checks
import dom_coverage
import entry_inventory
import source_execution
import joint_assessment
import governance as gov
import knowledge_router as router
import scenario_inputs
import risk_scenarios
import scope_audit
import source_coverage
import source_plan
import target_plan


_EMPTY_SHA256 = hashlib.sha256(b"").hexdigest()


def _list(items, field):
    gov.require(isinstance(items, list), field + " must be an array")
    return items


def _pin(file, pinned, ref, raw=None):
    stamp = gov.sha(file) if raw is None else hashlib.sha256(raw).hexdigest()
    gov.require(stamp == ref.get("sha256", stamp) == pinned.setdefault(str(file), stamp),
                "planning input changed: " + str(file))
    return stamp


def _content(file):
    """Check opaque documents incrementally without decoding binary assets as text."""
    try:
        with file.open(encoding="utf-8-sig") as stream:
            return any(chunk.strip() for chunk in iter(lambda: stream.read(65536), ""))
    except UnicodeDecodeError:
        return True


def _materials(cfg, base, pinned):
    """Only explicitly structured priors are interpreted. Other documents stay opaque."""
    options = cfg["planning"]
    allowed = {"requirements", "target", "checks", "sourceBaseline", "sourceEntries", "scopeAudit", "riskScenarios",
               "sourceConditions", "targetBindings", "sourceEffects", "causalGroups", "branchCorrections", "analysisGaps", "dataLinks",
               "inputDomains"}
    gov.require(isinstance(options, dict) and options.keys() <= allowed,
                "invalid planning configuration")
    requirements = [(r, "profile") for r in _list(options.get("requirements", []), "requirements")]
    documents, knowledge, human = {}, {}, []
    for key, refs in (("inputs", documents), ("knowledge", knowledge)):
        for item in _list(cfg.get(key, []), key):
            file = gov.local(base, item["path"])
            name = gov.text(item.get("id", item["path"]), "document ID")
            gov.require(name not in refs, "duplicate " + key + " ID: " + name)
            structured = key == "inputs" and item["kind"] in ("requirements", "cases")
            raw = file.read_bytes() if structured else None
            stamp = _pin(file, pinned, item, raw)
            refs[name] = dict(path=item["path"], sha256=stamp)
            if not structured and not _content(file):
                refs[name]["empty"] = True
            if structured:
                rows = _list(gov.strict_json(raw), item["kind"])
                if item["kind"] == "requirements":
                    requirements.extend((r, name) for r in rows)
                else:
                    gov.require(rows and not human, "provide one nonempty case inventory")
                    human = [(c, name) for c in rows]
    return requirements, documents, knowledge, human


def source_case(row):
    """Only the slice planner can bind a physical path to a different logical ID."""
    return {key: value for key, value in row.items() if key != "plannedCaseId"}


def _merge(cfg, requirements, human, issues):
    cases, origins, bindings, specs = {}, defaultdict(list), {}, {}
    claims = defaultdict(dict)

    def claim(cid, origin, field, value, key=None):
        # Each expectation and its basis are independent. Business payloads within
        # a channel, including nulls and structured inputs, stay indivisible.
        values = claims[cid, field, key]
        stamp = gov.digest(value)
        if values and stamp not in values.values():
            conflict = dict(reason="prior-conflict", caseId=cid, field=field,
                            sources=[*values, origin], route="REVIEW",
                            valueDigests={**values, origin: stamp})
            if key is not None:
                conflict["key"] = key
            if origin.startswith("text:"):
                conflict["requirementId"] = origin.partition(":")[2]
            issues.append(conflict)
        values[origin] = stamp

    def add(row, origin):
        cid = gov.text(row["id"], "case ID")
        gov.require(re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9_.-]*", cid), "invalid case ID")
        gov.require(origin not in origins[cid], "duplicate case in " + origin + ": " + cid)
        current = cases.setdefault(cid, {})
        for field, value in source_case(row).items():
            if field in ("expected", "assertionBasis"):
                gov.require(isinstance(value, dict), field + " must be an object")
                for key, item in value.items():
                    claim(cid, origin, field, item, key)
                current.setdefault(field, {}).update(value)
            else:
                claim(cid, origin, field, value)
                current[field] = value
        origins[cid].append(origin)
        return cid

    for case in _list(cfg.get("scenarios", []), "scenarios"):
        add(case, "scenarios")
    for case, doc in human:
        add(case, "cases:" + doc)
    for req, doc in requirements:
        rid = gov.text(req["id"], "requirement ID")
        gov.require(rid not in specs and req.keys() <= {
            "id", "text", "cases", "knowledgeRefs", "documentRefs"}, "duplicate or invalid requirement: " + rid)
        label = gov.text(req["text"], "requirement text")
        spec = dict(id=rid, text=label, origin=doc, caseIds=[])
        specs[rid] = spec
        for key in ("knowledgeRefs", "documentRefs"):
            refs = [gov.text(v, key) for v in _list(req.get(key, []), key)]
            gov.require(len(refs) == len(set(refs)), "duplicate " + key)
            spec[key] = refs
        for entry in _list(req.get("cases", []), "requirement cases"):
            cid = entry if isinstance(entry, str) else add(entry, "requirement:" + rid)
            gov.require(cid not in bindings, "ambiguous case ownership: " + cid)
            bindings[cid] = rid
            spec["caseIds"].append(cid)
            if cid not in cases:
                issues.append(dict(reason="unknown-case", caseId=cid, requirementId=rid))
                continue
            case = cases[cid]
            claim(cid, "text:" + rid, "requirement", label)
            case["requirement"] = label
        if not spec["caseIds"]:
            issues.append(dict(reason="uncovered-requirement", requirementId=rid))
    return cases, origins, bindings, specs


def _complete(case, facts, cfg, issues):
    """A unique source fact may supply a location and action, never an expected value."""
    refs = _list(case.get("factRefs", []), "factRefs")
    if len(refs) == 1 and refs[0] in facts:
        fact = facts[refs[0]]
        case.setdefault("anchor", dict(file=fact["file"], symbol=fact["symbol"]))
        if fact["kind"] == "interaction":
            case.setdefault("actions", [dict(type=fact["action"], target=fact["receiver"], factRef=fact["id"])])
    if any(facts.get(fid, {}).get("kind") == "interaction" for fid in refs):
        if case.get("ui", True) is not True:
            issues.append(dict(reason="interaction-requires-ui", caseId=case["id"], route="REVIEW"))
        case["ui"] = True
    if case.get("requirement"):
        case.setdefault("feature", case["requirement"])
    case.setdefault("actions", [])
    case.setdefault("expected", {})
    case.setdefault("channels", sorted(evidence.required_channels(case, cfg.get("policy", {}))))


def _anchor_digest(file, claims, pinned, issues):
    """Pin and check all source anchors against one read, including optional line claims."""
    if not claims:
        return _pin(file, pinned, {})
    raw = file.read_bytes()
    stamp = _pin(file, pinned, {}, raw)
    lines = raw.splitlines() if any("line" in a for _, a in claims) else []
    for cid, anchor in claims:
        if anchor.get("sha256", stamp) != stamp:
            issues.append(dict(reason="stale-source-anchor", caseId=cid))
        haystack = raw
        if "line" in anchor:
            line = anchor["line"]
            gov.require(type(line) is int and line > 0, "invalid source anchor line")
            haystack = lines[line - 1] if line <= len(lines) else b""
        if not gov.has_symbol(haystack, gov.text(anchor["symbol"], "source symbol")):
            issues.append(dict(reason="missing-source-symbol", caseId=cid))
    return stamp


def _sources(cfg, base, pinned, cases, coverage, issues):
    root = (base / cfg["source"]["root"]).resolve()
    other = (base / cfg["target"]["root"]).resolve()
    gov.require(root.is_dir() and root != other and root not in other.parents and other not in root.parents,
                "planning requires separate project roots")
    files = dict((coverage or {}).get("sources", {}))
    anchors = defaultdict(list)
    for name in _list(cfg["source"].get("files", []), "source.files"):
        anchors.setdefault(gov.text(name, "source file"), [])
    for c in cases:
        cid = c["id"]
        anchor = c.get("anchor") or {}
        missing = [key for key in ("feature", "requirement", "input") if key not in c]
        if "logic" not in c["expected"] or c["expected"].get("logic") is None:
            missing.append("expected.logic")
        if not anchor.get("file") or not anchor.get("symbol"):
            missing.append("anchor")
        else:
            anchors[gov.text(anchor["file"], "source file")].append((cid, anchor))
        if missing:
            issues.append(dict(reason="incomplete-case", caseId=cid, fields=missing))
        if "input" in c:
            scenario_inputs.validate(c, base, pinned)
        gov.require(isinstance(c["actions"], list), "actions must be an array")
        channels = [gov.text(name, "channel") for name in _list(c["channels"], "channels")]
        gov.require(len(channels) == len(set(channels)), "duplicate case channel")
        for name in sorted(evidence.required_channels(c, cfg.get("policy", {})) - set(channels)):
            issues.append(dict(reason="missing-case-channel", caseId=cid, field=name))
        for field in ("requirement", "feature"):
            if field in c:
                gov.text(c[field], field)
        issues.extend(case_quality.issues(c, single=True))
    for name, claims in anchors.items():
        files[name] = _anchor_digest(gov.local(root, name), claims, pinned, issues)
    if "files" in cfg["source"]:
        omitted = sorted(files.keys() - set(cfg["source"]["files"]))
        if omitted:
            issues.append(dict(reason="source-files-outside-inventory", files=omitted, route="SOURCE"))
    return files


def _resolve_refs(specs, route, documents, knowledge, issues):
    available = defaultdict(set)
    scoped = {}
    pending = set()
    for name, ref in knowledge.items():
        available[name].add(_EMPTY_SHA256 if ref.get("empty") else ref["sha256"])
    cited = {ref for spec in specs for ref in spec.get("knowledgeRefs", [])}
    for doc in route["pending"]:
        name = doc["side"] + ":" + doc["id"]
        if not doc.get("sha256"):
            pending.add(name)
        elif name in cited:
            doc["required"] = True
    for doc in [*route["documents"], *route["pending"]]:
        if doc["side"] + ":" + doc["id"] not in cited:
            continue
        if doc.get("scope"):
            scoped[doc["side"] + ":" + doc["id"]] = set(doc.get("applicableCaseIds", []))
        stamp = doc.get("sha256") or doc.get("sourceSha256")
        if stamp:
            if doc.get("path") and not _content(Path(doc["path"])):
                stamp = _EMPTY_SHA256
            available[doc["side"] + ":" + doc["id"]].add(stamp)
    for spec in specs:
        for name in spec.get("documentRefs", []):
            if name not in documents:
                issues.append(dict(reason="unknown-document", requirementId=spec["id"], ref=name))
            elif documents[name].get("empty") or documents[name]["sha256"] == _EMPTY_SHA256:
                issues.append(dict(reason="empty-document", requirementId=spec["id"], ref=name))
        for name in spec.get("knowledgeRefs", []):
            if (name in pending or len(available[name]) != 1 or _EMPTY_SHA256 in available[name]
                    or name in scoped and not set(spec["caseIds"]) <= scoped[name]):
                issues.append(dict(reason="unresolved-knowledge", requirementId=spec["id"], ref=name))
            else:
                spec.setdefault("knowledge", {})[name] = next(iter(available[name]))


def _asserted_value(case, field):
    family, _, part = field.partition(":")
    if family == "expected":
        return case["expected"][part]
    if family == "field":
        return case["fieldChecks"][part]
    return case["behaviorEvidence" if family == "effect" else field]


def _matches_assertion(row, case, field, kind, sources):
    if (row.get("kind") != kind or row.get("caseId") != case["id"] or row.get("field") != field
            or "value" not in row or not gov.same(row["value"], _asserted_value(case, field))
            or not case_quality.has_evidence(row.get("evidence"))):
        return False
    try:
        case_quality.completed(row)
    except ValueError:
        return False
    if kind == "decision":
        return row.get("status") == "approved"
    if kind == "source-run":
        return (row.get("sourceSha256") == gov.digest(sources) and row.get("executed") is True
                and row.get("inputSha256") == gov.digest(case.get("input"))
                and row.get("actionsSha256") == gov.digest(case["actions"])
                and ("sampleSha256" not in row or row["sampleSha256"] == risk_scenarios.sample(case)))
    return True


def _resolve_assertions(project, cases, cfg, base, sources):
    """Resolve source anchors or a typed record in a pinned project input."""
    source = (base / cfg["source"]["root"]).resolve()
    records = {}

    def resolve(case, field, entry):
        name, _, key = entry["ref"].partition("#")
        kind = entry["kind"]
        if not key.strip():
            return
        if kind == "source":
            if name in sources:
                raw = gov.local(source, name).read_bytes()
                if hashlib.sha256(raw).hexdigest() == sources[name] and gov.has_symbol(raw, key):
                    return dict(entry, sha256=sources[name])
            return
        doc = project["documents"].get(name)
        if not doc:
            return
        if name not in records:
            try:
                raw = gov.local(base, doc["path"]).read_bytes()
                gov.require(hashlib.sha256(raw).hexdigest() == doc["sha256"], "assertion input changed")
                rows = gov.strict_json(raw)["assertions"]
            except (ValueError, TypeError, KeyError):
                rows = []
            records[name] = rows if isinstance(rows, list) else []
        hits = [r for r in records[name] if isinstance(r, dict) and r.get("id") == key]
        if len(hits) == 1 and _matches_assertion(hits[0], case, field, kind, sources):
            return dict(entry, sha256=doc["sha256"], recordSha256=gov.digest(hits[0]))

    for case in cases:
        cid = case["id"]
        for field, entry in case.get("assertionBasis", {}).items():
            if entry["kind"] == "inferred":
                continue
            if resolved := resolve(case, field, entry):
                project["trace"][cid].setdefault("assertions", {})[field] = resolved
            else:
                project["issues"].append(dict(reason="unresolved-assertion", caseId=cid, field=field, route="REVIEW"))


def source_inventory(cfg, base, pinned):
    """Discover and account for source facts without accessing the target or running a router."""
    issues = []
    reqs, documents, knowledge, human = _materials(cfg, base, pinned)
    rows, origins, bindings, specs = _merge(cfg, reqs, human, issues)
    discovery = evidence.source_report(cfg, base, None, pinned)
    facts = {f["id"]: f for f in (discovery or {}).get("facts", [])}
    cases = list(rows.values())
    for c in cases:
        _complete(c, facts, cfg, issues)
    metric_policy.apply(cfg, cases, base, pinned)
    coverage = (source_coverage.assign(discovery, cases) if discovery
                else evidence.source_report(cfg, base, cases, pinned))
    issues.extend((coverage or {}).get("gaps", []))
    drafts = []
    for candidate in source_plan.candidates(coverage, cfg.get("policy")):
        cid = candidate["id"]
        if cid in rows:
            # An edited draft with invalid actions still owns its ID. Report the
            # unassigned fact and mismatch without replacing the user's case.
            gov.require(rows[cid].get("factRefs") == candidate["factRefs"], "draft ID already in use")
            continue
        gov.require(cid not in bindings, "draft ID already in use")
        drafts.append(candidate)
    if not cases and not drafts:
        issues.append(dict(reason="no-cases", route="SOURCE"))
    trace = {}
    draft_ids = {c["id"] for c in drafts}
    for c in cases + drafts:
        cid = c["id"]
        if cid in draft_ids:
            origins[cid].append("source")
        if cid not in bindings:
            label = c.get("requirement", "")
            rid = "req-" + gov.digest(label or cid)[:20]
            spec = specs.setdefault(rid, dict(id=rid, text=label, origin="case", caseIds=[]))
            if not label:
                spec["candidate"] = "核对 " + (c.get("feature") or cid) + " 的输入、操作与预期结果"
            gov.require(spec["origin"] == "case" and spec["text"] == label, "requirement ID collision")
            spec["caseIds"].append(cid)
            bindings[cid] = rid
        trace[cid] = dict(requirementId=bindings[cid], origins=origins[cid],
                          caseSha256=gov.digest(c), factRefs=c.get("factRefs", []))
    return (dict(issues=issues, requirements=list(specs.values()), documents=documents,
                 knowledge=knowledge, trace=trace, drafts=drafts), cases, coverage)


def _route(cfg, base, pinned, project, inventory, files, strict, query):
    topics = [ref.partition(":")[2] for spec in project["requirements"]
              for ref in spec.get("knowledgeRefs", []) if ":" in ref]
    return router.resolve(cfg, inventory, base, pinned, strict=strict, detected_files=files,
                          query=sorted(set(query) | set(topics)))


def preview_route(cfg, base, query):
    """Resolve skills before a target exists or project-specific decisions are complete."""
    pinned = {}
    project, cases, coverage = source_inventory(cfg, base, pinned)
    files = set((coverage or {}).get("sources", {}))
    for case in cases:
        name = (case.get("anchor") or {}).get("file")
        if name:
            files.add(name)
    detected = dict(source=sorted(files))
    target = cfg["target"]
    if target.get("root") and (base / target["root"]).is_dir():
        detected["target"] = target_plan.inventory(base / target["root"], target)
    return _route(cfg, base, pinned, project, cases + project["drafts"], detected, False, query)


def build(cfg, base, pinned, *, strict=True, query=()):
    """Compile both execution modes from the same source facts and target inventory."""
    project, cases, coverage = source_inventory(cfg, base, pinned)
    issues = project["issues"]
    sources = _sources(cfg, base, pinned, cases, coverage, issues)
    _resolve_assertions(project, cases, cfg, base, sources)
    declared = cfg["planning"].get("sourceEntries", {})
    if coverage or declared:
        gov.require(coverage, "entry inventory requires source coverage")
        root = base / cfg["source"]["root"]
        scope, calls = entry_inventory.scope_plan(root, coverage["sources"], declared, cases, coverage)
        project.update(scope)
        project["factChecks"] = source_execution.obligations(coverage, cases, scope["sourceEntries"], calls)
    if "targetBindings" in cfg["planning"]:
        project["targetBindings"] = source_execution.bindings(project, cfg["planning"]["targetBindings"])
    project["causalGroups"] = causal_order.plan(project, cases, cfg["planning"].get("causalGroups", {}))
    project["dataLinks"] = causal_order.links(project, cfg["planning"].get("dataLinks", {}))
    project["effectChecks"] = effect_checks.plan(
        base / cfg["source"]["root"], sources, cases, project.get("factChecks", {}),
        cfg["planning"].get("sourceEffects", []))
    project["riskScenarios"] = risk_scenarios.plan(
        cases, cfg["planning"].get("riskScenarios", []), root=base / cfg["source"]["root"],
        sources=sources, conditions=cfg["planning"].get("sourceConditions", []), checks=project.get("factChecks"),
        project=project, gaps=cfg["planning"].get("analysisGaps", []),
        domains=cfg["planning"].get("inputDomains", []))
    risk_scenarios.correct(project["riskScenarios"], cases, cfg["planning"].get("branchCorrections", []), project)
    for risk in project["riskScenarios"]:
        if "correction" in risk:
            gov.require(len(risk.get("correctionHistory", [])) < cfg["maxAttempts"], "branch correction budget exhausted")
    inventory = cases + project["drafts"]
    project["captureCapabilities"] = joint_assessment.capture_capabilities(cfg)
    project["checkpointPlan"] = joint_assessment.checkpoint_plan(inventory, cfg, single=True)
    policy = cfg.get("policy", {})
    if "viewport" in policy:
        project["viewport"] = policy["viewport"]
        for case in inventory:
            if case.get("ui") or any(k in case for k in ("interactionCoverage", "visualChecks", "layoutChecks")):
                evidence.validate_viewport(case, project["viewport"])
    target = target_plan.inspect(cfg, base, inventory)
    project["scopeAudit"] = scope_audit.reconcile(cfg, base, sources, target["files"], pinned)
    for check in target.get("regressions", {}).values():
        for name, stamp in check["pins"].items():
            pinned[str(gov.local(base, name))] = stamp
    files = dict(source=sorted(sources), target=sorted(target["files"]))
    route = _route(cfg, base, pinned, project, inventory, files, strict, query)
    if cfg.get("routing", {}).get("executionChecks") or route.get("domKnowledge") or any(
            d.get("scope") for d in [*route["documents"], *route["pending"]]):
        project["routeAnchors"] = {c["id"]: c["anchor"] for c in inventory if c.get("anchor")}
    if route.get("domKnowledge"):
        project["domKnowledge"] = route["domKnowledge"]
    _resolve_refs(project["requirements"], route, project["documents"], project["knowledge"], issues)
    issues.extend(target["issues"])
    slices = []
    if all(c.get("feature") and (c.get("anchor") or {}).get("file") for c in inventory):
        slices = source_plan.graph(coverage, inventory)
    for group in slices:
        for cid in group["caseIds"]:
            project["trace"][cid]["sliceId"] = group["id"]
    for candidate in project.get("entryCandidates", []):
        links = [project["trace"][cid] for cid in candidate["relatedCaseIds"]]
        candidate.update(requirementIds=sorted({r["requirementId"] for r in links}),
                         sliceIds=sorted({r["sliceId"] for r in links if "sliceId" in r}))
    assigned = {name for s in slices for name in s["files"]}
    inspected = (coverage or {}).get("sources", {})
    project["sourceScope"] = dict(scanned=sorted(inspected), unverified=sorted(sources.keys() - inspected.keys()),
                                  discovery="configured" if coverage else "not-configured")
    if target["mode"] == "empty" and not target.get("bootstrap"):
        target["bootstrapDraft"] = dict(endpoint=route["ends"]["target"],
            features=sorted({case["feature"] for case in inventory if case.get("feature")}),
            steps=["建立宿主工程并验证空工程可构建", "按分片依赖建立业务入口与共享模块",
                   "接入目标运行、测试和取证命令并核对首条路径"])
    project.update(status="REVIEW" if issues else "PLANNED", sources=sources,
                   unassignedFiles=sorted(sources.keys() - assigned), target=target, slices=slices)
    project["componentBindings"] = {c["id"]: dom_coverage.bindings(c, project)
                                    for c in inventory if c.get("layoutChecks")}
    return project, cases, route, coverage


def blocker(cfg, project):
    issues = project["issues"]
    conflict = any(item.get("reason") == "prior-conflict" for item in issues)
    status = "NEEDS_DECISION" if conflict and cfg.get("onConflict") == "ask" else "BLOCKED"
    return dict(status=status, route="REVIEW", issues=issues)


def design(project):
    target = project["target"]
    yield "## 需求与依据"
    for req in project["requirements"]:
        parts = [req["id"], "用例 " + ("、".join(req["caseIds"]) or "待补充")]
        if "candidate" in req:
            parts.append("待确认需求 " + req["candidate"])
        for key, label in (("documentRefs", "资料"), ("knowledgeRefs", "知识")):
            if req.get(key):
                parts.append(label + " " + "、".join(req[key]))
        yield " · ".join(parts)
    for side in ("source", "target"):
        for name in project.get("scopeAudit", {}).get(side, {}).get("unselected", []):
            yield f"待核实范围 {side} · {name}"
    for item in project.get("riskScenarios", []):
        if not item["matchingCaseIds"]:
            yield f"待实测场景 {item['caseId']} · {item['kind']} · {item['sampleSha256']}"
    for candidate in project.get("entryCandidates", []):
        anchor = candidate["anchor"]
        yield f"待补用例 {anchor['file']}:{anchor['line']} · " + candidate["requirement"]
    for name in project.get("incompleteInventories", []):
        yield "待核实入口清单 " + name
    yield "## 目标工程与迁移顺序"
    yield "目标模式 " + target["mode"]
    if "bootstrapDraft" in target:
        yield "待确认建项步骤 " + " → ".join(target["bootstrapDraft"]["steps"])
    if project["sourceScope"]["unverified"]:
        yield "尚未扫描业务范围 " + "、".join(project["sourceScope"]["unverified"])
    if target.get("bootstrap"):
        yield target["bootstrap"]
    if target["protected"]:
        yield "受保护文件 " + "、".join(target["protected"])
    for cid, components in project.get("componentBindings", {}).items():
        for item in components:
            yield f"组件还原 {cid} · {item['id']} · {item['sourceAnchor']} → {item['targetDecision']}"
    for cid, groups in project.get("causalGroups", {}).items():
        for group in groups:
            yield f"核对源端实测调用顺序 {cid} · " + "、".join(group)
    for cid, links in project.get("dataLinks", {}).items():
        for link in links:
            yield f"核对源端实测数据依赖 {cid} · {link['producer']} → {link['consumer']}"
    for cid, checks in project.get("effectChecks", {}).items():
        for check in checks:
            yield f"源端副作用 {cid} · {check['kind']} · {check['key']} · {check['channel']}"
    for group in project["slices"]:
        yield "### " + group["id"]
        if group["dependsOn"]:
            yield "依赖 " + "、".join(group["dependsOn"])
        for cid in group["caseIds"]:
            decision = target["decisions"][cid]
            yield " · ".join(filter(None, (cid, decision["strategy"], decision.get("file"),
                                            decision.get("symbol"), decision.get("reason"))))
            if decision.get("regressionCaseIds"):
                yield "关联回归 " + "、".join(decision["regressionCaseIds"])
