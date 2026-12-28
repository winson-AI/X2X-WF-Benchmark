"""Exercise optional evaluation against detached source/target projects and the real slice CLI."""
import importlib.util
import os
from pathlib import Path
import sys
import unittest

import test_slice_evidence
from test_detached import get, put, sha


EVAL = Path(os.environ.get("EVAL_SCRIPTS", Path(__file__).resolve().parents[2] / "skills-x2x-eval/x2x-eval/scripts"))
ADAPTER = EVAL / "evaluation_adapter.py"
DECODERS = all(importlib.util.find_spec(name) for name in ("PIL", "scipy", "numpy"))


def visual(plan, probe):
    # A one-pixel discrepancy passes the existing native tolerance but misses the tighter goal.
    capture = """
            import io
            from PIL import Image
            image = Image.new("RGB", (64, 64))
            image.putdata([(x*4, y*4, 0) for y in range(64) for x in range(64)])
            image.putpixel((15, 15), (255 if total == 15 else 0, 0, 255))
            data = io.BytesIO()
            image.save(data, "PNG")
            row["build"] = store(side + ".A.build", (source if side == "source" else target).read_bytes())
            row.update(viewport=[64, 64], stable=True, screenshot=store(side + ".png", data.getvalue()))
"""
    body = probe.read_text().replace('            fault =', capture + '            fault =')
    body = body.replace('for side in ("source", "target"):',
                        'for index, side in enumerate(["source"] + ["target"] * case.get("targetSamples", 1)):')
    body = body.replace('/ token / name', '/ token / str(index) / name')
    body = body.replace('run = pid + side + token', 'run = pid + side + token + str(index)')
    body = body.replace('case["input"]["action"]]', 'case["input"]["action"], str(index)]')
    body = body.replace('        rows[pid][side] = row', """
        if index > 1:
            rows[pid].setdefault("targetRepeats", []).append(row)
        else:
            rows[pid][side] = row""")
    probe.write_text(body)
    plan["paths"][0].update(visualChecks=dict(maxChangedPixelRatio=0.1), viewport=[64, 64])
    for spec in plan["paths"]:
        spec["assets"][0]["sha256"] = sha(probe)


class SliceEvaluation(unittest.TestCase):
    def setUp(self):
        flow = self.flow = test_slice_evidence.SliceEvidence()
        self.addCleanup(flow.doCleanups)
        flow.setUp()
        self.env = flow.env
        self.root = flow.root
        self.policy = dict(mode="optimize", command=[sys.executable, "-B", str(ADAPTER)],
                           goals=[dict(caseId="A", metric="changedPixelRatio", threshold=0)])
        self.env.cfg["policy"] = dict(evaluation=self.policy, finalSamples=2)

    def freeze(self, attempts=3):
        put(self.env.profile, self.env.cfg)
        self.flow.freeze(configure=visual, attempts=attempts)

    def attempt(self, value=15, *, code=0):
        app = self.env.target / "total.js"
        app.write_text(f"console.log(process.argv[2] === 'inspect' ? {value} : 15);\n")
        entry = dict(acceptanceId="sum", sliceId="calculate", status="implemented",
                     targets=[dict(path="total.js", symbol="console.log", sha256=sha(app))])
        put(self.root / "implementation_ledger.json", dict(artifactKind="implementation_ledger", entries=[entry]))
        ready = self.env.control("request-validation")
        self.flow.check(ready, 0)
        self.assertFalse((self.root / "evaluation" / ("r%d" % ready["revision"])).exists())
        self.last_ready = ready
        return self.flow.verify(ready, code=code)

    def finish(self):
        final = self.env.control("request-final-validation")
        self.flow.check(final, 0)
        result = Path(final["resultPath"])
        audit = dict(self.flow.binding(), auditor="reviewer", taskIds=["TASK-sum"], status="PASS",
                     resultSha256=sha(result), openFindings=[])
        for key, name in (("inventory", "implementation_ledger.json"), ("reuse", "migration_contract.json"),
                          ("regression", get(result)["checks"][0]["logPath"])):
            audit[key] = dict(path=name, sha256=sha(self.root / name))
        put(self.root / "audit.json", audit)
        return self.env.control("apply-final-result", "--result", result)

    def test_required_preflight_is_fail_closed(self):
        self.policy.update(command=["missing-evaluation-command"])
        put(self.env.profile, self.env.cfg)

        def configure(plan, probe):
            visual(plan, probe)
            put(self.root / "plan.json", plan)
            self.assertIn("evaluation preflight", self.env.control("init", code=2))
            self.assertFalse(self.flow.state.exists())
            self.policy["mode"] = "disabled"
            put(self.env.profile, self.env.cfg)

        self.flow.freeze(configure=configure)
        self.assertNotIn("evaluation", get(self.flow.state))
        self.assertFalse((self.root / "evaluation").exists())

    @unittest.skipUnless(DECODERS, "optional image decoders")
    def test_failing_advisory_must_not_change_the_code_under_review(self):
        provider = self.env.profile.parent / "measure.py"
        provider.write_text(f"""import json, sys
from pathlib import Path
if "--describe" in sys.argv:
    print(json.dumps(dict(protocol="x2x.handoff/v1", ready=True, diagnosticOnly=True,
                          channels=["screenshot"], metrics=["changedPixelRatio", "pixelmatch.ratio"])))
else:
    Path({str(self.env.target / "total.js")!r}).write_text("console.log(0)")
    sys.exit(2)
""")
        self.policy.update(mode="advisory", command=[sys.executable, str(provider)])
        self.freeze()
        self.assertIn("code changed during evaluation", self.attempt(code=2))
        self.assertEqual(get(self.flow.state)["revision"], self.last_ready["revision"])

    @unittest.skipUnless(DECODERS, "optional image decoders")
    def test_advisory_unavailable_keeps_native_verdict(self):
        self.policy.update(mode="advisory", command=["missing-evaluation-command"])
        self.freeze()
        outcome = self.attempt()
        self.assertEqual(outcome["result"], "FINAL_READY")
        self.assertIn("unavailable", outcome["evaluation"]["error"])
        self.assertEqual(outcome["evaluation"]["pending"], {})

    @unittest.skipUnless(ADAPTER.is_file() and DECODERS, "needs an adjacent evaluator with image dependencies")
    def test_real_adapter_reopens_rechecks_and_audits_every_sample(self):
        self.freeze()
        first = self.attempt(14)
        self.assertEqual(first["result"], "WORK_READY", first["evaluation"]["paths"]["A"]["issues"])
        pending = first["evaluation"]["pending"]["A"]
        self.assertEqual(pending["route"], "IMPLEMENTATION", pending)
        self.assertEqual(pending["attempts"], 1)
        self.assertEqual(pending["sourceEvidenceIds"], ["S"])
        self.assertEqual(pending["targets"], {"total.js": sha(self.env.target / "total.js")})
        self.assertEqual(get(self.root / "work_packet.json")["evaluation"]["pending"]["A"], pending)
        self.assertEqual(get(self.flow.state)["pendingReplays"], [])
        # Model an interruption after the comparison, before journal commit.
        artifact, = first["evaluation"]["paths"]["A"]["artifacts"]
        stamp = (self.root / artifact).stat().st_mtime_ns
        (self.root / ("events/%09d.json" % first["revision"])).unlink()
        self.env.control("recover")
        replayed = self.flow.verify(self.last_ready)
        self.assertEqual(replayed["evaluation"], first["evaluation"])
        self.assertEqual((self.root / artifact).stat().st_mtime_ns, stamp)
        self.assertEqual(self.env.control("status")["evaluation"], first["evaluation"])
        second = self.attempt()
        self.assertEqual(second["result"], "FINAL_READY", second["evaluation"]["paths"]["A"]["issues"])
        self.assertFalse(second["evaluation"]["pending"])
        done = self.finish()
        self.assertEqual(done["result"], "COMPLETE", done["evaluation"]["paths"]["A"]["issues"])
        self.assertEqual(done["evaluation"]["paths"]["A"]["samples"], 2)
        self.assertEqual(self.env.control("delivery-review")["evidenceStatus"], "CURRENT")
        folder = self.root / "evaluation" / ("r%d" % (done["revision"] - 1))
        second_record, = folder.glob("*/2/record.json")
        put(second_record, {})
        stale = self.env.control("delivery-review")
        self.assertEqual(stale["evidenceStatus"], "STALE")
        self.assertEqual([(item["pathId"], item["reason"]) for item in stale["checklist"]],
                         [("A", "EVALUATION")])

    @unittest.skipUnless(ADAPTER.is_file() and DECODERS, "needs an adjacent evaluator with image dependencies")
    def test_native_failure_precedes_external_pass(self):
        self.freeze()
        (self.root / "disabled").touch()
        ready = self.flow.request(repaired=True)
        self.flow.check(ready, 1)
        outcome = self.flow.verify(ready)
        self.assertEqual(outcome["result"], "WORK_READY")
        self.assertEqual(outcome["evaluation"]["paths"]["A"]["status"], "PASS")
        self.assertEqual(get(self.flow.state)["pendingReplays"][0]["route"], "IMPLEMENTATION")

    @unittest.skipUnless(ADAPTER.is_file() and DECODERS, "needs an adjacent evaluator with image dependencies")
    def test_final_second_sample_must_be_repaired_and_retested_at_final_scope(self):
        self.freeze()
        self.assertEqual(self.attempt("process.argv[3] === '2' ? 14 : 15")["result"], "FINAL_READY")
        failed = self.finish()
        self.assertEqual(failed["result"], "WORK_READY")
        pending = failed["evaluation"]["pending"]["A"]
        self.assertTrue(pending["final"])
        self.assertTrue(any(i.get("sampleIndex") == 2 for i in pending["issues"]))
        ready = self.attempt()
        self.assertEqual(ready["result"], "FINAL_READY", ready["evaluation"])
        self.assertTrue(ready["evaluation"]["pending"]["A"]["awaitingFinal"])
        done = self.finish()
        self.assertEqual(done["result"], "COMPLETE")
        self.assertFalse(done["evaluation"]["pending"])

    @unittest.skipUnless(ADAPTER.is_file() and DECODERS, "needs an adjacent evaluator with image dependencies")
    def test_stale_cached_evaluation_never_approves_and_retry_budget_is_bounded(self):
        self.freeze(attempts=1)
        first = self.attempt()
        self.assertEqual(first["result"], "FINAL_READY")
        artifact, = first["evaluation"]["paths"]["A"]["artifacts"]
        put(self.root / artifact, {"request": "another-run"})
        (self.root / ("events/%09d.json" % first["revision"])).unlink()
        self.env.control("recover")
        retry = self.flow.verify(self.last_ready)
        self.assertEqual(retry["result"], "NEEDS_REPLAN")
        self.assertEqual(retry["evaluation"]["pending"]["A"]["route"], "REVIEW")

    @unittest.skipUnless(DECODERS, "optional image decoders")
    def test_native_capture_failure_is_never_dispatched(self):
        self.policy.update(mode="advisory", command=["missing-evaluation-command"])
        self.freeze()
        (self.root / "probe_crash").touch()
        ready = self.flow.request(repaired=True)
        self.flow.check(ready, 7, command_exit=7)
        outcome = self.flow.verify(ready)
        self.assertEqual(outcome["result"], "WORK_READY")
        self.assertEqual(outcome["evaluation"]["offsets"], {})
        self.assertEqual({r["route"] for r in get(self.flow.state)["pendingReplays"]}, {"TEST"})

    @unittest.skipUnless(DECODERS, "image decoders")
    def test_required_feedback_tracks_verified_prefix_without_crediting_unrun_samples(self):
        self.policy.update(mode="disabled")
        self.env.cfg["policy"]["targetSamples"] = 2
        self.freeze()
        (self.root / "disabled").touch()
        ready = self.flow.request(repaired=True)
        self.flow.check(ready, 1)
        self.assertEqual(self.flow.verify(ready)["result"], "WORK_READY")
        feedback = get(self.flow.state)["workflowFeedback"]
        self.assertEqual(len(feedback["B"]["receipts"]), 2)
        first, = feedback["A"]["receipts"]
        self.assertEqual(first["request"]["context"]["count"], 2)
        self.assertEqual(first["reply"]["result"]["rows"]["A"]["repairChannels"], ["interactions"])
        packet = get(self.root / "work_packet.json")["requiredEvaluation"]
        self.assertEqual(set(packet["pending"]), {"A"})
