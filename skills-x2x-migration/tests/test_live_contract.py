"""Source drift, runtime provenance, business identity and rollback regressions."""
from copy import deepcopy
from pathlib import Path
import json
import tempfile
import unittest

from test_metric_closure import preview, row
import business_collections as business
import execution_receipt as execution
import fidelity_checks as fidelity
import governance as gov
import joint_assessment
import source_reference
import source_sampling
import evidence
import iteration


def case():
    member = [dict(id="open", role="button")]
    return dict(id="search", input={}, actions=[], viewport=dict(width=100, height=100),
                executionChecks=dict(source="left", target="right"),
                visualChecks=dict(maxChangedPixelRatio=0.02, deltaThreshold=8),
                layoutChecks=dict(components=[dict(id="open", source=member, target=member)],
                    collections=[dict(id="results", source="row", target="item", fields=["dial"])]))


def tree(keys, role="row"):
    return dict(children=[dict(id="open", role="button", clickable=True, enabled=True, bounds=[0, 0, 5, 5])] +
                         [dict(role=role, itemKey=k, dial=k) for k in keys])


class Contract(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name).resolve()
        self.spec = case()

    def test_invisible_loss_order_values_and_duplicate(self):
        spec = self.spec
        del spec["visualChecks"], spec["executionChecks"]
        fidelity.validate(spec)
        def observe(side, dom):
            return fidelity.observe(self.root, spec, side, {}, dom, spec["viewport"])
        src = observe("source", tree("abc"))
        for keys, field in [("ab", "missingKeys"), ("cab", "reordered"), ("abcd", "extraKeys")]:
            target = observe("target", tree(keys, "item"))
            result = fidelity.compare(spec, src, target)["layoutChecks"]
            self.assertEqual(result["status"], "FAIL")
            self.assertTrue(joint_assessment.issue("layoutChecks", "IMPLEMENTATION", result["issues"][0])[field])
        changed = tree("abc", "item")
        changed["children"][-1]["dial"] = 1
        result = fidelity.compare(spec, src, observe("target", changed))["layoutChecks"]
        self.assertEqual(result["issues"][0]["changedKeys"], ["c"])
        self.assertEqual(fidelity.compare(spec, src, observe("target", tree("abc", "item")))["layoutChecks"]["status"], "PASS")
        for keys in ("", "abb"):
            with self.assertRaises(ValueError):
                observe("source", tree(keys))
        before = source_reference.snapshot(spec, {}, {}, src)
        after = source_reference.snapshot(spec, {}, {}, observe("source", tree("ab")))
        self.assertIn("collections", source_reference.differences(before, after, None, None))
        reduced = deepcopy(spec)
        del reduced["layoutChecks"]["collections"]
        self.assertFalse(iteration.retains(spec, reduced))

    def test_back_stack_compared_even_when_final_matches(self):
        spec = self.spec
        spec["layoutChecks"]["collections"][0]["timeline"] = True
        with self.assertRaises(ValueError):
            business.validate(spec)
        spec["actionChecks"] = [dict(id="back"), dict(id="exit")]
        business.validate(spec)
        def observe(side, role, values):
            frames = [dict(tree=tree(v, role)) for v in values]
            return business.observe(spec, side, frames[-1]["tree"], dict(actionEvidence=dict(frames=frames)), None)
        source = observe("source", "row", ["ab", "ab", "abc"])
        target = observe("target", "item", ["ab", "abc", "abc"])
        self.assertEqual([d["step"] for d in business.differences(source, target)], ["back"])
        with self.assertRaises(ValueError):
            observe("target", "item", ["ab"])

    def test_source_noise_budget_and_nonvisual_drift(self):
        try:
            from PIL import Image
        except ImportError:
            self.skipTest("Pillow")
        noise = dict(bounds=[90, 0, 100, 10], reason="toolbar motion", maxPixels=1, maxDelta=8)
        self.spec["visualChecks"]["sourceNoise"] = noise
        fidelity.validate(self.spec)
        history = []
        def sample(name, points, changes):
            file = self.root / name
            im = Image.new("RGB", (100,100))
            for point, red in points:
                im.putpixel(point, (red,0,0))
            im.save(file, format="PNG")
            ref = dict(images=dict(screenshot=dict(path=name,sha256=gov.sha(file))),
                       viewport=self.spec["viewport"], visualChecks=self.spec["visualChecks"])
            return source_sampling.compare(history, self.root, ref, changes, {})
        self.assertFalse(sample("a", [], []))
        self.assertEqual(sample("b", [((99,1),8)], ["content","channels"]), ["channels"])
        self.assertFalse(sample("c", [((99,1),6)], ["content"]))
        self.assertTrue(sample("d", [((99,1),9)], ["content"]))
        history.clear()
        sample("e", [], [])
        self.assertTrue(sample("f", [((2,1),1)], ["content"]))
        history.clear()
        sample("g", [], [])
        sample("h", [((99,1),1)], ["content"])
        self.assertTrue(sample("i", [((99,2),1)], ["content"]))
        history.clear()
        self.spec["visualChecks"]["sourceNoise"] = dict(noise, rectFormat="xywh", unit="px", bounds=[90,0,10,10])
        fidelity.validate(self.spec)
        sample("xywh-a", [], [])
        self.spec["viewport"] = [100, 100]
        self.assertFalse(sample("xywh-b", [((99,9),1)], ["content"]))
        self.assertTrue(sample("xywh-c", [((99,10),1)], ["content"]))
        for bad in [dict(bounds=[0,0,100,100]), dict(maxPixels=True), dict(maxDelta=256)]:
            self.spec["visualChecks"]["sourceNoise"] = dict(noise, **bad)
            with self.assertRaises(ValueError):
                fidelity.validate(self.spec)

    def test_live_binding_and_event_order(self):
        spec = self.spec
        execution.validate(spec)
        ctx = evidence.context(spec, "target", "verification", "a"*64)
        image = self.root / "shot"
        image.write_bytes(b"pixels")
        dom = tree("ab")
        original = dict(ctx, runId="current", device="right", installedSha256="a"*64,
                        captures=dict(tree=gov.digest(dom), screenshot=gov.sha(image)),
                        events=[dict(kind="launch", atMs=1), dict(kind="capture", atMs=3)])
        def check(record, extra=None):
            path = self.root / "live"
            path.write_text(json.dumps(record))
            response = dict(observations=dict(tree=dom, screenshot="shot"),
                            executionReceipt=dict(path="live", sha256=gov.sha(path)), **(extra or {}))
            execution.verify(self.root, spec, "target", response, ctx, "current", True, lambda p: None)
        check(original)
        for change in [dict(installedSha256="b"*64), dict(device="left"), dict(runId="old"),
                       dict(events=original["events"][::-1]), dict(captures={}), dict(verificationId="past")]:
            with self.assertRaises(ValueError):
                check(dict(original, **change))
        spec.update(actions=["return"], actionChecks=[dict(id="back")])
        event = dict(kind="action",step="back",atMs=2,actionSha256=gov.digest("return"),treeSha256=gov.digest(dom))
        original["events"].insert(1,event)
        trace = dict(actionEvidence=dict(frames=[{},dict(tree=dom)],steps=[dict(id="back",triggerAt=2)]))
        check(original,trace)
        trace["actionEvidence"]["steps"][0]["triggerAt"] = 2.0
        check(original,trace)
        for index, at in [(0,0),(0,3),(1,2),(1,4),(1,True)]:
            altered = deepcopy(trace)
            altered["actionEvidence"]["frames"][index]["at"] = at
            with self.assertRaisesRegex(ValueError,"capture window"):
                check(original,altered)
        event["step"] = "next"
        with self.assertRaises(ValueError):
            check(original,trace)

    def test_real_edit_preserves_business_recovery(self):
        a,b,c = row("a",2),row("b",3),row("c",1)
        failure = dict(kind="business-collection", id="results", phase="final", channel="layoutChecks",missingKeys=["c"])
        a["differences"] = c["differences"] = [failure]
        a["repairTargets"] = [dict(issue=failure, anchors=[dict(targetRef="list")])]
        for r in (a,b,c):
            r["goals"]["0"].update(id="0",dimension="UI",metric="changedPixelRatio")
            r["spans"] = dict(list=dict(path="view", file=r["build"], snippet=r["code"]))
        preview(None,a)
        second = preview(a,b)
        self.assertTrue(second["attribution"][0]["verified"])
        self.assertEqual([p["build"] for p in second["candidates"]],["b"])
        third = preview(b,c)
        self.assertTrue(third["businessRegression"])
        self.assertEqual(third["decision"],"REGRESSED")
        self.assertNotIn("c",[p["build"] for p in third["candidates"]])

    def test_preflight_blocks_single_noisy_reference(self):
        self.spec["visualChecks"]["sourceNoise"] = dict(bounds=[90,0,100,10], reason="toolbar", maxPixels=8, maxDelta=3)
        self.spec.update(channels=["tree","screenshot","logic"], expected=dict(logic="shown"))
        with self.assertRaisesRegex(ValueError, "three samples"):
            evidence.preflight([self.spec], dict(policy=dict(sourceSamples=2)), self.root, single=True)

    def test_detached_manifest_binds_raw_files(self):
        ctx = evidence.context(self.spec, "source", "verification", "b"*64)
        data = {}
        for name in ("screenshot","tree"):
            file = self.root / name
            file.write_bytes(name.encode())
            data[name] = dict(path=name,sha256=gov.sha(file))
        receipt = dict(ctx, runId="live", device="left", installedSha256=ctx["buildSha256"],
                       events=[dict(kind="launch",atMs=1),dict(kind="capture",atMs=2)],
                       captures={k:v["sha256"] for k,v in data.items()})
        live = self.root / "manifest"
        live.write_text(json.dumps(receipt))
        data["executionReceipt"] = dict(path="manifest",sha256=gov.sha(live))
        seen = set()
        def check():
            execution.verify(self.root, self.spec, "source", data, ctx, "live", False,
                             lambda file: evidence.claim_media(self.root, file, seen))
        check()
        with self.assertRaisesRegex(ValueError,"reused"):
            check()
        seen.clear()
        (self.root/"tree").write_text("different")
        with self.assertRaisesRegex(ValueError,"invalid raw evidence"):
            check()

    def test_unrelated_edit_cannot_claim_business_fix(self):
        a,b = row("a",4),row("b",2)
        for item in (a,b):
            item["goals"]["0"].update(id="0",dimension="UI",metric="changedPixelRatio")
            item["spans"] = dict(list=dict(path="view", file=item["code"], snippet="unchanged"))
        a["repairTargets"] = [dict(issue={},anchors=[dict(targetRef="list")])]
        preview(None,a)
        report = preview(a,b)
        self.assertFalse(report["verifiedEdit"])
        self.assertFalse(report["attribution"][0]["verified"])

    def test_source_recheck_rejects_rewritten_replica_and_widening(self):
        try:
            from PIL import Image
        except ImportError:
            self.skipTest("Pillow")
        noise = dict(bounds=[90, 0, 100, 10], reason="toolbar", maxPixels=2, maxDelta=5)
        self.spec["visualChecks"]["sourceNoise"] = noise
        def sample(name, point=None):
            file = self.root / name
            image = Image.new("RGB", (100,100))
            if point:
                image.putpixel(point, (4,0,0))
            image.save(file,format="PNG")
            return dict(visualChecks=deepcopy(self.spec["visualChecks"]), viewport=self.spec["viewport"],
                        images=dict(screenshot=dict(path=name,sha256=gov.sha(file))))
        a,b = sample("a"),sample("b")
        inside = sample("inside",(93,4))
        outside = sample("outside",(5,4))
        self.assertEqual(source_reference.differences(a,inside,self.root,self.root),[])
        self.assertIn("sourceNoise",source_reference.differences(a,outside,self.root,self.root))
        wide = deepcopy(b)
        wide["visualChecks"]["sourceNoise"]["maxPixels"] += 1
        self.assertIn("sourceNoise",source_reference.differences(a,wide,self.root,self.root))
        history = []
        source_sampling.compare(history,self.root,a,[],{})
        with self.assertRaisesRegex(ValueError,"sampling basis"):
            source_sampling.compare(history,self.root,wide,[],{})
        (self.root/"a").write_bytes(b"replaced")
        with self.assertRaisesRegex(ValueError,"changed source replica"):
            source_sampling.compare(history,self.root,b,[],{})

    def test_collection_container_separates_sibling_lists(self):
        rule = self.spec["layoutChecks"]["collections"][0]
        rule["containers"] = dict(source="list",target="results")
        fidelity.validate(self.spec)
        def read(side, scopes):
            dom = dict(children=[dict(tree(keys,rule[side]),id=key) for key,keys in scopes])
            return business.observe(self.spec,side,dom,{},None)
        source = read("source",[("list","abc"),("footer","abc")])
        target = read("target",[("results","ab"),("other","c")])
        self.assertEqual(list(business.differences(source,target))[0]["missingKeys"],["c"])
        with self.assertRaisesRegex(ValueError,"ambiguous collection container"):
            read("target",[("results","ab"),("results","c")])
        before = deepcopy(self.spec)
        del rule["containers"]
        self.assertFalse(iteration.retains(before,self.spec))

    def test_different_missing_identity_is_not_progress(self):
        a,b = row("first",7),row("second",2)
        for r,key in [(a,"x"),(b,"y")]:
            r["differences"]=[dict(kind="business-collection", channel="layoutChecks", id="results",
                                   phase="step:back",missingKeys=[key])]
        preview(None,a)
        report = preview(a,b)
        self.assertEqual(report["decision"],"REGRESSED")
        self.assertEqual(report["newFailures"],["layoutChecks"])
        self.assertNotIn("candidate",report)
        self.assertEqual([item["build"] for item in report["candidates"]],["first"])
