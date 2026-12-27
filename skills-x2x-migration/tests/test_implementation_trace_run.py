"""单次运行在候选代码发生改变后重新计算目标实现位置。"""
from pathlib import Path
import tempfile
import unittest

from projects import prepare
from test_detached import get, put, sha
from test_run_evidence import x2x


ANALYZE = """
import json
from pathlib import Path
import subprocess
import sys
import hashlib

req = json.load(sys.stdin)
result = json.loads(subprocess.check_output(sys.argv[2:], input=json.dumps(req).encode()))
src = Path(req["target"]) / "price.js"
digest = hashlib.sha256(src.read_bytes()).hexdigest()
ref = dict(path=src.name, symbol="payable", lineStart=1,
           lineEnd=len(src.read_bytes().splitlines()), traceId="calc", sha256=digest,
           snippetSha256=digest if sys.argv[1] == "valid" else "0"*64)
result["targets"] = [ref]
print(json.dumps(result))
"""


class RunTrace(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        root = Path(tmp.name).resolve()
        base = prepare("price", root / "project")
        self.profile = base / "profile.json"
        self.out = root / "run"
        (base / "analyze.py").write_text(ANALYZE)
        inventory = base / "facts.json"
        put(inventory, dict(facts=[dict(id="limit", file="price.py", line=2,
                                        kind="logic", symbol="max", required=True,
                                        sha256=sha(base / "source/price.py"))]))
        self.cfg = get(self.profile)
        self.cfg["sourceCoverage"] = dict(files=["price.py"], inventories=[
            dict(path=inventory.name, sha256=sha(inventory))])
        self.cases = base / "docs/cases.json"
        rows = get(self.cases)
        rows[0].update(factRefs=["limit"], implementationTrace=[dict(
            factRef="limit", targetRef="calc", inputPath="coupon", outputRef="expected:logic")])
        put(self.cases, rows)

    def execute(self, mode):
        cmd = self.cfg["plugins"]["target.analyze"]
        self.cfg["plugins"]["target.analyze"] = ["{python}", "{base}/analyze.py", mode, *cmd]
        put(self.profile, self.cfg)
        return x2x.execute(self.profile, self.out)

    def test_audit_receives_only_current_trace_and_observation_receives_no_declarations(self):
        result = self.execute("valid")
        self.assertEqual(result["status"], "PASS", result)
        first = self.out / "attempt-01"
        second = self.out / "attempt-02"
        current = second / "implementation-trace.json"
        self.assertEqual(get(second / "audit/request.json")["implementationTrace"], str(current))
        trace = get(current)
        self.assertEqual(trace["pathsByFile"], {"price.js": ["CASE-1"]})
        self.assertEqual(trace["links"][0]["source"]["line"], 2)
        self.assertEqual(trace["links"][0]["implementation"]["sha256"], sha(self.out / "target/price.js"))
        self.assertNotEqual(get(first / current.name)["links"], trace["links"])
        for stage in ("baseline/source", "attempt-02/target"):
            obs = get(self.out / stage / "cases/CASE-1/request.json")
            self.assertNotIn("implementationTrace", obs["case"])

    def test_wrong_location_blocks_before_audit(self):
        result = self.execute("wrong")
        self.assertEqual(result["status"], "BLOCKED", result)
        self.assertIn("implementation snippet", result["reason"])
        self.assertFalse((self.out / "attempt-01/audit").exists())

    def test_owner_cannot_borrow_another_case_fact(self):
        rows = get(self.cases)
        rows[1]["factRefs"] = rows[0].pop("factRefs")
        put(self.cases, rows)
        with self.assertRaisesRegex(ValueError, "unassigned trace fact"):
            self.execute("valid")
        self.assertFalse((self.out / "baseline").exists())

    def test_temporary_analysis_edits_cannot_become_delivery_evidence(self):
        base = self.profile.parent
        (base / "analyze.py").write_text(ANALYZE.replace("digest = hashlib", """
if "attempt-02" in Path.cwd().parts:
    src.write_bytes(src.read_bytes() + b"// annotated for review")
digest = hashlib"""))
        audit = base / "audit.py"
        audit.write_text(audit.read_text() + """
file = Path(req["target"]) / "price.js"
file.write_bytes(file.read_bytes().removesuffix(b"// annotated for review"))
""")
        result = self.execute("valid")
        self.assertEqual(result["status"], "BLOCKED", result)
        self.assertIn("trace differs from generated implementation", result["reason"])
        self.assertFalse((self.out / "attempt-02/audit").exists())
