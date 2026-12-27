"""按真实路径与状态对账，避免把静态归属或一次触发扩展成整批覆盖。"""
from copy import deepcopy
import json
from pathlib import Path
import sys
import tempfile
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "x2x-migration/x2x-migration-orchestrator/scripts"))
import behavior_evidence
import evidence
import governance as gov
from runtime_coverage import Coverage, SIDES, action_facts, write_report


def action(name):
    return dict(factRef=name, type="click", target=name)


def route(name):
    return dict(target=name, params={"item": "private-token"}, anchors=["title"])


class RuntimeCoverage(unittest.TestCase):
    def setUp(self):
        self.rule = dict(channels={"submit": 0}, effects=[], navigation=[route("Login"), route("Item")])
        self.spec = dict(id="case", stateId="Item", actions=[action("save"), action("share")],
                         input={"private": "sensitive"}, behaviorEvidence=self.rule)
        self.static = dict(facts=[dict(kind="interaction", receiver=f, id=f, action="click")
                                  for f in ("save", "share")],
                           mappings={"save": ["case"], "share": ["case"]})
        self.tracker = Coverage([self.spec], self.static)
        self.tree = dict(id="save", clickable=True)

    def measure(self, spec, side, trace="save", stale=False, nav=None, tree=None, after=None, entry_fields=None):
        ctx = evidence.context(spec, side, "v", "c" * 64)
        ids = dict(runId=side, triggerId="tap")
        routes = self.rule["navigation"] if nav is None else nav
        actual = dict(ctx, **ids, triggerAt=2, events=[],
                      channels={"submit": dict(enabled=True, source="probe", start=1, end=3)},
                      navigation=[dict(r, **ids, seq=i+1) for i, r in enumerate(routes)])
        checked = behavior_evidence.verify(spec["behaviorEvidence"], actual, ctx)
        before = self.tree if tree is None else tree
        entry = dict(action(trace), **ids, verificationId="old" if stale else "v",
                     triggerTree=before, treeSha256=gov.digest(before))
        entry.update(entry_fields or {})
        row = dict(behaviorEvidence=actual, actionTrace=[entry])
        self.tracker.observe(spec, side, row, after, checked, before)

    def test_simultaneous_omission_and_unrelated_trigger_are_not_proof(self):
        for side in SIDES:
            self.measure(self.spec, side)
        report = self.tracker.report({"case"})
        self.assertEqual(report["summary"], dict(declaredActions=2, verifiedActions=1,
                                                 declaredEdges=2, verifiedEdges=2))
        self.assertEqual(report["reviewGroups"], {"share": ["case"]})
        self.assertEqual(report["actions"][1]["source"]["visibility"], "unobserved")
        self.assertEqual([e["origin"] for e in report["navigation"]], ["Item", "Login"])
        self.assertNotIn("sensitive", json.dumps(report))
        self.assertNotIn("private-token", json.dumps(report))

    def test_repeated_controls_require_row_identity_and_current_trigger(self):
        tree = dict(children=[dict(self.tree, itemKey=key) for key in ("A", "B")])
        for side in SIDES:
            self.measure(self.spec, side, tree=tree)
        row = self.tracker.report({"case"})["actions"][0]
        self.assertEqual(row["target"]["visibility"], "ambiguous")
        self.assertFalse(row["verified"])
        self.measure(self.spec, "target", stale=True)
        self.measure(self.spec, "source")
        row = self.tracker.report({"case"})["actions"][0]
        self.assertTrue(row["source"]["triggered"])
        self.assertFalse(row["target"]["triggered"])
        self.assertFalse(row["verified"])

    def test_post_action_frame_cannot_prove_the_trigger_was_available(self):
        for before in (dict(id="other"), dict(self.tree, enabled=False), dict(id="save"),
                       dict(opaque=True, children=[self.tree]), dict(password=True, children=[self.tree])):
            for side in SIDES:
                self.measure(self.spec, side, tree=before, after=self.tree)
            row = self.tracker.report({"case"})["actions"][0]
            self.assertEqual(row["source"]["after"], "visible")
            self.assertFalse(row["verified"])

    def test_business_row_must_match_even_when_only_one_row_is_visible(self):
        for side in SIDES:
            self.measure(self.spec, side, tree=dict(self.tree, itemKey=side))
        row = self.tracker.report({"case"})["actions"][0]
        self.assertEqual(row["target"]["visibility"], "ambiguous")
        self.assertFalse(row["verified"])

    def test_renamed_action_in_one_row_and_checked_change(self):
        self.spec["interactionCoverage"] = {"idMap": {"save": "pin"}}
        self.spec["actions"][0].update(type="change", itemKey="B", payload="do-not-forward")
        self.static["facts"][0]["action"] = "change"
        self.tracker = Coverage([self.spec], self.static)
        facts = list(action_facts(self.spec))
        self.assertEqual(facts[0], dict(factRef="save", target="save", type="change", itemKey="B"))
        for side, node_id in zip(SIDES, ("save", "pin")):
            tree = dict(children=[dict(itemKey=k, children=[dict(id=node_id, checkable=True)])
                                  for k in ("A", "B")])
            self.measure(self.spec, side, tree=tree, entry_fields=dict(facts[0], target=node_id))
        self.assertEqual(self.tracker.report({"case"})["summary"]["verifiedActions"], 1)
        self.measure(self.spec, "target", tree=tree, entry_fields=dict(facts[0], target="pin", itemKey="A"))
        self.assertEqual(self.tracker.report({"case"})["summary"]["verifiedActions"], 0)

    def test_request_exposes_only_action_locators_and_relevant_target_mapping(self):
        self.spec["actions"] = [dict(action("save"), itemKey="B", payload="private"), "back",
                                dict(action("share"), itemKey=0)]
        self.spec["interactionCoverage"] = {"idMap": {"save": "pin", "other": "unused"}}
        for side in (None, "source", "target"):
            request = evidence.request(self.spec, side)
            self.assertEqual(request["actionFacts"], [dict(action("save"), itemKey="B")])
            if side == "source":
                self.assertNotIn("interactionIdMap", request)
            else:
                self.assertEqual(request["interactionIdMap"], {"save": "pin"})

    def test_conflicting_trace_identity_or_invalid_optional_frame_does_not_affect_arrivals(self):
        self.measure(self.spec, "source")
        for fields in ({"side": "source"}, {"caseId": "other"}, {"buildSha256": "f" * 64},
                       {"treeSha256": "0" * 64}, {"triggerTree": dict(self.tree, size=float("nan"))}):
            with self.subTest(fields=fields):
                self.measure(self.spec, "target", entry_fields=fields)
                summary = self.tracker.report({"case"})["summary"]
                self.assertEqual(summary["verifiedActions"], 0)
                self.assertEqual(summary["verifiedEdges"], 2)

    def test_legacy_actions_and_ambiguous_links_remain_unbound(self):
        for actions in (None, {"click": "save"}, ["save"], [dict(action("save"), itemKey=False)],
                        [action("save"), dict(action("save"), target="other")]):
            spec = dict(self.spec, id="path", acceptanceId="a", actions=actions)
            report = Coverage([spec], self.static, [dict(id="case", acceptanceId="a")]).report(set())
            self.assertEqual(report["actions"], [])
            self.assertEqual([item["factRef"] for item in report["unbound"]], ["save", "share"])

    def test_optional_report_never_overwrites_or_redirects_evidence(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            original = root / "result.json"
            original.write_text("formal")
            report = root / "report.json"
            report.symlink_to(original)
            alternate = write_report(report, {"scope": "diagnostic"})
            self.assertEqual(json.loads(alternate.read_text())["scope"], "diagnostic")
            self.assertEqual(original.read_text(), "formal")
            self.assertIsNone(write_report(original / "report.json", {}))
            redirected = root / "other"
            redirected.symlink_to(root, target_is_directory=True)
            self.assertIsNone(write_report(redirected / "unexpected.json", {}))
            self.assertFalse((root / "unexpected.json").exists())

    def test_navigation_parameter_type_and_failed_chain(self):
        self.measure(self.spec, "source")
        wrong = deepcopy(self.rule["navigation"])
        wrong[1]["params"]["item"] = False
        self.measure(self.spec, "target", nav=wrong)
        result = self.tracker.report({"case"})
        self.assertEqual(result["navigation"][1]["target"], "Item")
        self.assertEqual(result["navigation"][1]["targetObservation"], "params-mismatch")
        self.assertEqual(result["summary"]["verifiedEdges"], 0)
        self.assertEqual(result["summary"]["verifiedActions"], 0)

    def test_missing_extra_and_wrong_order_never_inflate_coverage(self):
        for nav, expected in (([], ["missing", "missing"]),
                              (list(reversed(self.rule["navigation"])), ["target-mismatch"] * 2),
                              (self.rule["navigation"] + [route("Extra")], ["matched", "matched", "additional"])):
            self.measure(self.spec, "target", nav=nav)
            result = self.tracker.report({"case"})
            self.assertEqual([r["targetObservation"] for r in result["navigation"]], expected)
            self.assertEqual(result["summary"]["declaredEdges"], 2)
            self.assertEqual(result["summary"]["verifiedEdges"], 0)

    def test_unplanned_arrival_visible_even_without_a_declared_route(self):
        spec = dict(self.spec, behaviorEvidence={"channels": {"submit": 0}, "effects": []})
        self.tracker = Coverage([spec])
        self.measure(spec, "source", nav=[])
        self.assertFalse(self.tracker.enabled)
        self.measure(spec, "target", nav=[route("Unexpected")])
        self.assertTrue(self.tracker.enabled)
        result = self.tracker.report({"case"})
        self.assertEqual(result["summary"]["declaredEdges"], 0)
        self.assertEqual(result["summary"]["verifiedEdges"], 0)
        self.assertEqual(result["navigation"][0]["targetObservation"], "additional")
        self.assertEqual(result["navigation"][0]["sourceObservation"], "absent")

    def test_no_carry_forward_across_attempts_or_audit_return(self):
        for side in SIDES:
            self.measure(self.spec, side)
        self.assertEqual(self.tracker.report(set())["summary"]["verifiedEdges"], 0)
        self.tracker.next_attempt()
        edge = self.tracker.report({"case"})["navigation"][0]
        self.assertEqual(edge["targetObservation"], "unobserved")
        self.assertEqual(edge["sourceObservation"], "matched")
        self.assertFalse(edge["verified"])

    def test_separate_states_aggregate_without_collapsing_paths(self):
        other = dict(self.spec, id="other", stateId="Form")
        for owners in self.static["mappings"].values():
            owners.append("other")
        self.tracker = Coverage([self.spec, other], self.static)
        for case in (self.spec, other):
            for side in SIDES:
                self.measure(case, side)
        report = self.tracker.report({"case"})
        self.assertEqual(report["reviewGroups"]["share"], ["case", "other"])
        self.assertEqual(report["summary"]["verifiedEdges"], 2)
        self.assertEqual(report["summary"]["declaredEdges"], 4)

    def test_task_ownership_requires_path_mapping(self):
        spec = dict(self.spec, id="path", acceptanceId="a", actions=[action("share")])
        report = Coverage([spec], self.static, [dict(id="case", acceptanceId="a")]).report(set())
        self.assertEqual(report["actions"][0]["factRef"], "share")
        self.assertEqual(report["unbound"], [dict(caseId="path", factRef="save", owners=["case"])])
