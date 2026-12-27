"""Exercise the reports in actual repairs and installed slice verification."""
from pathlib import Path
import unittest

import test_run_scenarios
import test_slice_evidence
from test_detached import get
from test_run_evidence import x2x
import assessment


class RuntimeInventoryRun(unittest.TestCase):
    def test_repair_and_pre_audit_reports_never_claim_verification(self):
        flow = test_run_scenarios.RunScenarios()
        self.addCleanup(flow.doCleanups)
        flow.setUp()
        flow.configure("repair", behavior=True)
        result = x2x.execute(flow.profile, flow.out)
        self.assertEqual((result["status"], result["attempts"]), ("PASS", 2))
        review = get(flow.out / "attempt-02/audit/request.json")["runtimeCoverage"]
        for path in (flow.out / "attempt-01/runtime-coverage.json", Path(review)):
            self.assertNotIn("verified", get(path)["inventory"]["counts"])
        final = get(flow.out / result["runtimeCoverage"])
        self.assertEqual(final["inventory"]["counts"], {"verified": 2, "matched": 2})
        self.assertEqual(final["summary"]["verifiedActions"], 1)

    def test_slice_reports_unmapped_controls_without_affecting_acceptance(self):
        flow = test_slice_evidence.SliceEvidence()
        self.addCleanup(flow.doCleanups)
        flow.setUp()
        flow.freeze()
        request = flow.request(repaired=True)
        flow.check(request, 0)
        self.assertEqual(flow.verify(request)["result"], "FINAL_READY")
        report = get(flow.root / f"runtime-coverage-r{request['revision']}.json")
        self.assertEqual(report["summary"]["declaredActions"], 0)
        self.assertEqual(report["inventory"]["counts"], {"unmapped": 2})
        self.assertEqual({(e["caseId"], e["side"]) for e in report["inventory"]["entries"]},
                         {("A", "source"), ("A", "target")})
        flow.env.control("recover")
        reviewed = assessment.slices(flow.env.profile)
        candidate, = reviewed["scope"]["reviewCandidates"]
        self.assertEqual(candidate["pathId"], "A")
        self.assertEqual(candidate["sliceId"], "calculate")
        self.assertEqual(len(candidate["observations"]), 2)
        self.assertIn("runtime-coverage", reviewed["projectDelivery"]["reasons"])
