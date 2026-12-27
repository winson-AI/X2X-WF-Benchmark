"""实际执行与审计后再提取候选，模拟平台会话回执和人工核准。"""
import json
from pathlib import Path
import subprocess
import sys
import unittest

import test_x2x
from test_detached import get, put, sha
from test_runtime_session import RULE
import assessment
import governance as gov
import knowledge_router
import x2x


ADAPTER = """
import hashlib, json, subprocess, sys
from pathlib import Path
def digest(value):
    return hashlib.sha256(json.dumps(value,ensure_ascii=False,sort_keys=True,separators=(",",":")).encode()).hexdigest()
r = json.load(sys.stdin)
side, stage = r["role"].split(".")
app = Path(r[side]) / ("price.py" if side == "source" else "price.js")
stamp = hashlib.sha256(app.read_bytes()).hexdigest()
mode = sys.argv[1]
if stage == "session":
    ctx = r["session"]
    rule = r["runtimeSession"]
    result = dict(ctx, operation=r["operation"], ok=True, evidence="probe output")
    if r["operation"] == "open":
        result.update(at=0, environment=sys.platform, deployedSha256=stamp, loadedSha256=digest(r["input"]),
            probes={k:"read" for k in rule["capabilities"] if k != mode}, activeEntry=rule["entry"],
            observedState=rule["initialState"])
    else:
        result.update(at=6, released=mode != "leak", restoredState=rule["initialState"])
else:
    result = json.loads(subprocess.check_output(sys.argv[2:],input=json.dumps(r),text=True))
    if stage == "build":
        result.update(buildSha256=stamp)
    else:
        if mode == "fail":
            sys.exit(1)
        assert "expected" not in r["case"]
        run = r["collection"]["runtimeSession"]["runId"]
        step = dict(stepId="step-1",at=2,executed=True,actionSha256=digest(result["actions"][0]),evidence="dispatch")
        result.update(runId=run, captureSession=dict(r["evidenceContext"],runId=run,operation="capture",
            at=4,ok=True,evidence="captured",steps=[step],observationsSha256=digest(result["observations"]),
            framesSha256=digest([])))
print(json.dumps(result))
"""


class AssessmentRun(unittest.TestCase):
    def setUp(self):
        self.p = p = test_x2x.Workflow()
        self.addCleanup(p.doCleanups)
        p.setUp()
        self.root = p.out
        self.cases = p.example / "docs/cases.json"
        (p.example / "session.py").write_text(ADAPTER)

    def sessions(self, mode="ok"):
        hooks = self.p.cfg["plugins"]
        for side in ("source", "target"):
            for stage in ("session", "build", "observe"):
                role = side + "." + stage
                hooks[role] = ["{python}", "{base}/session.py", mode] + hooks.get(role, [])
        put(self.cases, [dict(c, runtimeSession=RULE) for c in get(self.cases)])
        return self.p.execute()

    def test_cleanup_even_when_observe_fails(self):
        result = self.sessions("fail")
        self.assertEqual(result["status"], "BLOCKED")
        self.assertTrue(get(self.root / "baseline/source/sessions/CASE-1/close/response.json")["released"])
        self.assertFalse((self.root / "attempt-01").exists())

    def test_probe_fails_before_dispatch(self):
        result = self.sessions("preview")
        self.assertEqual(result["route"], "ENVIRONMENT", result)
        self.assertIn("RESTORE_ENVIRONMENT", assessment.run(self.root)["nextActions"])
        self.assertFalse((self.root / "baseline/source/cases").exists())
        self.assertTrue((self.root / "baseline/source/sessions/CASE-1/close/response.json").exists())

    def test_leak_blocks_verification(self):
        result = self.sessions("leak")
        self.assertEqual(result["status"], "BLOCKED")
        self.assertIn("cleanup", result["reason"])
        report = assessment.run(self.root)
        self.assertIn("COLLECT_SOURCE", report["nextActions"])
        self.assertEqual(report["blockers"][0]["remediation"], "COLLECT_SOURCE")
        self.assertEqual([p["id"] for p in report["paths"] if p["status"] == "BLOCKED"], ["CASE-1"])

    def test_report_has_no_implicit_scope_claim_and_detects_drift(self):
        result = self.p.execute()
        self.assertEqual(result["status"], "PASS")
        dest = self.p.root / "assessment"
        cmd = [sys.executable, "-B", x2x.__file__, "assess", self.root, "--out", dest]
        report = json.loads(subprocess.check_output(cmd, text=True))
        self.assertEqual(get(dest / "assessment.json"), report)
        self.assertIn("冻结路径通过", (dest / "assessment.md").read_text())
        self.assertEqual(report["scope"]["status"], "UNKNOWN")
        self.assertEqual(report["dimensions"]["Path"]["passed"], 3)
        self.assertEqual(report["dimensions"]["UI"]["notApplicable"], 3)
        self.assertFalse(report["knowledgeCandidates"])
        (self.root / "target/price.js").write_text("changed")
        stale = assessment.run(self.root)
        self.assertEqual(stale["evidenceStatus"], "STALE")
        self.assertEqual(stale["frozenCases"]["passed"], 0)
        self.assertIn("REAUDIT", stale["nextActions"])
        (self.root / "test-design.json").write_text("damaged")
        self.assertEqual(assessment.run(self.root)["evidenceStatus"], "STALE")

    def test_unconsumed_slice_metadata_does_not_change_single_run_assessment(self):
        cases = get(self.cases)
        cases[0].update(kind="ui-structure", facets={"visual": {}}, plannedCaseId="shared")
        cases[1].update(kind="build", plannedCaseId="shared")
        cases[2].update(acceptanceId="external")
        put(self.cases, cases)
        self.assertEqual(self.p.execute()["status"], "PASS")
        report = assessment.run(self.root)
        self.assertEqual(report["frozenCases"], dict(declared=3, passed=3))
        self.assertEqual([p["caseId"] for p in report["paths"]], [c["id"] for c in cases])
        self.assertEqual(report["dimensions"]["Path"]["passed"], 3)
        for dim in ("UI", "DOM"):
            self.assertEqual(report["dimensions"][dim]["notApplicable"], 3)
        self.assertFalse(report["engineering"]["checks"])

    def test_scoped_staleness_preserves_other_builds_and_rejects_changed_anchors(self):
        self.assertEqual(self.sessions()["status"], "PASS")
        report = assessment.run(self.root)
        self.assertEqual(report["engineering"]["buildBindings"], 3)
        self.assertTrue(report["paths"][0]["target"])
        (self.root / "baseline/source/sessions/CASE-1/close/response.json").unlink()
        stale = assessment.run(self.root)
        self.assertEqual(stale["engineering"]["buildBindings"], 2)
        self.assertFalse(any(stale["paths"][0]["builds"].values()))
        self.assertEqual(stale["paths"][1]["builds"], report["paths"][1]["builds"])
        self.assertFalse(stale["knowledgeCandidates"])
        put(self.root / "attempt-02/analysis/response.json", dict(anchors={"CASE-1": dict(file="unverified")}))
        damaged = assessment.run(self.root)
        self.assertEqual(damaged["evidenceStatus"], "STALE")
        self.assertEqual(damaged["engineering"]["buildBindings"], 0)
        self.assertIsNone(damaged["paths"][0]["target"])

    def test_blocked_interaction_preserves_measured_loss_without_raw_values(self):
        import test_run_evidence
        flow = test_run_evidence.RunEvidence()
        self.addCleanup(flow.doCleanups)
        flow.setUp()
        probe = flow.profile.parent / "probe.py"
        probe.write_text(probe.read_text().replace("attributes=attrs, children=[]",
            'attributes=attrs, children=[dict(id="extra", clickable=True)] if original else []'))
        result = flow.execute("tree-lost")
        self.assertEqual((result["status"], result["route"]), ("BLOCKED", "REVIEW"))
        report = assessment.run(flow.out)
        path, = report["paths"]
        self.assertEqual(path["dimensions"]["DOM"], dict(status="DIFFERENCE", missingEvidence=True))
        self.assertEqual({i["kind"] for i in path["issues"]}, {"capability-lost", "unmatched-target"})
        self.assertEqual({i["remediation"] for i in path["issues"]}, {"REVIEW"})
        self.assertEqual(report["blockers"][0]["kind"], "unmatched-target")
        for key in ('"expected"', '"actual"'):
            self.assertNotIn(key, json.dumps(report))

    def test_blocked_collection_preserves_prior_measurements(self):
        measured = dict(fields=dict(status="FAIL", issues=[dict(kind="field-mismatch")]),
                        actions=dict(status="BLOCKED", issues=[dict(kind="invalid-action-window")]))
        error = x2x.IncompleteObservation("a", "target", "actions", measured)
        self.assertEqual(error.details["results"], dict(targetFields=measured["fields"],
                                                        targetActions=measured["actions"]))
        self.assertEqual(error.details["route"], "TEST")

    def interrupted_values(self, mode, change, *, side="target", extra_node=False):
        import test_run_evidence
        flow = test_run_evidence.RunEvidence()
        self.addCleanup(flow.doCleanups)
        flow.setUp()
        probe = flow.profile.parent / "probe.py"
        source = probe.read_text()
        if extra_node:
            source = source.replace("attributes=attrs, children=[]",
                'attributes=attrs, children=[dict(id="extra", clickable=True)] if original else []')
        marker = "print(json.dumps(response))"
        patch = f'if stage == "observe" and side == "{side}":\n    {change}\n'
        probe.write_text(source.replace(marker, patch + marker))
        result = flow.execute(mode)
        self.assertEqual(result["status"], "BLOCKED", result)
        report = assessment.run(flow.out)
        for document in (report, result):
            self.assertNotIn("private-value", json.dumps(document))
        self.assertEqual(report["frozenPaths"]["passed"], 0)
        self.assertFalse((flow.out / "attempt-02").exists())
        return result, report["paths"][0]

    def test_later_interruption_keeps_prior_failures_separate(self):
        hook = self.p.example / "target_hook.cjs"
        hook.write_text(hook.read_text().replace("logic:payable(...args),api",
            "logic:c.id==='CASE-2'?'private-value':payable(...args),api:c.id==='CASE-3'?null:api"))
        result = self.p.execute()
        self.assertEqual((result["status"], result["caseId"]), ("BLOCKED", "CASE-3"))
        report = assessment.run(self.root)
        first, failed, blocked = report["paths"]
        self.assertEqual([first["status"], failed["status"], blocked["status"]], ["UNTESTED", "FAIL", "BLOCKED"])
        self.assertEqual([(i["channel"], i["remediation"]) for i in failed["issues"]], [("logic", "REPAIR_BEHAVIOR")])
        self.assertEqual([(i["channel"], i["remediation"]) for i in blocked["issues"]], [("api", "COLLECT_TARGET")])
        self.assertNotIn("private-value", json.dumps([result, report]))

    def test_prior_source_conflict_and_later_incomparable_case_are_not_business_verdicts(self):
        hook = self.p.example / "source_hook.py"
        hook.write_text(hook.read_text().replace('fn(**args)', '"private-value" if c["id"]=="CASE-1" else fn(**args)')
                        .replace("consumedInput=args", 'consumedInput={} if c["id"]=="CASE-2" else args'))
        result = self.p.execute()
        self.assertEqual((result["status"], result["route"]), ("BLOCKED", "DATA"))
        self.assertEqual(result["scenarioRetrospect"]["history"]["firstTested"], 0)
        first, second, third = assessment.run(self.root)["paths"]
        self.assertEqual(first["issues"][0]["remediation"], "COLLECT_SOURCE")
        self.assertEqual(first["dimensions"]["Path"]["status"], "DIFFERENCE")
        self.assertEqual(second["dimensions"]["Path"]["status"], "MISSING")
        self.assertEqual(third["status"], "UNTESTED")
        self.assertNotIn("private-value", json.dumps(result))

    def test_viewport_or_missing_capture_keeps_bound_logic_only(self):
        import test_browser
        for key, replacement, route, action in (
                ("stable=True", "stable=r['side']=='source'", "TEST", "COLLECT_TARGET"),
                ("screenshot='screen.png'", "screenshot='screen.png' if r['side']=='source' else 'private-file.png'",
                 "ENVIRONMENT", "RESTORE_ENVIRONMENT")):
            with self.subTest(key=key):
                flow = test_browser.BrowserTests()
                self.addCleanup(flow.doCleanups)
                flow.setUp()
                flow.policy["mode"] = "computer-use"
                flow.driver.write_text(test_browser.DRIVER.replace(key, replacement)
                    .replace("logic=3", "logic=3 if r['side']=='source' else 'private-value'"))
                result = flow.execute()
                self.assertEqual((result["status"], result["route"]), ("BLOCKED", route))
                report = assessment.run(flow.out)
                path, = report["paths"]
                self.assertEqual(path["dimensions"]["UI"]["status"], "MISSING")
                self.assertEqual(path["dimensions"]["Path"]["status"], "DIFFERENCE")
                issues = {i["channel"]: i["remediation"] for i in path["issues"]}
                self.assertEqual((issues["screenshot"], issues["logic"]), (action, "REPAIR_BEHAVIOR"))
                self.assertNotIn("private-", json.dumps([result, report]))

    def test_invalid_media_verdict_retains_only_independent_failures(self):
        import test_browser
        flow = test_browser.BrowserTests()
        self.addCleanup(flow.doCleanups)
        flow.setUp()
        flow.policy["mode"] = "computer-use"
        flow.driver.write_text(test_browser.DRIVER.replace(
            "logic=3", "logic=3 if r['side']=='source' else 'private-value'"))
        flow.hooks["compare"] = ["{python}", "-c", """
import json
print(json.dumps(dict(ok=True, comparable=True, evidence="PASS",
                      decisions=[dict(channel="screenshot", status="FAIL")])))
"""]
        result = flow.execute()
        self.assertEqual((result["status"], result["route"]), ("BLOCKED", "TEST"))
        report = assessment.run(flow.out)
        path, = report["paths"]
        self.assertEqual(path["dimensions"]["Path"]["status"], "DIFFERENCE")
        self.assertEqual(path["dimensions"]["UI"]["status"], "MISSING")
        self.assertEqual({(i["channel"], i["remediation"]) for i in path["issues"]},
                         {("logic", "REPAIR_BEHAVIOR"), ("screenshot", "REVIEW_TEST"), ("after", "REVIEW_TEST")})
        self.assertNotIn("private-value", json.dumps([result, report]))
        self.assertFalse((flow.out / "attempt-01/audit").exists())

    def test_explicit_media_oracle_stays_independent_of_a_blocked_comparator(self):
        case = dict(id="A", channels=["screenshot", "after"], expected={"screenshot": "original"})
        gap = dict(id="A", channel="screenshot", expected="original", actual="private-value")
        row, = x2x._interrupted_comparison([case], [gap], "TEST")
        issues = assessment.joint.measured(row)
        self.assertCountEqual([(i["channel"], i["measurement"]) for i in issues],
                              [("screenshot", "FAIL"), ("screenshot", "BLOCKED"), ("after", "BLOCKED")])
        self.assertNotIn("private-value", json.dumps(row))

    def test_mixed_value_and_collection_failures_survive_on_both_ends(self):
        for side in ("source", "target"):
            with self.subTest(side=side):
                result, path = self.interrupted_values("zero",
                    'response["observations"] = {"logic": "private-value"}', side=side)
                self.assertEqual(result["route"], "TEST")
                self.assertEqual(path["dimensions"]["Path"], dict(status="DIFFERENCE", missingEvidence=True))
                self.assertEqual({(i["channel"], i["measurement"]) for i in path["issues"]},
                                 {("logic", "FAIL"), ("api", "BLOCKED")})
                self.assertEqual({i["remediation"] for i in path["issues"] if i["measurement"] == "FAIL"},
                                 {"COLLECT_SOURCE" if side == "source" else "REPAIR_BEHAVIOR"})

    def test_missing_field_preserves_independent_behavior_failure(self):
        import test_field_checks
        import test_run_evidence
        flow = test_run_evidence.RunEvidence()
        self.addCleanup(flow.doCleanups)
        flow.setUp()
        case, cfg = get(flow.cases)[0], get(flow.profile)
        case["channels"].append("tree")
        case["fieldChecks"] = dict(amount=test_field_checks.rule("3"))
        for side in ("source", "target"):
            cfg[side]["capabilities"].append("tree")
        put(flow.cases, [case])
        put(flow.profile, cfg)
        probe = flow.profile.parent / "probe.py"
        probe.write_text(probe.read_text().replace("print(json.dumps(response))",
            '        response["observations"]["tree"] = dict(id="number" if source else "wrong", text="3")\n'
            'print(json.dumps(response))'))
        result = flow.execute("repair")
        self.assertEqual((result["status"], result["route"]), ("BLOCKED", "TEST"))
        path, = assessment.run(flow.out)["paths"]
        self.assertEqual(path["dimensions"]["Path"], dict(status="DIFFERENCE"))
        self.assertEqual(path["dimensions"]["DOM"], dict(status="DIFFERENCE", missingEvidence=True))
        self.assertEqual({i["channel"] for i in path["issues"]}, {"targetFields", "tree", "target"})

    def test_missing_recorder_preserves_independent_baseline_mismatch(self):
        result, path = self.interrupted_values("missing", 'response["observations"]["api"] = "private-value"')
        self.assertEqual(result["route"], "TEST")
        self.assertEqual(path["dimensions"]["Path"], dict(status="DIFFERENCE", missingEvidence=True))
        self.assertEqual({i["channel"] for i in path["issues"]}, {"api", "target"})

    def test_blocked_interaction_does_not_hide_an_independent_logic_difference(self):
        result, path = self.interrupted_values("tree-lost",
            'response["observations"]["logic"] = "private-value"', extra_node=True)
        self.assertEqual(result["route"], "REVIEW")
        self.assertEqual(path["dimensions"]["DOM"], dict(status="DIFFERENCE", missingEvidence=True))
        self.assertEqual(path["dimensions"]["Path"], dict(status="DIFFERENCE"))
        self.assertEqual({i["channel"] for i in path["issues"]}, {"logic", "interactions"})

    def test_invalid_actions_do_not_produce_partial_mismatches(self):
        result, path = self.interrupted_values("zero",
            'response.update(actions=[], observations={"logic": "private-value"})')
        self.assertEqual(result["route"], "DATA")
        self.assertNotIn("results", result)
        self.assertEqual(path["dimensions"]["Path"], dict(status="MISSING"))

    def test_incomplete_capture_does_not_compare_unverified_media(self):
        case = dict(channels=["logic", "screenshot", "video", "after"])
        values = dict(logic=1, screenshot="raw.png", video="raw.mp4", after="after.png")
        expected = {k: "digest" for k in case["channels"]}
        report = x2x._interrupted_channels(case, values, expected, ["after"])
        self.assertEqual({(i["channel"], i["status"]) for i in report["issues"]},
                         {("logic", "FAIL"), ("after", "BLOCKED")})

    def test_failed_path_is_not_a_success_or_candidate(self):
        self.p.cfg["maxAttempts"] = 1
        self.assertEqual(self.p.execute()["status"], "NEEDS_REPLAN")
        report = assessment.run(self.root)
        self.assertEqual(report["dimensions"]["Path"]["differences"], 1)
        failed, = [p for p in report["paths"] if p["status"] == "FAIL"]
        self.assertEqual(failed["targetFiles"], ["price.js"])
        self.assertIn("attempt-01/gaps.json", failed["references"])
        self.assertIn("attempt-01/target/cases/CASE-2/response.json", failed["references"])
        self.assertIn("REPAIR_BEHAVIOR", report["nextActions"])
        self.assertIn("REPLAN", report["nextActions"])
        self.assertFalse(report["knowledgeCandidates"])

    def test_reviewed_experience_is_opt_in_pinned_and_reverified(self):
        result = self.sessions()
        self.assertEqual(result["status"], "PASS", result)
        report = assessment.run(self.root)
        candidate, = report["knowledgeCandidates"]
        self.assertEqual(candidate["pathId"], "CASE-2")
        self.assertNotEqual(candidate["before"]["build"], candidate["after"]["build"])
        self.assertTrue(any("sessions/" in name for name in report["paths"][1]["references"]))
        file = self.p.root / "review.json"
        review = dict(candidateId=candidate["candidateId"], author="author", reviewer="reviewer",
            topic="amount", appliesTo="item only", counterexamples=["fee included"],
            resolution="separate fees", reason="reviewed both runs", approved=True)
        ends = {k: self.p.cfg[k] for k in ("source", "target")}
        provider = dict(id="repair", side="pair", kind="reviewed", path=str(file), run=str(self.root),
                        source={"framework":"Python"}, target={"framework":"Node.js"})
        cfg = dict(ends, routing=dict(topics=["amount"], providers=[provider]))
        def resolve(approved):
            put(file, approved)
            provider["sha256"] = sha(file)
            pinned = {}
            plan = knowledge_router.resolve(cfg, [], self.p.example, pinned, strict=True)
            self.assertEqual(pinned[str(file)], sha(file))
            return [d for d in plan["documents"] if d["id"] == "repair"]
        for change in (dict(approved=False),dict(reviewer="author"),dict(counterexamples=[]),
                       dict(candidateId="wrong"),dict(topic="wrong")):
            with self.subTest(change=change), self.assertRaises(ValueError):
                resolve(dict(review, **change))
        self.assertEqual(resolve(review)[0]["candidateId"], review["candidateId"])
        cfg["routing"]["topics"] = []
        with self.assertRaisesRegex(ValueError, "topic mismatch"):
            knowledge_router.resolve(cfg, [], self.p.example, {}, strict=True, query="amount")
        cfg["routing"]["topics"] = ["amount"]
        duplicate = dict(provider, kind="local", id="alias")
        for providers in ([provider, duplicate], [duplicate, provider]):
            cfg["routing"]["providers"] = providers
            with self.assertRaisesRegex(ValueError, "duplicated experience"):
                resolve(review)
        cfg["routing"]["providers"] = [provider]
        old = self.root / "attempt-01/target/cases/CASE-2/response.json"
        raw = old.read_bytes()
        old.write_text("{}")
        stale = assessment.run(self.root)
        self.assertEqual(stale["evidenceStatus"], "CURRENT")
        self.assertFalse(stale["repairEvidenceCurrent"])
        self.assertFalse(stale["knowledgeCandidates"])
        old.write_bytes(raw)
        (self.root / "verification-history.json").write_text("{}")
        self.assertFalse(assessment.run(self.root)["knowledgeCandidates"])
        with self.assertRaises(ValueError):
            resolve(review)

    def test_close_cannot_rewrite_capture(self):
        script = self.p.example / "session.py"
        script.write_text(ADAPTER.replace('result.update(at=6,', '''
        dest = Path(r["output"]).parents[2] / "cases" / ctx["caseId"]
        (dest / "response.json").write_text("{}")
        result.update(at=6,'''))
        result = self.sessions()
        self.assertEqual(result["status"], "BLOCKED")
        self.assertIn("frozen input changed", result["reason"])

    def target_recheck(self, mutate=False):
        put(self.cases, get(self.cases)[:1])
        audit = self.p.example / "audit.py"
        audit.write_text("""
import json, sys
from pathlib import Path
req = json.load(sys.stdin)
reply = dict(ok=True, auditor="auditor", reviewed=list(req["mapping"]), findings=[], evidence="audit")
if req.get("openFindings"):
    if MUTATE:
        (Path(req["target"]) / "price.js").write_text("changed")
    reply["resolvedFindings"] = [dict(id="target", cause="missing detail", repair="new capture",
        repairedBy="collector", status="PASS", evidence="verified new sample")]
else:
    reply["findings"] = [dict(id="CASE-1", findingId="target", category="TARGET", reason="incomplete trace")]
print(json.dumps(reply))
""".replace("MUTATE", repr(mutate)))
        return self.p.execute()

    def test_target_collection_replays_without_extra_generation(self):
        result = self.target_recheck()
        self.assertEqual(result["status"], "PASS", result)
        self.assertEqual((result["generationAttempt"], result["attempts"]), (1, 2))
        self.assertFalse((self.root / "attempt-02/generate").exists())
        self.assertTrue((self.root / "attempt-02/target/cases/CASE-1/response.json").exists())
        report = assessment.run(self.root)
        self.assertEqual(report["evidenceStatus"], "CURRENT")
        for name in ("audit/request.json", "audit/response.json", "audit-findings.json"):
            relative = "attempt-01/" + name
            self.assertIn(relative, report["paths"][0]["references"])
            file = self.root / relative
            data = file.read_bytes()
            file.unlink()
            damaged = assessment.run(self.root)
            self.assertEqual(damaged["evidenceStatus"], "STALE")
            self.assertEqual(damaged["checklist"][0]["reason"], "AUDIT")
            file.write_bytes(data)
        (self.root / "attempt-01/generate/response.json").unlink()
        self.assertEqual(assessment.run(self.root)["evidenceStatus"], "STALE")

    def test_cannot_close_when_reviewer_changed_target(self):
        result = self.target_recheck(mutate=True)
        self.assertEqual(result["status"], "BLOCKED")
        self.assertIn("target changed", result["reason"])
        self.assertEqual(result["auditFindings"]["target"]["status"], "OPEN")
        self.assertFalse((self.root / "attempt-02/audit-findings.json").exists())

    def test_scoped_session_drift_and_untrusted_manifest(self):
        result = self.sessions()
        self.assertEqual(result["status"], "PASS")
        (self.root / "baseline/source/sessions/CASE-1/close/response.json").unlink()
        report = assessment.run(self.root)
        self.assertEqual(report["frozenCases"], dict(declared=3, passed=2))
        self.assertEqual(report["dimensions"]["Path"]["missing"], 1)
        self.assertFalse(report["knowledgeCandidates"])
        put(self.root / "delivery.json", {"files": [], "mapping": []})
        put(self.root / "test-design.json", dict(cases=[dict(id="injected")]))
        put(self.root / "planning.json", dict(sourceScope=dict(unverified=[])))
        put(self.root / "source-coverage.json", dict(status="ACCOUNTED"))
        damaged = assessment.run(self.root)
        self.assertEqual(damaged["frozenCases"], dict(declared=3, passed=0))
        self.assertEqual(damaged["dimensions"]["DOM"]["missing"], 3)
        self.assertEqual(damaged["scope"]["status"], "UNKNOWN")

    def test_damaged_result_cannot_supply_runtime_claims_or_mask_staleness(self):
        result = self.sessions()
        self.assertEqual(result["status"], "PASS")
        for changed in (dict(runtimeReview=[None]), dict(changed=None),
                        dict(runtimeReview=[dict(pathId="made-up", reason="unmapped")])):
            put(self.root / "result.json", dict(result, **changed))
            report = assessment.run(self.root)
            self.assertEqual(report["evidenceStatus"], "STALE")
            self.assertEqual(report["projectDelivery"]["status"], "BLOCKED")
            self.assertEqual(report["scope"]["reviewCandidates"], [])
            self.assertEqual(report["frozenCases"]["passed"], 0)

    def test_missing_result_stays_unknown(self):
        self.root.mkdir()
        put(self.root / "test-design.json", dict(cases=[dict(id="not-frozen")]))
        report = assessment.run(self.root)
        self.assertEqual(report["evidenceStatus"], "UNKNOWN")
        self.assertFalse(report["frozenPaths"]["declared"])
        self.assertIn("UNKNOWN", assessment.markdown(report))
