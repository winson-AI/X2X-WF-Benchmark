import json
from copy import deepcopy
import sys
import tempfile
import unittest
from pathlib import Path

SCRIPTS = Path(__file__).resolve().parents[1] / "x2x-migration" / "x2x-migration-orchestrator" / "scripts"
if str(SCRIPTS) not in sys.path:
    sys.path.insert(0, str(SCRIPTS))

try:
    from PIL import Image
except ImportError:
    Image = None

import app_content
import governance as gov
import eval_handoff


class EvalHandoffTests(unittest.TestCase):
    def test_app_content_geometry_is_exported_as_raw_xywh(self):
        spec = {"visualChecks": {"statusBarPx": {"source": 96, "target": 84}}}
        vp = {"width": 1080, "height": 2240}
        src_geom = app_content.geometry(spec, "source", vp)
        tgt_geom = app_content.geometry(spec, "target", vp)

        src_cs = eval_handoff.to_eval_capture_space(src_geom)
        tgt_cs = eval_handoff.to_eval_capture_space(tgt_geom)

        for cs, original, top in ((src_cs, src_geom, 96), (tgt_cs, tgt_geom, 84)):
            self.assertEqual(cs, original)
            self.assertEqual(cs, {
                "mode": "app-content", "preCropped": False, "statusBarPx": top,
                "coordinateSpace": "raw-screen", "rectFormat": "xywh", "unit": "px",
                "rawViewport": [1080, 2240+top], "contentBounds": [0, top, 1080, 2240],
                "contentViewport": [1080, 2240], "artifactViewport": [1080, 2240+top],
            })
            self.assertEqual(eval_handoff.to_eval_capture_space({
                "rawViewport": dict(width=1080, height=2240+top),
                "contentBounds": [0, top, 1080, 2240+top]}), cs)

    def test_existing_xywh_not_converted_twice_and_bad_units_rejected(self):
        raw = dict(rawViewport=[110, 200], contentBounds=[3, 12, 100, 178])
        output = eval_handoff.to_eval_capture_space(raw)
        self.assertEqual(output["contentBounds"], raw["contentBounds"])
        self.assertEqual(output["statusBarPx"], 0)
        self.assertEqual(eval_handoff.to_eval_capture_space(output), output)
        for mismatch in (dict(rawViewport=[100, 200]), dict(unit="dp"), dict(preCropped=1),
                         dict(rawViewport=[True, 200]), dict(contentBounds=[3, 12, 107.1, 175]),
                         dict(statusBarPx=13), dict(contentBounds=[3, 12, 100, 200])):
            with self.subTest(mismatch=mismatch), self.assertRaises(ValueError):
                eval_handoff.to_eval_capture_space(dict(output, **mismatch))
        for block in (dict(source=raw), dict(target=raw), {}):
            with self.assertRaises(ValueError):
                eval_handoff.build_handoff("x", [dict(state="one", captureSpace=block)])
        with self.assertRaisesRegex(ValueError, "conflicting"):
            eval_handoff.build_handoff("x", [dict(state="one", captureSpace=raw,
                evidence=dict(source=dict(captureSpace=dict(raw, preCropped=True))))])

    def test_projection_uses_only_explicit_real_clocks_and_matching_receivers(self):
        action = dict(type="tap", target="search", stepId="select", atMs=520, args=[12, 14])
        spec = dict(actions=[action], actionChecks=[dict(id="select", source=dict(id="search"),
                                                       target=dict(id="query"))])
        event = dict(kind="action", step="select", atMs=520, receiver=dict(id="search"))
        receipt = dict(side="source", events=[event], videoStartMs=20)
        projected = eval_handoff.to_eval_timeline(spec, receipt)
        self.assertEqual(projected["steps"][0]["atMs"], 500)
        planned = eval_handoff.to_eval_timeline(spec, dict(videoStartMs=20))
        self.assertEqual((planned["clockOrigin"], planned["steps"][0]["atMs"]), ("relative", 520))
        for change in (dict(receiver="query"), dict(receiver="unrelated"), dict(timeUnit="s"),
                       dict(index=False), dict(stepId="other"), dict(startMs=510, endMs=570),
                       dict(treeSha256="bad")):
            with self.subTest(change=change), self.assertRaises(ValueError):
                eval_handoff.to_eval_timeline(spec, dict(receipt, events=[dict(event, **change)]))
        with self.assertRaisesRegex(ValueError, "conflicting action identity"):
            eval_handoff.to_eval_timeline(dict(spec, actions=[dict(action, stepId="other")]), receipt)

    def test_window_offsets_are_measured_and_not_inferred_from_canonical_xywh(self):
        for raw in ([110,200], dict(width=110, height=200)):
            window = dict(rawViewport=raw, contentBounds=[0, 11, 110, 189],
                          mode="app-content", preCropped=False)
            space = eval_handoff.to_eval_capture_space(window)
            self.assertEqual(space["statusBarPx"], 0)
            self.assertEqual(space["contentViewport"], [110, 189])
            for change in (dict(rotation=True), dict(rotation=90), dict(captures=[])):
                with self.assertRaises(ValueError):
                    eval_handoff.to_eval_capture_space(dict(window, **change))

    @unittest.skipUnless(Image, "Pillow required for artifact verification")
    def test_independent_files_and_native_capture_receipt_bindings(self):
        with tempfile.TemporaryDirectory() as tmp:
            row = dict(state="panel", artifacts={})
            for side in ("source", "target"):
                folder = Path(tmp, "ends", side)
                folder.mkdir(parents=True)
                Image.new("RGB", (120, 200), "blue").save(folder/"screen.png")
                row["artifacts"][side] = dict(screenshot="screen.png")
            eval_handoff.build_handoff("round", [row], base_dir=tmp)
            with self.assertRaisesRegex(ValueError, "reused across"):
                ends = {side: dict(root="ends/source") for side in row["artifacts"]}
                eval_handoff.build_handoff("round", [row], ends=ends, base_dir=tmp)
            row["artifacts"]["target"].update(captureReceipt="evidence.json")
            for invalid in (dict(side="source"), dict(captures=dict(screenshot="0"*64)),
                            dict(channels=["video"]), dict(screenshot=dict(status="FAILED"))):
                (folder/"evidence.json").write_text(json.dumps(invalid))
                with self.subTest(invalid=invalid), self.assertRaises(ValueError):
                    eval_handoff.build_handoff("round", [row], base_dir=tmp)

    def test_real_native_actions_keep_step_receiver_proofs_and_clock(self):
        spec = dict(actions=[dict(type="click", target="country"), dict(type="input", target="name")],
                    actionChecks=[dict(id="choose", source=dict(id="country"), target=dict(id="host")),
                                  dict(id="fill", source=dict(id="name"), target=dict(id="entry"))])
        events = [dict(kind="action", step=check["id"], atMs=41000+i*1000,
                       actionSha256=gov.digest(action), treeSha256="a"*64)
                  for i, (check, action) in enumerate(zip(spec["actionChecks"], spec["actions"]))]
        receipt = dict(events=events, videoStartMs=40000)
        before = deepcopy(receipt)
        timeline = eval_handoff.to_eval_timeline(spec, receipt)
        self.assertEqual(receipt, before)
        self.assertEqual(timeline["clockOrigin"], "video-start")
        first, last = timeline["steps"]
        self.assertEqual((first["action"], first["stepId"], first["target"]), ("click", "choose", "country"))
        self.assertEqual(first["receiverByEnd"]["target"], dict(id="host"))
        self.assertEqual(first["treeSha256"], "a"*64)
        self.assertEqual((last["atMs"], last["action"]), (2000, "input"))
        self.assertNotIn("args", last)
        for bad in (events[::-1], events[:1], [events[0], dict(events[1], step="choose")],
                    [events[0], dict(events[1], actionSha256="x")], [events[0], dict(events[1], atMs=True)]):
            with self.assertRaises(ValueError):
                eval_handoff.to_eval_timeline(spec, dict(receipt, events=bad))
        unmeasured = eval_handoff.to_eval_timeline(spec)
        self.assertEqual(unmeasured["mode"], "relative")
        self.assertNotIn("atMs", unmeasured["steps"][0])
        for tl in (dict(timeline, seconds=2), dict(timeline, timeUnit="s"), dict(timeline, seconds=True)):
            with self.assertRaises(ValueError):
                eval_handoff.build_handoff("x", [dict(state="one", actionTimeline=tl)])

    @unittest.skipUnless(Image, "Pillow required for artifact verification")
    def test_declared_crop_requires_actual_matching_files(self):
        with tempfile.TemporaryDirectory() as tmp:
            cs = dict(mode="app-content", rawViewport=[16, 26], contentBounds=[0, 2, 16, 24],
                      preCropped=True)
            item = dict(state="one", captureSpace=cs,
                        artifacts={side: dict(screenshot="one.png") for side in ("source", "target")})
            def export():
                return eval_handoff.build_handoff("x", [item], base_dir=tmp)["states"][0]
            for side in ("source", "target"):
                folder = Path(tmp, "ends", side)
                folder.mkdir(parents=True)
                Image.new("RGB", (16, 26)).save(folder / "one.png")
            with self.assertRaisesRegex(ValueError, "artifactViewport"):
                export()
            cs.update(preCropped=False)
            item["digests"] = export()["digests"]
            Image.new("RGB", (16, 26), "white").save(folder / "one.png")
            with self.assertRaisesRegex(ValueError, "stale artifact"):
                export()
            (folder / "one.png").unlink()
            with self.assertRaisesRegex(ValueError, "missing artifact"):
                export()

    def test_to_eval_timeline_extracts_fixed_offset_steps(self):
        spec = {
            "actions": [
                {"action": "tap", "args": [540, 820]},
                {"action": "swipe", "args": [900, 900, 150, 900, 300]},
            ]
        }
        receipt = {
            "events": [
                {"kind": "launch", "atMs": 0},
                {"step": 0, "kind": "tap", "atMs": 1500, "startMs": 1505, "endMs": 1610},
                {"step": 1, "kind": "swipe", "atMs": 3500, "startMs": 3510, "endMs": 3820},
            ]
        }
        tl = eval_handoff.to_eval_timeline(spec, receipt, video_backend="screenrecord", vfr_observed_fps=4.5)
        self.assertEqual(tl["mode"], "fixed-offset")
        self.assertEqual(tl["seconds"], 6)
        self.assertEqual(tl["durationBasis"], "estimated")
        timed = eval_handoff.to_eval_timeline(spec, receipt, seconds=5)
        self.assertEqual(timed["durationBasis"], "declared")
        self.assertEqual(tl["vfrObservedFps"], 4.5)
        self.assertEqual(len(tl["steps"]), 2)
        self.assertEqual(tl["steps"][0]["atMs"], 1500)
        self.assertEqual(tl["steps"][1]["endMs"], 3820)

    @unittest.skipUnless(Image, "Pillow required for artifact verification")
    def test_build_and_export_handoff_enforces_parity_and_bucket_reason(self):
        with tempfile.TemporaryDirectory(prefix="x2x-handoff-") as tmp:
            sdir = Path(tmp) / "ends" / "source"
            tdir = Path(tmp) / "ends" / "target"
            sdir.mkdir(parents=True)
            tdir.mkdir(parents=True)
            Image.new("RGB", (1080, 2336), "white").save(sdir / "home.png")
            Image.new("RGB", (1080, 2336), "black").save(tdir / "home.png")

            geom = {"rawViewport": {"width": 1080, "height": 2336}, "contentBounds": [0, 96, 1080, 2336]}
            states = [
                {
                    "state": "home",
                    "unit": "page",
                    "kind": "page",
                    "stateBucket": "deterministic",
                    "captureSpace": {"source": geom, "target": geom},
                    "artifacts": {
                        "source": {"screenshot": "home.png"},
                        "target": {"screenshot": "home.png"},
                    },
                    "evidence": {"source": {"fixtureBound": True}, "target": {"fixtureBound": True}},
                },
                {
                    "state": "promo",
                    "unit": "component",
                    "kind": "static",
                    "stateBucket": "remote-controlled",
                    "bucketReason": "server-controlled campaign banner",
                },
            ]
            out_file = Path(tmp) / "handoff.json"
            doc = eval_handoff.export_handoff(out_file, "mig-01", states, base_dir=tmp)
            self.assertEqual(doc["protocol"], "x2x.handoff/v1")
            self.assertEqual(len(doc["states"]), 2)
            self.assertIn("digests", doc["states"][0])
            self.assertEqual(doc["states"][0]["captureSpace"]["source"]["contentBounds"], [0, 96, 1080, 2240])
            self.assertTrue(out_file.is_file())

            with self.assertRaises(ValueError):
                eval_handoff.build_handoff("bad-bucket", [{"state": "x", "stateBucket": "remote-controlled"}])

            with self.assertRaises(ValueError):
                eval_handoff.build_handoff("bad-cs", [{
                    "state": "x",
                    "captureSpace": {
                        "source": {"mode": "full-screen", "preCropped": False, "rawViewport": [100, 200], "contentBounds": [0, 0, 100, 200], "statusBarPx": 0},
                        "target": {"mode": "app-content", "preCropped": True, "rawViewport": [100, 200], "contentBounds": [0, 20, 100, 180], "statusBarPx": 20},
                    },
                }])


if __name__ == "__main__":
    unittest.main()
