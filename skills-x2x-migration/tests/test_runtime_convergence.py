"""Runtime gates must not weaken source, scope or replay requirements."""
import unittest
import test_candidate_cycle as fixture
import candidate_set
import delivery_review
import live_capture
import runtime_readiness


def state(ime=False, focus="number"):
    return dict(facts=dict(imeVisible=ime, focus=focus),
                occlusions=[dict(kind="ime",bounds=[0,60,100,40])] if ime else [], extraActions=[])


class Runtime(unittest.TestCase):
    def setUp(self):
        self.rule = dict(expect=state()["facts"], protect=["number"])
        self.tree = dict(id="number",role="input",bounds=[1,65,40,20],rectFormat="xywh")
        self.win = live_capture.Window(dict(ready="number",maxFrames=5,maxSkewMs=2,timeoutMs=90,
                                    minFrames=2,quietMs=8,runtimeState=self.rule),0,dict(width=100,height=100))

    def test_transient_keyboard_and_focus_reset_quiet_window(self):
        for i, observation in enumerate([state(),state(True),state(False,"search"),state(),state()]):
            at=10*(i+1)
            self.assertEqual(self.win.add(at,at,self.tree,"image",state=observation),i==4)
            if i==1:
                self.assertIn("obscured:number", self.win.unmet)
        self.assertEqual(self.win.changes["readiness"],2)

    def test_inconsistent_geometry_unobserved_or_extra_action_rejected(self):
        for value in [None,dict(state(),extraActions=["back"]),dict(state(True),occlusions=[]),
                      dict(state(),occlusions=[dict(kind="popup",bounds=[50,70,80,10])])]:
            self.setUp()
            with self.assertRaises(ValueError):
                self.win.add(1,1,self.tree,"image",state=value)

    def test_non_ui_quiescence_and_timeout(self):
        def observe(t):
            return t, dict(facts={"queueEmpty":t>2},occlusions=[],extraActions=[]), []
        rule=dict(expect={"queueEmpty":True})
        for limit in (3,4):
            it=iter(range(1,6))
            result=runtime_readiness.poll(rule,lambda:observe(next(it)),start=0,timeout=5,
                                          limit=limit,consecutive=2,quiet=1)
            self.assertEqual(result["ready"],limit==4)

    def test_same_condition_required_for_both_ends(self):
        spec=dict(liveExecution=dict(runtimeState=self.rule,ready=dict(source="s",target="t")),visualChecks={})
        for side in ("source","target"):
            self.assertEqual(live_capture.request(spec,side)["runtimeState"],self.rule)


class Strategies(unittest.TestCase):
    def test_strategy_scope(self):
        rows=[dict(finding="a",strategy="extract",prior="x",decision="RESTORED_REPLAY_REQUIRED")]
        names=["extract","inline"]
        order=candidate_set.strategy_order
        self.assertEqual(order(names,rows,"x","a"),["inline"])
        self.assertEqual(order(names,rows,"y","a"),["inline","extract"])
        self.assertEqual(order(names,rows,"x","b"),names)

    def test_regenerate_after_parent_replay(self):
        f=fixture.Proposal()
        f.setUp()
        self.addCleanup(f.doCleanups)
        flow=f.flow
        flow.cfg["maxAttempts"]=4
        flow.cfg["policy"]["strategySearch"]=["constant","source-expression"]
        f.provider.write_text(fixture.PRODUCER.split("print(json.dumps")[0]+"""
context=req["strategySearch"]
nameOfStrategy=context["available"][finding][0]
if req["attempt"] == 4:
    assert context["history"][0]["decision"]=="RESTORED_REPLAY_REQUIRED"
    assert nameOfStrategy=="source-expression"
print(json.dumps(dict(ok=True,patch=dict(finding=finding,file=name,sha256=task["files"][name],
    before=before,after="60" if nameOfStrategy=="constant" else expr,reason="trial",strategy=nameOfStrategy))))
""")
        result=flow.execute()
        self.assertEqual(result["status"],"PASS",str(result)[:350])
        self.assertEqual([r["strategy"] for r in result["candidateReview"]["events"]],["constant","source-expression"])
        self.assertTrue((flow.out/"attempt-03/restore-replay.json").exists())
        self.assertEqual(delivery_review.run_report(flow.out)["evidenceStatus"],"CURRENT")


class Causality(unittest.TestCase):
    def test_value_control_requires_recovery_and_unchanged_business_fields(self):
        import state_effects as effects
        import governance as gov
        ctx=dict(side="source",buildSha256="a"*64,caseId="price",inputSha256="b"*64)
        spec=dict(channels=["logic"],dynamicContent=[dict(id="clock",kind="semantic-dynamic",
                  path=["stamp"],channel="logic",reason="scheduler",intervention="hold")])
        effects.validate(spec)
        task=dict(effects.control_tasks(spec)["clock"],context=ctx,baseRun="base",id="clock")
        trials=[dict(runId=str(i),phase=mode,binding=gov.digest(task),
                     frames=[dict(atMs=t,value=dict(stamp=t if mode=="on" else 0,amount=2)) for t in range(3)])
                for i,mode in enumerate(task["phases"])]
        proof=dict(restored=True,runs=trials)
        row=dict(valueControls=dict(clock=proof),observations=dict(logic=dict(amount=2,stamp=4)))
        def verify():
            effects.verify_controls(spec,"source",row,ctx,"base")
        verify()
        proof["restored"]=False
        with self.assertRaises(ValueError): verify()
        proof["restored"]=True
        trials[1]["frames"][1]["value"]["amount"]=0
        with self.assertRaises(ValueError): verify()
        trials[1]["frames"][1]["value"]["amount"]=2
        trials[2]["runId"]="base"
        with self.assertRaises(ValueError): verify()

    def test_source_control_preserves_background_and_original_node(self):
        from pathlib import Path
        import json
        import tempfile
        from PIL import Image
        import governance as gov
        import motion_attribution as motion
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder).resolve()
            receipt = dict(side="source",caseId="home",buildSha256="a"*64,inputSha256="b"*64,
                           device="src",runId="original")
            area = dict(bounds=[1,1,2,2],rectFormat="xywh")
            tree = dict(id="icon",role="image",bounds=[1,1,2,2],rectFormat="xywh")
            item = dict(node="icon",itemKey=None,code={"symbol":"draw"},status="CORROBORATED",
                        traceSha256="c"*64)
            task = motion.control_task(receipt,item,area,"pause")
            task["tree"] = gov.digest(tree)
            item["controlTask"] = task
            runs = []
            for i,phase in enumerate(task["phases"]):
                frames = []
                for j in range(3):
                    path = root/f"{i}-{j}.png"
                    image = Image.new("RGB",(5,5))
                    if phase == "on" and j == 1:
                        image.putpixel((1,1),(255,255,0))
                    image.save(path)
                    frames.append(dict(tree=tree,atMs=10*j,image=dict(path=path.name,sha256=gov.sha(path))))
                runs.append(dict(runId=str(i),phase=phase,frames=frames,binding=gov.digest(task)))
            doc = dict(task,runs=runs,restored=True)
            def replay():
                path = root/"control.json"
                path.write_text(json.dumps(doc))
                motion.controlled(root,dict(path=path.name,sha256=gov.sha(path)),receipt,item,area,
                                  "pause",lambda p:None,None)
            replay()
            doc["restored"] = False
            with self.assertRaises(ValueError): replay()
            doc["restored"] = True
            image = Image.new("RGB",(5,5))
            image.putpixel((4,4),(0,255,0))
            file = root/"1-2.png"
            image.save(file)
            runs[1]["frames"][-1]["image"]["sha256"] = gov.sha(file)
            with self.assertRaisesRegex(ValueError,"another region"): replay()


class ReviewRegression(unittest.TestCase):
    def test_conflicting_focus_and_moving_control_cannot_settle(self):
        from interaction_coverage import visible_nodes
        viewport = dict(width=100,height=100)
        rule = dict(expect=state()["facts"],protect=["number"])
        def nodes(x,focused=True):
            return list(visible_nodes(dict(id="number",role="input",bounds=[x,1,10,10],
                                           rectFormat="xywh",focused=focused),viewport))
        self.assertIn("focus",runtime_readiness.inspect(rule,state(),nodes(1,False),viewport))
        self.assertIn("clipped:number",runtime_readiness.inspect(rule,state(),nodes(98),viewport))
        clock=iter(range(1,4))
        def moving():
            t=next(clock)
            return t,state(),nodes(t)
        result=runtime_readiness.poll(rule,moving,start=0,timeout=8,limit=3,consecutive=2,quiet=1,viewport=viewport)
        self.assertFalse(result["ready"])
        self.assertEqual(result["observations"][-1]["protectedBounds"]["number"],[3,1,10,10])

    def test_review_replay_only_for_measured_rejections(self):
        import candidate_repair
        summary=dict(route="REVIEW",trend=[dict(change="REGRESSED")],
                     issues=[dict(status="BLOCKED",reason="REGRESSED")])
        def eligible(**fields):
            return candidate_repair.review_replay(dict(summary,**fields),[],3,3,1)
        self.assertEqual(eligible(),"regression")
        self.assertIsNone(eligible(issues=[dict(status="BLOCKED",reason="MISSING")]))
        self.assertIsNone(eligible(route="SOURCE"))
        for count,remaining in [(2,1),(3,0)]:
            self.assertIsNone(candidate_repair.review_replay(summary,[],count,3,remaining))
        self.assertIsNone(candidate_repair.review_replay(summary,[dict(channel="targetRegression")],3,3,1))

    def test_history_depends_on_later_source_samples(self):
        from unittest.mock import patch
        import state_effects as effects
        source=dict(probe=dict(controlBuild="a",probeBuild="b",inputSha256="c"),timing={})
        rules=dict(probe=dict(sampling=dict(count=2)))
        with patch.object(effects.contract,"probe_series",side_effect=[[2,3],[2,4]]):
            self.assertNotEqual(effects.source_basis(rules,source), effects.source_basis(rules,source))
