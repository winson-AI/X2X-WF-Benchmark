"""Exercise formal comparison and replay with independent visual and layout checks."""
import json
import unittest

import test_action_evidence as actions
import test_fidelity_checks as checks
import test_planned_observations as planned
import test_run_evidence as single
from test_detached import get, put, sha

import delivery_review
import evidence
import scenario_retrospect


COLLECT = """
    assert not {"visualChecks", "layoutChecks"}.intersection(request["case"])
    assert "regions" not in request["collection"]
    ctx = request["evidenceContext"]
    response.update(ctx, runId=side + ctx["verificationId"], viewport=dict(width=1, height=1), stable=True)
    response["observations"].update(
        tree=dict(id="result", role="text", bounds=[0, 0, 1, 1], selected=bool(original)),
        screenshot="initial.png", after="final.png")
    Path("initial.png").write_bytes(WHITE)
    Path("final.png").write_bytes(BLACK if original else WHITE)
print(json.dumps(response))
"""


def layout():
    node = dict(id="result", role="text")
    return dict(components=[dict(id="title", source=[node], target=[node])])


def visual():
    return dict(regions=[dict(id="title", bounds=[0, 0, 1, 1])])


class FidelityRun(unittest.TestCase):
    def test_unbound_fidelity_receipt_must_echo_the_execution_context(self):
        spec = dict(id="example", input={}, actions=[], layoutChecks=layout())
        ctx = evidence.context(spec, "source", "token", "a" * 64)
        row = dict(ctx, id=spec["id"], runId="run", consumedInput={}, actions=[])
        for key in ctx:
            broken = dict(row)
            del broken[key]
            with self.subTest(key=key), self.assertRaisesRegex(ValueError, "mismatched visual or layout"):
                evidence.prepare_observation(None, spec, "source", broken, set(), folder="case", ctx=ctx)

    def prepare_single(self, keys):
        flow = single.RunEvidence()
        self.addCleanup(flow.doCleanups)
        flow.setUp()
        probe = single.PROBE.split('    if mode.startswith("tree-")')[0] + COLLECT
        constants = f"WHITE = {planned.pixel(255)!r}\nBLACK = {planned.pixel(0)!r}\n"
        (flow.profile.parent / "probe.py").write_text(constants + probe)
        cfg = get(flow.profile)
        case = get(flow.cases)[0]
        case["layoutChecks"] = layout()
        case["channels"].extend(keys)
        cfg["policy"]["viewport"] = dict(width=1, height=1)
        for side in ("source", "target"):
            cfg[side]["capabilities"].extend(keys)
            for stage in ("build", "observe"):
                name = side + "." + stage
                cfg["plugins"][name] = ["{python}", "{base}/probe.py", "inspect", *cfg["plugins"][name]]
        return flow, cfg, case

    def test_plain_screenshot_requires_decodable_full_viewport_before_generation(self):
        for image in (planned.pixel(1)[:8], planned.pixel(1)[:-8], planned.pixel(1)):
            with self.subTest(size=len(image)):
                flow, cfg, case = self.prepare_single(["screenshot"])
                del case["layoutChecks"]
                adapter = flow.profile.parent / "probe.py"
                adapter.write_text(single.PROBE.split('    if mode.startswith("tree-")')[0] +
                                   f'    Path("shot.png").write_bytes({image!r})\n'
                                   '    response["observations"]["screenshot"] = "shot.png"\n'
                                   'print(json.dumps(response))\n')
                if image == planned.pixel(1):
                    cfg["policy"]["viewport"]["width"] = 2
                put(flow.profile, cfg)
                put(flow.cases, [case])
                result = single.x2x.execute(flow.profile, flow.out)
                self.assertEqual(result["status"], "BLOCKED", result)
                self.assertRegex(result["reason"], "screenshot|visual frame")
                self.assertFalse((flow.out / "attempt-01").exists())

    def test_unavailable_execution_probe_blocks_before_source_or_generation(self):
        flow, cfg, case = self.prepare_single(["tree"])
        check = flow.profile.parent / "ready.py"
        check.write_text("import json,sys; r=json.load(sys.stdin); print(json.dumps(dict(r, ok=True, available=[])))")
        cfg.setdefault("routing", {})["executionChecks"] = [
            dict(id="ready", side="source", required=["capture"], command=["{python}", "{base}/ready.py"])]
        put(flow.profile, cfg)
        put(flow.cases, [case])
        result = single.x2x.execute(flow.profile, flow.out)
        self.assertEqual(result["status"], "BLOCKED")
        self.assertIn("unavailable execution", result["reason"])
        self.assertFalse((flow.out / "source").exists())
        self.assertTrue(get(flow.out / "preflight.json")["executionChecks"])

    def test_side_specific_dom_knowledge_in_actual_observation_hooks(self):
        for echo in (True, False):
            flow, cfg, case = self.prepare_single(["tree"])
            providers, bindings = [], {}
            for side in ("source", "target"):
                guide = flow.profile.parent / (side + "-dom.md")
                guide.write_text(side + " capture guide")
                providers.append(dict(id=side, side=side, kind="local", path=guide.name,
                                      stages=["verification"]))
                bindings[side] = dict(adapter=side + "-tree", refs=[side + ":" + side])
            cfg.setdefault("routing", {}).update(providers=providers, domKnowledge=bindings)
            probe = flow.profile.parent / "probe.py"
            extra = """
    guidance = request["domKnowledge"]
    assert guidance["adapter"] == side + "-tree"
    doc, = guidance["documents"]
    assert Path(doc["path"]).read_text() == side + " capture guide"
"""
            if echo:
                extra += '    response["domKnowledgeSha256"] = guidance["sha256"]\n'
            probe.write_text(probe.read_text().replace('print(json.dumps(response))',
                                                        extra + 'print(json.dumps(response))'))
            put(flow.profile, cfg)
            put(flow.cases, [case])
            result = single.x2x.execute(flow.profile, flow.out)
            self.assertEqual(result["status"], "PASS" if echo else "BLOCKED", result)
            if not echo:
                self.assertIn("DOM knowledge", result["reason"])

    def test_single_capture_contract_and_tree_only_planning(self):
        flow, cfg, case = self.prepare_single(["tree"])
        del case["layoutChecks"]
        guide = flow.profile.parent / "tree.md"
        guide.write_text("export semantic nodes")
        cfg.setdefault("routing", {}).update(
            providers=[dict(id="tree", side="source", kind="local", path=guide.name, stages=["verification"])],
            domKnowledge=dict(source=dict(adapter="tree", refs=["source:tree"], capabilities=["bounds", "state"])))
        probe = flow.profile.parent / "probe.py"
        extra = """
    if side == "source":
        import hashlib
        tree = json.dumps(response["observations"]["tree"], sort_keys=True, separators=(",", ":"))
        response["domKnowledgeSha256"] = request["domKnowledge"]["sha256"]
        response["domCapture"] = dict(adapter="tree", observed=["bounds","state"], coverage="complete",
                                      unavailable=[], limitations=[], treeDigests=[hashlib.sha256(tree.encode()).hexdigest()])
"""
        script = probe.read_text().replace('request["evidenceContext"]', 'request.get("evidenceContext", {})')
        script = script.replace('ctx["verificationId"]', 'ctx.get("verificationId", "run")')
        script = script.replace('request["collection"]', 'request.get("collection", {})')
        probe.write_text(script.replace('print(json.dumps(response))', extra + 'print(json.dumps(response))'))
        put(flow.profile, cfg)
        put(flow.cases, [case])
        result = single.x2x.execute(flow.profile, flow.out)
        self.assertEqual(result["status"], "PASS", result)
        candidate, = result["runtimeReview"]
        self.assertEqual(candidate["reason"], "unmapped-dom")
        self.assertTrue(any(candidate["id"] in path.read_text() for path in flow.out.rglob("tasks.md")))

    def test_approved_knowledge_extension_replays_the_frozen_source(self):
        import assessment
        import governance as gov
        flow, cfg, case = self.prepare_single(["tree"])
        root = flow.profile.parent
        for name in ("first", "extra"):
            (root / name).write_text(name)
        providers = [dict(id=name, side="source", kind="local", path=name) for name in ("first", "extra")]
        rule = dict(adapter="native", refs=["source:first"])
        cfg.setdefault("routing", {}).update(providers=providers, domKnowledge=dict(source=rule))
        probe = root / "probe.py"
        extra = """
    if side == "source":
        response["domKnowledgeSha256"] = request["domKnowledge"]["sha256"]
"""
        probe.write_text(probe.read_text().replace("print(json.dumps(response))", extra+"print(json.dumps(response))"))
        put(flow.profile, cfg)
        put(flow.cases, [case])
        self.assertEqual(single.x2x.execute(flow.profile, flow.out)["status"], "PASS")
        prior = assessment.run(flow.out)
        path = root / "assessment.json"
        put(path, prior)
        rule["refs"].append("source:extra")
        updated = root / "updated.json"
        put(updated, cfg)
        child = flow.out.parent / "updated"
        with self.assertRaisesRegex(ValueError, "supplement approval"):
            single.x2x.execute(updated, child, from_assessment=path)
        before = get(flow.out / "route.json")["domKnowledge"]
        after = single.x2x.read_profile(updated)[0]["_route"]["domKnowledge"]
        cfg["routing"]["knowledgeSupplement"] = dict(before=gov.digest(before), after=gov.digest(after),
                                                     reason="complete capture instructions")
        put(updated, cfg)
        result = single.x2x.execute(updated, child, from_assessment=path)
        self.assertEqual(result["status"], "PASS", result)
        self.assertEqual(get(child / "iteration.json")["knowledgeSupplement"]["affected"], {case["id"]: ["source"]})
        self.assertEqual(get(flow.out / "route.json")["domKnowledge"], before)

    def test_unchecked_source_fee_survives_a_passing_layout_and_blocks_delivery(self):
        import assessment
        flow, cfg, case = self.prepare_single(["tree"])
        adapter = flow.profile.parent / "probe.py"
        adapter.write_text(adapter.read_text().replace("selected=bool(original)",
            "selected=bool(original),children=[dict(id='fee',role='text',text='private-fee',bounds=[0,0,1,1])]"))
        put(flow.profile, cfg)
        put(flow.cases, [case])
        result = single.x2x.execute(flow.profile, flow.out)
        self.assertEqual(result["status"], "PASS", result)
        candidate, = result["runtimeReview"]
        self.assertEqual(candidate["reason"], "unmapped-dom")
        self.assertNotIn("private-fee", json.dumps(get(flow.out / "baseline/dom-inventory.json")))
        report = assessment.run(flow.out)
        self.assertIn("runtime-coverage", report["projectDelivery"]["reasons"])
        self.assertEqual(report["scope"]["reviewCandidates"][0]["remediation"], "REVIEW_TEST")

    def test_capture_contract_checks_every_frame_and_actual_capabilities(self):
        import dom_knowledge as dom
        import governance as gov
        caps = ["hierarchy", "bounds", "stableIdentity", "state", "text", "interaction", "dynamicFrames"]
        binding = dict(adapter="probe", capabilities=caps)
        spec = dict(actionChecks=[dict(id="buy")], channels=["tree"])
        node = dict(id="btn", role="button", bounds=[0, 0, 1, 1], clickable=True, enabled=True, label="pay")
        def verify(first, last, **changes):
            receipt = dict(adapter="probe", observed=caps, coverage="complete", unavailable=[], limitations=[],
                           treeDigests=list(map(gov.digest, [first, last])))
            receipt.update(changes)
            row = dict(actionEvidence=dict(frames=[dict(tree=first), dict(tree=last)]), domCapture=receipt)
            dom.verify_capture(binding, spec, row, last, None)
        verify(node, node)
        for patch in (dict(blocked=True), dict(adapter="other"), dict(coverage="partial"), dict(unavailable=["text"]),
                      dict(observed=["bounds"]), dict(treeDigests=["wrong"]), dict(limitations=["surface"])):
            with self.assertRaises(ValueError):
                verify(node, node, **patch)
        for invalid in (dict(node, bounds=None), dict(node, id=""), dict(node, opaque=True),
                        dict(node, children=[node]), dict(node, label=""), dict(node, clickable=False)):
            with self.assertRaises(ValueError):
                verify(invalid, invalid)

    def test_implicit_slice_trees_and_actual_receipt_claims(self):
        import dom_knowledge as dom
        import governance as gov
        binding = dict(adapter="probe", documents=[], capabilities=["hierarchy"])
        route = dict(domKnowledge=dict(source=binding))
        for spec in (dict(layoutChecks=layout()), dict(interactionCoverage={}),
                     dict(behaviorEvidence=dict(capture=True)), dict(fieldChecks={})):
            self.assertEqual(dom.select(route, spec), route["domKnowledge"])
        first, last = dict(role="button"), dict(role="text")
        def verify(trees, observed, **kwargs):
            row = dict(domCapture=dict(adapter="probe", coverage="complete", limitations=[], unavailable=[],
                                       observed=observed, treeDigests=list(map(gov.digest, trees))))
            dom.verify_capture(binding, {}, row, trees[-1], None, **kwargs)
        verify([first, last], ["hierarchy"], before=first)
        with self.assertRaisesRegex(ValueError, "tree receipts"):
            verify([last], ["hierarchy"], before=first)
        with self.assertRaisesRegex(ValueError, "surface"):
            verify([{}], ["hierarchy"])
        for capability in ("stableIdentity", "bounds", "interaction", "state", "dynamicFrames", "text"):
            with self.subTest(capability=capability), self.assertRaises(ValueError):
                verify([last], ["hierarchy", capability])

    def test_paired_slice_knowledge_is_bound_by_side(self):
        import dom_knowledge
        flow = self.slice()
        flow.spec["channels"].append("tree")
        flow.spec["layoutChecks"] = layout()
        docs, selection = [], {}
        for side, row in flow.pair.items():
            file = flow.root / (side + ".md")
            file.write_text("capture on " + side)
            docs.append(dict(id="tree", path=str(file), sha256=sha(file), stages=["verification"], side=side))
            selection[side] = dict(adapter=side, refs=[side + ":tree"])
            row["tree"] = flow.store(side, dict(id="result", role="text", bounds=[0,0,4,4]))
        guidance = dom_knowledge.resolve(selection, docs, dict(source={}, target={}))
        plan = dict(paths=[flow.spec], planning=dict(domKnowledge=guidance))
        injected = evidence._dom_request(plan, flow.spec)["domKnowledge"]
        def verdict():
            return evidence.evaluate(flow.root, plan, flow.check, "v", {"path":flow.pair}, set())["path"]
        for side, row in flow.pair.items():
            row["domKnowledgeSha256"] = injected[side]["sha256"]
        self.assertIsNone(verdict()["route"])
        selection["target"]["capabilities"] = ["bounds"]
        strict = dom_knowledge.resolve(selection, docs, dict(source={}, target={}))
        plan["planning"]["domKnowledge"] = strict
        self.assertNotEqual(strict["target"]["sha256"], injected["target"]["sha256"])
        target = flow.pair["target"]
        target["domKnowledgeSha256"] = strict["target"]["sha256"]
        self.assertEqual(verdict()["route"], "TEST")
        import governance as gov
        tree = dict(id="result", role="text", bounds=[0, 0, 4, 4])
        target["domCapture"] = dict(adapter="target", coverage="complete", unavailable=[], limitations=[],
                                    observed=["bounds"], treeDigests=[gov.digest(tree)])
        self.assertIsNone(verdict()["route"])
        flow.pair["target"]["domKnowledgeSha256"] = injected["source"]["sha256"]
        self.assertEqual(verdict()["route"], "TEST")

    def test_slice_missing_transient_text_is_detected_after_final_tree_recovers(self):
        flow = self.slice()
        plan = actions.scenario()
        state = dict(id="state", role="text")
        popup = dict(id="notice", role="text")
        flow.spec.update(actions=plan["actions"], actionChecks=plan["actionChecks"],
            layoutChecks=dict(components=[dict(id="state", source=[state], target=[state])],
                              transitions=[dict(id="notice", source=[popup], target=[popup])]))
        flow.spec["channels"].append("tree")
        evidence.require_ready([flow.spec])
        for side, row in flow.pair.items():
            row["actions"] = plan["actions"]
            ctx = evidence.context(flow.spec, side, "v", row["build"]["sha256"])
            states = actions.states("-btn" if side == "target" else "")
            for tree in states:
                tree["children"][1].update(role="text", bounds=[0,0,5,5])
            if side == "source":
                states[1]["children"].append(dict(popup, bounds=[0,5,5,10]))
            row["actionEvidence"] = actions.receipt(ctx, side, actions.ae.request(plan, side), states)
            row["tree"] = flow.store(side + "-tree", states[-1])
        result = flow.route("IMPLEMENTATION")["results"]["layoutChecks"]
        self.assertEqual(result["issues"], [dict(component="notice", kind="visibility", phase="transition", step="open")])

    def test_single_layout_cannot_override_policy_viewport_without_a_screenshot(self):
        flow, cfg, case = self.prepare_single(["tree"])
        cfg["policy"]["viewport"]["width"] = 2
        put(flow.profile, cfg)
        put(flow.cases, [case])
        result = single.x2x.execute(flow.profile, flow.out)
        self.assertEqual(result["status"], "BLOCKED", result)
        self.assertIn("viewport", result["reason"])
        self.assertFalse((flow.out / "attempt-01").exists())

    @unittest.skipUnless(checks.Image, "optional Pillow decoder")
    def test_single_media_pass_does_not_erase_frame_or_component_failure(self):
        flow, cfg, case = self.prepare_single(["tree", "screenshot", "after"])
        case["visualChecks"] = visual()
        decisions = [dict(id=case["id"], channel=k, status="PASS", evidence="media probe")
                     for k in ("screenshot", "after")]
        comparison = dict(ok=True, comparable=True, evidence="media", decisions=decisions)
        cfg["plugins"]["compare"] = ["{python}", "-c", """
import json,sys
req=json.load(sys.stdin)
print(json.dumps(dict(json.loads(sys.argv[1]),verificationId=req["verificationId"],captures=req["captures"])))
""", json.dumps(comparison)]
        put(flow.profile, cfg)
        put(flow.cases, [case])
        result = single.x2x.execute(flow.profile, flow.out)
        self.assertEqual(result["status"], "PASS", result)
        self.assertEqual(result["attempts"], 2)
        first, second = flow.out / "attempt-01", flow.out / "attempt-02"
        gaps = {g["channel"]: g for g in get(first / "gaps.json")}
        self.assertEqual(set(gaps), {"tree", "visualChecks", "layoutChecks"})
        self.assertEqual(gaps["visualChecks"]["actual"][0]["frame"], "after")
        self.assertEqual(gaps["layoutChecks"]["actual"][0]["kind"], "state")
        self.assertEqual(gaps["visualChecks"]["source"], case["anchor"])
        self.assertFalse((first / "audit").exists())
        for key in ("visualChecks", "layoutChecks"):
            self.assertEqual(get(second / "target/verification/CASE-1" / (key + ".json"))["status"], "PASS")
        self.assertEqual(delivery_review.run_report(flow.out)["evidenceStatus"], "CURRENT")

    def slice(self):
        flow = planned.PlannedObservations()
        self.addCleanup(flow.doCleanups)
        flow.setUp()
        for side, row in flow.pair.items():
            row["build"] = flow.store(side + "-build", {"app": side})
        return flow

    def test_slice_layout_equivalence_never_relaxes_a_declared_tree_channel(self):
        flow = self.slice()
        flow.spec["channels"].append("tree")
        flow.spec["layoutChecks"] = layout()
        flow.spec["layoutChecks"]["components"][0]["target"] = [dict(id="label", role="heading")]
        evidence.require_ready([flow.spec])
        for side, row in flow.pair.items():
            node = flow.spec["layoutChecks"]["components"][0][side][0]
            row["tree"] = flow.store(side, dict(node, bounds=[0, 0, 4, 4]))
        results = flow.route("IMPLEMENTATION")["results"]
        self.assertEqual(results["layoutChecks"]["status"], "PASS")
        self.assertEqual(results["targetChannels"]["issues"][0]["channel"], "tree")

    def test_slice_layout_requires_compatible_viewports_without_a_screenshot(self):
        flow = self.slice()
        flow.spec["channels"].append("tree")
        flow.spec["layoutChecks"] = layout()
        evidence.require_ready([flow.spec])
        for side, row in flow.pair.items():
            row["tree"] = flow.store(side, dict(id="result", role="text", bounds=[0, 0, 4, 4]))
            row["viewport"] = dict(width=5, height=5)
        flow.route(None)
        flow.pair["target"]["viewport"]["width"] = 6
        flow.route("TEST")
        flow.spec["viewport"] = dict(width=5, height=5)
        flow.route("TEST")
        flow.pair["target"]["viewport"]["width"] = 5
        flow.route(None)

    @unittest.skipUnless(checks.Image, "optional Pillow decoder")
    def test_slice_transient_frame_recomputed_and_retained_for_independent_review(self):
        flow = self.slice()
        plan = actions.scenario()
        flow.spec.update(actions=plan["actions"], actionChecks=plan["actionChecks"],
                         visualChecks=dict(visual(), frames=[dict(id="notice", step="open", offsetMs=2)]))
        keys = ["video", "screenshot", "after"]
        captures = flow.captures(*keys)
        evidence.require_ready([flow.spec])
        decisions = [dict(id="path", channel=k, status="PASS", evidence="compared") for k in keys]
        decisions[0]["videoProbes"] = planned.video_probes(captures)

        def compare():
            for side, row in flow.pair.items():
                image = row["visualFrames"][0]["image"]
                decisions[0]["videoProbes"][side]["frames"][0]["sha256"] = image["sha256"]
            flow.pair["target"]["mediaComparison"] = flow.store("comparison", dict(
                verificationId="v", comparable=True, captures=captures, decisions=decisions, evidence="review"))

        for side, row in flow.pair.items():
            row["actions"] = plan["actions"]
            ctx = evidence.context(flow.spec, side, "v", row["build"]["sha256"])
            states = actions.states("-btn" if side == "target" else "")
            record = actions.receipt(ctx, side, actions.ae.request(plan, side), states)
            for index, frame in enumerate(record["frames"]):
                frame["at"] = 10 * index
            for index, step in enumerate(record["steps"]):
                step["triggerAt"] = 10 * index + 4
            row["actionEvidence"] = record
            image = flow.root / (side + "-frame.png")
            image.write_bytes(planned.pixel(255 if side == "target" else 0))
            row["visualFrames"] = [dict(id="notice", step="open", triggerId=record["steps"][0]["triggerId"],
                                        at=6, runId=side, verificationId="v", videoSha256=row["video"]["sha256"],
                                        image=dict(path=image.name, sha256=sha(image)))]
        compare()
        first = flow.route("IMPLEMENTATION")["results"]
        self.assertEqual(first["targetMedia"]["status"], "PASS")
        self.assertEqual(first["visualChecks"]["issues"][0]["step"], "open")
        target = flow.pair["target"]["visualFrames"][0]
        target["at"] = 7
        flow.route("TEST")
        target["at"] = 6
        image = flow.root / target["image"]["path"]
        image.write_bytes(planned.pixel(0))
        flow.route("TEST")
        target["image"]["sha256"] = sha(image)
        self.assertEqual(flow.route("TEST")["missingChannels"], ["targetMedia"])
        compare()
        flow.route(None)
        log = flow.store("check", {"checked": True})
        raw = flow.store("observations", {"path": flow.pair})
        flow.store("check.receipt.json", dict(observations=raw))
        check = dict(logPath=log["path"], logSha256=log["sha256"])
        refs, _, oracle = scenario_retrospect._measure(flow.root, check, flow.spec, {})
        self.assertIn("source-frame.png", refs)
        self.assertEqual(refs["target-frame.png"], sha(image))
        self.assertTrue(oracle)
        source = flow.pair["source"]["visualFrames"][0]["image"]
        image = flow.root / source["path"]
        image.write_bytes(planned.pixel(255))
        source["sha256"] = sha(image)
        raw = flow.store("observations", {"path": flow.pair})
        flow.store("check.receipt.json", dict(observations=raw))
        _, _, changed = scenario_retrospect._measure(flow.root, check, flow.spec, {})
        self.assertNotEqual(oracle, changed)
