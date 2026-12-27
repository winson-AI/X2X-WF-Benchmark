"""Exercise the host script and bridge together with an in-memory browser adapter."""
import base64
from copy import deepcopy
import hashlib
import json
from pathlib import Path
import subprocess
import tempfile
import unittest

from test_browser import PNG, SCRIPTS
from test_path_windows import path, observed, states
import browser_bridge
import evidence
import fidelity_checks
import governance as gov


OPEN_PNG = "iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAIAAACQd1PeAAAADElEQVR4nGP4yMgEAALbAPWHK3fWAAAAAElFTkSuQmCC"
HOST = """
const [job, row, closed, open, mode] = process.argv.slice(2).map(JSON.parse);
const trace = row.actionEvidence;
let index = 0, shots = 0, reset = false;
const viewport = {set(){}, reset(){reset = true}};
const tab = {
  url:() => job.preview, move(){},
  screenshot(){
    shots++;
    if (mode === "empty-shot" && index === 1) return Buffer.alloc(0);
    const unstable = mode === "unstable" && shots === 4;
    return Buffer.from(index === 1 && !unstable ? open : closed, "base64");
  }
};
const adapter = {
  read(tab, context){
    const frame = trace.frames[index];
    if (mode === "missing-frame" && index === 1) delete frame.at;
    const state = {...frame, viewport:job.viewport, dom:"<main>" + index + "</main>"};
    if (mode === "pair") state.viewport = [1, 1];
    if (mode === "metadata") state.viewport = {width:1, height:1, density:3};
    if (index === 1) {
      if (mode === "stale-frame") state.runId = "other";
      if (mode === "stale-check") state.verificationId = "other";
      if (mode === "skipped-read") state.skipped = true;
      if (mode === "unstable-read") state.stable = false;
      if (mode === "missing-dom") state.dom = "";
      if (mode === "rewrite-window") context.collection.windows[1].channels.length = 0;
      if (mode === "renamed-frame") state.id = "other";
    }
    return state;
  },
  guard(){return true},
  act(){
    const receipt = trace.steps[index++];
    if (mode === "missing-dispatch") delete receipt.triggerAt;
    if (mode === "early" && index === 2) receipt.triggerAt = 9;
    if (mode === "late" && index === 1) receipt.triggerAt = 10;
    return receipt;
  },
  summarize(samples, context, frames){
    if (mode === "pair") row.viewport = [1, 1];
    if (context.collection.captureSpace) row.frameKeys = Object.keys(frames).sort();
    if (context.domKnowledge) row.domKnowledgeSha256 = context.domKnowledge.sha256;
    if (mode === "rewrite-frame") trace.frames[1].at++;
    if (mode === "rewrite-dispatch") trace.steps[0].triggerAt++;
    if (mode === "rewrite-reference") trace.steps[0].after = trace.steps[1].after;
    if (mode === "unstable-summary") row.stable = false;
    if (mode === "stale-summary") row.id = "other";
    if (mode === "contradictory-actions") row.actions = [];
    return {...row, consumedInput:{}, observations:{tree:samples[2].tree}};
  }
};
(async () => {
  let result;
  try { result = await captureCase(tab, viewport, job, adapter) }
  catch (e) { result = {error:e.message} }
  console.log(JSON.stringify({result, reset, shots, index}));
})().catch(error => {console.error(error); process.exitCode = 1});
"""


class BrowserCheckpoints(unittest.TestCase):
    def setUp(self):
        self.spec = path()
        ctx = evidence.context(self.spec, "source", "check", "a" * 64)
        request = evidence.request(self.spec, "source")
        self.row = observed(ctx, "current", request["actionChecks"], states())
        preview = "http://127.0.0.1:8000/"
        self.job = dict(job="j", id=self.spec["id"], entry="index.html", preview=preview, form=preview+"form",
                        viewport=dict(width=1, height=1), actions=self.spec["actions"], channels=["tree"],
                        evidenceContext=ctx, side="source", collection=request)
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.folder = Path(temp.name)

    def capture(self, mode="ok"):
        args = map(json.dumps, [self.job, self.row, PNG, OPEN_PNG, mode])
        script = (SCRIPTS / "computer_use.js").read_text() + HOST
        proc = subprocess.run(["node", "-", *args], input=script, text=True, capture_output=True, timeout=10)
        self.assertEqual(proc.returncode, 0, proc.stderr)
        report = json.loads(proc.stdout)
        self.assertTrue(report["reset"])
        if mode in ("unstable", "late", "missing-frame", "missing-dispatch", "stale-frame", "stale-check",
                    "skipped-read", "missing-dom", "rewrite-window", "empty-shot", "unstable-read"):
            self.assertEqual(report["index"], 1, "invalid first checkpoint allowed a second dispatch")
        if mode == "ok":
            self.assertEqual(report["shots"], 6)
            self.assertNotIn("error", report["result"])
        return report["result"]

    def test_timing_goal_requires_live_dispatch_and_frame_times_without_video_or_windows(self):
        self.job["collection"].pop("windows", None)
        self.job["collection"]["timedCheckpoints"] = [self.job["collection"]["actionChecks"][0]["id"]]
        for mode in ("missing-frame", "missing-dispatch"):
            with self.subTest(mode=mode):
                self.assertIn("error", self.capture(mode))

    def test_content_summary_can_bind_actual_stills_without_business_capture(self):
        self.job["collection"].update(capture=False, captureSpace="app-content")
        self.assertEqual(self.capture()["frameKeys"], ["after", "before", "step-1"])

    def test_pair_viewport_with_browser_host(self):
        self.assertEqual(self.capture("pair")["viewport"], self.job["viewport"])
        self.assertIn("error", self.capture("metadata"))
        self.job["viewport"] = [1, 1]
        self.assertEqual(self.capture()["viewport"], [1, 1])

    def test_browser_knowledge_is_bound_to_adapter_and_receipt(self):
        self.job["domKnowledge"] = dict(adapter="browser", documents=[], sha256="a"*64)
        payload = self.capture()
        row = browser_bridge.collect(payload, self.job, {}, self.folder)
        self.assertEqual(row["domKnowledgeSha256"], "a"*64)
        for digest in (None, "b"*64):
            with self.assertRaisesRegex(ValueError, "knowledge receipt"):
                browser_bridge.collect(dict(payload, domKnowledgeSha256=digest), self.job, {}, self.folder)

    def test_intermediate_png_and_dom_are_distinct_and_keep_action_bindings(self):
        payload = self.capture()
        row = browser_bridge.collect(payload, self.job, {}, self.folder)
        for i, (label, image) in enumerate((("before", PNG), ("step-1", OPEN_PNG), ("after", PNG))):
            self.assertEqual((self.folder / (label + ".png")).read_bytes(), base64.b64decode(image))
            self.assertEqual((self.folder / (label + ".html")).read_text(), f"<main>{i}</main>")
        values = row["observations"]
        self.assertEqual(values["screenshot"], "before.png")
        self.assertEqual(values["after"], "after.png")
        self.assertNotIn("step-1", values)
        checks = dict(evidence.measurements(self.spec, "source", row, self.job["evidenceContext"], "current",
                                           set(), before=None, tree=values["tree"], media=None))
        self.assertEqual([checks[k]["status"] for k in ("actions", "behavior")], ["PASS", "PASS"])

    def test_bridge_requires_complete_intermediate_evidence(self):
        payload = self.capture()
        for key, invalid in (("frames", None), ("frames", "bad"), ("dom", None), ("dom", " ")):
            with self.subTest(key=key, invalid=invalid), self.assertRaises((ValueError, KeyError)):
                copy = deepcopy(payload)
                if invalid is None:
                    del copy[key]["step-1"]
                else:
                    copy[key]["step-1"] = invalid
                browser_bridge.collect(copy, self.job, {}, self.folder)

    def test_unstable_intermediate_frame_rejected(self):
        self.assertIn("Unstable frame", self.capture("unstable")["error"])

    def test_step_checks_alone_require_all_browser_boundaries(self):
        self.spec.pop("behaviorEvidence")
        self.row.pop("behaviorEvidence")
        for step in self.spec["actionChecks"]:
            step.pop("trigger")
        self.job["collection"] = evidence.request(self.spec, "source")
        payload = self.capture()
        self.assertIn("error", self.capture("rewrite-frame"))
        self.assertIn("error", self.capture("late"))
        for key in ("dom", "frames"):
            with self.subTest(key=key), self.assertRaises((KeyError, ValueError)):
                copy = deepcopy(payload)
                copy[key].pop("step-1")
                browser_bridge.collect(copy, self.job, {}, self.folder)

    def test_sample_and_dispatch_conflicts_cannot_be_rewritten_by_summary(self):
        for mode in ("stale-frame", "stale-check", "skipped-read", "missing-dom", "rewrite-window",
                     "empty-shot", "unstable-read",
                     "renamed-frame", "rewrite-reference", "unstable-summary", "stale-summary",
                     "contradictory-actions"):
            with self.subTest(mode=mode):
                self.assertIn("error", self.capture(mode))

    def test_bridge_rejects_stale_session_or_incompatible_viewport(self):
        payload = self.capture()
        self.job["collection"]["runtimeSession"] = {"runId": "current"}
        for change in (dict(runtimeSession={"open": {}, "close": {}}), dict(viewport=dict(width=True, height=1)),
                       dict(observations=dict(payload["observations"], after="other.png"))):
            with self.subTest(change=change), self.assertRaises(ValueError):
                browser_bridge.collect(dict(payload, **change), self.job, {}, self.folder)

    def test_timed_checkpoints_survive_host_session_handoff(self):
        self.spec.update(channels=["tree"], runtimeSession=dict(
            entry=dict(source="panel", target="panel"), initialState="closed", capabilities=["preview"]))
        self.job["collection"] = evidence.request(self.spec, "source")
        session = self.job["collection"]["runtimeSession"]
        session["runId"] = "stale"
        self.assertIn("error", self.capture("stale-session"))
        session["runId"] = "current"
        context = self.job["evidenceContext"]
        binding = dict(context, runId="current", ok=True, evidence="test recording")
        values = dict(tree=states()[-1], screenshot="before.png", after="after.png")
        self.row.update(runId="current", captureSession=dict(binding, operation="capture", at=20,
            framesSha256=gov.digest(self.row["actionEvidence"]["frames"]), observationsSha256=gov.digest(values)))
        row = browser_bridge.collect(self.capture(), self.job, {}, self.folder)
        row["runtimeSession"] = dict(
            open=dict(binding, operation="open", at=0, environment="host", activeEntry="panel",
                      deployedSha256=context["buildSha256"], loadedSha256=context["inputSha256"],
                      observedState="closed", probes=dict.fromkeys(session["capabilities"], "test probe")),
            close=dict(binding, operation="close", at=21, restoredState="closed", released=True))
        row, ctx, run = evidence.prepare_observation(self.folder, self.spec, "source", row, set(),
                                                    folder=self.folder, ctx=context)
        results = dict(evidence.measurements(self.spec, "source", row, ctx, run, set(),
                                             before=None, tree=row["observations"]["tree"], media=None))
        self.assertEqual([v["status"] for v in results.values()], ["PASS", "PASS"])

    def test_missing_mutated_or_out_of_interval_times_rejected(self):
        for mode in ("missing-frame", "missing-dispatch", "rewrite-frame", "rewrite-dispatch", "early", "late"):
            with self.subTest(mode=mode):
                self.assertRegex(self.capture(mode)["error"], "time|summary|dispatch|interval")

    def recording(self):
        """Exercise visual sampling independent of business-window collection."""
        self.spec.pop("behaviorEvidence")
        self.row.pop("behaviorEvidence")
        for step in self.spec["actionChecks"]:
            step.pop("trigger")
        self.spec["visualChecks"] = dict(frames=[dict(id="expanded", step="open", offsetMs=4)])
        self.job.update(channels=["tree", "screenshot", "after", "video"],
                        collection=evidence.request(self.spec, "source"))
        data = b"recording transport fixture"
        step = self.row["actionEvidence"]["steps"][0]
        frame = dict(id="expanded", step="open", at=5, imageBase64=OPEN_PNG,
                     videoSha256=hashlib.sha256(data).hexdigest(), triggerId=step["triggerId"],
                     runId=step["runId"], verificationId=step["verificationId"])
        self.row.update(videoBase64=base64.b64encode(data).decode(), visualFrames=[frame])
        return self.capture(), data

    def test_recording_and_timed_frame_use_local_names_and_derived_digests(self):
        payload, data = self.recording()
        row = browser_bridge.collect(payload, self.job, {}, self.folder)
        self.assertEqual(row["observations"]["video"], "capture.video")
        self.assertEqual((self.folder / "capture.video").read_bytes(), data)
        frame, = row["visualFrames"]
        image = base64.b64decode(OPEN_PNG)
        self.assertEqual(frame["image"], dict(path="visual-0.png", sha256=hashlib.sha256(image).hexdigest()))
        self.assertEqual((self.folder / "visual-0.png").read_bytes(), image)
        self.assertNotIn("imageBase64", frame)
        self.assertNotIn("videoBase64", row)
        frame["at"] += 1
        with self.assertRaisesRegex(ValueError, "outside action interval"):
            fidelity_checks.observe(self.folder, self.spec, "source", row, None, self.job["viewport"], inline=True)

    def test_recording_requires_bound_raw_frames_and_intermediate_screenshots(self):
        payload, _ = self.recording()
        for edit in (lambda r: r.pop("videoBase64"), lambda r: r.update(videoBase64=""),
                     lambda r: r["frames"].pop("step-1"), lambda r: r["visualFrames"].clear(),
                     lambda r: r.update(visualFrames=[list(r["visualFrames"][0].items())]),
                     lambda r: r["visualFrames"][0].pop("videoSha256"),
                     lambda r: r["visualFrames"][0].update(videoSha256="a" * 64),
                     lambda r: r["visualFrames"][0].update(imageBase64="AA=="),
                     lambda r: r["visualFrames"][0].update(image={"path": "before.png"})):
            copy = deepcopy(payload)
            edit(copy)
            with self.assertRaises((KeyError, ValueError)):
                browser_bridge.collect(copy, self.job, {}, self.folder)
