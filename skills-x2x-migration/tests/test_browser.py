"""传输与路由测试，模拟数据仅验证协议，无法证明浏览器实测通过。"""
import base64
from contextlib import redirect_stderr
from http.client import HTTPConnection
import io
import json
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch
from urllib.parse import urlencode, urlsplit

SCRIPTS = Path(__file__).resolve().parents[1] / "x2x-migration/x2x-migration-orchestrator/scripts"
sys.path.insert(0, str(SCRIPTS))
import browser_bridge
import evidence
import governance as gov
import x2x

PNG = "iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAQAAAC1HAwCAAAAC0lEQVR42mNk+A8AAQUBAScY42YAAAAASUVORK5CYII="
DRIVER = """
import base64,json,sys
from pathlib import Path
r = json.load(sys.stdin)
if r['role'].endswith('.run'):
    print(json.dumps(dict(ok=True,evidence='test launch')))
else:
    c = r['case']
    assert 'expected' not in c
    Path('screen.png').write_bytes(base64.b64decode('%s'))
    Path('after.png').write_bytes(Path('screen.png').read_bytes())
    print(json.dumps(dict(ok=True,evidence={'provider':'computer-use'},id=c['id'],
        viewport=r['policy']['viewport'],stable=True,actions=c['actions'],consumedInput=c['input'],
        observations=dict(logic=3,tree=['button'],interaction=[1,2,3],components=['count'],
                          screenshot='screen.png',after='after.png',resources={'icon':'fixture'}))))
""" % PNG
UNAVAILABLE = ["{python}", "-c", """import sys,json
print(json.dumps(dict(ok=False,code="BROWSER_UNAVAILABLE",phase="launch",reason="no engine")))
sys.exit(75)"""]


class BrowserTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.base = Path(tmp.name).resolve()
        fixture = self.base / "fixture"
        from projects import prepare
        prepare("counter", fixture)
        self.config = fixture / "profile.json"
        self.cfg = json.loads(self.config.read_text())
        self.out = self.base / "run"
        self.cfg["policy"]["viewport"] = {"width":1,"height":1}
        self.policy = self.cfg["policy"]["browserVerification"]
        self.policy["timeoutSeconds"] = 5
        self.hooks = self.cfg["plugins"]
        self.driver = fixture / "fixture.py"
        self.driver.write_text(DRIVER)
        for role in ("source.run", "source.observe", "target.run", "target.observe", "browser.fallback"):
            self.hooks[role] = ["{python}", "{base}/fixture.py"]

    def execute(self):
        x2x.save(self.config, self.cfg)
        return x2x.execute(self.config, self.out)

    def test_unmapped_controls_create_one_review_across_both_sides(self):
        import assessment
        self.policy["mode"] = "computer-use"
        self.driver.write_text(DRIVER.replace("tree=['button']", "tree=dict(id='reset',clickable=True)"))
        result = self.execute()
        self.assertEqual(result["status"], "PASS")
        report = assessment.run(self.out)
        candidate, = report["scope"]["reviewCandidates"]
        self.assertEqual(candidate["reason"], "unmapped")
        self.assertEqual({obs["side"] for obs in candidate["observations"]}, {"source", "target"})
        self.assertEqual(report["projectDelivery"]["status"], "REVIEW")
        self.assertIn("runtime-coverage", report["projectDelivery"]["reasons"])
        self.assertTrue({"REVIEW_TEST", "REANALYZE"} <= set(report["nextActions"]))
        (self.out / result["runtimeCoverage"]).write_text("{}")
        self.assertEqual(assessment.run(self.out)["scope"]["reviewCandidates"], [candidate])

    def test_same_capture_cannot_prove_both_ends_of_a_transition(self):
        self.policy["mode"] = "computer-use"
        for i, driver in enumerate((DRIVER.replace("after='after.png'", "after='screen.png'"),
                                    DRIVER.replace("Path('after.png').write_bytes(Path('screen.png').read_bytes())",
                                                   "import os; os.link('screen.png','after.png')"))):
            self.out = self.base / ("alias-" + str(i))
            self.driver.write_text(driver)
            result = self.execute()
            self.assertEqual((result["status"], result["side"]), ("BLOCKED", "source"))
            self.assertFalse((self.out / "attempt-01").exists())

    def test_comparison_requires_current_request_and_both_file_digests(self):
        self.policy["mode"] = "computer-use"
        for mode in ("old", "changed", "conflict", "ok"):
            self.out = self.base / mode
            self.hooks["compare"] = ["{python}", "-c", """
import sys,json
req=json.load(sys.stdin)
token=req["verificationId"]
captures=req["captures"]
mode=sys.argv[1]
if mode=="old": token="older"
if mode=="changed": captures["count"]["target"]["after"]="0"*64
decisions=[dict(id="count",channel=k,status="PASS",evidence={"samples":1}) for k in ("screenshot","after")]
if mode=="conflict": decisions[1]["evidence"]["targetSha256"]="1"*64
print(json.dumps(dict(ok=True,comparable=True,verificationId=token,captures=captures,
                      evidence="checked frames",decisions=decisions)))
""", mode]
            r = self.execute()
            self.assertEqual(r["status"], "PASS" if mode == "ok" else "BLOCKED", r)

    def test_host_success_flag_is_not_execution_evidence(self):
        self.policy["mode"] = "computer-use"
        self.driver.write_text(DRIVER.replace("{'provider':'computer-use'}", "{'ok':True}"))
        result = self.execute()
        self.assertEqual(result["status"], "BLOCKED", result)
        self.assertIn("browser host lacks execution evidence", result["reason"])

    def test_cli_success_no_handoff(self):
        result = self.execute()
        self.assertEqual((result["status"],result["browserProvider"]), ("PASS","cli"))
        self.assertFalse((self.out / "fallback.json").exists())

    def test_late_failure_recollects_source(self):
        self.hooks["target.observe"] = UNAVAILABLE
        result = self.execute()
        self.assertEqual(result["status"], "PASS", result)
        self.assertIn("target.observe",result["fallback"]["reason"])
        for root in (self.out, self.out/result["evidenceRoot"]):
            self.assertTrue((root/"baseline/source/cases/count/response.json").exists())
        self.assertTrue((self.out/"computer-use/attempt-01/audit/response.json").exists())

    def test_missing_browser_command(self):
        self.hooks["source.run"] = [str(self.base/"no-executable")]
        result = self.execute()
        self.assertEqual((result["browserProvider"],result["status"]), ("computer-use","PASS"))

    def test_shared_screen_drift_blocks_replay_before_generation(self):
        import assessment
        from test_planned_observations import pixel
        self.policy["mode"] = "cli"
        alternate = self.base / "theme.png"
        self.driver.write_text(DRIVER.replace(
            "    Path('after.png')", f"    theme = Path({str(alternate)!r})\n"
            "    if theme.is_file(): Path('screen.png').write_bytes(theme.read_bytes())\n    Path('after.png')"))
        self.assertEqual(self.execute()["status"], "PASS")
        report = self.base / "review.json"
        x2x.save(report, assessment.run(self.out))
        alternate.write_bytes(pixel(253))
        child = self.base / "retry"
        result = x2x.execute(self.config, child, from_assessment=report)
        self.assertEqual(result["status"], "BLOCKED", result)
        self.assertEqual(result["sourceConflicts"], ["count"])
        self.assertFalse((child / "attempt-01").exists())

    def test_cli_only(self):
        self.policy["mode"] = "cli"
        self.hooks["source.run"] = UNAVAILABLE
        self.assertEqual(self.execute()["status"], "BLOCKED")
        self.assertFalse((self.out/"fallback.json").exists())

    def test_page_error_cannot_switch(self):
        self.hooks["source.observe"] = ["{python}", "-c", "raise RuntimeError('missing control')"]
        self.assertEqual(self.execute()["status"], "BLOCKED")
        self.assertFalse((self.out/"fallback.json").exists())

    def test_real_difference_stays_in_loop(self):
        self.driver.write_text(DRIVER.replace("logic=3", "logic=(4 if r.get('side')=='target' else 3)"))
        self.policy["mode"] = "computer-use"
        self.cfg["maxAttempts"] = 1
        result = self.execute()
        self.assertEqual(result["status"], "NEEDS_REPLAN", result)
        self.assertEqual(result["gaps"][0]["channel"], "logic")

    def test_host_timeout_blocks(self):
        self.policy["mode"] = "computer-use"
        self.policy["timeoutSeconds"] = 1
        del self.hooks["browser.fallback"]
        with redirect_stderr(io.StringIO()):
            result = self.execute()
        self.assertEqual(result["status"], "BLOCKED")
        self.assertIn("timed out", result["reason"])

    def test_unsafe_preview(self):
        del self.hooks["browser.fallback"]
        self.cfg["source"]["preview"]["files"].append("../docs/cases.json")
        with self.assertRaisesRegex(ValueError, "unsafe preview"):
            self.execute()

    def test_invalid_images_and_stale_job(self):
        with self.assertRaisesRegex(ValueError, "dimensions"):
            browser_bridge.image_format(base64.b64decode(PNG), {"width":2,"height":1})
        with self.assertRaisesRegex(ValueError, "invalid browser"):
            browser_bridge.image_format(b"invalid", {})
        with self.assertRaisesRegex(ValueError, "stale"):
            browser_bridge.collect({"job":"old"}, {"job":"new"}, {}, self.base)

    def run_field_capture(self, fault=None):
        self.policy["mode"] = "computer-use"
        del self.hooks["browser.fallback"]
        for side in ("source", "target"):
            self.hooks[side + ".build"] = ["{python}", "-c",
                'import json; print(json.dumps(dict(ok=True, evidence="fixture", buildSha256="a"*64)))']
        cases = self.config.parent / "docs/cases.json"
        case = json.loads(cases.read_bytes())[0]
        case["fieldChecks"] = dict(total=dict(source=dict(id="total"), target=dict(id="total"),
                                              attribute="value", before=1, expected=3))
        case["behaviorEvidence"] = dict(channels=dict(submit=0), effects=[], capture=True)
        x2x.save(cases, [case])

        def collect(request, timeout):
            ctx = request["evidenceContext"]
            self.assertTrue(request["collection"]["afterTree"])
            binding = dict(ctx, runId=ctx["side"])
            job = dict(job="sample", side=ctx["side"], entry="index.html", id="count",
                       viewport=self.cfg["policy"]["viewport"], channels=case["channels"],
                       evidenceContext=ctx, collection=request["collection"])
            before, after = dict(id="total", value=1), dict(id="total", value=3)
            media = dict(screenshot=x2x.sha(base64.b64decode(PNG)),
                         tree=gov.digest(after if fault == "wrong-frame" else before))
            events = [dict(event=name, captureId=ctx["side"], runId=ctx["side"],
                           **{key: ctx[key] for key in ("verificationId", "inputSha256", "buildSha256")})
                      for name in ("loaded", "consumed", "ready", "snapshot")]
            behavior = dict(binding, triggerId="tap", triggerAt=1, events=[],
                            channels=dict(submit=dict(enabled=True, source="test", start=0, end=2)),
                            capture=dict(captureId=ctx["side"], events=events, media=media))
            payload = dict(job="sample", id="count", actions=case["actions"], stable=True,
                           consumedInput=case["input"], viewport=job["viewport"],
                           frames=dict(before=PNG, after=PNG), dom=dict(before="1", after="3"),
                           assets=dict(icon="plus.svg"), fieldContext=binding, behaviorEvidence=behavior,
                           runId="unrelated" if fault == "mixed" else ctx["side"],
                           afterTree=after, observations=dict(logic=3, interaction=[1, 2, 3],
                                                             tree=before, components=["count"]))
            if fault == "missing":
                del payload["afterTree"]
            if fault == "mixed-frame":
                payload["beforeTree"] = after
            files = {"plus.svg": Path(request[ctx["side"]]) / "plus.svg"}
            return browser_bridge.collect(payload, job, files, Path(request["output"]))

        with patch.object(browser_bridge, "capture", collect):
            return self.execute()

    def test_browser_fields_preserve_capture_and_measure_final_state(self):
        result = self.run_field_capture()
        self.assertEqual(result["status"], "PASS", result)

    def test_browser_does_not_drop_conflicting_run_identity(self):
        result = self.run_field_capture("mixed")
        self.assertEqual(result["status"], "BLOCKED", result)
        self.assertIn("mixed execution IDs", result["reason"])

    def test_browser_fields_require_post_action_evidence(self):
        result = self.run_field_capture("missing")
        self.assertEqual(result["status"], "BLOCKED", result)
        self.assertIn("afterTree", result["reason"])

    def test_browser_field_success_cannot_override_mismatched_capture(self):
        result = self.run_field_capture("wrong-frame")
        self.assertEqual(result["status"], "BLOCKED", result)
        self.assertIn("behavior evidence", result["reason"])

    def test_browser_refuses_two_different_initial_trees(self):
        result = self.run_field_capture("mixed-frame")
        self.assertEqual(result["status"], "BLOCKED", result)
        self.assertIn("initial tree disagree", result["reason"])

    def test_existing_browser_capture_is_not_reported_as_a_post_action_tree(self):
        spec = dict(id="save", input={}, actions=["save"], behaviorEvidence=dict(capture=True))
        collection = evidence.request(spec, "target", snapshot_before=True)
        self.assertNotIn("afterTree", collection)
        original = dict(id="save", clickable=True)
        self.assertEqual(evidence.inline_trees({}, dict(tree=original), collection, True),
                         (original, None))

    def test_host_adapter_handoff(self):
        spec = dict(id="cancel", input={"item": "A"}, behaviorEvidence=dict(
            channels={"submit": 0}, effects=[], capture=True))
        ctx = evidence.context(spec, "target", "current", "b" * 64)
        job = dict(job="test", id=spec["id"], side=ctx["side"], entry="index.html",
                   viewport=self.cfg["policy"]["viewport"], channels=["tree", "screenshot"],
                   actions=[dict(type="click", target="cancel")],
                   preview="http://127.0.0.1:8888/preview", form="http://127.0.0.1:8888/form",
                   evidenceContext=ctx, collection=evidence.request(spec))
        script = (SCRIPTS / "computer_use.js").read_text() + """
const assert = require("node:assert/strict");
const hash = bytes => require("node:crypto").createHash("sha256").update(bytes).digest("hex");
const job = JSON.parse(process.argv[2]);
const bytes = Buffer.from(process.argv[3], "base64");
const tab = {url:() => job.preview, move() {}, screenshot:() => bytes};
let resets = 0;
const viewport = {set() {}, reset(){resets++}};
const state = {viewport:job.viewport, dom:"<button>Cancel</button>"};
const ordinary = {
  read(tab){assert.equal(arguments.length, 1); return state},
  act(tab, action){assert.equal(arguments.length, 2); return action},
  summarize(states){assert.equal(arguments.length, 1); return {observations:{logic:states.length}}}
};
const probe = {
  async read(tab, context){
    assert.deepEqual(Object.keys(context).sort(), ["collection", "evidenceContext"]);
    assert.deepEqual(context.evidenceContext, job.evidenceContext);
    return state;
  },
  async act(tab, action, context){
    assert.deepEqual(context.collection.channels, ["submit"]);
    return action;
  },
  async summarize(states, context, frames){
    assert.equal(states.length, 2);
    assert.deepEqual(context.collection, job.collection);
    assert.deepEqual(frames, {before:process.argv[3], after:process.argv[3]});
    const {verificationId, inputSha256, buildSha256} = context.evidenceContext;
    const binding = {verificationId, inputSha256, buildSha256, runId:"sample", captureId:"frame"};
    const events = ["loaded", "consumed", "ready", "snapshot"].map(event => ({...binding, event}));
    const tree = {clickable:true, id:"cancel"};
    const media = {screenshot:hash(Buffer.from(frames.before,"base64")),tree:hash(JSON.stringify(tree))};
    return {consumedInput:{item:"A"}, observations:{tree}, behaviorEvidence:{
      ...context.evidenceContext, runId:binding.runId, triggerId:"tap", triggerAt:1,
      channels:{submit:{enabled:true, source:"test", start:0, end:2}}, events:[],
      capture:{captureId:binding.captureId, events, media}
    }};
  }
};
(async () => {
  const {evidenceContext, collection, ...plain} = job;
  const a = await captureCase(tab, viewport, plain, ordinary);
  assert.equal(a.observations.logic, 2);
  const result = await captureCase(tab, viewport, job, probe);
  const noFrame = {...job, collection:{...collection, capture:false}};
  const reject = {...probe, async summarize(states, context){
    assert.equal(arguments.length, 2);
    assert.equal(context.collection.capture, false);
    throw Error("probe unavailable");
  }};
  await assert.rejects(captureCase(tab, viewport, noFrame, reject), /probe unavailable/);
  assert.equal(resets, 3);
  console.log(JSON.stringify(result));
})().catch(error => {console.error(error); process.exitCode = 1});
"""
        proc = subprocess.run(["node", "-", json.dumps(job), PNG], cwd=self.base,
                              input=script, text=True, capture_output=True, timeout=10)
        self.assertEqual(proc.returncode, 0, proc.stderr)
        result = browser_bridge.collect(json.loads(proc.stdout), job, {}, self.base)
        self.assertEqual(result["actions"], job["actions"])
        self.assertEqual(result["consumedInput"], spec["input"])
        observed = result["observations"]
        media = dict(screenshot=gov.sha(self.base / observed["screenshot"]), tree=gov.digest(observed["tree"]))
        self.assertEqual(evidence.behavior(spec, result["behaviorEvidence"], dict(ctx, media=media),
                                           set())["status"], "PASS")

    def test_local_handoff_and_scope(self):
        del self.hooks["browser.fallback"]
        self.hooks["source.run"] = UNAVAILABLE
        x2x.save(self.config, self.cfg)
        cmd = [sys.executable,"-B",str(SCRIPTS/"x2x.py"),"run",str(self.config),"--out",str(self.out)]
        with subprocess.Popen(cmd,stdout=subprocess.PIPE,stderr=subprocess.PIPE,text=True) as proc:
            try:
                for side in ("source","target"):
                    line = proc.stderr.readline()
                    self.assertTrue(line.startswith("X2X_BROWSER_REQUEST "), line)
                    job = json.loads(line.split(" ",1)[1])
                    self.assertEqual(job["side"],side)
                    self.assertNotIn("expected",job)
                    form = urlsplit(job["form"])
                    preview = urlsplit(job["preview"])
                    self.assertEqual(preview.hostname,"127.0.0.1")
                    conn = HTTPConnection(form.hostname, form.port, timeout=3)
                    def send(method, path, status, body=None, origin=None):
                        conn.request(method,path,body,{"Origin":origin} if origin else {})
                        response = conn.getresponse()
                        data = response.read()
                        self.assertEqual(response.status,status,data)
                        return data
                    self.assertIn(b"quantity",send("GET",preview.path,200))
                    send("GET",preview.path.replace("index.html","profile.json"),404)
                    send("POST",form.path,403,"x","https://invalid.example")
                    self.assertIn("Rejected browser submission",proc.stderr.readline())
                    self.assertIn(b"Submit evidence",send("GET",form.path,200))
                    payload = dict(job=job["job"],id=job["id"],actions=job["actions"],stable=True,
                                 consumedInput={"start":1},viewport=job["viewport"],
                                 frames=dict(before=PNG,after=PNG),dom=dict(before="1",after="3"),
                                 assets=dict(icon="plus.svg"),observations=dict(logic=3,interaction=[1,2,3],
                                 tree=["button"],components=["count"]))
                    send("POST",form.path,200,urlencode({"payload":json.dumps(payload)}),"http://"+form.netloc)
                    conn.close()
                stdout, stderr = proc.communicate(timeout=8)
                self.assertEqual(proc.returncode,0,stdout+stderr)
                self.assertEqual(json.loads(stdout)["status"],"PASS")
            finally:
                if proc.poll() is None:
                    proc.kill()
