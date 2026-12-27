"""已执行的独立审计沿原用例复测，规格或范围问题退回重新分析。"""
import unittest

import test_run_evidence
from test_detached import get
import governance as gov


class RunAudit(unittest.TestCase):
    def test_adapter_receives_case_and_pending_finding_for_fresh_audit(self):
        flow = test_run_evidence.RunEvidence()
        self.addCleanup(flow.doCleanups)
        flow.setUp()
        (flow.profile.parent / "audit.py").write_text("""
import json, sys
req = json.load(sys.stdin)
pending = req.get("openFindings", [])
reply = dict(ok=True, reviewed=list(req["mapping"]), auditor="reviewer",
             evidence="checked upper and lower bounds", findings=[])
if pending:
    reply["resolvedFindings"] = [dict(id=pending[0]["id"], status="PASS", cause="boundary dropped",
        repairedBy="writer", repair="restore bound", evidence="checked formula in exported function")]
else:
    reply["findings"].append(dict(id="CASE-1", reason="upper bound missing", category="PATH"))
print(json.dumps(reply))
""")
        result = flow.execute("zero")
        self.assertEqual(result["status"], "PASS", result)
        self.assertEqual(result["attempts"], 2)
        gap, = get(flow.out / "attempt-01/gaps.json")
        fid = gap["findingId"]
        self.assertEqual(gap["remediation"], "REPAIR_BEHAVIOR")
        self.assertEqual(get(flow.out / "attempt-01/audit-findings.json")[fid]["status"], "OPEN")
        request = get(flow.out / "attempt-02/audit/request.json")
        self.assertEqual(request["openFindings"][0]["id"], fid)
        closure = result["auditFindings"][fid]["closure"]
        self.assertEqual(closure["retest"]["inputSha256"], gap["inputSha256"])
        self.assertEqual(closure["retest"]["observationSha256"], gov.digest(request["observations"]["CASE-1"]))

    def test_new_scope_or_missing_baseline_prevents_blind_implementation(self):
        for category, action, expected in (("SCOPE", "REANALYZE", "NEEDS_REPLAN"),
                                            ("SOURCE", "COLLECT_SOURCE", "BLOCKED")):
            flow = test_run_evidence.RunEvidence()
            self.addCleanup(flow.doCleanups)
            flow.setUp()
            path = flow.profile.parent / "audit.py"
            path.write_text(path.read_text().replace("findings = []",
                            f"findings = [dict(id='CASE-1', reason='missing entry', category='{category}')]"))
            result = flow.execute("zero")
            self.assertEqual(result["status"], expected, result)
            self.assertEqual(result["gaps"][0]["remediation"], action)
            self.assertFalse((flow.out / "attempt-02").exists())
