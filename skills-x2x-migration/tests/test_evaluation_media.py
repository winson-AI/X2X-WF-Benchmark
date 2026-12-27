"""Optional cross-package regression with real PNG, MP4, DOM and paired action receipts."""
import os
from pathlib import Path
import random
import shutil
import subprocess
import sys
import unittest

import test_evaluation_projection as fixtures

import app_content
import evaluation
import governance as gov


EVAL_SCRIPTS = Path(os.environ.get("EVAL_SCRIPTS", Path(__file__).resolve().parents[2]
                                   / "skills-x2x-eval/x2x-eval/scripts"))
ADAPTER = EVAL_SCRIPTS / "evaluation_adapter.py"


@unittest.skipUnless(ADAPTER.is_file() and fixtures.Image and shutil.which("ffmpeg") and shutil.which("ffprobe"),
                     "optional evaluator or media dependencies absent")
class EvaluationMedia(unittest.TestCase):
    def setUp(self):
        adapter = [sys.executable, "-B", str(ADAPTER.resolve())]
        caps = gov.strict_json(subprocess.check_output([*adapter, "--describe"]))
        if not caps["ready"] or "video" not in caps["channels"]:
            self.skipTest("optional evaluator dependencies unavailable")
        f = self.fixture = fixtures.Projection()
        self.addCleanup(f.doCleanups)
        f.setUp()
        f._actions()
        f.spec["visualChecks"] = dict(statusBarPx=dict(source=4, target=8))
        for side in fixtures.SIDES:
            row = f.pair[side]
            row["viewport"] = [128, 192]
            space = app_content.geometry(f.spec, side, row["viewport"])
            for seed, name in enumerate(("screen.png", "after.png")):
                # The app content is identical. The two status bars differ in height and color.
                data = random.Random(seed).randbytes(128 * 192 * 3)
                image = fixtures.Image.new("RGB", tuple(space["rawViewport"]),
                                           color="red" if side == "source" else "green")
                image.paste(fixtures.Image.frombytes("RGB", (128, 192), data), (0, space["statusBarPx"]))
                image.save(f.base[side] / name)
            row["evidence"] = dict(videoTimeline=[
                dict(index=0, stepId="expand", action="click", startMs=100, endMs=1200)])
            subprocess.run(["ffmpeg", "-v", "error", "-y",
                            "-loop", "1", "-framerate", "10", "-t", "0.5", "-i", "screen.png",
                            "-loop", "1", "-framerate", "10", "-t", "1.5", "-i", "after.png",
                            "-filter_complex", "[0:v][1:v]concat=n=2:v=1:a=0",
                            "-c:v", "mpeg4", "-pix_fmt", "yuv420p", "capture.mp4"],
                           check=True, cwd=f.base[side], timeout=25)
            digests = {k: gov.sha(f.base[side] / row["observations"][k]) for k in ("screenshot", "after", "video")}
            row["captureSpace"] = dict(space, source="runtime-window", stable=True, captures=digests)
        goals = [dict(metric="checkpointDeltaMs", step="expand", threshold=10),
                 dict(metric="stepEffect", stepId="expand"),
                 dict(metric="changedPixelRatio", frame="after", threshold=0),
                 dict(metric="maxPositionDelta", component="open", targetComponent="details", threshold=1)]
        options = dict(mode="optimize", goals=[dict(g, caseId=f.spec["id"]) for g in goals], command=adapter)
        self.plan = evaluation.preflight(dict(evaluation=options), [f.spec], f.root)
        self.assertFalse(self.plan.get("error"), self.plan.get("error"))

    def capture(self, name):
        f = self.fixture
        folder = f.root / name
        record = evaluation.evaluate(self.plan, folder, f.spec, f.pair, f.base, bindings=f.bindings,
                                     context=dict(targetCode=gov.digest(name)))
        self.assertTrue(record["rows"], record["issues"])
        evaluation.verify(self.plan, folder, record)
        return record

    def test_after_and_step_local_evaluation_are_replayed_on_native_content(self):
        f = self.fixture
        options = dict(mode="optimize", requiredDimensions=["UI", "DOM", "Path"],
                       command=[sys.executable, "-B", str(ADAPTER.resolve())])
        goals = [dict(metric="pixelmatch.ratio", frame="after"), dict(metric="ssim", frame="after"),
                 dict(metric="maxSizeDelta", component="root", frame="after", threshold=0),
                 dict(metric="maxPositionDelta", component="root", step="expand", threshold=0),
                 dict(metric="boundsMatchRatio", frame="after", threshold=1),
                 dict(metric="stepEffect", stepId="expand")]
        options["goals"] = [dict(g, caseId=f.spec["id"]) for g in goals]
        self.plan = evaluation.preflight(dict(evaluation=options), [f.spec], f.root)
        self.assertFalse(self.plan.get("error"), self.plan)
        record = self.capture("after-only")
        values = {r["metric"]: r.get("value") for r in record["rows"] if r["required"]}
        self.assertEqual(record["status"], "PASS", record["issues"])
        self.assertEqual(values, {"pixelmatch.ratio": 0, "ssim": 1, "maxPositionDelta": 0,
                                  "maxSizeDelta": 0, "boundsMatchRatio": 1, "stepEffect": 1})
        self.assertTrue(all(r["sourceValid"] for r in record["rows"] if r["required"]))

    def test_displayed_frame_is_redecoded_in_content_space_and_cannot_be_substituted(self):
        f = self.fixture
        for end in fixtures.SIDES:
            row = f.pair[end]
            action = row["actionEvidence"]
            action.update(clockOrigin="video-start", timeUnit="ms")
            action["steps"][0]["triggerAt"] = 100
            action["frames"][1]["at"] = 1300
            folder = f.base[end]
            subprocess.run(["ffmpeg", "-v", "error", "-i", "capture.mp4", "-vf", "select=eq(n\\,7)",
                            "-frames:v", "1", "visible.png"], cwd=folder, check=True, timeout=20)
            video = gov.sha(folder / "capture.mp4")
            row["visualFrames"] = [dict(id="detail", step="expand", at=750, videoSha256=video,
                                        image=dict(path="visible.png", sha256=gov.sha(folder / "visible.png")))]
        self.assertEqual(self.capture("verified")["status"], "PASS")
        row = f.pair["target"]
        row["visualFrames"][0]["image"] = dict(path="screen.png", sha256=gov.sha(f.base["target"] / "screen.png"))
        changed = evaluation.evaluate(self.plan, f.root / "changed", f.spec, f.pair, f.base, bindings=f.bindings)
        self.assertEqual(changed["status"], "BLOCKED")
        self.assertFalse(changed["rows"])
        row["actionEvidence"]["steps"][0]["triggerAt"] = 101
        bad = evaluation.evaluate(self.plan, f.root / "timing", f.spec, f.pair, f.base, bindings=f.bindings)
        self.assertEqual(bad["status"], "BLOCKED")
        self.assertIn("video trigger", bad["issues"][0]["reason"])

    def test_measured_action_routes_only_timing_failure_then_rechecks_a_new_build(self):
        record = self.capture("original")
        values = {r["metric"]: r.get("value") for r in record["rows"]}
        self.assertEqual([r["value"] for r in record["rows"] if r["metric"] == "changedPixelRatio"], [0, 0])
        self.assertEqual(values["pixelmatch.ratio"], 0)
        self.assertEqual(values["maxPositionDelta"], 0)
        self.assertEqual(values["stepEffect"], 1)
        self.assertEqual(values["checkpointDeltaMs"], 21)
        first = evaluation.summarize([record])
        self.assertEqual((first["status"], first["route"]), ("FAIL", "IMPLEMENTATION"))
        self.assertEqual([r["metric"] for r in first["issues"] if r["required"]], ["checkpointDeltaMs"])

        f = self.fixture
        binding = f.bindings["target"]
        binding.update(runId="repeat", verificationId="next", buildSha256=gov.digest("rebuilt"))
        f.pair["target"].update(binding)
        trace = f.pair["target"]["actionEvidence"]
        trace.update(binding)
        trace["frames"][1]["at"] = 90
        second = evaluation.summarize([self.capture("repaired")], first)
        self.assertEqual(second["status"], "PASS", second["issues"])
        timing, = [t for t in second["trend"] if t["metric"] == "checkpointDeltaMs"]
        self.assertEqual((timing["previous"], timing["value"], timing["change"]), (21, 10, "RESOLVED"))
