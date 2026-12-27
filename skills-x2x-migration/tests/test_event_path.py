"""Source recorder, event replay, cross-stack effect identity and edit verification."""
from copy import deepcopy
import json
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest

from test_action_evidence import scenario, states, receipt, SCRIPTS
import test_path_windows as windows
from test_path_windows import observed, path
import test_slice_evidence as sliced
import test_run_evidence as single
from test_path_windows_run import ADAPTER
from test_detached import get, put
import action_evidence
import event_path
import evidence
import governance as gov
import iteration
import repair_context


def recording():
    spec = scenario()
    ctx = evidence.context(spec, "source", "capture", "c"*64)
    record = receipt(ctx, "source-run", action_evidence.request(spec, "source"), states())
    for i, frame in enumerate(record["frames"]):
        frame["at"] = i*10
    events = record["events"] = record.pop("steps")
    for i, step in enumerate(events):
        command = step.pop("command")
        step.update(type="click", receiver=command["receiver"], at=i*10+1)
    field = dict(attribute="value", source=dict(id="state"), target=dict(id="state"))
    return dict(id=spec["id"], input={}, observation=dict(domEvents=record), toleranceMs=1,
                checkpoints={s["id"]: dict(after=dict(active=field)) for s in events})


class Events(unittest.TestCase):
    def test_cli_derives_order_values_and_relative_times(self):
        with tempfile.TemporaryDirectory() as tmp:
            file = Path(tmp) / "record.json"
            put(file, recording())
            draft = json.loads(subprocess.check_output([sys.executable, "-B", SCRIPTS / "x2x.py", "event-path", file]))
        self.assertEqual(draft["status"], "DRAFT")
        case = draft["case"]
        self.assertEqual(case["actions"], scenario()["actions"])
        self.assertEqual([s["after"]["active"]["expected"] for s in case["actionChecks"]], [True, False])
        req = action_evidence.request(case, "target")
        self.assertEqual(req[1]["event"], dict(intervalMs=10))
        self.assertNotIn("expected", json.dumps(req))
        ctx = evidence.context(case, "target", "replay", "d"*64)
        record = receipt(ctx, "target-run", req, states())
        for i, frame in enumerate(record["frames"]):
            frame["at"] = 100+i*10
        record["steps"][0]["triggerAt"] = 101
        for at, status in ((112, "PASS"), (113, "FAIL"), (True, "BLOCKED")):
            record["steps"][1]["triggerAt"] = at
            result = action_evidence.verify(case, "target", dict(actionEvidence=record), ctx, "target-run")
            self.assertEqual(result["status"], status, result)

    def test_pair_cannot_stack_tolerances_against_the_source(self):
        case = event_path.draft(recording())["case"]
        transitions = {}
        for side, at, expected in (("source", 10, "PASS"), ("target", 12, "FAIL")):
            ctx = evidence.context(case, side, "replay", "a"*64)
            record = receipt(ctx, side, action_evidence.request(case, side), states())
            for i, frame in enumerate(record["frames"]):
                frame["at"] = 10*i
            record["steps"][0]["triggerAt"] = 1
            record["steps"][1]["triggerAt"] = at
            result = action_evidence.verify(case, side, dict(actionEvidence=record), ctx, side, transitions=transitions)
            self.assertEqual(result["status"], expected, result)

    def test_extra_endpoint_tree_cannot_override_last_frame(self):
        data = recording()
        data["observation"]["afterTree"] = states()[1]
        with self.assertRaisesRegex(ValueError, "invalid source event evidence"):
            event_path.draft(data)

    def test_partial_or_unstable_recording_cannot_supply_a_draft(self):
        for flags in (dict(stable=False), dict(coverage="partial"), dict(status="partial"),
                      dict(complete=False), dict(limitations=["opaque"]), dict(unavailable=["events"])):
            for level in ("obs", "dom", "frame", "step"):
                data = recording()
                obs = data["observation"]
                dom = obs["domEvents"]
                dict(obs=obs, dom=dom, frame=dom["frames"][0], step=dom["events"][0])[level].update(flags)
                with self.subTest(flags=flags, level=level), self.assertRaises(ValueError):
                    event_path.draft(data)

    def test_extra_event_checks_can_be_added_but_never_replaced(self):
        base = path()
        expanded = deepcopy(base)
        first, last = expanded["actionChecks"]
        first.update(event={}, effectLinks=[dict(source="sku", target="key", effect=0, payload=["operation"])])
        last.update(event=dict(intervalMs=10, toleranceMs=1))
        evidence.validate(expanded)
        self.assertTrue(iteration.retains(base, expanded))
        self.assertFalse(iteration.retains(expanded, base))
        for edit in (lambda a, b: a["effectLinks"][0].update(source="another"),
                     lambda a, b: a.pop("effectLinks"), lambda a, b: b["event"].update(toleranceMs=2),
                     lambda a, b: b.update(event={}), lambda a, b: a["source"].update(id="other")):
            candidate = deepcopy(expanded)
            edit(*candidate["actionChecks"])
            self.assertFalse(iteration.retains(expanded, candidate))

    def test_recorder_cannot_relabel_target_or_invent_an_answer(self):
        for edit in (lambda r: r.update(side="target"), lambda r: r["events"].reverse(),
                     lambda r: r["events"][0].update(executed=False),
                     lambda r: r["events"][1].update(parameters=dict(target="wrong")),
                     lambda r: r["frames"][0].update(runId="old"),
                     lambda r: r["frames"][1]["tree"]["children"][1].update(password=True),
                     lambda r: r["events"][0].update(at=True), lambda r: r["frames"][1].pop("at")):
            data = recording()
            edit(data["observation"]["domEvents"])
            with self.assertRaises(ValueError):
                event_path.draft(data)
        data = recording()
        data["checkpoints"]["open"]["after"]["active"]["expected"] = True
        with self.assertRaises(ValueError):
            event_path.draft(data)

    def test_effect_must_belong_to_pressed_object_even_when_payload_matches(self):
        spec = path()
        rule = dict(source="operation", target="route", effect=0, payload=["operation"])
        spec["actionChecks"][0]["effectLinks"] = [rule]
        for side, value, status in (("source", "details", "PASS"), ("target", "details", "PASS"),
                                    ("target", "other", "FAIL"), ("source", "other", "FAIL")):
            req = action_evidence.request(spec, side)
            self.assertEqual(req[0]["receiverAttributes"], [rule[side]])
            self.assertNotIn("details", json.dumps(req))
            trees = states("-btn" if side == "target" else "")
            trees[0]["children"][0][rule[side]] = value
            ctx = evidence.context(spec, side, "replay", "a"*64)
            row = observed(ctx, "run", req, trees)
            result = dict(evidence.measurements(spec, side, row, ctx, "run", set(),
                                                before=None, tree=None, media=None))
            self.assertEqual(result["behavior"]["status"], "PASS")
            self.assertEqual(result["actions"]["status"], status)
            self.assertNotIn(value, json.dumps(result["actions"]))
        for bad in (dict(effect=False), dict(effect=1), dict(payload=[True]), dict(payload=["wrong"])):
            copy = deepcopy(spec)
            copy["actionChecks"][0]["effectLinks"][0].update(bad)
            with self.assertRaises(ValueError):
                evidence.validate(copy)

    def test_disjoint_event_or_missing_business_id_have_different_verdicts(self):
        spec = path()
        spec["actionChecks"][0]["effectLinks"] = [
            dict(source="sku", target="key", effect=0, payload=["operation"])]
        trees = states("-btn")
        trees[0]["children"][0]["key"] = "details"
        ctx = evidence.context(spec, "target", "test", "b"*64)
        row = observed(ctx, "run", action_evidence.request(spec, "target"), trees)
        event = row["behaviorEvidence"]["windows"][0]["events"][0]
        event["payload"] = {"different": "details"}
        def measure():
            return dict(evidence.measurements(spec, "target", row, ctx, "run", set(),
                                              before=None, tree=None, media=None))
        result = measure()
        self.assertEqual([r["status"] for r in result.values()], ["FAIL", "FAIL"])
        row["actionEvidence"]["steps"][1]["triggerAt"] = 900
        issues = measure()["actions"]["issues"]
        self.assertEqual([i["status"] for i in issues], ["FAIL", "BLOCKED"])
        event["runId"] = "wrong-run"
        self.assertTrue(all(r["status"] == "BLOCKED" for r in measure().values()))

    def test_file_edit_cannot_replace_a_required_implementation_span_change(self):
        failed = dict(files="same", implementation="original", code="same", build="old",
                      fileBasis=repair_context.file_basis({"app": "initial"}))
        passed = dict(failed, implementation="other", build="new",
                      fileBasis=repair_context.file_basis({"app": "edited"}))
        self.assertFalse(repair_context.verified(failed, passed))
        self.assertTrue(repair_context.verified(failed, dict(passed, code="changed")))

    def test_repair_batch_cannot_partially_close_or_rebase_on_source_drift(self):
        specs = [dict(id=cid, actionChecks=[dict(event={})]) for cid in ("a", "b")]
        failed = dict(status="FAIL", source="src", oracle="dom", code="a", files="files", build="old")
        passed = dict(failed, status="PASS", code="b", build="new")
        pending = dict.fromkeys(("a", "b"), failed)
        for candidate, accepted in ((dict(passed, build="old"), True), (dict(failed, oracle="other"), False)):
            with self.assertRaises(ValueError):
                repair_context.reconcile(specs, dict(outcomes=dict(a=passed, b=candidate)), pending, accepted=accepted)
            self.assertEqual(pending, dict.fromkeys(("a", "b"), failed))

    def test_changed_oracle_or_unmodified_code_or_build_cannot_close_repair(self):
        spec = dict(id="A", actionChecks=[dict(event={})])
        old = dict(status="FAIL", files="files", code="a", source="s", build="old")
        new = dict(old, status="PASS", code="b", build="new")
        for change in (dict(source="changed"), dict(code="a"), dict(build="old"), dict(files="other")):
            with self.assertRaises(ValueError):
                repair_context.reconcile([spec], dict(outcomes=dict(A=dict(new, **change))), {"A": old}, accepted=True)
        pending = {"A": old}
        repair_context.reconcile([spec], dict(outcomes=dict(A=new)), pending, accepted=True)
        self.assertFalse(pending)

    def single_flow(self):
        flow = single.RunEvidence()
        self.addCleanup(flow.doCleanups)
        flow.setUp()
        (flow.profile.parent / "probe.py").write_text(ADAPTER)
        cfg, case, spec = get(flow.profile), get(flow.cases)[0], path()
        for step in spec["actionChecks"]:
            step["event"] = {}
        case.update({k: spec[k] for k in ("actions", "actionChecks", "behaviorEvidence")})
        for side in ("source", "target"):
            for stage in ("build", "observe"):
                key = side + "." + stage
                cfg["plugins"][key] = ["{python}", "{base}/probe.py", "windows", *cfg["plugins"][key]]
        put(flow.profile, cfg)
        put(flow.cases, [case])
        return flow, case

    def test_incomplete_action_trace_cannot_erase_independent_target_failure(self):
        flow, case = self.single_flow()
        probe = flow.profile.parent / "probe.py"
        probe.write_text(ADAPTER.replace("    if original:", """    if original:
        response["actionEvidence"]["frames"][0]["stable"] = False"""))
        result = single.x2x.execute(flow.profile, flow.out)
        self.assertEqual(result["status"], "BLOCKED", result)
        previous = result["eventRepairs"][case["id"]]
        self.assertFalse(repair_context.verified(previous, dict(previous, build="other")))
        self.assertTrue(any(r["channel"] == "target" and r["route"] == "REPAIR_BEHAVIOR"
                            for r in get(flow.out / "recovery.json")["pending"]))

    def test_diagnosis_interruption_keeps_repair_evidence_for_recovery(self):
        import failure_recovery
        flow, case = self.single_flow()
        cfg = get(flow.profile)
        cfg["plugins"]["diagnose"] = ["{python}", "-c", "raise SystemExit(1)"]
        put(flow.profile, cfg)
        result = single.x2x.execute(flow.profile, flow.out)
        self.assertEqual(result["status"], "BLOCKED")
        self.assertIn("diagnose failed", result["reason"])
        record = failure_recovery.verify(flow.out, result)
        self.assertIn("attempt-01/repair-tasks.json", record["files"])
        self.assertEqual(result["eventRepairs"][case["id"]]["status"], "FAIL")

    def test_single_repair_receives_frozen_source_and_previous_preview(self):
        flow, case = self.single_flow()
        result = single.x2x.execute(flow.profile, flow.out)
        self.assertEqual(result["status"], "PASS", result)
        tasks = get(flow.out / "attempt-01/repair-tasks.json")
        self.assertEqual(tasks, get(flow.out / "attempt-02/generate/request.json")["repairTasks"])
        task = tasks[case["id"]]
        self.assertEqual(task["source"], case["anchor"])
        for ref in task["observations"].values():
            self.assertEqual(gov.sha(Path(ref["path"])), ref["sha256"])
        self.assertEqual(len(task["reference"]["steps"]), 3)
        self.assertEqual(result["scenarioRetrospect"]["history"]["effectiveRounds"], 1)

    def test_slice_cannot_discharge_event_defect_by_only_changing_probe_output(self):
        flow = sliced.SliceEvidence()
        self.addCleanup(flow.doCleanups)
        flow.setUp()
        def configure(plan, probe):
            windows.SliceWindows().configure(plan, probe)
            for check in plan["paths"][1]["actionChecks"]:
                check["event"] = {}
        flow.freeze(configure=configure)
        fault = flow.root / "wrong"
        fault.touch()
        ready = flow.request(repaired=True)
        flow.check(ready, 1)
        self.assertEqual(flow.verify(ready)["result"], "WORK_READY")
        fault.unlink()
        self.assertIn("edit event path", flow.env.control("request-validation", code=2))
        self.assertTrue(get(flow.state)["pendingReplays"][0]["eventRepair"]["refs"])
        app = flow.env.target / "total.js"
        app.write_text("console.log(10+5);\n")
        ledger = flow.root / "implementation_ledger.json"
        data = get(ledger)
        data["entries"][0]["targets"][0]["sha256"] = gov.sha(app)
        put(ledger, data)
        ready = flow.env.control("request-validation")
        flow.check(ready, 0)
        self.assertEqual(flow.verify(ready)["result"], "FINAL_READY")
        self.assertFalse(get(flow.state)["pendingReplays"])
