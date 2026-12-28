"""Source-owned transitions and bounded sampling through the migration controller."""
import json
import tempfile
import unittest
from pathlib import Path

import test_x2x
import test_preview_control
import governance as gov
import live_capture
import state_effects as effects
import workflow_evaluation as workflow


class Effects(unittest.TestCase):
    def setUp(self):
        self.spec = dict(id="item", input=dict(id="a"), channels=["logic"], localEffects=[
            dict(id="update", kind="value", channel="logic", before=["old"], after=["new"], expect="change")])

    def values(self, old, new, side="source"):
        return effects.project(self.spec, side, dict(observations=dict(logic=dict(old=old, new=new))), None, inline=True)

    def test_typed_transition_checks_both_endpoints(self):
        effects.validate(self.spec)
        source = self.values(False, True)
        for old, new, expected in [(0, True, "initial"), (False, 1, "outcome"), (False, False, "outcome")]:
            result = effects.compare(self.spec, dict(source=source, target=self.values(old, new, "target")))
            self.assertEqual(result["local:update"], expected)
        with self.assertRaisesRegex(ValueError, "source effect"):
            self.values(False, False)
        self.spec["localEffects"][0]["expect"] = "unchanged"
        source = self.values(False, False)
        self.assertTrue(effects.compare(self.spec, dict(source=source, target=self.values(False, True, "target"))))

    def test_source_input_and_selector_are_required(self):
        spec = dict(self.spec, dynamicContent=[dict(id="price", kind="replayable", reason="fixture",
                                                  channel="logic", fixtureSha256=gov.digest(self.spec["input"]))])
        effects.validate(spec)
        with self.assertRaisesRegex(ValueError, "changed replay"):
            effects.validate(dict(spec, input=dict(id="b")))
        for kind in ("semantic-dynamic", "render-noise", "transient", "uncontrolled"):
            with self.assertRaises(ValueError):
                effects.validate(dict(self.spec, dynamicContent=[dict(id="x", kind=kind, reason="x", channel="logic")]))
        with self.assertRaises(ValueError):
            effects.path([10], [False])

    def test_same_item_required_for_cross_framework_node(self):
        rule = dict(id="select", kind="node", source=dict(id="s", itemKey="A"), target=dict(id="t", itemKey="A"),
                    step="tap", attribute="selected", expect="change")
        spec = dict(self.spec, localEffects=[rule], actionChecks=[dict(id="tap")])
        effects.validate(spec)
        def nodes(side, key, selected):
            return dict(id=rule[side]["id"], itemKey=key, selected=selected)
        def observe(side, key):
            frames = [dict(tree=nodes(side, key, value)) for value in (False, True)]
            return effects.project(spec, side, dict(actionEvidence=dict(frames=frames)), None)
        self.assertEqual(observe("source", "A"), observe("target", "A"))
        with self.assertRaises(ValueError):
            observe("target", "B")
        rule["target"]["itemKey"] = "B"
        with self.assertRaises(ValueError):
            effects.validate(spec)

    def test_app_content_local_pixels(self):
        from PIL import Image
        region = dict(id="icon", bounds=[1, 1, 2, 2], rectFormat="xywh", unit="px")
        spec = dict(self.spec, actionChecks=[dict(id="tap")], channels=["screenshot", "after"],
                    visualChecks=dict(regions=[region], statusBarPx=dict(source=1, target=2)),
                    localEffects=[dict(id="star", step="tap", kind="region", region="icon", expect="change")])
        effects.validate(spec)
        with tempfile.TemporaryDirectory() as folder:
            def observe(side, missing=False):
                offset = spec["visualChecks"]["statusBarPx"][side]
                for name in spec["channels"]:
                    im = Image.new("RGB", (30, 30+offset))
                    im.putpixel((0, 0), (offset, 30, 40))
                    if name == "after":
                        im.putpixel((15 if missing else 2, offset+2), (255, 0, 0))
                    im.save(Path(folder, name), format="PNG")
                return effects.project(spec, side, dict(observations=dict(screenshot="screenshot", after="after")),
                                       Path(folder), inline=True, viewport=[30,30])
            source = observe("source")
            self.assertEqual(source, observe("target"))
            self.assertEqual(effects.compare(spec, dict(source=source, target=observe("target", True))),
                             {"local:star": "outcome"})

    def test_effect_only_difference_creates_repair_even_if_other_checks_pass(self):
        spec = dict(self.spec, localEffects=[dict(id="mark", kind="node", step="tap", expect="change",
                                                  source=dict(id="s"), target=dict(id="t"), attribute="selected")],
                    actionChecks=[dict(id="tap")])
        plan = workflow.prepare({}, [spec], Path.cwd())
        before, after = gov.digest(False), gov.digest(True)
        values = {"item": {"logic": 1}}
        def run(left, right, code):
            signals = {"item": dict(source=dict(effects=dict(mark=left)), target=dict(effects=dict(mark=right)))}
            return workflow.compare(plan, values, values, [], 1, 1, 1, code, {}, signals)
        receipt, gaps = run([before, after], [before, before], "a")
        self.assertEqual(gaps[0]["channel"], "local:mark")
        previous = effects.decision([receipt], "item")
        self.assertEqual(effects.guidance(spec, previous)[0]["selector"]["step"], "tap")
        self.assertEqual(effects.decision([receipt], "item", previous)["decision"], "SWITCH_STRATEGY")
        same, _ = run([before, after], [before, after], "a")
        self.assertEqual(effects.decision([same], "item", previous)["decision"], "RECHECK_EXECUTION")
        fixed, gaps = run([before, after], [before, after], "b")
        self.assertEqual(gaps, [])
        restored = effects.decision([fixed], "item", previous)
        self.assertEqual(restored["restored"], ["local:mark"])
        self.assertEqual(effects.decision([receipt], "item", restored)["decision"], "REGRESSED")

    def test_dynamic_business_channel_replayed_in_nonvisual_migration(self):
        f = test_x2x.Workflow()
        f.setUp()
        self.addCleanup(f.doCleanups)
        file = f.example / "docs/cases.json"
        cases = json.loads(file.read_bytes())
        cases[1]["dynamicContent"] = [dict(id="total", kind="replayable", reason="same inputs",
                                           fixtureSha256=gov.digest(cases[1]["input"]), channel="logic")]
        file.write_text(json.dumps(cases))
        result = f.execute()
        self.assertEqual(result["status"], "PASS", result)
        self.assertEqual(result["effectDecisions"]["CASE-2"]["restored"], ["dynamic:total"])
        task = gov.read(f.out / "attempt-01/repair-tasks.json")["CASE-2"]
        self.assertEqual(task["effectRepairs"][0]["focus"], "business-effect")


class Readiness(unittest.TestCase):
    def setUp(self):
        f = test_preview_control.LivePreview()
        f.setUp()
        self.addCleanup(f.doCleanups)
        self.spec = f.c
        self.live = f.c["liveExecution"]
        self.live.update(maxFrames=3, retryFrames=2,
                         conditions={s: [dict(id="spinner", count=0), dict(id="row", count=1,
                                     attribute="loaded", equals=True)] for s in ("source", "target")})

    def test_skeleton_and_typed_state_cannot_pass(self):
        live_capture.validate(self.spec)
        rule = live_capture.request(self.spec, "source")
        window = live_capture.Window(rule, 0)
        def frame(at, loaded, spinner=False):
            tree = dict(id="a", children=[dict(id="row", loaded=loaded)] + ([dict(id="spinner")] if spinner else []))
            return window.add(at, at, tree, "identical")
        self.assertFalse(frame(1, True, True))
        self.assertFalse(frame(11, True, True))
        self.assertFalse(frame(21, 1))
        self.assertFalse(frame(31, True))
        self.assertTrue(frame(41, True))
        self.assertEqual(window.changes["readiness"], 3)
        with self.assertRaises(ValueError):
            frame(51, True)

    def test_no_unbounded_retries(self):
        for value in [True, -1, 4]:
            self.live["retryFrames"] = value
            with self.assertRaises(ValueError):
                live_capture.validate(self.spec)

    def test_motion_diagnostics_keep_content_coordinates_and_retry_budget(self):
        from PIL import Image
        import io
        rule = live_capture.request(self.spec, "source")
        window = live_capture.Window(rule, 0, [5, 5])
        for i in range(5):
            frame = Image.new("RGB", (5, 5))
            frame.putpixel((i, 3), (1, 0, 0))
            data = io.BytesIO()
            frame.save(data, format="PNG")
            self.assertFalse(window.add_image(i+1, i+1, dict(id="a"), data.getvalue(), None))
        issue = live_capture.Unsettled("source", window)
        self.assertEqual(issue.details["motionBounds"]["bounds"], [0,3,5,1])
        self.assertEqual(issue.details["retryFramesUsed"], 2)


class SourceBaseline(unittest.TestCase):
    def test_semantic_selector_needs_repeated_source_and_localizes_drift(self):
        import source_sampling
        import source_reference
        spec = dict(channels=["logic"], dynamicContent=[
            dict(id="count", kind="semantic-dynamic", channel="logic", path=["count"], reason="business state")])
        effects.validate(spec)
        with self.assertRaises(ValueError):
            source_sampling.require_replicas(spec, 1)
        source_sampling.require_replicas(spec, 2)
        def sample(count):
            row = dict(observations=dict(logic=dict(count=count)))
            return dict(signals=effects.project(spec, "source", row, None))
        first, second = sample(1), sample(2)
        self.assertIn("signals", source_reference.instability(first, second))
        detail = source_reference.drift_details(first, second, ["signals"])
        self.assertEqual(detail["facts"], ["count"])

    def test_verified_slice_effect_and_invalid_source(self):
        import test_planned_observations
        f = test_planned_observations.PlannedObservations()
        f.setUp()
        self.addCleanup(f.doCleanups)
        f.spec["localEffects"] = [dict(id="update", kind="value", channel="balance", before=[0], after=[1],
                                       expect="change")]
        for row in f.pair.values():
            row["observations"]["balance"] = [1,2]
        f.route(None)
        f.pair["target"]["observations"]["balance"] = [1,1]
        self.assertEqual(f.route("IMPLEMENTATION")["results"]["localEffects"]["status"], "FAIL")
        f.pair["source"]["observations"]["balance"] = [1,1]
        f.route("SOURCE")
