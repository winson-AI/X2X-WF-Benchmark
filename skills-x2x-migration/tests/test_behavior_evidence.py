"""业务事件、导航及同次采集回执。"""
from copy import deepcopy
import json
from pathlib import Path
import re
import sys
import unittest


SKILLS = Path(__file__).resolve().parents[1] / "x2x-migration"
sys.path.insert(0, str(SKILLS / "x2x-migration-orchestrator/scripts"))
import behavior_evidence as evidence


class BehaviorEvidence(unittest.TestCase):
    def setUp(self):
        self.ctx = dict(verificationId="current", side="target", caseId="submit",
                        inputSha256="a" * 64, buildSha256="b" * 64)
        self.rule = dict(channels={"request": 1, "log": 1}, effects=[
            dict(channel="request", payload={"quantity": 1, "items": [None, True]}),
            dict(channel="log", payload={"name": "submit"}),
        ])
        self.action = dict(triggerId="tap", runId="host-run")
        self.actual = dict(self.ctx, **self.action, triggerAt=1,
                           channels={name: dict(source="probe", enabled=True, start=0, end=5)
                                     for name in self.rule["channels"]},
                           events=[dict(at=2, channel="request", payload={"items": [None, True],
                                                                       "quantity": 1}, **self.action),
                                   dict(at=3, channel="log", payload={"name": "submit"}, **self.action)])

    def check(self, status, *, rule=None, actual=None, context=None):
        report = evidence.verify(self.rule if rule is None else rule,
                                 self.actual if actual is None else actual,
                                 self.ctx if context is None else context)
        self.assertEqual(report["status"], status, report)
        self.assertEqual(bool(report["issues"]), status != "PASS")
        return [issue["field"] for issue in report["issues"]]

    def test_documented_records(self):
        path = SKILLS / "x2x-test-validator/references/behavior-evidence.md"
        samples = re.findall(r"```json\n(.*?)\n```", path.read_text(), re.S)
        self.assertEqual(len(samples), 2)
        for sample in samples:
            data = json.loads(sample)
            self.assertEqual(evidence.verify(**data)["status"], "PASS")

    def test_freeze_rejects_unsatisfiable_or_empty_assertions(self):
        evidence.validate(self.rule)
        for rule in ({}, dict(channels={}, effects=[]), dict(self.rule, effects=[]),
                     dict(channels={"request": True}, effects=self.rule["effects"][:1]),
                     dict(channels={"request": 1}, effects=[dict(channel="request", payload={})]),
                     dict(self.rule, navigation=[dict(target="item", params={}, anchors=[])]),
                     dict(self.rule, capture=1), dict(self.rule, captuer=True)):
            with self.subTest(rule=rule), self.assertRaises(ValueError):
                evidence.validate(rule)

    def test_binding_fields_are_required_and_compared(self):
        self.check("PASS")
        for name, wrong in dict(caseId="other", verificationId="yesterday", side="source",
                                inputSha256="c"*64, buildSha256="d"*64).items():
            self.check("BLOCKED", actual=dict(self.actual, **{name: wrong}))
            self.check("BLOCKED", context={k: v for k, v in self.ctx.items() if k != name})
        for name, invalid in dict(inputSha256="BAD", side="local", caseId=" ", verificationId=1).items():
            self.check("BLOCKED", actual=dict(self.actual, **{name: invalid}),
                       context=dict(self.ctx, **{name: invalid}))
        for name in ("triggerId", "runId", "triggerAt", "events"):
            self.check("BLOCKED", actual={k: v for k, v in self.actual.items() if k != name})

    def test_zero_is_measured_only_with_an_active_recorder_covering_the_action(self):
        self.rule = dict(channels={"log": 0}, effects=[])
        window = self.actual["channels"]["log"]
        self.actual.update(channels={"log": window}, events=[])
        self.check("PASS")
        self.check("BLOCKED", actual=dict(self.actual, channels={}))
        for changes in (dict(enabled=1), dict(enabled=False), dict(source=""), dict(end=1),
                        dict(start=2), dict(start=True), dict(end=float("inf"))):
            self.check("BLOCKED", actual=dict(self.actual, channels={"log": dict(window, **changes)}))
        self.actual["events"].append(dict(self.action, channel="log", at=2, payload={"name": "bad"}))
        self.assertIn("channels.log", self.check("FAIL"))

    def test_event_source_time_and_subject(self):
        for change in (dict(at=0), dict(at=True), dict(at=6), dict(at=float("nan")),
                       dict(at=4), dict(triggerId="other"), dict(runId="old"),
                       dict(channel="unobserved"), dict(payload={}), dict(payload={"x": float("inf")})):
            actual = deepcopy(self.actual)
            actual["events"][0].update(change)
            self.check("BLOCKED", actual=actual)

    def test_counts_cross_channel_order_and_strict_json_values(self):
        self.check("PASS")
        self.check("FAIL", actual=dict(self.actual, events=self.actual["events"][:1]))
        for wrong in (True, "1", 1.0):
            actual = deepcopy(self.actual)
            actual["events"][0]["payload"]["quantity"] = wrong
            self.assertIn("events[0].payload", self.check("FAIL", actual=actual))
        self.rule["effects"].reverse()
        self.assertIn("events[0].channel", self.check("FAIL"))
        self.actual["events"][1]["runId"] = "unrelated"
        self.check("BLOCKED")

    def test_router_calls_do_not_prove_actual_destination(self):
        self.rule["navigation"] = [dict(target="login", params={}, anchors=["form"]),
                                   dict(target="detail", params={"sku": 1}, anchors=["item"])]
        self.check("BLOCKED")
        arrivals = [dict(row, seq=i, **self.action) for i, row in enumerate(self.rule["navigation"], 1)]
        self.actual["navigation"] = arrivals
        self.check("PASS")
        self.check("FAIL", actual=dict(self.actual, navigation=[]))
        for key, wrong in dict(target="other", params={"sku": True}, anchors=["other"]).items():
            actual = deepcopy(self.actual)
            actual["navigation"][1][key] = wrong
            self.assertIn("navigation[1]." + key, self.check("FAIL", actual=actual))
        for change in (dict(seq=True), dict(seq=2), dict(runId="other"),
                       dict(triggerId="other"), dict(anchors=[])):
            self.check("BLOCKED", actual=dict(self.actual, navigation=[dict(arrivals[0], **change),
                                                                      arrivals[1]]))

    def test_capture_requires_current_identity_for_every_stage_and_actual_media(self):
        self.rule["capture"] = True
        self.check("BLOCKED")
        self.ctx["media"] = dict(screenshot="c"*64, tree="d"*64)
        fields = dict(verificationId="current", runId="host-run", captureId="frame",
                      inputSha256="a"*64, buildSha256="b"*64)
        stages = [dict(fields, event=e) for e in ("loaded", "consumed", "ready", "snapshot")]
        self.actual["capture"] = dict(captureId="frame", events=stages, media=self.ctx["media"])
        self.check("PASS")
        for i in range(4):
            for key in fields:
                actual = deepcopy(self.actual)
                actual["capture"]["events"][i][key] = "old"
                self.check("BLOCKED", actual=actual)
        for events in (stages[:-1], stages + stages[-1:], stages[::-1]):
            self.check("BLOCKED", actual=dict(self.actual, capture=dict(self.actual["capture"], events=events)))
        for media in ({}, {"screenshot": "c"*64}, dict(self.ctx["media"], tree="e"*64)):
            self.check("BLOCKED", context=dict(self.ctx, media=media))


if __name__ == "__main__":
    unittest.main()
