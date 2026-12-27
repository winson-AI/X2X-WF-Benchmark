"""场景区分度、断言依据和实际执行记录。"""
from copy import deepcopy
import json
from pathlib import Path
import sys
import unittest

from test_detached import get, put, sha
import test_slice_evidence

ENTRY = Path(__file__).resolve().parents[1] / "x2x-migration/x2x-migration-orchestrator"
sys.path.insert(0, str(ENTRY / "scripts"))
import case_quality
import evidence
import governance as gov
from governance import digest


class Quality(unittest.TestCase):
    def setUp(self):
        self.spec = dict(id="A", feature="price", actions=["read"], input={"v": 0},
                         channels=["logic"], expected={"logic": {"amount": None}})

    def check(self, *specs):
        endpoints = {s: dict(capabilities=["logic"]) for s in ("source", "target")}
        return evidence.preflight(list(specs), endpoints, ENTRY, single=True)

    def test_duplicate_diagnostic_keeps_all_cases_and_id_guard(self):
        a = self.spec
        cases = [a, dict(a, id="B"), dict(a, id="C")]
        before = deepcopy(cases)
        result = self.check(*cases)
        self.assertEqual(result["status"], "READY")
        self.assertEqual(result["caseWarnings"], [
            dict(caseId=i, relatedCaseId="A", reason="duplicate-case") for i in ("B", "C")])
        self.assertEqual(cases, before)
        with self.assertRaisesRegex(ValueError, "duplicate case"):
            self.check(a, a)

    def test_same_action_at_distinct_locations_or_with_independent_assets(self):
        a = self.spec
        for change in (dict(stateId="detail"), dict(feature="shipping"), dict(target="other"),
                       dict(testIds=["Other#test"]), dict(assets=[dict(path="recording")]),
                       dict(actions=["write"]), dict(expected={"logic": {"amount": 0}})):
            with self.subTest(change=change):
                self.assertEqual(self.check(a, dict(a, id="B", **change))["caseWarnings"], [])

    def test_boundaries_warn_only_for_matching_oracles(self):
        a = dict(self.spec, when=dict(path="v", op="eq", value=0), expected=dict(logic=False))
        b = dict(a, id="B", input={"v": False}, when=dict(path="v", op="eq", value=False))
        warning = dict(caseId="B", relatedCaseId="A", reason="same-assertions")
        self.assertEqual(self.check(a, b)["caseWarnings"], [warning])
        self.assertEqual(self.check(a, dict(b, expected=dict(logic=0)))["caseWarnings"], [])
        self.assertEqual(self.check(a, dict(b, stateId="edit"))["caseWarnings"], [])
        duplicate = dict(b, input=a["input"], when=a["when"])
        self.assertEqual(self.check(a, duplicate)["caseWarnings"][0]["reason"], "duplicate-case")

    def test_external_records_keep_replays_distinct(self):
        binding = dict(source="cart", fields={"v": "value"}, purpose="estimate")
        a = dict(self.spec, when=dict(path="v", op="exists"),
                 inputBinding=dict(binding, path="A.json", sha256="a"*64))
        b = dict(a, id="B", inputBinding=dict(binding, path="B.json", sha256="b"*64))
        self.assertEqual(list(case_quality.warnings([a, b])), [])
        b["input"] = {"v": 1}
        self.assertEqual(next(case_quality.warnings([a, b]))["reason"], "same-assertions")
        b["inputBinding"]["source"] = "invoice"
        self.assertEqual(list(case_quality.warnings([a, b])), [])

    def test_basis_is_optional_and_points_to_real_checks(self):
        for value in (0, False, None, "", [], {}):
            spec = dict(self.spec, expected={"logic": {"amount": value}})
            self.assertEqual(self.check(spec)["status"], "READY")
            for kind in ("test", "source", "source-run", "computed", "decision"):
                spec["assertionBasis"] = {"expected:logic": dict(kind=kind, ref="private-note")}
                report = self.check(spec)
                self.assertEqual(report["status"], "READY")
                self.assertNotIn("private-note", json.dumps(report))
        basis = dict(kind="source", ref="fn")
        for bad in ({}, {"assertion": basis}, {"expected:logic": dict(basis, ref=" ")},
                    {"expected:logic": dict(basis, kind="target")}, {"field:total": basis}):
            with self.subTest(bad=bad), self.assertRaises(ValueError):
                self.check(dict(self.spec, assertionBasis=bad))
        with self.assertRaisesRegex(ValueError, "empty assertion name"):
            self.check(dict(self.spec, expected={"logic": 0, " ": False}))

    def test_documented_basis_and_per_field_scope(self):
        guide = (ENTRY / "references/case-quality.md").read_text()
        item = json.loads(guide.split("```json\n")[1].split("```")[0])
        spec = dict(self.spec, **item)
        self.assertEqual(self.check(spec)["status"], "READY")
        with self.assertRaisesRegex(ValueError, "declared assertions"):
            evidence.preflight([spec], {}, ENTRY)
        spec["fieldChecks"] = {"amount": dict(source={"id":"fee"}, target={"id":"cost"}, expected=0)}
        spec["assertionBasis"]["field:amount"] = dict(kind="source-run", ref="probe#record")
        spec["behaviorEvidence"] = dict(channels={"order": 0}, effects=[])
        spec["assertionBasis"]["effect:order"] = dict(kind="decision", ref="no-submit")
        self.assertEqual(case_quality.output_refs(spec, True), {"field:amount", "effect:order", "expected:logic"})
        self.assertEqual(list(case_quality.issues(spec, single=True)), [])

    def test_skips_block_while_empty_operations_request_review(self):
        report = self.check(dict(self.spec, skipped=True))
        self.assertEqual(report["status"], "GAPS")
        self.assertEqual(report["issues"][0]["reason"], "skipped-case")
        for action in (None, " ", {}, []):
            result = self.check(dict(self.spec, actions=["inspect", action]))
            self.assertEqual(result["status"], "READY")
            self.assertEqual(result["caseWarnings"], [
                dict(caseId="A", field="actions[1]", reason="empty-action")])
        for actions in ([], [0, False, {"reset": True}, ["read", None], {"status": "skipped"}]):
            result = self.check(dict(self.spec, actions=actions))
            self.assertEqual(result["status"], "READY")
            self.assertEqual(result["caseWarnings"], [])

    def test_execution_metadata_is_separate_from_business_data(self):
        flags = [dict(skip=True), dict(skipped=True), dict(status=" SkIPPED "), dict(executed=False),
                 dict(blocked="offline"), dict(status="BLOCKED"), dict(ok=False)]
        for flag in flags:
            with self.subTest(flag=flag), self.assertRaises(ValueError):
                case_quality.observation(self.spec, flag)
            case_quality.observation(self.spec, dict(observations=flag, executed=True))
        case_quality.observation(self.spec, dict(skip=0, skipped=False, blocked=None,
                                                 status="refunded", consumedInput={"blocked": True}))

    def test_negative_execution_state_is_distinct_from_a_media_difference(self):
        for flag in (dict(executed=0), dict(skipped=1), dict(status=" fail "), dict(status="Failed"),
                     dict(status="error")):
            with self.subTest(flag=flag), self.assertRaises(ValueError):
                case_quality.completed(dict(ok=True, **flag))
        case_quality.completed(dict(status="FAIL", evidence="frame"), verdict=True)
        with self.assertRaisesRegex(ValueError, "skipped"):
            case_quality.completed(dict(status="PASS", skipped=True), verdict=True)

    def test_approval_rejects_contradictions_at_each_level(self):
        check = dict(executed=True, exitCode=0)
        row = dict(status="PASS")
        result = dict(acceptanceResults=[row], checks=[check])
        case_quality.approval(result)
        for entry in (check, row, result):
            entry["skip"] = True
            with self.assertRaisesRegex(ValueError, "skipped"):
                case_quality.approval(result)
            del entry["skip"]
        check["exitCode"] = False
        with self.assertRaisesRegex(ValueError, "exit code"):
            case_quality.approval(result)

    def test_evidence_distinguishes_execution_flags_from_named_measurements(self):
        for proof in ({"status": "PASS"}, {"ok": 1}, {"executed": "yes"}, ["true"], " FAIL ",
                      {"t": [True, False]}, {"samples": []}, [0, 1], ["pending", "  {{id}}"]):
            with self.subTest(proof=proof), self.assertRaisesRegex(ValueError, "trigger"):
                case_quality.observation(self.spec, dict(triggered=True, triggerEvidence=proof))
        for proof in ({"durationsMs": [0, 2, 1]}, {"status": "PASS", "differences": 0},
                      [{"payload": {"status": "refunded"}}], {"response": {"status": 200}}):
            with self.subTest(proof=proof):
                case_quality.observation(self.spec, dict(triggered=True, triggerEvidence=proof))

    def test_claimed_trigger_needs_a_record_and_duplicate_inputs_must_agree(self):
        for invalid in (True, {}, [], [{"ok": True}], {"source": " "}, None):
            with self.assertRaisesRegex(ValueError, "trigger"):
                case_quality.observation(self.spec, dict(triggered=True, triggerEvidence=invalid))
        with self.assertRaisesRegex(ValueError, "trigger"):
            case_quality.observation(self.spec, dict(triggered=True))
        record = dict(triggered=True, triggerEvidence={"call": "compute", "index": 0},
                      inputSha256=digest(self.spec["input"]))
        case_quality.observation(self.spec, record)
        with self.assertRaisesRegex(ValueError, "input"):
            case_quality.observation(self.spec, dict(record, inputSha256=digest({"v": False})))


class SliceQuality(unittest.TestCase):
    def setUp(self):
        self.flow = test_slice_evidence.SliceEvidence()
        self.addCleanup(self.flow.doCleanups)
        self.flow.setUp()

    def test_inferred_assertion_cannot_be_frozen(self):
        def configure(plan, probe):
            item = dict(kind="inferred", ref="private-note")
            plan["paths"][0]["assertionBasis"] = dict(assertion=item)
            put(self.flow.root / "plan.json", plan)
            reason = self.flow.env.control("init", code=2)
            self.assertIn("unverified-assertion", reason)
            self.assertNotIn("private-note", reason)
            self.assertFalse(self.flow.state.exists())
            item["kind"] = "source"

        self.flow.freeze(configure=configure)

    def test_skipped_facet_report_or_observation_cannot_approve(self):
        root = self.flow.root
        state = dict(revision=1, planSha256="plan", contractSha256="contract")
        facets = dict(telemetry=dict(event="open", count=1, skipped=True))
        path = dict(id="visit", kind="test", target="ui", acceptanceId="activity",
                    acceptanceCheckId="start", facets=facets)
        check = dict(id="run", kind="test", target="ui", executed=True, exitCode=0,
                     acceptanceIds=["activity"], acceptanceCheckIds=["start"])
        log = root / "visit.log"
        log.write_text("open")
        row = dict(actual=facets, checkId="run", evidence=dict(path=log.name, sha256=sha(log)))
        report = dict(state, paths=dict(visit=row))

        def verify():
            put(root / "observations-r1.json", report)
            gov.verify_observations(dict(paths=[path]), state, root, [check], ["activity"])

        verify()
        for entry in (report, row):
            entry["skipped"] = True
            with self.assertRaisesRegex(ValueError, "skipped"):
                verify()
            del entry["skipped"]

    def test_valid_xml_does_not_override_a_skipped_or_stale_receipt(self):
        root = self.flow.root
        log, xml = root / "test.log", root / "test.xml"
        log.write_text("test")
        xml.write_text('<testsuite tests="1"><testcase classname="Flow" name="open"/></testsuite>')
        check = dict(executed=True, exitCode=0, kind="test", target="ui", acceptanceIds=["page"],
                     acceptanceCheckIds=["start"], logPath=log.name, logSha256=sha(log))
        path = dict(id="open", kind="test", target="ui", acceptanceId="page",
                    acceptanceCheckId="start", testIds=["Flow#open"])
        receipt = dict(check=check, revision=1, reports={xml.name: sha(xml)})

        def verify(**details):
            put(root / "test.log.junit.json", dict(receipt, **details))
            gov.verify_tests(dict(paths=[path]), dict(revision=1), root, [check], ["page"])

        verify()
        for change in (dict(executed=False), dict(skipped=True), dict(revision=True)):
            with self.subTest(change=change), self.assertRaises(ValueError):
                verify(**change)

    def test_loaded_plan_rechecks_unresolved_declarations_even_without_probe_input(self):
        root = self.flow.root
        plan = dict(paths=[dict(id="total", acceptanceId="sum", assertion="result")])
        check = dict(acceptanceIds=["sum"])
        passed = dict(acceptanceResults=[dict(acceptanceId="sum", status="PASS")])
        for extra, reason in [(dict(skip=True), "skipped-case"),
                              (dict(assertionBasis={"assertion": dict(kind="inferred", ref="rule")}),
                               "unverified-assertion"),
                              (dict(buildGroups={"target": "app"}), "frozen input")]:
            with self.subTest(reason=reason):
                candidate = dict(paths=[dict(plan["paths"][0], **extra)])
                put(root / "input.json", candidate)
                state = dict(planSha256=gov.snapshot(root, root / "input.json"))
                with self.assertRaisesRegex(ValueError, reason):
                    evidence.prepare(root, state, check, root / "log")
                with self.assertRaisesRegex(ValueError, reason):
                    evidence.verify_paths(root, state, candidate, passed, ["sum"])
                self.assertNotIn("usedObservations", state)

    def test_skipped_observation_keeps_path_pending_without_repair_cost(self):
        def configure(plan, probe):
            plan["paths"][1]["assertionBasis"] = dict(behaviorEvidence=dict(kind="test", ref="probe#total"))
            probe.write_text(probe.read_text().replace('Path(request["output"])',
                'rows["B"]["target"]["skipped"] = (root / "skip").exists()\nPath(request["output"])'))
            for path in plan["paths"]:
                path["assets"][0]["sha256"] = sha(probe)

        self.flow.freeze(configure=configure)
        skipped = self.flow.root / "skip"
        skipped.touch()
        ready = self.flow.request(repaired=True)
        self.flow.check(ready, 2)
        req = get(self.flow.root / f"runs/{ready['revision']}.log.request.json")
        self.assertNotIn("probe#total", json.dumps(req))
        self.assertEqual(self.flow.verify(ready)["result"], "WORK_READY")
        [pending] = get(self.flow.state)["pendingReplays"]
        self.assertEqual((pending["pathId"], pending["route"], pending["attempts"]), ("B", "TEST", 0))
        skipped.unlink()
        ready = self.flow.request(repaired=True)
        self.flow.check(ready, 0)
        self.assertEqual(self.flow.verify(ready)["result"], "FINAL_READY")
