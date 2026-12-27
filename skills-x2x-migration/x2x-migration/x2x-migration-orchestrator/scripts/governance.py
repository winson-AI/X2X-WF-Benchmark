"""X2X 分片计划冻结、独立证据和事件管理，仅使用标准库。"""
from __future__ import annotations

from contextlib import contextmanager
from collections import Counter
import hashlib
import json
import math
import os
import re
from pathlib import Path
import xml.etree.ElementTree as ET


DIMENSIONS = ("ui", "logic", "adhesive", "resource")
FACETS = {
    "api": ("request", "response", "errors", "stateEffects"),
    "data": ("sources", "fetchConditions", "derivedFields", "invalidation"),
    "telemetry": ("event", "parameters", "trigger", "count"),
    "visual": ("page", "state", "coverage", "baseline"),
}


def require(condition, message):
    if not condition:
        raise ValueError(message)


def text(value, field):
    require(isinstance(value, str) and value.strip() and not value.startswith(("TODO", "{{")),
            f"missing {field}")
    return value


def digest(obj):
    return hashlib.sha256(json.dumps(obj, ensure_ascii=False, sort_keys=True, allow_nan=False,
                                     separators=(",", ":")).encode()).hexdigest()


def same(left, right):
    """Compare JSON values without treating true as 1 or 1.0 as 1."""
    return digest(left) == digest(right)


def has_symbol(data, symbol):
    """Match a literal anchor without accepting a fragment of an identifier."""
    left = r"(?<!\w)" if re.match(r"\w", symbol) else ""
    right = r"(?!\w)" if re.search(r"\w$", symbol) else ""
    return re.search(left + re.escape(symbol) + right, data.decode("utf-8", errors="replace")) is not None


def sha(path):
    h = hashlib.sha256()
    with path.open("rb") as fp:
        for block in iter(lambda: fp.read(1024 * 1024), b""):
            h.update(block)
    return h.hexdigest()


def manifest(root):
    """Inventory an isolated execution tree without following links."""
    require(not root.is_symlink(), "unexpected symlink: " + str(root))
    files = {}
    for file in sorted(root.rglob("*")):
        require(not file.is_symlink(), "unexpected symlink: " + str(file))
        if file.is_file():
            files[file.relative_to(root).as_posix()] = sha(file)
    return files


def local(root, name):
    p = Path(text(name, "relative path"))
    require(not p.is_absolute() and ".." not in p.parts and p.as_posix() == name
            and p.parts, f"unsafe path: {name}")
    dest = root.resolve() / p
    try:
        resolved = dest.resolve()
    except RuntimeError as exc:
        # A symlink loop must be reported as invalid evidence, like any other link.
        raise ValueError(f"symlink not allowed: {name}") from exc
    require(resolved == dest, f"symlink not allowed: {name}")
    return dest


def is_control_path(name):
    """Keep current and historical controller workspaces out of production paths."""
    top = Path(name).parts[0]
    return top.casefold() == ".git" or bool(
        re.fullmatch(r"\.[a-z][a-z0-9-]{0,39}2[a-z][a-z0-9-]{0,39}", top, re.I))


def artifact(root, ref):
    require(isinstance(ref, dict), "missing artifact reference")
    path = local(root, ref.get("path"))
    require(path.is_file() and path.stat().st_size and sha(path) == ref.get("sha256"),
            "invalid raw evidence: " + ref["path"])
    return path


def strict_json(raw):
    """Never let duplicate members or nonfinite numbers select an ambiguous observation."""
    def unique(pairs):
        obj = dict(pairs)
        require(len(obj) == len(pairs), "duplicate JSON key")
        return obj

    def finite(token):
        number = float(token)
        require(math.isfinite(number), "nonfinite JSON number")
        return number

    return json.loads(raw, object_pairs_hook=unique, parse_float=finite, parse_constant=finite)


def read(path):
    obj = strict_json(path.read_text(encoding="utf-8"))
    require(isinstance(obj, dict), f"object required: {path}")
    return obj


def shard_hashes(root, contract):
    return {ref["path"]: sha(local(root, ref["path"])) for ref in contract.get("contractShards", [])}


def draft(contract, rows):
    tasks, cases = [], []
    for s in contract["slices"]:
        for aid in s["acceptanceIds"]:
            tasks.append(dict(id="TASK-" + aid, sliceId=s["id"], acceptanceId=aid,
                              requirement="", scenario="", author="", writeFiles=[],
                              dimensions=dict.fromkeys(DIMENSIONS, ""), dependsOn=[]))
    for i, row in enumerate(rows, 1):
        cases.append(dict(row, id=f"PATH-{i:04}", steps=[], assertion="",
                          testIds=[], assets=[], facets={}))
    return {"artifactKind": "plan", "testDesigner": "", "tasks": tasks, "paths": cases}


def check_ids(row):
    return row.get("checkIds", row.get("evidenceIds", []))


def key(row):
    return tuple(row[k] for k in ("acceptanceId", "acceptanceCheckId", "kind", "target"))


def waves(tasks):
    """Only schedule independent, non-overlapping writers within one slice."""
    pending = {t["id"]: t for t in tasks}
    batches = []
    while pending:
        batch, locked, busy = [], set(), set()
        for name, task in pending.items():
            files = {f.casefold() for f in task["writeFiles"]}
            resources = set(task.get("exclusiveResources", []))
            if busy & resources:
                continue
            if locked & files or pending.keys() & set(task["dependsOn"]):
                continue
            batch.append(name)
            locked.update(files)
            busy.update(resources)
        require(batch, "task dependency cycle")
        for name in batch:
            del pending[name]
        batches.append(batch)
    return batches


def validate_plan(plan, model, rows, target, root, endpoints=None):
    import evidence
    require(plan.get("artifactKind") == "plan", "expected plan")
    designer = text(plan["testDesigner"], "test designer")
    owners = model["ownerByAcceptance"]
    tasks = plan["tasks"]
    task_ids, covered = {}, set()
    for t in tasks:
        name = text(t["id"], "task id")
        require(name not in task_ids, "duplicate task")
        task_ids[name] = t["sliceId"]
        aid = t["acceptanceId"]
        require(owners[aid] == t["sliceId"], f"wrong task owner: {aid}")
        covered.add(aid)
        require(text(t["author"], "author") != designer, "test designer must be independent")
        for field in ("requirement", "scenario"):
            text(t[field], field)
        for dim in DIMENSIONS:
            note = text(t["dimensions"][dim], dim)
            require(note.upper() not in ("NA", "N/A"), f"explain N/A: {dim}")
        require(isinstance(t["writeFiles"], list), "writeFiles must be an array")
        if not t["writeFiles"]:
            text(t.get("reuseEvidence"), "read-only reuse evidence")
        resources = t.get("exclusiveResources", [])
        require(isinstance(resources, list), "exclusiveResources must be an array")
        for resource in resources:
            text(resource, "resource lock")
        for name in t["writeFiles"]:
            f = local(target, name)
            require(not f.is_dir() and not is_control_path(name)
                    and root.resolve() not in f.parents and f != root.resolve(),
                    f"invalid task target: {name}")
    require(covered == owners.keys(), "incomplete task coverage")
    for t in tasks:
        require(isinstance(t["dependsOn"], list) and all(
            task_ids[d] == t["sliceId"] for d in t["dependsOn"]),
            "task dependencies must be local; use slice DAG for cross-slice edges")
    waves(tasks)
    expected = {key(r) for r in rows}
    seen, ids = set(), set()
    for p in plan["paths"]:
        pid = text(p["id"], "path id")
        require(pid not in ids and key(p) in expected, f"duplicate or uncontracted path: {pid}")
        ids.add(pid)
        seen.add(key(p))
        require(isinstance(p["steps"], list) and p["steps"], "empty test steps")
        for step in p["steps"]:
            text(step, "test step")
        text(p["assertion"], "assertion")
        require(isinstance(p["testIds"], list) and isinstance(p["assets"], list),
                "testIds and assets must be arrays")
        if p["kind"] == "unit-test":
            require(p["testIds"] and p["assets"], "unit path needs frozen tests and assets")
        for test_id in p["testIds"]:
            require(text(test_id, "test ID").count("#") == 1 and all(test_id.split("#")),
                    "JUnit ID must be classname#name")
        for a in p["assets"]:
            require(sha(local(root, a["path"])) == a["sha256"], "test asset hash changed")
            if "target" in a:
                require(any(a["target"] in t["writeFiles"] and t["acceptanceId"] == p["acceptanceId"]
                            for t in tasks), "unowned test destination")
        for facet, facts in p["facets"].items():
            for field in FACETS[facet]:
                text(facts[field], f"{facet}.{field}")
            if facet == "visual":
                require(facts["coverage"] in ("viewport", "scroll"), "invalid visual coverage")
    require(seen == expected, "missing check/target test coverage")
    report = evidence.preflight(plan["paths"], endpoints or {}, root)
    require(not report["issues"], "observation capability gaps: " + json.dumps(report["issues"]))


def baseline(plan, target, aids):
    files = {f for t in plan["tasks"] if t["acceptanceId"] in aids for f in t["writeFiles"]}
    return {name: sha(local(target, name)) if local(target, name).is_file() else None
            for name in sorted(files)}


def ledger_entries(root):
    ledger = read(local(root, "implementation_ledger.json"))
    entries = ledger.get("entries")
    require(isinstance(entries, list), "implementation_ledger.entries must be an array")
    by_id = {}
    for index, entry in enumerate(entries):
        require(isinstance(entry, dict), f"implementation_ledger.entries[{index}] must be an object")
        aid = text(entry.get("acceptanceId"), f"implementation_ledger.entries[{index}].acceptanceId")
        require(aid not in by_id, f"duplicate ledger acceptance entry: {aid}")
        by_id[aid] = entry
    if ledger.get("artifactKind") == "mobile.implementation_ledger":
        from validate_migration_artifacts import mobile_validator
        return mobile_validator().production_entries(ledger, by_id)
    return by_id


def production_files(state, aid):
    """The executed implementation can include files the task must never edit."""
    return set(state.get("productionBindings", {}).get(aid, {}).get("files", {}))


def test_asset_ids(root, plan):
    from implementation_trace import file_ids, test_files
    return file_ids(root.parent, test_files(root, root.parent, plan))


def production_identity(entry, stamps=None):
    """Keep ownership and symbol references stable, independent of ledger ordering."""
    if stamps is None:
        refs = entry.get("targets", []) if entry["status"] == "implemented" else ()
        stamps = map(digest, refs)
    identity = [entry["acceptanceId"], entry["sliceId"], entry["status"], sorted(stamps)]
    for key in ("productionWiring", "productionReadiness"):
        if key in entry:
            identity.append([key, entry[key]])
    return digest(identity)


def production_target(ref):
    """Resolve the two ledger formats without letting conflicting field names choose a file."""
    item = ref if isinstance(ref, dict) else {"file": ref}
    name = text(item.get("path", item.get("file")), "production target")
    require(item.get("file", name) == name, "conflicting ledger target")
    return name, item


def _production_binding(target, entry):
    files, fixed = {}, []
    refs = entry.get("targets", []) if entry["status"] == "implemented" else ()
    for ref in refs:
        name, item = production_target(ref)
        if name not in files:
            path = local(target, name)
            require(not is_control_path(name) and all(part.casefold() != ".git" for part in Path(name).parts),
                    "invalid production mapping")
            require(path.is_file(), "missing production target: " + name)
            files[name] = sha(path)
        require(item.get("sha256", files[name]) == files[name], "production target changed: " + name)
        # A reviewed write may move a span or update its hash, never its file or symbol.
        fixed.append(digest({k: v for k, v in item.items()
                             if k not in {"sha256", "snippetSha256", "lineStart", "lineEnd", "line"}}))
    return dict(mapping=production_identity(entry), files=files, readonly=production_identity(entry, fixed))


def _check_shared_changes(root, plan, changes):
    """Only a later approved slice may supersede the earlier consumer's measured bytes."""
    by_slice, latest = {}, {}
    for task in plan["tasks"]:
        names = changes.keys() & set(task["writeFiles"])
        if names:
            by_slice.setdefault(task["sliceId"], set()).update(names)

    def collect(event):
        state = event["state"]
        action, _, owner = state["lastAction"].partition(":")
        if action == "slice_approved":
            for name in by_slice.get(owner, ()):
                latest[name] = state.get("baseline", {}).get(name)

    history(root, collect)
    for name, stamp in changes.items():
        require(latest.get(name) == stamp, "unapproved or read-only production changed: " + name)


def bind_production(state, plan, root, entries, aids, *, final=False, verify=False):
    """Bind implemented targets per acceptance without extending the write set."""
    from implementation_trace import file_ids
    target = root.parent
    bindings = state.get("productionBindings", {})
    pending, changes = {}, {}
    tests = test_asset_ids(root, plan)
    for aid in aids:
        require(aid in entries, "missing production entry: " + aid)
        current = _production_binding(target, entries[aid])
        require(not tests or tests.isdisjoint(file_ids(target, current["files"])),
                "test asset is not a production target: " + aid)
        if verify:
            require(current == bindings.get(aid), "production mapping changed during verification: " + aid)
            continue
        if final and aid in bindings:
            # Another slice can legitimately update a shared writer before full regression.
            prior = bindings[aid]
            if current["files"] == prior["files"]:
                require(current["mapping"] == prior["mapping"], "read-only production changed: " + aid)
            require(current["readonly"] == prior["readonly"], "production mapping changed: " + aid)
            changes.update({name: stamp for name, stamp in current["files"].items()
                            if stamp != prior["files"].get(name)})
        pending[aid] = current
    if changes:
        _check_shared_changes(root, plan, changes)
    if not verify:
        state["productionBindings"] = {**bindings, **pending}


def verify_assets(plan, target, root, aids):
    from scenario_inputs import validate
    for p in plan["paths"]:
        if p["acceptanceId"] in aids:
            validate(p, root)
            for a in p["assets"]:
                require(sha(local(root, a["path"])) == a["sha256"], "test asset hash changed")
                if "target" in a:
                    require(sha(local(target, a["target"])) == a["sha256"],
                            "delivered test differs from frozen asset")


def junit_ids(reports):
    ids = set()
    for path in reports:
        raw = path.read_bytes()
        require(b"<!DOCTYPE" not in raw.upper() and b"\x00" not in raw, "invalid JUnit XML")
        doc = ET.fromstring(raw)
        require(doc.tag in ("testsuite", "testsuites"), "not JUnit")
        cases = list(doc.iter("testcase"))
        require(cases, "zero tests")
        for suite in doc.iter("testsuite"):
            require(all(int(suite.get(k, "0")) == 0 for k in ("errors", "failures", "skipped")),
                    "failed or skipped suite")
            if "tests" in suite.attrib:
                require(int(suite.attrib["tests"]) == len(list(suite.iter("testcase"))),
                        "JUnit test count mismatch")
        for case in cases:
            require(not any(case.find(k) is not None for k in ("skipped", "failure", "error")),
                    "failed or skipped test")
            name = text(case.get("classname"), "classname") + "#" + text(case.get("name"), "test name")
            require(name not in ids, "duplicate test ID")
            ids.add(name)
    return ids


def verify_tests(plan, state, root, checks, aids):
    from case_quality import completed
    for p in plan["paths"]:
        if p["acceptanceId"] not in aids or not p["testIds"]:
            continue
        ids = set()
        for c in checks:
            if (c["kind"] != p["kind"] or c["target"] != p["target"] or
                    p["acceptanceId"] not in c["acceptanceIds"] or
                    p["acceptanceCheckId"] not in c["acceptanceCheckIds"] or
                    c["exitCode"] != 0 or not c["executed"]):
                continue
            log = local(root, c["logPath"])
            receipt = read(local(root, c["logPath"] + ".junit.json"))
            completed(receipt)
            completed(c)
            require(same(receipt["revision"], state["revision"]) and same(receipt["check"], c)
                    and sha(log) == c["logSha256"], "stale or mismatched JUnit receipt")
            reports = []
            for name, checksum in receipt["reports"].items():
                report = local(root, name)
                require(sha(report) == checksum, "JUnit XML hash changed")
                reports.append(report)
            ids.update(junit_ids(reports))
        require(set(p["testIds"]) <= ids, f"missing required tests for {p['id']}")


@contextmanager
def writer(root):
    import fcntl
    root.mkdir(parents=True, exist_ok=True)
    with local(root, "controller.lock").open("a+") as lock:
        fcntl.flock(lock, fcntl.LOCK_EX)
        yield


@contextmanager
def reader(root):
    import fcntl
    path = local(root, "controller.lock")
    if not path.exists():  # archived journals need no writable workspace
        yield
        return
    with path.open("rb") as lock:
        fcntl.flock(lock, fcntl.LOCK_SH)
        yield


def history(root, observe=None):
    folder = local(root, "events")
    previous = None
    last = None
    for number, path in enumerate(sorted(folder.glob("*.json")), 1):
        event = read(path)
        require(path.stem == f"{number:09d}" and event["state"]["revision"] == number
                and event["previous"] == previous, "broken event sequence")
        checksum = event.pop("sha256")
        require(digest(event) == checksum, "event hash mismatch")
        if observe:
            observe(event)
        previous, last = checksum, event
    return previous, last


def commit(paths, state, packet, write, *, scenarios=None):
    root = paths["migrationDir"]
    previous, last = history(root)
    require(state["revision"] == (last["state"]["revision"] if last else 0) + 1,
            "revision conflict; recover before retry")
    event = dict(previous=previous, state=state, packet=packet)
    if scenarios is not None:
        event["scenarioRound"] = scenarios
    event["sha256"] = digest(event)
    write(local(root, "events/%09d.json" % state["revision"]), event)
    project(paths, event, write)


def restore(source, dest):
    tmp = dest.with_suffix(".restore.tmp")
    tmp.write_bytes(source.read_bytes())
    os.replace(tmp, dest)


def project(paths, event, write):
    state = event["state"]
    if state["lastAction"].startswith("revision:"):
        root = paths["migrationDir"]
        restore(local(root, "frozen/" + state["contractSha256"] + ".json"),
                local(root, "migration_contract.json"))
    if event["packet"] is not None:
        write(paths["workPacket"], event["packet"])
    else:
        paths["workPacket"].unlink(missing_ok=True)
    write(paths["state"], event["state"])


def snapshot(root, file):
    checksum = sha(file)
    dst = local(root, "frozen/" + checksum + ".json")
    dst.parent.mkdir(exist_ok=True)
    if not dst.exists():
        tmp = dst.with_suffix(".tmp")
        tmp.write_bytes(file.read_bytes())
        os.replace(tmp, dst)
    require(sha(dst) == checksum, "invalid frozen copy")
    return checksum


def plan_for(root, state):
    path = local(root, "frozen/" + state["planSha256"] + ".json")
    require(sha(path) == state["planSha256"], "frozen plan changed")
    return read(path)


def scope(plan, aids):
    return {k: [item for item in plan[k] if item["acceptanceId"] in aids]
            for k in ("tasks", "paths")}


def bound(record, state):
    for k in ("revision", "contractSha256", "planSha256"):
        require(same(record[k], state[k]), "stale " + k)


def command_receipt(root, state, check):
    """Bind both the execution envelope and the recorded command to the current check."""
    from case_quality import completed
    log = local(root, check["logPath"])
    require(sha(log) == check["logSha256"], "changed log")
    receipt = read(local(root, check["logPath"] + ".receipt.json"))
    bound(receipt, state)
    require(same(receipt["check"], check), "mismatched command receipt")
    if check["executed"] and check["exitCode"] == 0:
        completed(check)
        completed(receipt)
    return receipt


def check_decision(record, state, subject):
    bound(record, state)
    require(record["status"] == "approved" and record["subjectSha256"] == digest(subject),
            "decision pending, rejected or stale")
    for field in ("questionId", "humanReply", "replyEvidence"):
        text(record[field], field)


def check_change(change, state, old, new, plan, updated, model):
    bound(change, state)
    for k in ("id", "reason", "evidence", "reviewer", "rollback"):
        text(change[k], k)
    require(change["candidateSha256"] == digest(new) and change["newPlanSha256"] == digest(updated),
            "approval does not match candidate")
    require(change["reviewer"] != text(change["author"], "CR author"), "independent CR review required")
    original, proposed = old.copy(), new.copy()
    before = original.pop("platformCapabilityDecisions", [])
    after = proposed.pop("platformCapabilityDecisions", [])
    require(same(original, proposed) and len(before) == len(after),
            "contract scope/behavior/acceptance change requires new analysis")
    fields = {"selectedRoute", "alternativesChecked", "sdkEvidence", "implementationPlan"}
    affected = set()
    for a, b in zip(before, after):
        if same(a, b):
            continue
        require(a["id"] == change["decisionId"] and
                same({k: v for k, v in a.items() if k not in fields},
                     {k: v for k, v in b.items() if k not in fields})
                and b["selectedRoute"] not in ("blocked", "out_of_scope"),
                "only the reviewed production route may change")
        affected.update(a["acceptanceIds"])
    for aid in model["ownerByAcceptance"]:
        if not same(scope(plan, [aid]), scope(updated, [aid])):
            affected.add(aid)
    require(affected and affected == set(change["affectedAcceptanceIds"]), "wrong change impact")
    require(plan["testDesigner"] == updated["testDesigner"], "retain test design ownership")
    subject = {k: v for k, v in change.items() if k != "decision"}
    if not same(updated["paths"], plan["paths"]) or change.get("decision") is not None:
        require(isinstance(change.get("decision"), dict), "test path change requires an approved decision")
        check_decision(change["decision"], state, subject)
    return affected


def independent_auditor(audit, state, plan):
    reviewer = text(audit["auditor"], "auditor").strip()
    require(reviewer not in {author.strip() for author in state["authors"]}
            and reviewer != plan["testDesigner"].strip(), "audit must be independent of authors")


def review(plan, state, root, final, audit):
    import audit_findings
    from case_quality import completed
    completed(audit)
    bound(audit, state)
    independent_auditor(audit, state, plan)
    require(audit["resultSha256"] == sha(final) and audit["status"] == "PASS"
            and audit["openFindings"] == [] and audit.get("findings", []) == [], "unresolved or stale audit")
    require(isinstance(audit["taskIds"], list) and len(audit["taskIds"]) == len(plan["tasks"])
            and set(audit["taskIds"]) == {t["id"] for t in plan["tasks"]}, "audit task coverage")
    for field in ("inventory", "reuse", "regression"):
        ref = audit[field]
        f = local(root, ref["path"])
        require(sha(f) == ref["sha256"] and f.stat().st_size, "missing audit evidence")
    return audit_findings.review(plan, state, root, audit)


def verify_observations(plan, state, root, checks, aids):
    from case_quality import completed
    required = {p["id"]: p for p in plan["paths"] if p["acceptanceId"] in aids and p["facets"]}
    if not required:
        return
    report = read(local(root, f"observations-r{state['revision']}.json"))
    completed(report)
    bound(report, state)
    require(set(report["paths"]) == required.keys(), "missing or extraneous facet observations")
    for pid, p in required.items():
        observed = report["paths"][pid]
        completed(observed)
        require(same(observed["actual"], p["facets"]), f"facet mismatch: {pid}")
        require(any(c["id"] == observed["checkId"] and c["kind"] == p["kind"]
                    and c["target"] == p["target"] and p["acceptanceId"] in c["acceptanceIds"]
                    and p["acceptanceCheckId"] in c["acceptanceCheckIds"]
                    and c["executed"] and c["exitCode"] == 0 for c in checks),
                f"missing executed facet check: {pid}")
        ref = observed["evidence"]
        file = local(root, ref["path"])
        require(sha(file) == ref["sha256"] and file.stat().st_size, "invalid observation evidence")


def timeline(root):
    """Read the authoritative history once for both controller and assessment views."""
    events = []
    actions = Counter()
    failures = Counter()
    changes = []
    implemented = set()

    def collect(event):
        nonlocal implemented
        state = event["state"]
        action, _, subject = state["lastAction"].partition(":")
        actions[action] += 1
        if action in {"slice_approved", "slice_rejected", "slice_needs_replan", "slice_evaluation",
                      "slice_externally_blocked"} or action.startswith("final_validation_"):
            events.append((event.get("scenarioRound"), state.get("baseline", {})))
        # Keep the closure actually reopened by the controller, including dependents.
        approved = {s["sliceId"] for s in state.get("sliceStates", []) if s["status"] == "implemented"}
        if implemented - approved:
            events.append((dict(reopened=implemented - approved), {}))
        implemented = approved
        if action in {"revision", "audit_findings", "iteration"}:
            changes.append(dict(revision=state["revision"], action=action, subject=subject,
                                planSha256=state["planSha256"]))
        if action in {"slice_rejected", "slice_needs_replan"}:
            for s in state["sliceStates"]:
                if s["sliceId"] == subject and s["lastFailureSignature"]:
                    failures[(subject, s["lastFailureSignature"])] += 1

    head, latest = history(root, collect)
    require(latest, "no recorded workflow")
    stats = dict(actions=dict(actions), changes=changes,
                 failures=[dict(sliceId=s, signature=f, count=count)
                           for (s, f), count in failures.most_common()])
    return head, latest["state"], events, stats


def retrospect(root, context=None, *, delivery=False):
    """Summarize recorded outcomes, never infer elapsed work or token costs."""
    import scenario_retrospect
    head, state, events, stats = timeline(root)
    report = scenario_retrospect.slice_summary(root, state, events, context, delivery=delivery)
    if "evaluation" in state:
        import slice_evaluation
        (report if delivery else stats)["evaluation"] = slice_evaluation.report(state)
    if delivery:
        return dict(revision=state["revision"], historySha256=head, **report)
    return dict(revision=state["revision"], workflowStatus=state["workflowStatus"],
                auditFindings=state.get("auditFindings", {}),
                scenarioRetrospect=report,
                historySha256=head, **stats,
                replanHistory=state["replanHistory"], pending=state["reopenQueue"],
                pendingReplays=state["pendingReplays"], records=state["records"])
