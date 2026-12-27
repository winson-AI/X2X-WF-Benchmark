"""核对源码事实、目标片段及冻结路径的归属。"""
import hashlib
from pathlib import Path
import sys
import tempfile
from types import SimpleNamespace
import unittest

import test_slice_evidence
from test_detached import get, put, sha

ENTRY = Path(__file__).resolve().parents[1] / "x2x-migration/x2x-migration-orchestrator"
sys.path.insert(0, str(ENTRY / "scripts"))
import implementation_trace as trace
from validate_migration_artifacts import ledger_entries


def target(file, symbol, name="sum", start=1, end=1):
    data = b"".join(file.read_bytes().splitlines(keepends=True)[start-1:end])
    return dict(traceId=name, path=file.name, sha256=sha(file), symbol=symbol,
                lineStart=start, lineEnd=end, snippetSha256=hashlib.sha256(data).hexdigest())


class Trace(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name).resolve()
        self.file = self.root / "production.txt"
        self.file.write_bytes(b"def sumAll(x):\r\n    return sum(x)\r\n")
        self.location = target(self.file, "sum", start=2, end=2)
        self.coverage = dict(facts=[dict(id=f, file="logic", line=1) for f in ("price", "base")],
                             sources={"logic": "a"*64}, mappings={"price": ["writer"], "base": ["writer"]})
        self.task = dict(id="writer", acceptanceId="cart", writeFiles=[self.file.name])
        self.edge = dict(taskId="writer", targetRef="sum", factRef="price",
                         inputPath="payload.price", outputRef="field:amount")
        self.spec = dict(id="P", acceptanceId="cart", acceptanceCheckId="read", target="cli",
                         input={"payload": {"price": 0}}, fieldChecks={"amount": {}},
                         implementationTrace=[self.edge])

    def links(self):
        return trace.declarations([self.spec], self.coverage, [self.task])

    def report(self, *locations, tests=()):
        return trace.report(self.root, self.links(), self.coverage,
                            {"cart": list(locations)}, {"writer": self.task["writeFiles"]}, test_files=tests)

    def test_union_of_locations_and_shared_code(self):
        self.spec["implementationTrace"].extend([dict(self.edge, factRef="base"),
                                                 dict(self.edge, targetRef="outer")])
        outer = target(self.file, "sumAll", name="outer")
        data = self.report(self.location, outer)
        self.assertEqual(len(data["links"]), 3)
        self.assertEqual(data["unlinked"], [])
        self.assertEqual(data["pathsByFile"], {self.file.name: ["P"]})
        self.assertNotIn("payload", data["links"][0])
        self.assertNotIn("status", data)

    def test_unmapped_fact_does_not_derive_coverage(self):
        data = self.report(self.location)
        self.assertEqual(data["unlinked"], [dict(factRef="base", owner="writer")])
        self.spec.pop("implementationTrace")
        self.assertEqual(len(self.report()["unlinked"]), 2)

    def test_check_whole_file_exact_range_digest_and_symbol(self):
        trace.location(self.root, self.location)
        for updates in (dict(symbol="sumAll"), dict(symbol="su"), dict(symbol=""),
                        dict(lineStart=True), dict(lineEnd=3), dict(lineStart=0),
                        dict(path="../production.txt"), dict(snippetSha256="b"*64)):
            with self.subTest(updates=updates), self.assertRaises(ValueError):
                trace.location(self.root, dict(self.location, **updates))
        self.file.write_bytes(b"x\r\n    return sum(x)\r\n")
        with self.assertRaisesRegex(ValueError, "changed implementation file"):
            trace.location(self.root, self.location)

    def test_missing_ambiguous_and_unowned_target(self):
        for items in ([], [self.location, self.location]):
            with self.assertRaisesRegex(ValueError, "trace target"):
                self.report(*items)
        with self.assertRaisesRegex(ValueError, "test asset"):
            self.report(self.location, tests=[self.file.name])
        self.task["writeFiles"] = []
        with self.assertRaisesRegex(ValueError, "outside declared"):
            self.report(self.location)

    def test_read_only_reuse_requires_frozen_file_and_task_evidence(self):
        self.edge["reuse"] = dict(path=self.file.name, sha256=sha(self.file))
        with self.assertRaisesRegex(ValueError, "reuse evidence"):
            self.report(self.location)
        self.task["reuseEvidence"] = "existing production rule"
        with self.assertRaisesRegex(ValueError, "read-only"):
            self.report(self.location)
        self.task["writeFiles"] = []
        self.report(self.location)
        ctx = SimpleNamespace(target=self.root, root=self.root / ".control", adapter="generic")
        plan = dict(tasks=[self.task], paths=[self.spec])
        trace.validate_plan(ctx, plan, self.coverage)
        self.edge["reuse"]["sha256"] = "b"*64
        with self.assertRaisesRegex(ValueError, "invalid reuse file"):
            trace.validate_plan(ctx, plan, self.coverage)
        with self.assertRaisesRegex(ValueError, "changed reused"):
            self.report(self.location)

    def test_orphaned_link_or_unfrozen_flow_is_rejected(self):
        for edits in (dict(taskId="another"), dict(factRef="unknown"),
                      dict(inputPath="payload.coupon"), dict(outputRef="field:missing"),
                      dict(outputRef="effect:absent"), dict(outputRef="expected:logic"),
                      dict(outputRef=""), dict(inputPath=None), dict(extra=True)):
            self.spec["implementationTrace"] = [dict(self.edge, **edits)]
            with self.subTest(edits=edits), self.assertRaises(ValueError):
                self.links()
        self.spec["implementationTrace"] = [self.edge, self.edge]
        with self.assertRaisesRegex(ValueError, "duplicate"):
            self.links()
        self.spec["implementationTrace"] = [self.edge]
        self.spec["acceptanceId"] = "other"
        with self.assertRaisesRegex(ValueError, "another acceptance"):
            self.links()

    def test_null_absent_and_zero_observations_are_addressable(self):
        self.spec["behaviorEvidence"] = {"channels": {"order": 0}}
        self.edge["outputRef"] = "effect:order"
        self.spec["input"]["payload"]["price"] = None
        self.links()
        del self.spec["input"]["payload"]["price"]
        self.spec["when"] = {"path": "payload.price", "op": "missing"}
        self.links()

    def test_ledger_compatibility_and_strict_declared_spans(self):
        ctx = SimpleNamespace(target=self.root, root=self.root / ".control")
        model = {"ownerByAcceptance": {"price": "batch"}}
        row = dict(acceptanceId="price", sliceId="batch", status="implemented",
                   targets=[dict(path=self.file.name, symbol="service.sum", sha256=sha(self.file))])
        ledger = dict(artifactKind="implementation_ledger", entries=[row])
        ledger_entries(ctx, model, ledger)
        row["targets"] = [dict(self.location, symbol="missing")]
        with self.assertRaisesRegex(ValueError, "symbol"):
            ledger_entries(ctx, model, ledger)
        row["targets"] = [self.location, self.location]
        with self.assertRaisesRegex(ValueError, "duplicate trace"):
            ledger_entries(ctx, model, ledger)

    def test_mobile_projection_is_read_only(self):
        path = self.root / "implementation_ledger.json"
        put(path, dict(behaviorMappings=[dict(behaviorId="rule", coveredAcceptanceIds=["sum"],
                                              dataFlowMappings=[dict(dataFlowId="flow")])]))
        stamp = sha(path)
        state = dict(revision=3, coverageSha256=None, planSha256="p", contractSha256="c")
        trace.checkpoint(self.root, self.root, dict(paths=[], tasks=[]), state, ["sum"], mobile=True)
        self.assertNotIn("implementationTraceSha256", state)
        report = get(self.root / "implementation-trace-r4.json")
        self.assertEqual(report["behaviorFlows"][0]["dataFlowId"], "flow")
        self.assertEqual(sha(path), stamp)


class SliceTrace(unittest.TestCase):
    def setUp(self):
        flow = self.flow = test_slice_evidence.SliceEvidence()
        self.addCleanup(flow.doCleanups)
        flow.setUp()
        env = self.env = flow.env
        self.root = flow.root
        inventory = env.profile.parent / "facts.json"
        fact = dict(id="total", kind="logic", file=env.src.name, line=1,
                    symbol="sum", required=True, sha256=env.original)
        put(inventory, dict(facts=[fact]))
        env.cfg["sourceCoverage"] = dict(files=[env.src.name], inventories=[
            dict(path=inventory.name, sha256=sha(inventory))])
        put(env.profile, env.cfg)

        def configure(plan, probe):
            task = plan["tasks"][0]
            task["factRefs"] = ["total"]
            plan["paths"][1]["implementationTrace"] = [
                dict(taskId=task["id"], targetRef="sum", factRef="total",
                     inputPath="action", outputRef="effect:result")]

        flow.freeze(configure=configure)
        app = env.target / "total.js"
        app.write_text("console.log(15);\n")
        self.location = target(app, "console.log")
        self.ledger = self.root / "implementation_ledger.json"

    def update(self, **edits):
        entry = dict(acceptanceId="sum", sliceId="calculate", status="implemented",
                     targets=[dict(self.location, **edits)])
        put(self.ledger, dict(artifactKind="implementation_ledger", entries=[entry]))

    def test_frozen_target_id_and_recheck_after_real_verification(self):
        self.update(traceId="wrong")
        self.assertIn("missing trace target", self.env.control("request-validation", code=2))
        self.update(symbol="absent")
        self.assertIn("unresolved implementation", self.env.control("request-validation", code=2))
        self.update()
        ready = self.env.control("request-validation")
        self.flow.check(ready, 0)
        report = get(self.root / f"implementation-trace-r{ready['revision']}.json")
        self.assertEqual(report["pathsByFile"], {"total.js": ["B"]})
        self.assertEqual(report["links"][0]["outputRef"], "effect:result")
        self.update(symbol="log")
        self.assertIn("trace changed during validation", self.flow.verify(ready, code=2))
        self.update()
        self.assertEqual(self.flow.verify(ready)["result"], "FINAL_READY")
        final = self.env.control("request-final-validation")
        self.flow.check(final, 0)
        stamp = get(self.flow.state)["implementationTraceSha256"]
        snapshot = self.root / "frozen" / (stamp + ".json")
        self.assertEqual(sha(snapshot), stamp)
        original = snapshot.read_bytes()
        snapshot.write_bytes(original + b" ")
        self.assertIn("trace changed during validation", self.env.control(
            "apply-final-result", "--result", final["resultPath"], code=2))
        snapshot.write_bytes(original)
        result = Path(final["resultPath"])
        audit = dict(self.flow.binding(), auditor="reviewer", taskIds=["TASK-sum"], status="PASS",
                     resultSha256=sha(result), openFindings=[])
        for key, name in (("inventory", "implementation_ledger.json"), ("reuse", "migration_contract.json"),
                          ("regression", get(result)["checks"][0]["logPath"])):
            audit[key] = dict(path=name, sha256=sha(self.root / name))
        put(self.root / "audit.json", audit)
        self.assertEqual("COMPLETE", self.env.control("apply-final-result", "--result", result)["result"])
