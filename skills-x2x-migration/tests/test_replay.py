"""跨路径复测、失败分流与冻结证据约束。"""
from copy import deepcopy
import json
from pathlib import Path
import sys
import tempfile
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "x2x-migration/x2x-migration-orchestrator/scripts"))
import evidence
import governance as gov
import replay


class Replay(unittest.TestCase):
    def setUp(self):
        case = dict(acceptanceId="pay", acceptanceCheckId="check", input={"sku": "book"},
                    kind="integration-test", target="app", assertion="paid")
        self.plan = dict(paths=[dict(case, id="a"), dict(case, id="b", target="web")])
        self.state = dict(planSha256=gov.digest(self.plan), revision=5, maxAttemptsPerFailure=2,
                          workflowStatus="running", pendingReplays=[])
        self.result = dict(
            acceptanceResults=[dict(acceptanceId="pay", status="FAIL", evidenceIds=["app", "web"])],
            checks=[dict(id=end, target=end, kind="integration-test", acceptanceIds=["pay"],
                         acceptanceCheckIds=["check"], executed=True, exitCode=1)
                    for end in ("app", "web")])

    def record(self, **findings):
        return replay.record(self.state, self.plan, self.result, findings, passed=False)

    def test_grouped_targets_retain_individual_proof_and_budget(self):
        self.assertFalse(self.record())
        groups = replay.groups(self.state, ["pay"])
        self.assertEqual(len(groups), 1)
        self.assertEqual([r["checkIds"] for r in groups[0]["paths"]], [["app"], ["web"]])
        self.state["revision"] += 2
        self.result["checks"][1]["exitCode"] = 0
        self.result["checks"][0]["exitCode"] = 6
        self.result["failureSignature"] = "different symptom"
        self.assertTrue(self.record())
        self.assertEqual([(r["pathId"], r["firstFailure"], r["attempts"])
                          for r in self.state["pendingReplays"]], [("a", 5, 2), ("b", 5, 1)])

    def test_missing_recorder_and_conflicts_do_not_spend_implementation_attempts(self):
        self.record(a=dict(route="TEST"), b=dict(route="SOURCE"))
        self.assertEqual([r["attempts"] for r in self.state["pendingReplays"]], [0, 0])
        self.assertEqual({r["route"] for r in replay.groups(self.state, ["pay"])}, {"TEST", "SOURCE"})
        self.assertFalse(replay.groups(self.state, ["another"]))

    def test_revised_plan_may_add_coverage_but_cannot_replace_or_remove_failed_sample(self):
        self.record()
        new = deepcopy(self.plan)
        new["paths"].append(dict(new["paths"][0], id="extra", input={"sku": "pen"}))
        replay.ensure_retained(self.state, new)
        for key, val in (("input", {"sku": "pen"}), ("assertion", "started"), ("id", "other")):
            changed = deepcopy(new)
            changed["paths"][0][key] = val
            with self.assertRaisesRegex(ValueError, "retain original"):
                replay.ensure_retained(self.state, changed)
        new["paths"].pop(0)
        with self.assertRaisesRegex(ValueError, "retain original"):
            replay.ensure_retained(self.state, new)

    def test_cross_plan_replay_rechecks_original_snapshot(self):
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            draft = root / "plan.json"
            draft.write_text(json.dumps(self.plan))
            stamp = self.state["planSha256"] = gov.snapshot(root, draft)
            self.record()
            updated = dict(self.plan, tasks=[])
            self.state["planSha256"] = gov.digest(updated)
            replay.ensure_retained(self.state, updated, root)
            (root / "frozen" / (stamp + ".json")).write_text("{}")
            with self.assertRaisesRegex(ValueError, "frozen plan changed"):
                replay.ensure_retained(self.state, updated, root)

    def test_unavailable_external_probe_preserves_blocker_without_a_fake_receipt(self):
        blocked = dict(checks=[dict(c, executed=False, exitCode=None) for c in self.result["checks"]],
                       acceptanceResults=[dict(acceptanceId="pay", status="BLOCKED")])
        findings = evidence.verify_paths(None, self.state, self.plan, blocked, ["pay"])
        self.assertEqual({k: v["route"] for k, v in findings.items()},
                         {"a": "ENVIRONMENT", "b": "ENVIRONMENT"})
        self.assertFalse(replay.record(self.state, self.plan, blocked, findings, passed=False))
        self.assertTrue(all(r["attempts"] == 0 for r in self.state["pendingReplays"]))

    def test_wrong_consumed_input_is_a_data_problem(self):
        first = self.plan["paths"][0]
        check = self.result["checks"][0]
        pair = {side: dict(side=side, caseId="a", verificationId="v", consumedInput={"sku": "pen"},
                           runId=side) for side in ("source", "target")}
        report = evidence.evaluate(None, self.plan, check, "v", {"a": pair}, set())
        self.assertEqual(report["a"]["route"], "DATA")
        self.assertEqual(evidence.exit_code(0, report), 2)
        self.assertEqual(evidence.exit_code(7, report), 7)
        with self.assertRaisesRegex(ValueError, "missing or extraneous"):
            evidence.evaluate(None, self.plan, check, "v", {}, set())
        with self.assertRaisesRegex(ValueError, "missing replay"):
            evidence.verify_paths(None, self.state, self.plan,
                dict(checks=[], acceptanceResults=[dict(acceptanceId=first["acceptanceId"],
                                                       status="PASS")]), ["pay"])


class PairedCapture(unittest.TestCase):
    def setUp(self):
        import base64
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name).resolve()
        self.case = dict(id="send", acceptanceId="a", acceptanceCheckId="check",
                         target="cli", kind="runtime", input={"submit": False},
                         interactionCoverage={}, behaviorEvidence=dict(
                             channels={"submit": 0}, effects=[], capture=True))
        self.check = dict(acceptanceIds=["a"], acceptanceCheckIds=["check"], target="cli", kind="runtime")
        self.pair = {}
        image = base64.b64decode("iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAQAAAC1HAwCAAAAC0lEQVR42mNk+A8A"
                                 "AQUBAScY42YAAAAASUVORK5CYII=")
        for side in ("source", "target"):
            build = self.store(side + ".bin", side.encode())
            tree = self.store(side + ".json", b'{"id":"save","clickable":true}')
            shot = self.store(side + ".png", image)
            binding = dict(verificationId="check-run", runId=side, buildSha256=build["sha256"],
                           inputSha256=gov.digest(self.case["input"]))
            capture = dict(captureId="frame-" + side,
                           media=dict(tree=tree["sha256"], screenshot=shot["sha256"]),
                           events=[dict(binding, event=stage, captureId="frame-" + side)
                                   for stage in ("loaded", "consumed", "ready", "snapshot")])
            probe = dict(binding, caseId="send", side=side, triggerId="choose", triggerAt=1,
                         channels={"submit": dict(source="tap", enabled=True, start=0, end=2)},
                         events=[], capture=capture)
            self.pair[side] = dict(verificationId="check-run", caseId="send", side=side, runId=side,
                                   consumedInput=self.case["input"], tree=tree, screenshot=shot,
                                   build=build, behaviorEvidence=probe)

    def store(self, name, data):
        file = self.root / name
        file.write_bytes(data)
        return dict(path=name, sha256=gov.sha(file))

    def evaluate(self):
        return evidence.evaluate(self.root, dict(paths=[self.case]), self.check, "check-run",
                                 {"send": self.pair}, set())["send"]

    def test_matching_bytes_allowed_but_hard_link_and_mixed_execution_rejected(self):
        import os
        self.assertIsNone(self.evaluate()["route"])
        self.pair["target"]["runId"] = "stale"
        self.assertIn("mixed execution", self.evaluate()["reason"])
        self.pair["target"]["runId"] = "target"
        (self.root / "target.png").unlink()
        os.link(self.root / "source.png", self.root / "target.png")
        self.assertIn("reused media", self.evaluate()["reason"])

    def test_text_cannot_substitute_for_a_screenshot_even_with_matching_digest(self):
        row = self.pair["target"]
        row["screenshot"] = self.store("fake.png", b"pass")
        row["behaviorEvidence"]["capture"]["media"]["screenshot"] = row["screenshot"]["sha256"]
        self.assertEqual(self.evaluate()["route"], "TEST")
