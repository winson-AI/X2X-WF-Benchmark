"""Run the migration controller with and without a separately installed measurement provider."""
import importlib.util
import os
from pathlib import Path
import unittest

import test_fidelity_run as fixture
from test_detached import get, put
import assessment
import evaluation
import evaluation_feedback as feedback
import x2x


EVAL = Path(os.environ.get("EVAL_SCRIPTS", Path(__file__).resolve().parents[2] /
                           "skills-x2x-eval/x2x-eval/scripts"))
REAL = (EVAL / "evaluation_adapter.py").is_file() and all(
    importlib.util.find_spec(module) for module in ("PIL", "scipy", "numpy"))

COLLECT = """
    assert "evaluation" not in request["policy"]
    from PIL import Image
    ctx = request["evidenceContext"]
    response.update(ctx, runId=side + ctx["verificationId"], viewport=dict(width=64, height=64), stable=True)
    image = Image.new("RGB", (64,64))
    image.putdata([(x*4, y*4, 0) for y in range(64) for x in range(64)])
    if original:
        image.putpixel((24, 24), (255,255,255))
    image.save("initial.png")
    response["observations"].update(tree=dict(id="result", role="text", bounds=[0,0,64,64]),
                                    screenshot="initial.png")
print(json.dumps(response))
"""
COMPARE = """
import json, sys
req = json.load(sys.stdin)
decisions = [dict(id=cid, channel="screenshot", status="PASS", evidence="native tolerance")
             for cid in req["captures"]]
print(json.dumps(dict(ok=True, comparable=True, verificationId=req["verificationId"],
                      captures=req["captures"], decisions=decisions, evidence="native comparator")))
"""


class OptionalEvaluation(unittest.TestCase):
    def prepare(self, mode):
        test = fixture.FidelityRun()
        self.addCleanup(test.doCleanups)
        flow, cfg, case = test.prepare_single(["tree", "screenshot"])
        base = flow.profile.parent
        (base / "probe.py").write_text(fixture.single.PROBE.split('    if mode.startswith("tree-")')[0] + COLLECT)
        (base / "compare.py").write_text(COMPARE)
        cfg["plugins"]["compare"] = ["{python}", "{base}/compare.py"]
        cfg.setdefault("routing", {})["skillPaths"] = {"x2x-eval": str(EVAL.parent)}
        cfg["policy"].update(viewport=dict(width=64, height=64), evaluation=dict(
            mode=mode, goals=[dict(caseId=case["id"], metric="changedPixelRatio", threshold=0)]))
        put(flow.cases, [case])
        return flow, cfg

    @unittest.skipUnless(REAL, "requires independent evaluator and local imaging libraries")
    def test_early_native_failure_is_preserved_after_a_later_good_sample(self):
        flow, cfg = self.prepare("optimize")
        cfg["policy"]["finalSamples"] = 2
        cfg["policy"]["evaluation"]["goals"][0]["id"] = "image"
        cases = get(flow.cases)
        cases[0]["channels"].append("after")
        for side in ("source", "target"):
            cfg[side]["capabilities"].append("after")
        cases[0].update(visualChecks=dict(maxChangedPixelRatio=0), acceptanceGoals=[
            dict(id="strict", dimension="UI", metric="changedPixelRatio", frame="screenshot",
                 threshold=0, minImprovement=0)])
        put(flow.cases, cases)
        file = flow.profile.parent / "probe.py"
        probe = file.read_text().replace('    image.save("initial.png")', """
    image.save("initial.png")
    image.save("final.png")
    response["observations"]["after"] = "final.png" """)
        file.write_text(probe.replace("    if original:\n        image.putpixel",
                                      '    if original and "sample-02" not in str(Path.cwd()):\n'
                                      '        image.putpixel'))
        compare = flow.profile.parent / "compare.py"
        compare.write_text(COMPARE.replace('channel="screenshot"', 'channel=key').replace(
            'for cid in req["captures"]]', 'for cid in req["captures"] for key in ("screenshot", "after")]'))
        put(flow.profile, cfg)
        result = x2x.execute(flow.profile, flow.out)
        self.assertEqual((result["status"], result.get("attempts")), ("PASS", 2), result)
        first = flow.out / "attempt-01"
        self.assertTrue((first / "sample-gaps.json").is_file())
        self.assertEqual(len(get(first / "evaluation-summary.json")["records"]), 2)
        task = get(first / "repair-tasks.json")["CASE-1"]
        self.assertEqual(task["goals"]["strict"]["samples"], [1/4096, 0])
        self.assertEqual(task["preview"]["repairReview"]["unmapped"], [])
        self.assertEqual(task["evaluation"]["goals"]["image"]["samples"], [1/4096, 0])
        self.assertEqual(task["evaluation"]["goals"]["image"]["sampleIndex"], 1)
        self.assertEqual(task["observations"]["target"], task["targetSamples"][0])
        self.assertEqual(task["targetSamples"][0]["runId"], task["evaluation"]["goals"]["image"]["targetRun"])
        self.assertNotEqual(task["targetSamples"][0]["runId"], task["targetSamples"][1]["runId"])
        self.assertEqual(result["evaluation"]["coverage"]["CASE-1"]["dimensions"]["UI"]["missing"], 0)

    def test_disabled_and_unavailable_do_not_launch(self):
        spec = dict(id="c", channels=["screenshot"])
        for options in ({}, {"evaluation": dict(mode="disabled", command=["nonexistent"])}):
            self.assertIsNone(evaluation.preflight(options, [spec], Path.cwd()))
        flow, cfg = self.prepare("optimize")
        cfg["policy"]["evaluation"]["command"] = ["unavailable-measurement-executable"]
        put(flow.profile, cfg)
        result = x2x.execute(flow.profile, flow.out)
        self.assertEqual(result["status"], "BLOCKED", result)
        self.assertFalse((flow.out / "source").exists())
        self.assertIn("unavailable", result["reason"])

    def test_source_scope_and_contract_are_frozen_before_measurement(self):
        spec = dict(id="case", channels=["screenshot"])
        goal = dict(caseId="case", metric="changedPixelRatio", threshold=0)
        for goals in ([], [dict(goal, caseId="other")], [dict(goal, unit="px")],
                      [dict(goal, minImprovement=True)], [goal, goal], [dict(goal, operator=">=")]):
            options = dict(mode="optimize", goals=goals, command=["unavailable-measurement-executable"])
            plan = evaluation.preflight(dict(evaluation=options), [spec], Path.cwd())
            self.assertTrue(plan.get("error"))
        plan = evaluation.preflight(dict(evaluation=dict(mode="advisory")), [dict(id="logic")], Path.cwd())
        self.assertEqual(plan["excluded"], {"logic": "NO_SCREENSHOT_CHANNEL"})
        self.assertNotIn("command", plan)

    @unittest.skipUnless(REAL, "requires independent evaluator and local imaging libraries")
    def test_advisory_isolated_from_native_and_required_repair_rebuilds(self):
        for mode in ("advisory", "optimize"):
            with self.subTest(mode=mode):
                flow, cfg = self.prepare(mode)
                put(flow.profile, cfg)
                result = x2x.execute(flow.profile, flow.out)
                self.assertEqual(result["status"], "PASS", result)
                first = flow.out / "attempt-01"
                summary = get(first / "evaluation-summary.json")
                issue = next(i for i in summary["issues"] if i.get("required"))
                self.assertEqual((issue["value"], issue["dimension"]), (1/4096, "UI"))
                self.assertEqual(result["attempts"], 1 if mode == "advisory" else 2)
                if mode == "advisory":
                    self.assertIsNone(summary["route"])
                    self.assertFalse((first / "repair-tasks.json").exists())
                    continue
                task = get(first / "repair-tasks.json")["CASE-1"]
                self.assertIn(issue, task["evaluation"]["issues"])
                self.assertEqual(task["differences"][0]["remediation"], "REPAIR_VISUAL")
                self.assertEqual(result["evaluation"]["trend"][0]["change"], "RESOLVED")
                report = assessment.run(flow.out)
                self.assertIn("可选评估", assessment.markdown(report))
                self.assertEqual(report["evidenceStatus"], "CURRENT", report.get("issues"))
                folder = flow.out / "attempt-02/evaluation/CASE-1"
                record = get(folder / "record.json")
                plan = get(flow.out / "evaluation-plan.json")
                evaluation.verify(plan, folder, record)
                put(folder / "result.json", get(first / "evaluation/CASE-1/result.json"))
                with self.assertRaisesRegex(ValueError, "changed evaluation"):
                    evaluation.verify(plan, folder, record)
                self.assertNotEqual(assessment.run(flow.out)["evidenceStatus"], "CURRENT")


    @unittest.skipUnless(REAL, "requires independent evaluator and local imaging libraries")
    def test_failed_run_keeps_verified_history_and_consumed_budget(self):
        flow, cfg = self.prepare("optimize")
        probe = flow.profile.parent / "probe.py"
        original = probe.read_text()
        probe.write_text(original.replace("if original:", "if not source:"))
        put(flow.profile, cfg)
        blocked = x2x.execute(flow.profile, flow.out)
        self.assertEqual(blocked["evaluation"]["trend"][0]["change"], "STALLED")
        report = assessment.run(flow.out)
        self.assertEqual(report["recovery"]["remaining"], 1)
        path = flow.out.parent / "assessment.json"
        put(path, report)
        probe.write_text(original)
        generator = flow.profile.parent / "generate.py"
        generator.write_text(generator.read_text() + """
with target.open("a") as fp:
    fp.write("exports.displayTotal = exports.payable;")
""")
        child = flow.out.parent / "child"
        result = x2x.execute(flow.profile, child, from_assessment=path, recovery_strategy="重新绑定展示金额")
        self.assertEqual(result["status"], "PASS", result)
        self.assertEqual(result["attempts"], 1)
        self.assertEqual(result["evaluation"]["trend"][0]["change"], "RESOLVED")
        self.assertIn("evaluationHistory", get(child / "iteration.json"))
        with self.assertRaises(ValueError):
            x2x.execute(flow.profile, child.parent / "reused", from_assessment=path, recovery_strategy="再次尝试")

    def test_preflight_respects_verified_channels_and_rejects_conflicting_capabilities(self):
        flow, cfg = self.prepare("optimize")
        spec, = get(flow.cases)
        plan = evaluation.preflight(cfg["policy"], [spec], flow.profile.parent, single=False)
        self.assertEqual(plan["errorRoute"], "TEST")
        self.assertIn("missing native channel", plan["error"])
        adapter = flow.profile.parent / "provider.py"
        cfg["policy"]["evaluation"]["command"] = ["{python}", "{base}/provider.py"]
        capabilities = dict(protocol=evaluation.eval_handoff.PROTOCOL, diagnosticOnly=True, ready=True,
                            channels=["screenshot"], metrics=["pixelmatch.ratio", "changedPixelRatio"])
        for caps, error in [(capabilities, "receipt"),
                            (dict(capabilities, channels=["screenshot", "captureReceipt"],
                                  metricContractSha256="a" * 64), "metric contract"),
                            (dict(capabilities, channels=["screenshot", "captureReceipt"],
                                  unavailable={"changedPixelRatio": "missing library"}), "contradictory")]:
            adapter.write_text(f"import json\nprint(json.dumps({caps!r}))\n")
            plan = evaluation.preflight(cfg["policy"], [spec], flow.profile.parent)
            self.assertEqual(plan["errorRoute"], "ENVIRONMENT")
            self.assertIn(error, plan["error"])

    @unittest.skipUnless(REAL, "requires independent evaluator and local imaging libraries")
    def test_extra_top_level_media_cannot_replace_verified_single_observation(self):
        flow, cfg = self.prepare("optimize")
        probe = flow.profile.parent / "probe.py"
        probe.write_text(probe.read_text().replace("    if original:", """
    image.save("alternate.png")
    response["screenshot"] = dict(path="alternate.png",
                                  sha256=hashlib.sha256(Path("alternate.png").read_bytes()).hexdigest())
    if original:"""))
        put(flow.profile, cfg)
        result = x2x.execute(flow.profile, flow.out)
        self.assertEqual((result["status"], result.get("attempts")), ("PASS", 2), result)
        self.assertEqual(result["evaluation"]["trend"][0]["previous"], 1/4096)

    @unittest.skipUnless(REAL, "requires independent evaluator and local imaging libraries")
    def test_extra_goal_cannot_discharge_a_concurrent_independent_audit(self):
        flow, cfg = self.prepare("optimize")
        audit = flow.profile.parent / "audit.py"
        audit.write_text(audit.read_text().replace("findings = []", """
findings = [dict(id="CASE-1", reason="missing handler", findingId="handler")] if "attempt-01" in str(Path.cwd()) else []
"""))
        put(flow.profile, cfg)
        result = x2x.execute(flow.profile, flow.out)
        self.assertEqual(result["status"], "BLOCKED", result)
        self.assertIn("resolvedFindings", result["reason"])
        self.assertEqual(result["auditFindings"]["handler"]["status"], "OPEN")

    @unittest.skipUnless(REAL, "requires independent evaluator and local imaging libraries")
    def test_native_interruption_and_partial_measurements_retain_every_open_action(self):
        for missing in ("native", "unstable", "dom"):
            with self.subTest(missing=missing):
                flow, cfg = self.prepare("optimize")
                if missing == "dom":
                    cfg["policy"]["evaluation"]["goals"].append(
                        dict(caseId="CASE-1", metric="boundsMatchRatio", threshold=1))
                else:
                    cfg["policy"]["finalSamples"] = 2
                    probe = flow.profile.parent / "probe.py"
                    mutation = ('del response["observations"]["screenshot"]' if missing == "native"
                                else 'response["stable"] = False')
                    probe.write_text(probe.read_text().replace('print(json.dumps(response))', f"""
    if "sample-02" in str(Path.cwd()):
        {mutation}
print(json.dumps(response))"""))
                put(flow.profile, cfg)
                result = x2x.execute(flow.profile, flow.out)
                self.assertEqual(result["status"], "BLOCKED", result)
                summary = get(flow.out / "attempt-01/evaluation-summary.json")
                item, = summary["history"].values()
                self.assertTrue(item["unresolved"] and item["rejected"]["build"])
                pending = get(flow.out / "recovery.json")["pending"]
                self.assertEqual({p["route"] for p in pending if p["channel"] == "evaluation"},
                                 {"REPAIR_VISUAL", dict(native="REVIEW", unstable="COLLECT_TARGET",
                                                        dom="COLLECT_SOURCE")[missing]})


class GoalHistory(unittest.TestCase):
    def sample(self, value, *, code="original", build="app", index=1, count=1, baseline="source"):
        context = dict(targetCode=code, sampleIndex=index, requiredSamples=count)
        status = "FAIL" if value > 1 else "PASS"
        row = dict(id="region", selector={}, caseId="c", metric="maxDelta", required=True, status=status,
                   basisSha256=baseline, counts={}, value=value, direction="lower", minImprovement=2)
        issues = [] if status == "PASS" else [dict(row, route="IMPLEMENTATION", action="repair")]
        return dict(mode="optimize", caseId="c", status=status, targetBuild=build, targetRun=str(index),
                    planSha256="plan", context=context, rows=[row], issues=issues)

    def test_same_build_incomplete_or_reused_samples_cannot_close(self):
        a = self.sample(0, count=2)
        b = self.sample(0, count=2, index=2)
        self.assertEqual(evaluation.summarize([a, b])["status"], "PASS")
        for samples in ([a], [a, a], [a, dict(b, targetRun="1")], [a, dict(b, targetBuild="other")]):
            self.assertEqual(evaluation.summarize(samples)["route"], "REVIEW")
        mixed = evaluation.summarize([a, self.sample(10, count=2, index=2)])
        self.assertEqual(mixed["status"], "FAIL")
        self.assertEqual(mixed["trend"][0]["value"], 10)

    def test_incomplete_case_set_cannot_be_reported_as_a_complete_round(self):
        summary = evaluation.summarize([self.sample(0)], expected_cases=["c", "another"])
        self.assertEqual((summary["status"], summary["route"]), ("BLOCKED", "REVIEW"))
        self.assertEqual(summary["issues"][0]["caseId"], "another")

    def test_incomparable_measurement_and_false_repair_cannot_reset_history(self):
        first = evaluation.summarize([self.sample(6)])
        for change, current in (("INCOMPARABLE", self.sample(0, baseline="different")),
                                ("UNVERIFIED_REPAIR", self.sample(0, code="changed")),
                                ("UNVERIFIED_REPAIR", self.sample(0, build="rebuilt")),
                                ("STALLED", self.sample(5, code="changed", build="rebuilt")),
                                ("STALLED", self.sample(3))):
            blocked = evaluation.summarize([current], first)
            self.assertEqual(blocked["trend"][0]["change"], change)
            self.assertEqual(blocked["route"], "REVIEW")
            self.assertEqual(blocked["history"]["region"]["value"], 6)
        missing = evaluation.summarize([dict(self.sample(6), rows=[], status="BLOCKED",
                                           issues=[dict(route="TEST", status="BLOCKED")])], first)
        self.assertEqual(missing["history"], first["history"])
        improved = evaluation.summarize([self.sample(4, code="changed", build="new")], missing)
        self.assertEqual(improved["trend"][0]["change"], "IMPROVED")
        self.assertEqual(improved["route"], "IMPLEMENTATION")

    def test_return_to_pass_after_regression_requires_new_code_and_build(self):
        first = evaluation.summarize([self.sample(0)])
        second = evaluation.summarize([self.sample(4, code="B", build="B")], first)
        self.assertEqual(second["trend"][0]["change"], "REGRESSED")
        replay = evaluation.summarize([self.sample(0, code="B", build="B")], second)
        self.assertEqual(replay["route"], "REVIEW")
        resolved = evaluation.summarize([self.sample(0, code="C", build="C")], replay)
        self.assertEqual(resolved["trend"][0]["change"], "RESOLVED")
        self.assertEqual(resolved["status"], "PASS")

    def test_missing_warn_and_advisory_are_distinct_from_measured_failures(self):
        for source, expected in ((False, "SOURCE"), (True, "TEST")):
            self.assertEqual(feedback._route(dict(action="supplement", sourceValid=source)), expected)
        self.assertEqual(feedback._route(dict(action="review")), "REVIEW")
        failure = self.sample(3)
        advisory = evaluation.summarize([dict(failure, mode="advisory")])
        self.assertIsNone(advisory["route"])
        self.assertEqual(list(feedback.repairs(advisory)), [])
        self.assertEqual(advisory["status"], "FAIL")


    def test_older_failed_code_or_build_cannot_return_as_resolved(self):
        first = evaluation.summarize([self.sample(6)])
        second = evaluation.summarize([self.sample(4, code="B", build="B")], first)
        for current in (self.sample(0), self.sample(0, build="C"), self.sample(0, code="C")):
            retry = evaluation.summarize([current], second)
            self.assertEqual(retry["trend"][0]["change"], "UNVERIFIED_REPAIR")
            self.assertEqual(retry["route"], "REVIEW")

    def test_partial_sample_failure_survives_supplement_and_replay(self):
        failed = self.sample(6, count=2)
        missing = dict(self.sample(0, count=2, index=2), rows=[], status="BLOCKED",
                       issues=[dict(route="TEST", status="BLOCKED")])
        for group in ([failed], [failed, missing]):
            interrupted = evaluation.summarize(group)
            self.assertEqual(interrupted["status"], "BLOCKED")
            retried = evaluation.summarize([self.sample(0, count=2), self.sample(0, count=2, index=2)], interrupted)
            self.assertEqual(retried["route"], "REVIEW")
            self.assertEqual(retried["trend"][0]["change"], "UNVERIFIED_REPAIR")
