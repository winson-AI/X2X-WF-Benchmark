"""Exercise the required skill through the public process boundary."""
from copy import deepcopy
import unittest
from unittest.mock import patch

import test_x2x
import test_detached
from test_detached import get
import delivery_review
import workflow_evaluation as workflow


class RequiredEvaluation(unittest.TestCase):
    def setUp(self):
        self.flow = test_x2x.Workflow()
        self.flow.setUp()
        self.addCleanup(self.flow.doCleanups)

    def test_missing_skill_cannot_be_disabled_or_replaced_by_command(self):
        f = self.flow
        f.cfg.setdefault("routing", {})["skillPaths"] = {"x2x-eval": "absent"}
        f.cfg.setdefault("policy", {})["evaluation"] = dict(mode="disabled", command=["true"])
        result = f.execute()
        self.assertEqual((result["status"], result["route"]), ("BLOCKED", "ENVIRONMENT"))
        self.assertFalse((f.out / "target").exists())

    def test_non_ui_feedback_reaches_generation_and_delivery(self):
        f = self.flow
        result = f.execute()
        self.assertEqual(result["status"], "PASS")
        plan = get(f.out / "workflow-plan.json")["planning"]["reply"]["result"]
        self.assertEqual(plan["CASE-2"]["dimensions"], ["functional", "path"])
        first = get(f.out / "attempt-01/diagnosis.json")["requiredEvaluation"][0]
        self.assertEqual(first["CASE-2"]["repairChannels"], ["logic"])
        self.assertEqual(first["CASE-2"]["route"], "IMPLEMENTATION")
        self.assertEqual(result["requiredEvaluation"]["rows"][0]["CASE-2"]["status"], "PASS")
        self.assertEqual(delivery_review.run_report(f.out)["evidenceStatus"], "CURRENT")
        (f.out / "attempt-02/workflow-feedback.json").unlink()
        self.assertEqual(delivery_review.run_report(f.out)["evidenceStatus"], "STALE")

    def test_forged_success_never_authorizes_generation(self):
        with patch.object(workflow.subprocess, "run", return_value=type("Result", (), {
                "returncode": 0, "stdout": b'{"accepted":true}'})()):
            with self.assertRaisesRegex(ValueError, "inconsistent"):
                workflow.prepare({}, [dict(id="p", channels=["logic"])], self.flow.root)

    def test_missing_stale_and_mixed_samples(self):
        plan = workflow.prepare({}, [dict(id="p", channels=["logic"])], self.flow.root)
        case = plan["planning"]["request"]["cases"][0]
        def sample(index, value, candidate="one"):
            pair = workflow.pair(case, {"logic": 1}, {"logic": value}, [index])
            return workflow.assess(plan, {"p": pair}, 1, index, 2, candidate)
        a, b = sample(1, 1), sample(2, 1)
        workflow.verify(plan, [a, b], {"p"}, 1, 2)
        forged = deepcopy(b)
        forged["reply"]["result"]["rows"].clear()
        for batch in ([a], [a, a], [a, forged], [sample(1, True), b], [a, sample(2, 1, "other")]):
            with self.assertRaises(ValueError):
                workflow.verify(plan, batch, {"p"}, 1, 2)

    def test_changed_provider_blocks_slice_resume(self):
        env = test_detached.Detached()
        env.setUp()
        self.addCleanup(env.doCleanups)
        env.init()
        adapter = env.skills / "x2x-eval/scripts/workflow_adapter.py"
        adapter.write_text("# changed")
        self.assertIn("changed required evaluator", env.control("resume", code=2))

    def test_empty_explicit_provider_cannot_fall_back_to_workspace(self):
        cfg = dict(routing=dict(skillPaths={"x2x-eval": ""}))
        with self.assertRaisesRegex(ValueError, "explicit x2x-eval"):
            workflow.prepare(cfg, [dict(id="p", channels=["logic"])], self.flow.root)

    def test_outage_preserves_independently_measured_defects(self):
        f = self.flow
        with patch.object(workflow, "assess", side_effect=workflow.Unavailable("offline")):
            result = f.execute()
        self.assertEqual((result["status"], result["route"]), ("BLOCKED", "ENVIRONMENT"))
        self.assertEqual(result["requiredEvaluation"]["samples"], 0)
        gaps = get(f.out / "attempt-01/gaps.json")
        self.assertEqual([(g["id"], g["channel"]) for g in gaps], [("CASE-2", "logic")])
        self.assertFalse((f.out / "delivery.json").exists())

    def test_wrong_candidate_and_changed_source_fail_even_for_consistent_replies(self):
        plan = workflow.prepare({}, [dict(id="p", channels=["logic"])], self.flow.root)
        case = plan["planning"]["request"]["cases"][0]
        values = dict(logic=True)
        receipt = workflow.assess(plan, {"p": workflow.pair(case, values, values, "receipt")}, 1, 1, 1, "a")
        workflow.verify(plan, [receipt], {"p"}, 1, 1, candidate="a", baseline={"p": values})
        for fields in [dict(candidate="b"), dict(baseline={"p": dict(logic=1)})]:
            with self.assertRaises(ValueError):
                workflow.verify(plan, [receipt], {"p"}, 1, 1, **fields)

    def test_source_channels_include_implicit_dom_and_behavior(self):
        spec = dict(id="p", input={}, fieldChecks=[], behaviorEvidence={"capture": True})
        case = workflow.descriptor(spec, False)
        self.assertEqual(set(case["dimensions"]), {"functional", "ui", "dom", "path"})
