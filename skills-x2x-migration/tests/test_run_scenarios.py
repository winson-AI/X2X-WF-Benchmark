"""真实插件执行中验证输入绑定、字段重算和跨状态诊断隔离。"""
import json
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch

from projects import prepare
from test_detached import get, put, sha
from test_run_evidence import ENTRY, x2x


PROBE = """
import json, sys, subprocess, hashlib
from pathlib import Path

mode = sys.argv[1]
req = json.load(sys.stdin)
side, stage = req["role"].split(".")
source = side == "source"
code = Path(req[side]) / ("price.py" if source else "price.js")
original = not source and code.read_bytes() == (Path(__file__).parent / "target/price.js").read_bytes()
reply = json.loads(subprocess.check_output(sys.argv[2:],input=json.dumps(req).encode()))
if stage == "build":
    reply["buildSha256"] = hashlib.sha256(code.read_bytes()).hexdigest()
    if source and mode == "relink":
        sample = Path(__file__).parent / "sample.json"
        sample.symlink_to(sample.rename(sample.parent.parent / "copy.json"))
else:
    ctx = req["evidenceContext"]
    binding = dict(ctx, runId=side + ctx["verificationId"])
    if not source and mode == "tamper":
        (Path(__file__).parent / "sample.json").write_text("{}")
    value = str(reply["observations"]["logic"])
    if (original and mode == "repair") or (source and mode == "wrong-source"):
        value = "incorrect"
    before = dict(id="pay", clickable=True, text="starting")
    reply["beforeTree"] = before
    reply["fieldValues"] = {"amount": "spoofed" if not source and mode == "mismatch" else value}
    reply["observations"]["tree"] = dict(id="pay", clickable=True, text=value)
    if mode == "offscreen":
        reply["observations"]["tree"] = dict(id="other", clickable=True, children=[
            dict(reply["observations"]["tree"], bounds=[60, 10, 90, 20])])
    reply["fieldContext"] = binding
    if req["collection"]["channels"]:
        trigger = dict(triggerId="tap", runId=binding["runId"])
        reply["behaviorEvidence"] = dict(binding, triggerId="tap", triggerAt=1, events=[],
            channels={"retry":dict(enabled=True, start=0, end=2, source="test")},
            navigation=[dict(trigger,seq=1,target="receipt",params={"id":1},anchors=["title"])])
        stamp = hashlib.sha256(json.dumps(before, sort_keys=True, separators=(",", ":")).encode()).hexdigest()
        reply["actionTrace"] = [dict(trigger, verificationId=binding["verificationId"], type="click",
                                     factRef="pay",target="pay", treeSha256=stamp)]
        reply["actions"] = [dict(type="click", target="pay", factRef="pay")]
    if mode == "stale":
        reply["fieldContext"] = dict(binding, verificationId="stale")
    if mode == "mixed":
        reply["runId"] = "different"
if mode == "duplicate" and stage == "observe":
    print(json.dumps(reply).replace('"text": "starting"', '"text": "wrong", "text": "starting"'))
    sys.exit()
print(json.dumps(reply))
"""


class RunScenarios(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        root = Path(temp.name).resolve()
        base = self.base = prepare("price", root / "project")
        (base / "scenario.py").write_text(PROBE)
        self.out = root / "result"
        self.profile = base / "profile.json"
        self.cfg = get(self.profile)
        self.cases = base / "docs/cases.json"
        c = self.case = get(self.cases)[0]
        sample = base / "sample.json"
        origin = dict(source="cart", purpose="pay")
        put(sample, dict(origin, caseId=c["id"], data=dict(c["input"], private="never-project")))
        c["inputBinding"] = dict(origin, path=sample.name, sha256=sha(sample),
                                 fields={k:k for k in c["input"]})
        c["when"] = dict(path="coupon", op="gt", value=0)
        c["channels"].append("tree")
        c["fieldChecks"] = dict(amount=dict(source={"id":"pay"}, target={"id":"pay"},
                                             expected="1150", before="starting"))
        for side in ("source", "target"):
            self.cfg[side]["capabilities"].append("tree")

    def configure(self, mode="valid", behavior=False):
        if behavior:
            fact = dict(id="pay", file="price.py", sha256=sha(self.base / "source/price.py"),
                        symbol="payable", line=1, kind="interaction", receiver="pay", action="click")
            facts = self.base / "facts.json"
            put(facts, dict(facts=[fact]))
            self.cfg["sourceCoverage"] = dict(files=["price.py"], inventories=[
                dict(path=facts.name, sha256=sha(facts))])
            self.case.update(factRefs=["pay"], actions=[dict(type="click", target="pay", factRef="pay")],
                behaviorEvidence=dict(channels={"retry":0}, effects=[],
                                      navigation=[dict(target="receipt", params={"id":1}, anchors=["title"])]))
        for side in ("source", "target"):
            for step in ("build", "observe"):
                key = side + "." + step
                self.cfg["plugins"][key] = ["{python}", "{base}/scenario.py", mode, *self.cfg["plugins"][key]]
        put(self.cases, [self.case])
        put(self.profile, self.cfg)

    def test_preflight_reports_multiple_gaps_without_running_tools(self):
        self.cfg["source"]["fieldCapabilities"] = dict(beforeTree=False)
        self.cfg["target"]["fieldCapabilities"] = dict(attributes=["id"], probes=[])
        self.configure(behavior=True)
        for mode in ("preflight", "check"):
            result = subprocess.run([sys.executable, "-B", str(ENTRY / "scripts/x2x.py"), mode, str(self.profile)],
                                    capture_output=True, text=True, timeout=10)
            self.assertEqual(result.returncode, 2, result.stderr)
            doc = json.loads(result.stdout)
            report = doc.get("preflight", doc)
            self.assertEqual(report["status"], "GAPS")
            self.assertEqual({x["capability"] for x in report["issues"]}, {"attributes","beforeTree","probes"})
            self.assertNotIn("never-project", result.stdout)
        self.assertEqual(x2x.execute(self.profile, self.out)["status"], "BLOCKED")
        self.assertFalse((self.out / "baseline").exists())

    def test_preflight_detects_missing_case_channel(self):
        self.case["channels"].remove("tree")
        self.configure()
        result = subprocess.run([sys.executable, "-B", str(ENTRY / "scripts/x2x.py"), "preflight",
                                 str(self.profile)], capture_output=True, text=True, timeout=10)
        self.assertEqual(result.returncode, 2)
        self.assertEqual(json.loads(result.stdout)["issues"][0]["field"], "tree")

    def test_preflight_detects_a_missing_logic_assertion_despite_field_checks(self):
        del self.case["expected"]["logic"]
        self.configure()
        report = x2x.evidence.preflight([self.case], self.cfg, self.base, single=True)
        self.assertIn(dict(caseId=self.case["id"], field="logic", reason="missing-assertion"),
                      report["issues"])
        self.assertEqual(report["status"], "GAPS")

    def test_interaction_viewport_also_scopes_non_ui_field_measurement(self):
        self.case["interactionCoverage"] = dict(viewport=dict(width=50, height=50))
        self.configure("offscreen")
        result = x2x.execute(self.profile, self.out)
        self.assertEqual((result["status"], result["route"]), ("BLOCKED", "TEST"))
        self.assertEqual(result["issues"][0]["kind"], "missing-field")
        self.assertFalse((self.out / "attempt-01").exists())

    def test_duplicate_field_in_raw_observation_is_not_silently_overwritten(self):
        self.configure("duplicate")
        result = x2x.execute(self.profile, self.out)
        self.assertEqual(result["status"], "BLOCKED", result)
        self.assertIn("duplicate JSON key", result["reason"])

    def test_before_and_after_fields_without_business_probe(self):
        self.configure()
        result = x2x.execute(self.profile, self.out)
        self.assertEqual(result["status"], "PASS", result)
        report = get(self.out / "preflight.json")
        self.assertEqual(report["samples"][0]["binding"]["sha256"], sha(self.base / "sample.json"))
        self.assertEqual(report["suggestions"][0]["path"], "coupon")
        for path in ("baseline/source", "attempt-01/target"):
            request = get(self.out / path / "cases/CASE-1/request.json")
            self.assertFalse(set(request["case"]) & {"expected","inputBinding","fieldChecks","when"})
            self.assertNotIn("starting", json.dumps(request["collection"]))
            self.assertTrue(request["collection"]["beforeTree"])
            self.assertEqual(get(self.out / path / "verification/CASE-1/fields.json")["status"], "PASS")

    def check_stale_context(self, behavior):
        self.configure("stale", behavior)
        result = x2x.execute(self.profile, self.out)
        self.assertEqual(result["status"], "BLOCKED", result)
        self.assertIn("stale field context", result["reason"])

    def test_stale_field_context(self):
        self.check_stale_context(False)

    def test_mixed_field_and_behavior_identities(self):
        self.check_stale_context(True)

    def test_mixed_identity_blocks_even_without_a_field_oracle(self):
        del self.case["fieldChecks"]
        self.configure("mixed", behavior=True)
        result = x2x.execute(self.profile, self.out)
        self.assertEqual(result["status"], "BLOCKED", result)
        self.assertIn("mixed execution IDs", result["reason"])

    def test_unavailable_diagnostic_file_does_not_replace_or_block_audit(self):
        self.configure("repair", behavior=True)
        with patch.object(x2x, "write_report", return_value=None):
            result = x2x.execute(self.profile, self.out)
        self.assertEqual((result["status"], result["attempts"]), ("PASS", 2))
        self.assertNotIn("runtimeCoverage", result)
        self.assertTrue((self.out / "attempt-02/audit/response.json").is_file())
        self.assertIn("fields", [g["channel"] for g in get(self.out / "attempt-01/gaps.json")])

    def test_target_mismatch_repairs_before_verifying_actions_and_edges(self):
        self.configure("repair", behavior=True)
        result = x2x.execute(self.profile, self.out)
        self.assertEqual(result["status"], "PASS", result)
        failed = self.out / "attempt-01"
        self.assertIn("fields", [g["channel"] for g in get(failed / "gaps.json")])
        self.assertEqual(get(failed / "runtime-coverage.json")["summary"]["verifiedEdges"], 0)
        report = get(self.out / result["runtimeCoverage"])
        self.assertEqual(report["summary"]["verifiedEdges"], 1)
        self.assertEqual(report["summary"]["verifiedActions"], 1)
        self.assertEqual(get(self.out / "attempt-02/replays.json"), {})
        review = get(self.out / "attempt-02/audit/request.json")["runtimeCoverage"]
        self.assertEqual(get(Path(review))["summary"]["verifiedEdges"], 0)

    def test_conflict_blocks_instead_of_spending_an_attempt(self):
        self.configure("mismatch")
        result = x2x.execute(self.profile, self.out)
        self.assertEqual((result["status"], result["route"]), ("BLOCKED", "TEST"))
        self.assertFalse((self.out / "attempt-02").exists())

    def test_wrong_source_stops_before_generation(self):
        self.configure("wrong-source")
        result = x2x.execute(self.profile, self.out)
        self.assertEqual(result["route"], "SOURCE")
        self.assertFalse((self.out / "attempt-01").exists())

    def test_mutated_external_input_invalidates_the_run(self):
        self.configure("tamper")
        result = x2x.execute(self.profile, self.out)
        self.assertEqual(result["status"], "BLOCKED")
        self.assertIn("frozen input changed", result["reason"])

    def test_replacing_a_sample_with_a_symlink_to_the_same_bytes_blocks_generation(self):
        self.configure("relink")
        result = x2x.execute(self.profile, self.out)
        self.assertEqual(result["status"], "BLOCKED", result)
        self.assertIn("symlink", result["reason"])
        self.assertEqual(sha(self.base / "sample.json"), self.case["inputBinding"]["sha256"])
        self.assertFalse((self.out / "attempt-01").exists())

    def test_change_before_first_attempt_preserves_original_blocker(self):
        self.configure(behavior=True)
        freeze = x2x.openspec

        def change_after_design(*args):
            spec = freeze(*args)
            put(self.base / "sample.json", {})
            return spec

        with patch.object(x2x, "openspec", change_after_design):
            result = x2x.execute(self.profile, self.out)
        self.assertEqual(result["status"], "BLOCKED")
        self.assertIn("frozen input changed", result["reason"])
        self.assertFalse((self.out / "attempt-01/generate").exists())
        self.assertEqual(get(self.out / result["runtimeCoverage"])["summary"]["verifiedActions"], 0)
