"""Exercise native and detached evidence against the same source-owned effect contract."""
import io
from pathlib import Path
import shutil
import unittest

import test_fidelity_run
import test_slice_planning
from test_detached import get, put, sha
import delivery_review
import evidence
import governance as gov
import live_capture
import state_effects
import workflow_evaluation as workflow
import x2x


def spec():
    rule = dict(kind="node", step="tap", source=dict(id="icon"), target=dict(id="star"),
                attribute="selected", expect="change", id="favorite")
    return dict(id="p", input=dict(id="a"), channels=["logic"], actionChecks=[dict(id="tap")], localEffects=[rule])


class Selectors(unittest.TestCase):
    def test_viewport_private_opaque_and_duplicate_objects(self):
        read = state_effects._node
        row = dict(id="icon", bounds=[12, 0, 14, 5])
        sel = dict(id="icon")
        tree = dict(id="window", children=[row])
        self.assertFalse(read(tree, sel, "$exists", [10, 10]))
        self.assertTrue(read(tree, sel, "$exists", [20, 10]))
        for child in [dict(role="canvas"), dict(id="icon", password=True), dict(id="icon", itemKey="other")]:
            with self.subTest(child=child), self.assertRaises(ValueError):
                read(dict(id="window", children=[child]), sel, "$exists")
        with self.assertRaises(ValueError):
            read(dict(id="window", children=[row, row]), sel, "$exists")

    def test_parent_disables_and_action_row_identity_must_agree(self):
        tree = dict(id="window", enabled=False, children=[dict(id="icon", enabled=True)])
        self.assertFalse(state_effects._node(tree, dict(id="icon"), "enabled"))
        case = spec()
        case["actionChecks"][0]["source"] = dict(id="icon", itemKey="A")
        with self.assertRaises(ValueError):
            state_effects.validate(case)

    def test_local_fields_disclosed_without_source_verdict(self):
        from action_evidence import request
        case = spec()
        case["actions"] = ["tap"]
        case["actionChecks"][0].update(source=dict(id="button"), target=dict(id="action"),
                                      after={"ok": dict(kind="exists", target=dict(id="result"),
                                                        source=dict(id="name"), expected=True)})
        read = request(case, "target")[0]["observeEffects"]
        self.assertEqual(read, [dict(selector=dict(id="star"), attribute="selected")])
        read[0]["selector"]["id"] = "other"
        self.assertEqual(case["localEffects"][0]["target"]["id"], "star")

    def test_selector_and_input_are_part_of_comparability(self):
        case = spec()
        initial = state_effects.obligations(case)
        self.assertNotEqual(initial, state_effects.obligations(dict(case, input={"id":"b"})))
        case["localEffects"][0]["attribute"] = "value"
        self.assertNotEqual(initial, state_effects.obligations(case))

    def test_effect_keys_cannot_shadow_native_observations(self):
        case = spec()
        case["channels"].append("local:favorite")
        with self.assertRaises(ValueError):
            state_effects.validate(case)

    def test_unobservable_loading_state_cannot_prove_readiness(self):
        rule = dict(ready="window", minFrames=2, quietMs=1, maxFrames=5, maxSkewMs=1, timeoutMs=10,
                    conditions=[dict(id="spinner", count=0)])
        for hidden in (dict(role="canvas"), dict(id="spinner", password=True)):
            window = live_capture.Window(rule, 0)
            for t in range(1, 4):
                self.assertFalse(window.add(t, t, dict(id="window", children=[hidden]), "same"))
            for t in (4,5):
                self.assertEqual(window.add(t, t, dict(id="window"), "same"), t == 5)

    def test_sparse_motion_does_not_blame_the_intervening_static_area(self):
        from PIL import Image
        rule = dict(ready="root", minFrames=2, quietMs=1, maxFrames=3, maxSkewMs=1, timeoutMs=10)
        window = live_capture.Window(rule, 0, [100, 120])
        for i in range(3):
            image = Image.new("RGBA", (100, 120))
            if i == 1:
                image.paste((255,0,0,0), (85, 1, 90, 4))
                image.paste((0,0,0,255), (4, 92, 5, 110))
            output = io.BytesIO()
            image.save(output, format="PNG")
            self.assertFalse(window.add_image(i+1, i+1, dict(id="root"), output.getvalue(), None))
        diag = live_capture.Unsettled("source", window).details
        self.assertEqual(diag["motionBounds"]["bounds"], [4, 1, 86, 109])
        self.assertEqual([r["bounds"] for r in diag["motionRegions"]], [[85,1,5,3], [4,92,1,18]])
        self.assertEqual([r["pixels"] for r in diag["motionRegions"]], [15,18])
        self.assertTrue(all(r["peakTransitions"] == 2 for r in diag["motionRegions"]))


    def test_unknown_effect_and_readiness_capabilities_block_before_execution(self):
        import action_evidence
        import field_checks
        case = spec()
        case["actions"] = ["tap"]
        case["actionChecks"][0].update(source=dict(id="button"), target=dict(id="action"),
                                      after={"ok": dict(kind="exists", target=dict(id="result"),
                                                        source=dict(id="name"), expected=True)})
        endpoints = {side: dict(fieldCapabilities=dict(attributes=["id", "clickable"], beforeTree=True,
                                                       nodeIds=["button", "action", "name", "result"]))
                     for side in ("source", "target")}
        report = action_evidence.preflight([case], endpoints)
        self.assertEqual({i["capability"] for i in report["issues"]}, {"nodeIds", "attributes"})
        case["liveExecution"] = dict(conditions={side:[dict(id="spinner", count=0)] for side in endpoints})
        issues = field_checks.preflight([case], endpoints)["issues"]
        self.assertEqual({i["side"] for i in issues if i["field"] == "readiness"}, set(endpoints))

    def test_frozen_retry_rules_are_not_mutable_by_adapter(self):
        checks = {k:[dict(id="load", count=0)] for k in ("source", "target")}
        case = dict(liveExecution=dict(conditions=checks, ready=dict(source="a", target="b"),
                                        maxFrames=4, retryFrames=2), visualChecks={})
        request = live_capture.request(case, "source")
        self.assertEqual((request["initialFrames"], request["maxFrames"]), (4, 6))
        request["conditions"][0]["count"] = 1
        self.assertEqual(checks["source"][0]["count"], 0)


class Decisions(unittest.TestCase):
    def setUp(self):
        self.plan = workflow.prepare({}, [spec()], Path.cwd())

    def frame(self, failed, index=1, count=1, code="old", start=False):
        a, b = gov.digest(start), gov.digest(not start)
        values = {"p": {"logic":True}}
        pair = {"source":dict(effects=dict(favorite=[a,b])),
                "target":dict(effects=dict(favorite=[a,a if failed else b]))}
        return workflow.compare(self.plan, values, values, [], 1, index, count, code, {}, {"p":pair})[0]

    def test_incomplete_series_never_erases_failed_code_or_build(self):
        failed = state_effects.decision([self.frame(True)], "p", build="app")
        partial = state_effects.decision([self.frame(False, count=2, code="other")], "p", failed, build="next")
        self.assertEqual(partial["decision"], "RECOLLECT")
        self.assertEqual(partial["restored"], [])
        self.assertEqual(partial["outstanding"], ["local:favorite"])
        for code, build in [("old","new"), ("new","app"), ("new",None)]:
            result = state_effects.decision([self.frame(False,code=code)], "p", partial, build=build)
            self.assertEqual(result["decision"], "RECHECK_EXECUTION")
            self.assertEqual(result["restored"], [])
        actual = state_effects.decision([self.frame(False,code="new")], "p", partial, build="new")
        self.assertEqual(actual["restored"], ["local:favorite"])

    def test_reappearing_previous_candidate_does_not_count_as_a_fix(self):
        first = state_effects.decision([self.frame(True)], "p", build="one")
        other = state_effects.decision([self.frame(True, code="v2")], "p", first, build="two")
        self.assertEqual(other["decision"], "SWITCH_STRATEGY")
        self.assertEqual(state_effects.decision([self.frame(False)], "p", other, build="three")["decision"],
                         "RECHECK_EXECUTION")
        self.assertEqual(state_effects.decision([self.frame(False, start=True)], "p", first)["decision"],
                         "RECHECK_SOURCE")

    def test_mixed_or_repeated_receipts_cannot_supply_a_series(self):
        first = self.frame(True, count=2)
        for second in [first, self.frame(False,2,2,"new"), self.frame(False,2,2,start=True)]:
            with self.assertRaises(ValueError):
                state_effects.decision([first,second],"p")
        result = state_effects.decision([first,self.frame(True,2,2)], "p")
        self.assertEqual([s["index"] for s in result["failed"]["local:favorite"]["samples"]], [1,2])

    def test_an_interruption_does_not_destroy_regression_protection(self):
        met = state_effects.decision([self.frame(False)], "p")
        partial = state_effects.decision([self.frame(False,1,3)], "p", met)
        lost = state_effects.decision([self.frame(True,code="new")], "p", partial)
        self.assertEqual(lost["regressed"], ["local:favorite"])
        self.assertEqual(lost["decision"], "REGRESSED")


class EndToEnd(unittest.TestCase):
    def test_early_effect_failure_binds_its_own_preview_and_final_replays_history(self):
        fixture = test_fidelity_run.FidelityRun()
        self.addCleanup(fixture.doCleanups)
        flow, cfg, case = fixture.prepare_single(["tree", "screenshot", "after"])
        cfg["policy"].update(finalSamples=2)
        case["channels"].append("interaction")
        for side in ("source","target"):
            cfg[side]["capabilities"].append("interaction")
        case.update(localEffects=[dict(id="delta", kind="value", channel="interaction", before=[0], after=[1],
                                       expect="change")],
                    dynamicContent=[dict(id="screen", kind="deterministic", channel="screenshot", reason="render")])
        put(flow.cases,[case])
        probe = flow.profile.parent/"probe.py"
        probe.write_text(probe.read_text().replace('    response["observations"].update(', '''
    original = original and "sample-02" not in str(Path.cwd())
    response["observations"]["interaction"] = [1,1 if original else 2]
    response["observations"].update('''))
        put(flow.profile,cfg)
        r=x2x.execute(flow.profile,flow.out)
        self.assertEqual(r["status"],"PASS",str(r)[:500])
        first=flow.out/"attempt-01"
        task=get(first/"repair-tasks.json")[case["id"]]
        repair, = task["effectRepairs"]
        self.assertEqual(repair["observations"],[task["targetSamples"][0]])
        self.assertEqual(task["targetSamples"][0]["sha256"],sha(first/"target/cases"/case["id"]/"response.json"))
        self.assertEqual(r["effectDecisions"][case["id"]]["restored"],["local:delta"])
        self.assertEqual(delivery_review.run_report(flow.out)["evidenceStatus"],"CURRENT")
        preview = first/"target/cases"/case["id"]/"response.json"
        raw = preview.read_bytes()
        put(preview, {})
        self.assertEqual(delivery_review.run_report(flow.out)["evidenceStatus"],"STALE")
        preview.write_bytes(raw)
        self.assertEqual(delivery_review.run_report(flow.out)["evidenceStatus"],"CURRENT")
        put(first/"effect-decisions.json",{})
        self.assertEqual(delivery_review.run_report(flow.out)["evidenceStatus"],"STALE")

    def test_unchanged_implementation_cannot_be_accepted_by_audit(self):
        import test_x2x
        f = test_x2x.Workflow()
        f.setUp()
        self.addCleanup(f.doCleanups)
        cases = get(f.example/"docs/cases.json")
        c = cases[0]
        c["dynamicContent"] = [dict(id="value", kind="deterministic", reason="fixed", channel="logic")]
        put(f.example/"docs/cases.json", [c])
        generator = f.example/"generate.py"
        generator.write_text(generator.read_text().replace("if not reuse:", "if False:"))
        observer = f.example/"target_hook.cjs"
        observer.write_text(observer.read_text().replace("logic:payable(...args)",
                            'logic:payable(...args)+(process.cwd().includes("attempt-01")?1:0)'))
        result = f.execute()
        self.assertEqual(result["status"], "NEEDS_REPLAN", str(result)[:300])
        self.assertEqual(result["effectDecisions"][c["id"]]["decision"], "RECHECK_EXECUTION")
        self.assertFalse((f.out/"attempt-02/audit").exists())
        self.assertFalse((f.out/"delivery.json").exists())

    def test_planned_slice_replays_frozen_dynamic_evidence_at_delivery(self):
        f=test_slice_planning.PlannedSlices()
        f.setUp()
        self.addCleanup(f.doCleanups)
        f.case["dynamicContent"]=[dict(kind="replayable", id="result", channel="logic", reason="same input",
                                       fixtureSha256=gov.digest(f.case["input"]))]
        f.generate()
        plan=f.draft()
        self.assertTrue(plan["paths"][0]["dynamicContent"])
        self.assertEqual(f.control("init")["result"],"WORK_READY")
        packet=get(f.p.root/"work_packet.json")
        shutil.copy2(f.p.root/"assets/check.js",f.p.target/"check.js")
        f.p.finish(packet["sliceId"])
        self.assertEqual(f.control("delivery-review")["evidenceStatus"],"CURRENT")
        state=get(f.p.root/"execution_state.json")
        self.assertTrue(state["effectHistory"])


class MixedEvidence(unittest.TestCase):
    def test_missing_effect_does_not_erase_independent_slice_failure(self):
        import test_planned_observations
        f = test_planned_observations.PlannedObservations()
        f.setUp()
        self.addCleanup(f.doCleanups)
        f.spec["localEffects"] = [dict(id="update", kind="value", channel="balance",
                                       before=[0], after=[1], expect="change")]
        f.pair["source"]["observations"]["balance"] = [1, 2]
        f.pair["target"]["observations"].update(logic="wrong", balance=[1])
        item = f.route("TEST")
        self.assertEqual(item["missingChannels"], ["localEffects"])
        self.assertEqual(item["results"]["targetChannels"]["status"], "FAIL")
        self.assertEqual(item["side"], "target")

    def test_missing_target_value_retains_measured_channels_in_single(self):
        import test_x2x
        f = test_x2x.Workflow()
        f.setUp()
        self.addCleanup(f.doCleanups)
        cases = get(f.example/"docs/cases.json")
        c = cases[1]
        c["localEffects"] = [dict(id="fields", kind="value", channel="api",
                                  before=[0], after=[2], expect="change")]
        put(f.example/"docs/cases.json", [c])
        hook = f.example/"target_hook.cjs"
        hook.write_text(hook.read_text().replace("...args),api}", "...args),api:api.slice(0,1)}"))
        r = f.execute()
        self.assertEqual((r["status"], r.get("route")), ("BLOCKED", "TEST"))
        self.assertEqual(r["results"]["targetEffects"]["status"], "BLOCKED")
        self.assertEqual(r["results"]["targetChannels"]["status"], "FAIL")

    def test_contradictory_readiness_guards_block_preflight(self):
        rule = dict(minFrames=2, quietMs=10, timeoutMs=120, maxSkewMs=1, maxFrames=5,
                    ready=dict(source="view", target="view"), dispatch=dict(source=[], target=[]))
        for checks in [[dict(id="view", count=0)],
                       [dict(id="x", count=1),dict(id="x",count=0)],
                       [dict(id="x", attribute="state", equals=0),dict(id="x",attribute="state",equals=False)]]:
            rule["conditions"] = dict(source=checks, target=checks)
            with self.assertRaises(ValueError):
                live_capture.validate(dict(liveExecution=rule, executionChecks={}))
