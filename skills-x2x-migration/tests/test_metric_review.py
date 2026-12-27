"""Reader tests use only the installed migration package and real input files."""
from copy import deepcopy
import json
from pathlib import Path
import sys
import tempfile
import unittest

from PIL import Image

SCRIPTS = Path(__file__).resolve().parents[1] / "x2x-migration" / "x2x-migration-orchestrator" / "scripts"
sys.path.insert(0, str(SCRIPTS))
import eval_handoff
import metric_contract
import metric_plan
import metric_review


class MetricReviewTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        files = {}
        for end in ("source", "target"):
            folder = self.root / "ends" / end
            folder.mkdir(parents=True)
            Image.new("RGB", (40, 20), "white").save(folder / "tile.png")
            files[end] = dict(screenshot="tile.png")
        state = dict(state="tile", unit="page", artifacts=files)
        self.doc = eval_handoff.build_handoff("observe", [state], metric_plan={}, base_dir=self.root)
        plan = metric_plan.compile_plan(self.doc)
        self.rule, = plan["rules"]
        counts = dict(numerator=0, denominator=800, ssim=1, aaIgnored=0,
                      crop=dict(selection="min-ssim", comparisonViewport=[40, 20], compare=dict(w=40, h=20), unit="px",
                                coordinateSpace="comparison", rectFormat="xywh", perBox=[dict(ssim=1,
                                pixelmatch=dict(diffPixels=0, checkedPixels=800, ratio=0, aaIgnored=0, threshold=.1))]))
        self.report = metric_plan.reconcile(plan, {self.rule["id"]: dict(value=0, basis=counts)})

    def test_offline_result_requires_bound_artifacts_and_same_run(self):
        report = json.loads(json.dumps(self.report))
        checked = metric_review.check(self.doc, report, self.root)
        self.assertTrue(checked["diagnosticOnly"])
        self.assertEqual(checked["coverage"]["UI"]["passed"], 1)
        for key, value in (("runId", "other"), ("diagnosticOnly", False), ("coverage", {})):
            with self.assertRaises(ValueError):
                metric_review.check(self.doc, dict(report, **{key: value}), self.root)
        bad = deepcopy(report)
        bad["rows"][0]["basis"]["numerator"] = 1
        with self.assertRaises(ValueError):
            metric_review.check(self.doc, bad, self.root)
        Image.new("RGB", (40, 20), "black").save(self.root / "ends/target/tile.png")
        with self.assertRaisesRegex(ValueError, "stale"):
            metric_review.check(self.doc, report, self.root)

    def test_no_implicit_plan_or_unbound_goals(self):
        self.assertNotIn("metricPlan", eval_handoff.build_handoff("run", [dict(state="page")]))
        with self.assertRaisesRegex(ValueError, "bound artifacts"):
            eval_handoff.build_handoff("run", [dict(state="page")], metric_plan={})
        with self.assertRaises(ValueError):
            metric_plan.compile_plan(dict(self.doc, metricPlan=dict(goals=[
                dict(state="tile", metric="ssim", unit="ratio", threshold=.96)])))

    def test_portable_definitions_stay_equal_in_repository(self):
        sibling = SCRIPTS.parents[3] / "skills-x2x-eval/x2x-eval/scripts"
        # Detached installations exercise the same decision fixtures without requiring a sibling.
        if sibling.is_dir():
            for name in ("metric_contract.py", "metric_plan.py", "metric_observations.py"):
                self.assertEqual((SCRIPTS / name).read_bytes(), (sibling / name).read_bytes())
        self.assertEqual(metric_contract.pixel_verdict(.005, .95), ("WARN", "P4"))
        self.assertEqual(metric_contract.pixel_verdict(.008, 1), ("FAIL", "P2"))
        self.assertFalse(metric_contract.passes(.95, metric_contract.operator_for("ssim"), .95))

    def test_replay_native_pixels_independently_of_supplied_counts(self):
        policy = dict(goals=[dict(state="tile", metric="changedPixelRatio", threshold=0)])
        handoff = eval_handoff.build_handoff("observe", self.doc["states"], metric_plan=policy, base_dir=self.root)
        plan = metric_plan.compile_plan(handoff)
        frame, joint = plan["rules"]
        basis = dict(viewport=[40, 20], rect=[0, 0, 40, 20], rectFormat="xywh", unit="px",
                     numerator=0, denominator=800)
        samples = {frame["id"]: dict(value=0., basis=basis),
                   joint["id"]: dict(value=0, basis=self.report["rows"][0]["basis"])}
        correct = metric_plan.reconcile(plan, samples)
        self.assertEqual(metric_review.check(handoff, correct, self.root)["coverage"]["UI"]["passed"], 2)
        basis["numerator"] = 1
        samples[frame["id"]]["value"] = 1/800
        with self.assertRaisesRegex(ValueError, "differs from original evidence"):
            metric_review.check(handoff, metric_plan.reconcile(plan, samples), self.root)
        with self.assertRaisesRegex(ValueError, "original artifacts"):
            metric_review.check(handoff, correct, None)
        self.assertEqual(correct["rows"][0]["basis"]["numerator"], 0)
