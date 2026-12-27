"""State-specific diagnosis, independent progress and recheck obligations."""
import unittest
from unittest.mock import patch

from test_metric_states import scenario, measure, timed, row, preview, repair_context, metric_closure
from test_metric_convergence import fixture, put
import assessment
import joint_assessment


def measured(build, start, middle):
    case = scenario()
    result = timed(build, start, middle)
    issues = measure(case, start, middle)["layoutChecks"]["issues"]
    result["differences"] = [joint_assessment.issue("layoutChecks", "IMPLEMENTATION", i) for i in issues]
    result["repairTargets"] = repair_context.targets(case, result["differences"], [])
    return result


class Repairs(unittest.TestCase):
    def test_regressed_state_has_its_own_target_and_recheck(self):
        a, b, c = measured("a", 8, 0), measured("b", 5, 4), measured("c", 1, 0)
        preview(None, a)
        report = preview(a, b)
        self.assertEqual(report["decision"], "REGRESSED")
        tasks = {t["checkpoint"]: t for t in b["repairTargets"]}
        self.assertEqual(set(tasks), {"before","step:open"})
        self.assertEqual(tasks["step:open"]["issue"]["geometry"]["dx"], 4)
        self.assertIn(tasks["step:open"]["repairId"], report["repairReview"]["regressed"])
        self.assertEqual(sorted(preview(b,c)["repairReview"]["resolved"]),
                         sorted(t["repairId"] for t in tasks.values()))

    def test_multiple_overruns_have_distinct_state_values(self):
        r = measured("a", 7, 4)
        self.assertEqual([t["issue"]["stateValue"] for t in r["repairTargets"]], [7,4])
        self.assertEqual(len(preview(None,r)["repairReview"]["open"]), 2)

    def test_state_improvement_does_not_require_peak_change(self):
        a,b = timed("a",8,6), timed("b",8,0)
        preview(None,a)
        result = preview(a,b)
        self.assertEqual(result["decision"], "IMPROVED")
        self.assertEqual(list(result["improvedStates"].values()), [["step:open"]])
        self.assertFalse(repair_context.needs_diagnosis(b))
        self.assertEqual([p["build"] for p in result["candidates"]], ["b"])

    def test_independent_method_switch_during_overall_progress(self):
        a,b = row("a",7,6),row("b",6,4)
        for r in (a,b):
            r["goals"]["0"].update(minImprovement=2, repair=dict(method="one",hypothesis="spacing",
                reduction=3, alternatives=[dict(method="two", hypothesis="size", reduction=2)]))
        preview(None,a)
        p = preview(a,b)
        self.assertEqual(p["decision"], "IMPROVED")
        self.assertEqual(p["strategies"]["0"]["method"], "two")
        self.assertEqual(p["effects"]["0"]["reason"], "BELOW_MINIMUM")
        self.assertNotEqual(p["strategies"]["1"]["action"], "SWITCH_METHOD")

    @unittest.skipUnless(fixture.checks.Image, "Pillow")
    def test_first_failure_keeps_both_obligations(self):
        f = fixture.Goals()
        self.addCleanup(f.doCleanups)
        def write(path, data):
            if isinstance(data, dict) and "plugins" in data:
                data.setdefault("policy", {}).update(targetSamples=3)
            put(path, data)
        with patch.object(fixture, "put", side_effect=write):
            flow, result = f.single_run(1)
        report = assessment.run(flow.out)
        metrics = report["engineering"]["metricCoverage"]
        item, = metrics["rows"]
        self.assertEqual((item["status"],item["value"]), ("OVER",1))
        self.assertEqual(item["action"],"REPAIR_AND_REMEASURE")
        self.assertTrue(item["requiresResampling"])
        self.assertIsNone(item["best"])
        self.assertFalse(metrics["converged"])
        self.assertIn("补采", assessment.markdown(report))

    def test_removed_target_requires_diagnosis_and_does_not_disappear(self):
        a = measured("a", 6, 4)
        target = a["repairTargets"].pop()
        report = preview(None, a)
        self.assertEqual(report["repairReview"]["unmapped"], [target["repairId"]])
        self.assertTrue(repair_context.needs_diagnosis(a))
        b = measured("a", 0, 0)
        proof = preview(a, b)
        self.assertFalse(proof["repairReview"]["resolved"])
        self.assertEqual(len(proof["repairReview"]["open"]), 2)
        self.assertEqual(metric_closure.incomplete([scenario()], dict(final=True, outcomes={"visit": b})), ["visit"])

    def test_recheck_cannot_cross_source_basis(self):
        a, b = measured("a", 3, 2), measured("b", 0, 0)
        preview(None, a)
        for goal in b["goals"].values():
            goal["sourceBasis"] = "different"
        self.assertFalse(preview(a, b)["repairReview"]["resolved"])

    def test_checkpoint_links_video_by_window_only(self):
        case = scenario()
        case["visualChecks"] = dict(frames=[dict(id="first",step="open",offsetMs=10),
                                           dict(id="second",step="open",offsetMs=20)])
        dom = dict(dimension="DOM",channel="layoutChecks",component="confirm",step="open",
                   phase="transition",goal=dict(id="dom"))
        frame = dict(dimension="UI",channel="visualChecks",sourceComponents=["confirm"],
                     step="open",frame="first",goal=dict(id="frame1"))
        other = dict(frame, frame="second",goal=dict(id="frame2"))
        path = dict(dimension="Path",channel="actionTiming",step="open",goal=dict(id="path"))
        targets = repair_context.targets(case,[dom,frame,other,path],[])
        self.assertEqual(targets[0]["inspect"]["relatedGoals"],["path"])
        self.assertEqual(targets[0]["inspect"]["windowGoals"],["frame1","frame2"])
        self.assertEqual(targets[1]["inspect"]["relatedGoals"],[])
        self.assertEqual([p["relation"] for p in targets[1]["inspect"]["evidenceFrames"]],
                         ["FRAME","ACTION_WINDOW"])

    def test_target_trace_and_replay_scope_are_preserved(self):
        case = scenario()
        case["layoutChecks"]["transitions"][0]["factRef"] = "render"
        links = [dict(pathId="visit", factRef="render", targetRef="panel", source={"path":"source"},
                      implementation={"path":"target"})]
        targets = repair_context.targets(case, measured("a", 4, 6)["differences"], links)
        for t in targets:
            self.assertEqual(t["recheck"]["replayStates"], ["before","step:open"])
            self.assertEqual(t["recheck"]["targetRefs"], ["panel"])
            self.assertEqual(t["anchors"][0]["source"]["path"],"source")

    def test_local_change_respects_minimum_and_historical_best(self):
        prior = None
        for i, (value, expected) in enumerate(((6,"BASELINE"), (5,"STALLED"), (1,"IMPROVED"),
                                               (4,"REGRESSED"), (1,"STALLED"))):
            current = timed(str(i),8,value)
            for goal in current["goals"].values():
                goal["minImprovement"] = 2
            report = preview(prior,current)
            self.assertEqual(report["decision"],expected)
            prior = current

    def test_global_regression_blocks_independent_switch(self):
        a,b = row("a",7,6), row("b",6,7)
        for r in (a,b):
            r["goals"]["0"].update(minImprovement=2, repair=dict(method="one",hypothesis="spacing",
                reduction=3, alternatives=[dict(method="two", hypothesis="size", reduction=2)]))
        preview(None,a)
        p = preview(a,b)
        self.assertEqual(p["decision"], "REGRESSED")
        self.assertEqual(p["strategies"]["0"]["method"],"one")

    def test_partial_observation_cannot_pass_or_survive_evidence_drift(self):
        from test_metric_states import acceptance_goals
        for value in (0, 2):
            r = measured("a", value, 0)
            r["status"] = "FAIL"
            for g in r["goals"].values():
                g.update(samples=[g["value"]], requiredSamples=3)
            proof = preview(None,r)
            batch = dict(final=True,outcomes={"visit":r})
            self.assertEqual(metric_closure.incomplete([scenario()],batch), ["visit"])
            path = dict(scenario(),status="FAIL",goalHistory=acceptance_goals.history([batch])["visit"])
            metrics = metric_closure.matrix([path],True)
            self.assertEqual(metrics["over"],int(value>1))
            self.assertFalse(metrics["verified"])
            self.assertFalse(metrics["met"])
            self.assertFalse(proof["lastExcess"])
            proof["measurementStamps"].clear()
            self.assertEqual(metric_closure.matrix([path],True)["over"],0)

    def test_missing_and_duplicate_tasks_block_diagnosis(self):
        for duplicate in (False, True):
            r = measured("a", 5, 0)
            if duplicate:
                r["repairTargets"] *= 2
            else:
                del r["repairTargets"]
            self.assertEqual(len(preview(None, r)["repairReview"]["unmapped"]), 1)
            self.assertTrue(repair_context.needs_diagnosis(r))

    def test_recheck_must_match_reading_scope_and_bindings(self):
        for field, value in (("stateValue", 3), ("stateExcess", 0), ("replayStates", []),
                             ("threshold", True), ("targetRefs", ["another"])):
            r = measured("a", 5, 4)
            task = r["repairTargets"][0]
            task["issue" if field.startswith("state") else "recheck"][field] = value
            self.assertEqual(preview(None, r)["repairReview"]["unmapped"], [task["repairId"]])

    def test_intermediate_failure_cannot_replace_source(self):
        a, b, c = measured("a", 8, 4), measured("b", 5, 3), measured("c", 0, 0)
        for r in (b, c):
            for goal in r["goals"].values():
                goal["sourceBasis"] = "different"
        original = preview(None, a)["repairReview"]["open"]
        self.assertEqual(preview(a, b)["repairReview"]["open"], original)
        self.assertTrue(repair_context.needs_diagnosis(b))
        self.assertEqual(preview(b, c)["repairReview"]["conflicts"], sorted(original))
        self.assertEqual(len(preview(c, measured("d", 0, 0))["repairReview"]["resolved"]), 2)

    def test_changed_sample_or_relaxed_contract_cannot_close_original(self):
        for patch in (dict(threshold=100), dict(metric="other"), None):
            a, b = measured("a", 6, 4), measured("b", 0, 0)
            if patch:
                for goal in b["goals"].values():
                    goal.update(patch)
            else:
                for r in (a, b):
                    r["sampleIdentity"] = r["metricIdentity"] = r["build"]
            preview(None, a)
            self.assertEqual(len(preview(a, b)["repairReview"]["open"]), 2)

    def test_complete_failed_series_also_requires_original_proof(self):
        from test_metric_states import acceptance_goals
        r = measured("a", 5, 4)
        for g in r["goals"].values():
            g.update(samples=[g["value"]] * 2, requiredSamples=2)
            for series in g.get("stateSamples", {}).values():
                series *= 2
        proof = preview(None, r)
        batch = dict(final=True, outcomes={"visit": r})
        path = dict(scenario(), status="FAIL", goalHistory=acceptance_goals.history([batch])["visit"])
        self.assertEqual(metric_closure.matrix([path], True)["over"], 1)
        proof["measurementStamps"].clear()
        self.assertEqual(metric_closure.matrix([path], True)["measured"], 0)

    def test_unresolved_tasks_survive_batch_acceptance_attempt(self):
        a, b = measured("a", 5, 4), measured("b", 0, 0)
        pending = {}
        repair_context.reconcile([scenario()], dict(outcomes={"visit": a}), pending, accepted=False)
        b["sampleIdentity"] = "another-input"
        with self.assertRaisesRegex(ValueError, "unresolved metric repair"):
            repair_context.reconcile([scenario()], dict(outcomes={"visit": b}), pending, accepted=True)
        self.assertIn("visit", pending)
        c = measured("c", 0, 0)
        repair_context.reconcile([scenario()], dict(outcomes={"visit": c}), pending, accepted=True)
        self.assertFalse(pending)

    def test_sibling_retry_verifies_against_pending_failure_after_passing_preview(self):
        a, b, c = measured("a", 5, 4), measured("b", 0, 0), measured("b", 0, 0)
        pending = {}
        for r in (a, b):
            repair_context.reconcile([scenario()], dict(outcomes={"visit": r}), pending, accepted=False)
        repair_context.preview(b, c, pending=pending["visit"])
        self.assertFalse(c["preview"]["verifiedEdit"])
        self.assertEqual(c["preview"]["repairReview"]["resolved"], b["preview"]["repairReview"]["resolved"])
        repair_context.reconcile([scenario()], dict(outcomes={"visit": c}), pending, accepted=True)
        self.assertFalse(pending)
