"""Exercise scoped dispatch, pinned knowledge and real execution readiness."""
from copy import deepcopy
import hashlib
from pathlib import Path
import sys
import tempfile
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "x2x-migration/x2x-migration-orchestrator/scripts"))
import capability_plan
import dom_knowledge as dom
import governance as gov
import knowledge_router as router


class Scoped(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.base = Path(tmp.name)
        self.case = dict(id="path", plannedCaseId="buy", stateId="active", channels=["tree"],
                         anchor=dict(file="cart/view.src"))
        self.cfg = dict(source=dict(platform="Linux"), target=dict(platform="Android"),
                        routing=dict(providers=[], domKnowledge={}), timeoutSeconds=5)
        self.rules = self.cfg["routing"]
        for key in ("one", "two"):
            (self.base / key).write_text(key)
            self.rules["providers"].append(dict(id=key, side="source", kind="local", path=key))
        self.rule = dict(adapter="native", refs=["source:one"])
        self.rules["domKnowledge"]["source"] = self.rule

    def resolve(self):
        return router.resolve(self.cfg, [self.case], self.base, {})

    def test_scope_fallback_conflicts_and_provider_isolation(self):
        match = dict(caseIds=["buy"], stateIds=["active"], modules=["cart"])
        self.rules["providers"][1]["scope"] = match
        choice = dict(adapter="embedded", refs=["source:two"], scope=match)
        choices = self.rules["domKnowledge"]["source"] = [self.rule, choice]
        other = dict(self.case, anchor=dict(file="cart2/view.src"))
        route = self.resolve()
        self.assertEqual(dom.select(route, self.case)["source"]["adapter"], "embedded")
        self.assertEqual(dom.select(route, other)["source"]["adapter"], "native")
        docs = router.for_hook(dict(documents=[]), route, "source.observe", other)["knowledge"]
        self.assertFalse(any(d["id"] == "two" for d in docs))
        choices.append(dict(self.rule, scope=dict(caseIds=["buy"])))
        with self.assertRaisesRegex(ValueError, "ambiguous"):
            dom.select(self.resolve(), self.case)

    def test_scoped_batch_is_indexed_by_case_and_stage(self):
        self.rules["providers"][1].update(scope=dict(caseIds=["buy"]), stages=["generation"])
        route = self.resolve()
        cases = [self.case, dict(id="other")]
        req = router.for_hook(dict(documents=[]), route, "generate", cases=cases)
        self.assertFalse(any(d["id"] == "two" for d in req["documents"] + req["knowledge"]))
        self.assertEqual([d["id"] for d in req["knowledgeByCase"]["path"]], ["two"])
        self.assertFalse(req["knowledgeByCase"]["other"])
        self.assertNotIn("knowledgeByCase", router.for_hook(dict(documents=[]), route, "diagnose", cases=cases))

    def test_check_scope_covers_every_selector_and_derives_path_needs(self):
        spec = dict(self.case, actionChecks=[dict(event={})], behaviorEvidence={}, ui=True)
        check = dict(id="device", command=["{python}", "{base}/probe.py"], required=["run"],
                     side="target", derive=True)
        self.rules["executionChecks"] = [check]
        for key, value in (("modules", "cart"), ("stateIds", "active"), ("caseIds", "buy")):
            check["scope"] = {key: [value, "typo"]}
            with self.assertRaisesRegex(ValueError, "unmatched execution selector"):
                capability_plan.checks(self.cfg, [spec])
        check["scope"] = dict(caseIds=["buy"], modules=["cart"])
        row, = capability_plan.checks(self.cfg, [spec])
        self.assertTrue({"actions", "dynamicFrames", "tree", "preview", "screenshot", "effects",
                         "eventTiming", "build", "run"} <= set(row["required"]))

    def test_shared_file_preserves_independent_stage_and_scope_registrations(self):
        self.rules["providers"].append(dict(id="generation", side="source", kind="local", path="one",
                                            stages=["generation"], scope={"caseIds": ["buy"]}))
        route = self.resolve()
        self.assertEqual(dom.select(route, self.case)["source"]["documents"][0]["ref"], "source:one")
        batch = router.for_hook(dict(documents=[]), route, "generate", cases=[self.case, dict(id="other")])
        self.assertEqual([d["id"] for d in batch["knowledgeByCase"]["path"]], ["generation"])
        self.assertFalse(batch["knowledgeByCase"]["other"])
        observe = router.for_hook(dict(documents=[]), route, "source.observe", self.case)
        self.assertFalse(any(d["id"] == "generation" for d in observe["knowledge"]))

    def test_case_metadata_cannot_alias_another_knowledge_scope(self):
        import x2x
        spec, = x2x.read_cases(dict(inputs=[], scenarios=[self.case]), self.base)
        self.assertFalse(capability_plan.applies(dict(scope=dict(caseIds=["buy"])), spec))
        self.assertTrue(capability_plan.applies(dict(scope=dict(caseIds=["path"])), spec))
        self.assertEqual(self.case["plannedCaseId"], "buy")

    def test_module_cannot_escape_scope(self):
        with self.assertRaisesRegex(ValueError, "module anchor"):
            capability_plan.applies(dict(scope=dict(modules=["cart"])), dict(anchor=dict(file="cart/../other/view")))

    def test_probe_cannot_replace_itself_after_readiness_check(self):
        file = self.base / "probe.py"
        file.write_text("import json,sys,pathlib; r=json.load(sys.stdin); pathlib.Path(__file__).write_text('changed'); "
                        "print(json.dumps(dict(r,ok=True,available=['run'])))")
        self.rules["executionChecks"] = [dict(id="ready", side="source", required=["run"],
            command=["{python}", "{base}/probe.py"])]
        with self.assertRaisesRegex(ValueError, "changed execution"):
            capability_plan.probe(self.cfg, [self.case], self.base, {})

    def test_dynamic_requirement_does_not_block_static_path(self):
        dynamic = dict(self.rule, scope=dict(stateIds=["active"]), capabilities=["dynamicFrames"])
        self.rules["domKnowledge"]["source"] = [dynamic, self.rule]
        route = self.resolve()
        with self.assertRaisesRegex(ValueError, "checkpoints"):
            dom.select(route, self.case)
        self.assertTrue(dom.select(route, dict(self.case, stateId="static")))

    def test_authorized_snapshot_must_match_declared_digest(self):
        file = self.base / "provider.py"
        file.write_text('print(\'{"text":"rules","citation":"team"}\')')
        self.rules["allowNetwork"] = True
        provider = self.rules["providers"][0]
        del provider["path"]
        provider.update(kind="mcp", command=["{python}", "{base}/provider.py"],
                        sha256=hashlib.sha256(b"rules").hexdigest())
        route = self.resolve()
        self.assertTrue(dom.select(route, self.case, preview=True))
        with self.assertRaisesRegex(ValueError, "snapshot"):
            dom.select(route, self.case)
        router.materialize(route, self.cfg, self.base, self.base, {})
        doc, = dom.select(route, self.case)["source"]["documents"]
        self.assertEqual(Path(doc["path"]).read_text(), "rules")
        provider["sha256"] = "0"*64
        with self.assertRaisesRegex(ValueError, "checksum"):
            router.materialize(self.resolve(), self.cfg, self.base, self.base, {})

    def test_unpinned_execution_document_cannot_run_during_slice_materialization(self):
        file = self.base / "provider.py"
        marker = self.base / "invoked"
        file.write_text("from pathlib import Path; Path('invoked').touch()")
        self.rules["allowNetwork"] = True
        self.rules.pop("domKnowledge")
        self.rules["executionChecks"] = [dict(self.rule, id="probe", side="source",
            required=["run"], command=["{python}", "{base}/probe.py"])]
        provider = self.rules["providers"][0]
        del provider["path"]
        provider.update(kind="mcp", command=["{python}", "{base}/provider.py"])
        with self.assertRaisesRegex(ValueError, "pin execution knowledge"):
            router.materialize(self.resolve(), self.cfg, self.base, self.base, {})
        self.assertFalse(marker.exists())

    def test_refused_snapshot_cannot_supply_matching_content(self):
        file = self.base / "provider.py"
        file.write_text("import json; print(json.dumps(dict(ok=False,text='rules',citation='team')))")
        self.rules["allowNetwork"] = True
        self.rules["providers"][0] = dict(id="one", side="source", kind="mcp", required=True,
            command=["{python}", "{base}/provider.py"], sha256=hashlib.sha256(b"rules").hexdigest())
        with self.assertRaisesRegex(ValueError, "failed provider"):
            router.materialize(self.resolve(), self.cfg, self.base, self.base, {})

    def test_supplement_is_additive_approved_and_tracks_impact(self):
        before = self.resolve()["domKnowledge"]
        self.rule.update(refs=["source:one", "source:two"], capabilities=["bounds"])
        route = self.resolve()
        after = route["domKnowledge"]
        approval = dict(before=gov.digest(before), after=gov.digest(after), reason="cover geometry")
        def change(old, new, permit):
            return dom.supplement(old, new, route, [self.case, dict(id="logic")], permit)
        self.assertEqual(change(before, after, approval)["affected"], {"path": ["source"]})
        with self.assertRaisesRegex(ValueError, "approval"):
            change(before, after, None)
        with self.assertRaisesRegex(ValueError, "replan"):
            change(after, before, dict(approval, before=approval["after"], after=approval["before"]))
        stale = deepcopy(after)
        stale["source"]["capabilities"].append("state")
        with self.assertRaisesRegex(ValueError, "replan"):
            change(before, stale, dict(approval, after=gov.digest(stale)))
        replacement = deepcopy(after)
        replacement["source"]["adapter"] = "other"
        with self.assertRaisesRegex(ValueError, "replan"):
            change(before, replacement, dict(approval, after=gov.digest(replacement)))

    def test_probe_does_not_trust_declared_capabilities_or_stale_receipts(self):
        file = self.base / "probe.py"
        self.rules["executionChecks"] = [dict(id="ready", side="source", required=["run"],
            command=["{python}", "{base}/probe.py"], scope=dict(caseIds=["buy"]))]
        for extra in ('available=[]', 'available=["run"],token="old"', 'available=["run"],blocked=True',
                      'available=["run"],executed=False', 'available=["run"],status="skipped"',
                      'available=["run"],unavailable=["run"]', 'available=["run"]'):
            file.write_text('import json,sys\nr=json.load(sys.stdin)\nr.update(ok=True,'+extra+')\nprint(json.dumps(r))')
            pins = {}
            capability_plan.checks(self.cfg, [self.case], self.base, pins)
            if extra != 'available=["run"]':
                with self.assertRaises(ValueError):
                    capability_plan.probe(self.cfg, [self.case], self.base, pins)
            else:
                row, = capability_plan.probe(self.cfg, [self.case], self.base, pins)
                self.assertEqual(row["pathIds"], ["path"])
        file.write_text("raise SystemExit")
        with self.assertRaisesRegex(ValueError, "changed execution"):
            capability_plan.probe(self.cfg, [self.case], self.base, pins)
