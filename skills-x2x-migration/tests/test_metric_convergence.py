"""Exercise source checkpoints, trusted metrics and constrained strategy selection."""
from copy import deepcopy
import unittest
from unittest.mock import patch

from test_metric_closure import fixture, preview, row, put
import acceptance_goals
import fidelity_checks as fidelity
import metric_coverage
import metric_policy
import repair_context
import stability


def scenario(mapped=True):
    case = dict(id="visit", actions=[{}, {}], actionChecks=[dict(id="open"), dict(id="close")],
                layoutChecks=fixture.runs.layout())
    if mapped:
        case["layoutChecks"]["transitions"] = [
            dict(id="confirm", source=[dict(id="prompt", role="button")],
                 target=[dict(id="confirmAction", role="button")])]
    case["layoutChecks"]["tolerancePx"] = 10
    policy = dict(coverage=[dict(id="controls", metric="maxPositionDelta", threshold=1,
                                 select=dict(interactive=True))])
    metric_policy.apply(dict(metricPolicy=policy), [case], None, {})
    fidelity.validate(case)
    return case


def observe(spec, side, dx=0, *, before=False, missing=False):
    final = dict(id="result", role="text", bounds=[0,0,30,20])
    popup = dict(id="prompt" if side == "source" else "confirmAction", role="button",
                 bounds=[dx,0,dx+4,3], clickable=True, text="private label")
    frames = [popup if before else final, final if missing else popup, final]
    data = dict(actionEvidence=dict(frames=[dict(tree=tree) for tree in frames]))
    return fidelity.observe(None, spec, side, data, final, None)


class Convergence(unittest.TestCase):
    def test_transient_source_gap_requires_explicit_mapping(self):
        case = scenario(False)
        frozen = deepcopy(case)
        with self.assertRaises(metric_coverage.CoverageGap) as caught:
            observe(case, "source", before=True)
        gaps = caught.exception.gaps
        self.assertEqual([(g["phase"],g["step"]) for g in gaps], [("before", None), ("transition","open")])
        self.assertNotIn("private label", str(gaps))
        self.assertEqual(case, frozen)

    def test_transition_metric_is_measured_at_the_source_visible_state(self):
        case = scenario()
        source = observe(case, "source")
        for dx, status in [(1, "PASS"), (2, "FAIL")]:
            report = fidelity.compare(case, source, observe(case, "target", dx))
            self.assertEqual(report["layoutChecks"]["status"], status)
            goal, = [g for g in acceptance_goals.collect(report).values() if g.get("phase")]
            self.assertEqual(goal["value"], dx)
        issue, = report["layoutChecks"]["issues"]
        self.assertEqual((issue["phase"], issue["step"]), ("transition","open"))
        report = fidelity.compare(case, source, observe(case, "target", missing=True))
        self.assertEqual(report["layoutChecks"]["status"], "FAIL")
        self.assertIsNone(report["layoutChecks"]["goals"][-1]["value"])

    def test_source_transition_absence_and_invalid_binding_block(self):
        case = scenario()
        with self.assertRaisesRegex(ValueError, "unobserved source transition"):
            observe(case, "source", missing=True)
        case["acceptanceGoals"][-1]["step"] = "open"
        with self.assertRaisesRegex(ValueError, "timeline selector"):
            fidelity.validate(case)

    def test_same_build_extension_cannot_replace_the_trusted_reference(self):
        a, b, c = row("a", 8), row("a", 2, 3), row("c", 5, 2)
        preview(None, a)
        extension = preview(a, b)
        self.assertFalse(extension["verifiedEdit"])
        self.assertEqual(extension["lastExcess"], {"0":7, "1":2})
        self.assertFalse(extension["candidates"])
        result = preview(b, c)
        self.assertEqual(result["decision"], "IMPROVED")
        self.assertEqual(result["effects"]["0"]["status"], "UNVERIFIED")
        self.assertEqual(result["metricHistory"]["0"]["first"], 8)

    def test_partial_cannot_earn_progress_or_a_place_in_the_frontier(self):
        a, b, c = row("a", 5), row("b", 3), row("c", 4)
        a["goals"]["0"]["samples"] = [5,4,3]
        preview(None, a)
        result = preview(a, b)
        self.assertEqual(result["decision"], "UNVERIFIED")
        self.assertEqual(result["stability"]["0"]["requiredSamples"], 3)
        self.assertEqual(result["metricHistory"]["0"]["best"], 5)
        self.assertEqual(result["lastExcess"]["0"], 4)
        self.assertEqual([p["build"] for p in result["candidates"]], ["a"])
        self.assertIsNone(result["effects"]["0"]["actualReduction"])
        c["goals"]["0"].update(samples=[4,3,4], requiredSamples=3)
        follow = preview(b, c)
        self.assertEqual(follow["decision"], "IMPROVED")
        self.assertIsNone(follow["effects"]["0"]["actualReduction"])

    def test_complete_series_exposes_spread_and_failed_indices(self):
        series = [row("a", v)["goals"] for v in (1,4,2)]
        stability.combine(series, 3)
        goal = series[-1]["0"]
        stats = stability.summary(goal)
        self.assertTrue(stats["complete"])
        self.assertEqual(stats["status"], "INTERMITTENT")
        self.assertEqual([stats[k] for k in ("best","worst","spread")], [1,4,3])
        self.assertEqual(stats["failedSamples"], [2,3])
        self.assertFalse(stability.valid(dict(goal, requiredSamples=4)))

    def test_below_minimum_selects_only_a_different_unused_method(self):
        for change, hypothesis, switch in ((1,"size",True), (1," SPACING ",False), (0,"size",False), (-1,"size",False)):
            a, b, c = row("a",8), row("b",8-change), row("c",6)
            for r in (a,b,c):
                r["goals"]["0"].update(minImprovement=2,repair=dict(
                    method="m1", hypothesis="spacing", reduction=3,
                    alternatives=[dict(method="m2", hypothesis=hypothesis, reduction=2)]))
            preview(None, a)
            result = preview(a,b)
            self.assertEqual(not repair_context.needs_diagnosis(b), switch)
            if switch:
                self.assertEqual(result["decision"], "STALLED")
                self.assertEqual(result["strategies"]["0"]["method"], "m2")
                self.assertEqual(result["effects"]["0"]["action"], "SWITCH_METHOD")
                preview(b,c)
                self.assertTrue(repair_context.needs_diagnosis(c))

    @unittest.skipUnless(fixture.checks.Image, "Pillow")
    def test_real_early_failure_keeps_missing_samples_out_of_history(self):
        f = fixture.Goals()
        self.addCleanup(f.doCleanups)
        def write(path, data):
            if isinstance(data, dict) and "plugins" in data:
                data.setdefault("policy", {}).update(targetSamples=3)
            put(path, data)
        with patch.object(fixture, "put", side_effect=write):
            flow, result = f.single_run(2)
        self.assertEqual(result["status"], "PASS", result)
        from test_detached import get
        report = get(flow.out / "attempt-01/repair-tasks.json")["CASE-1"]["preview"]
        self.assertEqual(report["partial"], ["image"])
        self.assertEqual(report["stability"]["image"]["completedSamples"], 1)
        self.assertNotIn("best", report["metricHistory"]["image"])
        self.assertEqual(report["strategies"]["image"]["action"], "REMEASURE")

    def test_initial_checkpoint_threshold_and_frozen_source_reference(self):
        import source_reference
        case = scenario()
        def measured(before):
            final = dict(id="result", role="text", bounds=[0,0,30,20])
            initial = dict(id="prompt", role="button", bounds=[0,0,4,3], clickable=True)
            data = dict(actionEvidence=dict(frames=[dict(tree=t) for t in (initial if before else final,initial,final)]))
            result = fidelity.observe(None, case, "source", data, final, None)
            return source_reference.snapshot(case, data, {}, result)
        previous = measured(True)
        self.assertFalse(source_reference.differences(previous, measured(True), None, None))
        self.assertIn("steps", source_reference.differences(previous, measured(False), None, None))
        source = observe(case, "source", before=True)
        result = fidelity.compare(case, source, observe(case, "target", 2, before=True))
        issue = next(i for i in result["layoutChecks"]["issues"] if "goal" in i)
        self.assertEqual(issue["phase"], "before")

    def test_missing_action_frames_and_unmapped_steps_cannot_shrink_scope(self):
        case = scenario()
        with self.assertRaisesRegex(ValueError, "incomplete source"):
            metric_coverage.reconcile(case, {}, {}, None)
        case.pop("acceptanceGoals")
        case.pop("actionChecks")
        policy = dict(coverage=[dict(id="scope", metric="maxSizeDelta", threshold=0, select=dict(interactive=True))])
        with self.assertRaisesRegex(ValueError, "missing source interaction"):
            metric_policy.apply(dict(metricPolicy=policy), [case], None, {})

    def test_partial_sample_is_not_a_formal_pass(self):
        import metric_closure
        rule = fixture.position()
        r = row("a", 0)
        r["goals"] = dict(alignment=dict(rule, unit="px", operator="<=", value=0, status="PASS",
                                         excess=0, samples=[0], requiredSamples=3))
        preview(None, r)
        specs = [dict(id="p", acceptanceGoals=[rule])]
        self.assertEqual(metric_closure.incomplete(specs, dict(final=True, outcomes={"p":r})), ["p"])
        self.assertFalse(r["preview"]["candidates"])
        self.assertFalse(r["preview"]["lastExcess"])

    def test_slice_first_failure_does_not_claim_all_repetitions(self):
        import evidence
        f = fixture.runs.FidelityRun()
        self.addCleanup(f.doCleanups)
        flow = f.slice()
        flow.spec["channels"].append("tree")
        flow.spec.update(layoutChecks=fixture.runs.layout(), acceptanceGoals=[fixture.position(component="title")])
        source = dict(id="result", role="text", bounds=[0,0,4,4])
        flow.pair["source"]["tree"] = flow.store("src", source)
        flow.pair["target"]["tree"] = flow.store("dst", dict(source, bounds=[2,0,6,4]))
        repeat = dict(flow.pair["target"], runId="repeat", tree=flow.store("second", source))
        pair = dict(flow.pair, targetRepeats=[repeat])
        result = evidence.evaluate(flow.root, dict(paths=[flow.spec], targetSamples=2), flow.check,
                                   "v", {"path":pair}, set())["path"]
        self.assertEqual(result["route"], "IMPLEMENTATION")
        goal = acceptance_goals.collect(result["results"])["alignment"]
        self.assertEqual(goal["samples"], [2])
        self.assertEqual(goal["requiredSamples"], 2)
        self.assertFalse(stability.valid(goal))

    def test_final_step_mapping_only_covers_the_identical_endpoint(self):
        case = scenario(False)
        case["layoutChecks"]["components"][0]["step"] = "close"
        tree = dict(id="result", role="button", bounds=[0,0,4,3], clickable=True)
        frames = [dict(tree={}), dict(tree={}), dict(tree=tree)]
        evidence = dict(actionEvidence=dict(frames=frames))
        metric_coverage.reconcile(case, tree, evidence, None)
        with self.assertRaises(metric_coverage.CoverageGap):
            metric_coverage.reconcile(case, dict(tree, bounds=[1,0,5,3]), evidence, None)
        frames[1]["tree"] = tree
        with self.assertRaises(metric_coverage.CoverageGap):
            metric_coverage.reconcile(case, tree, evidence, None)

    def test_timeline_basis_binds_source_fact_even_for_identical_geometry(self):
        case = scenario()
        case["factRefs"] = ["a", "b"]
        def basis(ref):
            case["layoutChecks"]["transitions"][0]["factRef"] = ref
            fidelity.validate(case)
            result = fidelity.compare(case, observe(case, "source"), observe(case, "target"))
            return result["layoutChecks"]["goals"][-1]["sourceBasis"]
        self.assertNotEqual(basis("a"), basis("b"))

    def test_second_incomplete_round_does_not_reset_the_sample_plan(self):
        a, b, c = row("a", 5), row("b", 3), row("c", 2)
        a["goals"]["0"]["samples"] = [5,4,3]
        preview(None, a)
        preview(a, b)
        report = preview(b, c)
        self.assertEqual(report["decision"], "UNVERIFIED")
        self.assertEqual(report["stability"]["0"]["requiredSamples"], 3)
        self.assertEqual(report["lastExcess"], {"0":4})
        replay = row("a", 2)
        replay["goals"]["0"]["samples"] = [1,2,1]
        self.assertFalse(preview(c, replay)["verifiedEdit"])
        self.assertEqual(replay["preview"]["metricHistory"]["0"]["last"], 5)

    def test_stale_sampling_summary_cannot_discharge_a_final_goal(self):
        import metric_closure
        rule = fixture.position()
        r = row("a", 0)
        goal = dict(rule, unit="px", operator="<=", value=0, status="PASS", excess=0,
                    samples=[0,0], requiredSamples=2)
        r["goals"] = dict(alignment=goal)
        preview(None, r)
        specs = [dict(id="p", acceptanceGoals=[rule])]
        batch = dict(final=True, outcomes={"p":r})
        self.assertFalse(metric_closure.incomplete(specs, batch))
        goal.pop("samples")
        goal.pop("requiredSamples")
        self.assertEqual(metric_closure.incomplete(specs, batch), ["p"])
        for values in ([False], ["0"], None):
            self.assertFalse(stability.summary(dict(goal, samples=values))["complete"])

    def test_repeated_miss_cannot_switch_on_regression_or_zero_gain(self):
        for last in (7, 9):
            prior = None
            for build, value in zip("abc", (8,7,last)):
                current = row(build, value)
                current["goals"]["0"]["repair"] = dict(method="m1", hypothesis="spacing", reduction=3,
                    alternatives=[dict(method="m2", hypothesis="width", reduction=2)])
                report = preview(prior, current)
                prior = current
            self.assertEqual(report["strategies"]["0"]["method"], "m1")
            self.assertTrue(repair_context.needs_diagnosis(current))

    def test_stall_cannot_partially_advance_the_repair_plan(self):
        a, b = row("a", 8, 5), row("b", 7, 5)
        for r in (a,b):
            r["goals"]["0"].update(minImprovement=2, repair=dict(method="m1", hypothesis="spacing",
                reduction=3, alternatives=[dict(method="m2", hypothesis="size", reduction=2)]))
        preview(None, a)
        report = preview(a,b)
        self.assertTrue(repair_context.needs_diagnosis(b))
        self.assertEqual(report["strategies"]["0"]["method"], "m1")

    @unittest.skipUnless(fixture.checks.Image, "Pillow")
    def test_interrupted_media_comparison_preserves_the_sample_obligation(self):
        from test_detached import get
        f = fixture.Goals()
        self.addCleanup(f.doCleanups)

        def write(path, data):
            if isinstance(data, dict) and "plugins" in data:
                data.setdefault("policy", {}).update(targetSamples=3)
                data["plugins"]["compare"][-1] = 'print("{}")'
            put(path, data)

        with patch.object(fixture, "put", side_effect=write):
            flow, result = f.single_run(2)
        self.assertEqual(result["status"], "BLOCKED")
        folder = flow.out / "attempt-01"
        samples = get(folder / "stability.json")
        self.assertFalse(samples["passed"])
        self.assertEqual((len(samples["samples"]), samples["required"]), (1, 3))
        report = get(folder / "repair-tasks.json")["CASE-1"]["preview"]
        self.assertEqual(report["decision"], "UNVERIFIED")
        self.assertFalse(report["candidates"])
        self.assertFalse(report["lastExcess"])
