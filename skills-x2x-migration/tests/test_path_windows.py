"""Bind a continuous path to independent, timed business observations."""
from copy import deepcopy
import inspect
import json
from pathlib import Path
import unittest

from test_action_evidence import receipt, scenario, states
import test_slice_evidence as sliced
from test_detached import get, sha
import action_evidence
import behavior_evidence
import case_quality
import evidence
import governance as gov
import observation_sources
from runtime_coverage import Coverage, SIDES


def path():
    spec = scenario()
    windows = []
    for check, name, channel in zip(spec["actionChecks"], ("details", "summary"), ("load", "save")):
        check["trigger"] = True
        windows.append(dict(stepId=check["id"], channels={channel: 1, "error": 0},
                            effects=[dict(channel=channel, payload={"operation": name})],
                            navigation=[dict(target=name, params={"token": "private"}, anchors=["title"])]))
    return dict(spec, behaviorEvidence=dict(windows=windows))


def observed(ctx, run, checks, trees):
    """Shared test adapter with its own observations, independent of frozen expectations."""
    actions = receipt(ctx, run, checks, trees)
    for i, frame in enumerate(actions["frames"]):
        frame["at"] = i * 10
    windows = []
    for i, (step, channel, name) in enumerate(zip(actions["steps"], ("load", "save"), ("details", "summary"))):
        start = 10 * i
        step["triggerAt"] = start + 1
        binding = dict(runId=run, triggerId=step["triggerId"])
        event = dict(binding, at=start + 2, channel=channel, payload={"operation": name},
                     eventId=run + "-" + channel)
        route = dict(binding, at=start + 3, seq=1, target=name, params={"token": "private"},
                     anchors=["title"], eventId=run + "-" + name)
        channels = {k: dict(start=start, end=start + 5, source="host", enabled=True)
                    for k in (channel, "error")}
        windows.append(dict(stepId=step["id"], triggerId=step["triggerId"], triggerAt=step["triggerAt"],
                            channels=channels, events=[event], navigation=[route]))
    return dict(actionEvidence=actions, behaviorEvidence=dict(ctx, runId=run, windows=windows))


PROBE = "".join(map(inspect.getsource, (receipt, states, observed)))


class Windows(unittest.TestCase):
    def setUp(self):
        self.spec = path()
        self.rule = self.spec["behaviorEvidence"]
        self.ctx = evidence.context(self.spec, "source", "check", "b" * 64)
        self.row = observed(self.ctx, "current", action_evidence.request(self.spec, "source"), states())
        self.actual = self.row["behaviorEvidence"]
        self.actions = self.row["actionEvidence"]

    def measure(self, used=None):
        return dict(evidence.measurements(self.spec, "source", self.row, self.ctx, "current",
                    used if used is not None else set(), before=None, tree=None, media=None))

    def test_requests_hide_counts_payloads_and_destinations(self):
        for side in (*SIDES, None):
            req = evidence.request(self.spec, side)
            self.assertEqual(req["channels"], ["error", "load", "save"])
            self.assertEqual(req["windows"], [dict(stepId="open", channels=["error", "load"], navigation=True),
                                               dict(stepId="close", channels=["error", "save"], navigation=True)])
            for hidden in ("details", "summary", "expected", "effects", "private"):
                self.assertNotIn(hidden, json.dumps(req))
        self.assertEqual(case_quality.output_refs(self.spec, False), {"effect:error", "effect:load", "effect:save"})
        cfg = dict(target=dict(fieldCapabilities=dict(probes=["load", "error"], navigation=False)))
        gaps = evidence.preflight([self.spec], cfg, Path("."))["issues"]
        self.assertEqual({i["field"] for i in gaps}, {"save", "navigation"})

    def test_freeze_rejects_extra_missing_mixed_and_disordered_windows(self):
        evidence.validate(self.spec)
        a, b = self.rule["windows"]
        for rule in (dict(windows=[]), dict(windows=[a, a]), dict(windows=[a]), dict(windows=[b, a]),
                     dict(windows=[a, {}]), dict(windows=[a, dict(b, effects=[])]),
                     dict(self.rule, channels={"load": 0}), dict(windows=[a, dict(b, capture=True)])):
            with self.subTest(rule=rule), self.assertRaises(ValueError):
                evidence.validate(dict(self.spec, behaviorEvidence=rule))
        del self.spec["actionChecks"]
        with self.assertRaises(ValueError):
            evidence.validate(self.spec)

    def test_unmonitored_steps_still_need_adjacent_frames(self):
        self.spec["actionChecks"][0].pop("trigger")
        self.rule["windows"].pop(0)
        self.actual["windows"].pop(0)
        self.assertEqual([r["status"] for r in self.measure().values()], ["PASS", "PASS"])
        self.actions["steps"][0]["triggerAt"] = 10
        result = self.measure()["actions"]
        self.assertEqual((result["status"], result["issues"][0]["step"]), ("BLOCKED", "open"))

    def test_time_and_identity_cannot_move_between_steps(self):
        for edit in (lambda w: w.reverse(), lambda w: w.pop(),
                     lambda w: w[1].update(triggerId=w[0]["triggerId"]),
                     lambda w: w[1]["channels"]["error"].update(start=4),
                     lambda w: w[1]["channels"]["error"].update(enabled=False),
                     lambda w: w[1]["events"][0].update(runId="stale"),
                     lambda w: w[1]["events"][0].update(triggerId="event-0"),
                     lambda w: w[1]["events"][0].pop("eventId"),
                     lambda w: w[1]["events"][0].update(eventId=w[0]["events"][0]["eventId"]),
                     lambda w: w[1]["navigation"][0].update(eventId=w[0]["events"][0]["eventId"]),
                     lambda w: w[1]["navigation"][0].update(at=16),
                     lambda w: w[1]["navigation"][0].update(at=True),
                     lambda w: w[1]["navigation"][0].update(seq=2)):
            actual = deepcopy(self.actual)
            edit(actual["windows"])
            result = behavior_evidence.verify(self.rule, actual, self.ctx)
            self.assertEqual(result["status"], "BLOCKED", result)
        for edit in (lambda a, w: a["steps"][0].update(triggerAt=True),
                     lambda a, w: a["steps"][0].update(triggerAt=2),
                     lambda a, w: a["frames"][1].update(at=4),
                     lambda a, w: a["frames"][1].update(at=float("inf")),
                     lambda a, w: w[0].update(triggerId="unrelated"),
                     lambda a, w: w[1]["channels"]["save"].update(start=8)):
            row = deepcopy(self.row)
            edit(row["actionEvidence"], row["behaviorEvidence"]["windows"])
            result = action_evidence.verify(self.spec, "source", row, self.ctx, "current")
            self.assertEqual(result["status"], "BLOCKED", result)

    def test_cross_run_replay_rejected_even_with_fresh_run_and_trigger_ids(self):
        used = set()
        self.assertEqual(self.measure(used)["behavior"]["status"], "PASS")
        other = observed(self.ctx, "new", action_evidence.request(self.spec, "source"), states())
        win = other["behaviorEvidence"]["windows"][1]
        win["events"][0].update(eventId="current-load", triggerId="another")
        win["triggerId"] = win["navigation"][0]["triggerId"] = "another"
        result = evidence.behavior(self.spec, other["behaviorEvidence"], self.ctx, used)
        self.assertEqual((result["status"], result["issues"][0]["step"]), ("BLOCKED", "close"))

    def test_independent_failures_localized_and_missing_evidence_takes_precedence(self):
        first, last = self.actual["windows"]
        first["events"][0]["payload"]["operation"] = "other"
        last["navigation"][0]["target"] = "details"
        result = self.measure()["behavior"]
        self.assertEqual(result["status"], "FAIL")
        self.assertEqual([r["step"] for r in result["issues"]], ["open", "close"])
        self.assertNotIn("private", json.dumps(result))
        del last["channels"]["error"]
        self.assertEqual(self.measure()["behavior"]["status"], "BLOCKED")

    def test_agreement_preserves_window_boundaries_and_ignores_execution_metadata(self):
        self.spec.update(observationAgreement=dict(group="same", slots=["behaviorEvidence"]),
                         observationSources=dict(source={}))
        def mark(row):
            return observation_sources.fingerprint(self.spec, "source", row, "b" * 64)
        copy = observed(self.ctx, "new", action_evidence.request(self.spec, "source"), states())
        self.assertEqual(mark(self.row), mark(copy))
        first, last = copy["behaviorEvidence"]["windows"]
        arrival = first["navigation"][0]
        arrival.update(at=4, eventId="another-arrival")
        self.assertEqual(mark(self.row), mark(copy))
        for key, changed in (("target", "elsewhere"), ("params", {"token": True}), ("anchors", ["other"])):
            with self.subTest(key=key):
                original = arrival[key]
                arrival[key] = changed
                self.assertNotEqual(mark(self.row), mark(copy))
                arrival[key] = original
        second = last["navigation"][0]
        first["navigation"], last["navigation"] = [arrival, second], []
        self.assertNotEqual(mark(self.row), mark(copy))
        first["navigation"], last["navigation"] = [arrival], [second]
        first["events"].extend(last["events"])
        last["events"] = []
        self.assertNotEqual(mark(self.row), mark(copy))

    def test_only_requested_recorders_can_establish_arrival_interval(self):
        window = self.actual["windows"][0]
        window["channels"]["unrelated"] = dict(enabled=True, source="extra", start=0, end=9)
        window["navigation"][0]["at"] = 9
        result = self.measure()["behavior"]
        self.assertEqual((result["status"], result["issues"][0]["step"]), ("BLOCKED", "open"))

    def single_trigger(self):
        self.spec["actionChecks"][1].pop("trigger")
        first = self.rule["windows"][0]
        self.spec["behaviorEvidence"] = {k: first[k] for k in ("channels", "effects", "navigation")}
        self.actual.update(self.actual.pop("windows")[0])
        del self.actual["stepId"]
        self.actual["events"][0].pop("eventId")
        self.actual["navigation"][0].pop("eventId")
        self.actual["navigation"][0].pop("at")

    def test_timed_single_trigger_cannot_disagree_with_action_or_adjacent_frames(self):
        self.single_trigger()
        self.assertEqual([r["status"] for r in self.measure().values()], ["PASS", "PASS"])
        self.actions["steps"][0]["triggerAt"] = 2
        self.assertEqual(self.measure()["actions"]["status"], "BLOCKED")
        self.actions["steps"][0]["triggerAt"] = 1
        self.actions["steps"][1]["triggerAt"] = 8
        self.assertEqual(self.measure()["actions"]["status"], "BLOCKED")
        for step in self.actions["steps"]:
            step.pop("triggerAt")
        self.actions["frames"][1]["at"] = 1
        self.assertEqual(self.measure()["actions"]["status"], "BLOCKED")
        for frame in self.actions["frames"]:
            frame.pop("at")
        self.assertEqual(self.measure()["actions"]["status"], "PASS")

    def test_single_window_cannot_credit_an_event_from_the_next_step(self):
        self.single_trigger()
        self.actual["channels"]["load"]["end"] = 20
        self.actual["events"][0]["at"] = 19
        self.assertEqual(self.measure()["actions"]["issues"][0]["kind"], "invalid-action-window")
        full = deepcopy(self.actions)
        del self.actions["steps"][0]["triggerAt"]
        for f in self.actions["frames"][:2]:
            del f["at"]
        self.assertEqual(self.measure()["actions"]["status"], "BLOCKED")
        self.actions.update(full)
        self.actual["events"][0]["at"] = 2
        self.assertEqual(self.measure()["actions"]["status"], "BLOCKED")
        self.actual["channels"]["load"]["end"] = 10
        self.assertEqual(self.measure()["actions"]["status"], "PASS")
        del self.actions["frames"][1]["at"]
        self.assertEqual(self.measure()["actions"]["status"], "BLOCKED")

    def test_action_credit_only_on_its_own_frame_and_arrivals_do_not_shift(self):
        self.spec["interactionCoverage"] = dict(idMap={"open": "open-btn", "close": "close-btn"})
        static = dict(facts=[], mappings={})
        for a in self.spec["actions"]:
            name = a["factRef"] = a["target"]
            static["facts"].append(dict(kind="interaction", receiver=name, id=name, action="click"))
            static["mappings"][name] = [self.spec["id"]]
        tracker = Coverage([self.spec], static)
        for side, suffix in zip(SIDES, ("", "-btn")):
            ctx = dict(self.ctx, side=side)
            trees = states(suffix)
            trees[0]["children"].append(dict(id="close" + suffix, clickable=True))
            row = observed(ctx, side, action_evidence.request(self.spec, side), trees)
            row["actionTrace"] = [dict(factRef=step["id"], type="click", target=step["id"] + suffix,
                                      stepId=step["id"], runId=side, triggerId=step["triggerId"],
                                      verificationId="check", treeSha256=gov.digest(trees[i]))
                                  for i, step in enumerate(row["actionEvidence"]["steps"])]
            def observe():
                results = dict(evidence.measurements(self.spec, side, row, ctx, side, set(),
                                                     before=None, tree=None, media=None))
                tracker.observe(self.spec, side, row, None, results["behavior"], actions=results["actions"])
                return tracker.report({self.spec["id"]})
            report = observe()
        self.assertEqual(report["summary"]["verifiedActions"], 2)
        self.assertEqual(report["summary"]["verifiedEdges"], 2)
        self.assertEqual(report["inventory"]["counts"]["verified"], 4)
        self.assertNotIn("private", json.dumps(report))
        for field, invalid in (("executed", False), ("triggered", False), ("status", "SKIPPED"),
                               ("triggerAt", True), ("runId", "other")):
            with self.subTest(field=field):
                trace = row["actionTrace"][0]
                row["actionTrace"][0] = dict(trace, **{field: invalid})
                summary = observe()["summary"]
                row["actionTrace"][0] = trace
                self.assertEqual((summary["verifiedActions"], summary["verifiedEdges"]), (1, 2))
        row["actionTrace"][0].update(stepId="close")
        self.assertEqual(observe()["summary"]["verifiedActions"], 0)
        row["behaviorEvidence"]["windows"][0]["navigation"] = []
        report = observe()
        self.assertEqual([e["targetObservation"] for e in report["navigation"]], ["missing", "matched"])
        self.assertEqual([e["target"]["status"] for e in report["pathWindows"]], ["FAIL", "PASS"])
        self.assertEqual(report["summary"]["verifiedEdges"], 0)


SLICE = '''
        if pid == "B":
            ctx = {k: row["behaviorEvidence"][k] for k in ("side", "caseId", "verificationId",
                                                           "buildSha256", "inputSha256")}
            assert "private" not in json.dumps(case)
            row.update(observed(ctx, run, case["actionChecks"][side], states("" if side == "source" else "-btn")))
            if side == "target" and (root / "wrong").exists():
                row["behaviorEvidence"]["windows"][1]["events"][0]["payload"]["operation"] = "wrong"
'''


class SliceWindows(unittest.TestCase):
    def configure(self, plan, probe):
        case = plan["paths"][1]
        spec = path()
        case.update({k: spec[k] for k in ("actions", "actionChecks", "behaviorEvidence")})
        marker = "        rows[pid][side] = row"
        probe.write_text(PROBE + probe.read_text().replace(marker, SLICE + marker))
        case["assets"][0]["sha256"] = sha(probe)

    def test_failed_second_window_replays_original_sample(self):
        flow = sliced.SliceEvidence()
        self.addCleanup(flow.doCleanups)
        flow.setUp()
        flow.freeze(configure=self.configure)
        fault = flow.root / "wrong"
        fault.touch()
        ready = flow.request(repaired=True)
        flow.check(ready, 1)
        self.assertEqual(flow.verify(ready)["result"], "WORK_READY")
        pending, = get(flow.state)["pendingReplays"]
        self.assertEqual((pending["pathId"], pending["route"]), ("B", "IMPLEMENTATION"))
        fault.unlink()
        ready = flow.request(repaired=True)
        flow.check(ready, 0)
        self.assertEqual(flow.verify(ready)["result"], "FINAL_READY")
