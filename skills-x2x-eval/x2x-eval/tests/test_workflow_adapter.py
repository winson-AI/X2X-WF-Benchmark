"""Use only the published evaluator, without migration modules or project plugins."""
import json
from pathlib import Path
import subprocess
import sys
import unittest


class WorkflowAdapter(unittest.TestCase):
    def execute(self, data, valid=True):
        script = Path(__file__).resolve().parents[1] / "scripts/workflow_adapter.py"
        proc = subprocess.run([sys.executable, "-I", "-B", str(script)], capture_output=True,
                              input=data if isinstance(data, bytes) else json.dumps(data).encode())
        self.assertEqual(proc.returncode == 0, valid, proc.stderr)
        if valid:
            return json.loads(proc.stdout)["result"]

    def setUp(self):
        stamp = "a" * 64
        self.rule = dict(id="a", source=stamp, basis="paired", dimensions=["functional"], exact=["logic"], goals={})
        self.pair = dict(source=dict(logic=stamp), target=dict(logic=stamp), route=None, proof=stamp,
                         exitCodes=[], readings={}, failedChecks=[])
        self.request = dict(protocol="x2x.workflow-evaluation", action="evaluate", cases=[self.rule],
                            pairs={"a": self.pair}, context=dict(attempt=1, sample=1, count=1, final=True,
                                                               candidate=stamp, plan=stamp))

    def test_source_scope_and_channel_are_mandatory(self):
        self.assertTrue(self.execute(self.request)["accepted"])
        self.pair["target"]["logic"] = "b" * 64
        self.assertEqual(self.execute(self.request)["rows"]["a"]["differences"], ["logic"])
        self.pair["target"].clear()
        self.execute(self.request, False)
        self.request["pairs"].clear()
        self.execute(self.request, False)
        self.execute(b'{"action":"plan","action":"evaluate"}', False)

    def test_thresholds_use_exact_counts_and_strict_operators(self):
        self.rule["dimensions"].extend(["ui", "dom", "path"])
        for key, unit, dimension in (("changedPixelRatio", "ratio", "UI"), ("maxPositionDelta", "px", "DOM"),
                                     ("checkpointDeltaMs", "ms", "Path")):
            self.rule["goals"][key] = dict(metric=key, dimension=dimension, operator="<", threshold=1, unit=unit)
            self.pair["readings"][key] = dict(value=1)
        self.pair["readings"]["changedPixelRatio"] = dict(value=1.0, ratio=[10**20 - 1, 10**20])
        row = self.execute(self.request)["rows"]["a"]
        self.assertEqual(row["goals"], dict(changedPixelRatio="MET", maxPositionDelta="OVER", checkpointDeltaMs="OVER"))
        self.assertEqual(row["route"], "IMPLEMENTATION")
        self.pair["readings"].clear()
        self.execute(self.request, False)

    def test_assertion_requires_executed_check(self):
        self.rule.update(basis="assertion", exact=[])
        self.pair.update(source={}, target={})
        self.execute(self.request, False)
        self.pair["exitCodes"] = [False]
        self.execute(self.request, False)
        self.pair["exitCodes"] = [1]
        self.assertEqual(self.execute(self.request)["rows"]["a"]["route"], "TEST")

    def test_unmeasured_pair_never_passes(self):
        self.rule.update(exact=[])
        self.pair.update(source={}, target={})
        self.execute(self.request, False)
        self.pair["verifiedChecks"] = dict(targetBehavior="FAIL")
        row = self.execute(self.request)["rows"]["a"]
        self.assertEqual(row["repairChannels"], ["targetBehavior"])
        self.pair["verifiedChecks"]["targetBehavior"] = "PASS"
        self.assertTrue(self.execute(self.request)["accepted"])

    def test_metric_semantics_must_match_frozen_catalogue(self):
        goal = dict(dimension="DOM", unit="px", metric="maxPositionDelta", operator="<=", threshold=1)
        self.rule["dimensions"].extend(["dom", "ui"])
        self.pair["readings"]["g"] = dict(value=0)
        for changes in [dict(dimension="UI"), dict(unit="ratio"), dict(operator=">="),
                        dict(operator="<", threshold=0), dict(threshold=True)]:
            self.rule["goals"]["g"] = dict(goal, **changes)
            self.execute(self.request, False)
        self.rule["goals"]["g"] = goal
        for reading in [dict(value=0, ratio=[0, 1]), dict(value=-1), dict(value=True)]:
            self.pair["readings"]["g"] = reading
            self.execute(self.request, False)

    def test_local_effect_requires_equivalent_endpoints_with_same_public_step(self):
        a,b = "a"*64,"b"*64
        self.rule["signals"] = dict(effects=dict(select=dict(kind="node", step="tap", expect="change", binding="f"*64)))
        self.pair["signals"] = dict(source=dict(effects=dict(select=[a,b])), target=dict(effects=dict(select=[a,a])))
        result = self.execute(self.request)
        self.assertFalse(result["accepted"])
        self.assertEqual(result["rows"]["a"]["local"], {"local:select": "outcome"})
        self.pair["signals"]["target"]["effects"]["select"] = [b,b]
        self.assertEqual(self.execute(self.request)["rows"]["a"]["local"], {"local:select": "initial"})
        self.pair["signals"]["target"]["effects"]["select"] = [a,b]
        self.assertTrue(self.execute(self.request)["accepted"])
        self.pair["signals"]["source"]["effects"]["select"] = [a,a]
        self.execute(self.request, False)
        self.pair["signals"].clear()
        self.execute(self.request, False)

    def test_dynamic_selector_cannot_silently_disappear(self):
        self.rule["signals"] = dict(content=dict(balance=dict(channel="logic", kind="semantic-dynamic",
                                                             binding="a"*64)), facts=dict(balance="semantic-dynamic"))
        self.execute(self.request, False)
        self.pair["signals"] = dict(source=dict(facts=dict(balance="a"*64)), target=dict(facts=dict(balance="b"*64)))
        self.assertEqual(self.execute(self.request)["rows"]["a"]["repairChannels"], ["dynamic:balance"])
        self.rule["signals"]["content"]["balance"]["kind"] = "uncontrolled"
        self.execute(self.request, False)

    def test_dynamic_media_cannot_disappear_or_replace_native_comparison(self):
        self.rule["dimensions"].append("ui")
        self.rule["signals"] = dict(content=dict(clip=dict(channel="video", kind="transient", binding="b"*64)))
        self.execute(self.request, False)
        self.pair["signals"] = dict(source=dict(media=dict(video="a"*64)), target=dict(media=dict(video="b"*64)))
        self.execute(self.request, False)
        self.pair["verifiedChecks"] = {"video": "PASS"}
        self.assertTrue(self.execute(self.request)["accepted"])
        self.pair["verifiedChecks"]["video"] = "FAIL"
        self.assertEqual(self.execute(self.request)["rows"]["a"]["repairChannels"], ["video"])
        del self.pair["signals"]["target"]["media"]["video"]
        self.execute(self.request, False)

    def test_invalid_dynamic_basis_and_extra_fact_are_rejected(self):
        for kind, channel in (("transient","logic"), ("render-noise","video"), ("semantic-dynamic","after")):
            self.rule["signals"] = dict(content=dict(a=dict(kind=kind,channel=channel,binding="c"*64)))
            self.execute(self.request, False)
        self.rule["signals"] = dict(facts=dict(orphan="deterministic"))
        self.pair["signals"] = {k:dict(facts=dict(orphan="a"*64)) for k in ("source","target")}
        self.execute(self.request, False)

    def test_no_change_is_a_separate_measured_business_assertion(self):
        self.rule["dimensions"].append("path")
        self.rule["signals"] = dict(effects=dict(stay=dict(kind="node", step="submit", expect="unchanged",
                                                          binding="c"*64)))
        self.pair["signals"] = {side:dict(effects=dict(stay=["a"*64,"a"*64])) for side in ("source","target")}
        row = self.execute(self.request)["rows"]["a"]
        self.assertEqual(row["effects"]["stay"], dict(step="submit", kind="node", expected="unchanged",
                                                      observed="unchanged", status="PASS"))
        self.assertNotIn("stepEffect", row["goals"])
        self.pair["signals"]["target"]["effects"]["stay"][1] = "b"*64
        row = self.execute(self.request)["rows"]["a"]
        self.assertEqual(row["effects"]["stay"]["phase"], "outcome")
        self.assertEqual(row["repairChannels"], ["local:stay"])

    def test_timing_uses_local_clocks_and_separates_capture(self):
        self.rule["signals"] = dict(timing=dict(operation=dict(metric="businessResponseMs", mode="extra", limitMs=20)))
        def timing(origin, work, capture):
            return dict(timing=dict(operation=dict(triggerId="u", receivedAt=origin,
                        businessCompletedAt=origin+work, captureStartedAt=origin+10,
                        captureCompletedAt=origin+10+capture)))
        self.pair["signals"] = dict(source=timing(100,50,30), target=timing(3000,50,530))
        result = self.execute(self.request)
        self.assertTrue(result["accepted"])
        self.assertEqual(result["rows"]["a"]["timing"]["operation"]["target"]["captureCostMs"],530)
        self.pair["signals"]["target"] = timing(3000,350,30)
        row = self.execute(self.request)["rows"]["a"]
        self.assertEqual(row["timing"]["operation"]["value"],300)
        self.assertEqual(row["repairChannels"], ["timing:operation"])
        event=self.pair["signals"]["target"]["timing"]["operation"]
        for key,value in [("businessCompletedAt",1),("receivedAt",True),("treeStartedAt",3)]:
            backup=event.copy()
            event[key]=value
            self.execute(self.request,False)
            event.clear()
            event.update(backup)
        del event["businessCompletedAt"]
        self.execute(self.request,False)

    def test_timing_does_not_allow_capture_as_business_gate(self):
        self.rule["signals"] = dict(timing=dict(operation=dict(metric="captureCostMs", mode="absolute", limitMs=20)))
        self.execute(self.request,False)

    def test_foreign_capture_or_reused_trigger_is_not_comparable(self):
        rule=dict(metric="businessResponseMs",mode="extra",limitMs=50)
        self.rule["signals"] = dict(timing=dict(a=rule))
        event=dict(triggerId="t",receivedAt=100,businessCompletedAt=120,captureStartedAt=1,captureCompletedAt=2)
        self.pair["signals"] = {side:dict(timing={"a":event}) for side in ("source","target")}
        self.execute(self.request,False)
        event.update(captureStartedAt=120,captureCompletedAt=150)
        self.assertTrue(self.execute(self.request)["accepted"])
        self.rule["signals"]["timing"]["b"]=rule
        for side in self.pair["signals"].values():
            side["timing"]["b"]=event
        self.execute(self.request,False)

    def test_capture_diagnostic_cannot_supply_business_result(self):
        self.rule["signals"]=dict(capture=dict(window="a"*64))
        def trace(delta):
            return dict(capture=dict(windowMs=20+delta,skewSumMs=delta,
                                     frames=[dict(intervalBeforeMs=20,captureSkewMs=delta)]))
        self.pair["signals"]=dict(source=trace(5),target=trace(505))
        row=self.execute(self.request)["rows"]["a"]
        self.assertEqual(row["captureComparison"]["skewSumDeltaMs"],500)
        self.assertFalse(row["captureComparison"]["businessMeasured"])
        self.assertNotIn("timing",row)
        self.pair["signals"]["target"]["capture"]["windowMs"]=505
        self.execute(self.request,False)

    def test_application_probe_replays_causal_chain_and_separates_control(self):
        import hashlib
        stamp = "a"*64
        start=dict(file="core",symbol="run",role="action",sha256=stamp,line=1)
        end=dict(start,symbol="update",role="state",line=2)
        digest=lambda v:hashlib.sha256(json.dumps(v,sort_keys=True,separators=(",",":")).encode()).hexdigest()
        chain=dict(operation=[start,end])
        self.rule["signals"]=dict(probe=dict(source=chain,target=chain,maxOverheadMs=5),
                                   timing=dict(operation=dict(metric="businessResponseMs",mode="extra",limitMs=10)))
        def signals(side):
            trace=dict(runId=side,side=side,caseId="a",verificationId=side,inputSha256=stamp,clock="monotonic",unit="ms",
                       controlBuild="b"*64,probeBuild="c"*64,buildSha256="c"*64,overheadMs=[1,2,3],
                       probeOutcome=stamp,controlOutcome=stamp,events=dict(operation=[
                          dict(id="handler",parent="fire",site=digest(start),atMs=10),
                          dict(id="result",parent="handler",site=digest(end),atMs=50)]))
            return dict(probe=trace,timing=dict(operation=dict(triggerId="fire",receivedAt=10,businessCompletedAt=50)))
        self.pair["signals"]={s:signals(s) for s in ("source","target")}
        out=self.execute(self.request)
        self.assertTrue(out["accepted"])
        self.assertEqual(out["rows"]["a"]["probe"]["source"]["maxOverheadMs"],3)
        old=self.pair["signals"]["target"]["probe"]
        for invalid in [dict(controlOutcome="f"*64),dict(overheadMs=[0,8,0]),dict(controlBuild="c"*64),
                        dict(inputSha256="0"*64),dict(caseId="b"),dict(runId="source")]:
            self.pair["signals"]["target"]["probe"]=dict(old,**invalid)
            self.execute(self.request,False)
        self.pair["signals"]["target"]["probe"]=old
        old["events"]["operation"][1]["parent"]="skipped"
        self.execute(self.request,False)

    def test_paired_business_series_rejects_mixed_contexts_and_outliers(self):
        import copy
        import hashlib
        site = dict(role="action", file="file", line=1, symbol="call", sha256="a"*64)
        chain = [site, dict(site,role="state",line=2)]
        sites = [hashlib.sha256(json.dumps(x, sort_keys=True,separators=(",",":")).encode()).hexdigest()
                 for x in chain]
        plan = dict(operation=chain)
        self.rule["signals"] = dict(probe=dict(source=plan,target=plan,maxOverheadMs=1,
                sampling=dict(count=3,warmup=1,mode="cold")),
                timing=dict(operation=dict(metric="businessResponseMs",mode="absolute",limitMs=8)))
        def entry(side, index, ms):
            run = side+str(index)
            return dict(trace=dict(runId=run,side=side,caseId="a",mode="cold",verificationId=run,
                       inputSha256="a"*64, clock="monotonic",unit="ms",controlBuild="b"*64,
                       probeBuild="c"*64,buildSha256="c"*64,overheadMs=[1,1,1],
                       probeOutcome="a"*64,controlOutcome="a"*64,events=dict(operation=[
                          dict(id="handler",parent=run,site=sites[0],atMs=10),
                          dict(id="result",parent="handler",site=sites[1],atMs=10+ms)])),
                       timing=dict(operation=dict(triggerId=run,receivedAt=10,businessCompletedAt=10+ms)))
        self.pair["signals"] = {}
        for side in ("source","target"):
            main=entry(side,1,10)
            main["trace"]["samples"]=[entry(side,0,400 if side=="target" else 1),entry(side,2,9),entry(side,3,10)]
            self.pair["signals"][side]=dict(probe=main["trace"],timing=main["timing"])
        self.assertTrue(self.execute(self.request)["accepted"])
        samples=self.pair["signals"]["target"]["probe"]["samples"]
        samples[-1]=entry("target",3,31)
        result=self.execute(self.request)["rows"]["a"]
        self.assertEqual(result["timing"]["operation"]["value"],21)
        self.assertEqual(result["status"],"FAIL")
        self.assertEqual(result["probe"]["target"]["statistics"]["operation"]["medianMs"],10)
        for update in [dict(runId="target2"),dict(mode="warm"),dict(controlBuild="e"*64),
                       dict(caseId="b"),dict(inputSha256="b"*64),dict(overheadMs=[0,2,1])]:
            invalid=copy.deepcopy(self.request)
            invalid["pairs"]["a"]["signals"]["target"]["probe"]["samples"][2]["trace"].update(update)
            self.execute(invalid,False)
        self.assertEqual(result["timing"]["operation"]["signedDeltaMs"],21)
        self.assertEqual(result["timing"]["operation"]["worstPair"],3)
        self.assertEqual(result["timing"]["operation"]["target"]["businessResponseMs"],31)
        samples[-1]=entry("target",3,10)
        self.pair["signals"]["source"]["probe"]["samples"][-1]=entry("source",3,31)
        reverse=self.execute(self.request)["rows"]["a"]
        self.assertEqual((reverse["route"],reverse["repairChannels"]),("SOURCE",[]))
        self.assertEqual(reverse["timing"]["operation"]["signedDeltaMs"],-21)
        self.assertEqual(reverse["local"]["timing:operation"],"source-review")
        for k,ordinal in enumerate([0,2,3]):
            samples[k]["ordinal"]=ordinal
        self.execute(self.request)
        samples[0],samples[-1]=samples[-1],samples[0]
        self.execute(self.request,False)
        samples.pop()
        self.execute(self.request,False)

    def test_control_restores_even_after_capture_failure(self):
        import runpy
        api=runpy.run_path(str(Path(__file__).resolve().parents[2]/"x2x-capture/scripts/probe_session.py"))
        task=dict(side="source",intervention="freeze",phases=["on","off","on"])
        log=[]
        def switch(name,phase):
            log.append(phase)
            return phase
        def collect(task,phase):
            if phase == "off":
                raise RuntimeError("interruption")
            return dict(phase=phase,runId="first",binding=api["_digest"](task))
        with self.assertRaises(RuntimeError):
            api["intervene"](task,switch,collect)
        self.assertEqual(log,task["phases"])

    def test_duplicate_intervention_identity_still_restores(self):
        import runpy
        api=runpy.run_path(str(Path(__file__).resolve().parents[2]/"x2x-capture/scripts/probe_session.py"))
        task=dict(side="source",intervention="freeze",phases=["on","off","on"])
        log=[]
        def switch(name,phase):
            log.append(phase)
            return phase
        def capture(task,phase):
            return dict(phase=phase,binding=api["_digest"](task),runId="same")
        with self.assertRaisesRegex(ValueError,"reused"):
            api["intervene"](task,switch,capture)
        self.assertEqual(log,["on","off","on"])
