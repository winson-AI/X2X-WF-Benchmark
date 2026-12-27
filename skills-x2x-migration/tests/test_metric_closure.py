"""Regression checks for frozen sources, measurement recovery and final metric coverage."""
from copy import deepcopy
import unittest

from test_optimization import row, fixture, repair_context, fidelity_checks, source_reference, assessment
from test_detached import put
import acceptance_goals
import governance as gov
import iteration
import metric_closure
import delivery_review


def preview(previous, current):
    repair_context.preview(previous, current)
    return current["preview"]


def missing(build):
    result = row(build, 2)
    result["goals"]["0"].update(value=None, excess=None)
    return result


class Closure(unittest.TestCase):
    @unittest.skipUnless(fixture.checks.Image, "Pillow")
    def test_new_goal_on_old_video_frame_cannot_use_drift_within_pixel_filter(self):
        f = fixture.checks.VisualChecks()
        self.addCleanup(f.doCleanups)
        f.setUp()
        f.spec["visualChecks"]["regions"][0]["deltaThreshold"] = 10

        def capture(name, red):
            data = f.capture(name, (red, 255, 255, 255))
            for frame in data["actionEvidence"]["frames"]:
                frame["tree"] = {"id": "same"}
            refs = {k: data[k]["sha256"] for k in ("screenshot", "after", "video")}
            return source_reference.snapshot(f.spec, data, refs, f.observe("source", data))

        spec = deepcopy(f.spec)
        before = capture("before", 255)
        f.spec["acceptanceGoals"] = [fixture.pixels(metric="maxDelta", frame="loader", region="key")]
        self.assertTrue(iteration.retains(spec, f.spec))
        changed = capture("changed", 254)
        self.assertIn("visual", source_reference.inherit(before, changed, f.root, f.root))
        self.assertFalse(source_reference.inherit(before, capture("same", 255), f.root, f.root))

    def test_new_dom_goal_uses_original_geometry(self):
        f = fixture.checks.LayoutChecks()
        f.setUp()
        f.spec["layoutChecks"]["tolerancePx"] = 8

        def capture():
            data = fidelity_checks.observe(None, f.spec, "source", {}, f.source, None)
            return source_reference.snapshot(f.spec, {}, {}, data)

        old = capture()
        f.source["children"][0]["bounds"][0] += 1
        self.assertFalse(source_reference.differences(old, capture(), None, None))
        f.spec["acceptanceGoals"] = [fixture.position()]
        self.assertIn("layout", source_reference.differences(old, capture(), None, None))

    def test_new_timing_goal_preserves_first_available_interval_across_revisions(self):
        spec = dict(actionChecks=[dict(id="tap")])

        def reference(duration, origin=0):
            data = dict(actionEvidence=dict(steps=[dict(id="tap", triggerAt=origin+2)],
                        frames=[dict(tree={}, at=origin), dict(tree={}, at=origin+2+duration)]))
            measured = fidelity_checks.observe(None, spec, "source", data, None, None)
            return source_reference.snapshot(spec, data, {}, measured)

        first = reference(40)
        interim = reference(41)
        self.assertFalse(source_reference.inherit(first, interim, None, None))
        spec["acceptanceGoals"] = [dict(id="latency", dimension="Path", step="tap",
                                        metric="checkpointDeltaMs", threshold=8)]
        self.assertEqual(source_reference.differences(interim, reference(41), None, None), ["timings"])
        self.assertFalse(source_reference.differences(interim, reference(40, 100), None, None))

    def test_prediction_and_acceptance_are_independent(self):
        a, b = row("a", 5), row("b", 1)
        for r in (a, b):
            r["goals"]["0"]["repair"] = dict(hypothesis="align", reduction=8)
        preview(None, a)
        effect = preview(a, b)["effects"]["0"]
        self.assertEqual(effect["reduction"], 8)
        self.assertEqual(effect["neededReduction"], 4)
        self.assertEqual(effect["actualReduction"], 4)
        self.assertEqual(effect["status"], "MISSED")
        self.assertEqual(effect["action"], "VERIFY_REGRESSION")
        self.assertFalse(repair_context.needs_diagnosis(b))

    def test_first_recovery_is_not_stall_and_repetition_is_not_progress(self):
        a, b, c, d = missing("a"), row("b", 4), missing("c"), row("d", 4)
        preview(None, a)
        report = preview(a, b)
        self.assertEqual(report["decision"], "RECOVERED")
        self.assertEqual(report["candidates"][0]["build"], "b")
        self.assertFalse(repair_context.needs_diagnosis(b))
        self.assertEqual(preview(b, c)["decision"], "REGRESSED")
        self.assertEqual(preview(c, d)["decision"], "STALLED")
        self.assertTrue(repair_context.needs_diagnosis(d))

    def test_recovery_cannot_erase_a_regression_or_reward_an_unverified_edit(self):
        a, b = missing("a"), row("a", 3)
        preview(None, a)
        self.assertEqual(preview(a, b)["decision"], "UNVERIFIED")
        c = row("c", 3)
        self.assertEqual(preview(b, c)["decision"], "RECOVERED")
        d = missing("d")
        preview(c, d)
        self.assertEqual(preview(d, row("e", 5))["decision"], "REGRESSED")
        self.assertEqual(preview(d, row("f", 1))["decision"], "IMPROVED")
        self.assertEqual(preview(a, missing("b"))["decision"], "INCOMPLETE")
        self.assertEqual(preview(a, row("z", 1))["decision"], "RECOVERED")

    def test_two_verified_misses_trigger_new_strategy_despite_small_improvements(self):
        previous = None
        for i, value in enumerate((10, 9, 8, 4)):
            current = row(str(i), value)
            current["goals"]["0"]["repair"] = dict(hypothesis="align", reduction=3)
            result = preview(previous, current)
            if i:
                action = ("CHECK_CAUSE", "CHANGE_STRATEGY", "CONTINUE")[i-1]
                self.assertEqual(result["effects"]["0"]["action"], action)
                self.assertEqual(result["strategies"]["0"]["action"], action)
                self.assertEqual(repair_context.needs_diagnosis(current), i == 2)
            previous = current

    def test_missing_and_regressing_different_metrics(self):
        a, b = row("a", 3, 4), row("b", 2, 6)
        a["goals"]["0"].update(value=None, excess=None)
        preview(None, a)
        p = preview(a, b)
        self.assertEqual(p["decision"], "REGRESSED")
        self.assertEqual(p["recovered"], ["0"])
        self.assertEqual(p["regressed"], ["1"])

    def test_complete_batch_requires_same_build_per_group_and_exact_contract(self):
        rule = fixture.position()
        specs = [dict(id=pid, acceptanceGoals=[rule], buildGroups=dict(target="shared")) for pid in "ab"]

        def outcome(build):
            r = row(build, 1)
            r["goals"] = dict(alignment=dict(rule, operator="<=", unit="px", value=1, excess=0, status="PASS"))
            preview(None, r)
            return r

        batch = dict(final=True, outcomes=dict(a=outcome("one"), b=outcome("two")))
        self.assertEqual(metric_closure.incomplete(specs, batch), ["a", "b"])
        specs[1]["buildGroups"]["target"] = "separate"
        self.assertFalse(metric_closure.incomplete(specs, batch))
        self.assertEqual(metric_closure.incomplete(specs, dict(batch, final=False)), ["a", "b"])
        self.assertEqual(metric_closure.incomplete(specs, dict(batch, outcomes={"a": outcome("one")})), ["b"])
        for invalid in (dict(value=True), dict(value=2), dict(excess=1), dict(unit="dp"),
                        dict(threshold=2), dict(component="other"), dict(status="FAIL")):
            changed = deepcopy(batch)
            changed["outcomes"]["b"]["goals"]["alignment"].update(invalid)
            self.assertEqual(metric_closure.incomplete(specs, changed), ["b"])
        batch["outcomes"]["b"]["code"] = "changed"
        self.assertEqual(metric_closure.incomplete(specs, batch), ["b"])

    def test_slice_review_rejects_incomplete_metric_proof(self):
        plan = dict(paths=[dict(id="p", acceptanceId="a", acceptanceGoals=[fixture.position()])],
                    tasks=[dict(id="t", acceptanceId="a", sliceId="s")])
        latest = dict(p=(dict(status="PASS", refs={"proof": "digest"}), {}))
        report = delivery_review.slice_report(dict(workflowStatus="complete"), plan, latest, {}, True)
        self.assertEqual(report["evidenceStatus"], "STALE")
        self.assertEqual(report["checklist"][0]["reason"], "METRICS")

    @unittest.skipUnless(fixture.checks.Image, "Pillow")
    def test_project_coverage_counts_only_current_formal_proof(self):
        f = fixture.Goals()
        self.addCleanup(f.doCleanups)
        for limit in (1, 2):
            flow, result = f.single_run(limit)
            report = assessment.run(flow.out)
            metrics = report["engineering"]["metricCoverage"]
            self.assertEqual(metrics["required"], 1)
            self.assertEqual(metrics["over"], 2-limit)
            self.assertEqual(metrics["converged"], limit == 2)
            self.assertEqual(metrics["verified"], limit-1)
            self.assertEqual(metrics["rows"][0]["initial"], 1)
            self.assertIn("工程指标覆盖与收敛", assessment.markdown(report))
        (flow.out / "verification-history.json").write_text("{}")
        stale = assessment.run(flow.out)
        self.assertEqual(stale["engineering"]["metricCoverage"]["missing"], 1)
        self.assertFalse(stale["engineering"]["metricCoverage"]["converged"])
        self.assertIn("metrics", stale["projectDelivery"]["reasons"])

    def test_changed_source_resets_trends_for_the_following_round(self):
        for key in ("source", "oracle", "identity"):
            a, b, c = row("a", 8), row("b", 2), row("c", 5)
            b[key] = c[key] = "new"
            preview(None, a)
            change = preview(a, b)
            self.assertEqual(change["decision"], "UNVERIFIED")
            self.assertIsNone(change["effects"]["0"]["actualReduction"])
            self.assertEqual(preview(b, c)["decision"], "REGRESSED")

    def test_blocked_measurement_neither_advances_trend_nor_confirms_prediction(self):
        a, b, c = row("a", 8), dict(row("b", 2), status="BLOCKED"), row("c", 5)
        preview(None, a)
        change = preview(a, b)
        self.assertEqual(change["lastExcess"], {"0": 7})
        self.assertEqual(change["decision"], "UNVERIFIED")
        self.assertEqual(change["effects"]["0"]["status"], "UNVERIFIED")
        recovered = preview(b, c)
        self.assertEqual(recovered["decision"], "IMPROVED")
        self.assertEqual(recovered["effects"]["0"]["status"], "UNVERIFIED")

    def test_first_complete_candidate_after_alternating_gaps(self):
        a, b, c = row("a", 4, 4), row("b", 4, 4), row("c", 4, 4)
        a["goals"]["0"].update(value=None, excess=None)
        b["goals"]["1"].update(value=None, excess=None)
        preview(None, a)
        preview(a, b)
        p = preview(b, c)
        self.assertEqual(p["decision"], "STALLED")
        self.assertEqual([x["build"] for x in p["candidates"]], ["c"])

    def test_optional_timing_disagreement_requires_review_only_when_promoted(self):
        def witness(mapping):
            return source_reference.witness(None, dict(availableTimings=mapping), "", [], {}, None)

        for alternative in ({"tap": "41"}, {}):
            anchor = dict(availableTimings={"tap": "40"})
            samples = [witness(anchor["availableTimings"]), witness(alternative)]
            self.assertFalse(source_reference.instability(*samples))
            source_reference.seal_timings(anchor, samples)
            intermediate = {}
            self.assertFalse(source_reference.inherit(anchor, intermediate, None, None))
            self.assertEqual(source_reference.differences(intermediate, dict(timings={"tap": "40"}),
                                                        None, None), ["timings"])
            self.assertFalse(source_reference.differences(intermediate, dict(timings={"other": "1"}), None, None))

    def test_coverage_rejects_cross_round_and_superseded_measurements(self):
        rule = fixture.position()

        def passed(build):
            r = row(build, 1)
            r["goals"] = dict(alignment=dict(rule, unit="px", operator="<=", value=1, excess=0, status="PASS"))
            preview(None, r)
            return r

        rounds = [dict(final=True, outcomes=dict(a=passed("first"))),
                  dict(final=True, outcomes=dict(b=passed("second")))]

        def matrix(current):
            history = acceptance_goals.history(rounds)
            paths = [dict(id=k, status="PASS", goalHistory=v, acceptanceGoals=[rule]) for k, v in history.items()]
            return metric_closure.matrix(paths, current)

        self.assertFalse(matrix(True)["converged"])
        rounds[-1]["outcomes"]["a"] = dict(status="FAIL")
        self.assertEqual(matrix(False)["missing"], 1)
        rounds[-1]["outcomes"]["a"] = passed("second")
        self.assertTrue(matrix(True)["converged"])
        rounds[-1]["outcomes"]["a"]["code"] = "unrelated"
        self.assertFalse(matrix(True)["converged"])

    @unittest.skipUnless(fixture.checks.Image, "Pillow")
    def test_build_and_file_receipts_are_independent_of_matching_preview(self):
        f = fixture.Goals()
        self.addCleanup(f.doCleanups)
        flow, result = f.single_run(2)
        root = flow.out
        specs = gov.read(root / "test-design.json")["cases"]
        record = gov.read(root / "delivery.json")
        history = root / "verification-history.json"
        original = gov.read(history)
        self.assertFalse(delivery_review._metric_issues(root, record, specs, "attempt-02"))
        for field, alias in (("build", "targetBuild"), ("source", "sourceBuild"),
                             ("identity", None), ("fileBasis", None)):
            data = deepcopy(original)
            outcome = data["rounds"][-1]["outcomes"]["CASE-1"]
            outcome[field] = "incorrect"
            if alias:
                outcome["preview"][alias] = outcome[field]
            put(history, data)
            issues = delivery_review._metric_issues(root, record, specs, "attempt-02")
            self.assertEqual(issues["CASE-1"]["reason"], "METRICS")
