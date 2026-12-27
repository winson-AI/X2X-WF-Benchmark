"""Propose inputs without inventing source results or changing frozen cases."""
from collections import defaultdict
from itertools import combinations
import hashlib

import branch_witnesses
import case_quality
import entry_scanners
import governance as gov
from governance import digest, require
import scenario_inputs


def context(case):
    anchor = case.get("anchor") or {}
    return [anchor.get("file"), anchor.get("symbol"), anchor.get("line"), case.get("stateId"),
            case.get("actions", []), case.get("runtimeSession"), case.get("buildGroups"),
            case.get("inputBinding", {}).get("sourceBuildSha256")]


def sample(case):
    return digest([context(case), case["input"]])


def _boundaries(cases):
    # A change of ordering suggests a tie. Keep all other values from a real sample.
    groups = defaultdict(list)
    for case in cases:
        for path, values in scenario_inputs.boundary_inputs(case):
            yield case, values, dict(kind="condition", fields=[path])
        if isinstance(case["input"], dict):
            groups[digest(context(case))].append(case)
    for group in groups.values():
        pairs = defaultdict(dict)
        for case in group:
            values = case["input"]
            numeric = sorted(k for k, v in values.items() if type(v) in (int, float))
            for a, b in combinations(numeric[:32], 2):
                if values[a] != values[b]:
                    pairs[a, b].setdefault(values[a] > values[b], case)
        for (a, b), examples in pairs.items():
            if len(examples) == 2:
                for case in examples.values():
                    values = case["input"]
                    yield case, {**values, a: values[b]}, dict(kind="equality", fields=[a, b])


def _fields_preserved(before, after):
    def selector(rule):
        return {k: v for k, v in rule.items() if k not in ("expected", "before")}

    return all(key in after and selector(rule) == selector(after[key])
               and ("before" not in rule or "before" in after[key]) for key, rule in before.items())


def _covers(original, candidate, project=None):
    """Keep the original observation requirements without copying business answers."""
    for key in ("causalGroups", "effectChecks", "dataLinks"):
        checks = (project or {}).get(key, {})
        if any(check not in checks.get(candidate["id"], []) for check in checks.get(original["id"], [])):
            return False
    if not (set(original["channels"]) <= set(candidate["channels"])
            and set(original.get("factRefs", [])) <= set(candidate.get("factRefs", []))
            and case_quality.output_refs(original, True) <= case_quality.output_refs(candidate, True)):
        return False
    for key in ("layoutChecks", "visualChecks"):
        if key in original and (key not in candidate or not case_quality.retains_fidelity(
                key, original[key], candidate[key])):
            return False
    for key in ("interactionCoverage", "observationAgreement", "observationSources"):
        if key in original and digest(original[key]) != digest(candidate.get(key)):
            return False
    if not _fields_preserved(original.get("fieldChecks", {}), candidate.get("fieldChecks", {})):
        return False
    checks = original.get("actionChecks", [])
    actual = candidate.get("actionChecks", [])
    if checks and len(actual) != len(candidate["actions"]):
        return False
    if any(step.keys() & {"event", "effectLinks"} for step in checks):
        if not gov.same(original["actions"], candidate["actions"]) or any(
                not gov.same(before.get(key), after.get(key)) for before, after in zip(checks, actual)
                for key in ("event", "effectLinks") if key in before):
            return False
    if original["actions"] == candidate["actions"]:
        for before, after in zip(checks, actual):
            if not _fields_preserved(before["after"], after["after"]) or any(
                    before[side] != after[side] for side in ("source", "target")):
                return False
    return True


def source_samples(cases, root, sources, conditions, checks, unresolved=None, gaps=()):
    """An adapter can contribute pinned branch witnesses for any language or runtime."""
    require(isinstance(conditions, (list, tuple)), "sourceConditions must be a list")
    raw_files = {}

    def read(name):
        if name not in raw_files:
            raw = gov.local(root, name).read_bytes()
            require(hashlib.sha256(raw).hexdigest() == sources[name], "changed condition source")
            raw_files[name] = raw
        return raw_files[name]

    def gap(case, name, line, column, reason):
        if unresolved is not None:
            for outcome in (True, False):
                sites = branch_witnesses.obligation(name, sources[name], line, column, outcome)
                unresolved.append((case, reason, sites))

    require(isinstance(gaps, (tuple, list)), "invalid analysis gaps")
    for item in gaps:
        require(isinstance(item, dict) and item.keys() == {"caseId", "file", "sha256", "line", "column", "evidence"}
                and isinstance(item["caseId"], str) and item["caseId"] in cases, "invalid analysis gap")
        case = cases[item["caseId"]]
        name, line, column = item["file"], item["line"], item["column"]
        require(isinstance(name, str) and name == case["anchor"].get("file") and name in sources
                and sources[name] == item["sha256"] and type(line) is int and type(column) is int
                and 0 < line <= len(read(name).splitlines()) and 0 <= column < len(read(name).splitlines()[line-1]),
                "unbound analysis gap")
        case_quality.evidence_text(item["evidence"], "analysis gap evidence")
        gap(case, name, line, column, "analysis-adapter")

    for row in conditions:
        require(isinstance(row, dict) and row.keys() - {"column", "outcome", "caller"} == {"caseId", "file", "sha256", "line", "input", "evidence"}
                and isinstance(row["caseId"], str) and row["caseId"] in cases, "invalid branch witness")
        case = cases[row["caseId"]]
        name, line = row["file"], row["line"]
        require(isinstance(name, str) and name in sources and sources[name] == row["sha256"]
                and type(line) is int and 0 < line <= len(read(name).splitlines()),
                "unbound branch witness")
        require(name == case["anchor"].get("file") or any(
                fact["file"] == name and fact["line"] == line for fact in checks.get(case["id"], {}).values()),
                "branch witness unrelated to case")
        case_quality.evidence_text(row["evidence"], "source condition evidence")
        reason = dict(kind="source-branch", file=name, line=line, evidence=row["evidence"])
        if row.keys() & {"outcome", "column", "caller"}:
            column = row.get("column", 0)
            caller = row.get("caller")
            if "caller" in row:
                lines = read(name).splitlines()
                require(isinstance(caller, dict) and caller.keys() == {"line", "column"}
                        and type(caller["line"]) is int and 0 < caller["line"] <= len(lines)
                        and type(caller["column"]) is int and 0 <= caller["column"] < len(lines[caller["line"] - 1]),
                        "unbound branch caller")
            reason["branches"] = branch_witnesses.obligation(
                name, sources[name], line, column, row.get("outcome"), caller=caller)
            require(column < len(read(name).splitlines()[line - 1]), "branch column outside source line")
        yield case, row["input"], reason
    scanned, guards, partial, seen = {}, {}, {}, set()
    failures = defaultdict(list)
    witnesses = defaultdict(set)
    pending = {}
    for case in cases.values():
        anchor, values = case["anchor"], case["input"]
        name = anchor.get("file")
        key = digest(context(case))
        if name not in sources:
            continue
        if name not in scanned:
            scanned[name] = entry_scanners.conditions(name, read(name))
            partial[name] = {}
            guards[name] = branch_witnesses.guards(name, read(name), issues=failures[name], partial=partial[name])
        if failures[name] and unresolved is not None:
            unresolved.append((case, failures[name][0], {}))
        for line, column, kind in partial[name].get(anchor["symbol"], []):
            gap(case, name, line, column, "analysis-" + kind)
        for index, (guard, params) in enumerate(guards[name].get(anchor["symbol"], [])):
            issues = []
            inputs = values if isinstance(values, dict) else {}
            for proposed, outcome in branch_witnesses.samples(
                    guard, params, inputs, seen=witnesses[key, index], issues=issues):
                branches = branch_witnesses.obligations(name, sources[name], guard, outcome)
                yield case, proposed, dict(kind="compound", file=name, line=guard.test.lineno, branches=branches)
            # Keep the initial gap stable when a later input supplies the missing arm.
            missing = [v for v in (True, False) if ("outcome", v) not in witnesses[key, index]]
            if missing:
                pending.setdefault((key, index), (case, guard, issues[0] if issues else "missing-outcome", missing))
        if not isinstance(values, dict):
            continue
        for line, fields, limit in scanned[name].get(anchor["symbol"], []):
            # An optional or absent field in the first sample says nothing about later inputs.
            guard = key, line, tuple(fields), limit
            if guard in seen or not all(type(values.get(k)) is int for k in fields):
                continue
            seen.add(guard)
            # Move all operands together so a second input cannot mask the bound.
            for offset in (-1, 0, 1):
                yield case, {**values, **dict.fromkeys(fields, limit + offset)}, dict(
                    kind="source-boundary", file=name, line=line, fields=fields)


    if unresolved is not None:
        for case, guard, reason, missing in pending.values():
            name = case["anchor"]["file"]
            for outcome in missing:
                sites = branch_witnesses.obligations(name, sources[name], guard, outcome)
                unresolved.append((case, reason, sites))


def plan(cases, rules, *, root=None, sources=None, conditions=(), checks=None, project=None, gaps=(), domains=()):
    """Keep source conditions and reviewed samples separate from input-only suggestions."""
    require(isinstance(rules, list), "riskScenarios must be a list")
    known = {c["id"]: c for c in cases if "input" in c and (c.get("anchor") or {}).get("symbol")}
    tested = defaultdict(list)
    for case in known.values():
        tested[sample(case)].append(case)
    rows = {}

    def add(case, proposal, reason, required):
        key = sample(proposal)
        if not required and (key in rows or key in tested):
            return
        matches = [c["id"] for c in tested[key] if _covers(case, c, project)]
        if key in rows:
            # A shared sample still has to satisfy every origin's measurement obligations.
            if "branches" in reason:
                merged = rows[key].setdefault("branches", {})
                for bid, site in reason["branches"].items():
                    require(merged.setdefault(bid, site) == site, "conflicting branch outcomes")
            rows[key]["matchingCaseIds"] = [cid for cid in rows[key]["matchingCaseIds"] if cid in matches]
            return
        rows[key] = dict(reason, sampleSha256=key, caseId=case["id"], required=required,
                         matchingCaseIds=matches, input=proposal["input"], actions=proposal["actions"],
                         stateId=proposal.get("stateId"), requires=["sourceEvidence", "expected", "targetReplay"])

    for rule in rules:
        require(isinstance(rule, dict) and {"caseId", "input", "evidence"} <= rule.keys()
                <= {"caseId", "input", "evidence", "actions", "stateId"}
                and isinstance(rule["caseId"], str) and rule["caseId"] in known,
                "invalid risk scenario")
        case = known[rule["caseId"]]
        case_quality.evidence_text(rule["evidence"], "risk evidence")
        proposed = dict(case, **{k: rule[k] for k in ("input", "actions", "stateId") if k in rule})
        require(isinstance(proposed["actions"], list) and sample(proposed) not in rows,
                "invalid or duplicate risk scenario")
        add(case, proposed, dict(kind="reviewed", evidence=rule["evidence"]), True)
    # A class groups reviewed examples for reporting. It never substitutes one input for another.
    require(isinstance(domains, (list, tuple)), "invalid input domains")
    for domain in domains:
        require(isinstance(domain, dict) and domain.keys() == {"caseId", "classes", "evidence"}
                and isinstance(domain["caseId"], str) and domain["caseId"] in known
                and isinstance(domain["classes"], dict) and domain["classes"], "invalid input domain")
        case_quality.evidence_text(domain["evidence"], "domain evidence")
        case = known[domain["caseId"]]
        require(all(isinstance(inputs, list) and inputs for inputs in domain["classes"].values())
                and sum(map(len, domain["classes"].values())) <= 64, "invalid domain size")
        for label, inputs in domain["classes"].items():
            gov.text(label, "business class")
            for values in inputs:
                proposal = dict(case, input=values)
                add(case, proposal, dict(kind="domain"), True)
                labels = rows[sample(proposal)].setdefault("businessClasses", [])
                if label not in labels:
                    labels.append(label)
    if root is not None:
        unresolved = []
        for case, values, reason in source_samples(known, root, sources, conditions, checks or {}, unresolved, gaps):
            add(case, dict(case, input=values), reason, True)
        # An adapter may provide the entire chain on one input. Runtime hits remain mandatory.
        samples = list(rows.values())
        for case, reason, sites in unresolved:
            matches = [cid for row in samples if sites and all(row.get("branches", {}).get(k) == v for k, v in sites.items())
                       for cid in row["matchingCaseIds"] if context(known[cid]) == context(case) and _covers(case, known[cid], project)]
            identity = digest([context(case), "unresolved", [(k, v["outcome"]) for k, v in sites.items()]])
            if identity in rows:
                rows[identity]["matchingCaseIds"] = sorted(set(rows[identity]["matchingCaseIds"]).intersection(matches))
                continue
            rows[identity] = dict(kind="unresolved", reason=reason, caseId=case["id"], required=True,
                                  sampleSha256=identity, branches=sites, matchingCaseIds=sorted(set(matches)))
    limit = len(rows) + 32
    for case, values, reason in _boundaries(known.values()):
        add(case, dict(case, input=values), reason, False)
        if len(rows) >= limit:
            break
    return list(rows.values())


def correct(rows, cases, corrections, project=None):
    """Attach a reviewed alternative without rewriting the initial input or oracle."""
    require(isinstance(corrections, list), "invalid branch corrections")
    inventory = {c["id"]: c for c in cases}
    risks = {r["sampleSha256"]: r for r in rows if r.get("branches") and r["required"]}
    for rule in corrections:
        require(isinstance(rule, dict) and set(rule) == {"sampleSha256", "caseId", "replacementCaseId", "evidence"}
                and all(isinstance(v, str) for v in rule.values()), "invalid branch correction")
        case_quality.evidence_text(rule["evidence"], "branch correction evidence")
        cid, replacement = rule["caseId"], rule["replacementCaseId"]
        row = risks.get(rule["sampleSha256"])
        require(row and cid in row["matchingCaseIds"] and replacement in inventory,
                "unbound branch correction")
        old, new = inventory[cid], inventory[replacement]
        if "correction" in row:
            previous = row["correction"]
            history = row.setdefault("correctionHistory", [])
            require(previous["caseId"] == cid and all(
                sample(inventory[r["replacementCaseId"]]) != sample(new) for r in [*history, previous]),
                "repeated or unrelated branch correction")
            history.append(previous)
        require(digest(context(old)) == digest(context(new)) and sample(old) != sample(new)
                and _covers(old, new, project), "invalid replacement sample")
        row["correction"] = dict(caseId=cid, replacementCaseId=replacement, evidenceSha256=digest(rule["evidence"]))
    for cid in {r["replacementCaseId"] for r in corrections}:
        obligations = {}
        for row in risks.values():
            if cid in branch_witnesses.participants(row):
                for key, site in row["branches"].items():
                    require(obligations.setdefault(key, site) == site, "conflicting replacement outcomes")


def summary(project, paths, current, *, behavior=(), evidence=None):
    passed = {p["caseId"] for p in paths if current and p["status"] == "PASS"}
    passed.difference_update(p["caseId"] for p in paths if p["status"] != "PASS" or any(
        dim["status"] not in ("PASS", "N/A") for dim in p.get("dimensions", {}).values()))
    passed.difference_update(row["caseId"] for row in behavior if row["status"] != "VERIFIED")
    result = []
    for row in project.get("riskScenarios", []):
        # Do not repeat private sample values, actions or notes in diagnostics.
        item = {k: v for k, v in row.items() if k not in {"input", "actions", "stateId", "evidence"}}
        eligible = passed.intersection(row["matchingCaseIds"])
        if branches := row.get("branches"):
            missing, conflicts = set(), set()
            for path in paths:
                hits = (evidence or {}).get(path["id"], {}).get("branches", {})
                cid = path["caseId"]
                if not all(hits.get(k) is v["outcome"] for k, v in branches.items()):
                    missing.add(cid)
                    if current and cid in branch_witnesses.participants(row) and any(
                            k in hits and hits[k] is not v["outcome"] for k, v in branches.items()):
                        conflicts.add(cid)
            observed = {p["caseId"] for p in paths if current and p["caseId"] in row["matchingCaseIds"]} - missing
            eligible.intersection_update(observed)
            if conflicts and not observed:
                item["conflictingCaseIds"] = sorted(conflicts)
                correction = row.get("correction", {})
                original = correction.get("caseId")
                alternate = correction.get("replacementCaseId")
                prior = {original, *(r["replacementCaseId"] for r in row.get("correctionHistory", []))}
                if prior <= conflicts and prior | {alternate} <= passed and alternate not in missing:
                    eligible.add(alternate)
                    item["correctedBy"] = alternate
            item["branchVerified"] = bool(observed or eligible)
        item["status"] = ("VERIFIED" if eligible else
                          "UNVERIFIED" if row["required"] else "CANDIDATE")
        result.append(item)
    return result
