"""逐路径验证补证、复核和实现预算，保留终验退回的原样本。"""
from pathlib import Path
import unittest

import test_migration_loop
import test_replay
import test_slice_evidence
from test_detached import get, put, sha
import replay


class RetryCounts(unittest.TestCase):
    def setUp(self):
        self.flow = test_replay.Replay()
        self.flow.setUp()
        self.state = self.flow.state

    def record_failure(self, route, **finding):
        self.state["revision"] += 1
        return self.flow.record(a=dict(finding, route=route), b=dict(route=None))

    def test_reclassification_keeps_distinct_limits(self):
        for route in ("TEST", "SOURCE", "DATA", "MODEL", "REVIEW", "ENVIRONMENT"):
            self.assertFalse(self.record_failure(route))
        self.assertFalse(self.record_failure("IMPLEMENTATION"))
        self.assertTrue(self.record_failure("SOURCE"))
        row, = self.state["pendingReplays"]
        self.assertEqual(row["attempts"], 1)
        self.assertEqual(row["retryCounts"]["SOURCE"], 2)
        replay.reset_exhausted(self.state, ["other"])
        self.assertEqual(replay.exhausted(self.state), {"pay"})
        replay.reset_exhausted(self.state, ["pay"])
        self.assertFalse(replay.exhausted(self.state))
        self.assertTrue(self.record_failure("TEST"))
        replay.reset_exhausted(self.state, ["pay"])
        self.assertTrue(self.record_failure("IMPLEMENTATION"))
        replay.reset_exhausted(self.state, ["pay"])
        self.assertEqual(row["attempts"], 0)
        self.assertTrue(self.record_failure("DATA"))

    def test_each_required_end_counted_once_per_failure(self):
        self.assertFalse(self.record_failure("TEST", side="target"))
        blocked = {"status": "BLOCKED"}
        self.assertFalse(self.record_failure("TEST", results={"sourceFields": blocked, "sourceActions": blocked}))
        row, = self.state["pendingReplays"]
        self.assertEqual(row["retryCounts"], {"SOURCE": 1, "TARGET": 1})
        self.assertTrue(self.record_failure("TEST", results={"sourceActions": blocked, "targetFields": blocked}))
        self.assertEqual(row["retryCounts"], {"SOURCE": 2, "TARGET": 2})
        self.assertEqual(row["attempts"], 0)

    def test_external_wait_is_not_a_test_failure(self):
        self.assertFalse(self.record_failure("TEST"))
        item = self.flow.result["acceptanceResults"][0]
        item["status"] = "BLOCKED"
        for _ in range(4):
            self.assertFalse(self.record_failure("ENVIRONMENT"))
        item["status"] = "FAIL"
        self.assertTrue(self.record_failure("TEST"))
        row, = self.state["pendingReplays"]
        self.assertEqual(row["retryCounts"], {"TEST": 2})

    def test_pending_before_categorization_retains_implementation_attempts(self):
        self.assertFalse(self.record_failure("IMPLEMENTATION"))
        row, = self.state["pendingReplays"]
        row.pop("retryCounts", None)
        self.assertFalse(self.record_failure("REVIEW"))
        self.assertTrue(self.record_failure("IMPLEMENTATION"))

    def test_unmapped_auxiliary_failure_cannot_discard_all_original_samples(self):
        self.state["workflowStatus"] = "final_validating"
        for p in self.flow.plan["paths"]:
            del p["input"]
            p.update(steps=["confirm"], assets=[])
        result = self.flow.result
        row = result["acceptanceResults"][0]
        row["responsibleLayer"] = "source"
        for check in result["checks"]:
            check["exitCode"] = 0
        row["evidenceIds"].append("aux")
        result["checks"].append(dict(result["checks"][0], id="aux", acceptanceCheckIds=["aux"], exitCode=1))
        self.assertFalse(self.flow.record())
        self.assertTrue(self.flow.record())
        self.assertEqual([(r["pathId"], r["checkIds"], r["retryCounts"]) for r in self.state["pendingReplays"]],
                         [("a", ["aux"], {"TEST": 2}), ("b", ["aux"], {"TEST": 2})])

    def test_external_blocker_cannot_override_a_measured_implementation_failure(self):
        self.flow.result["acceptanceResults"][0]["status"] = "BLOCKED"
        for phase in ("validating", "final_validating"):
            self.state["workflowStatus"] = phase
            with self.assertRaisesRegex(ValueError, "BLOCKED.*IMPLEMENTATION"):
                self.record_failure("IMPLEMENTATION")
            self.assertEqual(self.state["pendingReplays"], [])

    def test_missing_observation_cannot_hide_a_measured_failure_behind_a_blocker(self):
        self.flow.result["acceptanceResults"][0]["status"] = "BLOCKED"
        results = {"targetFields": {"status": "BLOCKED"}, "visualChecks": {"status": "FAIL"}}
        with self.assertRaisesRegex(ValueError, "BLOCKED.*IMPLEMENTATION"):
            self.record_failure("TEST", results=results)
        self.assertEqual(self.state["pendingReplays"], [])

    def test_mixed_measurements_charge_each_responsibility_once(self):
        failed = {"status": "FAIL"}
        results = {"sourceChannels": failed, "targetChannels": failed, "targetFields": failed}
        self.assertFalse(self.record_failure("TEST", side="target", results=results,
                                             missingChannels=["tree", "screenshot"]))
        row, = self.state["pendingReplays"]
        self.assertEqual((row["attempts"], row["retryCounts"]), (1, {"SOURCE": 1, "TARGET": 1}))
        self.assertTrue(self.record_failure("IMPLEMENTATION"))
        replay.reset_exhausted(self.state, ["pay"])
        self.assertEqual((row["attempts"], row["retryCounts"]), (0, {"SOURCE": 1, "TARGET": 1}))
        self.assertTrue(self.record_failure("TEST", side="target", results={"sourceChannels": failed}))
        self.assertEqual((row["attempts"], row["retryCounts"]), (0, {"SOURCE": 2, "TARGET": 2}))

    def test_field_difference_and_missing_sibling_keep_both_budgets(self):
        fields = dict(status="BLOCKED", issues=[dict(status="FAIL", kind="field-mismatch"),
                                                dict(status="BLOCKED", kind="missing-field")])
        self.assertFalse(self.record_failure("TEST", results={"targetFields": fields}))
        row, = self.state["pendingReplays"]
        self.assertEqual((row["attempts"], row["retryCounts"]), (1, {"TARGET": 1}))
        self.assertTrue(self.record_failure("IMPLEMENTATION"))

    def test_each_path_counts_its_own_final_rejections(self):
        self.state["workflowStatus"] = "final_validating"
        self.assertFalse(self.record_failure("SOURCE"))
        self.assertFalse(self.flow.record(b=dict(route="SOURCE"), a=dict(route=None)))
        self.assertTrue(self.record_failure("SOURCE"))
        self.assertEqual([p["retryCounts"]["SOURCE"] for p in self.state["pendingReplays"]], [2, 1])
        replay.reset_exhausted(self.state, ["pay"])
        self.assertTrue(self.flow.record(b=dict(route="SOURCE"), a=dict(route=None)))


class SliceRetryLimits(unittest.TestCase):
    def setUp(self):
        self.flow = f = test_slice_evidence.SliceEvidence()
        self.addCleanup(f.doCleanups)
        f.setUp()
        self.control = f.env.control

    def approve_slice(self):
        ready = self.flow.request(repaired=True)
        self.flow.check(ready, 0)
        self.assertEqual(self.flow.verify(ready)["result"], "FINAL_READY")

    def test_final_probe_failure_survives_local_pass_recovery_and_replan(self):
        f = self.flow
        f.freeze(attempts=3)
        fault = f.root / "probe_incomplete"
        for count, expected in enumerate(("WORK_READY", "WORK_READY", "NEEDS_REPLAN"), 1):
            self.approve_slice()
            ready = self.control("request-final-validation")
            fault.touch()
            f.check(ready, 2)
            fault.unlink()
            reply = self.control("apply-final-result", "--result", ready["resultPath"])
            self.assertEqual(reply["result"], expected)
            if count == 1:
                original = get(f.state)["pendingReplays"]
            if count == 2:
                f.state.unlink()
                self.assertEqual(self.control("recover")["result"], "RECOVERED")
            self.assertEqual(self.control("resume")["result"], expected)
        pending = self.control("status")["pendingReplays"]
        self.assertEqual([(p["pathId"], p["attempts"], p["retryCounts"]) for p in pending],
                         [("A", 0, {"TEST": 3}), ("B", 0, {"TEST": 3})])
        diag = f.root / "diagnosis.json"
        put(diag, dict(f.binding(), confidence="suspected", hypothesis="collector", owner="test",
                       acceptanceIds=["sum"], symptom="partial replay", evidence="missing paths",
                       nextAction="collect both inputs"))
        self.control("replan", "--diagnosis", diag, "--strategy", "isolate capture destinations")
        paths = [p for group in get(f.root / "work_packet.json")["repairGroups"] for p in group["paths"]]
        self.assertEqual([p["inputSha256"] for p in paths], [p["inputSha256"] for p in original])
        self.assertTrue(all(p["final"] and not p.get("retryCounts") for p in paths))
        self.approve_slice()
        self.assertTrue(get(f.state)["pendingReplays"])
        final = self.control("request-final-validation")
        f.check(final, 0)
        result = Path(final["resultPath"])
        audit = dict(f.binding(), auditor="reviewer", taskIds=["TASK-sum"], status="PASS",
                     resultSha256=sha(result), openFindings=[])
        for key, name in (("inventory", "implementation_ledger.json"), ("reuse", "migration_contract.json"),
                          ("regression", get(result)["checks"][0]["logPath"])):
            audit[key] = dict(path=name, sha256=sha(f.root / name))
        put(f.root / "audit.json", audit)
        self.assertEqual(self.control("apply-final-result", "--result", result)["result"], "COMPLETE")
        self.assertEqual(get(f.state)["pendingReplays"], [])

    def test_source_disagreement_reopens_until_its_own_limit(self):
        f = self.flow

        def configure(plan, probe):
            probe.write_text(probe.read_text().replace(
                'payload={"sum": total}', 'payload={"sum": total + int(side == "source" and (root / "wrong").exists())}'))
            for path in plan["paths"]:
                path["assets"][0]["sha256"] = sha(probe)

        f.freeze(attempts=2, configure=configure)
        for count, expected in enumerate(("WORK_READY", "NEEDS_REPLAN"), 1):
            self.approve_slice()
            ready = self.control("request-final-validation")
            fault = f.root / "wrong"
            fault.touch()
            f.check(ready, 2)
            fault.unlink()
            self.assertEqual(self.control("apply-final-result", "--result", ready["resultPath"])["result"], expected)
            item, = get(f.state)["pendingReplays"]
            self.assertEqual((item["pathId"], item["attempts"], item["retryCounts"]), ("B", 0, {"SOURCE": count}))
            self.assertEqual(item["remediations"], ["COLLECT_SOURCE"])

    def test_local_implementation_and_probe_failure_do_not_share_a_signature_budget(self):
        f = self.flow
        f.freeze(attempts=2)
        for code, expected, count in ((1, "WORK_READY", 1), (2, "WORK_READY", 1), (2, "NEEDS_REPLAN", 2)):
            if code == 2:
                (f.root / "probe_incomplete").touch()
            ready = f.request(repaired=code == 2)
            f.check(ready, code)
            path = Path(ready["resultPath"])
            put(path, dict(get(path), failureSignature="binding"))
            self.assertEqual(f.verify(ready)["result"], expected)
            item, = get(f.state)["sliceStates"]
            self.assertEqual((item["lastFailureSignature"], item["consecutiveFailureCount"]), ("binding", count))
        self.assertEqual([p["attempts"] for p in get(f.state)["pendingReplays"]], [1, 0])


class ReopenedOwners(unittest.TestCase):
    def setUp(self):
        self.flow = c = test_migration_loop.MigrationLoopTest()
        c.setUp()
        self.addCleanup(c.tearDown)
        self.root = c.migration_dir
        c.contract["slices"][1]["acceptanceIds"].append("acc.three")
        c.contract["slices"].pop()
        c.contract["migrationTopology"].update(orderedSliceIds=["slice.one", "slice.two"],
                                                layers=[["slice.one"], ["slice.two"]])
        put(c.contract_path, c.contract)
        ledger = get(c.ledger_path)
        ledger["entries"][2]["sliceId"] = "slice.two"
        put(c.ledger_path, ledger)
        c.initialize(max_attempts=2)
        c.approve_active()
        c.approve_active()

    def reject(self, *failed):
        self.flow.request_final_validation()
        path = self.root / "validation_result.json"
        rows = [dict(acceptanceId=aid, ownerSlice=s["id"], responsibleLayer="source",
                     status="FAIL" if aid in failed else "PASS", evidenceIds=[aid])
                for s in self.flow.contract["slices"] for aid in s["acceptanceIds"]]
        put(path, dict(finalStatus="FAIL", acceptanceResults=rows, checks=[]))
        return self.flow.run_loop("apply-final-result", "--result", str(path), "--fixture")

    def replan(self):
        self.assertEqual(get(self.root / "execution_state.json")["activeAcceptanceIds"], ["acc.two"])
        path = self.root / "diagnosis.json"
        put(path, dict(self.flow.bindings(), confidence="suspected", hypothesis="collector", owner="source",
                       acceptanceIds=["acc.two"], symptom="stale reference", evidence="log",
                       nextAction="check reference"))
        self.flow.run_loop("replan", "--diagnosis", str(path), "--strategy", "verify reference first")
        return get(self.root / "work_packet.json")

    def test_later_owner_retains_all_failed_samples_without_resetting_other_budgets(self):
        self.reject("acc.two")
        self.flow.approve_active()
        self.reject("acc.one", "acc.two", "acc.three")
        self.assertEqual(self.flow.approve_active()["result"], "NEEDS_REPLAN")
        packet = self.replan()
        self.assertEqual(packet["acceptanceIds"], ["acc.two", "acc.three"])
        self.assertEqual([task for wave in packet["taskWaves"] for task in wave], ["TASK-acc.two", "TASK-acc.three"])
        self.assertEqual(len(packet["pathIds"]), 2)
        self.assertEqual({p["acceptanceId"]: p["retryCounts"].get("SOURCE", 0)
                          for g in packet["repairGroups"] for p in g["paths"]}, {"acc.two": 0, "acc.three": 1})
        self.flow.approve_active()
        self.assertEqual(self.reject("acc.three")["result"], "NEEDS_REPLAN")

    def test_dependent_reopens_whole_slice_even_when_only_one_sample_failed(self):
        self.reject("acc.two")
        self.flow.approve_active()
        self.reject("acc.one", "acc.two")
        self.assertEqual(self.flow.approve_active()["result"], "NEEDS_REPLAN")
        packet = self.replan()
        self.assertEqual(packet["acceptanceIds"], ["acc.two", "acc.three"])
        self.assertEqual([g["acceptanceId"] for g in packet["repairGroups"]], ["acc.two"])

    def test_first_owner_keeps_diagnosis_narrow_and_restores_other_outstanding_work(self):
        self.reject("acc.two")
        self.flow.approve_active()
        self.assertEqual(self.reject("acc.two", "acc.three")["result"], "NEEDS_REPLAN")
        self.assertEqual(self.replan()["acceptanceIds"], ["acc.two", "acc.three"])

    def test_local_rejection_only_diagnoses_exhausted_items_and_restores_the_rest(self):
        c = self.flow
        self.reject("acc.two")
        c.request_validation()
        result = c.slice_result(verdict="REJECT", statuses={"acc.two": "FAIL", "acc.three": "FAIL"})
        doc = get(result)
        for row in doc["acceptanceResults"]:
            row["responsibleLayer"] = "source"
        put(result, doc)
        response = c.run_loop("verify-current", "--result", str(result))
        self.assertEqual(response["result"], "NEEDS_REPLAN")
        self.assertEqual(response["failedAcceptanceIds"], ["acc.two", "acc.three"])
        self.assertEqual(c.run_loop("resume")["activeAcceptanceIds"], ["acc.two"])
        packet = self.replan()
        self.assertEqual(packet["acceptanceIds"], ["acc.two", "acc.three"])
        self.assertEqual({p["acceptanceId"]: p["retryCounts"].get("SOURCE", 0)
                          for g in packet["repairGroups"] for p in g["paths"]}, {"acc.two": 0, "acc.three": 1})

    def test_local_rejection_keeps_other_owners_queued_after_recovery(self):
        c = self.flow
        self.reject("acc.one", "acc.two")
        c.request_validation()
        result = c.slice_result(verdict="REJECT", statuses={"acc.one": "FAIL"})
        self.assertEqual(c.run_loop("verify-current", "--result", str(result))["result"], "WORK_READY")
        c.run_loop("recover")
        self.assertEqual({r["acceptanceId"] for r in c.run_loop("status")["reopenQueue"]},
                         {"acc.one", "acc.two"})
        c.approve_active()
        self.assertEqual([r["acceptanceId"] for r in c.run_loop("status")["reopenQueue"]], ["acc.two"])

    def test_external_blocker_requires_concrete_prerequisites_and_recovery_instructions(self):
        c = self.flow
        self.reject("acc.one")
        c.set_ledger_status("acc.one", "blocked")
        c.request_validation()
        blocker = dict(acceptanceId="acc.one", kind="missing_device", reason="device unavailable",
                       evidence=["connection timed out"], unblockCondition="device online",
                       resumeCommands=["check device"])
        for field, value in (("evidence", ["   "]), ("resumeCommands", [" {{command}} "]),
                             ("reason", "  "), ("unblockCondition", "   TODO")):
            result = c.slice_result(verdict="BLOCKED", statuses={"acc.one": "BLOCKED"},
                                    blockers=[dict(blocker, **{field: value})])
            rejected = c.run_loop_raw("verify-current", "--result", str(result))
            self.assertEqual(rejected.returncode, 2, field)
            self.assertIn(field, rejected.stderr)
        result = c.slice_result(verdict="BLOCKED", statuses={"acc.one": "BLOCKED"}, blockers=[blocker])
        self.assertEqual(c.run_loop("verify-current", "--result", str(result))["result"], "WAITING_EXTERNAL")
        self.assertEqual(c.run_loop_raw("resume-external", "--slice", "slice.one", "--evidence",
                                        " {{proof}} ").returncode, 2)
        self.assertEqual(c.run_loop("resume-external", "--slice", "slice.one", "--evidence",
                                    "device online")["result"], "WORK_READY")

    def test_reviewed_revision_does_not_clear_an_external_blocker(self):
        import governance as gov
        c = self.flow
        self.reject("acc.one")
        c.set_ledger_status("acc.one", "blocked")
        c.request_validation()
        blocker = dict(acceptanceId="acc.one", kind="missing_device", reason="device absent",
                       evidence=["connection timed out"], unblockCondition="device online",
                       resumeCommands=["check device"])
        path = c.slice_result(verdict="BLOCKED", statuses={"acc.one": "BLOCKED"}, blockers=[blocker])
        c.run_loop("verify-current", "--result", str(path))
        plan = get(self.root / "plan.json")
        plan["tasks"][0]["requirement"] = "clarified task"
        put(self.root / "candidate.json", c.contract)
        put(self.root / "candidate-plan.json", plan)
        request = self.root / "request.json"
        put(request, dict(c.bindings(), id="clarification", author="spec", reviewer="reviewer",
                          evidence="reviewed dependency", reason="clarify task", rollback="restore task",
                          candidateSha256=gov.digest(c.contract), newPlanSha256=gov.digest(plan),
                          affectedAcceptanceIds=["acc.one"]))
        result = c.run_loop("revise", "--change", str(request), "--fixture")
        self.assertEqual(result["result"], "WAITING_EXTERNAL")
        c.run_loop("recover")
        self.assertEqual(c.run_loop("status")["blockedBySlice"]["slice.one"], [blocker])
        self.assertEqual(c.run_loop("resume-external", "--slice", "slice.one", "--evidence",
                                    "device now online")["result"], "WORK_READY")

    def test_partial_environment_restoration_replays_every_restored_item(self):
        c = self.flow
        ids = ["acc.two", "acc.three"]
        self.reject(*ids)
        for aid in ids:
            c.set_ledger_status(aid, "blocked")
        c.request_validation()
        blocks = [dict(acceptanceId=aid, kind="missing_device", reason="device unavailable",
                       evidence=["connection timed out"], unblockCondition="device online",
                       resumeCommands=["check device"]) for aid in ids]
        result = c.slice_result(verdict="BLOCKED", statuses=dict.fromkeys(ids, "BLOCKED"), blockers=blocks)
        self.assertEqual(c.run_loop("verify-current", "--result", str(result))["result"], "WAITING_EXTERNAL")
        args = ["resume-external", "--slice", "slice.two", "--evidence", "device online", "--acceptance-id"]
        self.assertEqual(c.run_loop(*args, ids[0])["result"], "WAITING_EXTERNAL")
        c.run_loop("recover")
        self.assertEqual(c.run_loop_raw(*args, ids[0]).returncode, 2)
        self.assertEqual(c.run_loop(*args, ids[1])["result"], "WORK_READY")
        self.assertEqual(get(self.root / "execution_state.json")["activeAcceptanceIds"], ids)

    def test_mixed_final_rejection_keeps_external_work_across_recovery(self):
        import assessment
        c = self.flow
        c.request_final_validation()
        path = self.root / "validation_result.json"
        statuses = {"acc.one": "BLOCKED", "acc.two": "FAIL", "acc.three": "PASS"}
        rows = [dict(acceptanceId=aid, ownerSlice=s["id"], status=statuses[aid], evidenceIds=[aid])
                for s in c.contract["slices"] for aid in s["acceptanceIds"]]
        put(path, dict(finalStatus="FAIL", acceptanceResults=rows, checks=[]))
        work = c.run_loop("apply-final-result", "--result", str(path), "--fixture")
        self.assertEqual(work["result"], "WORK_READY")
        state = get(self.root / "execution_state.json")
        self.assertEqual([r["acceptanceId"] for r in assessment._external_blockers(state)], ["acc.one"])
        c.run_loop("recover")
        c.approve_active()
        self.assertEqual(c.run_loop("resume")["result"], "WAITING_EXTERNAL")
        self.assertEqual(c.run_loop_raw("request-final-validation").returncode, 2)
        self.assertEqual(c.run_loop_raw("resume-external", "--final", "--evidence", "PASS").returncode, 2)
        self.assertEqual(c.run_loop("resume-external", "--final", "--evidence", "device reconnected")["result"],
                         "FINAL_READY")
        self.assertEqual(c.run_loop("can-finalize")["result"], "FINAL_READY")
        self.assertEqual(c.request_final_validation()["result"], "FINAL_VALIDATION_REQUIRED")

    def test_whitespace_cannot_restore_an_external_prerequisite(self):
        c = self.flow
        c.request_final_validation()
        path = self.root / "validation_result.json"
        rows = [dict(acceptanceId=aid, ownerSlice=s["id"], status="BLOCKED", evidenceIds=[aid])
                for s in c.contract["slices"] for aid in s["acceptanceIds"]]
        put(path, dict(finalStatus="BLOCKED", acceptanceResults=rows, checks=[]))
        self.assertEqual(c.run_loop("apply-final-result", "--result", str(path), "--fixture")["result"], "WAITING_EXTERNAL")
        failed = c.run_loop_raw("resume-external", "--final", "--evidence", " \t ")
        self.assertEqual(failed.returncode, 2)
        self.assertIn("resume-external.evidence", failed.stderr)
        for proof in ("PASS", "device ready"):
            self.assertEqual(c.run_loop_raw("resume-external", "--final", "--evidence", proof).returncode, 2)
        args = ["resume-external", "--final", "--acceptance-id", "acc.one", "--evidence"]
        self.assertEqual(c.run_loop_raw(*args, "PASS").returncode, 2)
        self.assertEqual(c.run_loop(*args, "device ready")["result"], "WAITING_EXTERNAL")
        self.assertEqual(c.run_loop("can-finalize")["result"], "WAITING_EXTERNAL")
        self.assertEqual(c.run_loop_raw(*args, "device ready").returncode, 2)
        result = c.run_loop("resume-external", "--final", "--acceptance-id", "acc.two",
                            "--acceptance-id", "acc.three", "--evidence", "shared service restored")
        self.assertEqual(result["result"], "FINAL_READY")
