"""源码候选与分片依赖的独立验证。"""
from copy import deepcopy
from pathlib import Path
import sys
import tempfile
import unittest

ENTRY = Path(__file__).resolve().parents[1] / "x2x-migration/x2x-migration-orchestrator"
sys.path.insert(0, str(ENTRY / "scripts"))
from evidence import required_channels
from source_coverage import analyze
from source_plan import candidates, graph


def case(cid, file=None, feature=None, **values):
    return dict(id=cid, feature=feature or cid, anchor=dict(file=file or cid, symbol=cid), **values)


def sources(*pairs, facts=()):
    return dict(edges=[dict(file=a, target=b) for a, b in pairs], facts=list(facts))


class SourcePlanning(unittest.TestCase):
    def discover(self, decisions=(), **options):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        root = Path(tmp.name)
        (root / "view.html").write_text('<button id="action" onclick="send()">发送</button>\n'
                                         '<script src="worker.js"></script>')
        (root / "worker.js").write_text('fetch("/submit")')
        cfg = dict(files=["view.html"], extractor="web", requiredKinds=["network"],
                   decisions=list(decisions))
        return analyze(cfg, root, root, **options)

    def test_candidate_is_an_editable_source_reference_without_invented_answer(self):
        report = self.discover()
        original = deepcopy(report)
        ui, logic = drafts = candidates(report)
        self.assertEqual(ui["anchor"], {"file": "view.html", "symbol": "onclick"})
        self.assertEqual(ui["actions"], [dict(type="click", target="action", factRef=ui["factRefs"][0])])
        self.assertEqual(set(ui["channels"]), required_channels(dict(ui=True, actions=[1]), {}))
        self.assertEqual(logic["channels"], ["logic"])
        self.assertEqual(logic["actions"], [])
        for draft in drafts:
            self.assertNotIn("input", draft)
            self.assertEqual(draft["expected"], {})
        self.assertEqual(candidates(self.discover()), drafts)
        self.assertEqual(self.discover(owners=drafts)["status"], "ACCOUNTED")
        ui["actions"][0]["target"] = "changed"
        self.assertEqual(original, report)

    def test_resolved_facts_are_not_proposed_again(self):
        ui, logic = candidates(self.discover())
        partial = self.discover(owners=[ui])
        self.assertEqual(candidates(partial), [logic])
        self.assertEqual(candidates(self.discover(owners=[ui, logic])), [])
        self.assertEqual(candidates(None), [])

    def test_disposition_does_not_reappear_as_a_draft(self):
        report = self.discover()
        fact = report["facts"][0]
        decision = dict(factRef=fact["id"], sourceSha256=fact["sha256"],
                        status="unreachable", reason="disabled by the entry guard")
        self.assertEqual(candidates(self.discover([decision])), candidates(report)[1:])

    def test_opaque_identifiers_never_become_paths(self):
        fid = "参数/外部分析.值"
        report = dict(facts=[dict(id=fid, file="a", symbol="fn", kind="validation")],
                      candidates=[dict(factRefs=[fid])])
        item, = candidates(report)
        self.assertEqual(item["factRefs"], [fid])
        self.assertRegex(item["id"], r"^[A-Za-z0-9][A-Za-z0-9_.-]*$")

    def test_actual_report_orders_implementation_before_view(self):
        report = self.discover()
        ui, logic = drafts = candidates(report)
        worker, view = graph(report, drafts)
        self.assertEqual(worker["caseIds"], [logic["id"]])
        self.assertEqual(view["caseIds"], [ui["id"]])
        self.assertEqual(view["dependsOn"], [worker["id"]])
        self.assertEqual(view["files"], ["view.html"])
        self.assertEqual(worker["files"], ["worker.js"])

    def test_transitive_support_and_shared_owner(self):
        report = sources(("first", "bridge"), ("bridge", "shared"), ("other", "shared"),
                         ("shared", "leaf"), ("leaf", "shared"))
        cases = [case("first"), case("other"), case("shared")]
        plan = graph(report, cases)
        self.assertEqual(plan, graph(report, list(reversed(cases))))
        provider, left, right = plan
        self.assertEqual(provider["files"], ["leaf", "shared"])
        self.assertEqual(provider["dependsOn"], [])
        self.assertEqual(left["dependsOn"], [provider["id"]])
        self.assertEqual(right["dependsOn"], [provider["id"]])
        self.assertIn(["bridge", "first"], [left["files"], right["files"]])

    def test_fact_files_participate_in_planning(self):
        report = sources(("events", "storage"), facts=[dict(id="event", file="events")])
        db, page = graph(report, [case("page", factRefs=["event"]), case("storage")])
        self.assertEqual(page["dependsOn"], [db["id"]])
        self.assertEqual(page["files"], ["events", "page"])
        self.assertEqual(page["factRefs"], ["event"])

    def test_consuming_an_anchored_fact_does_not_claim_the_provider(self):
        report = sources(("view", "db"), ("other", "db"), facts=[dict(id="query", file="db")])
        cases = [case("view", factRefs=["query"]), case("other"), case("db")]
        db, left, right = graph(report, cases)
        self.assertEqual(db["caseIds"], ["db"])
        self.assertEqual(left["dependsOn"], [db["id"]])
        self.assertEqual(right["dependsOn"], [db["id"]])

    def test_shared_file_is_not_a_dependency_and_features_retain_each_variant(self):
        cases = [case("open", "view"), case("save", "view"), case("retry", "button", "save")]
        slices = graph(None, cases)
        self.assertCountEqual([s["caseIds"] for s in slices], [["open"], ["retry", "save"]])
        self.assertTrue(all(not s["dependsOn"] for s in slices))
        self.assertEqual(graph(None, []), [])

    def test_referenced_provider_keeps_its_own_support_and_transitive_dependencies(self):
        report = sources(("db", "helper"), ("helper", "disk"), facts=[dict(id="query", file="db")])
        disk, db, page = graph(report, [case("db"), case("disk"), case("view", factRefs=["query"])])
        self.assertEqual(db["dependsOn"], [disk["id"]])
        self.assertEqual(page["dependsOn"], [db["id"]])
        self.assertEqual(db["files"], ["db", "helper"])
        self.assertEqual(page["files"], ["db", "view"])

    def test_mixed_dependency_cycle_collapses_with_distinct_provider_and_consumer(self):
        report = sources(("a", "b"), ("b", "c"), ("a", "db"), ("page", "c"))
        cases = [case("a"), case("b"), case("c", dependsOn=["a"]), case("db"), case("page")]
        db, group, page = graph(report, cases)
        self.assertEqual(group["caseIds"], ["a", "b", "c"])
        self.assertEqual(group["dependsOn"], [db["id"]])
        self.assertEqual(page["dependsOn"], [group["id"]])

    def test_manual_dependencies_without_coverage(self):
        provider, consumer = graph(None, [case("book", dependsOn=["login"]), case("login")])
        self.assertEqual(provider["caseIds"], ["login"])
        self.assertEqual(consumer["dependsOn"], [provider["id"]])

    def test_invalid_manual_dependencies_and_duplicate_cases(self):
        for deps in [["unknown"], ["user"], "login", ["login", "login"], [{}]]:
            with self.subTest(deps=deps), self.assertRaises(ValueError):
                graph(None, [case("user", dependsOn=deps), case("login")])
        with self.assertRaisesRegex(ValueError, "duplicate"):
            graph(None, [case("user"), case("user")])

    def test_deep_chain_does_not_depend_on_runtime_recursion_limit(self):
        names = [f"unit-{i:05}" for i in range(1200)]
        slices = graph(sources(*zip(names, names[1:])), [case(name) for name in names])
        self.assertEqual([s["caseIds"][0] for s in slices], list(reversed(names)))
