"""Exercise source obligations through the evidence gate and both independent scorers."""
from contextlib import redirect_stdout
from copy import deepcopy
import hashlib
import io
import json
import os
from pathlib import Path
import random
import shutil
import subprocess
import sys
import tempfile
import unittest

from PIL import Image

SCRIPTS = Path(__file__).resolve().parents[1] / "scripts"
MIGRATION = Path(os.environ.get("MIGRATION_SCRIPTS", SCRIPTS.parents[2] /
                 "skills-x2x-migration/x2x-migration/x2x-migration-orchestrator/scripts"))
sys.path.insert(0, str(SCRIPTS))
import capture_evidence
import handoff_contract
import handoff_rules
import metric_contract as mc
import metric_plan
import metric_reconcile


class PlanTest(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        pixels = random.Random(0).randbytes(120 * 240 * 3)
        artifacts, hashes = {}, {}
        for end in ("source", "target"):
            folder = self.root / "ends" / end
            folder.mkdir(parents=True)
            source = end == "source"
            image = Image.frombytes("RGB", (120, 240), pixels)
            if not source:
                image.paste((0, 0, 0), (10, 30, 14, 34))
            image.save(folder / "page.png")
            node = dict(id="label" if source else "title", role="text", text=end, depth=1,
                        clickable=False, bounds=[0 if source else .25, 0, .5, .5])
            tree = dict(version=1, stateId="page", viewport=[120, 240], coordinateSpace="app-content",
                        nodes=[node], capabilities=dict(text=True, role=True))
            (folder / "page.dom.json").write_text(json.dumps(tree))
            timing = dict(steps=[dict(id="open", triggerAt=35, executed=True)], timeUnit="ms",
                          frames=[dict(at=1), dict(at=50 if source else 100)])
            receipt = dict(runId="test", side=end, state="page", actionEvidence=timing)
            (folder / "capture.json").write_text(json.dumps(receipt))
            artifacts[end] = dict(screenshot="page.png", dom="page.dom.json", captureReceipt="capture.json")
            hashes[end] = {k: hashlib.sha256((folder / v).read_bytes()).hexdigest()
                           for k, v in artifacts[end].items()}
        cs = dict(mode="app-content", rawViewport=[120, 260], contentBounds=[0, 20, 120, 240],
                  statusBarPx=20, preCropped=True)
        item = dict(state="page", fixtureId="page", unit="page", kind="page", artifacts=artifacts,
                    captureSpace=dict(source=cs, target=cs), digests=hashes,
                    actionTimeline=dict(seconds=3, steps=[dict(action="tap", stepId="open", atMs=1000)]))
        goals = [dict(state="page", metric=key, **options) for key, options in [
            ("changedPixelRatio", dict(region=[10, 30, 4, 4], threshold=0)),
            ("pixelAgreementRatio", dict(threshold=.95)), ("ssim", {}),
            ("maxPositionDelta", dict(component="label", targetComponent="title", threshold=4)),
            ("matchedIoUMean", dict(threshold=.9)), ("textDomF1", dict(threshold=.99)),
            ("checkpointDeltaMs", dict(stepId="open", threshold=49))]]
        self.doc = dict(protocol="x2x.handoff/v1", runId="test", states=[item], metricPlan=dict(goals=goals))

    def config(self):
        self.doc["metricPlanSha256"] = metric_plan.digest(metric_plan.compile_plan(self.doc))
        cfg = handoff_contract.to_eval_config(self.doc, self.root / "evaluated", self.root)
        self.config_file = self.root / "config.json"
        self.config_file.write_text(json.dumps(cfg))
        return cfg

    def measure(self):
        with redirect_stdout(io.StringIO()):
            return metric_reconcile.compute(str(self.config_file))

    def test_video_relative_windows_bind_even_without_sampled_stills(self):
        hashes = dict(video="a"*64)
        events = dict(steps=[dict(id="open", executed=True, triggerAt=20,
                                  command=dict(action=dict(type="click")))], frames=[dict(at=10), dict(at=90)])
        window = dict(stepId="open", action="click", index=0, startMs=20, endMs=60)
        receipt = dict(clockOrigin="video-start", actionEvidence=events, evidence=dict(videoTimeline=[window]))
        handoff_rules.check_presentations(receipt, hashes)
        for path, name, bad in [
            (("evidence", "videoTimeline", 0), "action", "scroll"),
            (("evidence", "videoTimeline", 0), "index", False),
            (("evidence", "videoTimeline", 0), "startMs", 19),
            (("actionEvidence", "steps", 0), "index", 0.0),
            (("actionEvidence", "steps", 0), "timeUnit", "seconds"),
            (("actionEvidence", "frames", 0), "at", 21),
            (("actionEvidence", "frames", 1), "clockOrigin", "execution-start"),
            (("actionEvidence", "frames", 1), "at", 59),
        ]:
            altered = deepcopy(receipt)
            child = altered
            for key in path:
                child = child[key]
            child[name] = bad
            with self.assertRaises(ValueError):
                handoff_rules.check_presentations(altered, hashes)
        independent = dict(receipt, clockOrigin="execution-start")
        independent["actionEvidence"]["steps"][0]["triggerAt"] = 200
        handoff_rules.check_presentations(independent, hashes)

    def test_wrong_final_identity_blocks_only_the_affected_steps(self):
        cfg = dict(comparabilityGate=dict(pageChecks={"order#after": {"anchors": ["Done", "Close"]}}))
        states = {"order": dict(actionTimeline=dict(steps=[dict(stepId="add"), dict(stepId="send")]))}
        gate = {"order": dict(verdict="COMPARABLE"), "order#after": dict(
            verdict="N/A", reasons=[dict(code="TARGET_WRONG_STATE")])}
        rule = dict(state="order", selector=dict(stepId="send"), scope="step", metric="stepEffect",
                    dimension="Path", evidence="video")
        def observe(name):
            return metric_reconcile._observe(dict(rule, selector=dict(stepId=name)), cfg, {}, gate,
                                             states, {"Path": {}})
        self.assertTrue(observe("send")["sourceValid"])
        self.assertEqual(observe("send")["reason"], "TARGET_WRONG_STATE")
        self.assertNotIn("WRONG_STATE", observe("add")["reason"])
        gate["order"] = gate["order#after"]
        gate["order#after"] = dict(verdict="N/A", reasons=[dict(code="SOURCE_MISSING")])
        self.assertFalse(observe("send")["sourceValid"])

    def test_variable_rate_selection_preserves_display_intervals(self):
        locate = handoff_rules.presentation_indices
        stamp = capture_evidence._milliseconds("2.007000")
        self.assertEqual(locate([0, stamp], 2080, [2006, 2007]), [0, 1])
        self.assertEqual(locate([0, 55, 70, 1200], 1500, [0, 54, 55, 1100, 1200]), [0, 0, 1, 2, 3])
        for stamps, sample in (([0, 80, 70], 70), ([0, 55, 55], 80), ([0], -1), ([12], 11),
                               ([0, 80], 1500), ([0, 1], True), ([0, float("nan")], 10)):
            with self.assertRaises(ValueError):
                locate(stamps, 1500, [sample])

    def test_after_measurements_do_not_fall_back_to_the_base_page(self):
        item = self.doc["states"][0]
        item["evidence"] = {e: dict(fixtureBound=True) for e in ("source", "target")}
        for end in ("source", "target"):
            folder = self.root / "ends" / end
            tree = json.loads((folder / "page.dom.json").read_text())
            tree["stateId"] = "page#after"
            tree["nodes"][0]["bounds"] = [0, 0, .5, .5]
            (folder / "final.dom.json").write_text(json.dumps(tree))
            shutil.copy(self.root / "ends/source/page.png", folder / "final.png")
            for channel, file in (("after", "final.png"), ("afterDom", "final.dom.json")):
                item["artifacts"][end][channel] = file
                item["digests"][end][channel] = hashlib.sha256((folder / file).read_bytes()).hexdigest()
        self.doc["metricPlan"]["goals"].extend(
            dict(g, frame="after") for g in list(self.doc["metricPlan"]["goals"])
            if g["metric"] in ("changedPixelRatio", "ssim", "maxPositionDelta", "matchedIoUMean"))
        self.config()
        result = self.measure()
        values = {(r["metric"], r["selector"].get("frame")): r.get("value") for r in result["rows"]}
        self.assertGreater(values["changedPixelRatio", "screenshot"], 0)
        self.assertEqual(values["changedPixelRatio", "after"], 0)
        self.assertGreater(values["maxPositionDelta", None], 0)
        self.assertEqual(values["maxPositionDelta", "after"], 0)
        self.assertEqual(values["matchedIoUMean", "after"], 1)
        self.assertEqual(values["ssim", "after"], 1)
        self.assertEqual(metric_plan.digest(metric_plan.review(self.doc, result)), metric_plan.digest(result))

    def test_same_evidence_preserves_disagreements_and_missing_steps(self):
        self.config()
        result = json.loads(json.dumps(self.measure(), allow_nan=False))
        metric_plan.review(self.doc, result)
        self.assertTrue(result["diagnosticOnly"])
        rows = {r["metric"]: r for r in result["rows"]}
        self.assertEqual(rows["pixelmatch.ratio"]["status"], "PASS")
        self.assertEqual(rows["pixelAgreementRatio"]["status"], "PASS")
        self.assertEqual(rows["changedPixelRatio"]["status"], "FAIL")
        self.assertEqual(rows["maxPositionDelta"]["value"], 30)
        self.assertEqual(rows["boundsMatchRatio"]["value"], 1)
        self.assertAlmostEqual(rows["matchedIoUMean"]["value"], 1/3)
        self.assertEqual(rows["textDomF1"]["status"], "FAIL")
        self.assertEqual(rows["checkpointDeltaMs"]["value"], 50)
        self.assertEqual(rows["stepEffect"]["status"], "N/A")
        self.assertEqual(result["coverage"]["Path"], dict(planned=2, sourceValid=1, comparable=1,
                         passed=0, failed=1, warning=0, diagnostic=0, missing=1))
        for field, value in (("status", "PASS"), ("value", 0), ("unit", "ms"), ("binding", {})):
            forged = deepcopy(result)
            forged["rows"][0][field] = value
            with self.assertRaises(ValueError):
                metric_plan.review(self.doc, forged)
        for rows in (result["rows"][:-1], [result["rows"][1]] + result["rows"][1:]):
            with self.assertRaises(ValueError):
                metric_plan.review(self.doc, dict(result, rows=rows))

    def test_plan_protected_through_both_stages(self):
        cfg = self.config()
        self.doc["metricPlan"]["goals"][0]["threshold"] = .9
        self.assertFalse(handoff_contract.validate_handoff(self.doc)["ok"])
        for key in ("thresholds", "metricPlan", "normalization"):
            self.config_file.write_text(json.dumps(dict(cfg, **{key: {}})))
            with self.assertRaisesRegex(ValueError, "metric plan"):
                self.measure()

    def test_missing_target_tree_keeps_source_obligation(self):
        item = self.doc["states"][0]
        for group in ("artifacts", "digests"):
            item[group]["target"].pop("dom")
        self.config()
        report = self.measure()
        self.assertEqual(report["coverage"]["DOM"]["missing"], 4)
        self.assertEqual(report["coverage"]["DOM"]["planned"], 4)

    def test_reject_weaker_or_unbound_goals(self):
        first = self.doc["metricPlan"]["goals"][0]
        for goal in (dict(first, operator=">="), dict(first, unit="channel"),
                     dict(first, threshold=True), dict(first, state="extra"),
                     dict(first, region=[0, 0, 1, False]), dict(first, frame="unknown"),
                     dict(state="page", metric="ssim", operator=">=", threshold=.95),
                     dict(state="page", metric="motionDeltaMs", stepId="extra"),
                     dict(state="page", metric="pixelmatch.ratio", threshold=.01),
                     dict(state="page", metric="boundsIoUMean", threshold=1)):
            with self.subTest(goal=goal), self.assertRaises(ValueError):
                metric_plan.compile_plan(dict(self.doc, metricPlan=dict(goals=[goal])))
        with self.assertRaises(ValueError):
            metric_plan.compile_plan(dict(self.doc, metricPlan=dict(goals=[first, first])))
        for args in (dict(ssim=.94), dict(pixelmatchFailRatio=.01), dict(lpips=.2), dict(pixelmatch=.2)):
            with self.assertRaises(ValueError):
                metric_plan.compile_plan(dict(self.doc, metricPlan=dict(thresholds=args)))

    def test_operator_precision_and_unit_contract(self):
        for op in ("<", ">", ">=", "<="):
            self.assertEqual(mc.passes(.95, op, .95), "=" in op)
            self.assertEqual(mc.gap(.95, op, .95), 0)
            self.assertEqual(mc.worst([.75, .8], op), .75 if op.startswith(">") else .8)
        for invalid in (True, None, "0.4", float("nan"), float("inf")):
            with self.assertRaises(ValueError):
                mc.passes(invalid, ">=", 0)
        self.assertFalse(mc.tighter(">=", .95, ">", .95))
        self.assertTrue(mc.tighter(">", .95, ">=", .95))
        self.assertFalse(mc.tighter(">=", .97, "<=", .98))

    def rewrite_input(self, end, channel, change):
        item = self.doc["states"][0]
        path = self.root / "ends" / end / item["artifacts"][end][channel]
        payload = json.loads(path.read_text())
        change(payload)
        path.write_text(json.dumps(payload))
        item["digests"][end][channel] = hashlib.sha256(path.read_bytes()).hexdigest()

    def test_no_target_match_preserves_source_validity(self):
        self.rewrite_input("target", "dom", lambda d: d["nodes"][0].update(bounds=[.5, 0, .5, .5], text=""))
        self.config()
        result = self.measure()
        self.assertEqual(result["coverage"]["DOM"]["sourceValid"], 4)
        rows = {r["metric"]: r for r in result["rows"]}
        self.assertEqual(rows["boundsMatchRatio"]["value"], 0)
        self.assertEqual(rows["matchedIoUMean"]["status"], "N/A")
        self.assertEqual(rows["textDomF1"]["action"], "supplement")

    def test_foreign_clock_or_unexecuted_step_cannot_be_a_checkpoint(self):
        for change in (dict(state="wrong"), dict(action="swipe"), dict(timeUnit="s"),
                       dict(runId="other"), dict(triggerAt=True), dict(executed=False),
                       dict(command=dict(action="swipe")), dict(index=False),
                       dict(before="wrong", after="wrong")):
            with self.subTest(change=change):
                step = dict(id="open", triggerAt=35, executed=True)
                step.update(change)
                self.rewrite_input("source", "captureReceipt", lambda d: d["actionEvidence"].update(steps=[step]))
                self.config()
                row = next(r for r in self.measure()["rows"] if r["metric"] == "checkpointDeltaMs")
                self.assertEqual(row["status"], "N/A")
                self.assertFalse(row["sourceValid"])

    def test_selected_box_recheck_even_if_result_checksum_recomputed(self):
        self.config()
        report = self.measure()
        for fields in ({"value": 1.0}, {"basis": {"unit": "ms"}}):
            altered = deepcopy(report)
            row = next(r for r in altered["rows"] if r["metric"] == "ssim")
            row.update(fields)
            del altered["resultSha256"]
            altered["resultSha256"] = metric_plan.digest(altered)
            with self.assertRaises(ValueError):
                metric_plan.review(self.doc, altered)

    @unittest.skipUnless(shutil.which("ffmpeg") and shutil.which("ffprobe"), "requires video tools")
    def test_video_effect_miss_and_checkpoint_have_different_clocks(self):
        item = self.doc["states"][0]
        for end in ("source", "target"):
            video = self.root / "ends" / end / "gesture.mp4"
            color = "color=white:s=120x240:d=3:r=12"
            filters = ["-vf", "negate=enable='gte(t,1.25)'"] if end == "source" else []
            subprocess.run(["ffmpeg", "-v", "error", "-f", "lavfi", "-i", color, *filters,
                            "-c:v", "libx264rgb", "-crf", "0", str(video)], check=True)
            item["artifacts"][end]["video"] = video.name
            item["digests"][end]["video"] = hashlib.sha256(video.read_bytes()).hexdigest()
            timeline = [dict(index=0, action="tap", stepId="open", startMs=1000, endMs=1100)]
            self.rewrite_input(end, "captureReceipt", lambda d: d.update(evidence=dict(videoTimeline=timeline)))
        self.doc["metricPlan"]["goals"].append(dict(state="page", metric="motionDeltaMs", stepId="open",
                                                   threshold=80))
        self.config()
        result = self.measure()
        rows = {r["metric"]: r for r in result["rows"]}
        self.assertEqual(rows["stepEffect"]["status"], "FAIL", rows["stepEffect"])
        self.assertEqual(rows["stepEffect"]["action"], "repair")
        self.assertEqual(rows["motionDeltaMs"]["value"], 1000/12)
        self.assertEqual(rows["checkpointDeltaMs"]["value"], 50)
        self.assertEqual(result["coverage"]["Path"]["failed"], 3)
        metric_plan.review(self.doc, result)
        for patch in (dict(stepId="other"), dict(sourceValid=False), dict(comparable=1)):
            samples = self.samples(result)
            samples[rows["stepEffect"]["id"]]["basis"]["coverage"].update(patch)
            with self.assertRaisesRegex(ValueError, "step coverage"):
                metric_plan.reconcile(metric_plan.compile_plan(self.doc), samples)

    def test_unobserved_action_does_not_match_an_explicit_failure(self):
        import eval_lib
        failed = dict(tabs=[dict(ok=False)])
        self.assertEqual(eval_lib.interaction_metrics(failed, failed)[0], 1)
        self.assertEqual(eval_lib.interaction_metrics(failed, {})[0], 0)
        self.assertIsNone(eval_lib.interaction_metrics({}, failed)[0])
        self.assertIsNone(eval_lib.interaction_metrics({}, {})[0])
        self.assertFalse(eval_lib.key_path_pass(dict(hits=4.5), dict(hits=4)))

    def test_candidate_metrics_do_not_reuse_neighboring_gate_or_ocr(self):
        import metrics_structural
        from types import SimpleNamespace
        self.doc["states"][0].update(stateBucket="remote-controlled", bucketReason="fixture not pinned")
        cfg = self.config()
        root = Path(cfg["run"]["outputRoot"])
        (root / "metrics").mkdir(exist_ok=True)
        (root / "metrics/metrics.json").write_text('{"old":true}')
        with redirect_stdout(io.StringIO()):
            result = metrics_structural.run(str(self.config_file), SimpleNamespace(states=None))
        self.assertFalse(result["ocrMetrics"])
        self.assertTrue(result["candidates"]["comparability"]["applied"])
        self.assertIsNone(result["candidates"]["perState"][0]["nodeMatch"])

    def test_same_run_different_receipt_cannot_reuse_original_plan(self):
        original = self.config()
        self.rewrite_input("target", "captureReceipt",
                           lambda r: r["actionEvidence"]["frames"][-1].update(at=50))
        cfg = self.config()
        checkpoint = next(r for r in self.measure()["rows"] if r["metric"] == "checkpointDeltaMs")
        self.assertEqual(checkpoint["value"], 0)
        cfg["metricPlan"] = original["metricPlan"]
        snapshot = cfg["comparabilityGate"]["handoffSnapshot"]
        snapshot["metricPlanSha256"] = metric_plan.digest(original["metricPlan"])
        self.config_file.write_text(json.dumps(cfg))
        with self.assertRaisesRegex(ValueError, "metric plan"):
            self.measure()
        import handoff_evidence
        snapshot["measurementSha256"] = handoff_evidence.measurement_digest(cfg)
        self.config_file.write_text(json.dumps(cfg))
        with self.assertRaisesRegex(ValueError, "metric evidence"):
            self.measure()

    def test_impossible_strict_limits_are_rejected(self):
        for key, op, limit in (("ssim", ">", 1), ("lpips", "<", 0), ("changedPixelRatio", "<", 0),
                               ("pixelAgreementRatio", ">", 1), ("maxDelta", "<", 0)):
            goal = dict(state="page", metric=key, operator=op, threshold=limit)
            with self.subTest(goal=goal), self.assertRaisesRegex(ValueError, "unreachable"):
                metric_plan.compile_plan(dict(self.doc, metricPlan=dict(goals=[goal])))
        for cfg in (dict(ssim=1), dict(lpips=0)):
            with self.assertRaisesRegex(ValueError, "unreachable"):
                mc.thresholds(dict(thresholds=cfg))
        for states in ([], self.doc["states"] * 2):
            with self.assertRaisesRegex(ValueError, "metric states"):
                metric_plan.compile_plan(dict(self.doc, states=states))

    def test_basis_must_describe_the_actual_quantity_even_after_rehash(self):
        self.config()
        report = self.measure()
        for name, patch in (("maxPositionDelta", dict(unit="px")),
                            ("maxPositionDelta", dict(rectFormat="ltrb")),
                            ("checkpointDeltaMs", dict(clock="moving-frames")),
                            ("textDomF1", dict(mode="char-bigram(ocr)")),
                            ("pixelmatch.ratio", dict(aaIgnored=False))):
            altered = deepcopy(report)
            row = next(r for r in altered["rows"] if r["metric"] == name)
            row["basis"].update(patch)
            del altered["resultSha256"]
            altered["resultSha256"] = metric_plan.digest(altered)
            with self.subTest(name=name, patch=patch), self.assertRaises(ValueError):
                metric_plan.review(self.doc, altered)

    def test_one_region_has_one_denominator_and_complementary_ratios(self):
        self.doc["metricPlan"]["goals"].append(dict(state="page", metric="changedPixelRatio", threshold=.1))
        self.config()
        report = self.measure()
        samples = self.samples(report)
        row = next(r for r in report["rows"] if r["metric"] == "pixelAgreementRatio")
        samples[row["id"]].update(value=1.)
        samples[row["id"]]["basis"]["numerator"] = 120 * 240
        with self.assertRaisesRegex(ValueError, "inconsistent measurement basis"):
            metric_plan.reconcile(metric_plan.compile_plan(self.doc), samples)

    @staticmethod
    def samples(report):
        return {r["id"]: {k: deepcopy(r[k]) for k in ("value", "basis", "reason", "sourceValid") if k in r}
                for r in report["rows"]}

    def test_ocr_capability_selects_and_reports_the_same_text_algorithm(self):
        self.rewrite_input("source", "dom", lambda tree: tree["capabilities"].update(text="ocr"))
        self.config()
        row = next(r for r in self.measure()["rows"] if r["metric"] == "textDomF1")
        self.assertEqual(row["basis"]["mode"], "char-bigram(ocr)")
        self.assertEqual(row["basis"]["textSource"], dict(a="ocr", b="tree"))

    @unittest.skipUnless((MIGRATION / "metric_review.py").is_file(), "requires migration package")
    def test_cross_package_native_replay_after_content_crop_rejects_recomputed_false_passes(self):
        item = self.doc["states"][0]
        for end in ("source", "target"):
            path = self.root / "ends" / end / "page.png"
            raw = Image.new("RGB", (120, 260), "white" if end == "source" else "black")
            with Image.open(path) as image:
                raw.paste(image, (0, 20))
            raw.save(path)
            item["captureSpace"][end]["preCropped"] = False
            item["digests"][end]["screenshot"] = hashlib.sha256(path.read_bytes()).hexdigest()
            def raw_dom(tree):
                tree.update(viewport=[120, 260], coordinateSpace="raw-screen")
                tree["nodes"][0]["bounds"][1::2] = [20/260, 120/260]
            self.rewrite_input(end, "dom", raw_dom)
        (self.root / "original.json").write_text(json.dumps(self.doc))
        subprocess.run([sys.executable, str(MIGRATION / "eval_handoff.py"), "--input", "original.json",
                        "--out", "handoff.json", "--base-dir", "."], cwd=self.root, check=True, capture_output=True)
        self.doc = json.loads((self.root / "handoff.json").read_text())
        self.config()
        report = self.measure()
        plan = metric_plan.compile_plan(self.doc)
        def review(result):
            (self.root / "result.json").write_text(json.dumps(result))
            return subprocess.run([sys.executable, str(MIGRATION / "metric_review.py"), "--handoff", "handoff.json",
                                   "--result", "result.json"], cwd=self.root, capture_output=True, text=True)
        checked = review(report)
        self.assertEqual(checked.returncode, 0, checked.stderr)
        for name in ("changedPixelRatio", "maxPositionDelta", "checkpointDeltaMs"):
            samples = self.samples(report)
            goal = next(r for r in report["rows"] if r["metric"] == name)
            self.assertEqual(goal["status"], "FAIL")
            sample = samples[goal["id"]]
            basis = sample["basis"]
            sample["value"] = 0.
            if name == "changedPixelRatio":
                basis.update(numerator=0)
            elif name == "maxPositionDelta":
                basis["bounds"][1] = basis["bounds"][0]
            else:
                basis["targetMs"] = basis["sourceMs"]
            forged = metric_plan.reconcile(plan, samples)
            with self.subTest(metric=name):
                self.assertIn("differs from original evidence", review(forged).stderr)
