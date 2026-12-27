"""独立工程中复核单次预检、正式采集与断言隔离。"""
import json
from pathlib import Path
import tempfile
import unittest

from projects import prepare
from test_detached import get, put
from test_run_evidence import x2x


class RunQuality(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        root = Path(tmp.name).resolve()
        base = prepare("price", root / "project")
        self.output = root / "output"
        self.profile = base / "profile.json"
        self.path = base / "docs/cases.json"
        self.case = get(self.path)[0]
        self.case["assertionBasis"] = {"expected:logic": dict(kind="computed", ref="private-rule")}

    def test_duplicate_is_a_warning_and_both_cases_remain_mandatory(self):
        put(self.path, [self.case, dict(self.case, id="other")])
        result = x2x.execute(self.profile, self.output)
        self.assertEqual(result["status"], "PASS", result)
        self.assertEqual(result["caseCount"], 2)
        report = get(self.output / "preflight.json")
        self.assertEqual(report["caseWarnings"], [
            dict(caseId="other", relatedCaseId=self.case["id"], reason="duplicate-case")])
        self.assertNotIn("private-rule", json.dumps(report))
        for case in get(self.output / "test-design.json")["cases"]:
            self.assertEqual(case["assertionBasis"], self.case["assertionBasis"])
            for folder in ("baseline/source", "attempt-01/target"):
                request = get(self.output / folder / "cases" / case["id"] / "request.json")
                self.assertNotIn("private-rule", json.dumps(request))
                self.assertNotIn("assertionBasis", request["case"])

    def test_inferred_expectation_stops_before_collection(self):
        self.case["assertionBasis"]["expected:logic"]["kind"] = "inferred"
        put(self.path, [self.case])
        result = x2x.execute(self.profile, self.output)
        self.assertEqual((result["status"], result["route"]), ("BLOCKED", "REVIEW"))
        self.assertEqual(result["issues"][0]["reason"], "unverified-assertion")
        self.assertNotIn("private-rule", json.dumps(result))
        self.assertFalse((self.output / "baseline").exists())

    def test_preparation_build_and_run_reject_empty_execution_records(self):
        put(self.path, [self.case])
        cfg = get(self.profile)
        for stage in ("prepare", "build", "run"):
            with self.subTest(stage=stage):
                role = "source." + stage
                hooks = dict(cfg["plugins"])
                hooks[role] = ["{python}", "-c", """print('{"ok":true,"evidence":{"ok":true}}')"""]
                put(self.profile, dict(cfg, plugins=hooks))
                result = x2x.execute(self.profile, self.output / stage)
                self.assertEqual(result["status"], "BLOCKED", result)
                self.assertIn(role + " lacks execution evidence", result["reason"])

    def test_preparation_must_run_and_stage_flags_cannot_replace_evidence(self):
        put(self.path, [self.case])
        cfg = get(self.profile)
        for index, (role, receipt) in enumerate((
                ("source.prepare", dict(executed=False, evidence="invoked setup")),
                ("source.prepare", dict(skipped=True, evidence="invoked setup")),
                ("source.build", dict(evidence={"status": "FAIL", "executed": False})),
                ("source.run", dict(evidence=" PASS ")))):
            with self.subTest(role=role, receipt=receipt):
                hooks = dict(cfg["plugins"])
                hooks[role] = ["{python}", "-c", "print(%r)" % json.dumps(dict(ok=True, **receipt))]
                put(self.profile, dict(cfg, plugins=hooks))
                folder = self.output / str(index)
                result = x2x.execute(self.profile, folder)
                self.assertEqual(result["status"], "BLOCKED", result)
                self.assertFalse((folder / "attempt-01").exists())

    def test_audit_cannot_pass_with_a_boolean_verdict_as_its_only_proof(self):
        put(self.path, [self.case])
        audit = self.profile.parent / "audit.py"
        audit.write_text("""import json,sys
req = json.load(sys.stdin)
print(json.dumps(dict(ok=True, reviewed=list(req["mapping"]), findings=[], evidence=True)))
""")
        result = x2x.execute(self.profile, self.output)
        self.assertEqual(result["status"], "BLOCKED", result)
        self.assertIn("audit", result["reason"])

    def test_skip_cannot_approve_an_otherwise_matching_observation(self):
        put(self.path, [self.case])
        hook = self.profile.parent / "source_hook.py"
        hook.write_text(hook.read_text().replace("out.update(id=", "out.update(status='skipped', id="))
        result = x2x.execute(self.profile, self.output)
        self.assertEqual((result["status"], result["route"]), ("BLOCKED", "TEST"))
        self.assertIn("skipped", result["reason"])
        self.assertFalse((self.output / "attempt-01").exists())

    def test_compare_cannot_claim_success_without_execution(self):
        put(self.path, [self.case])
        cfg = get(self.profile)
        (self.profile.parent / "compare.py").write_text(
            'import json\nprint(json.dumps(dict(ok=True, executed=False, comparable=True, '
            'evidence="placeholder", decisions=[])))\n')
        cfg["plugins"]["compare"] = ["{python}", "{base}/compare.py"]
        put(self.profile, cfg)
        result = x2x.execute(self.profile, self.output)
        self.assertEqual((result["status"], result["route"]), ("BLOCKED", "TEST"))
        self.assertIn("did not complete", result["reason"])
        self.assertFalse((self.output / "attempt-01/audit").exists())
