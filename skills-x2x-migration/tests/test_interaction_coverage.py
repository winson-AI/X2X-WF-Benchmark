"""Independent checks of same-state interaction coverage."""
import copy
import importlib.util
import sys
import json
from pathlib import Path
import unittest


ENTRY = Path(__file__).resolve().parents[1] / "x2x-migration/x2x-migration-orchestrator"
sys.path.insert(0, str(ENTRY / 'scripts'))
SPEC = importlib.util.spec_from_file_location("interaction_coverage", ENTRY / "scripts/interaction_coverage.py")
MODULE = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(MODULE)
compare = MODULE.compare


def tree(*children, **attrs):
    return dict(attributes=attrs, children=list(children))


def button(name="open", **states):
    return tree(id=name, clickable=True, **states)


class InteractionCoverage(unittest.TestCase):
    def check(self, source, target, status, issue=None, options=None):
        before = copy.deepcopy((source, target, options))
        report = compare(source, target, options)
        self.assertEqual(before, (source, target, options))
        self.assertEqual(status, report["status"], report)
        if issue:
            self.assertIn(issue, [item["kind"] for item in report["issues"]], report)
        self.assertEqual(report, json.loads(json.dumps(report)))
        return report

    def test_all_interactions_even_when_only_one_is_mapped(self):
        source = tree(button("more"), button("save"))
        target = tree(button("menu"), tree(id="save", clickable=False))
        report = self.check(source, target, "FAIL", "capability-lost", dict(idMap={"more": "menu"}))
        self.assertEqual(report["summary"]["matched"], 2)
        self.assertEqual(report["issues"][0]["source"], "0/1")
        self.assertEqual(report["issues"][0]["attribute"], "clickable")

    def test_lost_capability_is_distinct_from_missing_export(self):
        for key in MODULE.ACTIONS:
            with self.subTest(key=key):
                src = {"id": "field", key: True}
                self.check(src, {"id": "field", key: False}, "FAIL", "capability-lost")
                self.check(src, {"id": "field"}, "BLOCKED", "attribute-unknown")
                self.check(src, {}, "BLOCKED", "unmatched-source")
        self.check(button(longClickable=False), button(longClickable=True),
                   "BLOCKED", "additional-capability")
        self.check(button(**{"long-clickable": "true"}), button(longClickable=False),
                   "FAIL", "capability-lost")

    def test_explicit_state_conflicts_and_disabled_ancestor(self):
        for key in MODULE.STATES:
            self.check(button(**{key: True}), button(**{key: False}), "FAIL", "state-conflict")
            self.check(button(**{key: False}), button(), "BLOCKED", "attribute-unknown")
        self.check(button(enabled=True), tree(button(enabled=True), enabled=False),
                   "FAIL", "state-conflict")
        self.check(button(checkable=True), button(checkable=True), "BLOCKED", "attribute-unknown")

    def test_passive_label_belongs_to_host_but_nested_button_is_separate(self):
        src = tree(tree(id="title"), button("star"), clickable=True, enabled=True)
        dst = tree(tree(id="title", clickable=True, enabled=True), button("star"))
        report = self.check(src, dst, "PASS")
        self.assertEqual(report["matches"], [
            dict(source="0", target="0/0"), dict(source="0/1", target="0/1")])
        self.check(src, tree(button("title", enabled=True)), "BLOCKED", "unmatched-source")
        result = self.check(src, tree(tree(id="title"), button("star"), clickable=True, enabled=False),
                            "BLOCKED", "state-conflict")
        self.assertEqual((result["summary"]["failed"], result["summary"]["blocked"]), (1, 1))

    def test_list_identity_cannot_follow_order_or_a_duplicate_label(self):
        def row(key, enabled=True):
            return tree(button("delete", enabled=enabled), itemKey=key)

        source = tree(row("A"), row("B", False))
        self.check(source, tree(row("B", False), row("A")), "PASS")
        self.check(source, tree(row("B"), row("A", False)), "FAIL", "state-conflict")
        self.check(source, tree(row("A"), row("C", False)), "BLOCKED", "unmatched-source")
        repeated = tree(tree(text="Delete", clickable=True), tree(text="Delete", clickable=True))
        self.check(repeated, repeated, "BLOCKED", "ambiguous-match")
        self.check(tree(button(), button()), button(), "BLOCKED", "ambiguous-match")
        self.check(button(), tree(button(), button()), "BLOCKED", "ambiguous-match")

    def test_nested_text_and_scroll_container(self):
        source = tree(tree(text="Open"), tree(text="details"), clickable=True)
        self.check(source, tree(text="Open details", clickable=True), "PASS")
        scroll = tree(tree(id="field"), id="list", scrollable=True)
        self.check(tree(button("field"), id="list", scrollable=True), scroll,
                   "BLOCKED", "attribute-unknown")

    def test_all_mapped_labels_must_belong_to_the_same_host(self):
        source = tree(tree(id="caption"), id="open", clickable=True)
        options = dict(idMap={"open": "go", "caption": "title"})
        self.check(source, tree(tree(id="title"), id="go", clickable=True), "PASS", options=options)
        self.check(source, button("go"), "BLOCKED", "unmatched-source", options)
        self.check(source, tree(button("go"), button("title")), "BLOCKED", "unmatched-source", options)

    def test_unrelated_flags_do_not_prove_a_semantic_control_is_exported(self):
        for role in ("button", "checkbox", "textbox"):
            control = tree(id="field", role=role, scrollable=False, enabled=True)
            self.check(control, control, "BLOCKED", "action-unknown")

    def test_absent_opaque_and_extra_nodes_stay_unresolved(self):
        self.check(tree(), tree(), "BLOCKED", "no-source-controls")
        self.check(tree(role="button", id="save"), tree(role="button", id="save"),
                   "BLOCKED", "action-unknown")
        self.check(button(), tree(button(), tree(role="canvas")), "BLOCKED", "opaque-surface")
        self.check(button(), tree(button(), button("new")), "BLOCKED", "unmatched-target")
        self.check(button(), tree(button(), tree(button("new"), visible=False)), "PASS")

    def test_hit_regions_and_viewport(self):
        options = dict(viewport=dict(width=100, height=100))
        source = button(bounds=[0, 0, 40, 40])
        self.check(source, tree(source, button("offscreen", bounds=[100, 0, 120, 20])),
                   "PASS", options=options)
        self.check(source, button(bounds=[41, 0, 80, 40]), "BLOCKED", "hit-region")
        self.check(source, button(), "BLOCKED", "hit-region")

    def test_private_or_unpaired_labels_are_not_returned_in_report(self):
        label = "personal text"
        secret = tree(tree(text=label), password=True, editable=True)
        for source in (secret, tree(text=label, clickable=True)):
            report = self.check(source, button(), "BLOCKED", "unmatched-source")
            self.assertNotIn(label, json.dumps(report))
        self.check(secret, secret, "BLOCKED", "unmatched-source")

    def test_content_projection_preserves_raw_geometry_and_clips_after_rotation(self):
        raw = dict(rectFormat="xywh", unit="px", coordinateSpace="raw-screen",
                   rawViewport=[40, 120], contentBounds=[5, 10, 30, 100],
                   children=[dict(id="item", bounds=[3, 20, 12, 20])])
        node, = list(MODULE.visible_nodes(raw, [30, 100]))[1:]
        self.assertEqual(node["edges"], [-2, 10, 10, 30])
        self.assertEqual(node["box"], (0, 10, 10, 30))
        rotated, = list(MODULE.visible_nodes(dict(raw, rotation=90), [100, 30]))[1:]
        self.assertEqual(rotated["box"], (70, 0, 90, 10))
        for patch in (dict(boundsUnit="ratio"), dict(rotation=45), dict(rawViewport=[30, 100]),
                      dict(contentBounds=[0, 10, 30, 99])):
            with self.assertRaises(ValueError):
                list(MODULE.visible_nodes(dict(raw, **patch), [30, 100]))
        norm = dict(bounds=[.1, .2, .8, .4], rectFormat="xywh", coordinateSpace="normalized", unit="ratio")
        self.assertEqual(next(MODULE.visible_nodes(norm, [100, 200]))["box"][:3], (10, 40, 90))

    def test_projection_avoids_false_zero_tolerance_and_preserves_subpixels(self):
        tree = dict(coordinateSpace="normalized", rectFormat="xywh", bounds=[.1, .2, .2, .1])
        self.assertEqual(next(MODULE.visible_nodes(tree, [100, 100]))["edges"], [10, 20, 30, 30])
        tree["bounds"][2] += .0001
        self.assertAlmostEqual(next(MODULE.visible_nodes(tree, [100, 100]))["edges"][2], 30.01)

    def test_raw_window_requires_the_same_content_origin_as_the_screenshot(self):
        raw = dict(rectFormat="xywh", coordinateSpace="raw-screen", rawViewport=[100, 120],
                   contentBounds=[0, 15, 100, 100], bounds=[5, 20, 30, 20])
        capture = dict(rawViewport=[100, 120], contentBounds=[0, 15, 100, 100])
        self.assertEqual(next(MODULE.visible_nodes(raw, [100, 100], capture_space=capture))["edges"],
                         [5, 5, 35, 25])
        raw.update(contentBounds=[0, 16, 100, 100])
        with self.assertRaisesRegex(ValueError, "captured window"):
            list(MODULE.visible_nodes(raw, [100, 100], capture_space=capture))

    def test_ratio_projections_keep_their_viewport_basis(self):
        raw = dict(rectFormat="xywh", unit="ratio", coordinateSpace="raw-screen",
                   rawViewport=[80, 160], contentBounds=[10, 20, 60, 120],
                   bounds=[.5, .5, .25, .25])
        content = dict(rectFormat="xywh", unit="ratio", coordinateSpace="app-content",
                       bounds=[.5, .5, 1/3, 1/3])
        for tree in (raw, content):
            box = next(MODULE.visible_nodes(tree, [60, 120]))["box"]
            for value, expected in zip(box, [30, 60, 50, 100]):
                self.assertAlmostEqual(value, expected)

    def test_invalid_input_is_not_a_pass(self):
        for src in (None, ["button"], {"children": 1}, {"attributes": None},
                    {"clickable": "unknown"}, {"clickable": 0}, {"itemKey": []},
                    {"id": []}, {"attributes": {"id": "child"}, "id": "other"},
                    {"long-clickable": False, "longClickable": True},
                    {"bounds": [5, 5, 1, 1]}, {"bounds": [0, 0, 2, float("inf")]}):
            with self.subTest(tree=src):
                self.check(src, button(), "BLOCKED", "invalid-evidence")
        for options in (True, [], {"unknown": True}, {"idMap": {"a": "b", "c": "b"}},
                        {"idMap": {"": "a"}}, {"viewport": {"height": -1, "width": 1}}):
            with self.assertRaises(ValueError):
                MODULE.validate(options)
            self.check(button(), button(), "BLOCKED", "invalid-evidence", options)
        self.check(button(), button(), "BLOCKED", "unknown-source-mapping", dict(idMap={"stale": "open"}))
