"""目标能力盘点、只读复用与变更边界。"""
from pathlib import Path
import sys
import tempfile
import unittest

SCRIPTS = Path(__file__).resolve().parents[1] / "x2x-migration/x2x-migration-orchestrator/scripts"
sys.path.insert(0, str(SCRIPTS))
import governance as gov
import target_plan


class TargetPlan(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name).resolve()
        self.target = self.root / "work"
        self.target.mkdir()
        self.file = self.target / "service"
        self.cases = [dict(id="calc", anchor=dict(symbol="total")),
                      dict(id="other", anchor=dict(symbol="refresh"))]
        self.cfg = dict(target=dict(root="work"), planning={})

    def inspect(self, **options):
        self.cfg["planning"]["target"] = options
        return target_plan.inspect(self.cfg, self.root, self.cases)

    def test_module_inventory_includes_resources_and_respects_boundaries(self):
        import scope_audit
        self.cfg["source"] = dict(root="before")
        (self.root / "before").mkdir()
        self.cfg["planning"]["scopeAudit"] = dict(mode="module", directories=dict(source=["."], target=["app"]))
        (self.target / "app").mkdir()
        (self.target / "app/icon.svg").write_text("icon")
        (self.target / "app/dist").mkdir()
        (self.target / "apple").mkdir()
        result = scope_audit.reconcile(self.cfg, self.root, {}, {}, {})["target"]
        self.assertEqual(result, dict(unselected=["app/icon.svg"], outside=["apple"], generated=["app/dist"]))
        self.cfg["planning"]["scopeAudit"]["directories"]["target"] = ["../before"]
        with self.assertRaises(ValueError):
            scope_audit.reconcile(self.cfg, self.root, {}, {}, {})

    def test_scope_exclusion_requires_approval_and_immutable_evidence(self):
        import scope_audit
        self.cfg["source"] = dict(root="before")
        (self.root / "before").mkdir()
        self.file.write_text("independent example")
        row = dict(file="service", side="target", evidence="independent tutorial", approved=True,
                   sha256=gov.sha(self.file))
        self.cfg["planning"]["scopeAudit"] = dict(exclusions=[row])
        pins = {}
        result = scope_audit.reconcile(self.cfg, self.root, {}, {}, pins)
        self.assertEqual(result["target"]["unselected"], [])
        self.assertEqual(pins[str(self.file)], row["sha256"])
        for changes in (dict(approved=False), dict(evidence="TODO"), dict(sha256="0"*64)):
            self.cfg["planning"]["scopeAudit"]["exclusions"] = [dict(row, **changes)]
            with self.assertRaises(ValueError):
                scope_audit.reconcile(self.cfg, self.root, {}, {}, {})

    def test_project_entry_inventory_is_pinned_and_language_independent(self):
        import entry_inventory
        self.file.write_text("service total\nservice validate")
        row = dict(sha256=gov.sha(self.file), symbols=dict(total=1, validate=2), evidence="public service index")
        snapshot = self.inspect(entryInventory={"service": row})
        self.assertTrue(snapshot["entries"]["service"]["complete"])
        for bad in [dict(row, sha256="0"*64), dict(row, symbols=dict(total=2)),
                    dict(row, symbols=dict(tota=1)), dict(row, evidence=" ")]:
            with self.assertRaises(ValueError):
                self.inspect(entryInventory={"service": bad})
        self.file.write_text("service total")
        delta = entry_inventory.impact(snapshot, self.target, ["service"])
        self.assertEqual(delta["service"]["removed"], ["validate"])

    def test_omitting_a_detected_entry_cannot_certify_an_inventory(self):
        file = self.target / "service.cjs"
        file.write_text("exports.total = x => x; module.exports['fee'] = x => x / 5;")
        row = dict(sha256=gov.sha(file), symbols={"total": 1}, evidence="export list")
        with self.assertRaisesRegex(ValueError, "omits detected"):
            self.inspect(entryInventory={file.name: row})

    def test_entry_discovery_skips_literal_examples_and_keeps_named_exports(self):
        file = self.target / "service.mjs"
        file.write_text("/*\nexports.hidden = false;\n*/\nexport const live = 2;\n"
                        "const help = \"example; exports.example = 3;\";\nexports.总额 = x => x;")
        self.assertEqual(self.inspect()["entries"][file.name]["symbols"], {"live": 4, "总额": 6})

    def test_consumer_probe_cannot_cover_a_reference_instead_of_the_declaration(self):
        import target_regression
        file = self.target / "service.js"
        file.write_text("// reserve\nexports.reserve = x => x;")
        (self.root / "probe").write_text("run")
        probe = dict(id="keep", files=[file.name], command=["{base}/probe"], capabilityIds=["consumer"])
        for line, missing in ((1, [file.name]), (2, [])):
            cap = dict(file=file.name, symbol="reserve", line=line, kind="api")
            snapshot = self.inspect(capabilities={"consumer": cap}, regressions=[probe])
            measurements = {"keep": "same"}
            self.assertEqual(target_regression.summary(snapshot, [file.name], measurements,
                                                       measurements, True)[1], missing)

    def test_computed_export_requires_review_even_with_a_passing_file_probe(self):
        import target_regression
        file = self.target / "service.js"
        file.write_text("exports.total = x => x;\nObject.assign(exports, generated);")
        (self.root / "probe").write_text("read service")
        check = dict(id="caller", files=[file.name], command=["{base}/probe"])
        snapshot = self.inspect(regressions=[check])
        before = {"caller": "same"}
        self.assertTrue(snapshot["entries"][file.name]["dynamic"])
        self.assertEqual(target_regression.summary(snapshot, [file.name], before, before, True)[1], [file.name])

    def test_shared_dependency_triggers_the_bound_consumer(self):
        import target_regression
        self.file.write_text("total")
        (self.target / "math").write_text("tax")
        (self.root / "probe").write_text("read tax")
        cap = dict(file="service", symbol="total", kind="api", dependencies=["math"])
        check = dict(id="caller", files=["service"], command=["{base}/probe"], capabilityIds=["amount"])
        snapshot = self.inspect(capabilities=dict(amount=cap), regressions=[check])
        self.assertEqual(snapshot["regressions"]["caller"]["files"], ["math", "service"])
        self.assertEqual(target_regression.uncovered(snapshot, ["math"], []), {"amount": "math"})
        self.assertEqual(target_regression.uncovered(snapshot, ["math"], ["caller"]), {})
        with self.assertRaisesRegex(ValueError, "capability dependency"):
            self.inspect(capabilities=dict(amount=dict(cap, dependencies=["unknown"])))

    def test_presence_and_invocation_cannot_cover_a_business_result(self):
        import target_regression
        for reply, expected in (({"exists": True}, "presence"), ({"type": "function"}, "presence"),
                                ({"called": True}, "invocation"), ({"enabled": False}, "behavior"),
                                ({"state": {"balance": 0}}, "behavior")):
            self.assertEqual(target_regression._strength(reply), expected)

    def test_presence_flags_and_timing_metadata_are_not_business_state(self):
        import target_regression
        for row in (True, {"exists": True, "note": " "}, {"called": True, "durationMs": 6},
                    {"result": {"invoked": True, "timestamp": 50}}, {"ok": True, "type": "function"}):
            self.assertNotEqual(target_regression._strength(row), "behavior")
        for row in (0, {"active": False}, {"state": {"enabled": True}}, {"amount": 0}):
            self.assertEqual(target_regression._strength(row), "behavior")

    def test_quoted_object_key_cannot_disappear_from_literal_exports(self):
        file = self.target / "api.js"
        file.write_text("""Object.assign(exports, {
  "refund": x => ({ "hidden": x }),
  'some-key': value, total
});""")
        row = self.inspect()["entries"][file.name]
        self.assertEqual(row["symbols"], {"refund": 2, "some-key": 3, "total": 3})

    def test_object_exports_preserve_outer_keys_and_ignore_nested_fields(self):
        file = self.target / "service.js"
        file.write_text("Object.assign(exports, {\n total: (x,y) => ({ nested: 1, fee: 2 }),\n refund });")
        row = self.inspect()["entries"][file.name]
        self.assertEqual(row["symbols"], {"total": 2, "refund": 3})
        self.assertFalse(row["complete"])

    def test_incomplete_or_mixed_inventory_cannot_waive_consumer_checks(self):
        import target_regression
        file = self.target / "service.js"
        file.write_text("exports.total = x => x;\nexports.reserve = x => x;")
        cap = dict(file=file.name, symbol="total", kind="api", sourceCaseIds=["calc"])
        snapshot = self.inspect(capabilities=dict(total=cap))
        self.assertEqual(target_regression.summary(snapshot, [file.name], {}, {}, True, {"calc"})[1],
                         [file.name])
        file.write_text("exports.total = x => x;\nregisterDynamicClients();")
        snapshot = self.inspect(capabilities=dict(total=cap))
        self.assertEqual(target_regression.summary(snapshot, [file.name], {}, {}, True, {"calc"})[1],
                         [file.name])

    def test_source_identity_cannot_be_ambiguous_or_pinned_to_legacy_values(self):
        self.file.write_text("total()")
        cap = dict(file="service", symbol="total", kind="api", sourceCaseIds=["calc"])
        for catalog in (dict(one=cap, two=cap), dict(one=dict(cap, sourceCaseIds=["unknown"]))):
            with self.assertRaisesRegex(ValueError, "source case"):
                self.inspect(capabilities=catalog)
        (self.root / "probe").write_text("run")
        check = dict(id="keep", files=["service"], command=["{base}/probe"], capabilityIds=["one"])
        with self.assertRaisesRegex(ValueError, "source cases"):
            self.inspect(capabilities=dict(one=cap), regressions=[check])
        with self.assertRaisesRegex(ValueError, "capability binding"):
            self.inspect(capabilities=dict(one=cap), regressions=[dict(check, capabilityIds=["unknown"])])

    def test_empty_workspace_needs_a_plan_and_stays_untouched(self):
        self.assertEqual(self.inspect()["issues"], [dict(reason="missing-bootstrap")])
        self.cfg["target"]["files"] = []
        snapshot = self.inspect(bootstrap="构建入口和共享模块")
        self.assertEqual(snapshot["mode"], "empty")
        self.assertEqual(snapshot["bootstrap"], "构建入口和共享模块")
        self.assertFalse(snapshot["issues"])
        self.assertEqual(snapshot["decisions"]["calc"]["strategy"], "BOOTSTRAP")
        self.assertEqual(list(self.target.iterdir()), [])
        with self.assertRaisesRegex(ValueError, "protected file"):
            self.inspect(protected=["service"])
        with self.assertRaisesRegex(ValueError, "bootstrap plan"):
            self.inspect(bootstrap=" ")

    def test_implicit_empty_cannot_hide_unlisted_files(self):
        directory = self.target / ".config"
        directory.mkdir()
        (directory / "entry").write_text("external")
        with self.assertRaisesRegex(ValueError, "mode"):
            self.inspect(mode="empty")
        self.cfg["target"]["files"] = []
        with self.assertRaisesRegex(ValueError, "omits"):
            self.inspect(bootstrap="new")

    def test_scaffold_requires_an_existing_file(self):
        with self.assertRaisesRegex(ValueError, "mode"):
            self.inspect(mode="scaffold")
        self.file.write_text("module")
        scaffold = self.inspect(mode="scaffold")
        self.assertEqual(scaffold["mode"], "scaffold")
        self.assertEqual(scaffold["decisions"]["calc"]["strategy"], "IMPLEMENT")
        with self.assertRaisesRegex(ValueError, "requires empty"):
            self.inspect(bootstrap="new")

    def test_only_project_inputs_are_discovered(self):
        for folder in (".git", ".abc2xyz", "src/node_modules", "build", "dist"):
            (self.target / folder).mkdir(parents=True)
            (self.target / folder / "log").write_text("total")
        with self.assertRaisesRegex(ValueError, "ignored directories"):
            self.inspect()
        self.file.write_text("subtotal")
        snapshot = self.inspect()
        self.assertEqual(snapshot["mode"], "incremental")
        self.assertEqual(snapshot["files"], {"service": gov.sha(self.file)})
        self.assertEqual(snapshot["issues"], [])
        self.cfg["target"]["files"] = ["build/log"]
        self.assertEqual(list(self.inspect()["files"]), ["build/log"])

    def test_explicit_files_are_canonical_and_scoped(self):
        self.file.write_text("total")
        for paths in (["service", "service"], ["missing"], ["../bad"], ["./service"], ["/service"]):
            with self.subTest(paths=paths), self.assertRaises(ValueError):
                self.cfg["target"]["files"] = paths
                self.inspect()
        for control in (".git", ".abc2xyz", "module/.git"):
            path = self.target / control / "private"
            path.parent.mkdir(parents=True)
            path.write_text("total")
            self.cfg["target"]["files"] = [path.relative_to(self.target).as_posix()]
            with self.assertRaisesRegex(ValueError, "invalid target file"):
                self.inspect()

    def test_missing_workspace_and_symlink_are_rejected(self):
        self.target.rmdir()
        with self.assertRaisesRegex(ValueError, "real directory"):
            self.inspect()
        self.target.mkdir()
        (self.root / "shared").write_text("total")
        self.file.symlink_to(self.root / "shared")
        with self.assertRaisesRegex(ValueError, "symlink"):
            self.inspect()
        self.cfg["target"]["files"] = ["service"]
        with self.assertRaisesRegex(ValueError, "symlink"):
            self.inspect()

    def test_same_symbol_across_files_is_only_a_hint(self):
        self.file.write_text("subtotal\ntotal()\ntotal()")
        (self.target / "other").write_text("total")
        snapshot = self.inspect()
        self.assertEqual(snapshot["issues"], [dict(caseId="calc", reason="target-candidate-review")])
        self.assertEqual(snapshot["decisions"]["calc"], dict(strategy="BLOCKED", candidates=[
            dict(file="other", line=1, symbol="total"), dict(file="service", line=2, symbol="total")]))
        with self.assertRaisesRegex(ValueError, "unresolved"):
            target_plan.validate_changes(snapshot, {}, [])
        decision = dict(strategy="IMPLEMENT", reason="相同标识但单位和语义完全不同")
        self.assertFalse(self.inspect(decisions={"calc": decision})["issues"])

    def test_binary_asset_has_a_digest_but_no_lexical_evidence(self):
        self.file.write_bytes(b"\x00\ntotal()")
        snapshot = self.inspect()
        self.assertEqual(snapshot["files"]["service"], gov.sha(self.file))
        self.assertFalse(snapshot["issues"])
        with self.assertRaisesRegex(ValueError, "unresolved target symbol"):
            self.inspect(decisions={"calc": dict(strategy="REUSE", file="service",
                                                symbol="total", reason="只读复用")})

    def test_late_binary_marker_disqualifies_a_text_header(self):
        self.file.write_bytes(b"total()\n" + b"header\n" * 20000 + b"\0\nrefresh()")
        snapshot = self.inspect()
        self.assertEqual(snapshot["files"]["service"], gov.sha(self.file))
        self.assertFalse(snapshot["issues"])

    def test_incomplete_drafts_do_not_invent_symbol_candidates(self):
        self.file.write_text("total()")
        self.cases = [{"id": "missing"}, dict(id="partial", anchor={"file": "source"}),
                      dict(id="invalid", anchor=None), dict(id="blank", anchor={"symbol": "  "})]
        snapshot = self.inspect()
        self.assertFalse(snapshot["issues"])
        for case in self.cases:
            self.assertEqual(snapshot["decisions"][case["id"]], dict(strategy="IMPLEMENT"))

    def test_aliases_at_the_same_location_need_explicit_ownership(self):
        self.file.write_text("total()")
        cap = dict(kind="service", file="service", symbol="total")
        options = dict(capabilities=dict(tax=cap, fee=cap))
        with self.assertRaisesRegex(ValueError, "ambiguous target capability"):
            self.inspect(**options, decisions=dict(calc=dict(strategy="ADAPT", reason="tax",
                                                             file="service", symbol="total")))
        plan = self.inspect(**options, decisions=dict(calc=dict(strategy="ADAPT", reason="tax",
                                                                 capabilityId="tax")))
        self.assertEqual(plan["capabilities"]["tax"]["sourceCaseIds"], ["calc"])
        self.assertNotIn("sourceCaseIds", plan["capabilities"]["fee"])

    def test_capability_can_bridge_different_symbols(self):
        self.file.write_text("模块\ncalculate.price()\ncalculate.price()")
        catalog = {"price": dict(kind="service", file="service", line=3, symbol="calculate.price")}
        decisions = {"calc": dict(strategy="ADAPT", reason="转换货币单位",
                                  capabilityId="price", regressionCaseIds=["other"])}
        snapshot = self.inspect(capabilities=catalog, decisions=decisions)
        decision = snapshot["decisions"]["calc"]
        self.assertEqual(decision["line"], 3)
        self.assertEqual(decision["sha256"], gov.sha(self.file))
        self.assertEqual(decision["regressionCaseIds"], ["other"])
        self.assertEqual(snapshot["protected"], [])
        target_plan.validate_changes(snapshot, {"calc": ["service"], "other": ["client"]}, ["service"])
        with self.assertRaisesRegex(ValueError, "missing from mapping"):
            target_plan.validate_changes(snapshot, {"calc": ["renamed"], "other": ["service"]}, [])

    def test_reuse_implicitly_protects_files_across_all_cases(self):
        self.file.write_text("total()")
        (self.target / "client").write_text("main()")
        decision = dict(strategy="REUSE", file="service", reason="只读复用", symbol="total")
        snapshot = self.inspect(protected=["client"], decisions={"calc": decision})
        self.assertEqual(snapshot["protected"], ["client", "service"])
        mapping = {"calc": ["service"], "other": ["service", "output"]}
        target_plan.validate_changes(snapshot, mapping, ["output"])
        with self.assertRaisesRegex(ValueError, "incomplete"):
            target_plan.validate_changes(snapshot, {"other": ["service"]}, [])
        for name in ("client", "service"):
            with self.assertRaisesRegex(ValueError, "protected target file"):
                target_plan.validate_changes(snapshot, mapping, [name])
        target_plan.verify_protected(snapshot, self.target)
        self.file.write_text("total(changed)")
        with self.assertRaisesRegex(ValueError, "baseline changed"):
            target_plan.verify_protected(snapshot, self.target)
        self.file.unlink()
        with self.assertRaisesRegex(ValueError, "baseline changed"):
            target_plan.verify_protected(snapshot, self.target)

    def test_reuse_anchor_must_match_approved_file_and_symbol(self):
        self.file.write_text("total(amount)\nrefresh()")
        snapshot = self.inspect(decisions={
            "calc": dict(strategy="REUSE", file="service", symbol="total", reason="只读复用"),
            "other": dict(strategy="ADAPT", file="service", symbol="refresh", reason="包装适配")})
        target_plan.validate_reuse(snapshot, {
            "calc": dict(file="service", symbol="total", line=1),
            "other": dict(file="wrapper", symbol="update")})
        for anchor in (None, dict(file="new", symbol="total"), dict(file="service", symbol="refresh"),
                       dict(file="service", symbol="total", line=2),
                       dict(file="service", symbol="total", line=True),
                       dict(file="service", symbol="total", sha256="0" * 64)):
            with self.subTest(anchor=anchor), self.assertRaisesRegex(ValueError, "reuse anchor mismatch"):
                target_plan.validate_reuse(snapshot, {"calc": anchor})

    def test_stale_unresolved_and_ambiguous_decisions_are_rejected(self):
        self.file.write_text("total()")
        reuse = dict(strategy="REUSE", file="service", symbol="total", reason="已有实现")
        for delta in (dict(symbol="not_here"), dict(line=True), dict(line=2),
                      dict(sha256="c"*64), dict(reason=""), dict(file="missing"),
                      dict(regressionCaseIds=["unknown"]), dict(regressionCaseIds=["other", "other"]),
                      dict(capabilityId="absent"), dict(strategy="SKIP"), dict(extra=True)):
            with self.subTest(delta=delta), self.assertRaises(ValueError):
                self.inspect(decisions={"calc": dict(reuse, **delta)})
        with self.assertRaisesRegex(ValueError, "unknown target decision"):
            self.inspect(decisions={"unknown": reuse})
        with self.assertRaisesRegex(ValueError, "invalid target decision fields"):
            self.inspect(capabilities={"one": dict(kind="api", file="service", symbol="total")},
                         decisions={"calc": dict(reuse, capabilityId="one")})
        snapshot = self.inspect(decisions={"calc": dict(strategy="BLOCKED", reason="缺少依赖")})
        self.assertEqual(snapshot["issues"], [dict(caseId="calc", reason="target-capability-blocked")])
