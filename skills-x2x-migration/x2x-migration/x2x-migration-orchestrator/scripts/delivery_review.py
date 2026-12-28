"""只读复核交付证据。缺失、漂移和待执行均不产生新的验收结论。"""
import argparse
import json
from pathlib import Path

import governance as gov
import implementation_trace
import skill_paths
import scope_audit
import metric_closure
import stability
import effect_delivery
import candidate_repair
import repair_context


_MISSING = (OSError, ValueError, TypeError, KeyError, AttributeError, RuntimeError,
            IndexError, skill_paths.NeedsInstall)


def _problem(reason, error=None, artifact=None):
    item = dict(reason=reason)
    if error is not None:
        item["condition"] = ("MISSING" if isinstance(error, FileNotFoundError) else
                             "UNREADABLE" if isinstance(error, OSError) else "INVALID")
    if artifact:
        item["artifact"] = artifact
    return item


def _stamp(path):
    if not path.exists():
        raise FileNotFoundError
    gov.require(path.is_file() and path.resolve() == path, "invalid evidence path")
    return gov.sha(path)


def _report(status, issues, ready, tasks=None):
    """Keep historical workflow status separate from the freshness of its proof."""
    items = []
    for pid, issue in sorted(issues.items()):
        reason = issue["reason"]
        actions = ["RESTORE", "RETEST", "REAUDIT"]
        if reason == "FINAL_REQUIRED":
            actions = actions[1:]
        elif reason in {"FAILED", "BLOCKED"}:
            actions[0] = "RESOLVE"
        elif reason == "AUDIT":
            actions = ["RESTORE", "REAUDIT"]
        item = dict(issue, actions=actions)
        if pid:
            item["pathId"] = pid
            if tasks:
                item.update(tasks[pid])
        items.append(item)
    return dict(historicalStatus=status, evidenceStatus=ready, checklist=items)


def unknown(status, reason):
    return _report(status, {"": _problem(reason)}, "UNKNOWN")


def _shared(root, context, state, plan):
    reason = "INPUT"
    try:
        if context:
            context.verify(state)
            # The frozen route already checks bytes. Replacing a pinned path with
            # a link to an identical copy still violates the input boundary.
            for name in context.route["pinnedFiles"]:
                gov.require(Path(name).resolve() == Path(name), "redirected input")
        reason = "CONTRACT"
        contract = gov.local(root, "migration_contract.json")
        gov.require(gov.sha(contract) == state["contractSha256"], "contract drift")
        gov.require(gov.shard_hashes(root, gov.read(contract)) == state["shards"], "shard drift")
        if stamp := state.get("coverageSha256"):
            gov.require(gov.sha(gov.local(root, "frozen/" + stamp + ".json")) == stamp, "coverage drift")
        if state["workflowStatus"] != "complete":
            return None, {}
        reason = "VALIDATION"
        final = gov.local(root, "validation_result.json")
        gov.require(gov.sha(final) == state["records"][-2], "final evidence drift")
        reason = "AUDIT"
        audit = gov.local(root, "audit.json")
        gov.require(gov.sha(audit) == state["records"][-1], "audit drift")
        report = gov.read(audit)
        bound = dict(state, revision=state["revision"] - 1)
        gov.review(plan, bound, root, final, report)
        reason = "IMPLEMENTATION"
        aids = {p["acceptanceId"] for p in plan["paths"]}
        implementation_trace.checkpoint(root, root.parent, plan, state, aids, verify=True)
        return None, report.get("builds", {})
    except _MISSING as exc:
        return _problem(reason, exc), {}


def slice_issues(root, context, state, plan, latest):
    """The same checks drive both retrospective counts and remediation suggestions."""
    shared, audited_builds = _shared(root, context, state, plan)
    if shared:
        return {spec["id"]: shared for spec in plan["paths"]}
    issues, cache, baselines = {}, {}, {}
    bindings = state.get("productionBindings", {})
    entries, scoped = {}, {}
    if bindings:
        try:
            entries = gov.ledger_entries(root)
            tests = gov.test_asset_ids(root, plan)
        except _MISSING as exc:
            issue = _problem("IMPLEMENTATION", exc, "implementation_ledger.json")
            return {spec["id"]: issue for spec in plan["paths"]}
        for spec in plan["paths"]:
            for link in spec.get("implementationTrace", []):
                if "reuse" in link:
                    key = spec["acceptanceId"], link["reuse"]["path"]
                    scoped.setdefault(key, set()).add(spec["id"])
    for spec in plan["paths"]:
        pid, aid = spec["id"], spec["acceptanceId"]
        if pid not in latest:
            continue
        row, baseline = latest[pid]
        if context and state["workflowStatus"] == "complete" and spec.get("acceptanceGoals"):
            count = stability.policy(context.cfg)["finalSamples"]
            if any(not stability.valid(g, count) for g in row.get("goals", {}).values()):
                issues[pid] = _problem("METRICS")
                continue
        reason, artifact = "TEST_ASSET", None
        try:
            gov.verify_assets(dict(paths=[spec]), root.parent, root, [aid])
            reason = "IMPLEMENTATION"
            for link in spec.get("implementationTrace", []):
                if "reuse" in link:
                    gov.artifact(root.parent, link["reuse"])
            if aid not in baselines:
                baselines[aid] = gov.baseline(plan, root.parent, [aid])
            for key, checksum in baselines[aid].items():
                if baseline.get(key) != checksum:
                    artifact = key
                    if checksum is None:
                        raise FileNotFoundError
                    raise ValueError("target drift")
            if aid in bindings:
                binding = bindings[aid]
                artifact = "implementation_ledger.json"
                entry = entries[aid]
                gov.require(gov.production_identity(entry) == binding["mapping"], "production mapping changed")
                if state["workflowStatus"] == "complete":
                    declared = {gov.production_target(ref)[0] for ref in entry.get("targets", [])}
                    if not declared or declared != set(binding.get("files", {})):
                        issues[pid] = _problem("HISTORY")
                        continue
                for name, expected in binding["files"].items():
                    # A frozen reuse trace gives finer attribution than its enclosing acceptance.
                    if (aid, name) in scoped and pid not in scoped[aid, name]:
                        continue
                    artifact = name
                    target = gov.local(root.parent, name)
                    if target not in cache:
                        gov.require(not tests or tests.isdisjoint(implementation_trace.file_ids(root.parent, [name])),
                                    "production target aliases a test asset")
                        cache[target] = _stamp(target)
                    gov.require(cache[target] == expected, "production target drift")
                artifact = None
            elif state["workflowStatus"] == "complete" and plan["tasks"]:
                # Current ledger entries cannot supply missing historical measurements.
                issues[pid] = _problem("HISTORY")
                continue
            refs = row["refs"].copy()
            reason = "BUILD"
            for side, group in spec.get("buildGroups", {}).items():
                if audited_builds:
                    ref = audited_builds[side][group]
                    refs[ref["path"]] = ref["sha256"]
            for name, checksum in refs.items():
                reason = "OBSERVATION" if name in row["refs"] else "BUILD"
                artifact = name
                if name not in cache:
                    cache[name] = _stamp(gov.local(root, name))
                gov.require(cache[name] == checksum, "evidence drift")
        except _MISSING as exc:
            issues[pid] = _problem(reason, exc, artifact)
    # Per-path hashes identify a missing attachment. A failed check of the shared
    # report must not invalidate paths that never depended on that report.
    if state["workflowStatus"] == "complete":
        import workflow_slices
        try:
            count = stability.policy(context.cfg)["finalSamples"] if context else 1
            workflow_slices.verify(state, plan, count)
        except _MISSING as exc:
            for path in plan["paths"]:
                issues.setdefault(path["id"], _problem("EVALUATION", exc, "workflowFeedback"))
        for spec in plan["paths"]:
            pid = spec["id"]
            if pid in issues:
                continue
            try:
                effect_delivery.verify_slice(root, state, spec, state["workflowFeedback"][pid], count, latest[pid][0])
            except _MISSING as exc:
                issues[pid] = _problem("EVALUATION", exc, "workflowFeedback")
        facets = {p["id"] for p in plan["paths"] if p["facets"]}
        if facets and facets.isdisjoint(issues):
            try:
                final = gov.read(gov.local(root, "validation_result.json"))
                bound = dict(state, revision=state["revision"] - 1)
                aids = {p["acceptanceId"] for p in plan["paths"]}
                gov.verify_observations(plan, bound, root, final["checks"], aids)
            except _MISSING as exc:
                issues.update(dict.fromkeys(facets, _problem("OBSERVATION", exc)))
        entry = state.get("evaluation", {})
        if entry.get("mode") == "optimize":
            import slice_evaluation
            count = stability.policy(context.cfg)["finalSamples"] if context else 1
            paths = {p["id"]: p for p in plan["paths"]}
            for pid in entry["cases"]:
                try:
                    slice_evaluation.verify(root, state, paths[pid], latest[pid][0], count)
                except _MISSING + (ImportError, ArithmeticError) as exc:
                    issues.setdefault(pid, _problem("EVALUATION", exc, "evaluation"))
    return issues


def slice_report(state, plan, latest, issues, complete):
    status = state["workflowStatus"]
    tasks = {}
    for task in plan["tasks"]:
        owner = tasks.setdefault(task["acceptanceId"], dict(taskIds=[], sliceId=task["sliceId"]))
        owner["taskIds"].append(task["id"])
    for owner in tasks.values():
        if len(owner["taskIds"]) == 1:
            owner["taskId"] = owner["taskIds"][0]
    by_path = {p["id"]: tasks[p["acceptanceId"]] for p in plan["paths"]}
    if not complete:
        return _report(status, dict.fromkeys(by_path, _problem("HISTORY")), "UNKNOWN", by_path)
    if status == "complete":
        # The timeline has already restricted latest to this revision's final event.
        final = dict(final=True, outcomes={pid: pair[0] for pid, pair in latest.items()})
        for pid in metric_closure.incomplete(plan["paths"], final):
            issues.setdefault(pid, _problem("METRICS"))
    ready = "STALE" if issues else "CURRENT" if status == "complete" else "PENDING"
    for pid in by_path:
        row = latest.get(pid, ({}, {}))[0]
        if issues.get(pid, {}).get("reason") == "HISTORY" or (
                row.get("status") == "PASS" and not row.get("refs")):
            issues[pid] = _problem("HISTORY")
            ready = "UNKNOWN"
        elif status != "complete" or row.get("status") != "PASS":
            reason = {"FAIL": "FAILED", "BLOCKED": "BLOCKED"}.get(row.get("status"), "FINAL_REQUIRED")
            issues.setdefault(pid, _problem(reason))
            if ready == "CURRENT":
                ready = "UNKNOWN"
    return _report(status, issues, ready, by_path)


def generation_folder(result):
    number = result.get("generationAttempt", result["attempts"])
    gov.require(type(number) is int and 1 <= number <= result["attempts"], "invalid generation attempt")
    return f"attempt-{number:02d}/generate/"


def _audit_files(result):
    findings = result.get("auditFindings")
    if not findings:
        return set()
    rounds = {report["revision"] for issue in findings.values() for report in issue["reports"]}
    rounds.add(result["attempts"])
    return {f"attempt-{number:02d}/" + name for number in rounds
            for name in ("audit/request.json", "audit/response.json", "audit-findings.json")}


def capture(root, result, mapping, pinned, frozen, source, target, profile=None):
    """Seal verified hashes at success. Do not replace any existing run artifacts."""
    if result.get("status") != "PASS":
        return
    try:
        current = f"attempt-{result['attempts']:02d}"
        generated = generation_folder(result)
        audit = _audit_files(result)
        files, inputs = {}, {}
        for key, checksum in {**pinned, **frozen}.items():
            path = Path(key).absolute()
            if not path.is_relative_to(root):
                inputs[str(path)] = checksum
                continue
            name = path.relative_to(root)
            if name.parts[0].startswith("attempt-") and name.parts[0] != current:
                if name.as_posix() not in audit and not name.as_posix().startswith(generated):
                    continue
            if name.as_posix() == current + "/coverage-review.json":
                continue
            files[name.as_posix()] = checksum
        for side, tree in (("source", source), ("target", target)):
            files.update({side + "/" + name: checksum for name, checksum in tree.items()})
        index = gov.local(root, "inputs.json")
        gov.require(gov.same(gov.read(index), pinned), "input inventory changed")
        files["inputs.json"] = _stamp(index)
        record = dict(resultSha256=gov.digest(result), mapping=mapping, files=files, inputs=inputs)
        if profile is not None:
            record["scopeProfile"] = str(profile.absolute())
        path = gov.local(root, "delivery.json")
        with path.open("x", encoding="utf-8") as stream:
            json.dump(record, stream, sort_keys=True, ensure_ascii=False, allow_nan=False)
        result["deliverySha256"] = gov.sha(path)
    except _MISSING:
        # A diagnostic write failure must not alter the acceptance result.
        return


def _affected(name, mapping):
    parts = Path(name).parts
    if len(parts) > 1 and parts[0].startswith("attempt-") and parts[1].startswith("sample-"):
        parts = (parts[0], *parts[2:])
    if parts[0] == "target":
        return [pid for pid, files in mapping.items() if name[7:] in files] or mapping, "IMPLEMENTATION"
    if parts[0] in {"source", "inputs.json", "route.json", "source-coverage.json"}:
        return mapping, "INPUT"
    if len(parts) >= 4 and parts[1] in {"source", "target"} and parts[2] in {"cases", "verification", "sessions"}:
        if parts[3] in mapping:
            return [parts[3]], "OBSERVATION"
    reason = "AUDIT" if parts[1:2] in (("audit",), ("audit-findings.json",)) else "BUILD" if parts[2:3] == ("build",) else "OBSERVATION"
    return mapping, reason


def _run_issues(root, record):
    mapping, files = record["mapping"], record["files"]
    issues = {}
    for name, checksum in record["inputs"].items():
        try:
            path = Path(name)
            gov.require(path.is_absolute() and _stamp(path) == checksum, "input drift")
        except _MISSING as exc:
            return dict.fromkeys(mapping, _problem("INPUT", exc))
    if "scopeProfile" in record:
        try:
            name = record["scopeProfile"]
            gov.require(name in record["inputs"], "unbound scope profile")
            plan = gov.local(root, "planning.json")
            gov.require(_stamp(plan) == files["planning.json"], "changed planning inventory")
            scope_audit.verify(gov.read(Path(name)), Path(name).parent, gov.read(plan))
        except _MISSING as exc:
            return dict.fromkeys(mapping, _problem("INPUT", exc, "planning.json"))
    for side in ("source", "target"):
        try:
            folder = gov.local(root, side)
            for entry in folder.rglob("*"):
                gov.require(not entry.is_symlink() and
                            (not entry.is_file() or entry.relative_to(root).as_posix() in files),
                            "changed file inventory")
        except _MISSING as exc:
            return dict.fromkeys(mapping, _problem("IMPLEMENTATION" if side == "target" else "INPUT", exc))
    for name, checksum in files.items():
        try:
            gov.require(_stamp(gov.local(root, name)) == checksum, "artifact drift")
        except _MISSING as exc:
            owners, reason = _affected(name, mapping)
            for pid in owners:
                issues.setdefault(pid, _problem(reason, exc, name))
    return issues


def _metric_issues(root, record, specs, current):
    name = "verification-history.json"
    gov.require(name in record["files"], "unsealed metric history")
    rounds = gov.read(gov.local(root, name))["rounds"]
    final = rounds[-1] if rounds else {}
    invalid = set(metric_closure.incomplete(specs, final))
    count = 1
    if "acceptance-policy.json" in record["files"]:
        count = stability.policy(gov.read(gov.local(root, "acceptance-policy.json")))["finalSamples"]
    if count > 1:
        summary = f"{current}/stability.json"
        gov.require(summary in record["files"], "missing target sampling receipt")
        receipt = gov.read(gov.local(root, summary))
        gov.require(receipt["passed"] is True and gov.same(receipt["required"], count)
                    and len(receipt["samples"]) == count, "incomplete target sampling")
        repeated = receipt["samples"]
    # A matching preview and outcome alone cannot bind the metric to the delivered implementation.
    receipts = {}
    for spec in specs:
        pid = spec["id"]
        if not spec.get("acceptanceGoals") or pid in invalid:
            continue
        row = final["outcomes"][pid]
        if count > 1 and any(not stability.matches(goal, [sample[pid][key] for sample in repeated], count)
                             for key, goal in row["goals"].items()):
            invalid.add(pid)
        mapped = {key: record["files"]["target/" + key] for key in record["mapping"][pid]}
        if row.get("identity") != gov.digest(spec) or row.get("fileBasis") != repair_context.file_basis(mapped):
            invalid.add(pid)
        for side, folder, key in (("source", "baseline", "source"), ("target", current, "build")):
            path = f"{folder}/{side}/build/response.json"
            gov.require(path in record["files"], "missing metric build receipt")
            if side not in receipts:
                receipts[side] = gov.read(gov.local(root, path))
            receipt = receipts[side]
            group = spec.get("buildGroups", {}).get(side)
            stamp = receipt["builds"][group]["sha256"] if group else receipt.get("buildSha256")
            if row[key] != stamp:
                invalid.add(pid)
    return {pid: _problem("METRICS", artifact=name) for pid in invalid}


def run_report(root):
    status, reason = None, "RESULT"
    try:
        root = root.resolve()
        result = gov.read(gov.local(root, "result.json"))
        status = result["status"]
        if status != "PASS":
            return unknown(status, "FINAL_REQUIRED")
        # Workspace and provider handoff metadata are written by the outer runner.
        workspace = {k: result.pop(k) for k in ("runRoot", "artifactPair") if k in result}
        if "evidenceRoot" in result:
            gov.require(result.pop("evidenceRoot") == "computer-use", "invalid provider")
            try:
                handoff = gov.read(gov.local(root, "fallback.json"))
                gov.require(gov.same(result.pop("fallback"), handoff), "provider handoff drift")
            except _MISSING as exc:
                return _report(status, {"": _problem(reason, exc, "fallback.json")}, "STALE")
            root = gov.local(root, "computer-use")
            gov.require(gov.same(result, gov.read(gov.local(root, "result.json"))), "provider drift")
        reason = "MANIFEST"
        file = gov.local(root, "delivery.json")
        stamp = result.pop("deliverySha256", None)
        if not stamp or not file.is_file():
            return unknown(status, reason)
        if gov.sha(file) != stamp:
            return _report(status, {"": _problem(reason)}, "STALE")
        record = gov.read(file)
        if record["resultSha256"] != gov.digest(result):
            return _report(status, {"": _problem("RESULT")}, "STALE")
        scenarios = result["scenarioRetrospect"]["scenarios"]
        ids = {s["id"] for s in scenarios}
        current = f"attempt-{result['attempts']:02d}"
        required = {"inputs.json", "route.json", "freeze.json", "test-design.json"}
        required.update(_audit_files(result))
        required.update(f"{folder}{name}.json" for folder in (
            generation_folder(result), current + "/analysis/", current + "/audit/") for name in ("request", "response"))
        for pid in ids:
            required.update(folder + "/cases/" + pid + "/response.json"
                            for folder in ("baseline/source", current + "/target"))
        gov.require(ids and ids == record["mapping"].keys() and len(ids) == result["caseCount"]
                    and len(scenarios) == len(ids) and all(s["current"] == "PASS" for s in scenarios)
                    and record["inputs"] and required <= record["files"].keys(), "incomplete delivery")
        issues = _run_issues(root, record)
        if not issues:
            design = gov.read(gov.local(root, "test-design.json"))
            specs = design["cases"]
            import workflow_evaluation
            try:
                summary = result["requiredEvaluation"]
                plan = gov.read(gov.local(root, "workflow-plan.json"))
                policy = gov.read(gov.local(root, "acceptance-policy.json"))
                count = stability.policy(policy)["finalSamples"]
                scope = [workflow_evaluation.descriptor(s, True, plan["comparator"]) for s in specs]
                gov.require("acceptance-policy.json" in record["files"] and summary["skill"] == "x2x-eval"
                            and gov.same(summary["samples"], count) and summary["attempt"] == result["attempts"]
                            and gov.same(plan["planning"]["request"]["cases"], scope)
                            and {s["id"] for s in specs} == ids, "changed required evaluation scope")
                names = [current + ("/sample-%02d" % i if i > 1 else "") + "/workflow-feedback.json"
                         for i in range(1, summary["samples"] + 1)]
                gov.require("workflow-plan.json" in record["files"] and set(names) <= record["files"].keys()
                            and gov.digest(plan) == summary["plan"], "missing workflow evaluation")
                receipts = [gov.read(gov.local(root, name)) for name in names]
                gov.require([gov.digest(r) for r in receipts] == summary["receipts"], "changed workflow receipts")
                gov.require(gov.same(summary["rows"], [r["reply"]["result"]["rows"] for r in receipts]),
                            "inconsistent workflow summary")
                candidate = {k[len("target/"):]: v for k, v in record["files"].items() if k.startswith("target/")}
                workflow_evaluation.verify(plan, receipts, ids, result["attempts"], count,
                                           candidate=candidate, baseline=design["source"])
                effect_delivery.verify_run(root, record, result, specs, receipts, policy["policy"])
                candidate_repair.verify_delivery(root, record, result, policy["policy"], candidate)
            except _MISSING as exc:
                issues[""] = _problem("EVALUATION", exc, "workflow-plan.json")
            if result.get("evaluation", {}).get("mode") == "optimize":
                import evaluation
                try:
                    evaluation.verify_final(root, record, current)
                except _MISSING + (ImportError, ArithmeticError) as exc:
                    issues[""] = _problem("METRICS", exc, current + "/evaluation-summary.json")
            if any(s.get("acceptanceGoals") for s in specs):
                issues.update(_metric_issues(root, record, specs, current))
        if workspace and not issues:
            # Compare original identities so an intact archived run can move.
            route = gov.read(gov.local(root, "route.json"))
            expected = {k: route[k] for k in ("runRoot", "artifactPair")}
            if not gov.same(workspace, expected):
                issues[""] = _problem("RESULT", artifact="result.json")
        return _report(status, issues, "STALE" if issues else "CURRENT")
    except _MISSING:
        return unknown(status, reason)


def main(argv):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("run", type=Path, help="已完成的单次运行目录")
    report = run_report(parser.parse_args(argv).run)
    print(json.dumps(dict(result="DELIVERY_REVIEW", **report), ensure_ascii=False, indent=2))
    return 0
