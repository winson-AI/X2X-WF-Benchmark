"""复核冻结范围、分片交付证据及独立维度，入口可用于独立安装目录。"""
import json
from pathlib import Path
import sys
import unittest

import test_detached

SKILLS = Path(__file__).resolve().parents[1] / "x2x-migration"
sys.path.insert(0, str(SKILLS / "x2x-migration-orchestrator/scripts"))
import assessment
import joint_assessment as joint
import reviewed_knowledge


class Assessment(unittest.TestCase):
    def test_single_ui_action_requires_receiver_postcondition_and_step_layout(self):
        spec = dict(id="submit", ui=True, actions=["submit"],
                    channels=["screenshot", "after", "tree", "interaction"])
        for single in (True, False):
            path = spec if single else dict(spec, plannedCaseId="form", acceptanceId="entry")
            dims = joint.dimensions(path, "PASS", [], single=single)
            rows = joint.checkpoints(path, "PASS", dims, [], single=single)
            self.assertEqual(len(rows), 1)
            plan, = joint.checkpoint_plan([path], {}, single=single)["submit"]
            self.assertTrue({"DOM", "Path"} <= plan["missing"].keys())
            for dim in ("DOM", "Path"):
                self.assertEqual(joint.with_checkpoints(dims, rows)[dim]["status"], "UNTESTED")
        spec.update(actionChecks=[dict(id="send")], layoutChecks=dict(components=[dict(step="send")]))
        dims = joint.dimensions(spec, "PASS", [])
        step, = joint.checkpoints(spec, "PASS", dims, [])
        self.assertEqual(step["dimensions"], dict(UI="PASS", DOM="PASS", Path="PASS"))
        for case in (dict(spec, actions=[]), dict(actions=["calculate"], channels=["logic"])):
            self.assertFalse(joint.checkpoints(case, "PASS", joint.dimensions(case, "PASS", []), []))

    def test_checkpoint_plan_is_side_specific_and_matches_the_judgment(self):
        spec = dict(id="flow", actions=[dict(factRef="go", value="private"), "end"],
                    channels=["tree", "after"])
        endpoints = dict(source=dict(capabilities=["tree", "after", "video"]),
                         target=dict(capabilities=["after"]))
        plan = joint.checkpoint_plan([spec], endpoints, single=True)
        first, last = plan["flow"]
        self.assertEqual(first["factRef"], "go")
        self.assertNotIn("private", str(plan))
        self.assertEqual(first["endpoints"]["source"]["unsupported"], [])
        self.assertEqual(first["endpoints"]["target"]["unsupported"], ["tree", "video"])
        self.assertEqual(set(first["missing"]), {"UI", "DOM", "Path"})
        self.assertEqual(set(last["missing"]), {"DOM", "Path"})
        self.assertFalse(joint.checkpoint_plan([dict(spec, channels=["logic"])], {}, single=True))

    def test_earlier_frame_can_be_inserted_without_replacing_later_evidence(self):
        import iteration
        first, last = [dict(id=step, step=step, offsetMs=100) for step in ("open", "close")]
        def spec(*frames):
            return dict(visualChecks=dict(frames=list(frames), timeToleranceMs=10))
        self.assertTrue(iteration.retains(spec(last), spec(first, last)))
        self.assertFalse(iteration.retains(spec(last), spec(first, dict(last, offsetMs=200))))
        self.assertFalse(iteration.retains(spec(first, last), spec(last, first)))
        self.assertFalse(iteration.retains(spec(last), dict(visualChecks=dict(frames=[first, last],
                                                                            timeToleranceMs=20))))

    def test_final_timed_frame_needs_video_on_both_sides(self):
        spec = dict(id="toggle", channels=["tree", "after", "video"], actions=["open", "close"],
                    actionChecks=[dict(id="open"), dict(id="close")],
                    visualChecks=dict(frames=[dict(step="close")]))
        caps = joint.capture_capabilities(dict(target=dict(capabilities=["tree", "after", "screenshot"])))
        last = joint.checkpoint_plan([spec], caps, single=True)["toggle"][-1]
        self.assertEqual(last["endpoints"]["target"]["unsupported"], ["video"])
        self.assertIsNone(last["endpoints"]["source"]["unsupported"])

    def test_additive_steps_do_not_authorize_replacing_an_oracle_or_threshold(self):
        import iteration
        old = dict(input=dict(x=1), actions=["open", "close"], channels=["logic"],
                   expected=dict(logic={"value": 1}), visualChecks=dict(deltaThreshold=0))
        richer = dict(old, actionChecks=[dict(id=k, after=dict(field=1)) for k in old["actions"]],
                      channels=["logic", "video"], visualChecks=dict(deltaThreshold=0, frames=[dict(step="open")]))
        self.assertTrue(iteration.retains(old, richer))
        for change in (dict(expected=dict(logic={"value": 2})), dict(input={"x": 0}),
                       dict(visualChecks=dict(deltaThreshold=1)), dict(channels=["video"]),
                       dict(actions=["open"]), dict(actionChecks=[])):
            self.assertFalse(iteration.retains(richer, dict(richer, **change)))
        self.assertFalse(iteration.retains(richer, old))

    def test_reordering_sets_cannot_restart_an_iteration_but_action_order_matters(self):
        import iteration
        old = dict(facts={}, sourceEntries={}, targetEntries={},
                   regressions={"probe": dict(files=["a", "b"], capabilityIds=["x", "y"])})
        new = dict(old, regressions={"copy": dict(files=["b", "a"], capabilityIds=["y", "x"])})
        case = dict(channels=["tree", "logic"], factRefs=["submit", "open"],
                    input=[1, 2], actions=["open", "submit"])
        copy = dict(case, channels=["logic", "tree"], factRefs=["open", "submit"])
        self.assertFalse(iteration._has_additions({"a": case}, {"b": copy}, old, new))
        for key in ("input", "actions"):
            changed = dict(copy, **{key: list(reversed(copy[key]))})
            self.assertTrue(iteration._has_additions({"a": case}, {"b": changed}, old, new))

    def test_fact_aliases_and_weaker_copies_are_not_additional_obligations(self):
        import iteration
        old = dict(facts={"a": "same"}, sourceEntries={}, targetEntries={}, regressions={})
        new = dict(old, facts={"a": "same", "b": "same"})
        sample = dict(input=[1], channels=["logic", "api"], expected={"logic": 1, "api": 2},
                      factRefs=["a"], actions=[dict(type="click", target="pay", factRef="a")])
        alias = dict(sample, factRefs=["b"], actions=[dict(type="click", target="pay", factRef="b")])
        for copy in (alias, dict(sample, factRefs=[]), dict(sample, ui=False),
                     dict(sample, inputBinding={"purpose": "alternate"}), dict(sample, expected={"logic": 1}, channels=["logic"])):
            self.assertFalse(iteration._has_additions({"x": sample}, {"y": copy}, old, new))
        self.assertTrue(iteration._has_additions({"x": sample}, {"y": dict(sample, input=[2])}, old, new))

    def test_supplement_must_cover_the_missing_step_not_just_the_final_screen(self):
        import iteration
        spec = dict(ui=True, actions=["first", "second"], channels=["logic", "tree", "after"])
        path = dict(dimensions={"UI": dict(status="UNTESTED")}, checkpoints=[
            dict(index=0, dimensions={"UI": "UNTESTED"}), dict(index=1, dimensions={"UI": "PASS"})])
        self.assertFalse(iteration._fills_gap(path, dict(spec, expected={"logic": 1})))
        checks = [dict(id=action) for action in spec["actions"]]
        self.assertFalse(iteration._fills_gap(path, dict(spec, actionChecks=checks)))
        self.assertTrue(iteration._fills_gap(path, dict(spec, actionChecks=checks,
                                                       visualChecks=dict(frames=[dict(step="first")]))))

    def test_probe_file_padding_does_not_unlock_the_original_obligation(self):
        import iteration
        check = dict(files=["a"], command=["inspect"], input=1)
        link = dict(regressionFiles=["a"], regressionCapabilities=[])
        old = dict(regressions={"old": check})
        new = dict(regressions={"copy": dict(check, files=["b", "a"])})
        self.assertEqual(iteration._relevant_probes(link, old, new), [])
        new["regressions"]["new"] = dict(check, input=2)
        self.assertEqual(iteration._relevant_probes(link, old, new), ["new"])

    def test_shared_dependency_gaps_require_the_right_capability_without_blocking_other_files(self):
        import iteration
        old = dict(regressions={}, capabilities={"tax": dict(file="a", dependencies=["rules"])})
        link = dict(regressionFiles=["rules", "b"], regressionCapabilities=["tax"])
        checks = dict(shared=dict(files=["rules"]), unrelated=dict(files=["b"]),
                      correct=dict(files=["a", "rules"], capabilityIds=["tax"]))
        self.assertEqual(iteration._relevant_probes(link, old, dict(regressions=checks)),
                         ["correct", "unrelated"])

    def test_aliases_of_fact_channels_and_selectors_do_not_add_measurements(self):
        import iteration
        field = dict(source=dict(id="a"), target=dict(id="b"), expected=0)
        original = dict(input=1, actions=[], channels=["logic", "fact:x"], fieldChecks=dict(amount=field))
        renamed = dict(original, channels=["fact:y", "logic"],
                       fieldChecks=dict(other=dict(field, attribute="text", kind="value")))
        old = dict(facts={"x": "same"}, sourceEntries={}, targetEntries={}, regressions={})
        new = dict(old, facts={"x": "same", "y": "same"})
        self.assertFalse(iteration._has_additions({"a": original}, {"b": renamed}, old, new))

    def test_stalled_slice_routes_to_diagnosis_and_keeps_parent_proof(self):
        p = test_detached.Detached()
        self.addCleanup(p.doCleanups)
        p.setUp()
        p.init()
        p.finish("calculate")
        path = p.home / "report.json"
        test_detached.put(path, assessment.slices(p.profile))
        self.assertEqual(p.control("iterate", "--assessment", path)["result"], "WORK_READY")
        p.finish("calculate")
        report = assessment.slices(p.profile)
        self.assertTrue(report["iteration"]["requiresChange"])
        test_detached.put(path, report)
        self.assertEqual(p.control("iterate", "--assessment", path)["result"], "NEEDS_REPLAN")
        self.assertEqual(p.control("resume")["result"], "NEEDS_REPLAN")
        state = test_detached.get(p.root / "execution_state.json")
        (p.root / "frozen" / (state["iterationSha256"] + ".json")).write_text("{}")
        self.assertIn("assessment changed", p.control("resume", code=2))

    def test_completed_work_reopens_from_live_assessment_and_reaudits(self):
        p = test_detached.Detached()
        self.addCleanup(p.doCleanups)
        p.setUp()
        p.init()
        p.finish("calculate")
        before = test_detached.get(p.root / "execution_state.json")
        total = p.target / "total.js"
        total.write_text("drift")
        report = assessment.slices(p.profile)
        self.assertEqual(p.control("resume")["evidenceStatus"], "STALE")
        self.assertEqual(report["iteration"]["taskIds"], ["TASK-sum"])
        file = p.home / "assessment.json"
        test_detached.put(file, report)
        total.write_text("another change")
        self.assertIn("stale", p.control("iterate", "--assessment", file, code=2))
        test_detached.put(file, assessment.slices(p.profile))
        restarted = p.control("iterate", "--assessment", file)
        self.assertEqual(restarted["result"], "WORK_READY")
        self.assertEqual(restarted["invalidatedSliceIds"], ["calculate"])
        after = test_detached.get(p.root / "execution_state.json")
        self.assertEqual(after["records"][:-1], before["records"])
        self.assertEqual(after["records"][-1], test_detached.sha(file))
        for key in ("planSha256", "contractSha256", "maxAttemptsPerFailure", "usedObservations"):
            self.assertEqual(before[key], after[key])
        self.assertIn("finish", p.control("iterate", "--assessment", file, code=2))
        self.assertNotEqual(assessment.slices(p.profile)["evidenceStatus"], "CURRENT")
        p.finish("calculate")
        self.assertEqual("CURRENT", assessment.slices(p.profile)["evidenceStatus"])
        self.assertIn("stale", p.control("iterate", "--assessment", file, code=2))

    def test_each_step_uses_its_own_measured_verdict(self):
        spec = dict(actions=["open", "close"], channels=["screenshot", "tree", "logic"],
                    actionChecks=[dict(id="open"), dict(id="close")])
        issues = [dict(step="open", dimension="DOM", measurement="FAIL"),
                  dict(step="close", dimension="DOM", measurement="BLOCKED")]
        dims = joint.dimensions(spec, "BLOCKED", issues)
        first, last = joint.checkpoints(spec, "BLOCKED", dims, issues)
        self.assertEqual(first["dimensions"]["DOM"], "DIFFERENCE")
        self.assertEqual(last["dimensions"]["DOM"], "MISSING")

    def test_multistep_channels_alone_do_not_prove_intermediate_states(self):
        spec = dict(actions=["enter", "submit"], channels=["screenshot", "tree", "logic"])
        dims = joint.dimensions(spec, "PASS", [])
        steps = joint.checkpoints(spec, "PASS", dims, [])
        self.assertEqual(len(steps), 2)
        self.assertEqual(joint.with_checkpoints(dims, steps)["UI"]["status"], "UNTESTED")
        spec.update(acceptanceId="a", visualChecks={})
        self.assertEqual(joint.checkpoints(spec, "PASS", dims, [])[-1]["dimensions"]["UI"], "PASS")

    def test_recovered_endpoint_does_not_certify_transient_steps(self):
        spec = dict(ui=True, actions=[{}, {}], channels=["logic", "tree", "after"])
        dims = joint.dimensions(spec, "PASS", [])
        steps = joint.checkpoints(spec, "PASS", dims, [])
        self.assertEqual(steps[0]["dimensions"], dict.fromkeys(("UI", "DOM", "Path"), "UNTESTED"))
        self.assertTrue(all(item["status"] == "PASS" for item in dims.values()))
        self.assertTrue(all(item["status"] == "UNTESTED" for item in joint.with_checkpoints(dims, steps).values()))
        spec.update(actionChecks=[dict(id="first"), dict(id="second")],
                    visualChecks=dict(frames=[dict(step="first")]),
                    layoutChecks=dict(components=[dict(step="first"), dict(step="second")]))
        for status, expected in (("PASS", "PASS"), ("INVALIDATED", "MISSING")):
            steps = joint.checkpoints(spec, status, joint.dimensions(spec, status, []), [])
            self.assertTrue(all(v == expected for s in steps for v in s["dimensions"].values()))
        self.assertEqual(joint.checkpoints(dict(actions=[{}, {}]), "PASS", {}, []), [])

    def test_only_approved_exclusions_can_dispose_of_observed_controls(self):
        decisions = [dict(factRef="skip", status="excluded", evidence={"path": "approval"}),
                     dict(factRef="live", status="unreachable")]
        scope = dict(decisions=decisions, status="UNKNOWN")
        report = dict(nextActions=[], paths=[], blockers=[], auditFindings={}, evidenceStatus="PENDING",
                      scope=scope, engineering={})
        items = [dict(pathId="home", reason="review-decision", factRefs=[key])
                 for key in ("skip", "live", "unknown")]
        items.append(dict(pathId="home", reason="invalid-frame"))
        assessment._delivery(report, {}, items)
        self.assertEqual(scope["excludedControls"][0]["factRefs"], ["skip"])
        self.assertEqual(len(scope["reviewCandidates"]), 3)
        self.assertIn("runtime-coverage", report["projectDelivery"]["reasons"])

    def test_pending_complete_and_stale_from_installed_skills(self):
        p = test_detached.Detached()
        self.addCleanup(p.doCleanups)
        p.setUp()
        p.init()
        pending = assessment.slices(p.profile)
        self.assertEqual(pending["dimensions"]["Path"]["untested"], 1)
        self.assertEqual(pending["evidenceStatus"], "PENDING")
        p.finish("calculate")
        dest = p.home / "reports"
        before = sorted((path.name,test_detached.sha(path)) for path in (p.root / "events").iterdir())
        report = p.call("assess", "--profile", p.profile, "--out", dest)
        self.assertEqual(report["evidenceStatus"], "CURRENT")
        self.assertEqual(report["historicalStatus"], "complete")
        self.assertEqual(report["paths"][0]["sliceId"], "calculate")
        self.assertTrue(report["paths"][0]["references"])
        self.assertEqual(report["dimensions"]["Path"]["passed"], 1)
        self.assertEqual(report["dimensions"]["UI"]["notApplicable"], 1)
        self.assertTrue(report["paths"][0]["dimensions"]["DOM"]["reason"])
        self.assertEqual(test_detached.get(dest / "assessment.json"), report)
        self.assertEqual(before, sorted((path.name,test_detached.sha(path)) for path in (p.root / "events").iterdir()))
        (p.target / "total.js").write_text("drift")
        stale = assessment.slices(p.profile)
        self.assertEqual(stale["evidenceStatus"], "STALE")
        self.assertEqual(stale["dimensions"]["Path"]["missing"], 1)
        self.assertEqual(stale["frozenCases"]["passed"], 0)
        self.assertFalse(stale["knowledgeCandidates"])

    def test_independent_dimensions_and_roles(self):
        spec = dict(ui=True, channels=["tree", "screenshot", "logic"])
        issues = [joint.issue(name, "IMPLEMENTATION") for name in ("visualChecks","layoutChecks","behavior")]
        self.assertEqual([i["dimension"] for i in issues], ["UI","DOM","Path"])
        self.assertEqual([i["remediation"] for i in issues],
                         ["REPAIR_VISUAL","REPAIR_LAYOUT","REPAIR_BEHAVIOR"])
        for entry in issues:
            self.assertTrue((SKILLS / entry["role"] / "SKILL.md").exists())
            checks = joint.dimensions(spec, "FAIL", [entry])
            self.assertEqual(checks[entry["dimension"]]["status"], "DIFFERENCE")
            self.assertEqual(sum(c["status"] == "DIFFERENCE" for c in checks.values()), 1)
            self.assertFalse(any(c["status"] == "PASS" for c in checks.values()))
        for dim in ("UI", "DOM"):
            self.assertEqual(joint.dimensions(dict(ui=True),"PASS",[])[dim]["status"], "UNTESTED")
        blocked = joint.measured(dict(route="TEST", results={"targetFields":{"status":"BLOCKED"}}))
        self.assertEqual(blocked[0]["remediation"], "COLLECT_TARGET")
        details = joint.measured(dict(route="IMPLEMENTATION",results={"targetMedia":{
            "status":"FAIL", "issues":[dict(channel="after", payload="private")]}}))
        self.assertEqual(details[0]["dimension"], "UI")
        self.assertNotIn("private", json.dumps(details))

    def test_scope_gap_separate_from_successful_frozen_paths(self):
        project = dict(sourceScope=dict(unverified=["outside"]), issues=[])
        self.assertEqual(assessment._scope(project, dict(status="ACCOUNTED"))["status"], "UNKNOWN")
        project["sourceScope"]["unverified"] = []
        self.assertEqual(assessment._scope(project, dict(status="ACCOUNTED"))["status"],
                         "DECLARED_FACTS_ACCOUNTED")
        self.assertEqual(assessment._scope(project, dict(gaps=["gap"]))["status"], "GAPS")

    def test_no_candidate_on_changed_conditions_or_missing_final(self):
        failure = dict(status="FAIL", identity="one", source="s", code="old", files="same", build="before")
        fixed = dict(failure, status="PASS", code="new", build="after")
        def extract(second, final=True):
            rounds = [dict(final=False, outcomes={"a": failure}), dict(final=final, outcomes={"a":second})]
            return reviewed_knowledge.candidates(rounds, {}, "proof")
        self.assertTrue(extract(fixed))
        self.assertFalse(extract(fixed, False))
        for change in (dict(source=None), dict(source="other"), dict(code="old"),dict(identity="two"),
                       dict(status="BLOCKED"),dict(build="before"), dict(oracle="other")):
            self.assertFalse(extract(dict(fixed, **change)))

    def test_ui_only_claims_declared_dimensions(self):
        spec = dict(kind="ui-runtime", acceptanceId="picture", facets={"visual": {}},
                    channels=["tree", "logic"], testIds=[])
        row = joint.dimensions(spec, "PASS", [])
        self.assertEqual([row[k]["status"] for k in joint.DIMENSIONS], ["PASS", "UNTESTED", "UNTESTED"])
        self.assertEqual(joint.dimensions({"ui": True, "screenshot": "note"}, "PASS", [])["UI"]["status"],
                         "UNTESTED")
        self.assertEqual(joint.dimensions({"id":"lost"}, "INVALIDATED", [])["UI"]["status"], "MISSING")

    def test_snapshot_scopes_history_to_current_frozen_path(self):
        history = assessment.scenario_retrospect
        state = dict(profileSha256="profile", contractSha256="contract", workflowStatus="implementing")
        path = dict(id="X", acceptanceId="a")
        plan = dict(paths=[path], tasks=[dict(acceptanceId="a", sliceId="owner")])
        def event(final, route=None, spec=path):
            row = history._outcome(history._identity(spec, state), route)
            return dict(final=final, outcomes={"X": dict(row, refs={"file": "sha"})}), {}
        old = event(True, spec=dict(path, input=1))
        failed = event(True, "IMPLEMENTATION")
        _, rounds, latest, _ = history._timeline(state, plan, [old, failed, event(False)])
        self.assertEqual(rounds[0]["outcomes"], {})
        self.assertEqual(latest["X"][0]["status"], "FAIL")
        _, _, latest, _ = history._timeline(state, plan, [event(True), (dict(reopened={"owner"}), {})])
        self.assertEqual(latest, {})

    def test_one_history_for_rejection_and_plan_drift(self):
        import test_slice_evidence
        from unittest.mock import patch
        p = test_slice_evidence.SliceEvidence()
        self.addCleanup(p.doCleanups)
        p.setUp()
        p.freeze()
        p.reject_first()
        with patch.object(assessment.gov, "history", wraps=assessment.gov.history) as history:
            report = assessment.slices(p.env.profile)
            history.assert_called_once()
        failed, = [r for r in report["paths"] if r["status"] == "FAIL"]
        self.assertEqual(failed["id"], "A")
        self.assertEqual(failed["dimensions"]["DOM"]["status"], "DIFFERENCE")
        self.assertTrue(failed["references"])
        stamp = test_detached.get(p.state)["planSha256"]
        (p.root / "frozen" / (stamp + ".json")).write_text("{}")
        report = assessment.slices(p.env.profile)
        self.assertEqual(report["evidenceStatus"], "UNKNOWN")
        self.assertFalse(report["paths"])
        self.assertFalse(report["knowledgeCandidates"])

    def test_inferred_source_value_changes_the_repair_conditions(self):
        import test_planned_observations
        p = test_planned_observations.PlannedObservations()
        self.addCleanup(p.doCleanups)
        p.setUp()
        log = p.store("check", {"checked": True})
        check = dict(logPath=log["path"], logSha256=log["sha256"])
        def oracle():
            raw = p.store("observations", {"path": p.pair})
            p.store("check.receipt.json", dict(observations=raw))
            return assessment.scenario_retrospect._measure(p.root, check, p.spec, {})[2]
        before = oracle()
        p.pair["target"]["observations"]["balance"] = 1
        self.assertEqual(before, oracle())
        p.pair["source"]["observations"]["balance"] = 1
        self.assertNotEqual(before, oracle())

    def test_reviewed_profile_cannot_read_its_own_controller(self):
        p = test_detached.Detached()
        self.addCleanup(p.doCleanups)
        p.setUp()
        review = p.home / "review.json"
        test_detached.put(review, dict(approved=True, author="a", reviewer="r", candidateId="c",
            appliesTo="case", counterexamples=["different source"], resolution="fix", topic="test", reason="ok"))
        with self.assertRaisesRegex(ValueError, "prior project"):
            reviewed_knowledge.review(dict(profile=str(p.profile)), review, p.home, {}, ["test"], active=p.root)

    def test_raw_channel_payload_cannot_become_a_check_diagnostic(self):
        for value in (True, "private", [{"kind":"private"}]):
            issues = joint.differences(dict(channel="actions", expected=False, actual=value, route="IMPLEMENTATION"))
            self.assertEqual(len(issues), 1)
            self.assertNotIn("private", json.dumps(issues))
        self.assertEqual(joint.issue("targetFields", "IMPLEMENTATION")["dimension"], "DOM")


class EvidenceDimensions(unittest.TestCase):
    def test_data_channels_named_like_diagnostics_do_not_prove_structure(self):
        for spec in ({}, dict(acceptanceId="a", plannedCaseId="planned")):
            result = joint.dimensions(dict(spec, channels=["logic", "targetFields", "layoutChecks"]), "PASS", [])
            self.assertEqual([result[k]["status"] for k in joint.DIMENSIONS], ["N/A", "N/A", "PASS"])

    def test_successful_engineering_command_does_not_assert_behavior(self):
        for kind in ("build", "package", "install", "static-code", "runtime", "network-smoke", "other"):
            with self.subTest(kind=kind):
                spec = dict(id="compile", acceptanceId="a", kind=kind, channels=["logic"],
                            actions=[{"type": "click"}], expected={"logic": 42})
                result = joint.dimensions(spec, "PASS", [])
                self.assertEqual(result["Path"]["status"], "UNTESTED")
                self.assertFalse(any(v["status"] == "PASS" for v in result.values()))
        self.assertEqual(joint.dimensions({"id": "unknown"}, "PASS", [])["Path"]["status"], "UNTESTED")

    def test_structure_proof_does_not_assert_pixels_or_behavior(self):
        spec = dict(acceptanceId="one", kind="ui-structure")
        result = joint.dimensions(spec, "PASS", [])
        self.assertEqual([result[k]["status"] for k in joint.DIMENSIONS], ["UNTESTED", "PASS", "UNTESTED"])
        self.assertEqual(joint.dimensions(spec, "PROVISIONAL", [])["DOM"]["status"], "PROVISIONAL")
        self.assertEqual(joint.dimensions(spec, "INVALIDATED", [])["DOM"]["status"], "MISSING")
        self.assertEqual(joint.dimensions(dict(spec, behaviorEvidence={}), "PASS", [])["Path"]["status"], "PASS")

    def test_measured_failure_survives_other_missing_evidence(self):
        spec = dict(ui=True, channels=["screenshot", "tree", "logic"])
        issues = joint.measured(dict(route="TEST", results={
            "visualChecks": dict(status="FAIL", issues=[dict(frame="cart", data="secret")]),
            "targetFields": dict(status="BLOCKED")}))
        result = joint.dimensions(spec, "BLOCKED", issues)
        self.assertEqual(result["UI"]["status"], "DIFFERENCE")
        self.assertEqual(result["DOM"]["status"], "MISSING")
        self.assertFalse(any(v["status"] == "PASS" for v in result.values()))
        self.assertEqual([i["remediation"] for i in issues], ["REPAIR_VISUAL", "COLLECT_TARGET"])
        self.assertNotIn("secret", json.dumps(issues))
        self.assertEqual(joint.dimensions(spec, "INVALIDATED", issues)["UI"]["status"], "MISSING")

    def test_missing_and_difference_preserved_on_one_dimension(self):
        spec = dict(kind="ui-structure", acceptanceId="a")
        issues = joint.measured(dict(route="TEST", results={
            "targetChannels": dict(status="FAIL", issues=[{"channel": "tree"}]),
            "targetFields": dict(status="BLOCKED")}))
        result = joint.dimensions(spec, "BLOCKED", issues)
        self.assertEqual(result["DOM"]["status"], "DIFFERENCE")
        self.assertTrue(result["DOM"]["missingEvidence"])
        self.assertEqual([i["measurement"] for i in issues], ["FAIL", "BLOCKED"])
        self.assertEqual(joint.totals([dict(dimensions=result)])["DOM"]["differences"], 1)
        summary = dict(scenarios=[dict(id="cart", current="BLOCKED")], history=dict(complete=True))
        report = assessment._summarize("slices", dict(historicalStatus="running", evidenceStatus="PENDING",
            checklist=[]), {}, summary, {}, {}, [dict(spec, id="cart")], [], None, {}, {}, [], None,
            latest={"cart": dict(differences=issues)})
        self.assertEqual(report["dimensions"]["DOM"]["differences"], 1)
        self.assertEqual(report["frozenPaths"]["passed"], 0)
        self.assertTrue({"REPAIR_LAYOUT", "COLLECT_TARGET"} <= set(report["nextActions"]))
        report["engineering"]["buildRecords"] = []
        self.assertIn("DOM DIFFERENCE（另有缺证）", assessment.markdown(dict(report, evidenceRoot="archive")))

    def test_one_field_check_can_need_both_repair_and_collection(self):
        import test_field_checks as fields
        spec = fields.case(price=fields.rule("1"), total=fields.rule("2", target={"id": "total"}))
        check = fields.fields.verify(spec, "target", dict(id="number", text="wrong"))
        self.assertEqual(check["status"], "BLOCKED")
        for details in (check["issues"], check["issues"][::-1]):
            finding = dict(route="TEST", results={"targetFields": dict(check, issues=details)})
            issues = joint.measured(finding)
            self.assertEqual({i["kind"]: (i["measurement"], i["remediation"]) for i in issues}, {
                "field-mismatch": ("FAIL", "REPAIR_LAYOUT"), "missing-field": ("BLOCKED", "COLLECT_TARGET")})
            self.assertEqual(joint.dimensions(spec, "BLOCKED", issues)["DOM"],
                             dict(status="DIFFERENCE", missingEvidence=True))
            replay = dict(pathId="cart", route="TEST", lastFailure=2)
            joint.audit_findings.annotate(dict(pendingReplays=[replay], revision=2), {"cart": finding})
            self.assertEqual(replay["remediations"], ["COLLECT_TARGET", "REPAIR_LAYOUT"])

    def test_mixed_interaction_review_keeps_review_authority(self):
        result = dict(status="BLOCKED", issues=[dict(kind="capability-lost", status="FAIL"),
                                                 dict(kind="unmatched-target", status="BLOCKED")])
        issues = joint.measured(dict(route="REVIEW", results={"interactions": result}))
        self.assertEqual({item["remediation"] for item in issues}, {"REVIEW"})
        self.assertEqual(joint.dimensions(dict(interactionCoverage={}), "BLOCKED", issues)["DOM"],
                         dict(status="DIFFERENCE", missingEvidence=True))

    def test_installed_build_is_counted_separately_from_business_checks(self):
        p = test_detached.Detached()
        self.addCleanup(p.doCleanups)
        p.setUp()
        p.contract["acceptanceItems"][0]["validation"][0]["kind"] = "build"
        test_detached.put(p.root / "migration_contract.json", p.contract)
        call = p.call

        def build(*args, **kwargs):
            args = ["build" if a == "integration-test" else a for a in args]
            return call(*args, **kwargs)

        p.call = build
        p.init()
        p.finish("calculate")
        report = assessment.slices(p.profile)
        path, = report["paths"]
        self.assertEqual(report["historicalStatus"], "complete")
        self.assertEqual(report["evidenceStatus"], "CURRENT")
        self.assertEqual(report["frozenPaths"]["passed"], 1)
        self.assertEqual(report["dimensions"]["Path"]["passed"], 0)
        self.assertEqual(path["dimensions"]["Path"]["status"], "UNTESTED")
        self.assertIn("REVIEW_TEST", report["nextActions"])
        self.assertEqual(path["steps"], ["run check.js"])
        self.assertEqual(path["targetFiles"], ["total.js"])
        self.assertEqual(report["engineering"]["checks"], [
            dict(pathId=path["id"], kind="build", status="PASS")])
        self.assertIn("build", assessment.markdown(report))

    def test_pending_external_work_is_visible_while_another_slice_runs(self):
        import test_migration_loop
        flow = test_migration_loop.MigrationLoopTest()
        flow.setUp()
        self.addCleanup(flow.tearDown)
        flow.initialize()
        flow.set_ledger_status("acc.one", "blocked")
        flow.request_validation()
        blocker = dict(acceptanceId="acc.one", kind="missing_artifact", reason="missing archive",
                       evidence=["archive.log"], unblockCondition="publish archive", resumeCommands=["check"])
        path = flow.slice_result(verdict="BLOCKED", statuses={"acc.one": "BLOCKED"}, blockers=[blocker])
        flow.run_loop("verify-current", "--result", str(path))
        report = assessment.slices(flow.profile)
        item, = report["blockers"]
        self.assertEqual(item["sliceId"], "slice.one")
        self.assertIn("RESTORE_ENVIRONMENT", report["nextActions"])
        self.assertIn("missing archive", assessment.markdown(report))
        flow.approve_active()
        flow.run_loop("resume-external", "--slice", "slice.one", "--evidence", "archive available")
        self.assertFalse(assessment.slices(flow.profile)["blockers"])

    def test_final_external_blocker_keeps_ownership(self):
        state = dict(workflowStatus="waiting_external", sliceStates=[
            dict(sliceId="cart", status="implemented", externalBlockers=[])],
            reopenQueue=[dict(acceptanceId="buy", ownerSlice="cart", reason="missing service")])
        item, = assessment._external_blockers(state)
        self.assertEqual((item["acceptanceId"], item["sliceId"]), ("buy", "cart"))
        state["workflowStatus"] = "final_ready"
        self.assertFalse(list(assessment._external_blockers(state)))

    def test_generated_steps_keep_inputs_out_of_assessment(self):
        spec = dict(id="buy", acceptanceId="purchase", plannedCaseId="purchase",
                    actions=[{"type": "set", "value": "private"}], steps=['{"value":"private"}'])
        summary = dict(scenarios=[], history=dict(complete=False))
        report = assessment._summarize("slices", dict(historicalStatus="running", evidenceStatus="PENDING",
            checklist=[]), {}, summary, {}, {}, [spec], [], None, {}, {}, [], None)
        self.assertNotIn("private", json.dumps(report))

    def test_single_action_uses_the_same_ui_scope_in_plan_and_verdict(self):
        specs = [
            (True, dict(id="button", actions=["click"], channels=["interaction"])),
            (False, dict(id="screen", kind="integration-test", actions=["submit"], facets={"visual": {}},
                         interactionCoverage={}, testIds=["submit"])),
            (True, dict(id="layout", channels=["tree", "logic"], actions=["open"])),
        ]
        for single, spec in specs:
            with self.subTest(path=spec["id"]):
                dims = joint.dimensions(spec, "PASS", [], single=single)
                steps = joint.checkpoints(spec, "PASS", dims, [], single=single)
                planned, = joint.checkpoint_plan([spec], {}, single=single)[spec["id"]]
                self.assertEqual(set(planned["missing"]), {"UI", "DOM", "Path"})
                self.assertEqual(joint.with_checkpoints(dims, steps)["Path"]["status"], "UNTESTED")
        static = dict(id="preview", actions=[], channels=["tree", "screenshot"])
        self.assertEqual(joint.checkpoint_plan([static], {}, single=True), {})
