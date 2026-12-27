"""冻结场景、分片复验、完整审计与只读复盘。"""
import json
from pathlib import Path
import sys
import unittest

import test_slice_scenarios
from test_detached import put, get, sha
from test_implementation_trace import target

sys.path.insert(0, str(Path(__file__).resolve().parents[1] /
                      "x2x-migration/x2x-migration-orchestrator/scripts"))
import governance as gov
import scenario_retrospect as retro


class Summary(unittest.TestCase):
    def batch(self, *, route=None, build="b", source="src", code="new", final=False, identity="a"):
        row = retro._outcome(identity, route, {"main": code}, source, build)
        return dict(final=final, outcomes={"A": row})

    def test_excludes_non_verdicts_and_missing_history(self):
        blocked = self.batch(route="DATA")
        report = retro.summarize({"A": "a", "B": "b"}, [blocked])
        self.assertEqual(report["current"]["blocked"], 1)
        self.assertEqual(report["current"]["untested"], 1)
        self.assertIsNone(report["history"]["firstPassRate"])
        self.assertEqual(report["history"]["causes"], {"DATA": 1})
        latest = retro.summarize({"A": "a"}, [self.batch(final=True)], audited=True, complete=False)
        self.assertIsNone(latest["history"]["firstTested"])
        self.assertIsNone(latest["history"]["firstPassRate"])
        self.assertIsNone(latest["history"]["effectiveRounds"])
        self.assertEqual(latest["current"]["passed"], 1)

    def test_repair_needs_same_basis_changed_code_and_rebuild(self):
        failure = self.batch(route="IMPLEMENTATION", code="old", build="a")
        for changes, repaired, effective in [
            (dict(identity="other"), 0, 0),
            (dict(source="other"), 0, 0),
            (dict(code="old"), 1, 0),
            (dict(build="a"), 1, 0),
            ({}, 1, 1),
        ]:
            with self.subTest(changes=changes):
                history = retro.summarize({"A": "a"}, [failure, self.batch(**changes)])["history"]
                self.assertEqual(history["failedThenPassed"], repaired)
                self.assertEqual(history["effectiveRounds"], effective)
        history = retro.summarize({"A": "a"}, [self.batch(route="IMPLEMENTATION", build=None),
                                                self.batch(build=None)])["history"]
        self.assertIsNone(history["effectiveRounds"])

    def test_independent_build_bindings_keep_source_drift_out_of_transitions(self):
        failure = self.batch(route="IMPLEMENTATION", source="first", build=None)
        passed = self.batch(source="second", build=None)
        report = retro.summarize({"A": "a"}, [failure, passed, failure])
        self.assertEqual(report["history"]["failedThenPassed"], 0)
        self.assertEqual(report["history"]["regressed"], 0)
        target_only = [self.batch(route="IMPLEMENTATION", source=None, code="before", build="old"),
                       self.batch(source=None, code="after", build="new")]
        self.assertEqual(retro.summarize({"A": "a"}, target_only)["history"]["effectiveRounds"], 1)

    def test_case_counts_and_round_counts_are_distinct(self):
        batches = [self.batch(route="IMPLEMENTATION", code="old", build="a"), self.batch()]
        for batch in batches:
            batch["outcomes"]["B"] = dict(batch["outcomes"]["A"], identity="b")
        history = retro.summarize({"A": "a", "B": "b"}, batches + batches)["history"]
        self.assertEqual((history["firstPassed"], history["firstTested"]), (0, 2))
        self.assertEqual(history["failedThenPassed"], 2)
        self.assertEqual(history["effectiveRounds"], 2)
        self.assertEqual(history["regressed"], 2)

    def test_slice_approval_cannot_close_final_failure(self):
        batches = [self.batch(), self.batch(final=True, route="IMPLEMENTATION"), self.batch()]
        result = retro.summarize({"A": "a"}, batches)
        self.assertEqual(result["current"]["passed"], 0)
        self.assertEqual(result["current"]["failed"], 1)
        self.assertEqual(result["history"]["failedThenPassed"], 0)
        self.assertEqual(result["history"]["regressed"], 1)
        reviewed = retro.summarize({"A": "a"}, [*batches, self.batch(final=True)], audited=True)
        self.assertEqual(reviewed["history"]["failedThenPassed"], 1)
        self.assertEqual(reviewed["history"]["effectiveRounds"], 0)
        self.assertEqual(reviewed["current"]["passed"], 1)

    def test_final_pass_does_not_prevent_a_later_local_repair(self):
        steps = [self.batch(final=True), self.batch(route="IMPLEMENTATION", code="old", build="old"),
                 self.batch()]
        report = retro.summarize({"A": "a"}, steps, audited=True)
        self.assertEqual(report["current"]["provisional"], 1)
        self.assertEqual(report["history"]["regressed"], 1)
        self.assertEqual(report["history"]["failedThenPassed"], 1)
        self.assertEqual(report["history"]["effectiveRounds"], 1)

    def test_missing_measurement_does_not_erase_a_proven_repair_in_the_same_round(self):
        steps = [self.batch(route="IMPLEMENTATION", code="old", build="old"), self.batch()]
        for step in steps:
            step["outcomes"]["B"] = dict(step["outcomes"]["A"], identity="b")
            del step["outcomes"]["B"]["build"]
        history = retro.summarize({"A": "a", "B": "b"}, steps)["history"]
        self.assertEqual(history["failedThenPassed"], 2)
        self.assertEqual(history["effectiveRounds"], 1)

    def test_changed_oracle_or_sample_gets_new_basis(self):
        state = dict(contractSha256="c", profileSha256="p")
        path = dict(id="A", input=0, assertion="no rows")
        original = retro._identity(path, state)
        self.assertNotEqual(original, retro._identity(dict(path, input=False), state))
        self.assertNotEqual(original, retro._identity(dict(path, assertion="zero"), state))
        self.assertNotEqual(original, retro._identity(path, dict(state, contractSha256="d")))

    def test_interaction_basis_ignores_capture_metadata_and_unrelated_labels(self):
        source = dict(id="control", clickable=True, text="12:45", timestamp=1)
        original = retro._interaction_oracle(source, {})
        changed = dict(source, timestamp=2, text="12:46", children=[dict(text="tick")])
        self.assertEqual(original, retro._interaction_oracle(changed, {}))
        self.assertNotEqual(original, retro._interaction_oracle(dict(source, enabled=False), {}))
        self.assertNotEqual(retro._interaction_oracle(dict(clickable=True, text="Buy"), {}),
                            retro._interaction_oracle(dict(clickable=True, text="Sell"), {}))

    def test_mapped_span_excludes_changes_to_other_functions(self):
        case = dict(id="A", implementationTrace=[dict(targetRef="chosen")])
        links = [dict(pathId="A", targetRef="chosen", implementation=dict(
            path="main", sha256="changed", snippetSha256="identical"))]
        self.assertEqual(retro._code(case, {"main": "changed"}, links), {"chosen": "identical"})
        self.assertEqual(retro._code(case, {"main": "different"}, links), {})

    def test_relabeling_spans_in_unchanged_code_is_not_a_repair(self):
        case = dict(id="A", implementationTrace=[dict(targetRef="chosen")])
        rounds = []
        for build, snippet, gaps in (("old", "before", [dict(id="A", route="IMPLEMENTATION")]),
                                     ("new", "after", [])):
            links = [dict(pathId="A", targetRef="chosen", implementation=dict(
                path="main", sha256="unchanged", snippetSha256=snippet))]
            rounds.append(retro.run_round([case], gaps, {"A": ["main", "unrelated"]},
                                          {"main": "unchanged", "unrelated": build},
                                          {("A", "target"): build}, links))
        history = retro.run_summary([case], rounds, dict(status="PASS"))["history"]
        self.assertEqual(history["failedThenPassed"], 1)
        self.assertEqual(history["effectiveRounds"], 0)


class SliceHistory(unittest.TestCase):
    def setUp(self):
        suite = test_slice_scenarios.SliceScenarios()
        self.addCleanup(suite.doCleanups)
        suite.setUp()
        self.flow = suite.flow
        self.root = self.flow.root
        def configure(plan, probe):
            suite.configure(plan, probe)
            plan["paths"][0]["buildGroups"] = {"target": "app"}
        self.flow.freeze(configure=configure)

    def summary(self):
        return self.flow.env.control("retrospect")["scenarioRetrospect"]

    def validate(self, success):
        ready = self.flow.request(repaired=success)
        raw = self.flow.check(ready, 0 if success else 1)
        self.flow.verify(ready)
        return get(raw)

    def test_distinguishes_siblings_and_preserves_first_business_result(self):
        self.assertEqual(self.summary()["current"]["untested"], 2)
        fault = self.root / "wrong_initial"
        fault.touch()
        ready = self.flow.request(repaired=True)
        self.flow.check(ready, 2)
        self.flow.verify(ready)
        fault.unlink()
        first = self.summary()
        self.assertEqual(first["current"]["blocked"], 1)
        self.assertEqual(first["history"]["firstTested"], 1)
        self.assertEqual(first["history"]["causes"], {"DATA": 1})
        self.validate(False)
        records = self.validate(True)
        before = {f: sha(f) for f in self.root.rglob("*") if f.is_file()}
        report = self.summary()
        self.assertEqual(before, {f: sha(f) for f in self.root.rglob("*") if f.is_file()})
        self.assertEqual(report["history"]["firstPassRate"], 0.5)
        self.assertEqual(report["history"]["failedThenPassed"], 1)
        self.assertEqual(report["history"]["effectiveRounds"], 1)
        self.assertEqual(report["current"]["provisional"], 2)
        self.assertEqual(report["current"]["passed"], 0)
        self.assertNotIn("inspect", json.dumps(report))
        self.assertNotIn("payload", json.dumps(report))
        tree = self.root / records["A"]["target"]["tree"]["path"]
        tree.write_text("{}")
        stale = self.summary()
        self.assertEqual(stale["current"]["invalidated"], 1)
        self.assertEqual(stale["history"], report["history"])
        self.flow.env.src.write_text("print(1)")
        self.assertEqual(self.summary()["current"]["invalidated"], 2)

    def test_audited_results_and_code_drift(self):
        self.validate(True)
        env = self.flow.env
        final = env.control("request-final-validation")
        raw = get(self.flow.check(final, 0))
        result = Path(final["resultPath"])
        audit = dict(self.flow.binding(), auditor="reviewer", taskIds=["TASK-sum"], status="PASS",
                     resultSha256=sha(result), openFindings=[])
        for key, name in (("inventory", "implementation_ledger.json"), ("reuse", "migration_contract.json"),
                          ("regression", get(result)["checks"][0]["logPath"])):
            audit[key] = dict(path=name, sha256=sha(self.root / name))
        app = self.root / "reviewed.app"
        product = (self.root / raw["A"]["target"]["build"]["path"]).read_bytes()
        app.write_bytes(product)
        audit["builds"] = dict(target=dict(app=dict(path=app.name, sha256=sha(app))))
        put(self.root / "audit.json", audit)
        self.assertEqual("COMPLETE", env.control("apply-final-result", "--result", result)["result"])
        report = self.summary()
        self.assertEqual(report["current"]["passRate"], 1)
        self.assertEqual(report["current"]["passed"], 2)
        self.assertEqual(report["history"]["firstTested"], 2)
        app.write_text("replaced")
        self.assertEqual(self.summary()["current"]["invalidated"], 1)
        app.write_bytes(product)
        put(self.root / "audit.json", dict(audit, auditor="other"))
        self.assertEqual(self.summary()["current"]["invalidated"], 2)
        put(self.root / "audit.json", audit)
        self.assertEqual(self.summary()["current"]["passed"], 2)
        (env.target / "total.js").write_text("throw Error()")
        stale = self.summary()
        self.assertEqual(stale["current"]["invalidated"], 2)
        self.assertEqual(stale["current"]["passed"], 0)

    def test_modified_measurement_cannot_rewrite_history(self):
        self.validate(True)
        last = sorted((self.root / "events").glob("*.json"))[-1]
        event = get(last)
        event["scenarioRound"]["outcomes"]["A"]["status"] = "FAIL"
        put(last, event)
        with self.assertRaisesRegex(ValueError, "event hash mismatch"):
            gov.retrospect(self.root)

    def test_audit_findings_reopen_existing_passes_without_inventing_a_failure(self):
        self.validate(True)
        before = self.summary()
        env = self.flow.env
        env.control("request-final-validation")
        findings = self.root / "findings.json"
        issue = dict(id="check", evidence="missing control", regression="click", acceptanceIds=["sum"])
        put(findings, dict(self.flow.binding(), auditor="reviewer", openFindings=[issue]))
        self.assertEqual(env.control("return-findings", "--report", findings)["result"], "WORK_READY")
        report = self.summary()
        self.assertEqual(report["current"]["invalidated"], 2)
        self.assertEqual(report["current"]["provisional"], 0)
        self.assertEqual(report["history"], before["history"])
        self.validate(True)
        self.assertEqual(self.summary(), before)

    def test_final_failure_stays_open_until_full_retest(self):
        self.validate(True)
        fault = self.root / "disabled"
        fault.touch()
        final = self.flow.env.control("request-final-validation")
        self.flow.check(final, 1)
        self.flow.env.control("apply-final-result", "--result", final["resultPath"])
        rejected = self.summary()
        self.assertEqual(rejected["history"]["regressed"], 1)
        self.assertEqual(rejected["current"]["failed"], 1)
        fault.unlink()
        self.validate(True)
        self.assertTrue(get(self.flow.state)["pendingReplays"][0]["final"])
        local = self.summary()
        self.assertEqual(local["history"]["failedThenPassed"], 0)
        self.assertEqual(local["current"]["failed"], 1)
        self.assertEqual(local["current"]["provisional"], 1)

    def test_target_changes_during_rejected_check_cannot_earn_repair_credit(self):
        ready = self.flow.request(repaired=False)
        (self.flow.env.target / "total.js").write_text("console.log(0);\n")
        self.flow.check(ready, 1)
        self.assertEqual(self.flow.verify(ready)["result"], "WORK_READY")
        self.assertEqual(self.summary()["current"]["invalidated"], 2)
        self.validate(True)
        history = self.summary()["history"]
        self.assertEqual(history["failedThenPassed"], 2)
        self.assertIsNone(history["effectiveRounds"])

    def test_archived_journal_without_outcomes_does_not_infer_pass(self):
        self.validate(True)
        last = sorted((self.root / "events").glob("*.json"))[-1]
        event = get(last)
        del event["scenarioRound"], event["sha256"]
        event["sha256"] = gov.digest(event)
        put(last, event)
        lock = self.root / "controller.lock"
        lock.unlink()
        report = self.summary()
        self.assertFalse(lock.exists())
        self.assertFalse(report["history"]["complete"])
        self.assertIsNone(report["history"]["firstTested"])
        self.assertIsNone(report["history"]["causes"])
        self.assertEqual(report["current"]["passed"], 0)

    def test_partial_old_rows_cannot_replace_measured_history(self):
        self.validate(True)
        last = sorted((self.root / "events").glob("*.json"))[-1]
        event = get(last)
        del event["scenarioRound"]["outcomes"]["A"]["route"], event["sha256"]
        event["sha256"] = gov.digest(event)
        put(last, event)
        report = self.summary()
        self.assertFalse(report["history"]["complete"])
        self.assertIsNone(report["history"]["regressed"])
        self.assertEqual(report["current"]["provisional"], 0)


class FacetEvidence(unittest.TestCase):
    def test_measured_interaction_oracle_drift_is_not_a_recovery(self):
        suite = test_slice_scenarios.SliceScenarios()
        self.addCleanup(suite.doCleanups)
        suite.setUp()
        flow = suite.flow

        def configure(plan, probe):
            probe.write_text(probe.read_text().replace(
                "clickable=total > 0 and not fault)",
                'clickable=True, selected=(side=="source" and (root/"selected").exists()))'))
            plan["paths"][0]["assets"][0]["sha256"] = sha(probe)

        flow.freeze(configure=configure)
        selected = flow.root / "selected"
        selected.touch()
        first = flow.request(repaired=True)
        flow.check(first, 1)
        self.assertEqual(flow.verify(first)["result"], "WORK_READY")
        selected.unlink()
        second = flow.request(repaired=True)
        flow.check(second, 0)
        self.assertEqual(flow.verify(second)["result"], "FINAL_READY")
        history = flow.env.control("retrospect")["scenarioRetrospect"]["history"]
        self.assertEqual(history["firstPassRate"], 0.5)
        self.assertEqual(history["failedThenPassed"], 0)
        self.assertEqual(history["effectiveRounds"], 0)

    def test_missing_facet_evidence_only_invalidates_the_bound_path(self):
        suite = test_slice_scenarios.SliceScenarios()
        self.addCleanup(suite.doCleanups)
        suite.setUp()
        flow = suite.flow
        facets = dict(data=dict(sources="price", fetchConditions="on input",
                                derivedFields="total", invalidation="on reset"))

        def configure(plan, probe):
            suite.configure(plan, probe)
            plan["paths"][0]["facets"] = facets

        flow.freeze(configure=configure)
        ready = flow.request(repaired=True)
        flow.check(ready, 0)
        data = flow.root / "data.log"
        data.write_text("collected fields")
        evidence = dict(actual=facets, checkId="probe", evidence=dict(path=data.name, sha256=sha(data)))
        observations = flow.root / f"observations-r{ready['revision']}.json"
        put(observations, dict(flow.binding(), paths={"A": evidence}))
        self.assertEqual(flow.verify(ready)["result"], "FINAL_READY")
        before = flow.env.control("retrospect")["scenarioRetrospect"]
        self.assertEqual(before["current"]["provisional"], 2)
        for file in (data, observations):
            original = file.read_bytes()
            file.unlink()
            after = flow.env.control("retrospect")["scenarioRetrospect"]
            self.assertEqual([s["current"] for s in after["scenarios"]], ["INVALIDATED", "PROVISIONAL"])
            self.assertEqual(after["history"], before["history"])
            file.write_bytes(original)

    def test_reused_implementation_and_trace_outside_write_files_are_rechecked(self):
        suite = test_slice_scenarios.SliceScenarios()
        self.addCleanup(suite.doCleanups)
        suite.setUp()
        flow = suite.flow
        env = flow.env
        inventory = env.profile.parent / "facts.json"
        fact = dict(id="total", kind="logic", file=env.src.name, line=1,
                    symbol="sum", required=True, sha256=env.original)
        put(inventory, dict(facts=[fact]))
        env.cfg["sourceCoverage"] = dict(files=[env.src.name], inventories=[
            dict(path=inventory.name, sha256=sha(inventory))])
        put(env.profile, env.cfg)
        shared = env.target / "shared.js"
        shared.write_text("module.exports = 15;\n")

        def configure(plan, probe):
            suite.configure(plan, probe)
            task = plan["tasks"][0]
            task.update(factRefs=["total"], reuseEvidence="submit uses existing total")
            plan["paths"][1]["implementationTrace"] = [
                dict(taskId=task["id"], targetRef="sum", factRef="total",
                     reuse=dict(path=shared.name, sha256=sha(shared)))]

        flow.freeze(configure=configure)
        app = env.target / "total.js"
        app.write_text("console.log(process.argv[2] === 'submit' ? require('./shared') : 15);\n")
        entry = dict(acceptanceId="sum", sliceId="calculate", status="implemented",
                     targets=[dict(path=app.name, symbol="console.log", sha256=sha(app)),
                              target(shared, "module.exports")])
        put(flow.root / "implementation_ledger.json", dict(artifactKind="implementation_ledger", entries=[entry]))
        ready = env.control("request-validation")
        flow.check(ready, 0)
        self.assertEqual(flow.verify(ready)["result"], "FINAL_READY")
        self.assertEqual(env.control("retrospect")["scenarioRetrospect"]["current"]["provisional"], 2)
        stamp = get(flow.state)["implementationTraceSha256"]
        for file in (shared, flow.root / "frozen" / (stamp + ".json")):
            original = file.read_bytes()
            file.write_bytes(original + b" ")
            report = env.control("retrospect")["scenarioRetrospect"]
            self.assertEqual([s["current"] for s in report["scenarios"]], ["PROVISIONAL", "INVALIDATED"])
            file.write_bytes(original)
