"""Bind source facts and their target observations to independent executions."""
import hashlib
import re

import branch_witnesses
import causal_order
import entry_scanners
import case_quality
import observation_sources
import governance as gov


def obligations(coverage, cases, entries, calls):
    anchors = {c["id"]: c.get("anchor") or {} for c in cases}
    result = {}
    for fact in coverage["facts"]:
        name, symbol, line = fact["file"], fact["symbol"], fact["line"]
        for cid in coverage["mappings"].get(fact["id"], []):
            anchor = anchors[cid]
            kind = "trace"
            if fact["kind"] == "interaction":
                kind = "action"
            elif anchor.get("file") == name:
                symbols = entries.get(name, {}).get("symbols", {})
                primary = anchor.get("symbol")
                declaration = symbols.get(primary)
                if declaration and anchor.get("line", declaration) == declaration:
                    direct = calls.get(name, {}).get((primary, declaration), ())
                    if primary == symbol and declaration == line:
                        kind = "anchor"
                    elif symbol not in symbols and (symbol, line) in direct:
                        kind = "direct-call"
            result.setdefault(cid, {})[fact["id"]] = dict(
                kind=kind, file=name, line=line, symbol=symbol, sha256=fact["sha256"])
    return result


def _facts(project, spec):
    cid = spec.get("plannedCaseId", spec["id"])
    facts = {key: row for key, row in (project or {}).get("factChecks", {}).get(cid, {}).items()
             if row["kind"] == "trace"}
    for fid, fact in facts.items():
        channel = "fact:" + fid
        if channel in spec.get("channels", []):
            facts[fid] = dict(fact, outputChannel=channel)
            keys = {r["key"] for r in project.get("effectChecks", {}).get(cid, []) if r.get("factRef") == fid}
            if keys:
                facts[fid]["effectKeys"] = sorted(keys)
    return facts


def _dependencies(project, spec):
    cid = spec.get("plannedCaseId", spec["id"])
    return {key: rows for key in ("causalGroups", "dataLinks")
            if (rows := (project or {}).get(key, {}).get(cid))}


def request(project, spec, token):
    facts = _facts(project, spec)
    checks = branch_witnesses.checks(project or {}, spec.get("plannedCaseId", spec["id"]))
    if not facts and not checks:
        return {}
    binding = dict(verificationId=token, caseId=spec["id"], side="source", inputSha256=gov.digest(spec["input"]))
    result = {}
    if facts:
        result["sourceTrace"] = dict(binding, facts=facts, actionsSha256=gov.digest(spec.get("actions", [])),
                                     stateId=spec.get("stateId"))
        result.update(_dependencies(project, spec))
    if checks:
        sites = {k: {f: v for f, v in site.items() if f != "outcome"} for k, site in checks.items()}
        result["branchTrace"] = dict(binding, sites=sites, actionsSha256=gov.digest(spec["actions"]),
                                     stateId=spec.get("stateId"))
    return result


_IDENTITY = {"verificationId", "runId", "buildSha256", "caseId", "side", "stateId",
             "inputSha256", "actionsSha256"}


def _business_fields(call):
    # Execution identity is validated independently and differs between endpoints.
    return {key: value for key, value in call.items() if key not in _IDENTITY}


def _calls(hit):
    """Compare ordered logical calls. Adapters normalize native names and units at the boundary."""
    calls = hit.get("calls")
    if calls is None:
        return None
    gov.require(isinstance(calls, list) and len(calls) == hit["count"], "incomplete call sequence")
    for call in calls:
        gov.require(isinstance(call, dict) and isinstance(call.get("arguments"), (list, dict)),
                    "missing measured arguments")
        case_quality.completed(call)
    return gov.digest([_business_fields(c) for c in calls])


def _call_fields(calls, required=()):
    """Pin each observed value independently so a later probe may add missing effects."""
    fields = {}
    for index, call in enumerate(calls):
        for name, value in _business_fields(call).items():
            if name == "effects" and required and value is None:
                continue
            if name == "effects" and isinstance(value, dict):
                for key, item in value.items():
                    if key in required and case_quality.measurement_strength(item, named=True) != "behavior":
                        continue
                    fields[gov.digest([index, name, key])] = gov.digest(item)
            else:
                fields[gov.digest([index, name])] = gov.digest(value)
    return fields


def _preserves_calls(semantic, fid, observed):
    """Only unmeasured source effects are open. Keep every measured value at its call index."""
    frozen = semantic["callFields"][fid]
    allowed = {gov.digest([i, "effects", field]) for i in range(semantic["counts"][fid])
               for field in semantic["missingEffects"][fid]}
    return frozen.items() <= observed.items() and observed.keys() - frozen.keys() <= allowed


def _execution(request, response, trace):
    """Cross-check trace, enclosing observation and frozen build when available."""
    identities = [request.get("evidenceContext", {}), response]
    if "build" in response:
        identities.append(dict(buildSha256=response["build"]["sha256"]))
    for row in identities:
        for key in ("runId", "buildSha256"):
            if key in row:
                gov.require(trace.get(key) == row[key], "trace execution mismatch: " + key)
    for key in ("runId", "buildSha256"):
        if key in trace:
            gov.require(any(key in row for row in identities), "unbound trace identity")
            value = gov.text(trace[key], key)
            if key == "buildSha256":
                gov.require(re.fullmatch("[0-9a-f]{64}", value), "invalid build digest")


def _bound_hit(trace, hit):
    """Nested records may omit shared metadata but cannot contradict their parent."""
    gov.require(isinstance(hit, dict), "invalid trace hit")
    calls = hit.get("calls")
    gov.require(calls is None or isinstance(calls, list), "invalid trace calls")
    for record in (hit, *(calls or [])):
        gov.require(isinstance(record, dict), "invalid trace record")
        for key in _IDENTITY.intersection(record):
            gov.require(key in trace and gov.same(record[key], trace[key]), "conflicting trace identity: " + key)


def collect(folder, request, response, semantic=None):
    """Adapters may supply a fresh instrumented trace. Missing evidence remains reviewable."""
    if "branchTrace" in response:
        case_quality.completed(response)
        gov.require(isinstance(response["branchTrace"], dict), "invalid branch trace")
        case_quality.completed(response["branchTrace"])
        _execution(request, response, response["branchTrace"])
        branches = branch_witnesses.collect(request, response)
        if semantic is not None:
            semantic["branches"] = branches
        for hit in response["branchTrace"]["hits"].values():
            _bound_hit(response["branchTrace"], hit)
    if "sourceTrace" not in response:
        return []
    binding = request.get("sourceTrace")
    gov.require(binding, "unexpected source trace")
    trace = gov.read(gov.artifact(folder, response["sourceTrace"]))
    gov.require(isinstance(trace, dict) and isinstance(trace.get("hits"), dict) and
                all(gov.same(trace.get(k), v) for k, v in binding.items() if k != "facts"),
                "stale or mismatched source trace")
    case_quality.completed(response)
    case_quality.completed(trace)
    _execution(request, response, trace)
    verified = []
    for fid, hit in trace["hits"].items():
        _bound_hit(trace, hit)
        expected = binding["facts"].get(fid)
        gov.require(expected and isinstance(hit, dict) and type(hit.get("count")) is int
                    and hit["count"] > 0 and all(gov.same(hit.get(k), expected[k])
                    for k in ("file", "sha256", "line", "symbol")), "unbound source hit: " + fid)
        case_quality.completed(hit)
        if channel := expected.get("outputChannel"):
            value = response.get("observations", {}).get(channel)
            gov.require(case_quality.measurement_strength(value) == "behavior"
                        and hit.get("observedSha256") == gov.digest(value),
                        "unbound source behavior: " + fid)
            if semantic is not None:
                semantic.setdefault("counts", {})[fid] = hit["count"]
                if stamp := _calls(hit):
                    semantic.setdefault("calls", {})[fid] = stamp
                    required = expected.get("effectKeys", [])
                    fields = _call_fields(hit["calls"], required)
                    semantic.setdefault("callFields", {})[fid] = fields
                    for key in required:
                        if any(gov.digest([i, "effects", key]) not in fields for i in range(hit["count"])):
                            semantic.setdefault("missingEffects", {}).setdefault(fid, []).append(key)
        verified.append(fid)
    if semantic is not None:
        causal_order.capture(request.get("causalGroups", []), trace["hits"], semantic)
        causal_order.capture_links(request.get("dataLinks", []), trace["hits"], semantic)
    return sorted(verified)


def retain(previous, current, pid):
    for key, values in previous.items():
        if key in ("missingEffects", "callFields"):
            continue
        for name, value in values.items():
            if key == "calls" and name in previous.get("missingEffects", {}):
                retained = _preserves_calls(previous, name, current.get("callFields", {}).get(name, {}))
            else:
                retained = current.get(key, {}).get(name) == value
            gov.require(retained, "source execution changed: " + pid)


def summarize(project, paths, receipts, current):
    checks = project.get("factChecks", {})
    rows = []
    for path in paths:
        pid = path["id"]
        for fid, check in checks.get(path["caseId"], {}).items():
            measured = current and path["status"] == "PASS"
            proven = check["kind"] != "trace" or fid in receipts.get(pid, [])
            rows.append(dict(pathId=pid, caseId=path["caseId"], factRef=fid, basis=check["kind"],
                             status="VERIFIED" if measured and proven else "UNVERIFIED"))
    return rows


def bindings(project, declarations):
    """Map a source fact to one or more independently declared production sites."""
    known = {fid for rows in project.get("factChecks", {}).values() for fid, row in rows.items()
             if row["kind"] == "trace"}
    gov.require(isinstance(declarations, dict) and declarations.keys() <= known, "unknown target binding")
    for sites in declarations.values():
        gov.require(isinstance(sites, list) and sites, "missing target sites")
        for site in sites:
            gov.require(isinstance(site, dict) and site.keys() == {"file", "symbol"}, "invalid target site")
            gov.text(site["file"], "target file")
            gov.text(site["symbol"], "target symbol")
        gov.require(len(set(map(gov.digest, sites))) == len(sites), "duplicate target site")
    return declarations


def target_request(project, spec, token):
    facts = _facts(project, spec)
    sites = {fid: project["targetBindings"][fid] for fid, fact in facts.items()
             if "outputChannel" in fact and fid in project.get("targetBindings", {})}
    if not sites:
        return {}
    binding = dict(verificationId=token, side="target", caseId=spec["id"],
                   inputSha256=gov.digest(spec["input"]), actionsSha256=gov.digest(spec["actions"]), sites=sites)
    if "stateId" in spec:
        binding["stateId"] = spec["stateId"]
    effects = {fid: facts[fid]["effectKeys"] for fid in sites if "effectKeys" in facts[fid]}
    result = dict(targetTrace=binding, **({"effectKeys": effects} if effects else {}))
    result.update(_dependencies(project, spec))
    return result


def single_hits(target, files, folder, spec, semantic=None, differences=None, effects=None):
    request = gov.read(folder / "request.json")
    response, _ = observation_sources.resolve(folder, spec, "target", gov.read(folder / "response.json"),
                                               request.get("evidenceContext"), inline=True)
    return target_hits(target, files, request, response, semantic, differences, effects)


def target_hits(root, files, request, response, semantic=None, differences=None, effects=None):
    """Verify a fresh call receipt against the selected implementation and the paired value."""
    trace, binding = response.get("targetTrace"), request.get("targetTrace")
    if not trace or not binding:
        return {}
    gov.require(isinstance(trace, dict) and isinstance(trace.get("hits"), dict)
                and all(gov.same(trace.get(k), v) for k, v in binding.items() if k != "sites"),
                "stale or mismatched target trace")
    case_quality.completed(response)
    case_quality.completed(trace)
    _execution(request, response, trace)
    verified = {}
    bound = {}
    invalid = False
    for fid, hits in trace["hits"].items():
        try:
            value = response["observations"].get("fact:" + fid)
            sites = _verified_sites(root, files, binding["sites"].get(fid), hits, value)
            for hit in hits:
                _bound_hit(trace, hit)
            bound[fid] = hits
            matched = semantic is None or _matching_calls(fid, semantic, hits, differences)
            if matched:
                verified[fid] = sites
            if effects is not None and semantic is not None:
                keys = request.get("effectKeys", {}).get(fid, [])
                if keys:
                    effects[fid] = _effect_status(semantic, fid, hits, keys)
        except (ValueError, OSError, KeyError, TypeError, AttributeError, RuntimeError):
            if differences is None:
                raise
            # An incomplete receipt cannot certify a path or hide a separately measured difference.
            invalid = True
    if semantic is not None:
        causal_order.compare(request.get("causalGroups", []), bound, semantic, verified, differences)
        causal_order.compare_links(request.get("dataLinks", []), bound, semantic, verified, differences)
    if invalid and effects is not None:
        effects.clear()
    return {} if invalid else verified


def _effect_status(source, fid, hits, keys):
    """Compare each call index across all production sites without weakening sequence checks."""
    count = source.get("counts", {}).get(fid, 0)
    frozen = source.get("callFields", {}).get(fid, {})
    if not count or any(h["count"] != count for h in hits):
        return {}
    observed = [_call_fields(h["calls"]) if _calls(h) else {} for h in hits]
    result = {}
    for key in keys:
        statuses = []
        for index in range(count):
            field = gov.digest([index, "effects", key])
            arguments = gov.digest([index, "arguments"])
            if field not in frozen:
                status = "MISSING"
            elif any(arguments in row and row[arguments] != frozen.get(arguments) for row in observed):
                status = "DIFFERENCE"
            elif any(field in row and row[field] != frozen[field] for row in observed):
                status = "DIFFERENCE"
            elif any(field not in row for row in observed):
                status = "MISSING"
            else:
                status = "VERIFIED"
            statuses.append(status)
        result[key] = statuses
    return result


def _verified_sites(root, files, sites, hits, value):
    gov.require(sites and isinstance(hits, list) and len(hits) == len(sites)
                and case_quality.measurement_strength(value) == "behavior", "incomplete target hits")
    seen = []
    for hit in hits:
        case_quality.completed(hit)
        name, symbol, line = hit["file"], hit["symbol"], hit["line"]
        site = dict(file=name, symbol=symbol)
        gov.require(site in sites and site not in seen and name in files and not gov.is_control_path(name)
                    and type(hit["count"]) is int and hit["count"] > 0
                    and hit.get("observedSha256") == gov.digest(value), "unbound target hit")
        path = gov.local(root, name)
        raw = path.read_bytes()
        gov.require(hashlib.sha256(raw).hexdigest() == hit["sha256"]
                    and entry_scanners.executable_site(path, raw, line, symbol), "wrong target implementation")
        seen.append(site)
    return seen


def _matching_calls(fid, semantic, hits, differences):
    count = semantic.get("counts", {}).get(fid)
    stamp = semantic.get("calls", {}).get(fid)
    complete = bool(stamp) and fid not in semantic.get("missingEffects", {})
    for hit in hits:
        if count is not None and hit["count"] != count:
            if differences is not None:
                differences.add(fid)
            return False
        calls = _calls(hit)
        if stamp and calls and calls != stamp:
            missing = semantic.get("missingEffects", {}).get(fid)
            if missing and _preserves_calls(semantic, fid, _call_fields(hit["calls"], missing)):
                # A target observation cannot supply the missing source baseline.
                continue
            if differences is not None:
                differences.add(fid)
            return False
        complete = complete and bool(calls)
    return complete


def behavior_coverage(facts, paths, specs, hits):
    """A trace proves a call. Its separate channel must pass the paired comparison."""
    channels = {p["id"]: p.get("channels", []) for p in specs}
    files = {p["id"]: p.get("targetFiles", []) for p in paths}
    rows = []
    for fact in facts:
        if fact["basis"] != "trace":
            continue
        pid = fact["pathId"]
        key = "fact:" + fact["factRef"]
        status = "UNVERIFIED"
        if fact["status"] == "VERIFIED":
            status = "VERIFIED" if (key in channels.get(pid, []) and files.get(pid)
                                    and hits.get(pid, {}).get(fact["factRef"])) else "MISSING"
        rows.append(dict(pathId=pid, caseId=fact["caseId"], factRef=fact["factRef"],
                         channel=key, targetFiles=files.get(pid, []), status=status))
        if key in channels.get(pid, []):
            rows[-1]["targetSites"] = hits.get(pid, {}).get(fact["factRef"], [])
    return rows
