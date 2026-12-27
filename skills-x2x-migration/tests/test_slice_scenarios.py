"""从独立安装目录检验外部样本、原始字段、回执和分片复测。"""
import json
from pathlib import Path
import subprocess
import sys
import unittest

import test_slice_evidence
from test_detached import get, put, sha


# Add the initial tree and build record to the existing probe's control observation.
FIELDS = """
for side, row in rows["A"].items():
    target_side = side == "target"
    if not (target_side and (root / "missing_build").exists()):
        row["build"] = store(side + ".A.build", (target if target_side else source).read_bytes())
    initial = dict(id="total", clickable=target_side and (root / "wrong_initial").exists())
    row["beforeTree"] = store(side + ".before.json", json.dumps(initial).encode())
    path = root / row["tree"]["path"]
    tree = json.loads(path.read_bytes())
    if not target_side and (root / "source_conflict").exists():
        tree["clickable"] = False
        row["tree"] = store("source.conflict.json", json.dumps(tree).encode())
    claim = tree["clickable"]
    if target_side and (root / "claim_conflict").exists():
        claim = not claim
    row["fieldValues"] = {"active": claim}
"""


class SliceScenarios(unittest.TestCase):
    def setUp(self):
        self.flow = test_slice_evidence.SliceEvidence()
        self.addCleanup(self.flow.doCleanups)
        self.flow.setUp()
        self.root = self.flow.root
        self.sample = self.root / "samples/inspect.json"
        origin = dict(source="commands", purpose="inspect")
        put(self.sample, dict(origin, caseId="A", data={"commands": ["inspect"]}))
        self.binding = dict(origin, path="samples/inspect.json", sha256=sha(self.sample),
                            fields={"action": "commands.0"})

    def configure(self, plan, probe):
        case = plan["paths"][0]
        # Isolate field verdicts from the independently tested interaction verdicts.
        del case["interactionCoverage"]
        case["inputBinding"] = self.binding
        case["when"] = dict(path="action", op="eq", value="inspect")
        case["fieldChecks"] = dict(active=dict(source={"id": "total"}, target={"id": "total"},
                                               attribute="clickable", before=False, expected=True))
        setup, output, save = probe.read_text().partition('Path(request["output"])')
        self.assertTrue(output)
        probe.write_text(setup + FIELDS + output + save)
        case["assets"][0]["sha256"] = sha(probe)

    def test_preflight_and_freeze_check_business_branch(self):
        def inspect(plan, probe):
            self.configure(plan, probe)
            path = self.root / "plan.json"
            put(path, plan)
            env = self.flow.env
            report = env.call("preflight", env.profile, "--plan", path)
            self.assertEqual(report["status"], "READY")
            self.assertEqual(report["samples"][0]["binding"]["sha256"], sha(self.sample))
            self.assertEqual(report["suggestions"][0]["path"], "action")
            self.assertFalse(self.flow.state.exists())
            invalid = get(path)
            invalid["paths"][0]["when"]["value"] = "submit"
            put(path, invalid)
            self.assertIn("does not satisfy when", env.control("init", code=2))
            self.assertFalse(self.flow.state.exists())

        self.flow.freeze(configure=inspect)

    def test_wrong_provenance_blocks_init(self):
        def mismatch(plan, probe):
            self.configure(plan, probe)
            path = self.root / "plan.json"
            put(path, plan)
            invalid = get(path)
            invalid["paths"][0]["inputBinding"]["source"] = "other"
            put(path, invalid)
            self.assertIn("external input identity mismatch", self.flow.env.control("init", code=2))
            self.assertFalse(self.flow.state.exists())

        self.flow.freeze(configure=mismatch)

    def test_explicit_missing_media_channels_block_preflight_and_freeze(self):
        def inspect(plan, probe):
            env = self.flow.env
            path = self.root / "plan.json"
            plan["paths"][1]["behaviorEvidence"]["capture"] = True
            put(path, plan)
            cfg = get(env.profile)
            cfg["source"]["capabilities"] = ["logic"]
            put(env.profile, cfg)
            proc = subprocess.run([sys.executable, "-B", str(env.scripts / "x2x.py"),
                                   "preflight", env.profile, "--plan", path],
                                  capture_output=True, text=True, timeout=10)
            self.assertEqual(proc.returncode, 2, proc.stderr)
            report = json.loads(proc.stdout)
            self.assertEqual(report["status"], "GAPS")
            self.assertEqual({(i["side"], i["caseId"], i["field"]) for i in report["issues"]},
                             {("source", "A", "tree"), ("source", "B", "tree"),
                              ("source", "B", "screenshot")})
            self.assertIn("observation capability gaps", env.control("init", code=2))
            self.assertFalse(self.flow.state.exists())
            del cfg["source"]["capabilities"]
            put(env.profile, cfg)
            del plan["paths"][1]["behaviorEvidence"]["capture"]

        self.flow.freeze(configure=inspect)

    def test_diagnostic_never_replaces_the_authoritative_result(self):
        self.flow.freeze()
        ready = self.flow.request(repaired=True)
        self.flow.check(ready, 0)
        name = f"runtime-coverage-r{ready['revision']}"
        result = Path(ready["resultPath"]).rename(self.root / (name + ".json"))
        original = sha(result)
        outcome = self.flow.env.control("verify-current", "--result", result)
        self.assertEqual(outcome["result"], "FINAL_READY")
        self.assertEqual(get(self.flow.state)["records"][-1], original)
        self.assertEqual(sha(result), original)
        [report] = self.root.glob(name + "-*.json")
        self.assertEqual(get(report)["scope"], "diagnostic")

    def test_slice_recomputes_navigation_from_original_arrivals(self):
        def navigate(plan, probe):
            route = dict(target="summary", params={"amount":15}, anchors=["label"])
            plan["paths"][1]["behaviorEvidence"]["navigation"] = [route]
            script = probe.read_text().replace("triggerAt=1,", "triggerAt=1, navigation=[dict("
                + repr(route) + ", runId=run, triggerId='compute', seq=1)],")
            probe.write_text(script)
            plan["paths"][1]["assets"][0]["sha256"] = sha(probe)

        self.flow.freeze(configure=navigate)
        ready = self.flow.request(repaired=True)
        self.flow.check(ready, 0)
        self.assertEqual(self.flow.verify(ready)["result"], "FINAL_READY")
        report = get(self.root / f"runtime-coverage-r{ready['revision']}.json")
        self.assertEqual(report["summary"]["verifiedEdges"], 1)
        self.assertEqual(report["navigation"][0]["target"], "summary")
        self.assertEqual(report["navigation"][0]["caseId"], "B")

    def test_cannot_change_sample_before_dispatch_or_after_measurement(self):
        self.flow.freeze(configure=self.configure)
        original = self.sample.read_bytes()
        ready = self.flow.request(repaired=False)
        self.flow.check(ready, 1)
        self.assertEqual(self.flow.verify(ready)["result"], "WORK_READY")
        self.sample.write_bytes(original + b" ")
        self.assertIn("external input digest mismatch", self.flow.env.control("resume", code=2))
        self.assertIn("external input digest mismatch", self.flow.env.control("request-validation", code=2))
        self.sample.write_bytes(original)
        ready = self.flow.request(repaired=True)
        raw = get(self.flow.check(ready, 0))
        self.sample.write_bytes(original + b" ")
        self.assertIn("external input digest mismatch", self.flow.verify(ready, code=2))
        self.sample.write_bytes(original)
        for field in ("tree", "beforeTree", "build"):
            path = self.root / raw["A"]["target"][field]["path"]
            data = path.read_bytes()
            path.write_bytes(data + b" ")
            self.assertIn("unresolved observation", self.flow.verify(ready, code=2))
            path.write_bytes(data)
        self.assertEqual(self.flow.verify(ready)["result"], "FINAL_READY")

    def test_routes_and_replay_without_oracle_leakage(self):
        self.flow.freeze(configure=self.configure, attempts=7)
        tokens = set()
        for fault, route in (("wrong_initial", "DATA"), ("missing_build", "TEST"),
                             ("claim_conflict", "TEST"), ("source_conflict", "SOURCE"),
                             (None, "IMPLEMENTATION"), (None, None)):
            with self.subTest(fault=fault, route=route):
                if fault:
                    (self.root / fault).touch()
                ready = self.flow.request(repaired=route != "IMPLEMENTATION")
                code = 1 if route == "IMPLEMENTATION" else 2 if route else 0
                self.flow.check(ready, code)
                request = get(self.root / f"runs/{ready['revision']}.log.request.json")
                self.assertNotIn(request["verificationId"], tokens)
                tokens.add(request["verificationId"])
                case = next(item for item in request["paths"] if item["caseId"] == "A")
                self.assertEqual(case["input"], {"action": "inspect"})
                self.assertTrue(case["beforeTree"])
                self.assertEqual(set(case["fieldChecks"]), {"source", "target"})
                for name in ("inputBinding", "when", "expected", "before"):
                    self.assertNotIn(f'"{name}"', json.dumps(case))
                outcome = self.flow.verify(ready)["result"]
                self.assertEqual(outcome, "WORK_READY" if route else "FINAL_READY")
                pending = get(self.flow.state)["pendingReplays"]
                self.assertEqual([(p["pathId"], p["route"], p["attempts"]) for p in pending],
                                 [("A", route, int(route == "IMPLEMENTATION"))] if route else [])
                if fault:
                    (self.root / fault).unlink()
