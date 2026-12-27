"""Exercise preflight, completion and repair under separately supplied metric evidence."""
from copy import deepcopy
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from test_evaluation_projection import action_spec

import evaluation
import evaluation_feedback as feedback
import evaluation_coverage
import evaluation_policy
import governance as gov
import metric_contract
import metric_plan
import failure_recovery
import metric_repairs
import json
import preview_control
import repair_context
import joint_assessment
import source_reference


class EvaluationLoop(unittest.TestCase):
    def setUp(self):
        self.spec = action_spec()
        self.cid = self.spec["id"]
        self.goals = [dict(caseId=self.cid, metric=m, **extra) for m, extra in [
            ("changedPixelRatio", dict(id="paint", frame="after", threshold=.01, minImprovement=.002)),
            ("boundsMatchRatio", dict(frame="after", threshold=.95)),
            ("checkpointDeltaMs", dict(stepId="expand", threshold=60))]]
        self.options = dict(mode="optimize", goals=self.goals, requiredDimensions=["UI", "DOM", "Path"])
        self.channels = ["screenshot", "after", "dom", "afterDom", "captureReceipt"]

    def plan(self, *more):
        def provider(options, base, routing, plan):
            plan.update(command=["offline"], capabilities=dict(
                channels=self.channels, metrics=list(metric_contract.METRICS), pageChecks=True,
                metricSelectors=getattr(self, "selectors", metric_plan.SELECTORS)))
        with patch.object(evaluation_policy, "_adapter", provider):
            return evaluation.preflight(dict(evaluation=self.options), [self.spec, *more], Path.cwd())

    def test_missing_case_step_and_late_native_or_provider_channel(self):
        plan = self.plan()
        self.assertNotIn("error", plan)
        self.assertEqual(plan["coverage"][self.cid]["uncoveredSteps"], [])
        self.assertIn("excluded", self.plan(dict(self.spec, id="another"))["error"])
        self.channels.remove("afterDom")
        self.assertIn("boundsMatchRatio", self.plan()["error"])
        self.channels.append("afterDom")
        self.spec["channels"].remove("after")
        self.assertIn("after", self.plan()["error"])
        self.spec["channels"].append("after")
        self.spec["actions"] *= 2
        self.spec["actionChecks"].append(dict(self.spec["actionChecks"][0], id="again"))
        uncovered = self.plan()
        self.assertIn("uncovered source steps", uncovered["error"])
        self.assertEqual(uncovered["coverage"][self.cid]["uncoveredSteps"], ["again"])
        self.goals.append(dict(self.goals[-1], stepId="again"))
        self.assertNotIn("error", self.plan())

    def test_no_promotion_of_planned_or_unavailable_metrics(self):
        plan = self.plan()
        summary = feedback.describe(plan)["coverage"][self.cid]
        for counts in summary["dimensions"].values():
            self.assertEqual(counts["required"], 1)
            self.assertEqual(counts["passed"], 0)
            self.assertEqual(counts["missing"], counts["planned"])
        self.options["mode"] = "advisory"
        self.channels.remove("afterDom")
        plan = self.plan()
        self.assertNotIn("error", plan)
        self.assertIn(self.cid, plan["unavailable"])

    def test_business_assertions_do_not_supply_a_missing_video_or_stale_repetition(self):
        plan = self.plan()
        rules = plan["coverage"][self.cid]["rules"]
        readings = [dict(id=k, status="PASS", **r) for k, r in rules.items()]
        effect = next(r for r in readings if r["metric"] == "stepEffect")
        effect.update(status="N/A", sourceValid=False, reason="NO_OBSERVABLE_GESTURE_EFFECT")
        facts = {"expand": dict(status="PASS", count=2)}
        item = dict(caseId=self.cid, targetRun="a", targetBuild="build", planSha256="plan", status="PASS",
                    rows=readings, stepFields=dict(source=facts, target=facts), context=dict(requiredSamples=2))
        other = dict(item, targetRun="b", context=dict(requiredSamples=2, sampleIndex=2))

        def summary(second):
            return evaluation_coverage.report(plan, [item, second])[self.cid]

        complete = summary(other)
        self.assertTrue(complete["completeSeries"])
        self.assertEqual(complete["dimensions"]["Path"]["missing"], 1)
        self.assertEqual(complete["dimensions"]["Path"]["passed"], 1)
        self.assertEqual(complete["stepResults"][0], dict(stepId="expand", sampleIndex=1, source="PASS",
                         target="PASS", fieldCount=2, stepEffect="N/A", reason="NO_OBSERVABLE_GESTURE_EFFECT"))
        for invalid in (dict(other, targetBuild="different"), dict(other, targetRun="a"),
                        dict(other, context=dict(requiredSamples=2, sampleIndex=2.0))):
            row = summary(invalid)
            self.assertFalse(row["completeSeries"])
            self.assertEqual(row["dimensions"]["Path"]["passed"], 0)

    def test_extra_dom_image_alone_cannot_supply_an_after_tree(self):
        self.spec.pop("actions")
        self.spec.pop("actionChecks")
        self.spec["layoutChecks"] = {}
        self.options.update(requiredDimensions=["DOM"], goals=[self.goals[1]])
        self.assertIn("afterTree", self.plan()["error"])
        self.options.update(requiredDimensions=["UI"], goals=[self.goals[0]], pageChecks={
            self.cid: {"after": {"anchors": ["Account", "Summary"]}}})
        self.assertIn("afterTree", self.plan()["error"])

    def test_selector_capabilities_are_negotiated_only_when_needed(self):
        self.selectors = {}
        self.spec["layoutChecks"] = dict(components=[
            dict(id="card", source=[dict(id="box")], target=[dict(id="tile")])])
        self.spec["acceptanceGoals"] = [
            dict(id="height", metric="maxSizeDelta", component="card", threshold=1)]
        self.options.update(requiredDimensions=["UI"], goals=[self.goals[0]])
        plan = self.plan()
        self.assertNotIn("error", plan)
        self.assertEqual(plan["coverage"][self.cid]["nativeOnlyGoals"], ["height"])
        self.assertNotIn("maxSizeDelta", [g["metric"] for g in plan["obligations"][self.cid]["goals"]])
        self.assertIn("paint", plan["obligations"][self.cid]["names"].values())
        self.options["goals"].append(self.goals[1])
        self.assertIn("boundsMatchRatio", self.plan()["error"])
        self.selectors = {"state": ["after"]}
        self.assertNotIn("error", self.plan())
        self.options["goals"].append(dict(caseId=self.cid, metric="maxPositionDelta",
                                          stepId="expand", component="row", threshold=2))
        self.assertIn("maxPositionDelta", self.plan()["error"])
        self.selectors = metric_plan.SELECTORS
        self.assertEqual(self.plan()["coverage"][self.cid]["nativeOnlyGoals"], [])

    def test_page_anchors_support_a_static_build_bound_page_without_action_checks(self):
        self.spec.pop("actions")
        self.spec.pop("actionChecks")
        self.spec["layoutChecks"] = {}
        self.spec["channels"].remove("after")
        self.options.update(requiredDimensions=["UI"], goals=[
            dict(caseId=self.cid, metric="changedPixelRatio", threshold=.01)],
            pageChecks={self.cid: {"screenshot": {"anchors": ["Receipt", "Total"]}}})
        self.assertNotIn("error", self.plan())
        self.channels.remove("dom")
        self.assertIn("pageChecks", self.plan()["error"])

    def test_page_checks_reject_unmapped_and_ambiguous_anchors(self):
        for rule in ([], {}, {"screenshot": {"anchors": ["X"]}},
                     {"screenshot": {"anchors": ["  Same", "same "]}},
                     {"unknown": {"anchors": ["Name", "Address"]}}):
            self.options["pageChecks"] = {self.cid: rule}
            self.assertIn("error", self.plan())
        self.options["pageChecks"] = {"other": {"screenshot": {"anchors": ["Name", "Address"]}}}
        self.assertIn("error", self.plan())

    def test_external_timing_is_never_borrowed_from_an_unstable_replica(self):
        policy = dict(evaluation=self.options)
        a, b = [dict(optionalTimings={"expand": value}) for value in ("24", "25")]
        self.assertFalse(source_reference.instability(a, b))
        for sample in (a, b):
            source_reference.pin_evaluation_timing(sample, policy, self.spec)
        self.assertEqual(source_reference.instability(a, b), ["evaluationTiming"])
        a.update(content="first", frameDigests=dict(after="stable", screenshot="before", clip="one"))
        b.update(content="second", frameDigests=dict(after="stable", screenshot="moved", clip="two"))
        drift = source_reference.instability(a, b)
        self.assertEqual(drift, ["content", "evaluationTiming"])
        self.assertEqual(source_reference.drift_details(a, b, drift), dict(frames=["clip", "screenshot"],
                         steps=[dict(stepId="expand", firstMs="24", currentMs="25")]))
        self.assertEqual(source_reference.drift_details(a, b, []), {})
        with self.assertRaises(ValueError):
            source_reference.pin_evaluation_timing(dict(optionalTimings={}), policy, self.spec)
        self.options["mode"] = "advisory"
        source_reference.pin_evaluation_timing(dict(optionalTimings={}), policy, self.spec)

    def test_ambiguous_automatic_repairs_are_refused(self):
        self.goals[1]["id"] = "paint"
        self.assertIn("ambiguous", self.plan()["error"])
        del self.goals[1]["id"]
        self.spec["acceptanceGoals"] = [dict(id="paint", metric="unsupported")]
        self.assertIn("ambiguous", self.plan()["error"])


class MixedFailures(unittest.TestCase):
    def test_native_repeats_keep_worst_and_unrelated_failures_without_ambiguous_tasks(self):
        def goal(value):
            return dict(id="paint", dimension="UI", metric="changedPixelRatio", threshold=.02, frame="after",
                        value=value/100, ratioSamples=[[value, 100]], operator="<=", status="FAIL", unit="ratio")

        def batch(value):
            return [dict(id="a", channel="visualChecks",
                         actual=[dict(frame="after", goal=goal(value)), dict(kind="other")])]

        samples = [batch(8), batch(10), batch(10), []]
        report = dict(a=dict(paint=dict(goal(10), samples=[.08,.10,.10,0], requiredSamples=4,
                                        ratioSamples=[[8,100],[10,100],[10,100],[0,100]])))
        details = metric_repairs.repeated_gaps(samples, report)
        failures = [(g["sampleIndex"], d["goal"]["value"]) for g in details for d in g["actual"] if "goal" in d]
        self.assertEqual(failures, [(2, .10)])
        self.assertTrue(any(d.get("kind") == "other" for g in details for d in g["actual"]))
        self.assertEqual(len(samples[2][0]["actual"]), 2)
        ambiguous = metric_repairs.repeated_gaps([batch(10) * 2], report)
        self.assertEqual(sum("goal" in item for gap in ambiguous for item in gap["actual"]), 2)
        empty = dict(id="a", channel="tree", actual=[])
        self.assertEqual(metric_repairs.repeated_gaps([[empty]], {})[0]["channel"], "tree")

    def test_partial_aggregate_keeps_early_failure_and_ignores_adapter_lookalikes(self):
        with tempfile.TemporaryDirectory() as tmp:
            root, files = Path(tmp), {}
            for name, issues in (("attempt-01/sample-gaps.json", [dict(id="retired", channel="tree")]),
                                 ("attempt-02/sample-gaps.json", [dict(id="case", channel="tree")]),
                                 ("attempt-02/gaps.json", []),
                                 ("attempt-03/target/cases/case/sample-gaps.json",
                                  [dict(id="adapter-owned", channel="logic")])):
                f = root / name
                f.parent.mkdir(parents=True, exist_ok=True)
                f.write_text(json.dumps(issues))
                files[name] = gov.sha(f)
            self.assertEqual(failure_recovery._pending(root, files, {}, {}),
                             [dict(caseId="case", channel="tree", route="REPAIR_LAYOUT")])

    def test_path_failure_survives_interruption_without_losing_prior_native_differences(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            f = root / "attempt-01" / "sample-gaps.json"
            f.parent.mkdir()
            f.write_text(json.dumps([dict(id="case", channel="tree")]))
            issue = dict(caseId="case", route="IMPLEMENTATION", dimension="Path", required=True)
            result = dict(evaluation=dict(mode="optimize", issues=[issue, issue]))
            pending = failure_recovery._pending(root, {f.relative_to(root).as_posix(): gov.sha(f)}, result, {})
            self.assertEqual([i["route"] for i in pending], ["REPAIR_LAYOUT", "REPAIR_BEHAVIOR"])


class NamedRepair(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.file = self.root / "component"
        self.file.write_text("gap = 4")
        self.rule = dict(caseId="list", goalId="spacing", file="component", before="4", after="8")
        self.policy = dict(traceBuilds=["target"], metricRepairs=[self.rule], evaluation=dict(
            mode="optimize", goals=[dict(caseId="list", id="spacing", metric="maxPositionDelta")]))
        self.case = dict(id="list", executionChecks=dict(target="preview"))
        self.initial = gov.digest({"component": gov.sha(self.file)})

    def reading(self, value, index, build="a", **changes):
        status = "PASS" if value <= 2 else "FAIL"
        row = dict(caseId="list", id="metric", goalId="spacing", basisSha256="source",
                   metric="maxPositionDelta", selector={"component": "row"}, unit="px", threshold=2,
                   required=True, sourceValid=True, status=status, direction="lower", counts={},
                   value=value, minImprovement=1, route="IMPLEMENTATION" if status == "FAIL" else None)
        row.update(changes)
        context = dict(targetCode=gov.digest({"component": gov.sha(self.file)}),
                       sampleIndex=index, requiredSamples=2)
        return dict(mode="optimize", caseId="list", status=status, targetRun=str(index), targetBuild=build,
                    planSha256="abc", rows=[row], context=context, issues=[row] if status == "FAIL" else [])

    def tasks(self, summary):
        detail = feedback.task(summary, "list", "report")
        return {"list": dict(targetFiles={"component": gov.sha(self.file)}, evaluation=detail,
                             observations=dict(target=dict(buildSha256="a")))}

    def test_missing_duplicate_and_incomparable_samples_agree_with_coverage(self):
        a, b = self.reading(1, 1), self.reading(1, 2)
        plan = dict(coverage={"list": dict(rules={"metric": dict(dimension="DOM", required=True)})})
        for rows in ([a, dict(b, rows=[])], [dict(a, rows=a["rows"]*2), dict(b, rows=[])],
                     [a, self.reading(1, 2, basisSha256="changed")],
                     [dict(a, targetBuild=None), dict(b, targetBuild=None)]):
            summary = feedback.summarize(rows)
            self.assertEqual((summary["status"], summary["route"]), ("BLOCKED", "REVIEW"))
            cov = evaluation_coverage.report(plan, rows)["list"]
            self.assertFalse(cov["completeSeries"])
            self.assertEqual(cov["dimensions"]["DOM"]["requiredPassed"], 0)
            self.assertEqual(cov["dimensions"]["DOM"]["missing"], 1)
        good = evaluation_coverage.report(plan, [a, b])["list"]
        self.assertTrue(good["completeSeries"])
        self.assertEqual(good["dimensions"]["DOM"]["requiredPassed"], 1)

    def test_partial_failure_is_a_replay_exclusion_not_a_progress_baseline(self):
        partial = feedback.summarize([self.reading(9, 1)])
        before = feedback.summarize([self.reading(1, 1), self.reading(1, 2)], partial)
        self.assertEqual(before["trend"][0]["change"], "UNVERIFIED_REPAIR")
        self.file.write_text("changed")
        complete = feedback.summarize([self.reading(4, 1, "b"), self.reading(5, 2, "b")], partial)
        trend, = complete["trend"]
        self.assertEqual((trend["change"], trend["previous"], trend["value"]), ("INITIAL", None, 5))
        self.assertNotIn("partial", complete["history"]["metric"])
        self.assertEqual(complete["history"]["metric"]["rejected"]["build"], ["a", "b"])

    def test_worst_sample_drives_the_selected_edit_even_with_a_later_pass(self):
        records = [self.reading(1, 1), self.reading(6, 2)]
        for rec in records:
            rec["rows"][0]["dimension"] = "DOM"
            for issue in rec["issues"]:
                issue["sampleIndex"] = rec["context"]["sampleIndex"]
        summary = feedback.summarize(records)
        tasks = self.tasks(summary)
        task = tasks["list"]
        gap, = feedback.repairs(summary)
        task["differences"] = joint_assessment.differences(dict(gap, route="IMPLEMENTATION"))
        self.assertEqual(task["differences"][0]["sampleIndex"], 2)
        for index in (1, 2):
            folder = self.root if index == 1 else self.root / "sample-02"
            file = folder / "target/cases/list/response.json"
            file.parent.mkdir(parents=True)
            file.write_text(json.dumps(dict(runId=str(index))))
        task["observations"]["target"]["sha256"] = gov.sha(file)
        repair_context.bind_samples(task, self.root, "list", 2)
        self.assertEqual(task["targetSamples"][1]["runId"], "2")
        broken = deepcopy(tasks)
        broken["list"]["evaluation"]["goals"]["spacing"]["sampleIndex"] = 1
        with self.assertRaisesRegex(ValueError, "mismatched repair sample"):
            preview_control.repair(self.root, [self.rule], broken, set())
        self.assertEqual(self.file.read_text(), "gap = 4")
        edit = preview_control.repair(self.root, [self.rule], tasks, set())
        self.assertEqual(edit["observations"]["target"]["sha256"], gov.sha(file))
        self.assertEqual(edit["measurement"]["sampleIndex"], 2)

    def test_complete_through_rebuilt_preview_and_reject_stale_or_wrong_basis(self):
        preview_control.validate(self.policy, [self.case], "cli")
        previous = feedback.summarize([self.reading(9, 1), self.reading(2, 2)])
        tasks = self.tasks(previous)
        for field in ("build", "code", "requiredSamples", "sourceValid"):
            forged = deepcopy(tasks)
            forged["list"]["evaluation"]["goals"]["spacing"][field] = None
            with self.assertRaises(ValueError):
                preview_control.repair(self.root, [self.rule], forged, set())
            self.assertEqual(self.file.read_text(), "gap = 4")
        edit = preview_control.repair(self.root, [self.rule], tasks, set())
        self.assertEqual(self.file.read_text(), "gap = 8")
        self.assertEqual(edit["measurement"]["value"], 9)
        self.assertEqual(edit["measurement"]["code"], self.initial)
        for build, basis, size, valid in [("a", "source", 2, False), ("b", "changed", 2, False),
                                          ("b", "source", 1, False), ("b", "source", 2, True)]:
            current = feedback.summarize([self.reading(i+1, i+1, build, basisSha256=basis)
                                          for i in range(size)], previous)
            result = preview_control.feedback(edit, {}, build, current)
            self.assertEqual(result["effective"], valid)
            if valid:
                self.assertEqual(result["improvement"], 7)
                self.assertEqual(result["measurement"]["change"], "RESOLVED")

    def test_joint_decision_overrides_local_gain_on_regression_or_missing_evidence(self):
        first = feedback.summarize([self.reading(9, 1), self.reading(2, 2)])
        edit = preview_control.repair(self.root, [self.rule], self.tasks(first), set())
        current = feedback.summarize([self.reading(2, 1, "b"), self.reading(1, 2, "b")], first)
        self.assertTrue(preview_control.feedback(edit, {}, "b", current)["effective"])
        for route, status in (("SOURCE", "INCOMPLETE"), ("REVIEW", "BLOCKED"), ("TEST", "INCOMPLETE")):
            result = preview_control.feedback(edit, {}, "b", dict(current, route=route, status=status))
            self.assertTrue(result["complete"])
            self.assertEqual(result["improvement"], 7)
            self.assertEqual(result["reviewRoute"], route)
            self.assertFalse(result["effective"])
        loss = dict(caseId="other", metric="maxSizeDelta", selector={"stepId": "retry"}, change="REGRESSED")
        result = preview_control.feedback(edit, {}, "b", dict(current, trend=[loss]))
        self.assertFalse(result["effective"])
        self.assertEqual(result["regressions"][0]["caseId"], "other")

    def test_partial_advisory_and_stalled_do_not_authorize_edits(self):
        initial = feedback.summarize([self.reading(6, 1), self.reading(6, 2)])
        partial = feedback.summarize([self.reading(6, 1)])
        stalled = feedback.summarize([self.reading(6, 1), self.reading(6, 2)], initial)
        for summary in (partial, stalled, dict(initial, mode="advisory")):
            self.assertIsNone(preview_control.repair(self.root, [self.rule], self.tasks(summary), set()))
        self.policy["evaluation"]["mode"] = "advisory"
        with self.assertRaises(ValueError):
            preview_control.validate(self.policy, [self.case], "cli")
