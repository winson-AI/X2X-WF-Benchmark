"""Cross-stack probe binding, source discovery, visual references and implementation replay."""
import json
import subprocess
import sys
import unittest
import zlib

import test_event_path as events
import test_fidelity_checks as checks
import test_fidelity_run as runs
import test_planned_observations as planned
from test_detached import get, put
import app_content
import capability_plan
import evidence
import event_path
import fidelity_checks as fidelity
import governance as gov
import iteration
import repair_context
import runtime_session
import source_reference


class Workflow(unittest.TestCase):
    def setUp(self):
        self.fixture = runs.FidelityRun()
        self.addCleanup(self.fixture.doCleanups)

    def test_probe_knowledge_reaches_build_and_capture_and_requires_matching_use(self):
        for echo in (True, False):
            flow, cfg, case = self.fixture.prepare_single(["tree"])
            base = flow.profile.parent
            (base / "guide.md").write_text("collect hierarchy")
            (base / "ready.py").write_text("""
import json,sys
from pathlib import Path
r=json.load(sys.stdin)
doc, = r['executionAdapter']['documents']
assert Path(doc['path']).read_text() == 'collect hierarchy'
print(json.dumps(dict(r, ok=True, available=r['required'])))
""")
            cfg.setdefault("routing", {}).update(
                providers=[dict(id="guide", side="source", kind="local", path="guide.md")],
                executionChecks=[dict(id="ready", side="source", adapter="native", refs=["source:guide"],
                                      required=["inspect"], command=["{python}", "{base}/ready.py"])])
            probe = base / "probe.py"
            extra = """
if source and stage == "build":
    assert request["executionByCase"]
elif source:
    a = request["executionAdapter"]
    assert {"inspect","build","tree","run"} <= set(a["requirements"])
    response["executionAdapter"] = dict(adapter=a["adapter"], used=a["requirements"],
                                        receiptSha256=a["receiptSha256"] if ECHO else "stale")
else:
    assert not {"executionByCase", "executionAdapter"}.intersection(request)
""".replace("ECHO", str(echo))
            probe.write_text(probe.read_text().replace("print(json.dumps(response))", extra+"print(json.dumps(response))"))
            put(flow.profile, cfg)
            put(flow.cases, [case])
            result = runs.single.x2x.execute(flow.profile, flow.out)
            self.assertEqual(result["status"], "PASS" if echo else "BLOCKED", result)
            if not echo:
                self.assertIn("adapter receipt", result["reason"])
                self.assertFalse((flow.out / "attempt-01").exists())

    def test_probe_rejects_wrong_side_scope_and_ambiguous_rule(self):
        flow, cfg, case = self.fixture.prepare_single(["tree"])
        base = flow.profile.parent
        rule = dict(id="one", side="source", required=["probe"], command=["{python}", "{base}/probe.py"],
                    adapter="arbitrary", refs=["target:doc"])
        cfg["routing"] = dict(executionChecks=[rule])
        doc = dict(id="doc", side="target", stages=["verification"], path=str(flow.profile), sha256=gov.sha(flow.profile))
        route = dict(ends={"source": {}}, documents=[doc])
        with self.assertRaisesRegex(ValueError, "unresolved execution"):
            capability_plan.probe(cfg, [case], base, {}, route=route)
        doc.update(side="source", scope=dict(caseIds=["other"]))
        rule["refs"] = ["source:doc"]
        with self.assertRaisesRegex(ValueError, "provider scope"):
            capability_plan.probe(cfg, [case], base, {}, route=route)
        cfg["routing"]["executionChecks"].append(dict(rule, id="two"))
        with self.assertRaisesRegex(ValueError, "ambiguous execution"):
            capability_plan.checks(cfg, [case])

    def test_slice_replay_checks_adapter_and_current_snapshot(self):
        flow = self.fixture.slice()
        doc = flow.store("guide", dict(text="guide"))
        doc["path"] = str(flow.root / doc["path"])
        receipt = dict(pathIds=["path"], side="target", receiptSha256="a"*64,
                       executionAdapter=dict(adapter="native", documents=[doc], requirements=dict(path=["build"])))
        plan = dict(paths=[flow.spec], executionReceipts=[receipt])
        binding = evidence._dom_request(plan, flow.spec)["executionAdapters"]["target"]
        def route():
            return evidence.evaluate(flow.root, plan, flow.check, "v", {"path": flow.pair}, set())["path"]["route"]
        self.assertEqual(route(), "TEST")
        flow.pair["target"]["executionAdapter"] = dict(adapter="native", used=["build"],
                                                       receiptSha256=binding["receiptSha256"])
        self.assertIsNone(route())
        put(flow.root / "guide", {"text":"changed"})
        self.assertEqual(route(), "TEST")

    def test_reconcile_real_receivers_to_tasks_and_dependents(self):
        data = dict(events.recording(), stateId="ready")
        path = dict(event_path.draft(data)["case"], id="existing", acceptanceId="A")
        coverage = dict(facts=[], mappings={})
        for action in path["actions"]:
            name = action["target"]
            action.update(factRef=name)
            coverage["facts"].append(dict(id=name, kind="interaction", receiver=name, action="click"))
            coverage["mappings"][name] = ["task"]
        plan = dict(paths=[path], tasks=[dict(id="task", acceptanceId="A", sliceId="first"),
            dict(id="other", acceptanceId="B", sliceId="next", dependsOn=["task"])])
        def result():
            return event_path.draft(data, plan=plan, coverage=coverage)["reconciliation"]
        path["actionChecks"][0]["id"] = "alias"
        path["actionChecks"][0]["target"]["id"] = "platform"
        report = result()
        self.assertEqual(report["action"], "REPLAY", report)
        self.assertEqual(report["matchedPathIds"], ["existing"])
        self.assertEqual(report["sliceIds"], ["first", "next"])
        self.assertEqual([e["frame"] for e in report["candidates"]], [2])
        plan["planning"] = dict(cases={"A": {}, "B": {}, "C": {}, "D": {"dependsOn": ["C"]}},
            slices=[dict(id="g1", caseIds=["A", "B"], dependsOn=[]),
                    dict(id="g2", caseIds=["C"], dependsOn=["g1"]),
                    dict(id="g3", caseIds=["D"], dependsOn=[])])
        plan["tasks"].extend([dict(id="c", acceptanceId="C", sliceId="remote"),
                              dict(id="d", acceptanceId="D", sliceId="last")])
        self.assertEqual(result()["sliceIds"], ["first", "last", "next", "remote"])
        path["inputBinding"] = dict(sourceBuildSha256="d"*64)
        self.assertEqual(result()["action"], "REVIEW_BINDING")
        path["inputBinding"]["sourceBuildSha256"] = data["observation"]["domEvents"]["buildSha256"]
        self.assertEqual(result()["action"], "REPLAY")
        path["runtimeSession"] = dict(entry=dict(source="origin"), initialState="detail")
        self.assertEqual(result()["action"], "REVIEW_BINDING")
        data["observation"]["domEvents"].update(entry="origin", initialState="detail")
        self.assertEqual(result()["action"], "REPLAY")
        coverage["decisions"] = [dict(factRef="open")]
        self.assertEqual(result()["action"], "REVIEW_BINDING")
        coverage["decisions"] = []
        path["actionChecks"][0]["after"]["active"]["expected"] = False
        self.assertEqual(result()["action"], "STRENGTHEN")
        path["stateId"] = "other"
        self.assertEqual(result()["action"], "ADD_PATH")
        data["observation"]["domEvents"]["stateId"] = "other"
        with self.assertRaisesRegex(ValueError, "source state"):
            result()
        del data["observation"]["domEvents"]["stateId"]
        data["observation"]["domEvents"]["side"] = "target"
        with self.assertRaises(ValueError):
            result()

    def test_cli_plan_without_facts_never_grants_coverage(self):
        flow = self.fixture.slice()
        data = events.recording()
        put(flow.root / "record", data)
        put(flow.root / "plan", [event_path.draft(data)["case"]])
        payload = json.loads(subprocess.check_output([sys.executable, "-B", events.SCRIPTS / "x2x.py",
            "event-path", "record", "--plan", "plan"], cwd=flow.root))
        self.assertEqual(payload["status"], "DRAFT")
        self.assertEqual(payload["reconciliation"]["action"], "REVIEW_BINDING")

    def test_blocked_comparator_preserves_a_measured_content_defect(self):
        finding = dict(route="TEST", results=dict(visualChecks=dict(status="FAIL"),
                            targetMedia=dict(status="BLOCKED")))
        self.assertTrue(repair_context.mixed_failure(finding))
        finding["results"]["sourceActions"] = dict(status="FAIL")
        self.assertFalse(repair_context.mixed_failure(finding))

    def test_component_repair_requires_the_affected_span(self):
        case = dict(id="path", layoutChecks=runs.layout())
        case["layoutChecks"]["components"][0]["factRef"] = "title-fact"
        issue = dict(channel="visualChecks", sourceComponents=["title"])
        link = dict(pathId="path", targetRef="view", factRef="title-fact", source=dict(path="source"),
                    implementation=dict(path="screen"))
        tasks = repair_context.targets(case, [issue], [link, dict(link, pathId="unrelated")])
        self.assertEqual(len(tasks[0]["anchors"]), 1)
        span = dict(path="screen", snippet="header", file="initial")
        old = dict(build="a", code="old", files="same", repairTargets=tasks, spans=dict(view=span))
        new = dict(old, code="other", build="b", spans=dict(view=dict(span, file="changed")))
        self.assertFalse(repair_context.verified(old, new))
        new["spans"]["view"]["snippet"] = "changed"
        self.assertTrue(repair_context.verified(old, new))
        pending = dict(path=dict(old, source="same"))
        intermediate = dict(old, source="same", status="FAIL", repairTargets=[], build="intermediate")
        intermediate["spans"] = dict(view=dict(span, snippet="temporary", file="temporary"))
        repair_context.reconcile([case], dict(outcomes=dict(path=intermediate)), pending, accepted=False)
        new["spans"]["view"]["snippet"] = "header"
        candidate = dict(outcomes=dict(path=dict(new, source="same", status="PASS")))
        with self.assertRaisesRegex(ValueError, "unverified"):
            repair_context.reconcile([case], candidate, pending, accepted=True)
        new["spans"]["view"]["snippet"] = "fixed"
        repair_context.reconcile([case], candidate, pending, accepted=True)
        self.assertEqual(pending, {})

    def test_video_comparator_must_bind_content_geometry_and_decoded_samples(self):
        spaces = dict(source={"contentBounds":[0,1,1,2]}, target={"contentBounds":[0,0,1,1]})
        captures = {s:dict(video=gov.digest([s])) for s in spaces}
        row = dict(id="path", channel="video", status="PASS", evidence="decoded",
                   videoProbes=planned.video_probes(captures))
        response = dict(decisions=[row], comparable=True, verificationId="v", captures=captures, evidence="video")
        def compare():
            return evidence.media_decisions(response, "v", captures, path_id="path", spaces={"path":spaces},
                samples={"path":{s:{6:gov.digest(s)} for s in spaces}})
        with self.assertRaisesRegex(ValueError, "app content"):
            compare()
        row["captureSpaces"] = spaces
        row["evidence"] = dict(description="decoded", captureSpaces=dict(source=spaces["target"]))
        with self.assertRaisesRegex(ValueError, "app content"):
            compare()
        row["evidence"] = "decoded"
        self.assertEqual(compare(), [row])
        row["videoProbes"]["target"]["frames"][0]["sha256"] = "f"*64
        with self.assertRaisesRegex(ValueError, "disagree"):
            compare()

    def test_geometry_cannot_be_changed_or_introduced_on_replay(self):
        rule = dict(statusBarPx=dict(source=1, target=0))
        case = dict(visualChecks=rule)
        for invalid in (dict(source=True, target=0), dict(source=-1, target=0), dict(source=1), None):
            with self.assertRaises(ValueError):
                fidelity.validate(dict(visualChecks=dict(statusBarPx=invalid)))
        with self.assertRaises(ValueError):
            fidelity.validate(dict(case, channels=["video"]))
        self.assertFalse(iteration.retains(dict(channels=["screenshot"]), dict(case, channels=["screenshot"])))
        self.assertFalse(iteration.retains(dict(visualChecks={}), case))
        self.assertFalse(iteration.retains(case, dict(visualChecks={})))

    @unittest.skipUnless(checks.Image, "optional Pillow decoder")
    def test_pair_viewport_through_both_controllers_and_legacy_receipts(self):
        flow, cfg, case = self.fixture.prepare_single(["tree", "screenshot", "after"])
        cfg["policy"]["viewport"] = [1, 1]
        case["visualChecks"] = runs.visual()
        put(flow.profile, cfg)
        put(flow.cases, [case])
        result = runs.single.x2x.execute(flow.profile, flow.out)
        self.assertEqual(result["status"], "PASS", result)

        flow = self.fixture.slice()
        flow.spec.update(visualChecks={}, viewport=[1, 1])
        flow.captures("screenshot", "after")
        flow.pair["target"]["viewport"] = [1, 1]
        flow.route(None)
        flow.pair["target"]["viewport"] = [True, 1]
        flow.route("TEST")

    def test_viewport_compatibility_preserves_additional_frozen_properties(self):
        frozen = dict(width=20, height=10, density=2)
        spec = dict(viewport=frozen)
        row = dict(stable=True, viewport=dict(frozen, scale=1))
        source = evidence._capture_viewport(spec, row, None)
        for observed in ([20, 10], dict(frozen, density=3)):
            with self.assertRaisesRegex(ValueError, "viewport"):
                evidence._capture_viewport(spec, dict(row, viewport=observed), None)
        with self.assertRaisesRegex(ValueError, "viewport"):
            evidence._capture_viewport(spec, dict(row, viewport=frozen), source)
        old = dict(viewport=dict(width=20, height=10))
        self.assertFalse(source_reference.differences(old, dict(viewport=[20, 10]), None, None))
        self.assertEqual(source_reference.differences(spec, dict(viewport=[20, 10]), None, None), ["viewport"])

    @unittest.skipUnless(checks.Image, "optional Pillow decoder")
    def test_slice_distinct_raw_heights_and_first_content_pixel(self):
        flow = self.fixture.slice()
        flow.spec["visualChecks"] = dict(statusBarPx=dict(source=1, target=0))
        captures = flow.captures("screenshot", "after")
        with self.assertRaisesRegex(ValueError, "freeze app content"):
            evidence.validate(flow.spec)
        flow.spec["viewport"] = dict(width=1, height=1)
        evidence.validate(flow.spec)
        for side, row in flow.pair.items():
            if side == "source":
                for key in captures[side]:
                    file = flow.root / row[key]["path"]
                    file.write_bytes(planned.grayscale(1, 2, zlib.compress(bytes([0, 255, 0, 0]))))
                    captures[side][key] = row[key]["sha256"] = gov.sha(file)
            row["captureSpace"] = dict(app_content.geometry(flow.spec, side, row["viewport"]),
                                       source="runtime-window", stable=True, captures=captures[side])
        flow.route(None)
        target = flow.pair["target"]
        file = flow.root / target["after"]["path"]
        file.write_bytes(planned.pixel(255))
        target["after"]["sha256"] = gov.sha(file)
        flow.route("TEST")
        captures["target"]["after"] = gov.sha(file)
        failed = flow.route("IMPLEMENTATION")["results"]
        self.assertEqual(failed["targetMedia"]["status"], "FAIL")
        issue, = failed["visualChecks"]["issues"]
        self.assertEqual(issue["diffBounds"], [0, 0, 1, 1])
        flow.spec["visualChecks"]["deltaThreshold"] = 254
        file.write_bytes(planned.pixel(1))
        target["after"]["sha256"] = captures["target"]["after"] = gov.sha(file)
        self.assertEqual(flow.route("IMPLEMENTATION")["results"]["visualChecks"]["status"], "PASS")
        target["captureSpace"]["stable"] = False
        flow.route("TEST")

    @unittest.skipUnless(checks.Image, "optional Pillow decoder")
    def test_all_stills_video_and_source_drift_use_content_only(self):
        v = checks.VisualChecks()
        v.setUp()
        self.addCleanup(v.doCleanups)
        viewport = dict(width=2, height=1)
        v.spec["visualChecks"].update(statusBarPx=dict(source=1, target=1), maxChangedPixelRatio=0)
        refs, results, spaces = [], [], {}
        for side, color in (("source", 255), ("target", 0)):
            pixel = (color, color, color, 255)
            row = v.capture(side, pixel)
            row.update(screenshot=v.store(side+"-a", pixel), after=v.store(side+"-b", pixel))
            captures = {k:row[k]["sha256"] for k in ("screenshot", "after", "video")}
            spaces[side] = app_content.geometry(v.spec, side, viewport)
            row["captureSpace"] = dict(spaces[side], source="runtime-window", stable=True,
                                       captures=dict(captures, loader=row["visualFrames"][0]["image"]["sha256"]))
            for frame in row["actionEvidence"]["frames"]:
                frame["tree"] = dict(id="same")
            measured = fidelity.observe(v.root, v.spec, side, row, None, viewport)
            refs.append(source_reference.snapshot(v.spec, row, captures, measured, viewport=viewport))
            results.append(measured)
        report = fidelity.compare(v.spec, *results)["visualChecks"]
        self.assertEqual(report["status"], "PASS")
        self.assertEqual(len(report["measurements"]), 6)
        self.assertEqual(report["captureSpaces"], spaces)
        self.assertFalse(source_reference.differences(*refs, v.root, v.root))
        image = v.root / refs[1]["images"]["loader"]["path"]
        checks.Image.new("RGBA", (2,2), "black").save(image, "PNG")
        refs[1]["images"]["loader"]["sha256"] = gov.sha(image)
        self.assertEqual(source_reference.differences(*refs, v.root, v.root), ["visual"])

    @unittest.skipUnless(checks.Image, "optional Pillow decoder")
    def test_single_content_repair_returns_component_and_requires_rebuild(self):
        flow, cfg, case = self.fixture.prepare_single(["tree", "screenshot", "after"])
        case["visualChecks"] = dict(statusBarPx=dict(source=1, target=0))
        probe = flow.profile.parent / "probe.py"
        raw = planned.grayscale(1,2,zlib.compress(bytes([0,0,0,255])))
        extra = """
    if source:
        Path("initial.png").write_bytes(RAW)
        Path("final.png").write_bytes(RAW)
    top = int(source)
    response["captureSpace"] = dict(rawViewport=dict(width=1,height=1+top),contentBounds=[0,top,1,1+top],
        source="runtime-window",stable=True,captures={k:hashlib.sha256(Path(response["observations"][k]).read_bytes()).hexdigest()
        for k in ("screenshot","after")})
""".replace("RAW",repr(raw))
        probe.write_text(probe.read_text().replace("print(json.dumps(response))", extra+"print(json.dumps(response))"))
        put(flow.profile,cfg)
        put(flow.cases,[case])
        result = runs.single.x2x.execute(flow.profile, flow.out)
        self.assertEqual(result["status"], "PASS", result)
        task = get(flow.out / "attempt-01/repair-tasks.json")[case["id"]]
        visual, = [r for r in task["repairTargets"] if r["issue"]["channel"] == "visualChecks"]
        self.assertEqual(visual["components"][0]["id"], "title")
        self.assertEqual(task["replayCaseIds"], [case["id"]])
        self.assertEqual(task, get(flow.out / "attempt-02/generate/request.json")["repairTasks"][case["id"]])
        old = dict(status="FAIL", source="src", code="a", files="file", build="old")
        with self.assertRaises(ValueError):
            repair_context.reconcile([case], dict(outcomes={case["id"]:dict(old,status="PASS")}),
                                     {case["id"]:old}, accepted=True)

    def test_session_uses_scoped_adapter_and_preflights_all_operations(self):
        spec = dict(id="case", input={}, actions=["submit"], channels=["tree"],
                    runtimeSession=dict(entry=dict(source="home", target="main"), initialState="ready",
                                        capabilities=["camera"]))
        self.assertTrue({"launch", "reset", "session", "camera", "dispatch", "tree"} <=
                        capability_plan.requirements(spec))
        rule = evidence.session_rule(spec, "source")
        args = dict(case=spec, executionAdapter=dict(adapter="native"), collection=dict(runtimeSession=rule),
                    evidenceContext=evidence.context(spec, "source", "id", "a"*64))
        calls = []

        def hook(role, folder, **request):
            self.assertEqual(request["executionAdapter"], args["executionAdapter"])
            op = request["operation"]
            calls.append(op)
            ctx = request["session"]
            return dict(ctx, operation=op, ok=True, at=len(calls), evidence="observed",
                        environment="runtime", probes=dict.fromkeys(rule["capabilities"], "available"),
                        activeEntry="home", observedState="ready", deployedSha256=ctx["buildSha256"],
                        loadedSha256=ctx["inputSha256"], restoredState="ready", released=True)

        with runtime_session.managed(hook, self.fixture.slice().root, "source", args):
            self.assertEqual(calls, ["open"])
        self.assertEqual(calls, ["open", "close"])

    def test_observed_viewport_cannot_be_replaced_by_recorder_options(self):
        data = events.recording()
        data["observation"]["viewport"] = dict(width=80, height=60)
        data["interactionCoverage"] = dict(viewport=dict(width=40, height=60))
        with self.assertRaisesRegex(ValueError, "viewports differ"):
            event_path.draft(data)

    def test_static_preflight_rejects_out_of_scope_execution_knowledge(self):
        flow, cfg, case = self.fixture.prepare_single(["tree"])
        base = flow.profile.parent
        (base / "rules").write_text("scope")
        cfg["routing"] = dict(
            providers=[dict(id="rules", side="source", kind="local", path="rules", scope=dict(caseIds=["other"]))],
            executionChecks=[dict(id="run", side="source", adapter="runtime", refs=["source:rules"],
                                  required=["run"], command=["{python}", "{base}/probe.py"])])
        put(flow.profile, cfg)
        put(flow.cases, [case])
        with self.assertRaisesRegex(ValueError, "provider scope"):
            runs.single.x2x.read_profile(flow.profile)

    @unittest.skipUnless(checks.Image, "optional Pillow decoder")
    def test_failed_comparator_cannot_erase_independent_component_repair(self):
        flow, cfg, case = self.fixture.prepare_single(["tree", "screenshot", "after"])
        case["visualChecks"] = runs.visual()
        cfg["plugins"]["compare"] = ["{python}", "-c", "print('{}')"]
        put(flow.profile, cfg)
        put(flow.cases, [case])
        result = runs.single.x2x.execute(flow.profile, flow.out)
        self.assertEqual(result["status"], "BLOCKED", result)
        self.assertIn(case["id"], result["eventRepairs"])
        pending = get(flow.out / "recovery.json")["pending"]
        self.assertTrue({"visualChecks", "layoutChecks"} <= {p["channel"] for p in pending})
        task = get(flow.out / "attempt-01/repair-tasks.json")[case["id"]]
        self.assertTrue(any(t["components"] for t in task["repairTargets"]))

    @unittest.skipUnless(checks.Image, "optional Pillow decoder")
    def test_only_pixels_over_threshold_in_same_region_identify_components(self):
        def image(values):
            return planned.grayscale(5, 1, zlib.compress(bytes([0, *values])))
        spec = dict(visualChecks=dict(deltaThreshold=1, regions=[dict(id="roi", bounds=[1,0,5,1])]))
        src = dict(visualChecks=dict(images=dict(screenshot=image([0]*5))), layoutChecks={
            (None, str(i)): dict(visible=[i,0,i+1,1]) for i in range(5)})
        dst = dict(visualChecks=dict(images=dict(screenshot=image([0,255,1,0,255]))))
        full, region = fidelity.compare(spec, src, dst)["visualChecks"]["issues"]
        for issue in (full, region):
            self.assertEqual(issue["sourceComponents"], ["1", "4"])
            self.assertEqual(issue["diffBounds"], [1,0,4,1])
            self.assertEqual(issue["rectFormat"], "xywh")
