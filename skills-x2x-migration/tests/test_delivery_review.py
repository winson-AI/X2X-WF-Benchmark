"""复核经审计分片和历史档案时，控制器仍是唯一能改变结论的入口。"""
from pathlib import Path
import tempfile
import unittest

import test_scenario_retrospect as history
from test_detached import get, put, sha

import delivery_review
import evidence
import governance as gov
import scenario_retrospect as retro


class SliceReview(unittest.TestCase):
    def setUp(self):
        self.session = history.SliceHistory()
        self.addCleanup(self.session.doCleanups)
        self.session.setUp()
        self.flow = self.session.flow
        self.root, self.env = self.flow.root, self.flow.env

    def review(self):
        def snapshot():
            return {p: sha(p) for p in self.env.target.rglob("*") if p.is_file()}

        before = snapshot()
        report = self.env.control("delivery-review")
        self.assertEqual(report["result"], "DELIVERY_REVIEW")
        self.assertEqual(before, snapshot())
        return report

    def finish(self):
        self.session.validate(True)
        final = self.env.control("request-final-validation")
        records = get(self.flow.check(final, 0))
        result = Path(final["resultPath"])
        audit = dict(self.flow.binding(), auditor="reviewer", taskIds=["TASK-sum"], status="PASS",
                     resultSha256=sha(result), openFindings=[])
        for key, name in (("inventory", "implementation_ledger.json"), ("reuse", "migration_contract.json"),
                          ("regression", get(result)["checks"][0]["logPath"])):
            audit[key] = dict(path=name, sha256=sha(self.root / name))
        app = self.root / "reviewed.app"
        app.write_bytes((self.root / records["A"]["target"]["build"]["path"]).read_bytes())
        audit["builds"] = dict(target=dict(app=dict(path=app.name, sha256=sha(app))))
        put(self.root / "audit.json", audit)
        self.assertEqual("COMPLETE", self.env.control("apply-final-result", "--result", result)["result"])
        return records

    def test_path_scope_and_task_are_preserved(self):
        records = self.finish()
        fresh = self.review()
        self.assertEqual((fresh["historicalStatus"], fresh["evidenceStatus"], fresh["checklist"]),
                         ("complete", "CURRENT", []))
        self.assertEqual(gov.retrospect(self.root, delivery=True)["evidenceStatus"], "UNKNOWN")
        historical = self.session.summary()["history"]
        paths = ("reviewed.app", records["A"]["target"]["tree"]["path"], "audit.json", "validation_result.json")
        for name, reason, count in zip(paths, ("BUILD", "OBSERVATION", "AUDIT", "VALIDATION"), (1, 1, 2, 2)):
            with self.subTest(name=name):
                path = self.root / name
                data = path.read_bytes()
                path.unlink()
                stale = self.review()
                self.assertEqual((stale["historicalStatus"], stale["evidenceStatus"]), ("complete", "STALE"))
                self.assertEqual(fresh["historySha256"], stale["historySha256"])
                self.assertEqual(len(stale["checklist"]), count)
                item = stale["checklist"][0]
                self.assertEqual((item["pathId"], item["taskId"], item["sliceId"], item["reason"]),
                                 ("A", "TASK-sum", "calculate", reason))
                self.assertIn("REAUDIT", item["actions"])
                self.assertEqual(self.session.summary()["history"], historical)
                path.write_bytes(data)
        self.assertEqual(self.review(), fresh)
        (self.env.target / "total.js").write_text("changed")
        self.assertEqual([item["reason"] for item in self.review()["checklist"]], ["IMPLEMENTATION"] * 2)
        self.env.src.write_text("changed")
        self.assertEqual([item["reason"] for item in self.review()["checklist"]], ["INPUT"] * 2)

    def test_rejection_or_local_success_never_confers_delivery(self):
        self.session.validate(False)
        failed = self.review()
        self.assertEqual(failed["evidenceStatus"], "PENDING")
        self.assertIn("FAILED", [item["reason"] for item in failed["checklist"]])
        self.session.validate(True)
        local = self.review()
        self.assertEqual(local["evidenceStatus"], "PENDING")
        self.assertEqual([item["reason"] for item in local["checklist"]], ["FINAL_REQUIRED"] * 2)
        self.env.control("request-final-validation")
        findings = self.root / "findings.json"
        issue = dict(id="check", evidence="missing control", regression="click", acceptanceIds=["sum"])
        put(findings, dict(self.flow.binding(), auditor="reviewer", openFindings=[issue]))
        self.env.control("return-findings", "--report", findings)
        self.assertEqual(self.review()["evidenceStatus"], "PENDING")

    def test_source_symlink_cannot_replace_a_frozen_input(self):
        self.finish()
        source = self.env.src
        saved = source.rename(source.with_suffix(".saved"))
        source.symlink_to(saved)
        stale = self.review()
        self.assertEqual(stale["evidenceStatus"], "STALE")
        self.assertEqual([item["reason"] for item in stale["checklist"]], ["INPUT"] * 2)

    def test_missing_only_one_recorded_reference_is_not_current(self):
        records = self.finish()
        name = records["A"]["target"]["tree"]["path"]
        last = sorted((self.root / "events").glob("*.json"))[-1]
        event = get(last)
        del event["scenarioRound"]["outcomes"]["A"]["refs"][name]
        del event["sha256"]
        event["sha256"] = gov.digest(event)
        put(last, event)
        (self.root / name).unlink()
        old = self.review()
        self.assertEqual(old["evidenceStatus"], "UNKNOWN", old)
        self.assertEqual([item["pathId"] for item in old["checklist"]], ["A"])

    def test_shared_acceptance_lists_all_tasks(self):
        tasks = [dict(id=tid, sliceId="amount", acceptanceId="A") for tid in ["one", "two"]]
        plan = dict(tasks=tasks, paths=[dict(id="p", acceptanceId="A")])
        report = delivery_review.slice_report(dict(workflowStatus="active"), plan, {}, {}, True)
        item, = report["checklist"]
        self.assertEqual(item["taskIds"], ["one", "two"])
        self.assertNotIn("taskId", item)

    def test_missing_archive_proof_and_broken_chain(self):
        self.finish()
        (self.root / "controller.lock").unlink()
        last = sorted((self.root / "events").glob("*.json"))[-1]
        event = get(last)
        del event["scenarioRound"]
        put(last, event)
        self.assertIn("event hash mismatch", self.env.control("delivery-review", code=2))
        del event["sha256"]
        event["sha256"] = gov.digest(event)
        put(last, event)
        old = self.review()
        self.assertEqual(old["historicalStatus"], "complete")
        self.assertEqual(old["evidenceStatus"], "UNKNOWN")
        self.assertEqual([item["reason"] for item in old["checklist"]], ["HISTORY"] * 2)
        (self.root / "frozen" / (event["state"]["planSha256"] + ".json")).unlink()
        self.assertEqual(self.review()["checklist"][0]["reason"], "PLAN")


class SupplementalEvidence(unittest.TestCase):
    def test_log_alone_cannot_replace_a_required_command_or_junit_receipt(self):
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            path = dict(id="A", kind="logic", target="cli", acceptanceId="sum",
                        acceptanceCheckId="check", facets={}, testIds=[])
            check = dict(id="run", kind="logic", target="cli", acceptanceIds=["sum"],
                         acceptanceCheckIds=["check"], logPath="run.log", logSha256="digest")
            row = dict(acceptanceId="sum", checkIds=["run"])
            put(root / "validation_result.json", dict(acceptanceResults=[row], checks=[check]))
            latest = {"A": (dict(refs={"run.log": "digest"}), {})}
            for adapter, tests, expected in (("generic", [], True), ("mobile", [], False),
                                              ("mobile", ["Suite#one"], True)):
                issues = {}
                plan = dict(paths=[dict(path, testIds=tests)])
                retro._review_bindings(root, {}, plan, latest, issues, adapter)
                self.assertEqual(issues, {"A": dict(reason="HISTORY")} if expected else {})

    def test_missing_facet_attachment_does_not_invalidate_unrelated_paths(self):
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            contract, final, audit = (root / f for f in ("migration_contract.json", "validation_result.json",
                                                       "audit.json"))
            put(contract, {})
            put(final, dict(checks=[]))
            binding = dict(revision=2, contractSha256=sha(contract), planSha256="plan")
            ref = dict(path=contract.name, sha256=sha(contract))
            put(audit, dict(binding, auditor="reviewer", taskIds=[], status="PASS", resultSha256=sha(final),
                            openFindings=[], inventory=ref, reuse=ref, regression=ref))
            state = dict(binding, workflowStatus="complete", revision=3, records=[sha(final), sha(audit)],
                         authors=[], shards={})
            spec = dict(acceptanceId="sum", assets=[], facets={})
            plan = dict(tasks=[], testDesigner="designer", paths=[
                dict(spec, id="A", facets={"data": {}}), dict(spec, id="B")])
            import workflow_evaluation as workflow
            frozen = state["workflowPlan"] = workflow.prepare({}, plan["paths"], root, single=False)
            state["workflowFeedback"] = {}
            for case in frozen["planning"]["request"]["cases"]:
                pid = case["id"]
                pair = workflow.pair(case, {}, {}, [pid], codes=[0])
                receipt = workflow.assess(frozen, {pid: pair}, 2, 1, 1, {})
                state["baseline"] = {}
                state["workflowFeedback"][pid] = dict(status="PASS", route=None, receipts=[receipt])
            latest = {"A": (dict(refs={"observations-r2.json": "missing"}), {}), "B": (dict(refs={}), {})}
            issues = delivery_review.slice_issues(root, None, state, plan, latest)
            self.assertEqual(set(issues), {"A"})
            self.assertEqual(issues["A"]["condition"], "MISSING")

    def test_probe_originals_and_step_tree_are_bound_to_the_measured_path(self):
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder) / "proof"
            root.mkdir()

            def ref(name, data):
                put(root / name, data)
                return dict(path=name, sha256=sha(root / name))

            spec = dict(id="path", acceptanceId="task", input={}, assets=[], actionChecks=[{}],
                        interactionCoverage={}, observationSources=dict(target=dict(view=["tree", "treeOrigin"])))
            build = ref("bundle", {"build": 1})
            tree = dict(controls=[])
            origin = dict(raw=ref("original", {"native": []}), treeSha256=gov.digest(tree))
            ctx = evidence.context(spec, "target", "token", build["sha256"])
            probe = ref("probe", dict(ctx, runId="run", probe="view",
                                      values=dict(tree=ref("tree", tree), treeOrigin=origin)))
            target = dict(verificationId="token", runId="run", observationRefs=dict(view=probe),
                          beforeTree=ref("before", {}), afterTree=ref("after", tree), build=build)
            receipt = ref("pair", {"path": {"target": target, "source": {
                "tree": ref("source", tree), "build": ref("source-build", {})}}})
            put(root / "run.receipt.json", dict(observations=receipt))
            log = ref("run", {"ok": True})
            check = dict(logPath="run", logSha256=log["sha256"])
            refs, _, _ = retro._measure(root, check, spec, {})
            self.assertTrue({"probe", "original", "before", "after", "tree", "bundle"} <= refs.keys())
            latest = {"path": (dict(refs=refs), {})}
            plan = dict(paths=[spec], tasks=[])
            contract = ref("migration_contract.json", {})
            state = dict(contractSha256=contract["sha256"], shards={}, workflowStatus="active")
            self.assertEqual(delivery_review.slice_issues(root, None, state, plan, latest), {})
            (root / "original").unlink()
            issues = delivery_review.slice_issues(root, None, state, plan, latest)
            self.assertEqual(issues["path"]["artifact"], "original")
            self.assertEqual(issues["path"]["condition"], "MISSING")
