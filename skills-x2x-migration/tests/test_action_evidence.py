"""Check dispatch guards, action receipts and hidden per-step measurements."""
from copy import deepcopy
import json
from pathlib import Path
import sys
import unittest

SCRIPTS = Path(__file__).resolve().parents[1] / "x2x-migration/x2x-migration-orchestrator/scripts"
sys.path.insert(0, str(SCRIPTS))
import action_evidence as ae
import evidence


def scenario():
    checks = []
    for name, active in (("open", True), ("close", False)):
        guard = dict(required=["root"], forbidden=["blocked"])
        result = dict(source=dict(id="state"), target=dict(id="state"), attribute="value", expected=active)
        checks.append(dict(id=name, source=dict(id=name, **guard), target=dict(id=name + "-btn", **guard),
                           after=dict(active=result)))
    return dict(id="toggle", input={}, actions=[dict(type="click", target=k) for k in ("open", "close")],
                actionChecks=checks)


def states(suffix=""):
    def state(button, value):
        return dict(id="root", children=[dict(id=button + suffix, clickable=True), dict(id="state", value=value)])
    return [state("open", False), state("close", True), state("open", False)]


def receipt(ctx, run, checks, trees):
    """Small protocol fixture shared with out-of-process probes."""
    import hashlib
    import json
    identity = dict(runId=run, verificationId=ctx["verificationId"])
    frames, refs = [], []
    for i, tree in enumerate(trees):
        name = run + "-frame-" + str(i)
        frames.append(dict(identity, id=name, tree=tree))
        data = json.dumps(tree, ensure_ascii=False, sort_keys=True, separators=(",", ":")).encode()
        refs.append(dict(id=name, sha256=hashlib.sha256(data).hexdigest()))
    steps = [dict(identity, id=step["id"], command=step["command"], executed=True, triggerId="event-" + str(i),
                  before=refs[i], after=refs[i+1]) for i, step in enumerate(checks)]
    return dict(ctx, runId=run, frames=frames, steps=steps)


class ActionEvidence(unittest.TestCase):
    def setUp(self):
        self.spec, self.trees = scenario(), states()
        self.ctx = evidence.context(self.spec, "source", "token", "b" * 64)

    def record(self):
        return receipt(self.ctx, "run", ae.request(self.spec, "source"), self.trees)

    def verify(self, record=None, **kw):
        row = dict(actionEvidence=self.record() if record is None else record, actionTrace=[{"PASS": True}])
        return ae.verify(self.spec, "source", row, self.ctx, "run", **kw)

    def test_implicit_state_allows_new_dialog_but_not_preloaded_or_ambiguous_values(self):
        self.spec["actionChecks"][0]["after"]["active"].update(
            source=dict(id="state", within="dialog"), target=dict(id="state", within="sheet"))
        transitions = {}

        def observe(side, containers):
            ctx = evidence.context(self.spec, side, "token", "b" * 64)
            trees = states("-btn" if side == "target" else "")
            trees[0]["children"][1:] = containers
            children = trees[1]["children"]
            children[1] = dict(id="dialog" if side == "source" else "sheet", children=[children[1]])
            record = receipt(ctx, side, ae.request(self.spec, side), trees)
            return ae.verify(self.spec, side, dict(actionEvidence=record), ctx, side, transitions=transitions)

        self.assertEqual(observe("source", [])["status"], "PASS")
        self.assertEqual(observe("target", [])["status"], "PASS")
        sheet = dict(id="sheet", children=[dict(id="state", value=True)])
        self.assertEqual(observe("target", [sheet])["issues"][0]["kind"], "initial-state-mismatch")
        self.assertEqual(observe("target", [sheet, sheet])["issues"][0]["kind"], "unresolved-container")
        self.spec["actionChecks"][0]["after"]["active"]["before"] = False
        self.assertEqual(observe("source", [])["status"], "BLOCKED")

    def test_opt_in_exact_schema_and_sanitized_request(self):
        ae.validate(dict(actions=["open"]))
        ae.validate(self.spec)
        request = ae.request(self.spec, None)
        self.assertNotIn("expected", json.dumps(request))
        self.assertNotIn("open-btn", json.dumps(request["source"]))
        self.assertEqual(request["target"][0]["command"]["receiver"], {"id": "open-btn"})
        for change in (dict(id="close"), dict(id=" "), dict(after={}), dict(trigger=True),
                       dict(extra=True), dict(source=dict(id="open", forbidden=["open"])),
                       dict(source=dict(id="open", itemKey="A")), dict(target=dict(id="open", required="root"))):
            with self.subTest(change=change), self.assertRaises(ValueError):
                spec = deepcopy(self.spec)
                spec["actionChecks"][0].update(change)
                ae.validate(spec)
        self.spec["actions"].pop()
        with self.assertRaises(ValueError):
            ae.validate(self.spec)

    def test_preflight_uses_declared_abilities_and_frozen_source_mapping(self):
        self.spec["actions"][0]["factRef"] = "control"
        with self.assertRaises(ValueError):
            ae.validate(self.spec)
        self.spec["interactionCoverage"] = dict(idMap=dict(open="open-btn"))
        ae.validate(self.spec)
        caps = dict(attributes=["id", "value"], nodeIds=["state", "open-btn"])
        report = ae.preflight([self.spec], dict(target=dict(fieldCapabilities=caps)))
        self.assertEqual({r["capability"] for r in report["issues"]}, {"nodeIds", "attributes"})
        self.assertEqual({r["side"] for r in report["issues"]}, {"target"})

    def test_guard_preflight_matches_live_tree_and_long_press_alias(self):
        self.spec["actions"][0]["type"] = "longClick"
        self.trees[0]["children"][0] = {"id": "open", "long-clickable": "true"}
        self.assertEqual(self.verify()["status"], "PASS")
        caps = dict(attributes=["id", "value", "clickable", "long-clickable"])
        cfg = dict(source=dict(capabilities=["logic"], fieldCapabilities=caps))
        result = evidence.preflight([self.spec], cfg, Path("."))
        self.assertEqual(result["status"], "READY", result)
        self.assertTrue(any(p["field"] == "receiver" and p["reason"] == "undeclared"
                            for p in result["pending"]))
        caps["beforeTree"] = False
        result = evidence.preflight([self.spec], cfg, Path("."))
        self.assertEqual(result["status"], "GAPS")
        self.assertEqual([(i["side"], i["step"], i["capability"]) for i in result["issues"]],
                         [("source", step, "beforeTree") for step in ("open", "close")])
        self.spec.pop("actionChecks")
        self.assertEqual(evidence.preflight([self.spec], cfg, Path("."))["status"], "READY")

    def test_explicit_mapping_and_dispatched_command_cannot_override_the_plan(self):
        self.spec["interactionCoverage"] = dict(idMap={"open": "other"})
        with self.assertRaisesRegex(ValueError, "mapped receiver"):
            ae.validate(self.spec)
        self.spec["interactionCoverage"]["idMap"]["open"] = "open-btn"
        ae.validate(self.spec)
        record = self.record()
        record["steps"][0]["command"]["action"]["type"] = "custom"
        self.assertEqual(self.spec["actions"][0]["type"], "click")
        self.assertEqual(self.verify(record)["status"], "BLOCKED")
        for conflict in (dict(actions=["other"]), dict(triggered=False), dict(skipped=True)):
            result = ae.verify(self.spec, "source", dict(conflict, actionEvidence=self.record()),
                               self.ctx, "run")
            self.assertEqual(result["status"], "BLOCKED")

    def test_visible_unambiguous_enabled_receiver_required_before_dispatch(self):
        plan = ae.request(self.spec, "source")[0]
        start = self.trees[0]
        self.assertTrue(ae.guard(plan, start))
        for change in (dict(hidden=True), dict(enabled=False), dict(password=True), dict(opaque=True),
                       dict(clickable=False), dict(bounds=[11, 11, 12, 12]), dict(itemKey="unexpected")):
            tree = deepcopy(start)
            tree["children"][0].update(change)
            with self.subTest(change=change), self.assertRaises(ValueError):
                ae.guard(plan, tree, dict(width=10, height=10))
        for extra in (dict(id="blocked"), dict(id="blocked", password=True), dict(id="open", clickable=True)):
            with self.assertRaises(ValueError):
                ae.guard(plan, dict(start, children=[*start["children"], extra]))
        with self.assertRaises(ValueError):
            ae.guard(plan, dict(start, enabled=False))
        plan["command"]["receiver"]["itemKey"] = "A"
        self.assertTrue(ae.guard(plan, dict(start, itemKey="A")))
        with self.assertRaises(ValueError):
            ae.guard(plan, dict(start, itemKey="B"))

    def test_adjacency_context_and_command_rechecked(self):
        self.assertEqual(self.verify(before=self.trees[0], after=self.trees[2])["status"], "PASS")
        used = set()
        self.assertEqual(self.verify(used=used)["status"], "PASS")
        self.assertEqual(self.verify(used=used)["status"], "BLOCKED")
        for kw in (dict(before=self.trees[1]), dict(after=self.trees[1])):
            self.assertEqual(self.verify(**kw)["status"], "BLOCKED")
        for alter in (lambda r: r["frames"].pop(), lambda r: r["steps"].reverse(),
                      lambda r: r.update(side="target"), lambda r: r.update(inputSha256="0"*64),
                      lambda r: r.update(buildSha256="0"*64), lambda r: r["frames"][0].update(skipped=True),
                      lambda r: r["frames"][0]["tree"].update(value="edited"),
                      lambda r: r["frames"][1].update(verificationId="stale"),
                      lambda r: r["steps"][0].update(runId="other"),
                      lambda r: r["steps"][0].update(executed=1),
                      lambda r: r["steps"][0].update(triggered=False),
                      lambda r: r["steps"][0].update(triggerId="event-1"),
                      lambda r: r["steps"][0]["command"].update(receiver=dict(id="close")),
                      lambda r: r["steps"][0].update(after=r["steps"][1]["after"])):
            record = deepcopy(self.record())
            alter(record)
            with self.subTest(record=record):
                self.assertEqual(self.verify(record)["status"], "BLOCKED")

    def test_declared_transition_checks_the_adjacent_before_state(self):
        self.spec["actionChecks"][0]["after"]["active"]["before"] = False
        self.assertEqual(self.verify()["status"], "PASS")
        self.trees[0]["children"][1]["value"] = True
        self.assertEqual(self.verify()["status"], "BLOCKED")
        self.assertEqual(evidence.field_route(self.verify()), "DATA")

    def test_next_before_is_a_measured_result_and_cannot_mask_the_previous_failure(self):
        self.spec["actionChecks"][1]["after"]["active"]["before"] = True
        self.trees[1]["children"][1]["value"] = False
        result = self.verify()
        self.assertEqual(result["status"], "FAIL")
        self.assertEqual([i["kind"] for i in result["issues"]],
                         ["field-mismatch", "intermediate-state-mismatch"])

    def test_inconsistent_receiver_without_fact_and_conflicting_endpoint_trees(self):
        self.spec["actions"][0]["target"] = "delete"
        with self.assertRaisesRegex(ValueError, "receiver"):
            ae.validate(self.spec)
        for row in ({"afterTree": self.trees[1]}, {"beforeTree": None}, {"afterTree": None}):
            with self.assertRaises(ValueError):
                evidence.inline_trees(row, {"tree": self.trees[2]}, {"actionChecks": [{}]}, False)

    def test_missing_measurement_and_confirmed_transition_difference_are_distinct(self):
        self.trees[1]["children"][1]["value"] = "private-value"
        result = self.verify()
        self.assertEqual(result["status"], "FAIL")
        self.assertEqual(result["issues"][0]["step"], "open")
        self.assertNotIn("private-value", json.dumps(result))
        del self.trees[1]["children"][1]["value"]
        self.assertEqual(self.verify()["status"], "BLOCKED")
        self.trees[0]["children"].append(dict(id="blocked"))
        self.assertEqual(evidence.field_route(self.verify()), "DATA")
