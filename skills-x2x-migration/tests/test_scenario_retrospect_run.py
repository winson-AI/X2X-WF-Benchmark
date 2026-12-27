"""通过临时项目核验单次运行的场景统计。"""
import json
import unittest

import test_run_evidence
from test_detached import get, put
from test_run_evidence import x2x


class RunHistory(unittest.TestCase):
    def setUp(self):
        self.run_case = test_run_evidence.RunEvidence()
        self.addCleanup(self.run_case.doCleanups)
        self.run_case.setUp()

    def test_local_repair_with_fresh_build(self):
        result = self.run_case.execute("repair")
        self.assertEqual(result["status"], "PASS")
        report = result["scenarioRetrospect"]
        self.assertEqual(report["history"]["firstPassRate"], 0)
        self.assertEqual(report["history"]["failedThenPassed"], 1)
        self.assertEqual(report["history"]["effectiveRounds"], 1)
        self.assertEqual(report["current"]["passed"], 1)
        self.assertNotIn("network", json.dumps(report))

    def test_source_conflict_cannot_count_as_business_failure(self):
        result = self.run_case.execute("source-conflict")
        report = result["scenarioRetrospect"]
        self.assertEqual(report["history"]["firstTested"], 0)
        self.assertEqual(report["history"]["causes"], {"SOURCE": 1})
        self.assertEqual(report["current"]["blocked"], 1)

    def test_stale_receipt_does_not_earn_repair_credit(self):
        result = self.run_case.execute("reused")
        report = result["scenarioRetrospect"]
        self.assertEqual(report["history"]["firstTested"], 1)
        self.assertEqual(report["history"]["failedThenPassed"], 0)
        self.assertEqual(report["current"]["blocked"], 1)

    def test_preflight_attributes_each_case_once(self):
        project = self.run_case
        cases = get(project.cases)
        cases[0]["assertionBasis"] = {"expected:logic": dict(kind="inferred", ref="review")}
        cases[1]["skipped"] = True
        put(project.cases, cases)
        result = x2x.execute(project.profile, project.out)
        self.assertEqual(result["route"], "REVIEW")
        report = result["scenarioRetrospect"]
        self.assertEqual(report["history"]["causes"], {"REVIEW": 1, "TEST": 1})
        self.assertEqual(report["current"]["untested"], 1)
        self.assertEqual(report["history"]["firstTested"], 0)

    def test_incomparable_sample_does_not_blame_other_cases(self):
        project = self.run_case
        hook = project.profile.parent / "source_hook.py"
        hook.write_text(hook.read_text().replace(
            "consumedInput=args", "consumedInput={} if c['id']=='CASE-2' else args"))
        result = x2x.execute(project.profile, project.out)
        self.assertEqual((result["status"], result["route"]), ("BLOCKED", "DATA"))
        report = result["scenarioRetrospect"]
        self.assertEqual(report["history"]["causes"], {"DATA": 1})
        self.assertEqual([s["current"] for s in report["scenarios"]], ["UNTESTED", "BLOCKED", "UNTESTED"])
        self.assertIsNone(report["history"]["firstPassRate"])

    def test_only_conflicting_source_cases_are_blocked(self):
        project = self.run_case
        cases = get(project.cases)
        for case in cases[1:]:
            case["expected"]["logic"] += 1
        put(project.cases, cases)
        result = x2x.execute(project.profile, project.out)
        self.assertEqual(result["sourceConflicts"], ["CASE-2", "CASE-3"])
        report = result["scenarioRetrospect"]
        self.assertEqual(report["history"]["causes"], {"SOURCE": 2})
        self.assertEqual(report["current"]["untested"], 1)
        self.assertEqual(report["history"]["firstTested"], 0)
