"""验证会话先后顺序、双端测量绑定和非界面路径。"""
from copy import deepcopy
import unittest

import test_planned_observations as planned
import evidence
import governance as gov
import runtime_session


RULE = dict(entry=dict(source="origin", target="destination"), initialState="empty", capabilities=["preview"])


class Sessions(unittest.TestCase):
    def setUp(self):
        self.p = p = planned.PlannedObservations()
        self.addCleanup(p.doCleanups)
        p.setUp()
        p.spec.update(runtimeSession=deepcopy(RULE))
        evidence.require_ready([p.spec])
        for side, row in p.pair.items():
            row["build"] = p.store(side + ".bin", {"app": side})
            ctx = dict(evidence.context(p.spec, side, "v", row["build"]["sha256"]),
                       runId=side, ok=True, evidence="probe log")
            req = evidence.request(p.spec, side)["runtimeSession"]
            row.update(runtimeSession=dict(
                open=dict(ctx, operation="open", at=0, environment="shell", activeEntry=req["entry"],
                          observedState="empty", loadedSha256=ctx["inputSha256"], deployedSha256=ctx["buildSha256"],
                          probes=dict.fromkeys(req["capabilities"], "read-back")),
                close=dict(ctx, operation="close", at=9, released=True, restoredState="empty")),
                captureSession=dict(ctx, operation="capture", at=8, framesSha256=gov.digest([]),
                    observationsSha256=gov.digest(row["observations"]),
                    steps=[dict(stepId="step-1", executed=True, at=4, evidence="state changed",
                                actionSha256=gov.digest(row["actions"][0]))]))
        self.row = p.pair["target"]

    def test_plan_and_actual_probes(self):
        self.p.route(None)
        req = evidence.request(self.p.spec)["runtimeSession"]
        self.assertEqual(req["entry"], RULE["entry"])
        del self.row["runtimeSession"]["open"]["probes"]["preview"]
        self.p.route("ENVIRONMENT")

    def test_missing_or_mismatched_phase(self):
        for phase, change in (("open", {"activeEntry":"origin"}), ("open", {"loadedSha256":"other"}),
                              ("open", {"deployedSha256":"other"}), ("open", {"observedState":"stale"}),
                              ("close", {"at":2}), ("close", {"released":False}), ("close", {"skipped":True}),
                              ("close", {"side":"source"}), ("close", {"runId":"replay"})):
            with self.subTest(change=change):
                session = deepcopy(self.row["runtimeSession"])
                self.row["runtimeSession"][phase].update(change)
                self.p.route("TEST")
                self.row["runtimeSession"] = session

    def test_receipts_probes_and_steps_require_actual_text_evidence(self):
        start, stop = (self.row["runtimeSession"][k] for k in ("open", "close"))
        capture = self.row["captureSession"]
        for receipt, key in ((start, "evidence"), (stop, "evidence"), (capture, "evidence"),
                             (start["probes"], "preview"), (capture["steps"][0], "evidence")):
            original = receipt[key]
            for invalid in ("  TODO measure", "  {{probe}}", "PASS", {"value": 1}):
                with self.subTest(key=key, invalid=invalid):
                    receipt[key] = invalid
                    self.p.route("ENVIRONMENT" if key == "preview" and isinstance(invalid, dict) else "TEST")
            receipt[key] = original
        self.p.route(None)

    def test_no_mutated_or_skipped_dispatch(self):
        capture = self.row["captureSession"]
        for change in (dict(steps=[]), dict(verificationId="stale"), dict(observationsSha256="other")):
            self.row["captureSession"] = dict(capture, **change)
            self.p.route("TEST")
        self.row["captureSession"] = capture
        capture["steps"][0]["executed"] = False
        self.p.route("TEST")

    def test_timed_actions_bound_to_session(self):
        session = self.row["runtimeSession"]
        ctx = {k: session["open"][k] for k in ("caseId","side","inputSha256","buildSha256","verificationId","runId")}
        frames = [dict(at=0), dict(at=7)]
        self.row["actionEvidence"] = dict(steps=[dict(id="step-1")], frames=frames)
        rule = dict(evidence.session_rule(self.p.spec,"target"), actionTrace=True)
        self.row["captureSession"].update(framesSha256=gov.digest(frames))
        runtime_session.verify(session, ctx, rule, self.row)
        frames[-1]["at"] = 10
        with self.assertRaisesRegex(ValueError, "checkpoint"):
            runtime_session.verify(session, ctx, rule, self.row)

    def test_reject_bad_declaration(self):
        for change in (dict(entry={"source":"s"}),dict(capabilities=["a","a"]),dict(initialState="")):
            self.p.spec.update(runtimeSession=dict(RULE, **change))
            with self.assertRaises(ValueError):
                evidence.require_ready([self.p.spec])

    def test_same_run_cannot_mix_another_build_or_out_of_session_event(self):
        self.row.update(buildSha256="other")
        self.p.route("TEST")
        del self.row["buildSha256"]
        session = self.row["runtimeSession"]
        ctx = {k: session["open"][k] for k in ("caseId","side","inputSha256","buildSha256","verificationId","runId")}
        rule = evidence.session_rule(self.p.spec, "target")
        window = dict(triggerAt=3, channels=dict(log=dict(start=0, end=8)))
        self.row.update(behaviorEvidence=window)
        runtime_session.verify(session, ctx, rule, self.row)
        window["channels"]["log"]["end"] = 10
        with self.assertRaisesRegex(ValueError, "outside runtime session"):
            runtime_session.verify(session, ctx, rule, self.row)

    def test_session_agreement_requires_same_entry_and_state(self):
        spec = dict(self.p.spec, observationAgreement=dict(group="a", slots=["channel:logic"]),
                    observationSources={"source": {}})
        def key():
            return evidence.observation_sources.fingerprint(spec, "source", self.row, "stamp")["basis"]
        original = key()
        spec["runtimeSession"]["entry"]["target"] = "another-target"
        self.assertEqual(key(), original)
        spec["runtimeSession"]["initialState"] = "selected"
        self.assertNotEqual(key(), original)
        spec["runtimeSession"]["initialState"] = "empty"
        spec["runtimeSession"]["entry"]["source"] = "another-source"
        self.assertNotEqual(key(), original)

    def test_business_trigger_matches_actual_dispatch_and_requires_probe(self):
        spec = self.p.spec
        spec["behaviorEvidence"] = dict(channels={"buy": 0}, effects=[])
        for row in self.p.pair.values():
            ctx = row["runtimeSession"]["open"]
            row["behaviorEvidence"] = dict({k: ctx[k] for k in ("verificationId", "inputSha256",
                "caseId", "side", "buildSha256", "runId")}, triggerId="purchase", triggerAt=2,
                channels={"buy": dict(start=0, end=3, enabled=True, source="log")}, events=[])
        self.p.route("ENVIRONMENT")
        for row in self.p.pair.values():
            row["runtimeSession"]["open"]["probes"]["buy"] = "hook ready"
        self.p.route("TEST")
        for row in self.p.pair.values():
            row["behaviorEvidence"]["triggerAt"] = 4
            row["behaviorEvidence"]["channels"]["buy"]["end"] = 6
        self.p.route(None)
        spec["actions"].append("next")
        for row in self.p.pair.values():
            row["captureSession"]["steps"].append(dict(stepId="step-2", at=5, executed=True,
                actionSha256=gov.digest("next"), evidence="navigated"))
        self.p.route("TEST")
        for row in self.p.pair.values():
            row["captureSession"]["steps"][1]["at"] = 7
        self.p.route(None)
        business = self.row["behaviorEvidence"]
        business["triggerAt"] = 7
        business["channels"]["buy"].update(start=6, end=8)
        self.p.route("DATA")

    def test_failed_open_still_requires_confirmed_release(self):
        args = dict(case=dict(input={}), evidenceContext={}, collection=dict(runtimeSession={"initialState":"empty"}))
        operations = []
        def hook(role, folder, operation, session, **kwargs):
            operations.append(operation)
            if operation == "open":
                raise ValueError("preparation interrupted")
            return dict(session, operation="close", evidence="not released", ok=True, at=2, released=False)
        with self.assertRaisesRegex(ValueError, "cleanup incomplete"):
            with runtime_session.managed(hook, self.p.root, "source", args):
                self.fail("unexpected observation")
        self.assertEqual(operations, ["open", "close"])

    def test_layout_only_case_carries_the_declared_viewport(self):
        import slice_planning
        spec = dict(self.p.spec, channels=["logic","tree"], layoutChecks={"components":[]},
                    id="sum", interactionCoverage=dict(viewport=dict(width=40, height=50)))
        self.assertEqual(evidence.request(spec)["viewport"], spec["interactionCoverage"]["viewport"])
        project = dict(viewport=dict(width=40, height=50))
        self.assertEqual(slice_planning._path(spec, project)["viewport"], project["viewport"])
        with self.assertRaisesRegex(ValueError,"viewport"):
            evidence.validate_viewport(dict(spec, viewport=dict(width=40, height=100)), project["viewport"])

    def test_failed_capture_uses_the_same_side_in_work_and_report(self):
        import audit_findings
        import joint_assessment
        for side in ("source", "target"):
            row = self.p.pair[side]
            capture = row.pop("captureSession")
            finding = self.p.route("TEST")
            row["captureSession"] = capture
            pending = dict(pathId="path", route="TEST", lastFailure=1)
            audit_findings.annotate(dict(pendingReplays=[pending], revision=1), {"path": finding})
            self.assertEqual(pending["remediations"], ["COLLECT_" + side.upper()])
            self.assertEqual(joint_assessment.measured(finding)[0]["remediation"], pending["remediations"][0])
        self.row["consumedInput"] = {}
        self.assertNotIn("side", self.p.route("DATA"))
