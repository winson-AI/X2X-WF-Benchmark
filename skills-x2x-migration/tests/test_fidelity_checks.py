"""Frozen component mappings and temporal media comparisons."""
from copy import deepcopy
import json
from pathlib import Path
import sys
import tempfile
import unittest
import zlib

ENTRY = Path(__file__).resolve().parents[1] / "x2x-migration/x2x-migration-orchestrator"
sys.path.insert(0, str(ENTRY / "scripts"))
import audit_findings
import evidence
import fidelity_checks as fidelity
import governance as gov

try:
    from PIL import Image
except ImportError:
    Image = None


def example():
    doc = (ENTRY / "references/fidelity-checks.md").read_text()
    return json.loads(doc.split("```json\n")[1].split("```")[0])


class LayoutChecks(unittest.TestCase):
    def setUp(self):
        self.spec = example()
        fidelity.validate(self.spec)
        self.source = dict(id="list", role="list", bounds=[0, 0, 100, 80], scrollable=True,
                           scrollOffset=0, children=[
                               dict(id="buy", role="button", bounds=[1, 2, 16, 12], clickable=True,
                                    enabled=True, selected=False, itemKey="book", fontSize=12)])
        self.button = dict(id="host", role="row", bounds=[1, 2, 16, 12], clickable=True, enabled=True,
                           selected=False, itemKey="book", fontSize=12, children=[
                               dict(id="caption", role="text", bounds=[2, 3, 15, 11])])
        self.target = dict(self.source, id="catalog", role="column", children=[dict(children=[self.button])])

    def check_pair(self, source=None, target=None):
        def collect(side, tree):
            return fidelity.observe(None, self.spec, side, {}, tree, None)
        result = fidelity.compare(self.spec, collect("source", source or self.source),
                                  collect("target", target or self.target))
        return result["layoutChecks"]

    def test_semantic_fields_bind_real_group_members_and_retain_host_checks(self):
        import case_quality
        rule = self.spec["layoutChecks"]
        old = deepcopy(rule)
        item = rule["components"][1]
        item["semanticFields"] = {"caption": dict(source=dict(member="buy", attribute="label"),
                                                   target=dict(member="caption", attribute="text"))}
        fidelity.validate(self.spec)
        self.assertTrue(case_quality.retains_fidelity("layoutChecks", old, rule))
        self.assertFalse(case_quality.retains_fidelity("layoutChecks", rule, old))
        self.source["children"][0]["label"] = "pay"
        caption = self.button["children"][0]
        with self.assertRaisesRegex(ValueError, "semantic value"):
            self.check_pair()
        caption["text"] = "pay"
        self.assertEqual(self.check_pair()["status"], "PASS")
        caption["text"] = "private-content"
        result = self.check_pair()
        self.assertEqual(result["issues"][0]["attribute"], "caption")
        self.assertNotIn("private-content", json.dumps(result))
        item["semanticFields"]["caption"]["target"]["member"] = "catalog"
        with self.assertRaisesRegex(ValueError, "semantic member"):
            fidelity.validate(self.spec)

    def test_alias_cannot_multiply_host_measurements_or_change_transition_binding(self):
        import case_quality
        spec = dict(self.spec, actionChecks=[dict(id="submit")])
        rule = spec["layoutChecks"]
        item = rule["components"][1]
        field = dict(source=dict(member="buy", attribute="fontSize"),
                     target=dict(member="host", attribute="fontSize"))
        def claims():
            return {gov.digest(c) for c in case_quality.measurement_claims(self.spec)}
        original = claims()
        item["semanticFields"] = {"size": field}
        with self.assertRaisesRegex(ValueError, "duplicate semantic"):
            fidelity.validate(spec)
        del item["attributes"]
        fidelity.validate(spec)
        self.assertEqual(original, claims())
        rule["transitions"] = [deepcopy(item)]
        field["target"]["member"] = "caption"
        with self.assertRaisesRegex(ValueError, "transition semantic"):
            fidelity.validate(spec)

    def test_slice_baseline_obligations_survive_truncated_runtime_inventory(self):
        import dom_coverage as dom
        spec = dict(id="slice-path", stateId="checkout")
        entries = dom.inventory(spec, [("after", dict(id="fee", role="status"))], None)
        obligations = list(dom.obligations(spec, entries))
        report = dict(evidenceStatus="CURRENT", scope=dict(reviewCandidates=[]),
                      paths=[dict(id="slice-path", caseId="pay", status="PASS",
                                  dimensions=dict(DOM=dict(status="PASS")))])
        dom.reconcile(report, {}, {"slice-path": dict(domObligations=obligations)})
        dom.reconcile(report, {}, {"slice-path": dict(domObligations=obligations)})
        pending, = report["scope"]["reviewCandidates"]
        self.assertEqual(pending["caseId"], "pay")
        self.assertEqual(pending["id"], obligations[0]["id"])

    def test_tree_only_obligations_keep_opaque_boundaries_and_ignore_passwords(self):
        import dom_coverage as dom
        spec = dict(id="page", channels=["tree"])
        tree = dict(children=[dict(role="text", id="price"), dict(role="canvas"),
                              dict(role="password", children=[dict(role="surface")]),
                              dict(id="btn", business=True, clickable=True, role="button")])
        rows = dom.inventory(spec, [("after", tree)], None)
        tasks = list(dom.obligations(spec, rows))
        self.assertCountEqual([r["reason"] for r in tasks], ["opaque-dom", "unmapped-dom", "unmapped-dom"])
        self.assertEqual(tasks[0]["remediation"], "COLLECT_SOURCE")
        self.assertEqual(len({r["id"] for r in tasks}), 3)

    def test_prior_dom_repairs_require_current_mapped_frame_and_joint_pass(self):
        import dom_coverage as dom
        spec = dict(id="page", channels=["tree"])
        title = dict(id="title", role="text")
        bound = dict(spec, layoutChecks=dict(components=[dict(id="title", source=[title])]))
        entries = dom.inventory(bound, [("after", title)], None)
        for tree in (title, dict(role="canvas"), dict(role="text"), dict(children=False)):
            old, = dom.review(spec, dom.inventory(spec, [("after", tree)], None))
            for status, rows, closed in (("FAIL", entries, False), ("PASS", [], False),
                                         ("PASS", [dict(entries[0], frame="before")], False),
                                         ("PASS", [dict(entries[0], state="other")], False),
                                         ("PASS", entries, True)):
                report = dict(evidenceStatus="CURRENT", scope=dict(reviewCandidates=[]),
                              previousIteration=dict(reviewCandidates=[old]),
                              paths=[dict(id="page", status="PASS", dimensions=dict(
                                  DOM=dict(status="PASS"), UI=dict(status=status), Path=dict(status="N/A")))])
                dom.reconcile(report, {"page": rows})
                self.assertEqual(not report["scope"]["reviewCandidates"], closed)

    def test_partial_checkpoint_inventory_is_not_full_component_coverage(self):
        import dom_coverage as dom
        import joint_assessment as joint
        title = dict(id="title", role="text")
        fee = dict(id="fee", role="text")
        layout = dict(components=[dict(id="title", step="open", source=[title], target=[title])])
        spec = dict(id="pay", actions=["open"], actionChecks=[dict(id="open")], layoutChecks=layout)
        self.assertTrue(list(joint._schedule(spec, True))[0][-1]["DOM"])
        tree = dict(children=[title, dict(fee, text="123.45"), dict(password=True, children=[fee])])
        frames = [("before", {}), ("after", tree)]
        entries = dom.inventory(spec, frames, None)
        candidate, = dom.review(spec, entries)
        self.assertEqual(candidate["step"], "open")
        self.assertEqual(candidate["changes"], ["appeared"])
        self.assertNotIn("123.45", json.dumps(entries))
        self.assertFalse(dom.addressed(candidate, spec))
        layout["components"].append(dict(id="price", step="other", source=[fee], target=[fee]))
        self.assertFalse(dom.addressed(candidate, spec))
        layout["components"][-1]["step"] = "open"
        self.assertTrue(dom.addressed(candidate, spec))
        self.assertTrue(dom.addressed(dict(candidate, pathId="slice-path", state="slice-path", caseId="pay"), spec))
        self.assertFalse(dom.addressed(candidate, dict(spec, stateId="other")))
        self.assertFalse(dom.addressed(candidate, dict(spec, id="other")))
        self.assertFalse(list(dom.review(spec, dom.inventory(spec, frames, None))))

    def test_inventory_clips_passive_content_to_frozen_viewport(self):
        import runtime_coverage
        size = dict(width=10, height=10)
        tree = dict(id="note", role="text", bounds=[11, 1, 14, 5])
        for spec, viewport in ((dict(self.spec, id="pay", viewport=size), None),
                               (dict(self.spec, id="pay"), size)):
            tracker = runtime_coverage.Coverage([spec])
            tracker.observe(spec, "source", {}, tree, None, viewport=viewport)
            self.assertEqual(tracker.observed["pay", "source"]["dom"], [])

    def test_component_bindings_keep_source_fact_target_and_frame(self):
        import dom_coverage
        case = dict(self.spec, id="pay", anchor=dict(file="view", symbol="render"))
        case["layoutChecks"]["components"][0]["factRef"] = "total"
        project = dict(factChecks=dict(pay=dict(total=dict(file="price", line=3, symbol="cost"))),
                       target=dict(decisions=dict(pay=dict(strategy="ADAPT", file="screen", symbol="show"))),
                       targetBindings=dict(total=[dict(file="model",symbol="price")]))
        first, second = dom_coverage.bindings(case, project)
        self.assertEqual(first["sourceAnchor"]["line"], 3)
        self.assertEqual(first["targetSites"][0]["file"], "model")
        self.assertEqual(second["sourceAnchor"], case["anchor"])
        self.assertEqual(second["targetDecision"]["strategy"], "ADAPT")

    def test_transition_cannot_reassign_either_side_at_a_step(self):
        spec = dict(self.spec, actionChecks=[dict(id="submit")])
        rule = spec["layoutChecks"]
        component = rule["components"][1]
        rule["transitions"] = [deepcopy(component)]
        component["step"] = "submit"
        fidelity.validate(spec)
        for side in ("source", "target"):
            changed = deepcopy(spec)
            changed["layoutChecks"]["transitions"][0][side][0]["id"] = "copy"
            with self.assertRaisesRegex(ValueError, "conflicting transition"):
                fidelity.validate(changed)

    def test_composite_identity_claims_preserve_pairing_without_field_order(self):
        import case_quality
        groups = []
        for name in ("row", "detail"):
            fields = {}
            for key in ("tenant", "sku"):
                ref = dict(member=name, attribute=key)
                fields[key] = dict(source=ref, target=ref)
            selector = dict(id=name, role="text")
            groups.append(dict(id=name, semanticFields=fields, identityFields=list(fields),
                               source=[selector], target=[selector]))
        link = {"from": dict(component="row"), "to": dict(component="detail", step="open")}
        rule = dict(transitions=groups, identityLinks=[link])
        def signature():
            return gov.digest(next(case_quality._fidelity_claims(dict(layoutChecks=rule), {"open": 0}, False)))
        original = signature()
        groups[0]["identityFields"].reverse()
        self.assertEqual(original, signature())
        fields = groups[1]["semanticFields"]
        fields["tenant"], fields["sku"] = fields["sku"], fields["tenant"]
        self.assertNotEqual(original, signature())

    def test_cross_component_identity_uses_source_at_declared_boundaries(self):
        def component(name):
            selector = dict(id=name, role="text")
            ref = dict(member=name, attribute="key")
            return dict(id=name, source=[selector], target=[selector], identityFields=["object"],
                        semanticFields=dict(object=dict(source=ref, target=ref)))
        row, detail = component("row"), component("detail")
        link = {"from": dict(component="row"), "to": dict(component="detail", step="open")}
        rule = dict(components=[dict(id="detail", source=detail["source"], target=detail["target"])],
                    transitions=[row, detail], identityLinks=[link])
        spec = dict(layoutChecks=rule, actionChecks=[dict(id="open")])
        fidelity.validate(spec)
        def observe(side, key):
            start = dict(id="row", role="text", bounds=[0,0,2,2], key="A")
            end = dict(start, id="detail", key=key)
            trace = dict(frames=[dict(tree=start), dict(tree=end)])
            return fidelity.observe(None, spec, side, dict(actionEvidence=trace), end, None)
        with self.assertRaisesRegex(ValueError, "source business identity"):
            observe("source", "B")
        report = fidelity.compare(spec, observe("source", "A"), observe("target", "B"))
        self.assertEqual(report["layoutChecks"]["issues"][0]["kind"], "identity-link")
        link["from"]["step"] = "open"
        with self.assertRaisesRegex(ValueError, "incompatible identity"):
            fidelity.validate(spec)

    def test_business_identity_tracks_reused_render_instances_and_returns(self):
        spec = dict(self.spec, actionChecks=[dict(id="next"), dict(id="back")])
        item = deepcopy(spec["layoutChecks"]["components"][1])
        item["semanticFields"] = dict(product=dict(source=dict(member="buy", attribute="sku"),
                                                   target=dict(member="caption", attribute="code")))
        item["identityFields"] = ["product"]
        spec["layoutChecks"]["transitions"] = [item]
        fidelity.validate(spec)
        def sample(side, ids):
            frames = []
            for value in ids:
                tree = deepcopy(self.source if side == "source" else self.target)
                host = tree["children"][0]
                if side == "source":
                    host["sku"] = value
                else:
                    host["children"][0]["children"][0]["code"] = value
                frames.append(dict(tree=tree))
            return fidelity.observe(None, spec, side, dict(actionEvidence=dict(frames=frames)), tree, None)
        baseline = sample("source", ["private-A", "private-B", "private-A"])
        result = fidelity.compare(spec, baseline, sample("target", ["private-A"]*3))["layoutChecks"]
        self.assertEqual(result["status"], "FAIL")
        self.assertEqual(result["issues"][0]["kind"], "business-identity")
        self.assertEqual(result["issues"][0]["step"], "next")
        self.assertEqual([r["event"] for r in result["sourceIdentity"]], ["appeared", "replaced", "returned"])
        self.assertNotIn("private-", json.dumps(result))
        target = sample("target", ["private-A", "private-B", "private-A"])
        self.assertEqual(fidelity.compare(spec, baseline, target)["layoutChecks"]["status"], "PASS")
        for invalid in (" ", True, 1.0):
            with self.assertRaisesRegex(ValueError, "business identity"):
                sample("source", [invalid]*3)
        item["identityFields"] = ["unknown"]
        with self.assertRaisesRegex(ValueError, "business identity"):
            fidelity.validate(spec)

    def test_transition_uses_every_frame_and_does_not_trust_target_only_evidence(self):
        import case_quality
        spec = dict(self.spec, actionChecks=[dict(id="submit")])
        rule = spec["layoutChecks"]
        old = deepcopy(rule)
        rule["transitions"] = [deepcopy(rule["components"][1])]
        fidelity.validate(spec)
        self.assertTrue(case_quality.retains_fidelity("layoutChecks", old, rule))
        self.assertFalse(case_quality.retains_fidelity("layoutChecks", rule, old))
        def observe(side, initial):
            final = self.source if side == "source" else self.target
            row = dict(actionEvidence=dict(frames=[dict(tree=initial),dict(tree=final)]))
            return fidelity.observe(None, spec, side, row, final, None)
        baseline = observe("source", self.source)
        self.assertEqual(fidelity.compare(spec, baseline, observe("target", self.target))["layoutChecks"]["status"], "PASS")
        result = fidelity.compare(spec, baseline, observe("target", {}))["layoutChecks"]
        self.assertEqual(result["issues"][0]["phase"], "before")
        rule["transitions"][0]["source"][0]["id"] = "absent"
        with self.assertRaisesRegex(ValueError, "unobserved source"):
            observe("source", {})

    def test_source_layout_survives_json_and_detects_state_drift(self):
        import source_reference
        def reference():
            measured = fidelity.observe(None, self.spec, "source", {}, self.source, None)
            return source_reference.snapshot(self.spec, {}, {}, measured)
        old = json.loads(json.dumps(reference()))
        self.assertEqual(source_reference.differences(old, reference(), None, None), [])
        added = reference()
        added["layout"][0][2]["attributes"]["caption"] = gov.digest("value")
        self.assertFalse(source_reference.inherit(old, added, None, None))
        self.assertEqual(source_reference.differences(added, reference(), None, None), ["layout"])
        self.source["children"][0]["selected"] = True
        self.assertEqual(source_reference.differences(old, reference(), None, None), ["layout"])

    def test_source_layout_inherits_the_original_geometry_across_rounds(self):
        import source_reference
        from copy import deepcopy
        self.spec["layoutChecks"]["tolerancePx"] = 2
        measured = fidelity.observe(None, self.spec, "source", {}, self.source, None)
        original = source_reference.snapshot(self.spec, {}, {}, measured)
        def shift(distance):
            ref = deepcopy(original)
            for _, _, item in ref["layout"]:
                for key in ("bounds", "visible", "hit"):
                    if item[key]:
                        item[key] = [coord + distance for coord in item[key]]
            return ref
        middle = shift(2)
        self.assertEqual(source_reference.inherit(original, middle, None, None), [])
        self.assertEqual(source_reference.inherit(middle, shift(4), None, None), ["layout"])

    def test_public_xywh_and_unit_mapping_preserve_edge_checks(self):
        self.spec["viewport"] = [100, 80]
        self.target["rectFormat"] = "xywh"
        self.button["bounds"] = [1, 2, 15, 10]
        self.button["children"][0]["bounds"] = [2, 3, 13, 8]
        self.assertEqual(self.check_pair()["status"], "PASS")
        self.button.update(coordinateSpace="logical", boundsUnit="dp",
                           logicalViewport=[50, 40], bounds=[0.5, 1, 7.5, 5])
        self.button["children"][0].update(coordinateSpace="normalized", boundsUnit="ratio",
                                         bounds=[0.02, 0.0375, 0.13, 0.1])
        self.assertEqual(self.check_pair()["status"], "PASS")
        self.spec["layoutChecks"]["tolerancePx"] = 2
        # x and width each move by two physical pixels. The right edge drifts by four.
        self.button["bounds"] = [1.5, 1, 8.5, 5]
        self.assertIn("bounds", [i["kind"] for i in self.check_pair()["issues"]])
        self.button["boundsUnit"] = "px"
        with self.assertRaises(ValueError):
            self.check_pair()

    def test_xywh_region_duplicate_is_not_additional_measurement(self):
        spec = dict(visualChecks=dict(regions=[dict(id="item", bounds=[3, 2, 4, 5], rectFormat="xywh")]),
                    viewport=[7, 7])
        fidelity.validate(spec)
        self.assertEqual(list(fidelity.distinct_regions(spec)), [("crop", [3, 2, 7, 7])])
        with self.assertRaisesRegex(ValueError, "outside viewport"):
            fidelity.validate(dict(spec, viewport=[6, 7]))

    def test_grouped_mapping_works_both_directions_without_modifying_channel(self):
        original = deepcopy(self.target)
        self.assertEqual(self.check_pair()["status"], "PASS")
        self.assertEqual(original, self.target)
        self.assertFalse(gov.same(self.source, self.target))
        for component in self.spec["layoutChecks"]["components"]:
            component["source"], component["target"] = component["target"], component["source"]
        fidelity.validate(self.spec)
        self.assertEqual(self.check_pair(self.target, self.source)["status"], "PASS")
        self.assertEqual(fidelity.required_channels(self.spec), {"tree"})

    def test_role_state_ownership_binding_clipping_and_constraints(self):
        for patch, kind in [({"role": "panel"}, "role"), ({"enabled": False}, "state"),
                            ({"selected": True}, "state"), ({"visible": False}, "visibility"),
                            ({"itemKey": "another"}, "visibility"), ({"clickable": False}, "owner"),
                            ({"fontSize": 12.0}, "attribute"), ({"bounds": [1, 2, 25, 12]}, "bounds")]:
            with self.subTest(patch=patch):
                original = self.button.copy()
                self.button.update(patch)
                self.assertIn(kind, [i["kind"] for i in self.check_pair()["issues"]])
                self.button.clear()
                self.button.update(original)
        self.button["children"][0]["clickable"] = True
        self.assertEqual(self.check_pair()["issues"][0]["kind"], "owner")

    def test_hierarchy_scroll_and_relative_gaps_cannot_hide_in_global_tolerance(self):
        body = dict(self.target, children=[], scrollOffset=2, scrollable=False)
        result = self.check_pair(target=dict(children=[body, self.button]))
        self.assertTrue({"parents", "attribute", "owner"} <= {r["kind"] for r in result["issues"]})
        self.spec["layoutChecks"]["tolerancePx"] = 1
        self.target["bounds"] = [1, 0, 100, 80]
        self.button["bounds"] = [0, 2, 16, 12]
        self.assertEqual([r["kind"] for r in self.check_pair()["issues"]], ["relation"])

    def test_joint_layout_adds_a_measured_relation_across_previously_separate_components(self):
        self.target["bounds"] = [1, 0, 100, 80]
        self.button["bounds"] = [0, 2, 16, 12]
        a, b = self.spec["layoutChecks"]["components"]
        paths = []
        for name, components in (("a", [a]), ("b", [b]), ("joint", [a, b])):
            self.spec = dict(id=name, acceptanceId="cart", acceptanceCheckId="scan", kind="ui-runtime",
                             target="app", input={}, layoutChecks=dict(tolerancePx=1, components=components))
            evidence.require_ready([self.spec])
            paths.append(self.spec)
            checks = self.check_pair()
            if name != "joint":
                self.assertEqual(checks["status"], "PASS")
            else:
                self.assertEqual([r["kind"] for r in checks["issues"]], ["relation"])
        finding = dict(acceptanceIds=["cart"], conditions={"a": {}, "b": {}})
        self.assertFalse(audit_findings._test_missing(finding, dict(paths=paths)))

    def test_group_bounds_cannot_hide_a_smaller_hit_region_or_an_extra_button(self):
        self.button["bounds"] = [7, 5, 9, 9]
        self.button["children"][0]["bounds"] = [1, 2, 16, 12]
        self.assertEqual([r["kind"] for r in self.check_pair()["issues"]], ["hit-region"])
        self.button["bounds"] = [1, 2, 16, 12]
        self.button["children"][0]["role"] = "button"
        self.spec["layoutChecks"]["components"][1]["target"][1]["role"] = "button"
        self.assertEqual(self.check_pair()["issues"][0]["kind"], "owner")

    def test_unreported_button_actions_or_check_state_cannot_establish_equivalence(self):
        control = self.source["children"][0]
        del control["clickable"], self.button["clickable"]
        with self.assertRaisesRegex(ValueError, "action"):
            self.check_pair()
        for node, selector in ((control, "source"), (self.button, "target")):
            node.update(role="checkbox", checkable=True)
            self.spec["layoutChecks"]["components"][1][selector][0]["role"] = "checkbox"
        with self.assertRaisesRegex(ValueError, "checked"):
            self.check_pair()
        control["checked"] = self.button["checked"] = False
        self.assertEqual(self.check_pair()["status"], "PASS")

    def test_adjacent_controls_must_not_overlap_even_with_position_tolerance(self):
        self.spec["layoutChecks"]["tolerancePx"] = 1
        neighbor = dict(id="next", role="text")
        self.spec["layoutChecks"]["components"].append(
            dict(id="neighbor", source=[neighbor], target=[neighbor]))
        self.source["children"].append(dict(neighbor, bounds=[16, 2, 25, 12]))
        self.target["children"].append(dict(neighbor, bounds=[15, 2, 25, 12]))
        self.assertEqual(self.check_pair()["issues"],
                         [dict(kind="relation", component="neighbor", other="purchase")])
        self.target["children"][-1]["bounds"] = [17, 2, 25, 12]
        self.assertEqual(self.check_pair()["status"], "PASS")

    def test_missing_source_evidence_private_opaque_or_ambiguous_nodes_block(self):
        for patch in (dict(password=True), dict(opaque=True), dict(fontSize=None),
                      dict(children=[deepcopy(self.button)])):
            with self.subTest(patch=patch), self.assertRaises(ValueError):
                self.check_pair(target=dict(self.target, children=[dict(self.button, **patch)]))
        with self.assertRaises(ValueError):
            self.check_pair(source=dict(self.source, children=[]))

    def test_intermediate_tree_is_recomputed_for_named_step(self):
        self.spec["actionChecks"] = [{"id": "open"}, {"id": "close"}]
        for component in self.spec["layoutChecks"]["components"]:
            component["step"] = "open"
        fidelity.validate(self.spec)
        def observe(side, tree):
            row = dict(actionEvidence=dict(frames=[{}, {"tree": tree}, {"tree": {}}]))
            return fidelity.observe(None, self.spec, side, row, {}, None)
        self.button["enabled"] = False
        report = fidelity.compare(self.spec, observe("source", self.source), observe("target", self.target))
        self.assertEqual(report["layoutChecks"]["issues"][0]["step"], "open")

    def test_mapping_must_be_unambiguous_and_consistent(self):
        for patch in (dict(source=[]), dict(target=[dict(id="host")]), dict(step="unknown"),
                      dict(attributes=["x", "x"]), dict(factRef="undeclared"), dict(id=""),
                      dict(source=[dict(id="a", role="x"), dict(id="b", role="y")])):
            spec = deepcopy(self.spec)
            spec["layoutChecks"]["components"][1].update(patch)
            with self.subTest(patch=patch), self.assertRaises(ValueError):
                fidelity.validate(spec)
        with self.assertRaises(ValueError):
            fidelity.validate(dict(self.spec, interactionCoverage=dict(idMap={"buy": "other"})))
        with self.assertRaises(ValueError):
            fidelity.validate(dict(self.spec, interactionCoverage=dict(idMap={"elsewhere": "caption"})))
        with self.assertRaises(ValueError):
            fidelity.validate(dict(layoutChecks={"components": []}))

    def test_frozen_viewport_and_row_disambiguation_also_apply_without_a_screenshot(self):
        self.target["children"].append(dict(itemKey="book", id="another", role="row"))
        with self.assertRaisesRegex(ValueError, "ambiguous layout item"):
            self.check_pair()
        self.target["children"].pop()
        self.spec["interactionCoverage"] = dict(viewport=dict(width=50, height=60))
        self.button["bounds"] = [60, 0, 80, 10]
        self.assertEqual(self.check_pair()["issues"][0]["kind"], "visibility")

    def test_reject_overridden_and_inconsistent_layout_viewports(self):
        small, full = dict(width=50, height=60), dict(width=100, height=80)
        self.spec["interactionCoverage"] = dict(viewport=small)
        with self.assertRaisesRegex(ValueError, "viewport"):
            fidelity.validate(dict(self.spec, viewport=full))
        for viewport in (full, {"width": True, "height": 60}, {}):
            with self.subTest(viewport=viewport), self.assertRaisesRegex(ValueError, "viewport"):
                fidelity.observe(None, self.spec, "source", {}, self.source, viewport)

    def test_slice_oracle_tracks_step_tree_and_visual_frames_across_retries(self):
        self.spec.update(actions=["open"], actionChecks=[dict(id="open")],
                         visualChecks=dict(frames=[dict(id="panel", step="open", offsetMs=0)]))
        self.spec["layoutChecks"]["components"][0]["step"] = "open"
        fidelity.validate(self.spec)
        row = dict(tree=dict(sha256="original"), screenshot=dict(sha256="screen"), after=dict(sha256="after"),
                   visualFrames=[dict(image=dict(sha256="image"))],
                   actionEvidence=dict(frames=[{}, {"tree": {"enabled": True}}]))
        baseline = fidelity.oracle(self.spec, row)
        row.update(runId="another", verificationId="new")
        self.assertEqual(fidelity.oracle(self.spec, row), baseline)
        self.assertNotEqual(fidelity.oracle(self.spec, dict(row, viewport=dict(width=5, height=5))), baseline)
        for content in (row["tree"], row["screenshot"], row["visualFrames"][0]["image"]):
            old = content["sha256"]
            content["sha256"] = "different"
            self.assertNotEqual(fidelity.oracle(self.spec, row), baseline)
            content["sha256"] = old
        row["actionEvidence"]["frames"][1]["tree"]["enabled"] = False
        self.assertNotEqual(fidelity.oracle(self.spec, row), baseline)
        self.assertIsNone(fidelity.oracle({}, {}))


class VisualChecks(unittest.TestCase):
    def setUp(self):
        self.spec = dict(actions=["submit"], actionChecks=[dict(id="submit")], factRefs=["action"],
                         visualChecks=dict(maxChangedPixelRatio=0.5, regions=[
                             dict(id="key", factRef="action", bounds=[0, 0, 1, 1], maxChangedPixelRatio=0)],
                             frames=[dict(id="loader", step="submit", offsetMs=15)]))
        fidelity.validate(self.spec)
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.root = Path(self.tmp.name).resolve()
        self.used = set()

    def store(self, name, pixel=None):
        path = self.root / name
        if pixel is None:
            path.write_bytes(name.encode())
        else:
            image = Image.new("RGBA", (2, 2), "white")
            image.putpixel((0, 0), pixel)
            image.save(path, "PNG")
        return dict(path=name, sha256=gov.sha(path))

    def capture(self, name, color=(255, 255, 255, 255)):
        video = self.store(name + "-video")
        identity = dict(runId=name, verificationId="test")
        record = dict(identity, frames=[dict(at=0), dict(at=60)],
                      steps=[dict(id="submit", triggerId=name, triggerAt=20)])
        frame = dict(identity, id="loader", step="submit", at=35, triggerId=name,
                     videoSha256=video["sha256"], image=self.store(name + "-loader", color))
        white = (255, 255, 255, 255)
        return dict(actionEvidence=record, visualFrames=[frame], video=video,
                    screenshot=self.store(name + "-initial", white), after=self.store(name + "-final", white))

    def observe(self, name, data, inline=False):
        return fidelity.observe(self.root, self.spec, name, data, None, dict(width=2, height=2),
                                inline=inline, claim=lambda path: evidence.claim_media(self.root, path, self.used))

    def test_request_is_sanitized_and_legacy_cases_are_unaffected(self):
        self.assertEqual(fidelity.request({}), {})
        self.assertEqual(fidelity.compare({}, {}, {}), {})
        self.assertEqual(fidelity.required_channels(self.spec), {"screenshot", "video", "after"})
        request = fidelity.request(self.spec)
        self.assertEqual(request, {"visualFrames": self.spec["visualChecks"]["frames"]})
        request["visualFrames"].clear()
        self.assertTrue(fidelity.request(self.spec)["visualFrames"])

    def test_invalid_region_time_and_threshold_rejected(self):
        rule = self.spec["visualChecks"]
        for patch in (dict(regions=[]), dict(deltaThreshold=True), dict(maxChangedPixelRatio=1),
                      dict(regions=[dict(id="empty", bounds=[1, 2, 1, 2])]),
                      dict(frames=rule["frames"] * 2), dict(frames=[]), dict(timeToleranceMs=-1),
                      dict(frames=[dict(id="bad", step="other", offsetMs=1)])):
            with self.subTest(patch=patch), self.assertRaises(ValueError):
                fidelity.validate(dict(self.spec, visualChecks=dict(rule, **patch)))
        rule["regions"][0]["bounds"] = [0, 0, 2, 3]
        with self.assertRaisesRegex(ValueError, "outside viewport"):
            fidelity.validate(dict(self.spec, viewport=dict(width=2, height=2)))

    @unittest.skipUnless(Image, "optional Pillow decoder")
    def test_region_rechecked_on_all_stills_including_transient_alpha(self):
        source = self.observe("source", self.capture("source"))
        target_data = self.capture("target", (255, 255, 255, 0))
        target_data["observations"] = {k: target_data.pop(k)["path"] for k in ("screenshot", "video", "after")}
        target = self.observe("target", target_data, inline=True)
        # Neither the whole timed frame nor the region on stills detects this issue alone.
        for omit in ("regions", "frames"):
            subset = deepcopy(self.spec)
            subset["visualChecks"].pop(omit)
            self.assertEqual(fidelity.compare(subset, source, target)["visualChecks"]["status"], "PASS")
        report = fidelity.compare(self.spec, source, target)["visualChecks"]
        self.assertEqual(len(report["measurements"]), 6)
        self.assertEqual(report["status"], "FAIL")
        self.assertEqual([r["frame"] for r in report["issues"]], ["loader"])
        self.assertEqual(report["issues"][0]["factRef"], "action")
        self.assertEqual(report["issues"][0]["step"], "submit")

    @unittest.skipUnless(Image, "optional Pillow decoder")
    def test_invalid_timeline_binding_reused_files_or_unbound_frames_block(self):
        row = self.capture("source")
        frame = row["visualFrames"][0]
        self.assertEqual(fidelity.references(row), [frame["image"]])
        for patch in (dict(id="extra"), dict(at=True), dict(at=36), dict(videoSha256="stale"),
                      dict(triggerId="other"), dict(step="other"), dict(runId="other"),
                      dict(image=dict(frame["image"], sha256="bad"))):
            with self.subTest(patch=patch), self.assertRaises(ValueError):
                self.observe("source", dict(row, visualFrames=[dict(frame, **patch)]))
        self.observe("source", row)
        with self.assertRaisesRegex(ValueError, "reused media"):
            self.observe("source", row)
        with self.assertRaisesRegex(ValueError, "incomplete"):
            self.observe("source", dict(row, visualFrames=[]))

    @unittest.skipUnless(Image, "optional Pillow decoder")
    def test_timeline_also_validates_actions_without_selected_frames(self):
        self.spec["actions"].append("retry")
        self.spec["actionChecks"].append(dict(id="retry"))
        row = self.capture("source")
        row["actionEvidence"]["steps"].append(dict(id="retry", triggerAt=59))
        row["actionEvidence"]["frames"].append(dict(at=90))
        with self.assertRaisesRegex(ValueError, "invalid action timeline"):
            self.observe("source", row)
        row["actionEvidence"]["steps"][-1]["triggerAt"] = 65
        self.spec["visualChecks"]["timeToleranceMs"] = 1
        row["visualFrames"][0]["at"] = 36
        self.spec["actionChecks"][0]["trigger"] = True
        row["behaviorEvidence"] = dict(triggerAt=5)
        with self.assertRaisesRegex(ValueError, "visual trigger time"):
            self.observe("source", row)
        row["behaviorEvidence"]["triggerAt"] = 20
        self.observe("source", row)

    @unittest.skipUnless(Image, "optional Pillow decoder")
    def test_fractional_offsets_remain_exact_at_zero_tolerance(self):
        row = self.capture("source")
        row["actionEvidence"]["steps"][0]["triggerAt"] = 0.1
        self.spec["visualChecks"]["frames"][0]["offsetMs"] = 0.2
        row["visualFrames"][0]["at"] = 0.30000000000000004
        with self.assertRaisesRegex(ValueError, "outside action interval"):
            self.observe("source", row)
        row["visualFrames"][0]["at"] = 0.3
        self.observe("source", row)

    @unittest.skipUnless(Image, "optional Pillow decoder")
    def test_corrupt_frame_is_not_equivalent_to_an_intact_png(self):
        for inline in (False, True):
            row = self.capture(str(inline))
            if inline:
                row["observations"] = {k: row.pop(k)["path"] for k in ("screenshot", "video", "after")}
            ref = row["visualFrames"][0]["image"]
            path = self.root / ref["path"]
            data = bytearray(path.read_bytes())
            data[-13] ^= 1  # Alter the IDAT checksum, leave the actual pixels unchanged.
            path.write_bytes(data)
            ref["sha256"] = gov.sha(path)
            with self.subTest(inline=inline), self.assertRaisesRegex(ValueError, "invalid visual frame"):
                self.observe("source", row, inline=inline)

    @unittest.skipUnless(Image, "optional Pillow decoder")
    def test_source_must_decode_before_generation_even_if_checksums_are_valid(self):
        self.spec = dict(visualChecks={})
        path = self.root / self.store("image", (0, 0, 0, 255))["path"]
        data = bytearray(path.read_bytes())
        start = data.index(b"IDAT")
        end = start + 4 + int.from_bytes(data[start - 4:start], "big")
        data[start + 4] = 0  # Invalid compression method with a matching checksum.
        data[end:end + 4] = zlib.crc32(data[start:end]).to_bytes(4, "big")
        path.write_bytes(data)
        with self.assertRaisesRegex(ValueError, "invalid visual frame"):
            self.observe("source", dict(observations=dict(screenshot=path.name)), inline=True)

    @unittest.skipUnless(Image, "optional Pillow decoder")
    def test_pixel_comparison_rejects_lossy_bit_depth_and_implicit_rotation(self):
        self.spec = dict(visualChecks={})
        path = self.root / "frame.png"
        row = dict(observations=dict(screenshot=path.name))
        for level in (512, 1024):
            Image.new("I;16", (2, 2), level).save(path)
            with self.assertRaisesRegex(ValueError, "bit depth"):
                self.observe("source", row, inline=True)
        rotated = Image.new("RGB", (2, 2))
        tags = rotated.getexif()
        tags[274] = 6
        rotated.save(path, exif=tags)
        with self.assertRaisesRegex(ValueError, "upright"):
            self.observe("source", row, inline=True)

    @unittest.skipUnless(Image, "optional Pillow decoder")
    def test_interlaced_scanlines_are_bound_to_the_declared_frame(self):
        from test_planned_observations import grayscale
        self.spec = dict(visualChecks={})
        path = self.root / "frame.png"
        row = dict(observations=dict(screenshot=path.name))
        # A 2x2 Adam7 image has one pixel in passes 1 and 6, two in pass 7.
        data = zlib.compress(bytes([0, 5, 0, 6, 0, 7, 8]))
        path.write_bytes(grayscale(2, 2, data, interlace=1))
        self.observe("source", row, inline=True)
        path.write_bytes(grayscale(2, 2, data[:-2], interlace=1))
        with self.assertRaises(ValueError):
            self.observe("source", row, inline=True)

    @unittest.skipUnless(Image, "optional Pillow decoder")
    def test_stricter_screen_alias_still_affects_verdict_without_extending_coverage(self):
        self.spec = dict(id="original", acceptanceId="cart", acceptanceCheckId="scan",
                         kind="ui-runtime", target="app", input={}, viewport=dict(width=2, height=2),
                         visualChecks=dict(maxChangedPixelRatio=0.25))
        left = self.observe("source", dict(screenshot=self.store("left", (0, 0, 0, 255))))
        right = self.observe("target", dict(screenshot=self.store("right", (1, 0, 0, 255))))
        finding = dict(acceptanceIds=["cart"], conditions={"original": {}})
        for limit, status in ((0.25, "PASS"), (0.5, "PASS"), (0, "FAIL")):
            region = dict(id="whole", bounds=[0, 0, 2, 2], maxChangedPixelRatio=limit)
            extra = dict(self.spec, id="extra", visualChecks=dict(self.spec["visualChecks"], regions=[region]))
            evidence.require_ready([extra])
            result = fidelity.compare(extra, left, right)["visualChecks"]
            self.assertEqual(len(result["measurements"]), 2)
            self.assertEqual(result["status"], status)
            self.assertTrue(audit_findings._test_missing(finding, dict(paths=[self.spec, extra])))

    @unittest.skipUnless(Image, "optional Pillow decoder")
    def test_whole_screen_still_checked_when_key_region_matches(self):
        self.spec = dict(visualChecks=dict(regions=[dict(id="corner", bounds=[1, 1, 2, 2])]))
        source = self.observe("source", dict(screenshot=self.store("left", (0, 0, 0, 255))))
        target = self.observe("target", dict(screenshot=self.store("right", (1, 0, 0, 255))))
        report = fidelity.compare(self.spec, source, target)["visualChecks"]
        self.assertEqual(len(report["issues"]), 1)
        self.assertNotIn("region", report["issues"][0])
        self.spec["visualChecks"]["deltaThreshold"] = 1
        self.assertEqual(fidelity.compare(self.spec, source, target)["visualChecks"]["status"], "PASS")
        self.spec["visualChecks"]["regions"][0]["bounds"] = [0, 0, 3, 3]
        with self.assertRaisesRegex(ValueError, "outside viewport"):
            fidelity.compare(self.spec, source, target)
