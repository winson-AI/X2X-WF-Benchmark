"""同轮交付、实现追踪、独立断言和复盘共用真实的单次执行入口。"""
from pathlib import Path
import unittest
from unittest.mock import patch

from test_detached import get, put, sha
import test_browser
import test_source_integration
from test_run_evidence import x2x


WRAPPER = """
import hashlib
import json
from pathlib import Path
import subprocess
import sys

req = json.load(sys.stdin)
side, stage = req["role"].split(".")
mode = sys.argv[1]
reply = json.loads(subprocess.check_output(sys.argv[2:], input=json.dumps(req).encode()))
code = Path(req[side]) / ("price.py" if side == "source" else "price.js")
data = code.read_bytes()
stamp = hashlib.sha256(data).hexdigest()
if stage == "build":
    groups = req["buildGroups"]
    Path("product").write_bytes(data)
    reply["builds"] = {"order": dict(path="product", sha256=stamp)}
    if "delivery" in groups:
        other = data + b"\\n"
        Path("module").write_bytes(other)
        reply["builds"]["delivery"] = dict(path="module", sha256=hashlib.sha256(other).hexdigest())
    if mode == "bad-file":
        Path("product").write_bytes(b"stale")
elif stage == "run" and mode == "wrong-run":
    reply["builds"] = {}
elif stage == "run" and mode == "wrong-digest":
    reply["buildSha256"] = "0"*64
elif stage == "observe":
    assert "implementationTrace" not in req["case"] and "assertionBasis" not in req["case"]
    ctx = req["evidenceContext"]
    if req["case"]["buildGroups"][side] == "delivery":
        stamp = hashlib.sha256(data + b"\\n").hexdigest()
    run = ctx["verificationId"] + req["case"]["id"]
    reply["buildContext"] = dict(ctx, runId=run, buildSha256=stamp if mode != "wrong" else "0"*64)
elif stage == "analyze":
    reply["targets"] = [dict(path="price.js", symbol="payable", traceId="calculate",
                             lineStart=1, lineEnd=len(data.splitlines()),
                             sha256=stamp, snippetSha256=stamp)]
print(json.dumps(reply))
"""


class RunBuilds(unittest.TestCase):
    def setUp(self):
        p = self.p = test_source_integration.SourceEntry()
        self.addCleanup(p.doCleanups)
        p.setUp()
        (p.project / "wrapper.py").write_text(WRAPPER)
        cases = get(p.cases)
        for case in cases:
            case["buildGroups"] = {"source": "order", "target": "order"}
            case["assertionBasis"] = {"expected:logic": dict(kind="source", ref="price.py#payable")}
        cases[1]["factRefs"] = ["rule"]
        cases[1]["implementationTrace"] = [dict(factRef="rule", targetRef="calculate",
                                                 inputPath="coupon", outputRef="expected:logic")]
        put(p.cases, cases)
        self.out = p.root / "actual"

    def execute(self, mode):
        cfg = get(self.p.profile)
        for key in ("source.build", "target.build", "source.run", "source.observe", "target.observe", "target.analyze"):
            cfg["plugins"][key] = ["{python}", "{base}/wrapper.py", mode, *cfg["plugins"][key]]
        put(self.p.profile, cfg)
        return x2x.execute(self.p.profile, self.out)

    def test_rebuild_replaces_target_only_and_audit_sees_verified_product(self):
        result = self.execute("correct")
        self.assertEqual(result["status"], "PASS", result)
        self.assertEqual(result["attempts"], 2)
        audit = get(self.out / "attempt-02/audit/request.json")
        trace = get(Path(audit["implementationTrace"]))
        self.assertEqual(trace["pathsByFile"]["price.js"], ["CASE-2"])
        target = audit["builds"]["target"]["order"]
        self.assertEqual(target["sha256"], sha(self.out / "target/price.js"))
        self.assertEqual(target["sha256"], sha(Path(target["path"])))
        self.assertNotEqual(target["sha256"], sha(self.out / "attempt-01/target/build/product"))
        self.assertEqual(audit["builds"]["source"]["order"]["sha256"], sha(self.out / "source/price.py"))
        history = result["scenarioRetrospect"]["history"]
        self.assertEqual(history["effectiveRounds"], 1)
        self.assertGreater(history["failedThenPassed"], 0)

    def test_mismatching_observation_rejected_before_repair(self):
        result = self.execute("wrong")
        self.assertEqual((result["status"], result["route"]), ("BLOCKED", "TEST"))
        self.assertIn("stale observed build", result["reason"])
        self.assertFalse((self.out / "attempt-01").exists())

    def test_multiple_products_select_distinct_measurements_on_one_side(self):
        cases = get(self.p.cases)
        cases[-1]["buildGroups"]["target"] = "delivery"
        put(self.p.cases, cases)
        self.change_audit("builds=req['builds']")
        result = self.execute("correct")
        self.assertEqual(result["status"], "PASS", result)
        builds = get(self.out / "attempt-02/audit/request.json")["builds"]
        self.assertEqual(set(builds["source"]), {"order"})
        self.assertNotEqual(builds["target"]["order"]["sha256"], builds["target"]["delivery"]["sha256"])

    def test_declared_build_must_be_real(self):
        result = self.execute("bad-file")
        self.assertEqual((result["status"], result["route"]), ("BLOCKED", "TEST"))
        self.assertIn("invalid raw evidence", result["reason"])

    def test_running_manifest_cannot_contradict_build(self):
        result = self.execute("wrong-run")
        self.assertEqual(result["status"], "BLOCKED", result)
        self.assertIn("running builds differ", result["reason"])

    def test_single_product_launch_digest_must_match(self):
        result = self.execute("wrong-digest")
        self.assertEqual(result["status"], "BLOCKED", result)
        self.assertIn("running build differs", result["reason"])

    def change_audit(self, fields):
        path = self.p.project / "audit.py"
        path.write_text(path.read_text().replace("dict(ok=True,reviewed=", "dict(ok=True," + fields + ",reviewed="))

    def test_skipped_audit_is_not_a_pass(self):
        self.change_audit("executed=False,status='SKIPPED'")
        result = self.execute("correct")
        self.assertEqual(result["status"], "BLOCKED", result)
        self.assertIn("skipped", result["reason"])
        self.assertEqual(result["scenarioRetrospect"]["current"]["passed"], 0)

    def test_auditor_cannot_substitute_another_group(self):
        self.change_audit("builds={'target':req['builds']['source']}")
        result = self.execute("correct")
        self.assertEqual(result["status"], "BLOCKED", result)
        self.assertIn("audited builds differ", result["reason"])

    def test_failed_audit_cannot_pass_with_empty_findings(self):
        self.change_audit("status='FAIL'")
        result = self.execute("correct")
        self.assertEqual(result["status"], "BLOCKED", result)
        self.assertEqual(result["scenarioRetrospect"]["current"]["passed"], 0)

    def test_failed_audit_with_scoped_findings_returns_to_review(self):
        self.change_audit("status='FAIL'")
        audit = self.p.project / "audit.py"
        audit.write_text(audit.read_text().replace("findings=findings",
                         "findings=[dict(id='CASE-2', reason='unreviewed branch')]"))
        result = self.execute("correct")
        self.assertEqual(result["status"], "NEEDS_REPLAN", result)
        self.assertEqual(result["gaps"][0]["route"], "REVIEW")


class BrowserGroups(unittest.TestCase):
    def setUp(self):
        f = self.fixture = test_browser.BrowserTests()
        self.addCleanup(f.doCleanups)
        f.setUp()
        f.policy["mode"] = "computer-use"
        del f.hooks["browser.fallback"]
        path = f.config.parent / "docs/cases.json"
        cases = get(path)
        cases[0]["buildGroups"] = {"source": "app", "target": "app"}
        put(path, cases)
        for side in ("source", "target"):
            f.hooks[side + ".build"] = ["{python}", "-c", """
import hashlib, json, sys
from pathlib import Path
req = json.load(sys.stdin)
side = req["role"].split(".")[0]
data = (Path(req[side]) / "index.html").read_bytes()
Path("site").write_bytes(data)
ref = dict(path="site", sha256=hashlib.sha256(data).hexdigest())
print(json.dumps(dict(ok=True, evidence="preview", builds=dict(app=ref))))
"""]

    def execute(self, **faults):
        f = self.fixture

        def collect(request, timeout):
            ctx, case = request["evidenceContext"], request["case"]
            side = ctx["side"]
            job = dict(job="example", id=case["id"], side=side, entry="index.html",
                       viewport=f.cfg["policy"]["viewport"], channels=case["channels"],
                       evidenceContext=ctx, collection=request["collection"])
            payload = dict(job=job["job"], id=case["id"], actions=case["actions"], stable=True,
                           consumedInput=case["input"], viewport=job["viewport"],
                           frames=dict(before=test_browser.PNG, after=test_browser.PNG),
                           dom=dict(before="1", after="3"), assets=dict(icon="plus.svg"),
                           observations=dict(logic=3, interaction=[1, 2, 3], tree=["button"], components=["count"]),
                           buildContext=dict(ctx, runId=side))
            payload.update(faults)
            files = {"plus.svg": Path(request[side]) / "plus.svg"}
            return test_browser.browser_bridge.collect(payload, job, files, Path(request["output"]))

        with patch.object(test_browser.browser_bridge, "capture", collect):
            return f.execute()

    def test_host_can_bind_build_without_field_or_behavior_probes(self):
        result = self.execute(triggered=True, triggerEvidence={"call": "tap"})
        self.assertEqual(result["status"], "PASS", result)
        response = get(self.fixture.out / "baseline/source/cases/count/response.json")
        self.assertEqual(response["buildContext"]["runId"], "source")
        self.assertEqual(response["triggerEvidence"], {"call": "tap"})

    def test_host_preserves_invalid_execution_signals(self):
        for key, value in (("skipped", True), ("executed", False), ("triggered", False),
                           ("inputSha256", "wrong"), ("buildSha256", "wrong")):
            with self.subTest(key=key):
                self.fixture.out = self.fixture.base / key
                result = self.execute(**{key: value})
                self.assertEqual(result["status"], "BLOCKED", result)
                self.assertFalse((self.fixture.out / "attempt-01").exists())

    def test_comparable_media_difference_still_routes_to_repair(self):
        f = self.fixture
        f.cfg["maxAttempts"] = 1
        f.hooks["compare"] = ["{python}", "-c", """
import json,sys
req=json.load(sys.stdin)
decisions = [dict(id="count", channel=channel, status="FAIL", evidence="visual difference")
             for channel in ("screenshot", "after")]
print(json.dumps(dict(ok=True, comparable=True, status="FAIL", evidence="comparison", decisions=decisions,
                      verificationId=req["verificationId"], captures=req["captures"])))
"""]
        result = self.execute()
        self.assertEqual(result["status"], "NEEDS_REPLAN", result)
        self.assertEqual({item["route"] for item in result["gaps"]}, {"IMPLEMENTATION"})
        self.assertEqual(result["scenarioRetrospect"]["current"]["failed"], 1)
