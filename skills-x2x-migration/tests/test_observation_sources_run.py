"""运行可信插件，核对独立通道的合并、止损、重试与交付复查。"""
import unittest

from test_detached import get, put
import test_run_evidence as single
import delivery_review


COLLECT = """
        assert "observationSources" not in request["case"] and "observationAgreement" not in request["case"]
        probes = request["collection"]["observationSources"]
        assert probes == {"app":["channel:logic"], "monitor":["behaviorEvidence"]}
        response["runId"] = run
        logic = response["observations"]["logic"]
        if mode in ("conflict", "wrong-input", "skipped") and not source:
            logic = "private value"
            if mode == "wrong-input":
                response["consumedInput"] = {"different": True}
            if mode == "skipped":
                response["skipped"] = True
        else:
            del response["observations"]["logic"]
        if mode == "different" and not source and ctx["caseId"] == "other":
            logic = "disagreement"
        response["observationRefs"] = {}
        for probe, values in [("app", {"channel:logic":logic}),
                              ("monitor", {"behaviorEvidence":response.pop("behaviorEvidence")})]:
            doc = dict(ctx, runId=run, probe=probe, values=values)
            if mode == "stale" and probe == "monitor":
                doc["verificationId"] = "earlier"
            file = Path(probe + ".json")
            file.write_text(json.dumps(doc))
            response["observationRefs"][probe] = dict(path=file.name, sha256=hashlib.sha256(file.read_bytes()).hexdigest())
"""
PROBE = single.PROBE.replace("print(json.dumps(response))", COLLECT + "print(json.dumps(response))").replace(
    'side + "-" + ctx["verificationId"]', 'side + ctx["caseId"] + ctx["verificationId"]')


class RunSources(unittest.TestCase):
    def execute(self, mode):
        flow = single.RunEvidence()
        self.addCleanup(flow.doCleanups)
        flow.setUp()
        self.out = flow.out
        (flow.profile.parent / "probe.py").write_text(PROBE)
        case = get(flow.cases)[0]
        case.update(observationSources={side: {"app": ["channel:logic"], "monitor": ["behaviorEvidence"]}
                                        for side in ("source", "target")},
                    observationAgreement=dict(group="amount", slots=["channel:logic", "behaviorEvidence"]))
        case["behaviorEvidence"] = dict(channels={"network": 0}, effects=[])
        cfg = get(flow.profile)
        for key in ("source.build", "target.build", "source.observe", "target.observe"):
            cfg["plugins"][key] = ["{python}", "{base}/probe.py", mode, *cfg["plugins"][key]]
        put(flow.profile, cfg)
        cases = [case]
        if mode == "different":
            cases.extend([dict(case, id="other"), dict(case, id="independent", stateId="other")])
        put(flow.cases, cases)
        return single.x2x.execute(flow.profile, flow.out)

    def test_repair_recollects_inputs_and_preserves_last_probe_for_review(self):
        result = self.execute("repair")
        self.assertEqual(result["status"], "PASS", result)
        self.assertEqual(result["attempts"], 2)
        self.assertEqual(delivery_review.run_report(self.out)["evidenceStatus"], "CURRENT")
        first, last = (self.out / f"attempt-{i:02d}/target/cases/CASE-1/monitor.json" for i in (1, 2))
        self.assertNotEqual(get(first)["runId"], get(last)["runId"])
        self.assertNotIn("behaviorEvidence", get(last.with_name("response.json")))
        first.write_text("{}")
        self.assertEqual(delivery_review.run_report(self.out)["evidenceStatus"], "CURRENT")
        last.write_text("{}")
        report = delivery_review.run_report(self.out)
        self.assertEqual(report["evidenceStatus"], "STALE")
        self.assertEqual(report["checklist"][0]["pathId"], "CASE-1")

    def test_conflict_is_review_without_repair_or_raw_values(self):
        result = self.execute("conflict")
        self.assertEqual((result["status"], result["route"]), ("BLOCKED", "REVIEW"), result)
        self.assertNotIn("private value", str(result))
        self.assertFalse((self.out / "attempt-02").exists())

    def test_same_conditions_with_different_measured_values_need_review(self):
        result = self.execute("different")
        self.assertEqual((result["status"], result["route"]), ("BLOCKED", "REVIEW"), result)
        self.assertIn("CASE-1", result["reason"])
        self.assertIn("other", result["reason"])
        self.assertEqual({i["caseId"] for i in result["issues"]}, {"CASE-1", "other"})
        self.assertEqual(result["scenarioRetrospect"]["current"]["blocked"], 2)
        self.assertEqual(result["scenarioRetrospect"]["current"]["untested"], 1)
        self.assertNotIn("disagreement", str(result))

    def test_mixed_input_or_skipped_execution_takes_precedence_over_probe_differences(self):
        for mode, route in (("wrong-input", "DATA"), ("skipped", "TEST")):
            with self.subTest(mode=mode):
                result = self.execute(mode)
                self.assertEqual((result["status"], result["route"]), ("BLOCKED", route), result)
                self.assertFalse((self.out / "attempt-02").exists())

    def test_stale_probe_blocks_before_generation(self):
        result = self.execute("stale")
        self.assertEqual((result["status"], result["route"]), ("BLOCKED", "TEST"), result)
        self.assertFalse((self.out / "attempt-01").exists())
