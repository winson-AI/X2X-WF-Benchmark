"""Exercise the actual validation paths with instrumented test adapters."""
import inspect
from pathlib import Path
import subprocess
import tempfile
import unittest

import test_run_evidence as single
import test_slice_evidence as sliced
from test_action_evidence import receipt, scenario, states, SCRIPTS
from test_detached import get, put, sha
from test_browser import PNG
import browser_bridge
import delivery_review
import evidence


PROBE = inspect.getsource(receipt) + inspect.getsource(states) + single.PROBE.split('    if mode.startswith')[0] + '''
    ctx, case = request["evidenceContext"], request["case"]
    checks = request["collection"]["actionChecks"]
    assert "actionChecks" not in case and "expected" not in json.dumps(checks)
    trees = states("" if source else "-btn")
    if original and mode in ("repair", "combined"):
        trees[1]["children"][1]["value"] = False
    if mode == "preloaded" and not source:
        trees[0]["children"][1]["value"] = True
    if mode == "unchanged":
        trees[0]["children"][1]["value"] = True
    if original and mode == "data":
        trees[0]["children"].append(dict(id="blocked"))
    run = side + "-" + ctx["verificationId"]
    response["actionEvidence"] = receipt(ctx, run, checks, trees)
    response["actions"] = case["actions"]
    if mode == "combined":
        response.update(runId=run, observationRefs={})
        parts = {"client": {"channel:logic": response["observations"].pop("logic")},
                 "controls": dict(actionEvidence=response.pop("actionEvidence"), afterTree=trees[-1])}
        for name, values in parts.items():
            assert values.keys() == set(request["collection"]["observationSources"][name])
            data = json.dumps(dict(ctx, probe=name, runId=run, values=values)).encode()
            path = Path(name + ".json")
            path.write_bytes(data)
            response["observationRefs"][name] = dict(path=path.name, sha256=hashlib.sha256(data).hexdigest())
    if mode in ("stale-end", "empty-end") and not source:
        response["observations"]["tree"] = trees[1] if mode == "stale-end" else None
    if mode == "fields":
        response["fieldContext"] = dict(ctx, runId=run if source else "other")
        response["observations"]["tree"] = trees[-1]
print(json.dumps(response))
'''


class SingleActions(unittest.TestCase):
    def execute(self, mode):
        flow = single.RunEvidence()
        self.addCleanup(flow.doCleanups)
        flow.setUp()
        self.out = flow.out
        (flow.profile.parent / "probe.py").write_text(PROBE)
        cfg, case, spec = get(flow.profile), get(flow.cases)[0], scenario()
        case.update(actions=spec["actions"], actionChecks=spec["actionChecks"])
        if mode == "combined":
            case["observationSources"] = {
                side: dict(client=["channel:logic"], controls=["actionEvidence", "afterTree"])
                for side in ("source", "target")}
        for side in ("source", "target"):
            for stage in ("build", "observe"):
                key = side + "." + stage
                cfg["plugins"][key] = ["{python}", "{base}/probe.py", mode, *cfg["plugins"][key]]
            if mode == "fields":
                cfg[side]["capabilities"].append("tree")
        if mode == "fields":
            case["channels"].append("tree")
            case["fieldChecks"] = spec["actionChecks"][-1]["after"]
        put(flow.profile, cfg)
        put(flow.cases, [case])
        return single.x2x.execute(flow.profile, self.out)

    def test_existing_actions_gain_independent_step_receipts_on_replay(self):
        import assessment
        flow = single.RunEvidence()
        self.addCleanup(flow.doCleanups)
        flow.setUp()
        probe = PROBE.replace('    ctx, case = request', """
    if "actionChecks" not in request.get("collection", {}):
        response["actions"] = request["case"]["actions"]
        print(json.dumps(response))
        sys.exit(0)
    ctx, case = request""")
        (flow.profile.parent / "probe.py").write_text(probe)
        cfg, case, spec = get(flow.profile), get(flow.cases)[0], scenario()
        for side in ("source", "target"):
            for stage in ("build", "observe"):
                name = side + "." + stage
                cfg["plugins"][name] = ["{python}", "{base}/probe.py", "repair", *cfg["plugins"][name]]
        case["actions"] = spec["actions"]
        put(flow.profile, cfg)
        put(flow.cases, [case])
        self.assertEqual(single.x2x.execute(flow.profile, flow.out)["status"], "PASS")
        report = flow.out.parent / "report.json"
        put(report, assessment.run(flow.out))
        case["actionChecks"] = spec["actionChecks"]
        extra = flow.cases.with_name("supplement.json")
        put(extra, [case])
        next(row for row in cfg["inputs"] if row["kind"] == "cases")["path"] = "docs/" + extra.name
        profile = flow.profile.with_name("supplement.json")
        put(profile, cfg)
        child = flow.out.parent / "again"
        result = single.x2x.execute(profile, child, from_assessment=report)
        self.assertEqual(result["status"], "PASS", result)
        self.assertEqual(result["attempts"], 2)
        actual = assessment.run(child)
        self.assertEqual(actual["previousIteration"]["strengthenedCaseIds"], [case["id"]])
        self.assertEqual(actual["paths"][0]["dimensions"]["Path"]["status"], "PASS")
        step = actual["engineering"]["checkpointPlan"][case["id"]][0]
        for side in ("source", "target"):
            self.assertIn("video", step["endpoints"][side]["unsupported"])
        self.assertEqual(actual["paths"][0]["dimensions"]["UI"]["status"], "UNTESTED")
        self.assertEqual(get(child / "attempt-01/gaps.json")[0]["actual"][0]["step"], "open")

    def test_equal_endpoint_does_not_hide_preloaded_target_state(self):
        result = self.execute("preloaded")
        self.assertEqual((result["status"], result["route"]), ("BLOCKED", "DATA"), result)
        self.assertIn("initial-state-mismatch", str(result))
        self.assertFalse((self.out / "attempt-01/audit").exists())

    def test_source_idempotent_action_can_preserve_state(self):
        result = self.execute("unchanged")
        self.assertEqual(result["status"], "PASS", result)

    def test_intermediate_failure_repaired_despite_equal_final_states(self):
        result = self.execute("repair")
        self.assertEqual(result["status"], "PASS", result)
        self.assertEqual(result["attempts"], 2)
        gap, = get(self.out / "attempt-01/gaps.json")
        self.assertEqual((gap["route"], gap["channel"]), ("IMPLEMENTATION", "actions"))
        self.assertEqual(gap["actual"][0]["step"], "open")
        for attempt, expected in (("attempt-01", "FAIL"), ("attempt-02", "PASS")):
            report = get(self.out / attempt / "target/verification/CASE-1/actions.json")
            self.assertEqual(report["status"], expected)

    def test_probe_backed_repair_reports_step_controls_and_checks_final_delivery(self):
        result = self.execute("combined")
        self.assertEqual((result["status"], result["attempts"]), ("PASS", 2), result)
        gap, = get(self.out / "attempt-01/gaps.json")
        self.assertEqual((gap["channel"], gap["actual"][0]["step"]), ("actions", "open"))
        report = get(self.out / result["runtimeCoverage"])
        self.assertEqual(report["summary"]["declaredActions"], 0)
        self.assertEqual(report["inventory"]["counts"], {"unmapped": 6})
        self.assertEqual({r["frame"] for r in report["inventory"]["entries"]},
                         {"before", "step-1", "after"})
        self.assertEqual(delivery_review.run_report(self.out)["evidenceStatus"], "CURRENT")
        relative = "attempt-02/target/cases/CASE-1/controls.json"
        (self.out / relative).unlink()
        review = delivery_review.run_report(self.out)
        self.assertEqual((review["historicalStatus"], review["evidenceStatus"]), ("PASS", "STALE"))
        issue, = review["checklist"]
        self.assertEqual((issue["pathId"], issue["artifact"]), ("CASE-1", relative))

    def test_fields_and_actions_must_share_one_execution(self):
        result = self.execute("fields")
        self.assertEqual(result["status"], "BLOCKED", result)
        self.assertEqual(result["route"], "TEST")
        self.assertFalse((self.out / "attempt-02").exists())

    def test_optional_tree_must_corroborate_steps_even_without_a_tree_channel(self):
        for mode in ("stale-end", "empty-end"):
            with self.subTest(mode=mode):
                result = self.execute(mode)
                self.assertEqual((result["status"], result["route"]), ("BLOCKED", "TEST"), result)
                self.assertFalse((self.out / "attempt-02").exists())

    def test_bad_initial_state_blocks_before_repair(self):
        result = self.execute("data")
        self.assertEqual(result["status"], "BLOCKED", result)
        self.assertEqual(result["route"], "DATA")


SLICE = '''
        if pid == "B":
            behavior = row["behaviorEvidence"]
            ctx = {k: behavior[k] for k in ("side", "verificationId", "inputSha256", "buildSha256", "caseId")}
            value = 14 if side == "target" and (root / "wrong").exists() else total
            trees = [dict(id="service", enabled=True), dict(id="total", value=value)]
            if side == "target" and (root / "preloaded").exists():
                trees[0]["children"] = [dict(id="total", value=total)]
            checks = case["actionChecks"][side]
            assert "expected" not in json.dumps(checks)
            record = receipt(ctx, run, checks, trees)
            if side != "target" or not (root / "unbound").exists():
                record["steps"][0]["triggerId"] = behavior["triggerId"]
            row["actionEvidence"] = record
'''


class SliceActions(unittest.TestCase):
    def configure(self, plan, probe):
        step = dict(id="calculate", trigger=True, source=dict(id="service"), target=dict(id="service"),
                    after=dict(sum=dict(source=dict(id="total"), target=dict(id="total"),
                                        attribute="value", expected=15)))
        case = plan["paths"][1]
        case.update(actions=["sum"], actionChecks=[step])
        marker = "        rows[pid][side] = row"
        code = probe.read_text().replace(marker, SLICE + marker)
        probe.write_text(inspect.getsource(receipt) + code)
        case["assets"][0]["sha256"] = sha(probe)

    def test_receipt_and_business_window_share_real_trigger_and_replay(self):
        flow = sliced.SliceEvidence()
        self.addCleanup(flow.doCleanups)
        flow.setUp()
        flow.freeze(configure=self.configure)
        for flag, code, route in (("unbound", 2, "TEST"), ("preloaded", 2, "DATA"), ("wrong", 1, "IMPLEMENTATION")):
            fault = flow.root / flag
            fault.touch()
            ready = flow.request(repaired=True)
            flow.check(ready, code)
            self.assertEqual(flow.verify(ready)["result"], "WORK_READY")
            pending, = get(flow.state)["pendingReplays"]
            self.assertEqual((pending["pathId"], pending["route"]), ("B", route))
            fault.unlink()
        ready = flow.request(repaired=True)
        flow.check(ready, 0)
        self.assertEqual(flow.verify(ready)["result"], "FINAL_READY")


class BrowserActions(unittest.TestCase):
    def test_bridge_preserves_inconsistent_outer_identity_for_the_controller(self):
        import action_evidence
        spec = scenario()
        ctx = evidence.context(spec, "target", "v", "a" * 64)
        viewport = {"width": 1, "height": 1}
        job = dict(id=spec["id"], side="target", job="job", channels=[], viewport=viewport,
                   evidenceContext=ctx, entry="index.html")
        checks = action_evidence.request(spec, "target")
        payload = dict(id=spec["id"], job="job", actions=spec["actions"], consumedInput=spec["input"],
                       viewport=viewport, stable=True, observations={}, dom=dict(before="a", after="b"),
                       frames=dict(before=PNG, after=PNG), actionEvidence=receipt(ctx, "run", checks, states("-btn")))
        with tempfile.TemporaryDirectory() as root:
            for key in ("verificationId", "side", "caseId"):
                row = browser_bridge.collect(dict(payload, **{key: "unrelated"}), job, {}, Path(root))
                result = action_evidence.verify(spec, "target", row, ctx, "run")
                self.assertEqual(result["status"], "BLOCKED", key)

    def test_guard_before_each_dispatch_and_match_independent_samples(self):
        script = (SCRIPTS / "computer_use.js").read_text() + """
const assert = require("node:assert/strict");
const preview = "http://127.0.0.1:8000/";
const tab = {url:() => preview, move(){}, screenshot:() => [0]};
const viewport = {set(){}, reset(){}};
async function run(mode, count, reject) {
  const commands = ["open", "close"].map(action => ({id:action, required:["root"],
    command:{action, receiver:{id:action}}}));
  const job = {actions:["open", "close"], evidenceContext:{side:"source"}, collection:{actionChecks:commands},
               preview, form:preview+"form", viewport:{width:1, height:1}};
  let index = 0;
  const steps = [];
  const adapter = {
    read(tab, context){
      if (mode === "redirect") context.collection.actionChecks[0].command.receiver.id = "elsewhere";
      return {viewport:job.viewport, tree:{id:String(index)}};
    },
    guard(tab, plan, tree) {
      assert.equal(plan, commands[index]);
      assert.equal(tree.id, String(index));
      if (mode === "mutate") tree.id = "stale";
      if (mode === "weaken") plan.required.pop();
      return mode !== "unsafe" || index === 0;
    },
    act(tab, action, context, step) {
      assert.equal(step, commands[index]);
      const command = commands[index++].command;
      const triggerId = mode === "repeat" ? "0" : String(index);
      steps.push({triggerId, command, id:step.id, executed:true});
      const runId = mode === "mix-runs" && index === 2 ? "other" : "run";
      return {triggerId, command, runId, executed:mode !== "skipped", ...(typeof mode === "object" ? mode : {})};
    },
    summarize(states) {
      if (mode === "stale") states[1].tree.id = "0";
      if (mode === "mixed") steps[0].triggerId = "elsewhere";
      if (mode === "wrong-command") steps[0].command = steps[1].command;
      if (mode === "wrong-id") steps[1].id = steps[0].id;
      if (mode === "incomplete") steps[0].executed = false;
      return {actionEvidence:{steps, frames:states, runId:mode === "stale-run" ? "other" : "run"}};
    }
  };
  if (mode === "absent") delete adapter.guard;
  const promise = captureCase(tab, viewport, job, adapter);
  if (reject) await assert.rejects(promise, reject);
  else assert.deepEqual((await promise).actions, job.actions);
  assert.equal(index, count);
}
(async () => {
  await run("ok", 2);
  await run("absent", 0, /Missing action guard/);
  await run("unsafe", 1, /guard rejected/);
  await run("mutate", 0, /guard rejected/);
  await run("weaken", 0, /guard rejected/);
  await run("redirect", 0, /guard rejected/);
  await run("skipped", 1, /Invalid dispatch/);
  for (const flag of [{skip:true}, {blocked:true}, {status:" FAIL "}, {ok:false}, {triggered:false},
                      {triggerId:" event "}, {triggerId:"TODO"}, {id:"wrong"}, {side:"target"}])
    await run(flag, 1, /Invalid dispatch/);
  await run("repeat", 2, /Invalid dispatch/);
  await run("mix-runs", 2, /Invalid dispatch/);
  await run("stale", 2, /summary disagrees/);
  await run("mixed", 2, /summary disagrees/);
  for (const mode of ["wrong-command", "wrong-id", "incomplete", "stale-run"])
    await run(mode, 2, /summary disagrees/);
})().catch(error => {console.error(error); process.exitCode = 1});
"""
        proc = subprocess.run(["node", "-"], input=script, text=True, capture_output=True, timeout=10)
        self.assertEqual(proc.returncode, 0, proc.stderr)
