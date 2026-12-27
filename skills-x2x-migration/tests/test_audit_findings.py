"""审计退回必须绑定原样本、修复人、独立复审及最终证据。"""
import sys
import unittest
from pathlib import Path

import test_migration_loop
import test_action_evidence
import test_slice_evidence
from test_detached import get, put, sha

ENTRY = Path(__file__).resolve().parents[1] / "x2x-migration/x2x-migration-orchestrator"
sys.path.insert(0, str(ENTRY / "scripts"))
import audit_findings as audit
import governance as gov


class CoverageObligations(unittest.TestCase):
    def setUp(self):
        self.path = dict(id="original", acceptanceId="pay", acceptanceCheckId="check",
                         kind="runtime", target="cli", steps=["pay"], testIds=[], assets=[], facets={})

    def missing(self, **changes):
        clone = dict(self.path, **changes)
        clone["id"] = "added"
        row = dict(conditions={"original": {}}, acceptanceIds=["pay"])
        return audit._test_missing(row, {"paths": [self.path, clone]})

    def test_descriptions_and_unused_files_cannot_extend_a_command(self):
        self.assertTrue(self.missing(steps=["new description"], assertion="different wording"))
        self.assertTrue(self.missing(assets=[{"sha256": "a"*64}]))
        self.assertTrue(self.missing(actions=["tap"], channels=["logic"], expected={"logic": 4}))
        self.path.update(testIds=["A#one", "A#two"])
        self.assertTrue(self.missing(testIds=["A#two"]))
        self.assertFalse(self.missing(testIds=["A#new"]))

    def test_only_executed_input_and_checked_channels_count(self):
        self.path.update(input={}, actions=["tap"], channels=["logic", "api"], expected={"logic": 4})
        self.assertTrue(self.missing(channels=["extra"], actions=["unused"], expected={"logic": 5}))
        self.assertFalse(self.missing(input={"useCoupon": True}))
        self.path["plannedCaseId"] = "pay"
        self.assertTrue(self.missing(channels=["logic"]))
        self.assertFalse(self.missing(channels=["logic", "api", "resources"]))
        self.assertFalse(self.missing(actions=["retry"]))

    def test_aliasing_a_field_or_removing_a_check_is_not_new_coverage(self):
        selector = dict(id="total")
        rule = dict(source=selector, target=selector, expected="10")
        self.path.update(input=None, fieldChecks={"amount": rule})
        self.assertTrue(self.missing(fieldChecks={"alias": dict(rule, kind="value", attribute="text")}))
        self.assertFalse(self.missing(fieldChecks={"amount": dict(rule, before="0")}))
        self.path.update(visualChecks={"regions": [{"id": "amount", "bounds": [0,0,2,2]}]})
        self.assertTrue(self.missing(visualChecks={"regions": [{"id": "alias", "bounds": [0,0,2,2]}]}))
        self.assertFalse(self.missing(visualChecks={"regions": [{"id": "other", "bounds": [1,1,2,2]}]}))

    def test_deleting_guards_or_renaming_a_component_does_not_extend_coverage(self):
        self.path.update(test_action_evidence.scenario(), id="original")
        steps = test_action_evidence.scenario()["actionChecks"]
        steps[0]["source"].pop("required")
        self.assertTrue(self.missing(actionChecks=steps))
        steps[0]["source"]["required"] = ["new-label"]
        self.assertFalse(self.missing(actionChecks=steps))
        self.path["interactionCoverage"] = dict(idMap={"open": "open-btn"})
        self.assertTrue(self.missing(interactionCoverage={}))
        node = dict(id="buy", role="button")
        component = dict(id="one", source=[node], target=[node])
        self.path["layoutChecks"] = dict(components=[component])
        alias = dict(component, id="another", source=[dict(node, role="BUTTON")])
        self.assertTrue(self.missing(layoutChecks=dict(components=[alias])))
        frame = dict(id="sample", step="open", offsetMs=10)
        self.path["visualChecks"] = dict(frames=[frame])
        self.assertTrue(self.missing(visualChecks=dict(frames=[dict(frame, offsetMs=10.0)])))
        self.assertFalse(self.missing(visualChecks=dict(frames=[dict(frame, offsetMs=11.5)])))

    def test_source_reference_and_implicit_receiver_check_are_not_new_actions(self):
        self.path.update(test_action_evidence.scenario(), id="original")
        self.path["interactionCoverage"] = dict(idMap={"open": "open-btn", "close": "close-btn"})
        action, close = self.path["actions"]
        self.path["actions"] = [dict(action, factRef="initial"), close]
        self.assertTrue(self.missing(actions=[dict(action, factRef="another"), close]))
        self.assertTrue(self.missing(actions=[action, close]))
        self.assertFalse(self.missing(actions=[dict(action, params={"value": 5}), close]))
        checks = test_action_evidence.scenario()["actionChecks"]
        checks[0]["source"]["required"] = ["root", "open"]
        self.assertTrue(self.missing(actionChecks=checks))
        self.path["actions"][0]["itemKey"] = "first"
        self.path["actionChecks"][0]["source"]["itemKey"] = "first"
        self.path["actionChecks"][0]["target"]["itemKey"] = "first"
        checks[0]["source"]["itemKey"] = checks[0]["target"]["itemKey"] = "first"
        self.assertFalse(self.missing(actionChecks=checks))

    def test_layout_relations_ignore_aliases_reordering_and_group_member_removal(self):
        def component(name):
            node = dict(id=name, role="text")
            return dict(id=name, source=[node], target=[node])

        first, second, third = map(component, ("first", "second", "third"))
        second["target"].extend(dict(id=name, role="text") for name in ("part", "icon"))
        self.path.update(input={}, layoutChecks=dict(components=[first, second, third]))
        alias = dict(first, id="renamed", source=[dict(id="first", role="TEXT")])
        for group in (second["target"], second["target"][:-1], list(reversed(second["target"]))):
            candidate = [dict(second, target=group), alias]
            self.assertTrue(self.missing(layoutChecks=dict(components=candidate)))

    def missing_against_both(self, second, **changes):
        other = dict(self.path, id="second", **second)
        candidate = dict(self.path, id="combined", **changes)
        row = dict(acceptanceIds=["pay"], conditions={"original": {}, "second": {}})
        return audit._test_missing(row, dict(paths=[self.path, other, candidate]))

    def test_timed_region_is_new_when_only_stills_checked_that_area(self):
        self.path.update(test_action_evidence.scenario(), id="original")
        area = dict(id="badge", bounds=[0, 0, 1, 1])
        sample = dict(id="loader", step="open", offsetMs=15)
        self.path["visualChecks"] = dict(regions=[area])
        combined = dict(regions=[area], frames=[sample])
        self.assertFalse(self.missing_against_both(dict(visualChecks=dict(frames=[sample])),
                                                   visualChecks=combined))
        self.path["visualChecks"] = combined
        alias = dict(regions=[dict(area, id="alias")], frames=[dict(sample, id="other", offsetMs=15.0)])
        self.assertTrue(self.missing(visualChecks=alias))
        self.assertTrue(self.missing(visualChecks=dict(frames=[sample])))
        self.path["viewport"] = dict(width=2, height=2)
        whole = dict(id="whole", bounds=[0, 0, 2, 2])
        self.assertTrue(self.missing(visualChecks=dict(combined, regions=[area, whole])))

    def test_layout_coverage_tracks_cross_side_pairs_and_only_host_attributes(self):
        a, b, x, y = [dict(id=name, role="text") for name in "abxy"]

        def checks(source, targets, *attributes):
            return dict(components=[dict(id="label", source=[source], target=targets,
                                         attributes=list(attributes))])

        self.path.update(input={}, layoutChecks=checks(a, [x], "text"))
        self.assertFalse(self.missing_against_both(dict(layoutChecks=checks(b, [y])),
                                                   layoutChecks=checks(a, [y])))
        grouped = dict(layoutChecks=checks(a, [x, y]))
        self.assertTrue(self.missing_against_both(grouped, layoutChecks=checks(a, [x, y], "text")))
        self.assertFalse(self.missing_against_both(grouped, layoutChecks=checks(a, [y, x], "text")))

    def test_layout_relations_do_not_span_checkpoints(self):
        self.path.update(test_action_evidence.scenario(), id="original")
        node = dict(id="message", role="text")
        a = dict(id="message", source=[node], target=[node], step="open")
        b = dict(a, step="close")
        self.path["layoutChecks"] = dict(components=[a])
        self.assertTrue(self.missing_against_both(dict(layoutChecks=dict(components=[b])),
                                                  layoutChecks=dict(components=[a, b])))
        b = dict(b, id="details", step="open", source=[dict(node, id="body")], target=[dict(node, id="text")])
        self.assertFalse(self.missing_against_both(dict(layoutChecks=dict(components=[b])),
                                                   layoutChecks=dict(components=[a, b])))

    def test_full_region_cannot_extend_a_known_viewport_by_changing_limits(self):
        rule = dict(deltaThreshold=2, maxChangedPixelRatio=0.25)
        self.path.update(input={}, visualChecks=rule)
        full = dict(id="whole", bounds=[0, 0, 3, 2])
        self.assertFalse(self.missing(visualChecks=dict(rule, regions=[full])))
        self.path["interactionCoverage"] = dict(viewport=dict(width=3, height=2))
        self.assertTrue(self.missing(visualChecks=dict(rule, regions=[full])))
        self.assertTrue(self.missing(visualChecks=dict(rule, regions=[dict(full, deltaThreshold=4)])))
        self.assertTrue(self.missing(visualChecks=dict(rule, regions=[dict(full, deltaThreshold=1)])))
        self.assertTrue(self.missing(visualChecks=dict(rule, deltaThreshold=4,
                                                       regions=[dict(full, deltaThreshold=2)])))
        self.assertFalse(self.missing(visualChecks=dict(rule, regions=[dict(full, bounds=[0, 0, 2, 2])])))
        self.assertTrue(self.missing(interactionCoverage={}, visualChecks=dict(rule, regions=[full])))
        self.path["visualChecks"] = dict(rule, regions=[full])
        self.assertTrue(self.missing(interactionCoverage={}))
        larger = dict(viewport=dict(width=4, height=3))
        self.assertFalse(self.missing(interactionCoverage=larger))
        self.path["interactionCoverage"] = larger
        self.assertTrue(self.missing(interactionCoverage={}))
        self.path["interactionCoverage"] = {}
        self.assertTrue(self.missing(interactionCoverage=larger))

    def test_session_state_is_confirmed_but_extra_capabilities_are_not_business_checks(self):
        session = dict(entry=dict(source="home", target="main"), initialState="empty", capabilities=[])
        self.path.update(input={}, runtimeSession=session)
        self.assertFalse(self.missing(runtimeSession=dict(session, initialState="full")))
        self.assertTrue(self.missing(runtimeSession=dict(session, capabilities=["extra"])))


def fix(fid, evidence):
    return dict(id=fid, cause="missing binding", repair="restore submit event", repairedBy="writer",
                status="PASS", evidence=evidence)


class Routing(unittest.TestCase):
    def test_each_failure_keeps_its_own_action(self):
        cases = {"screenshot": "REPAIR_VISUAL", "after": "REPAIR_VISUAL", "visualChecks": "REPAIR_VISUAL",
                 "tree": "REPAIR_LAYOUT", "layoutChecks": "REPAIR_LAYOUT",
                 "actions": "REPAIR_BEHAVIOR", "interaction": "REPAIR_BEHAVIOR"}
        for channel, expected in cases.items():
            self.assertEqual(audit.route(dict(channel=channel)), expected)
        self.assertEqual(audit.route(dict(channel="tree", route="SOURCE")), "COLLECT_SOURCE")
        self.assertEqual(audit.route(dict(category="TARGET")), "COLLECT_TARGET")
        self.assertEqual(audit.interrupt([dict(category="SPEC")]), "NEEDS_REPLAN")
        self.assertEqual(audit.interrupt([dict(category="SOURCE")]), "BLOCKED")
        self.assertIsNone(audit.interrupt([dict(category="DOM")]))
        results = {key: dict(status="FAIL") for key in ("targetActions", "visualChecks", "layoutChecks")}
        results["visualChecks"]["issues"] = [dict(channel="ignore unrelated metadata")]
        pending = dict(pathId="p", lastFailure=3, route="IMPLEMENTATION")
        state = dict(revision=3, pendingReplays=[pending])
        audit.annotate(state, {"p": dict(results=results)})
        self.assertEqual(pending["remediations"], ["REPAIR_BEHAVIOR", "REPAIR_LAYOUT", "REPAIR_VISUAL"])
        results = {"targetActions": dict(status="BLOCKED"), "sourceFields": dict(status="BLOCKED")}
        pending["route"] = "TEST"
        audit.annotate(state, {"p": dict(results=results)})
        self.assertEqual(pending["remediations"], ["COLLECT_SOURCE", "COLLECT_TARGET"])
        results["targetChannels"] = dict(status="FAIL", issues=[dict(channel="tree"), dict(channel="logic")])
        results["visualChecks"] = dict(status="FAIL")
        audit.annotate(state, {"p": dict(route="TEST", results=results)})
        self.assertEqual(pending["remediations"], ["COLLECT_SOURCE", "COLLECT_TARGET", "REPAIR_BEHAVIOR",
                                                    "REPAIR_LAYOUT", "REPAIR_VISUAL"])

    def test_environment_does_not_block_unrelated_owners(self):
        flow = test_migration_loop.MigrationLoopTest()
        flow.setUp()
        self.addCleanup(flow.tearDown)
        flow.complete_all_slices()
        flow.request_final_validation()
        path = flow.migration_dir / "findings.json"
        first = dict(id="device", category="ENVIRONMENT", acceptanceIds=["acc.one"],
                     evidence="device offline", regression="status online")
        third = dict(id="layout", category="DOM", acceptanceIds=["acc.three"],
                     evidence="missing panel", regression="panel hierarchy")
        blocker = dict(acceptanceId="acc.one", kind="missing_device", reason="device unavailable",
                       evidence=["connection timed out"], unblockCondition="device online",
                       resumeCommands=["check device"])
        put(path, dict(flow.bindings(), auditor="reviewer", openFindings=[first, third],
                       externalBlockers=[blocker]))
        result = flow.run_loop("return-findings", "--report", str(path))
        self.assertEqual(result["activeSliceId"], "slice.three")
        packet = get(flow.migration_dir / "work_packet.json")
        self.assertEqual(set(packet["auditFindings"]), {"layout"})
        self.assertEqual(packet["auditFindings"]["layout"]["remediation"], "REPAIR_LAYOUT")

    def test_shared_finding_requires_each_exhausted_owner_to_replan(self):
        flow = test_migration_loop.MigrationLoopTest()
        flow.setUp()
        self.addCleanup(flow.tearDown)
        flow.initialize(max_attempts=1)
        while flow.approve_active()["result"] == "WORK_READY":
            pass
        flow.request_final_validation()
        path = flow.migration_dir / "findings.json"
        issue = dict(id="shared", acceptanceIds=["acc.one", "acc.three"],
                     evidence="unhandled shared result", regression="verify both consumers")
        put(path, dict(flow.bindings(), auditor="reviewer", openFindings=[issue]))
        result = flow.run_loop("return-findings", "--report", str(path))
        for owner in ("one", "three"):
            self.assertEqual((result["result"], result["activeSliceId"]),
                             ("NEEDS_REPLAN", "slice." + owner))
            put(path, dict(flow.bindings(), acceptanceIds=["acc." + owner], confidence="suspected",
                           symptom="result dropped", hypothesis="stale handler", owner=owner,
                           evidence="trace", nextAction="register handler"))
            fixed = flow.run_loop("replan", "--diagnosis", str(path), "--strategy", "register listener")
            self.assertEqual(fixed["result"], "WORK_READY")
            result = flow.approve_active()
            if owner == "one":
                self.assertEqual(result["auditFindings"]["shared"]["replannedOwners"], ["slice.one"])
                result = flow.approve_active()
        self.assertEqual(result["result"], "FINAL_READY")
        self.assertEqual(result["auditFindings"]["shared"]["attempts"], 0)


class SingleAudit(unittest.TestCase):
    def setUp(self):
        self.ledger = {}
        self.issue = dict(id="A", reason="missed branch")
        self.report = dict(auditor="reviewer", evidence="reviewed entry", findings=[self.issue])

    def submit(self, report, attempt=1, sample="original"):
        return audit.single(self.ledger, report, attempt, {"A": sample}, {"A": ["file"]},
                            {"file": "hash"}, {"A": {"logic": 3}}, freeze="frozen")

    def test_unscoped_duplicate_and_reassigned_findings(self):
        for row in (dict(self.issue, id="B"), dict(self.issue, category="other")):
            with self.assertRaises(ValueError):
                self.submit(dict(self.report, findings=[row]))
        with self.assertRaisesRegex(ValueError, "duplicate"):
            self.submit(dict(self.report, findings=[self.issue] * 2))
        for fields in (dict(reviewed="A"), dict(reviewed=["A", "A"]), dict(evidence=" "),
                       dict(openFindings=[self.issue])):
            with self.assertRaises(ValueError):
                self.submit(dict(self.report, **fields))
        self.assertFalse(self.ledger)
        gap, = self.submit(self.report)
        row = dict(self.issue, findingId=gap["findingId"], reason="different problem")
        with self.assertRaisesRegex(ValueError, "identity changed"):
            self.submit(dict(self.report, findings=[row]), 2)

    def test_clean_audit_cannot_drop_returned_finding_or_replay_another_input(self):
        gap, = self.submit(self.report)
        clean = dict(self.report, findings=[])
        with self.assertRaisesRegex(ValueError, "resolvedFindings"):
            self.submit(clean, 2)
        resolution = fix(gap["findingId"], "checked button after submit")
        clean["resolvedFindings"] = [resolution]
        with self.assertRaisesRegex(ValueError, "original audit sample"):
            self.submit(clean, 2, "different")
        for changed in (dict(status="FAIL"), dict(skipped=True), dict(repairedBy="reviewer"),
                        dict(repairedBy="reviewer "), dict(reviewer="another"), dict(retest={}),
                        dict(evidence=" "), dict(cause=""), dict(id="unknown")):
            with self.assertRaises(ValueError):
                self.submit(dict(clean, resolvedFindings=[dict(resolution, **changed)]), 2)
        self.assertEqual(self.ledger[gap["findingId"]]["status"], "OPEN")
        self.assertEqual(self.submit(clean, 2), [])
        closure = self.ledger[gap["findingId"]]["closure"]
        self.assertEqual(closure["retest"]["inputSha256"], "original")
        self.assertEqual(closure["reviewedAt"], 2)

    def test_reaudit_requires_evidence_beyond_the_verdict(self):
        gap, = self.submit(self.report)
        fid = gap["findingId"]
        for proof in ("   TODO check", "  {{result}}", "PASS", {"value": "log"}):
            with self.subTest(proof=proof), self.assertRaisesRegex(ValueError, "re-audit evidence"):
                self.submit(dict(self.report, findings=[], resolvedFindings=[fix(fid, proof)]), 2)
            self.assertEqual(self.ledger[fid]["status"], "OPEN")

    def test_distinct_findings_share_case_but_require_separate_closure(self):
        report = dict(self.report, findings=[dict(self.issue, findingId=fid) for fid in ["one", "two"]])
        self.submit(report)
        self.submit(self.report, 2)
        self.assertEqual(len(audit.context(self.ledger)["openFindings"]), 3)
        with self.assertRaisesRegex(ValueError, "resolvedFindings"):
            self.submit(dict(self.report, findings=[], resolvedFindings=[fix("one", "evidence")]), 3)
        self.assertEqual({r["status"] for r in self.ledger.values()}, {"OPEN"})


class SliceAudit(unittest.TestCase):
    def setUp(self):
        self.flow = flow = test_slice_evidence.SliceEvidence()
        self.addCleanup(flow.doCleanups)
        flow.setUp()
        flow.freeze()
        self.control = flow.env.control
        self.root = flow.root
        self.issue = dict(id="binding", reason="missing event", category="PATH",
                          evidence="trace lacks submit", regression="submit once", acceptanceIds=["sum"])
        self.validate()

    def validate(self):
        ready = self.flow.request(repaired=True)
        self.flow.check(ready, 0)
        self.flow.verify(ready)
        self.final = self.control("request-final-validation")

    def send(self, *rows, code=0, **extra):
        path = self.root / "findings.json"
        put(path, dict(self.flow.binding(), auditor="reviewer", openFindings=rows, **extra))
        return self.control("return-findings", "--report", path, code=code)

    def test_retained_across_recovery_full_retest_and_fresh_review(self):
        self.assertIn("duplicate", self.send(self.issue, self.issue, code=2))
        result = self.send(self.issue)
        self.assertEqual(result["result"], "WORK_READY")
        issue = result["auditFindings"]["binding"]
        self.assertEqual(issue["owners"], ["calculate"])
        self.assertEqual(issue["remediation"], "REPAIR_BEHAVIOR")
        self.assertEqual(set(issue["conditions"]), {"A", "B"})
        packet = self.root / "work_packet.json"
        packet.unlink()
        self.control("recover")
        self.assertEqual(get(packet)["auditFindings"]["binding"], issue)
        self.validate()
        self.flow.check(self.final, 0)
        result = Path(self.final["resultPath"])
        report = dict(self.flow.binding(), auditor="reviewer", taskIds=["TASK-sum"],
                      resultSha256=sha(result), status="PASS", openFindings=[])
        for key, name in (("inventory", "implementation_ledger.json"), ("reuse", "migration_contract.json"),
                          ("regression", get(result)["checks"][0]["logPath"])):
            report[key] = dict(path=name, sha256=sha(self.root / name))

        def apply(code, **fields):
            put(self.root / "audit.json", dict(report, **fields))
            return self.control("apply-final-result", "--result", result, code=code)
        self.assertIn("resolvedFindings", apply(2))
        note = self.root / "review.txt"
        note.write_text("reviewed event and call count")
        resolution = fix("binding", dict(path="review.txt", sha256=sha(note)))
        for fields in (dict(auditor="writer "), dict(taskIds=["TASK-sum", "TASK-sum"]),
                       dict(findings=[self.issue])):
            apply(2, resolvedFindings=[resolution], **fields)
        for changed in (dict(repairedBy="outsider"), dict(evidence=dict(path="review.txt", sha256="old")),
                        dict(skipped=True), dict(id="another"), dict(status="FAIL")):
            apply(2, resolvedFindings=[dict(resolution, **changed)])
        self.assertEqual(get(self.flow.state)["auditFindings"]["binding"]["status"], "OPEN")
        result = apply(0, resolvedFindings=[resolution])
        self.assertEqual(result["result"], "COMPLETE")
        closed = result["auditFindings"]["binding"]
        self.assertEqual(closed["status"], "CLOSED")
        self.assertEqual(closed["closure"]["resultSha256"], report["resultSha256"])
        self.assertEqual(self.control("delivery-review")["evidenceStatus"], "CURRENT")
        note.write_text("changed")
        self.assertEqual(self.control("delivery-review")["evidenceStatus"], "STALE")

    def test_changes_must_retain_audit_samples_and_scope_requires_review(self):
        result = self.send(dict(self.issue, category="SCOPE"))
        self.assertEqual(result["result"], "NEEDS_REPLAN")
        state = get(self.flow.state)
        plan = gov.plan_for(self.root, state)
        self.assertEqual(audit.replan(state, plan), {"binding": "REANALYZE"})
        plan["paths"][0]["input"] = {"action": "another"}
        with self.assertRaisesRegex(ValueError, "retain original audit path"):
            audit.retain(state, plan)

    def test_missing_test_requires_added_coverage_and_retains_existing_samples(self):
        result = self.send(dict(self.issue, category="TEST"))
        self.assertEqual(result["result"], "NEEDS_REPLAN")
        state = get(self.flow.state)
        plan = gov.plan_for(self.root, state)
        self.assertEqual(audit.replan(state, plan), {"binding": "REVIEW_TEST"})
        plan["paths"].append(dict(plan["paths"][0], id="extra"))
        self.assertEqual(audit.replan(state, plan), {"binding": "REVIEW_TEST"})
        plan["paths"][-1].update(steps=["same click"], assertion="still clickable", note="more tests")
        self.assertEqual(audit.replan(state, plan), {"binding": "REVIEW_TEST"})
        plan["paths"][-1]["input"] = {"action": "inspect after submission"}
        self.assertFalse(audit.replan(state, plan))

    def test_test_design_requires_a_reviewed_extension_without_weakening_original_case(self):
        self.send(dict(self.issue, category="TEST"))
        contract = self.root / "migration_contract.json"
        put(self.root / "candidate.json", get(contract))
        request = self.root / "change.json"
        plan = gov.plan_for(self.root, self.flow.binding())

        def revise(approved=True, code=0):
            put(self.root / "candidate-plan.json", plan)
            change = dict(self.flow.binding(), id="extra-path", author="designer", reviewer="approver",
                          reason="test second input", evidence="absent from original cases",
                          rollback="restore previous test plan", affectedAcceptanceIds=["sum"],
                          candidateSha256=gov.digest(get(contract)), newPlanSha256=gov.digest(plan))
            if approved:
                change["decision"] = dict(self.flow.binding(), questionId="extend", status="approved",
                                          humanReply="add second input", replyEvidence="review record",
                                          subjectSha256=gov.digest(change))
            put(request, change)
            return self.control("revise", "--change", request, code=code)

        original = plan["paths"][1]
        plan["paths"].append(dict(original, id="C"))
        self.assertIn("approved decision", revise(approved=False, code=2))
        self.assertEqual(revise()["result"], "NEEDS_REPLAN")
        plan["paths"][-1]["channels"] = ["ignored"]
        self.assertEqual(revise()["result"], "NEEDS_REPLAN")
        del plan["paths"][-1]["channels"]
        plan["paths"][-1]["input"] = {"action": "submit twice"}
        plan["paths"][1] = dict(original, assertion="ignored")
        self.assertIn("retain original audit path", revise(code=2))
        plan["paths"][1] = original
        self.assertEqual(revise()["result"], "WORK_READY")
        self.control("recover")
        packet = get(self.root / "work_packet.json")
        self.assertEqual(packet["pathIds"], ["A", "B", "C"])
        self.assertEqual(packet["auditFindings"]["binding"]["status"], "OPEN")

    def test_environment_requires_evidence_and_resumes_original_slice(self):
        row = dict(self.issue, category="ENVIRONMENT")
        self.assertIn("externalBlockers", self.send(row, code=2))
        blocker = dict(acceptanceId="sum", kind="missing_device", reason="device unavailable",
                       evidence=["connection timed out"], unblockCondition="device online",
                       resumeCommands=["check device"])
        result = self.send(row, externalBlockers=[blocker])
        self.assertEqual(result["result"], "WAITING_EXTERNAL")
        self.assertEqual(self.control("resume-external", "--slice", "calculate",
                                      "--evidence", "device online")["result"], "WORK_READY")
        self.assertIn("binding", get(self.root / "work_packet.json")["auditFindings"])

    def test_restoring_environment_cannot_clear_an_unrelated_scope_obligation(self):
        blocker = dict(acceptanceId="sum", kind="missing_device", reason="device unavailable",
                       evidence=["connection timed out"], unblockCondition="device online",
                       resumeCommands=["check device"])
        self.send(dict(self.issue, category="ENVIRONMENT"), dict(self.issue, id="scope", category="SPEC"),
                  externalBlockers=[blocker])
        result = self.control("resume-external", "--slice", "calculate", "--evidence", "device online")
        self.assertEqual(result["result"], "NEEDS_REPLAN")
        self.assertEqual({row["status"] for row in result["auditFindings"].values()}, {"OPEN"})

    def test_repeated_findings_reach_existing_budget(self):
        self.send(self.issue)
        self.validate()
        self.assertEqual(self.send(self.issue)["result"], "WORK_READY")
        self.validate()
        result = self.send(self.issue)
        self.assertEqual(result["result"], "NEEDS_REPLAN")
        self.assertEqual(result["auditFindings"]["binding"]["attempts"], 3)
        reports = result["auditFindings"]["binding"]["reports"]
        self.assertEqual(len(reports), 3)
        middle = self.root / "frozen" / (reports[1]["sha256"] + ".json")
        original = middle.read_bytes()
        middle.write_bytes(original + b" ")
        self.assertIn("invalid raw evidence", self.control("recover", code=2))
        middle.write_bytes(original)
        self.assertEqual(self.control("recover")["result"], "RECOVERED")
        self.assertEqual(self.control("resume")["result"], "NEEDS_REPLAN")
