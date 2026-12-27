"""Run reverse lookups against the same frozen facts and traces as the forward report."""
import json
import unittest

import test_runtime_coverage as fixtures
import test_action_evidence as steps
import action_evidence
import behavior_evidence
import evidence
from runtime_coverage import Coverage, SIDES, review_candidates
from governance import digest


class RuntimeInventory(unittest.TestCase):
    def setUp(self):
        self.flow = fixtures.RuntimeCoverage()
        self.flow.setUp()
        self.spec, self.static = self.flow.spec, self.flow.static

    def observe(self, source, target=None, **kwargs):
        self.flow.tracker = Coverage([self.spec], self.static)
        for side, tree in zip(SIDES, (source, source if target is None else target)):
            self.flow.measure(self.spec, side, tree=tree, **kwargs)
        return self.flow.tracker.report({"case"})

    def test_distinct_capabilities_rows_and_mapped_passive_aliases(self):
        self.spec["interactionCoverage"] = dict(idMap=dict(save="pin"))
        self.spec["actions"][0]["itemKey"] = "private-row"
        self.flow.tracker = Coverage([self.spec], self.static)
        for side, name in zip(SIDES, ("save", "pin")):
            host = dict(clickable=True, longClickable=True, children=[dict(id=name)])
            tree = dict(children=[dict(itemKey=k, children=[host]) for k in ("private-row", "other")])
            self.flow.measure(self.spec, side, tree=tree, entry_fields=dict(target=name, itemKey="private-row"))
        report = self.flow.tracker.report({"case"})
        entries = report["inventory"]["entries"]
        self.assertEqual(report["inventory"]["counts"],
                         {"matched": 2, "row-mismatch": 2, "unmapped": 4})
        self.assertEqual({e["side"] for e in entries}, set(SIDES))
        self.assertEqual({e["state"] for e in entries}, {"Item"})
        for entry in entries:
            if entry["capability"] == "longClickable":
                self.assertEqual(entry["factRefs"], [])
            else:
                self.assertEqual(entry["declaredRefs"], ["save"])
                self.assertEqual(entry["status"] == "matched", entry["itemSha256"] == digest("private-row"))
        self.assertNotIn("private-row", json.dumps(report))
        self.assertEqual(report["summary"]["verifiedActions"], 0)

    def test_ambiguous_controls_keep_distinct_tree_positions_in_review(self):
        tree = dict(children=[dict(id="dup", clickable=True), dict(id="dup", clickable=True)])
        entries = review_candidates(self.observe(tree))
        ambiguous = [e for e in entries if e["reason"] == "ambiguous"]
        self.assertEqual(len({e["id"] for e in ambiguous}), 2)
        self.assertEqual({e["treePath"] for e in ambiguous}, {"0/0", "0/1"})
        self.assertTrue(all(len(e["observations"]) == 2 for e in ambiguous))

    def test_controls_outside_this_case_and_prior_decisions_are_review_only(self):
        self.static["mappings"]["share"] = ["other"]
        self.static["facts"].append(dict(kind="interaction", receiver="dismiss", id="close", action="tap"))
        self.static["decisions"] = [dict(factRef="close", status="excluded", reason="private-note")]
        after = dict(children=[dict(id=name, clickable=True) for name in ("share", "dismiss", "dynamic")])
        report = self.observe(self.flow.tree, after=after)
        self.assertEqual(report["inventory"]["counts"],
                         {"undeclared": 2, "review-decision": 2, "unmapped": 2, "verified": 2})
        self.assertEqual(report["summary"]["declaredActions"], 1)
        self.assertNotIn("private-note", json.dumps(report))

    def test_hidden_private_offscreen_and_opaque_descendants_are_excluded(self):
        self.spec["interactionCoverage"] = dict(viewport=dict(width=12, height=20))
        secret = dict(id="private-id", clickable=True, text="private-text", itemKey="private-row")
        tree = dict(children=[
            dict(children=[secret], **attrs) for attrs in (
                dict(password=True), dict(opaque=True), dict(hidden=True), dict(bounds=[20, 20, 50, 50]))
        ] + [dict(enabled=False, children=[dict(secret, enabled=True)]),
             dict(clickable=True, children=[dict(password=True, id="save")], label="private-label"),
             dict(role="button", text="private-hint")])
        report = self.observe(tree)
        self.assertEqual(report["inventory"]["counts"], {"disabled": 2, "anonymous": 2, "unknown-action": 2})
        self.assertNotIn("private-", json.dumps(report))

    def test_duplicate_hosts_alias_collisions_and_duplicate_facts_remain_ambiguous(self):
        for tree in (dict(children=[self.flow.tree, self.flow.tree]),
                     dict(self.flow.tree, children=[dict(id="share")])):
            with self.subTest(tree=tree):
                inventory = self.observe(tree)["inventory"]
                self.assertEqual(set(inventory["counts"]), {"ambiguous"})
        self.static["facts"].append(dict(kind="interaction", receiver="save", id="copy", action="tap"))
        self.assertEqual(self.observe(self.flow.tree)["inventory"]["counts"], {"ambiguous": 2})

    def test_stale_trace_invalid_after_and_omitted_fact_do_not_gain_credit(self):
        report = self.observe(self.flow.tree, stale=True, after=dict(clickable="invalid"))
        self.assertEqual(report["inventory"]["counts"], {"matched": 2})
        self.assertEqual(len(report["inventory"]["invalidFrames"]), 2)
        self.assertEqual(report["reviewGroups"], {"save": ["case"], "share": ["case"]})
        self.assertEqual(report["summary"]["verifiedEdges"], 2)
        report = self.observe(self.flow.tree, after=self.flow.tree)
        self.assertEqual(report["inventory"]["counts"], {"verified": 2, "matched": 2})
        self.assertEqual(report["reviewGroups"], {"share": ["case"]})
        self.assertEqual(self.flow.tracker.report(set())["inventory"]["counts"], {"triggered": 2, "matched": 2})
        self.flow.tracker.next_attempt()
        inventory = self.flow.tracker.report({"case"})["inventory"]
        self.assertEqual({e["side"] for e in inventory["entries"]}, {"source"})
        self.assertEqual(inventory["counts"], {"triggered": 1, "matched": 1})

    def test_declared_tree_alone_can_reveal_an_unplanned_control(self):
        for item in (dict(channels=["logic", "tree"]), dict(fieldChecks={"active": {}})):
            spec = dict(item, id="entry")
            tracker = Coverage([spec])
            tracker.observe(spec, "source", {}, {"id": "new", "clickable": True}, None)
            report = tracker.report({"entry"})
            self.assertEqual(report["inventory"]["counts"], {"unmapped": 1})
            self.assertEqual(report["summary"]["declaredActions"], 0)

    def test_only_measured_steps_are_projected_and_repeated_states_are_preserved(self):
        spec = steps.scenario()
        tracker = Coverage([spec])
        self.assertTrue(tracker.enabled)
        context = evidence.context(spec, "source", "token", "a" * 64)
        frames = steps.states()
        for status in ("PASS", "FAIL", "BLOCKED"):
            with self.subTest(status=status):
                frames[1]["children"][1]["value"] = status == "PASS"
                record = steps.receipt(context, "run", action_evidence.request(spec, "source"), frames)
                row = dict(actionEvidence=record)
                if status == "BLOCKED":
                    record["frames"][1]["runId"] = "stale"
                result = action_evidence.verify(spec, "source", row, context, "run")
                self.assertEqual(result["status"], status, result)
                for checked in (None, result):
                    tracker.observe(spec, "source", row, None, None, actions=checked)
                    report = tracker.report({spec["id"]})
                    phases = [e["frame"] for e in report["inventory"]["entries"]]
                    self.assertEqual(phases, ["before", "step-1", "after"]
                                     if checked and status != "BLOCKED" else [])
                    self.assertEqual(report["summary"]["verifiedActions"], 0)

    def test_trigger_outcome_and_ambiguous_opposite_side_stay_distinct(self):
        report = self.observe(self.flow.tree, dict(self.flow.tree, children=[dict(id="share")]))
        self.assertEqual(report["inventory"]["counts"], {"triggered": 1, "ambiguous": 1})
        self.assertEqual(report["summary"]["verifiedActions"], 1)
        failed = self.observe(self.flow.tree, nav=[])
        self.assertEqual(failed["inventory"]["counts"], {"triggered": 2})
        self.assertEqual({r["behavior"] for r in failed["inventory"]["entries"]}, {"FAIL"})

    def test_step_trigger_tree_must_match_verified_sequence(self):
        spec = steps.scenario()
        spec["actions"][1]["factRef"] = "close"
        spec["actionChecks"][1]["trigger"] = True
        spec.update(behaviorEvidence=dict(channels={"request": 0}, effects=[]),
                    interactionCoverage=dict(idMap={"close": "close-btn"}))
        fact = dict(kind="interaction", receiver="close", id="close", action="click")
        tracker = Coverage([spec], dict(facts=[fact], mappings={"close": [spec["id"]]}))
        for stale in (False, True):
            for side, suffix in zip(SIDES, ("", "-btn")):
                ctx = evidence.context(spec, side, "token", "a" * 64)
                trees = steps.states(suffix)
                record = steps.receipt(ctx, side, action_evidence.request(spec, side), trees)
                trigger = dict(runId=side, triggerId=record["steps"][1]["triggerId"])
                actual = dict(ctx, **trigger, triggerAt=1, events=[], channels=dict(
                    request=dict(enabled=True, start=0, end=2, source="test")))
                tree = dict(trees[1], extra=True) if stale else trees[1]
                trace = dict(trigger, verificationId="token", factRef="close", type="click",
                             target="close" + suffix, triggerTree=tree, treeSha256=digest(tree))
                row = dict(actionEvidence=record, behaviorEvidence=actual, actionTrace=[trace])
                actions = action_evidence.verify(spec, side, row, ctx, side)
                behavior = behavior_evidence.verify(spec["behaviorEvidence"], actual, ctx)
                self.assertEqual((actions["status"], behavior["status"]), ("PASS", "PASS"))
                tracker.observe(spec, side, row, None, behavior, actions=actions)
            report = tracker.report({spec["id"]})
            self.assertEqual(report["summary"]["verifiedActions"], 0 if stale else 1)
            self.assertEqual(report["reviewGroups"], {"close": [spec["id"]]} if stale else {})
            self.assertEqual(report["inventory"]["counts"], {"unmapped": 4,
                                                              "matched" if stale else "verified": 2})



class InventoryBoundaries(unittest.TestCase):
    def setUp(self):
        self.flow = fixtures.RuntimeCoverage()
        self.flow.setUp()

    def collect(self, tree, **fields):
        spec = self.flow.spec
        self.flow.tracker = Coverage([spec], self.flow.static)
        for side in SIDES:
            self.flow.measure(spec, side, tree=tree, entry_fields=fields)
        result = self.flow.tracker.report({"case"})
        self.assertEqual(result["summary"]["declaredActions"], 2)
        self.assertEqual(result["summary"]["verifiedEdges"], 2)
        return result

    def test_unreadable_excluded_descendants_cannot_erase_public_siblings(self):
        for attrs in (dict(password=True), dict(opaque=True), dict(role="password")):
            with self.subTest(attrs=attrs):
                excluded = dict(attrs, children=[dict(id="save", clickable="invalid")])
                result = self.collect(dict(children=[excluded, self.flow.tree]))
                self.assertEqual(result["summary"]["verifiedActions"], 0)
                self.assertEqual(result["inventory"]["invalidFrames"], [])
                self.assertEqual(result["inventory"]["counts"], {"matched": 2})
                self.assertEqual({e["path"] for e in result["inventory"]["entries"]}, {"0/1"})

    def test_repeated_decoration_is_not_a_shared_receiver(self):
        hosts = [dict(id=name, clickable=True, children=[dict(id="caption")])
                 for name in ("save", "share")]
        result = self.collect(dict(children=hosts))
        self.assertEqual(result["inventory"]["counts"], {"verified": 2, "matched": 2})
        other = [dict(host, id="new-" + host["id"]) for host in hosts]
        result = self.collect(dict(children=other))
        self.assertEqual(result["inventory"]["counts"], {"unmapped": 4})
        for host in hosts:
            host["children"] = [dict(id="save")]
        result = self.collect(dict(children=hosts))
        self.assertEqual(result["inventory"]["counts"], {"ambiguous": 4})

    def test_duplicate_row_keys_cannot_establish_a_unique_business_row(self):
        self.flow.spec["actions"][0]["itemKey"] = "row"
        rows = [dict(itemKey="row", children=[node]) for node in (self.flow.tree, dict(id="other"))]
        result = self.collect(dict(children=rows), itemKey="row")
        self.assertEqual(result["inventory"]["counts"], {"ambiguous": 2})
        self.assertEqual(result["summary"]["verifiedActions"], 1)
        rows[1]["hidden"] = True
        result = self.collect(dict(children=rows), itemKey="row")
        self.assertEqual(result["inventory"]["counts"], {"verified": 2})
