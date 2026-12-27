"""Recompute bounds from the same observations used by the migration gates."""
from copy import deepcopy
import unittest

import test_fidelity_checks as checks
import test_fidelity_run as runs
import test_visual_preview as preview
from test_detached import get, put

import acceptance_goals as goals
import assessment
import capability_plan
import fidelity_checks as fidelity
import iteration
import repair_context
import source_reference


def position(**overrides):
    return dict(dict(id="alignment", dimension="DOM", metric="maxPositionDelta",
                     component="purchase", threshold=1), **overrides)


def pixels(**overrides):
    return dict(dict(id="image", dimension="UI", metric="changedPixelRatio",
                     frame="screenshot", threshold=0), **overrides)


class Goals(unittest.TestCase):
    def fixture(self, cls):
        f = cls()
        self.addCleanup(f.doCleanups)
        f.setUp()
        return f

    def test_invalid_units_scopes_and_duplicate_measurements(self):
        spec = checks.example()
        for bad in ([], [position(), position(id="alias")], [position(), position(metric="maxSizeDelta")],
                    [pixels()], [position(step="unknown")], [position(component="ghost")],
                    [position(unit="dp")], [position(operator=">=")], [position(dimension="UI")],
                    [position(required=False)], [position(minImprovement=-1)], [position(metric="external")],
                    *[[position(threshold=v)] for v in (True, -1, "0", float("inf"), float("nan"))]):
            with self.subTest(bad=bad), self.assertRaises(ValueError):
                fidelity.validate(dict(spec, acceptanceGoals=bad))

    def test_frozen_goals_and_source_geometry_cannot_drift(self):
        f = self.fixture(checks.LayoutChecks)
        f.spec["layoutChecks"]["tolerancePx"] = 8
        f.spec["acceptanceGoals"] = [position()]
        original = deepcopy(f.spec)
        f.spec["acceptanceGoals"][0]["threshold"] = 2
        self.assertFalse(iteration.retains(original, f.spec))
        self.assertFalse(iteration.retains(original, checks.example()))

        def reference():
            measured = fidelity.observe(None, original, "source", {}, f.source, None)
            return source_reference.snapshot(original, {}, {}, measured)
        old = reference()
        f.source["children"][0]["bounds"][0] += 1
        self.assertIn("layout", source_reference.differences(old, reference(), None, None))

    @unittest.skipUnless(checks.Image, "Pillow")
    def test_source_goal_region_stays_fixed_even_when_target_allows_small_deltas(self):
        f = self.fixture(checks.VisualChecks)
        f.spec["visualChecks"]["deltaThreshold"] = 10
        f.spec["visualChecks"]["regions"][0]["deltaThreshold"] = 10
        f.spec["acceptanceGoals"] = [pixels(frame="loader", region="key", threshold=.5)]
        fidelity.validate(f.spec)
        def reference(name, color):
            row = f.capture(name, color)
            for frame in row["actionEvidence"]["frames"]:
                frame["tree"] = dict(id="same")
            captures = {k: row[k]["sha256"] for k in ("screenshot", "after", "video")}
            return source_reference.snapshot(f.spec, row, captures, f.observe("source", row))
        base = reference("initial", (255, 255, 255, 255))
        changed = reference("new", (254, 255, 255, 255))
        self.assertIn("visual", source_reference.differences(base, changed, f.root, f.root))

    def test_decimal_boundaries_and_new_business_failures(self):
        delta = goals.geometry([1.1, 0, 2.1, 1], [1.2, 0, 2.2, 1])
        self.assertEqual((delta["dx"], delta["dw"]), (.1, 0))
        def row(value):
            return dict(build=str(value), goals={"ratio": dict(value=value, excess=value, minImprovement=.1)})
        before, after = row(.3), row(.2)
        self.assertEqual(goals.trend(before, after, True)["decision"], "IMPROVED")
        after["differences"] = [dict(channel="logic", dimension="Path")]
        report = goals.trend(before, after, True)
        self.assertEqual(report["decision"], "REGRESSED")
        self.assertEqual(report["newFailures"], ["logic"])
        self.assertEqual(goals.trend(row(0), row(0), True)["decision"], "MET")

    def test_before_frame_never_uses_final_layout_to_infer_a_cause(self):
        spec = dict(actions=["submit"], acceptanceGoals=[position()])
        visual = dict(channel="visualChecks", dimension="UI", frame="screenshot", sourceComponents=["one"])
        layout = dict(channel="layoutChecks", dimension="DOM", component="one", goal=dict(id="final"))
        first = dict(layout, phase="before", goal=dict(id="initial"))
        targets = repair_context.targets(spec, [visual, layout, first], [])
        self.assertEqual(targets[0]["inspect"]["relatedGoals"], ["initial"])

    def test_geometry_below_legacy_tolerance_and_signed_diagnosis(self):
        f = self.fixture(checks.LayoutChecks)
        f.spec["layoutChecks"]["tolerancePx"] = 6
        f.spec["acceptanceGoals"] = [position(), position(id="size", metric="maxSizeDelta", threshold=3)]
        fidelity.validate(f.spec)
        f.button["bounds"] = f.button["children"][0]["bounds"] = [3, 2, 15, 12]
        result = f.check_pair()
        self.assertEqual(result["status"], "FAIL")
        issue, = result["issues"]
        self.assertEqual(issue["geometry"], dict(dx=2, dy=0, dw=-3, dh=0))
        self.assertEqual(issue["goal"]["excess"], 1)
        self.assertEqual(result["goals"][1]["status"], "PASS")
        f.spec["acceptanceGoals"][0]["threshold"] = 2
        self.assertEqual(f.check_pair()["status"], "PASS")
        f.spec["layoutChecks"]["tolerancePx"] = 0
        self.assertEqual(f.check_pair()["status"], "FAIL")

    @unittest.skipUnless(checks.Image, "Pillow")
    def test_recording_region_and_real_checkpoint_timing(self):
        f = self.fixture(checks.VisualChecks)
        f.spec["visualChecks"]["regions"][0]["deltaThreshold"] = 25
        f.spec["acceptanceGoals"] = [pixels(frame="loader", metric="maxDelta", region="key", threshold=10),
                                     dict(id="time", dimension="Path", metric="checkpointDeltaMs",
                                          step="submit", threshold=5)]
        fidelity.validate(f.spec)
        a, b = f.capture("a"), f.capture("b", (230, 255, 255, 255))
        b["actionEvidence"]["frames"][1]["at"] += 8
        report = fidelity.compare(f.spec, f.observe("source", a), f.observe("target", b))
        image = report["visualChecks"]["issues"][0]
        self.assertEqual(image["goal"]["value"], 25)
        self.assertEqual(image["diffBounds"], [0, 0, 1, 1])
        self.assertEqual(goals.collect(report)["time"]["excess"], 3)
        del a["actionEvidence"]["steps"][0]["triggerAt"]
        with self.assertRaises(ValueError):
            goals.timings(f.spec, a)

    def test_slice_uses_measured_component_even_if_tree_check_also_fails(self):
        f = runs.FidelityRun()
        self.addCleanup(f.doCleanups)
        flow = f.slice()
        flow.spec["channels"].append("tree")
        flow.spec.update(layoutChecks=dict(runs.layout(), tolerancePx=5),
                         acceptanceGoals=[position(component="title", threshold=0)])
        runs.evidence.require_ready([flow.spec])
        for x, (side, row) in enumerate(flow.pair.items()):
            row["tree"] = flow.store(side, dict(id="result", role="text", bounds=[x, 0, 4+x, 4]))
        results = flow.route("IMPLEMENTATION")["results"]
        self.assertEqual(goals.collect(results)["alignment"]["value"], 1)
        self.assertEqual(results["layoutChecks"]["status"], "FAIL")

    @unittest.skipUnless(checks.Image, "Pillow")
    def test_preview_uses_same_region_and_cannot_close_formal_checks(self):
        f = self.fixture(preview.PreviewTests)
        f.plan.update(visualChecks=dict(regions=[dict(id="part", bounds=[0, 0, 2, 2])]),
                      acceptanceGoals=[pixels(region="part")])
        f.make_frame("target", point=(1, 1))
        result = f.cli("DIFFERENCES")
        self.assertEqual(result["goals"]["image"]["value"], .25)
        f.plan["acceptanceGoals"][0]["frame"] = "after"
        f.cli("INCOMPLETE")

    def test_diagnose_oscillation_and_regression_without_counting_a_pass(self):
        previous = None
        for index, value in enumerate([4, 6, 4, 3.9]):
            current = dict(identity="same", source="source", build=str(index), code=str(index), files="names",
                           status="FAIL", goals=dict(layout=dict(value=value, excess=value, status="FAIL",
                                                                 minImprovement=1)))
            repair_context.preview(previous, current)
            self.assertEqual(current["preview"]["decision"],
                             ["BASELINE", "REGRESSED", "OSCILLATING", "STALLED"][index])
            self.assertEqual(repair_context.needs_diagnosis(current), index > 0)
            previous = current
        self.assertEqual(current["preview"]["candidate"], "0")

    def test_joint_diagnosis_respects_the_measured_component_and_step(self):
        spec = dict(acceptanceGoals=[position()], layoutChecks=dict(components=[dict(id="one", step="open")]))
        visual = dict(channel="visualChecks", dimension="UI", step="open", sourceComponents=["one"])
        layout = dict(channel="layoutChecks", dimension="DOM", component="one", step="open",
                      geometry=dict(dx=3, dy=0, dw=0, dh=0), goal=dict(id="position"))
        other = dict(layout, step="close", goal=dict(id="unrelated"))
        target = repair_context.targets(spec, [visual, layout, other], [])[0]
        self.assertEqual(target["inspect"]["relatedGoals"], ["position"])
        self.assertEqual(target["inspect"]["checks"], ["parent-position-and-spacing"])

    def test_truncated_checkpoints_block_collection_before_comparison(self):
        spec = dict(actionChecks=[dict(id="tap")], acceptanceGoals=[
            dict(id="clock", dimension="Path", step="tap", metric="checkpointDeltaMs", threshold=1)])
        for steps, frames in (([], []), ([{}], [{}]), ([None], [{}, {}]), ([{}], [None, None])):
            with self.subTest(steps=steps, frames=frames), self.assertRaisesRegex(ValueError, "incomplete"):
                fidelity.observe(None, spec, "source", dict(actionEvidence=dict(steps=steps, frames=frames)),
                                 None, None)

    def test_native_checkpoint_clock_metadata_must_agree_before_freezing_or_comparing(self):
        actions = dict(actionChecks=[dict(id="tap")])
        spec = dict(actions, acceptanceGoals=[
            dict(id="clock", dimension="Path", step="tap", metric="checkpointDeltaMs", threshold=1)])
        row = dict(actionEvidence=dict(steps=[dict(id="tap", triggerAt=1)],
                                       frames=[dict(at=0, tree={}), dict(at=4, tree={})]))
        self.assertEqual(goals.timings(spec, row), {"tap": "3"})
        row["actionEvidence"].update(clockOrigin="video-start", timeUnit="ms")
        self.assertEqual(source_reference.snapshot(actions, row, {}, {})["availableTimings"], {"tap": "3"})
        for i in range(5):
            for metadata in (dict(timeUnit="s"), dict(clockOrigin="relative"), dict(clockOrigin="unknown")):
                bad = deepcopy(row)
                events = bad["actionEvidence"]
                bad["clockOrigin"] = "video-start"
                (bad, events, *events["steps"], *events["frames"])[i].update(metadata)
                with self.subTest(i=i, metadata=metadata), self.assertRaisesRegex(ValueError, "timing metadata"):
                    fidelity.observe(None, spec, "target", bad, None, None)
                self.assertNotIn("availableTimings", source_reference.snapshot(actions, bad, {}, {}))

    def test_checkpoint_delta_cannot_round_a_failure_to_the_threshold(self):
        spec = dict(actionChecks=[dict(id="tap")], acceptanceGoals=[
            dict(id="clock", dimension="Path", step="tap", metric="checkpointDeltaMs", threshold=.7)])
        def observe(at):
            row = dict(actionEvidence=dict(steps=[dict(id="tap", triggerAt=0)],
                                           frames=[dict(at=0), dict(at=at)]))
            return fidelity.observe(None, spec, "source", row, None, None)
        self.assertEqual(fidelity.compare(spec, observe(.1), observe(.8))["actionTiming"]["status"], "PASS")
        with self.assertRaisesRegex(ValueError, "precision"):
            fidelity.compare(spec, observe(.09999999999999999), observe(.8))

    def test_timing_only_requires_live_timestamps_and_keeps_thresholds_private(self):
        spec = dict(actionChecks=[dict(id="tap")], acceptanceGoals=[
            dict(id="clock", dimension="Path", step="tap", metric="checkpointDeltaMs", threshold=1)])
        fidelity.validate(spec)
        self.assertEqual(fidelity.request(spec), dict(timedCheckpoints=["tap"]))
        self.assertIn("eventTiming", capability_plan.requirements(spec))
        def observe(at):
            row = dict(actionEvidence=dict(steps=[dict(id="tap", triggerAt=1.1)],
                                           frames=[dict(at=0), dict(at=at)]))
            return fidelity.observe(None, spec, "source", row, None, None)
        self.assertEqual(fidelity.compare(spec, observe(2.3), observe(3.3))["actionTiming"]["status"], "PASS")
        with self.assertRaises(ValueError):
            observe(True)

    def test_progress_requires_new_code_and_build_and_guards_other_goals(self):
        def candidate(a, b, mark):
            return dict(files="names", code=mark, build=mark, source="source", identity="case",
                        goals={k: dict(value=v, excess=max(0, v-1), threshold=1, minImprovement=1)
                               for k, v in zip("ab", (a, b))})
        original = candidate(10, 1, "first")
        for a, b, mark, decision in [(5, 1, "second", "IMPROVED"), (9.9, 1, "second", "STALLED"),
                                     (2, 2, "second", "REGRESSED"), (1, 1, "first", "UNVERIFIED")]:
            current = candidate(a, b, mark)
            repair_context.preview(original, current)
            self.assertEqual(current["preview"]["decision"], decision)
        current = candidate(1, 1, "second")
        current["source"] = "different"
        repair_context.preview(original, current)
        self.assertFalse(current["preview"]["verifiedEdit"])

    @unittest.skipUnless(checks.Image, "Pillow")
    def single_run(self, limit):
        f = runs.FidelityRun()
        self.addCleanup(f.doCleanups)
        flow, cfg, case = f.prepare_single(["tree", "screenshot", "after"])
        case.update(visualChecks=runs.visual(), acceptanceGoals=[pixels(frame="after", region="title")])
        cfg["plugins"]["compare"] = ["{python}", "-c", """
import json,sys
req=json.load(sys.stdin)
decisions=[dict(id="CASE-1", channel=k, status="PASS", evidence="media") for k in ("screenshot", "after")]
print(json.dumps(dict(ok=True, comparable=True, evidence="media", decisions=decisions,
                      verificationId=req["verificationId"],captures=req["captures"])))
"""]
        cfg["maxAttempts"] = limit
        put(flow.profile, cfg)
        put(flow.cases, [case])
        return flow, runs.single.x2x.execute(flow.profile, flow.out)

    @unittest.skipUnless(checks.Image, "Pillow")
    def test_replan_keeps_authenticated_goal_history_without_granting_acceptance(self):
        flow, result = self.single_run(1)
        self.assertEqual(result["status"], "NEEDS_REPLAN", result)
        report = assessment.run(flow.out)
        first, = report["paths"][0]["goalHistory"]
        self.assertEqual(first["goals"]["image"]["status"], "FAIL")
        changed = get(flow.out / "result.json")
        changed["goalHistory"]["CASE-1"][0]["goals"]["image"]["value"] = 0
        put(flow.out / "result.json", changed)
        invalid = assessment.run(flow.out)
        self.assertEqual(invalid["recovery"]["status"], "INVALID")
        self.assertFalse(invalid["paths"][0]["goalHistory"])

    @unittest.skipUnless(checks.Image, "Pillow")
    def test_single_edit_rebuild_preview_and_formal_assessment(self):
        flow, result = self.single_run(2)
        self.assertEqual(result["status"], "PASS", result)
        task = get(flow.out / "attempt-01/repair-tasks.json")["CASE-1"]
        self.assertEqual(task["goals"]["image"]["value"], 1)
        self.assertTrue(any(t["issue"].get("goal") and t["components"] for t in task["repairTargets"]))
        report = assessment.run(flow.out)
        first, last = report["paths"][0]["goalHistory"]
        self.assertEqual(first["preview"]["decision"], "BASELINE")
        self.assertEqual(last["preview"]["decision"], "IMPROVED")
        self.assertTrue(last["preview"]["verifiedEdit"])
        self.assertEqual(last["goals"]["image"]["value"], 0)
        self.assertIn("构建预览", assessment.markdown(report))
