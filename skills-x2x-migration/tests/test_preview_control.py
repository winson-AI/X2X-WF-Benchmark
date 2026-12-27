import json
from pathlib import Path
import tempfile
import unittest

from test_live_contract import case
import evidence
import governance as gov
import live_capture as live
import preview_control as pc


class LivePreview(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.c = case()
        self.c["liveExecution"] = dict(minFrames=2, maxFrames=5, quietMs=10, maxSkewMs=2,
            timeoutMs=80, ready=dict(source="a", target="b"), dispatch=dict(source=[], target=[]))
        self.rule = dict(caseId="search", goalId="ui", file="view", before="12", after="14")
        self.c["acceptanceGoals"] = [dict(id="ui",dimension="UI")]
        self.policy = dict(traceBuilds=["target"], metricRepairs=[self.rule])

    def file(self, name, content):
        file = self.root / name
        file.write_text(content)
        return dict(path=name, sha256=gov.sha(file))

    def test_only_terminal_run_counts(self):
        live.validate(self.c)
        rule = evidence.request(self.c, "source")["liveExecution"]
        w = live.Window(rule, 0)
        tree = dict(id="a")
        for i, pixel, ok in [(1,"x",False),(11,"x",True),(21,"y",False),(31,"y",True)]:
            self.assertEqual(w.add(i,i,tree,pixel), ok)
        self.assertFalse(w.add(41,42,dict(tree, hidden=True),"y"))
        with self.assertRaises(ValueError):
            w.add(51,51,tree,"y")

    def test_limits(self):
        for t, u in [(0,0),(1,4),(79,81),(True,2)]:
            with self.assertRaises(ValueError):
                live.Window(live.request(self.c,"target"),0).add(t,u,dict(id="b"),"x")
        self.c["liveExecution"]["quietMs"] = True
        with self.assertRaises(ValueError):
            live.validate(self.c)

    def test_dispatch_guard(self):
        calls = []
        check = dict(required=[], forbidden=[], command=dict(receiver=dict(id="a"), action=dict(type="click")))
        with self.assertRaises(ValueError):
            live.dispatch(check, dict(id="b"), None, calls.append)
        self.assertFalse(calls)
        live.dispatch(check, dict(id="a",clickable=True), None, calls.append)
        self.assertEqual(calls,[check["command"]])

    def test_dispatch_device(self):
        self.c["liveExecution"]["dispatch"]["source"] = ["tap"]
        record = dict(runId="r", device="left",events=[{},dict(atMs=4,step="open",
                      dispatch=self.file("op",json.dumps(dict(device="right")))),{}])
        row = dict(actionEvidence=dict(steps=[dict(command=dict(type="click"))]))
        with self.assertRaisesRegex(ValueError,"physical action"):
            live.verify(self.root,self.c,"source",record,row,{},True,lambda p: None)

    def test_provenance(self):
        request = dict(verificationId="x",inputs={"a":"b"})
        proof = dict(request=request,variant="test",application="app",command="build",toolchain="kit",
                     artifact=self.file("app","binary"),log=self.file("log","success"))
        response = dict(buildProof=proof,buildSha256=proof["artifact"]["sha256"])
        deploy = pc.build(self.root,request,response)
        with self.assertRaises(ValueError):
            pc.build(self.root,dict(request,verificationId="y"),response)
        detail = dict(request=deploy,installedSha256=deploy["buildSha256"],foreground="app",log=proof["log"])
        pc.deployed(self.root,deploy,dict(deployment=detail))
        for k in ("installedSha256","foreground","request"):
            with self.assertRaises(ValueError):
                pc.deployed(self.root,deploy,dict(deployment=dict(detail,**{k:"other"})))
        self.file("app","stale")
        with self.assertRaises(ValueError):
            pc.build(self.root,request,response)

    def test_scoped_repair(self):
        pc.validate(self.policy,[self.c],"cli")
        used = set()
        goal = dict(status="PASS",value=8,threshold=2)
        task = dict(goals=dict(ui=goal),targetFiles={},observations=dict(target=dict(buildSha256="old")))
        def edit():
            return pc.repair(self.root,[self.rule],dict(search=task),used)
        self.assertIsNone(edit())
        goal["status"] = "FAIL"
        for content in ("12 12","12"):
            task["targetFiles"]["view"] = self.file("view",content)["sha256"]
            if content == "12":
                self.file("view","changed")
            with self.assertRaises(ValueError):
                edit()
        self.file("view","12")
        change = edit()
        self.assertEqual((self.root/"view").read_text(),"14")
        self.assertIsNone(edit())
        reports = dict(search=dict(ui=dict(status="PASS",value=1,threshold=2)))
        with self.assertRaises(ValueError):
            pc.feedback(change,reports,"old")
        self.assertEqual(pc.feedback(change,reports,"new")["improvement"],7)
        self.assertTrue(pc.regressions([dict(outcomes=dict(search=dict(goals=reports["search"])))],{}))

    def test_require_trace_and_goal(self):
        for policy in [dict(self.policy,traceBuilds=[]),
                       dict(self.policy,metricRepairs=[dict(self.rule,goalId="missing")])]:
            with self.assertRaises(ValueError):
                pc.validate(policy,[self.c],"cli")

    def test_receipt_pins_final_image_and_tree(self):
        try:
            from PIL import Image
        except ImportError:
            self.skipTest("Pillow")
        import execution_receipt
        c = self.c
        c["visualChecks"]["statusBarPx"] = dict(source=1,target=1)
        ctx = evidence.context(c,"source","token","a"*64)
        tree = dict(id="a")
        samples = []
        for t in [2,12]:
            path = self.root / str(t)
            image = Image.new("RGB",(100,101))
            image.putpixel((0,0),(t,0,0))
            image.save(path,format="PNG")
            samples.append(dict(tree=tree,atMs=t,treeAtMs=t+1,image=dict(path=path.name,sha256=gov.sha(path))))
        shot = self.root / "screen"
        shot.write_bytes(path.read_bytes())
        record = dict(ctx,runId="run",device="left",installedSha256=ctx["buildSha256"],
                      events=[dict(kind="launch",atMs=1),dict(kind="capture",atMs=13)],
                      window=samples,captures=dict(tree=gov.digest(tree),screenshot=gov.sha(shot)))

        def check():
            row = dict(observations=dict(tree=tree,screenshot="screen"),
                       executionReceipt=self.file("record",json.dumps(record)))
            execution_receipt.verify(self.root,c,"source",row,ctx,"run",True,lambda p: None)
        check()
        samples[0]["tree"] = dict(id="a", text="moving")
        with self.assertRaisesRegex(ValueError, "incomplete live window"):
            check()
        c["liveExecution"]["maxFrames"] = 2
        with self.assertRaises(live.Unsettled) as error:
            check()
        self.assertEqual(error.exception.details["changes"]["structure"], 1)
        samples[0]["tree"] = tree
        samples[-1]["image"] = samples[0]["image"]
        with self.assertRaisesRegex(ValueError,"final capture"):
            check()
        samples[-1]["tree"] = dict(id="a",value="changed")
        with self.assertRaises(ValueError):
            check()

    def test_bound_window_distinguishes_source_motion_from_incomplete_collection(self):
        rule = live.request(self.c, "source")
        window = live.Window(rule, 0)
        self.assertFalse(window.add(1, 2, dict(id="a"), "one"))
        self.assertFalse(window.add(4, 5, dict(id="a"), "two"))
        self.assertFalse(window.add(7, 8, dict(id="a", text="changed"), "two"))
        self.assertFalse(window.add(10, 11, dict(id="other"), "two"))
        self.assertFalse(window.add(13, 14, dict(id="a"), "three"))
        problem = live.Unsettled("source", window)
        self.assertEqual(problem.details, dict(samples=5, consecutive=1,
                         changes=dict(readiness=1, pixels=1, structure=1, noiseBudget=0)))
        self.assertEqual(evidence.blocked_route(problem), "SOURCE")
        self.assertEqual(evidence.blocked_route(live.Unsettled("target", window)), "TEST")
        self.assertEqual(evidence.blocked_route(ValueError(str(problem))), "TEST")

    def test_source_window_noise_is_pairwise_and_local(self):
        try:
            from PIL import Image
        except ImportError:
            self.skipTest("Pillow")
        from io import BytesIO
        self.c["visualChecks"]["sourceNoise"] = dict(bounds=[0,0,2,1],maxPixels=1,maxDelta=8,reason="clock")
        self.c["liveExecution"]["minFrames"] = 3
        source = live.Window(live.request(self.c,"source"),0,self.c["viewport"])
        target = live.Window(live.request(self.c,"target"),0,self.c["viewport"])
        def add(w,t,value,x=0):
            im = Image.new("RGB",(100,100))
            im.putpixel((x,0),(value,0,0))
            buf = BytesIO()
            im.save(buf,format="PNG")
            return w.add_image(t,t,dict(id=w.rule["ready"]),buf.getvalue(),None)
        for w in (source,target):
            self.assertFalse(add(w,1,0))
            self.assertFalse(add(w,11,7))
            self.assertFalse(add(w,21,10))
            self.assertEqual(add(w,31,9), w is source)
            self.assertFalse(add(w,41,1,2))

    def test_both_clocks_must_settle(self):
        rule = dict(live.request(self.c, "source"), quietMs=20, maxSkewMs=19)
        w = live.Window(rule, 0)
        self.assertFalse(w.add(1, 19, dict(id="a"), "x"))
        self.assertFalse(w.add(21, 22, dict(id="a"), "x"))
        self.assertTrue(w.add(41, 42, dict(id="a"), "x"))

    def test_driver_cannot_mutate_frozen_command(self):
        check = dict(required=[], forbidden=[], command=dict(receiver=dict(id="a"), action=dict(type="click")))
        live.dispatch(check, dict(id="a", clickable=True), None, lambda c: c["receiver"].clear())
        self.assertEqual(check["command"]["receiver"], {"id":"a"})

    def test_traced_build_identity_and_controller_artifacts(self):
        req = dict(verificationId="one", inputs={"view":"a"})
        proof = dict(request=req, variant="release", application="app", command="build", toolchain="kit",
                     artifact=self.file("bin","app"), log=self.file("log","built"))
        response = dict(buildProof=proof, buildSha256=proof["artifact"]["sha256"])
        stamp = pc.build(self.root, req, response)
        for field in ("application","variant","toolchain","command"):
            with self.assertRaisesRegex(ValueError, "conditions"):
                pc.build(self.root, req, dict(response, buildProof=dict(proof, **{field:"other"})), stamp)
        proof["log"] = self.file("request.json","not a log")
        with self.assertRaisesRegex(ValueError,"controller file"):
            pc.build(self.root, req, response)

    def test_invalid_and_duplicate_rules(self):
        for rules in ([self.rule,self.rule],[dict(self.rule,file="../file")],[dict(self.rule,file="/outside")]):
            with self.assertRaises(ValueError):
                pc.validate(dict(self.policy,metricRepairs=rules),[self.c],"cli")

    def test_feedback_requires_comparable_complete_samples(self):
        goal = dict(status="FAIL",value=.3,threshold=.1,minImprovement=.1,sourceBasis="a",
                    requiredSamples=2,samples=[.3])
        edit = dict(measurement=goal,caseId="search",goalId="ui",observations=dict(target=dict(buildSha256="a")))
        def read(**fields):
            return pc.feedback(edit,dict(search=dict(ui=dict(goal,**fields))),"b")
        self.assertFalse(read(value=.2,samples=[.2])["effective"])
        self.assertTrue(read(value=.2,samples=[.2,.2])["effective"])
        self.assertFalse(read(value=None,samples=[None])["effective"])
        with self.assertRaises(ValueError):
            read(sourceBasis="other")
        with self.assertRaises(ValueError):
            read(threshold=.25)

    def test_regression_when_aggregate_fails_both_times(self):
        goal = dict(status="FAIL", threshold=2, stateSamples={"before":[1],"step:open":[6]})
        history = [dict(outcomes=dict(search=dict(goals=dict(ui=goal))))]
        current = dict(goal, stateSamples={"before":[3],"step:open":[4]})
        self.assertEqual(pc.regressions(history,dict(search=dict(ui=current))),
                         [dict(caseId="search",goalId="ui",state="before")])
