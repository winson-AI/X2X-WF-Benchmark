"""Check real dependency ownership, shared spans and read-only file boundaries."""
import os
from pathlib import Path
import tempfile
from types import SimpleNamespace
import unittest

from test_detached import get, put, sha
from test_implementation_trace import target, trace
import source_coverage


class TraceEdges(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.base = Path(temp.name).resolve()
        self.source = self.base / "before"
        (self.source / "rules").mkdir(parents=True)
        entry, rule = self.source / "start.py", self.source / "rules/cost.py"
        entry.write_text("from rules.cost import total\n")
        rule.write_text("def total(rows):\n    return sum(rows)\n")
        inventory = self.base / "facts.json"
        put(inventory, dict(facts=[
            dict(kind="dependency", file="start.py", line=1, symbol="rules.cost",
                 path="rules/cost.py", sha256=sha(entry)),
            dict(kind="logic", file="rules/cost.py", line=2, symbol="sum",
                 id="cost", sha256=sha(rule), required=True)]))
        self.config = dict(files=["start.py"], inventories=[dict(path="facts.json", sha256=sha(inventory))])
        self.project = self.base / "after"
        self.root = self.project / ".python2nodejs"
        self.root.mkdir(parents=True)
        self.ctx = SimpleNamespace(adapter="generic", root=self.root, target=self.project)
        self.file = self.project / "shared.js"
        self.file.write_text("export const 合计 = rows => rows.reduce((x, y) => x + y);\n")
        self.location = target(self.file, "合计", "calc")
        self.task = dict(id="reuse", factRefs=["cost"], acceptanceId="order",
                         writeFiles=[], reuseEvidence="existing shared total")
        self.edge = dict(taskId="reuse", factRef="cost", targetRef="calc",
                         inputPath="items.0.price", outputRef="field:amount",
                         reuse=dict(path=self.file.name, sha256=sha(self.file)))
        self.path = dict(id="submit", acceptanceId="order", acceptanceCheckId="check",
                         target="cli", assets=[], input={"items": [{"price": 0}]},
                         fieldChecks={"amount": {}}, implementationTrace=[self.edge])
        self.plan = dict(tasks=[self.task], paths=[self.path])
        self.ledger = self.root / "implementation_ledger.json"

    def coverage(self, owners):
        data = source_coverage.analyze(self.config, self.base, self.source, owners)
        self.assertEqual(data["status"], "ACCOUNTED")
        return data

    def freeze(self):
        data = self.coverage(self.plan["tasks"])
        trace.validate_plan(self.ctx, self.plan, data)
        report = self.root / "source-coverage.json"
        put(report, data)
        self.state = dict(coverageSha256=trace.gov.snapshot(self.root, report),
                          revision=1, planSha256="p", contractSha256="c")

    def checkpoint(self, *aids, verify=False):
        trace.checkpoint(self.root, self.project, self.plan, self.state, aids, verify=verify)
        return get(self.root / "frozen" / (self.state["implementationTraceSha256"] + ".json"))

    def test_shared_fact_keeps_distinct_implementations_by_acceptance(self):
        other = self.project / "cart.js"
        other.write_bytes(self.file.read_bytes())
        self.plan["tasks"].append(dict(id="edit", factRefs=["cost"], acceptanceId="cart",
                                       writeFiles=["cart.js"]))
        writable = dict(self.edge, taskId="edit")
        del writable["reuse"]
        self.plan["paths"].extend([dict(self.path, id="preview"),
                                   dict(self.path, id="view", acceptanceId="cart",
                                        implementationTrace=[writable])])
        self.freeze()
        put(self.ledger, dict(entries=[
            dict(acceptanceId="order", status="implemented", targets=[self.location]),
            dict(acceptanceId="cart", status="implemented", targets=[target(other, "合计", "calc")])]))
        report = self.checkpoint("order", "cart")
        self.assertEqual(report["pathsByFile"], {"shared.js": ["preview", "submit"], "cart.js": ["view"]})
        self.assertFalse(report["unlinked"])
        for link in report["links"]:
            self.assertEqual(link["source"], dict(path="rules/cost.py", line=2,
                                                  sha256=sha(self.source / "rules/cost.py")))
        self.checkpoint("cart", "order", verify=True)

    def test_same_trace_id_in_one_acceptance_requires_common_production_path(self):
        self.plan["tasks"].append(dict(self.task, id="edit", writeFiles=["another.js"]))
        self.path["implementationTrace"].append(dict(taskId="edit", factRef="cost", targetRef="calc"))
        with self.assertRaisesRegex(ValueError, "no common production"):
            self.freeze()
        del self.edge["reuse"]
        with self.assertRaisesRegex(ValueError, "no common production"):
            self.freeze()
        self.task["writeFiles"] = ["another.js"]
        self.freeze()

    def test_historical_controller_is_not_a_read_only_production_location(self):
        historical = self.project / ".java2kotlin" / "audit.json"
        historical.parent.mkdir()
        historical.write_bytes(self.file.read_bytes())
        self.edge["reuse"]["path"] = ".java2kotlin/audit.json"
        with self.assertRaisesRegex(ValueError, "invalid production path"):
            self.freeze()

    def test_read_only_checks_include_other_slices_and_repeat_after_freeze(self):
        alias = self.project / "later.js"
        self.plan["tasks"].append(dict(id="later", acceptanceId="later", writeFiles=[alias.name]))
        self.freeze()
        put(self.ledger, dict(entries=[
            dict(acceptanceId="order", status="implemented", targets=[self.location])]))
        self.checkpoint("order")
        os.link(self.file, alias)
        with self.assertRaisesRegex(ValueError, "read-only"):
            self.checkpoint("order", verify=True)
        with self.assertRaisesRegex(ValueError, "read-only"):
            self.freeze()

    def test_frozen_test_and_its_destination_are_not_implementations(self):
        frozen = self.root / "check.js"
        frozen.write_bytes(self.file.read_bytes())
        self.path["assets"] = [dict(path="check.js", target="test.js", sha256=sha(frozen))]
        del self.edge["reuse"]
        self.task["writeFiles"] = ["test.js"]
        with self.assertRaisesRegex(ValueError, "no common production"):
            self.freeze()
        self.task["writeFiles"].append(self.file.name)
        self.freeze()
        put(self.ledger, dict(entries=[
            dict(acceptanceId="order", status="implemented", targets=[self.location])]))
        self.checkpoint("order")
        for file in (frozen, self.project / "test.js"):
            file.unlink(missing_ok=True)
            os.link(self.file, file)
            with self.subTest(file=file), self.assertRaisesRegex(ValueError, "test asset"):
                self.checkpoint("order", verify=True)
            file.unlink()
            file.write_bytes(self.file.read_bytes())

    def test_single_analysis_cannot_borrow_files_from_a_sibling_case(self):
        link = dict(factRef="cost", targetRef="calc", inputPath="items.0.price", outputRef="expected:logic")
        case = dict(id="left", input=self.path["input"], expected={"logic": 0},
                    factRefs=["cost"], implementationTrace=[link])
        cases = [case, dict(case, id="right")]
        data = self.coverage(cases)
        mapping = {"left": [self.file.name], "right": [self.file.name]}
        analysis = dict(targets=[self.location])
        report = trace.single(cases, data, mapping, analysis, self.project)
        self.assertEqual(report["pathsByFile"], {"shared.js": ["left", "right"]})
        mapping["right"] = ["different.js"]
        with self.assertRaisesRegex(ValueError, "outside declared"):
            trace.single(cases, data, mapping, analysis, self.project)

    def test_mobile_edges_preserve_multiple_hops_and_scope(self):
        hops = [dict(dataFlowId="cost", fromTarget="input", toTarget="reduce"),
                dict(dataFlowId="cost", fromTarget="reduce", toTarget="label")]
        put(self.ledger, dict(behaviorMappings=[
            dict(behaviorId="render", coveredAcceptanceIds=["cart", "order"], dataFlowMappings=hops),
            dict(behaviorId="other", coveredAcceptanceIds=["cart"], dataFlowMappings=hops)]))
        state = dict(revision=1, planSha256="p", contractSha256="c", coverageSha256=None)
        trace.checkpoint(self.root, self.project, dict(paths=[], tasks=[]), state, ["order"], mobile=True)
        report = get(self.root / "implementation-trace-r2.json")
        self.assertEqual(report["behaviorFlows"], [
            dict(hop, behaviorId="render", acceptanceIds=["order"]) for hop in hops])
