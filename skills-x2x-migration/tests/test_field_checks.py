"""Field-level collection planning and remeasurement from frozen observations."""
import copy
import json
from pathlib import Path
import sys
import unittest

ENTRY = Path(__file__).resolve().parents[1] / "x2x-migration/x2x-migration-orchestrator"
sys.path.insert(0, str(ENTRY / "scripts"))
import field_checks as fields


def rule(expected, **options):
    selector = dict(id="number")
    return dict(dict(source=selector, target=selector, expected=expected), **options)


def case(**checks):
    return dict(id="cart", fieldChecks=checks)


def prices(*values):
    return dict(id="catalog", children=[
        dict(itemKey=f"row{i}", children=[dict(attributes=dict(id="number", text=value))])
        for i, value in enumerate(values)])


class FieldChecks(unittest.TestCase):
    def test_documented_field_rules_with_different_platform_selectors(self):
        doc = (ENTRY / "references/field-checks.md").read_text()
        spec = json.loads(doc.split("```json\n", 1)[1].split("```", 1)[0])
        for side, identifier in (("source", "amount"), ("target", "quantity")):
            def cart(count):
                return dict(id="cart", children=[
                    dict(itemKey="book", children=[
                        dict(id="title", text="图书"), dict(id=identifier, value=count)]),
                    dict(itemKey="pen", children=[dict(id="title", text="文具")])])

            self.assertEqual(fields.verify(spec, side, cart(2), cart(1))["status"], "PASS")
            self.assertEqual(fields.verify(spec, side, cart(1), cart(1))["status"], "FAIL")

    def test_contract_rejects_missing_selector_oracle_and_unsafe_absence(self):
        for checks in [None, {}, {"": rule(False)}, {"x": {"expected": "abc"}},
                       {"x": rule(["x"])}, {"x": rule("x", kind="unknown")},
                       {"x": rule(True, kind="count")}, {"x": rule(0, kind="exists")},
                       {"x": rule([], kind="list")}, {"x": rule([float("nan")], kind="list")},
                       {"x": rule("", hide=True)}, {"x": rule(None, source={"id": " "})},
                       {"x": rule(False, kind="exists")}, {"x": rule(0, kind="count")},
                       {"x": rule(1, kind="count", before=0)}]:
            with self.subTest(checks=checks), self.assertRaises(ValueError):
                fields.validate(dict(fieldChecks=checks))
        generic = dict(id="plain")
        fields.validate(generic)
        self.assertEqual(fields.request(generic, "source"), {})
        self.assertFalse(fields.needs_before(generic))

    def test_preflight_aggregates_both_sides_and_keeps_zero_count_probes(self):
        spec = case(price=rule("1.00", before="…"))
        spec.update(actions=[dict(type="tap")],
                    behaviorEvidence=dict(channels={"submit": 0}, effects=[], navigation=[]))
        sides = dict(source=dict(capabilities=["logic"], fieldCapabilities=dict(
            attributes=["id"], probes=[], navigation=False, actions=[], beforeTree=False)),
            target=dict(capabilities=["tree"], fieldCapabilities=dict(nodeIds=[])))
        report = fields.preflight([spec], sides)
        self.assertEqual(report["status"], "GAPS")
        gaps = {(v["side"], v["capability"]) for v in report["issues"]}
        self.assertEqual(gaps, {("source", name) for name in
            ["capabilities", "attributes", "beforeTree", "probes", "actions", "navigation"]}
            | {("target", "nodeIds")})
        self.assertNotIn("1.00", json.dumps(report))
        self.assertNotIn("number", json.dumps(report))

    def test_unknown_capabilities_never_assert_device_support(self):
        report = fields.preflight([case(price=rule(0))], dict(source=dict(capabilities=["tree"])))
        self.assertEqual(report["status"], "READY")
        self.assertEqual({r["side"] for r in report["pending"]}, {"source", "target"})
        self.assertEqual({r["reason"] for r in report["pending"]}, {"undeclared", "needs-observation"})
        for bad in [{"navigation": 1}, {"nodeIds": "price"}, {"unknown": []}]:
            with self.assertRaises(ValueError):
                fields.preflight([case(price=rule(0))], dict(source=dict(fieldCapabilities=bad)))

    def test_existing_business_case_can_check_explicit_probe_support_without_ui(self):
        specs = [dict(id="cancel", actions=["cancel"],
                      behaviorEvidence=dict(channels={"submit": 0}, effects=[]))]
        report = fields.preflight(specs, dict(target=dict(fieldCapabilities=dict(
            actions=["cancel"], probes=[]))))
        self.assertEqual(report["issues"], [dict(caseId="cancel", side="target", field="submit",
                                                 capability="probes", reason="unsupported")])
        self.assertTrue(any(r["side"] == "source" and r["reason"] == "undeclared"
                            for r in report["pending"]))

    def test_collection_request_excludes_before_after_values_and_other_side(self):
        spec = case(price=rule("final", before="initial", target=dict(id="total")))
        self.assertTrue(fields.needs_before(spec))
        self.assertEqual(fields.request(spec, "target"), {"price": dict(
            selector={"id": "total"}, beforeTree=True, kind="value", attribute="text")})
        self.assertEqual(fields.verify(spec, "target", dict(id="total", text="final"),
                                       dict(id="total", text="initial"))["status"], "PASS")

    def test_zero_false_null_and_unexported_attribute(self):
        spec = case(progress=rule(0, attribute="progress"), checked=rule(False, attribute="checked"),
                    hint=rule(None, attribute="hint"), label=rule(""))
        node = dict(id="number", progress=0, checked=False, hint=None, text="")
        self.assertEqual(fields.verify(spec, "source", node)["status"], "PASS")
        for node2 in [dict(node, progress="0"), dict(node, progress=False),
                      dict(node, progress=0.0), dict(node, hint="")]:
            self.assertEqual(fields.verify(spec, "source", node2)["status"], "FAIL")
        # A malformed boolean makes the tree unusable as evidence.
        self.assertEqual(fields.verify(spec, "source", dict(node, checked=0))["status"], "BLOCKED")
        for key in ("progress", "hint", "checked"):
            other = node.copy()
            del other[key]
            self.assertEqual(fields.verify(spec, "source", other)["status"], "BLOCKED")

    def test_list_preserves_order_duplicates_and_strict_types(self):
        spec = case(labels=rule(["A", "B", "A"], kind="list"))
        ordered = prices("A", "B", "A")
        self.assertEqual(fields.verify(spec, "source", ordered)["status"], "PASS")
        for values in [("A", "A", "B"), ("A", "B"), ("A", None, "A")]:
            self.assertEqual(fields.verify(spec, "target", prices(*values))["status"], "FAIL")
        del ordered["children"][1]["children"][0]["attributes"]["text"]
        self.assertEqual(fields.verify(spec, "source", ordered)["status"], "BLOCKED")

    def test_absence_requires_the_correct_visible_container(self):
        selector = dict(within="catalog", id="number")
        checks = {kind: rule(expected, source=selector, target=selector, kind=kind)
                  for kind, expected in (("count", 0), ("exists", False), ("list", []))}
        empty = dict(children=[prices(), dict(id="number", text="unrelated")])
        self.assertEqual(fields.verify(case(**checks), "target", empty)["status"], "PASS")
        self.assertEqual(fields.verify(case(**checks), "target", prices("value"))["status"], "FAIL")
        for invalid in [dict(children=[prices(), prices()]), dict(id="other"),
                        dict(prices(), hidden=True), dict(prices(), children=[dict(opaque=True)])]:
            self.assertEqual(fields.verify(case(**checks), "target", invalid)["status"], "BLOCKED")

    def test_row_identity_is_inherited_and_ambiguous_rows_block(self):
        selector = dict(within="catalog", itemKey="row0", id="number")
        spec = case(price=rule("value", source=selector, target=selector))
        data = prices("value", "other")
        data["children"].reverse()
        self.assertEqual(fields.verify(spec, "target", data)["status"], "PASS")
        data["children"][0]["itemKey"] = "row0"
        self.assertEqual(fields.verify(spec, "target", data)["status"], "BLOCKED")
        self.assertEqual(fields.verify(case(label=rule("value")), "target", data)["status"], "BLOCKED")

    def test_hidden_offscreen_private_and_opaque_nodes(self):
        spec = case(title=rule("ok"))
        tree = prices("ok")
        tree["children"].extend([dict(id="number", hidden=True), dict(id="number", visible=False),
                                 dict(id="number", bounds=[101, 0, 120, 40])])
        self.assertEqual(fields.verify(spec, "source", tree, viewport=dict(width=100, height=100))
                         ["status"], "PASS")
        for broken in (dict(prices("secret"), password=True), dict(role="canvas", id="number"),
                       dict(attributes={"id": "number"}, text="private"), {"id": "number", "text": {}}):
            result = fields.verify(spec, "source", broken)
            self.assertEqual(result["status"], "BLOCKED")
            self.assertNotIn("secret", json.dumps(result))

    def test_row_keys_use_the_same_normalization_as_the_interaction_inventory(self):
        selector = dict(within="catalog", itemKey="row0", id="number")
        spec = case(price=rule("value", source=selector, target=selector))
        tree = prices("other", "value")
        tree["children"][0]["children"][0]["id"] = "unrelated"
        tree["children"][1]["itemKey"] = " row0 "
        self.assertEqual(fields.verify(spec, "target", tree)["status"], "BLOCKED")
        tree["children"].pop(0)
        self.assertEqual(fields.verify(spec, "target", tree)["status"], "PASS")

    def test_opaque_surface_outside_selector_scope_only_affects_the_whole_tree(self):
        from interaction_coverage import compare
        selector = dict(within="catalog", id="number")
        spec = case(price=rule("ok", source=selector, target=selector))
        tree = dict(children=[dict(role="canvas"), dict(prices("ok"), clickable=True)])
        self.assertEqual(fields.verify(spec, "target", tree)["status"], "PASS")
        self.assertEqual(compare(tree, tree)["status"], "BLOCKED")
        tree["opaque"] = True
        self.assertEqual(fields.verify(spec, "target", tree)["status"], "BLOCKED")

    def test_parent_disables_child_even_when_adapter_uses_boolean_strings(self):
        spec = case(available=rule(False, attribute="enabled"))
        for enabled in (True, "True", "true"):
            tree = dict(enabled=False, children=[dict(id="number", enabled=enabled)])
            self.assertEqual(fields.verify(spec, "source", tree)["status"], "PASS")
            self.assertEqual(fields.verify(case(value=rule(enabled, attribute="enabled")),
                                           "target", tree)["status"], "FAIL")

    def test_before_state_and_reported_values_are_rechecked(self):
        spec = case(title=rule("final", before="initial"))
        before, after = prices("initial"), prices("final")
        untouched = copy.deepcopy((spec, after, before))
        self.assertEqual(fields.verify(spec, "target", after, before, {"title": "final"})["status"], "PASS")
        self.assertEqual((spec, after, before), untouched)
        for prior, reported in [(None, {}), (before, {}), (prices("else"), {"title": "final"}),
                                (before, {"title": "final", "unexpected": 1}), (before, {"title": "secret"})]:
            result = fields.verify(spec, "target", after, prior, reported)
            self.assertEqual(result["status"], "BLOCKED")
            self.assertNotIn("secret", json.dumps(result))
            self.assertNotIn("final", json.dumps(result))
        self.assertEqual(fields.verify(spec, "target", prices("else"), before)["status"], "FAIL")
        self.assertEqual(fields.verify(spec, "target", prices("else"), before,
                                       {"title": "final"})["status"], "BLOCKED")
