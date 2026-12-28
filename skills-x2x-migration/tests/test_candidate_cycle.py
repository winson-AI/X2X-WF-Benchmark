"""Proposal producer derives the change from the frozen Python source at run time."""
import json
from pathlib import Path
import unittest
import test_x2x
import delivery_review
import candidate_repair
import governance as gov
import timing_evidence
import motion_attribution
import state_effects

PRODUCER = """
import ast,json,sys
from pathlib import Path
req=json.load(sys.stdin)
finding, task=next(iter(req["findings"].items()))
name=task["target"]["file"]
target=Path(req["target"],name).read_text()
before=target.split("=> ")[1].split(";")[0]
fn=ast.parse(Path(req["source"],task["source"]["file"]).read_text()).body[0]
expr=ast.unparse(fn.body[0].value).replace("max(", "Math.max(")
print(json.dumps(dict(ok=True,patch=dict(finding=finding,file=name,sha256=task["files"][name],
                                      before=before,after=expr,reason="restore source operator order"))))
"""


class Proposal(unittest.TestCase):
    def setUp(self):
        self.flow = f = test_x2x.Workflow()
        f.setUp()
        self.addCleanup(f.doCleanups)
        f.cfg["plugins"]["propose"] = ["{python}", "{base}/propose.py"]
        f.cfg["policy"]["proposalFiles"] = ["price.js"]
        self.provider = f.example/"propose.py"
        self.provider.write_text(PRODUCER)

    def test_generated_patch_rebuild_and_independent_audit(self):
        f=self.flow
        r=f.execute()
        self.assertEqual(r["status"],"PASS",str(r)[:420])
        self.assertEqual(r["candidateReview"]["events"][0]["decision"],"RETAIN")
        self.assertTrue((f.out/"attempt-02/audit/response.json").exists())
        self.assertEqual(delivery_review.run_report(f.out)["evidenceStatus"],"CURRENT")

    def test_regression_restores_exact_snapshot_without_granting_pass(self):
        self.provider.write_text(PRODUCER.replace("after=expr",'after="60"'))
        f=self.flow
        r=f.execute()
        self.assertEqual(r["status"],"NEEDS_REPLAN",str(r)[:420])
        self.assertEqual(r["candidateReview"]["events"][0]["decision"],"RESTORED_REPLAY_REQUIRED")
        self.assertEqual((f.out/"target/price.js").read_bytes(),(f.example/"target/price.js").read_bytes())
        self.assertFalse((f.out/"delivery.json").exists())

    def test_replay_all_retained_candidates_and_detect_earlier_tampering(self):
        f = self.flow
        target = f.example / "target/price.js"
        target.write_text(target.read_text().split("=>")[0] + "=> 999;\n")
        self.provider.write_text(PRODUCER.replace("print(json.dumps", """
if req["attempt"] == 2:
    finding = next(k for k,v in req["findings"].items() if v["caseId"] == "CASE-1")
    expr = "subtotal - coupon + shipping"
print(json.dumps"""))
        result = f.execute()
        self.assertEqual((result["status"], result["attempts"]), ("PASS", 3))
        first, second = result["candidateReview"]["events"]
        self.assertEqual(first["candidate"], second["prior"])
        self.assertEqual(delivery_review.run_report(f.out)["evidenceStatus"], "CURRENT")
        (f.out / "attempt-02/prior-source/price.js").write_text("modified")
        self.assertEqual(delivery_review.run_report(f.out)["evidenceStatus"], "STALE")

    def test_no_expansion_of_write_scope(self):
        self.provider.write_text(PRODUCER.replace("file=name",'file="../escape"'))
        r=self.flow.execute()
        self.assertEqual(r["status"],"BLOCKED")
        self.assertIn("unmapped",r["reason"])

    def test_empty_scope_is_rejected(self):
        self.flow.cfg["policy"]["proposalFiles"]=[]
        with self.assertRaisesRegex(ValueError,"scope"):
            self.flow.execute()


class Measurements(unittest.TestCase):
    def test_source_only_owner_and_ambiguous_surface(self):
        node=dict(id="animation",bounds=[0,0,10,10],role="image")
        samples=[dict(atMs=10,treeAtMs=15,tree=node),dict(atMs=17,treeAtMs=26,tree=node)]
        spec=dict(anchor=dict(file="view",symbol="render"),
                  motionBindings=dict(animation=dict(kind="spinner",symbol="rotate")))
        result=dict(motionRegions=[dict(bounds=[1,1,5,5],peakTransitions=1)])
        motion_attribution.diagnose(result,spec,samples,0,[20,20],None,"target")
        self.assertNotIn("attribution",result["motionRegions"][0])
        self.assertEqual(result["captureTiming"]["skewSumMs"],14)
        motion_attribution.diagnose(result,spec,samples,0,[20,20],None,"source")
        candidate=result["motionRegions"][0]["attribution"]
        self.assertFalse(candidate["automaticExclusion"])
        self.assertEqual(candidate["hypothesis"],"spinner")
        samples[1]["tree"]=dict(children=[node,node])
        motion_attribution.diagnose(result,spec,samples,0,[20,20],None,"source")
        self.assertEqual(result["motionRegions"][0]["attribution"]["status"],"UNRESOLVED")

    def test_bound_timing_gates(self):
        spec=dict(id="task",input={},responseTiming=dict(operation=dict(metric="businessResponseMs",
                  mode="extra",limitMs=20)))
        state_effects.validate(spec)
        ctx=dict(caseId="task",verificationId="a",side="source",buildSha256="b"*64,inputSha256=gov.digest({}))
        event=dict(triggerId="r",receivedAt=0,businessCompletedAt=50)
        row=dict(timingEvidence=dict(ctx,unit="ms",clock="monotonic",steps={"operation":event},runId="r"))
        timing_evidence.verify(spec,"source",row,ctx,"r")
        for bad in [dict(unit="s"),dict(clock="wall"),dict(verificationId="old"),dict(runId="wrong")]:
            with self.assertRaises(ValueError):
                timing_evidence.verify(spec,"source",dict(timingEvidence=dict(row['timingEvidence'],**bad)),ctx,"r")
        event["triggerId"]="other"
        with self.assertRaises(ValueError):
            timing_evidence.verify(spec,"source",row,ctx,"r")

    def test_nonvisual_runtime_timing_with_bound_receipt(self):
        import test_fidelity_run
        from test_detached import get,put
        fixture=test_fidelity_run.FidelityRun()
        self.addCleanup(fixture.doCleanups)
        flow,cfg,case=fixture.prepare_single([])
        del case["layoutChecks"]
        case["responseTiming"]={"operation":dict(metric="businessResponseMs", mode="absolute",limitMs=10)}
        file=flow.profile.parent/"probe.py"
        file.write_text(file.read_text().split('    assert not {"visualChecks"')[0]+'''
    ctx=request["evidenceContext"]
    run=side+ctx["verificationId"]
    event=dict(triggerId=run, receivedAt=10, businessCompletedAt=20, captureStartedAt=10,
               captureCompletedAt=20 if source else 520)
    response.update(runId=run,timingEvidence=dict(ctx,unit="ms",clock="monotonic",runId=run,steps={"operation":event}))
print(json.dumps(response))
''')
        put(flow.cases,[case])
        put(flow.profile,cfg)
        result=test_x2x.x2x.execute(flow.profile,flow.out)
        self.assertEqual(result["status"], "PASS", str(result)[:450])
        row=result["requiredEvaluation"]["rows"][0][case["id"]]
        self.assertEqual(row["timing"]["operation"]["value"],0)
        self.assertEqual(delivery_review.run_report(flow.out)["evidenceStatus"],"CURRENT")


class RepairReview(unittest.TestCase):
    def test_duplicate_and_protected_owners_are_not_attribution_evidence(self):
        area = dict(bounds=[1, 1, 2, 2])
        node = dict(id="a", bounds=[0, 0, 5, 5])
        for other in (dict(id="a", bounds=[7, 7, 9, 9]),
                      dict(id="p", password=True, bounds=[0,0,4,4]),
                      dict(role="canvas", bounds=[0,0,4,4])):
            self.assertIsNone(motion_attribution._owner(dict(children=[node, other]), area, [10,10], None))

    def test_reversed_action_timeline_rejected(self):
        event = dict(triggerId="one",receivedAt=100,businessCompletedAt=140)
        rule = dict(metric="businessResponseMs", mode="absolute", limitMs=80)
        spec = dict(responseTiming={"a":rule, "b":rule}, actionChecks=[dict(id="a"), dict(id="b")])
        ctx = dict(side="source", verificationId="v", inputSha256="a"*64, buildSha256="b"*64)
        trace = dict(ctx,runId="r",clock="monotonic",unit="ms",steps=dict(
            a=event,b=dict(event,triggerId="two",receivedAt=40)))
        row = dict(actionEvidence=dict(steps=[dict(id="a",triggerId="one"),dict(id="b",triggerId="two")]),
                   timingEvidence=trace)
        with self.assertRaisesRegex(ValueError,"out-of-order"):
            timing_evidence.verify(spec,"source",row,ctx,"r")

    def test_routing_scope_distinguishes_regions_and_omits_unrelated_files(self):
        gap = dict(id="a", route="IMPLEMENTATION", channel="visualChecks", remediation="REPAIR_VISUAL",
                   actual=[dict(region=k, kind="visual-mismatch") for k in ("title","icon")])
        task = dict(target=dict(file="screen"),source={}, targetFiles=dict(screen="a",unrelated="b"),
                    observations={},replayCaseIds=["a"])
        plan = candidate_repair.plan([gap],{"a":task})
        self.assertEqual({r["selector"]["region"] for r in plan.values()}, {"title","icon"})
        self.assertTrue(all(row["files"]==dict(screen="a") for row in plan.values()))
        self.assertFalse(candidate_repair.plan([dict(gap,channel="actionTiming")],{"a":task}))

    def test_degradation_within_same_failure_or_state_is_not_progress(self):
        old = dict(metric="maxPositionDelta",operator="<=",value=4,stateSamples=dict(a=[4],b=[2]))
        for replacement in (dict(old,value=5), dict(old,value=3,stateSamples=dict(a=[3],b=[3])), None):
            self.assertTrue(candidate_repair._regressed({"p":{"x":old}},{"p":{"x":replacement}}))
        self.assertFalse(candidate_repair._regressed({"p":{"x":old}},{"p":{"x":dict(old,value=3)}}))

    def test_modified_prior_plan_invalidates_delivery(self):
        flow=test_x2x.Workflow()
        self.addCleanup(flow.doCleanups)
        flow.setUp()
        flow.cfg["plugins"]["propose"]=["{python}", "{base}/propose.py"]
        flow.cfg["policy"]["proposalFiles"]=["price.js"]
        (flow.example/"propose.py").write_text(PRODUCER)
        self.assertEqual(flow.execute()["status"],"PASS")
        (flow.out/"attempt-01/repair-plan.json").write_text("{}")
        self.assertEqual(delivery_review.run_report(flow.out)["evidenceStatus"],"STALE")

    def test_timing_progress_uses_worst_sample_and_retains_last_valid_best(self):
        import workflow_evaluation as w
        rule = dict(metric="businessResponseMs",mode="extra",limitMs=30)
        spec = dict(id="p",input={},channels=["logic"],responseTiming={"operation":rule})
        plan = w.prepare({},[spec],Path.cwd())
        def run(values, prior=None):
            receipts=[]
            for i,value in enumerate(values,1):
                def event(t):
                    return dict(timing=dict(operation=dict(triggerId="e",receivedAt=1,businessCompletedAt=1+t)))
                signals=dict(p=dict(source=event(50),target=event(50+value)))
                same=dict(p=dict(logic=True))
                item,_=w.compare(plan,same,same,[],1,i,2,str(values),{},signals)
                receipts.append(item)
            return state_effects.decision(receipts,"p",prior)
        first=run([60,100])
        self.assertEqual(first["timingWorst"]["timing:operation"]["sample"],2)
        partial=run([40],first)
        self.assertEqual(partial["decision"],"RECOLLECT")
        self.assertEqual(partial["bestTiming"]["timing:operation"],100)
        better=run([90,60],partial)
        self.assertEqual(better["decision"],"IMPROVED")
        self.assertEqual(run([95,40],better)["decision"],"REGRESSED")
