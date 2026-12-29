"""Source-derived bundles, stable selection and complete restoration."""
import tempfile
from pathlib import Path
import unittest
from unittest.mock import patch
import test_candidate_cycle as old
from test_detached import get
import candidate_set as bundle
import candidate_repair
import governance as gov
import delivery_review


class Bundles(unittest.TestCase):
    def setUp(self):
        d=tempfile.TemporaryDirectory()
        self.addCleanup(d.cleanup)
        self.home=Path(d.name).resolve()
        self.root=self.home/"target"
        self.root.mkdir()
        for name in ("alpha","beta"):
            (self.root/name).write_text("A B C")
        self.base=gov.manifest(self.root)
        self.opts={"id":dict(caseId="p",files=self.base,evidence=dict(target={}))}
        self.changes=[dict(file=name,sha256=sha,edits=[dict(before="A",after="Z"),dict(before="C",after="X")])
                      for name,sha in self.base.items()]
        self.proposal=dict(finding="id",baseDigest=gov.digest(self.base),reason="consistent changes",changes=self.changes)
        self.manager=candidate_repair.Candidates(self.root)

    def apply(self):
        return self.manager.apply(self.home/"attempt-02", self.opts, self.proposal,self.base,[])

    def test_rollback_all_files_and_reordered_equivalence(self):
        changed=self.apply()
        self.assertEqual(set(changed),set(self.base))
        self.assertTrue(all((self.root/f).read_text()=="Z B X" for f in self.base))
        self.manager.restore()
        self.assertEqual(gov.manifest(self.root),self.base)
        self.changes.reverse()
        self.assertEqual(bundle.select(self.root,self.base,self.opts,dict(candidates=[self.proposal]),self.manager.seen),[])

    def test_second_file_conflict_never_publishes_first(self):
        self.changes[-1]["edits"].append(dict(start=0,end=3,before="A B",after="q"))
        with self.assertRaisesRegex(ValueError,"overlapping"):
            self.apply()
        self.assertEqual(gov.manifest(self.root),self.base)

    def test_atomic_swap_restores_on_failure(self):
        replace=bundle.os.replace
        def broken(src,dest):
            if Path(src).name=="stage":
                raise OSError("swap failed")
            replace(src,dest)
        with patch.object(bundle.os,"replace",broken), self.assertRaises(OSError):
            self.apply()
        self.assertEqual(gov.manifest(self.root),self.base)

    def test_unknown_file_or_wrong_digest_never_publishes(self):
        for error in [dict(file="../third"),dict(file=self.changes[0]["file"]),dict(sha256="0"*64)]:
            bad=dict(self.proposal,changes=[self.changes[0],dict(self.changes[1],**error)])
            with self.assertRaises(ValueError):
                bundle.compile_patch(self.root,self.base,self.opts,bad)
        self.assertEqual(gov.manifest(self.root),self.base)

    def test_utf8_ranges_share_the_original_base(self):
        self.assertEqual(bundle.edit("中a中".encode(),[dict(start=4,end=7,before="中",after="b")]),"中ab".encode())

    def test_search_replays_parent_before_trying_an_alternative(self):
        f=old.Proposal()
        f.setUp()
        self.addCleanup(f.doCleanups)
        flow=f.flow
        flow.cfg["maxAttempts"]=4
        f.provider.write_text(old.PRODUCER.split("print(json.dumps")[0]+"""
assert req["attempt"] == 2, "candidate pool should survive restoration"
make=lambda replacement:dict(finding=finding,file=name,sha256=task["files"][name],before=before,after=replacement,reason="trial")
print(json.dumps(dict(ok=True,candidates=[make("60"),make(expr)])))
""")
        r=flow.execute()
        self.assertEqual(r["status"],"PASS",str(r)[:340])
        self.assertEqual(r["attempts"],4)
        self.assertEqual([e["decision"] for e in r["candidateReview"]["events"]],["RESTORED_REPLAY_REQUIRED","RETAIN"])
        self.assertTrue((flow.out/"attempt-03/restore-replay.json").exists())
        self.assertEqual(delivery_review.run_report(flow.out)["evidenceStatus"],"CURRENT")
        (flow.out/"attempt-03/restore-replay.json").write_text("{}")
        self.assertEqual(delivery_review.run_report(flow.out)["evidenceStatus"],"STALE")

    def test_explicit_new_file_is_removed_on_restore(self):
        self.opts["id"]["files"]=dict(self.base,**{"nested/model.py":None})
        self.changes.append(dict(file="nested/model.py",sha256=None,create="value = 1"))
        self.apply()
        self.assertTrue((self.root/"nested/model.py").exists())
        self.manager.restore()
        self.assertFalse((self.root/"nested/model.py").exists())
        self.assertEqual(gov.manifest(self.root),self.base)


class Probes(unittest.TestCase):
    def test_probe_source_site_and_calibration(self):
        import application_probe as probes
        import workflow_contract as contract
        with tempfile.TemporaryDirectory() as d:
            p=Path(d).resolve()/"app.py"
            p.write_text("def click():\n    return update()\n")
            site=dict(file="app.py", line=1, role="action", symbol="click",sha256=gov.sha(p))
            other=dict(site,line=2,role="state",symbol="update")
            for s in (site,other):
                probes.check_site(p.parent,s)
            with self.assertRaises(ValueError):
                probes.check_site(p.parent,dict(site,line=2))
            plan=dict(source=dict(operation=[site,other]),target=dict(operation=[site,other]),maxOverheadMs=3)
            rule={"operation":dict(metric="businessResponseMs",mode="absolute",limitMs=10)}
            contract.validate_probe(plan,rule)
            event=dict(triggerId="r",receivedAt=5,businessCompletedAt=22)
            events=[dict(id="a",parent="r",site=gov.digest(site),atMs=5),
                    dict(id="b",parent="a",site=gov.digest(other),atMs=22)]
            context=dict(side="source",caseId="sum",verificationId="v",inputSha256="a"*64,buildSha256="c"*64)
            trace=dict(context,clock="monotonic",unit="ms",runId="r",events={"operation":events},controlBuild="b"*64,
                       probeBuild="c"*64,probeOutcome=gov.digest(9),controlOutcome=gov.digest(9),overheadMs=[1,1,2])
            row=dict(timingEvidence=dict(steps={"operation":event}),applicationTrace=trace,observations=dict(logic=9))
            spec=dict(applicationProbe=plan)
            probes.verify(spec,"source",row,context,"r")
            for change in [dict(overheadMs=[1,2,4]),dict(controlOutcome=gov.digest(8)),dict(probeBuild="d"*64),
                           dict(events={"operation":[events[0],dict(events[1],parent="old")]})]:
                with self.assertRaises(ValueError):
                    probes.verify(spec,"source",dict(row,applicationTrace=dict(trace,**change)),context,"r")

    def test_geometry_alone_never_proves_execution(self):
        import motion_attribution as motion
        from PIL import Image
        with tempfile.TemporaryDirectory() as d:
            root=Path(d).resolve()
            receipt=dict(caseId="case",inputSha256="a"*64,side="source",runId="run",buildSha256="b"*64,
                         verificationId="v",events=[dict(atMs=0),dict(atMs=40)])
            spec=dict(motionBindings={"cursor":{"site":{"symbol":"paint"},"kind":"blink"}})
            samples=[]
            events=[]
            for i in range(3):
                file=root/f"{i}.png"
                Image.new("RGBA",(5,5),(100*i,0,0,255)).save(file)
                samples.append(dict(atMs=10+i*10, image=dict(path=file.name,sha256=gov.sha(file))))
                events.append(dict(id=str(i),frame=file.name,node="cursor",instance="widget",atMs=9+i*10,
                                   imageSha256=gov.sha(file),site=gov.digest({"symbol":"paint"})))
            area=dict(bounds=[0,0,2,2],rectFormat="xywh",attribution=dict(status="CANDIDATE",node="cursor"))
            details=dict(motionRegions=[area])
            trace=root/"trace.json"
            import json
            trace.write_text(json.dumps(dict(receipt,events=events,clock="execution-ms")))
            receipt["motionTrace"]=dict(path=trace.name,sha256=gov.sha(trace))
            motion.correlate(details,spec,samples,receipt,root,lambda _:None)
            self.assertEqual(area["attribution"]["status"],"CORROBORATED")
            with self.assertRaises(ValueError):
                motion.correlate(details,spec,samples,dict(receipt,runId="stale"),root,lambda _:None)

    def test_intervention_needs_real_recurrence_and_same_sampling(self):
        from PIL import Image
        import motion_attribution as motion
        import json
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp).resolve()
            item=dict(node="cursor",itemKey=None,code={"symbol":"paint"})
            area=dict(bounds=[1,1,2,2],rectFormat="xywh")
            receipt=dict(side="source",caseId="view",buildSha256="b"*64,device="src",
                         inputSha256="i",runId="original")
            runs=[]
            for i,mode in enumerate(["on","off","on"]):
                frames=[]
                for j in range(3):
                    image=Image.new("RGB",(5,5))
                    if mode=="on" and j==1:
                        image.putpixel((2,2),(255,255,255))
                    f=root/f"{i}-{j}.png"
                    image.save(f)
                    frames.append(dict(image=dict(path=f.name,sha256=gov.sha(f)),atMs=j*10,
                                       tree=dict(id="cursor",role="input",bounds=[1,1,3,3])))
                runs.append(dict(runId=str(i),phase=mode,frames=frames))
            doc=dict(receipt,baseRun="original",site=gov.digest(item["code"]),node="cursor",
                     itemKey=None,intervention="blink",runs=runs)
            path=root/"proof"
            def check():
                path.write_text(json.dumps(doc))
                return motion.controlled(root,dict(path=path.name,sha256=gov.sha(path)),receipt,item,area,
                                         "blink",lambda _:None,None)
            self.assertTrue(check())
            runs[-1]["frames"][1]["atMs"]=11
            with self.assertRaises(ValueError):
                check()
            runs[-1]["frames"]=runs[1]["frames"]
            with self.assertRaises(ValueError):
                check()

    def test_shared_budget_does_not_reset_on_resume(self):
        limits=dict(searchBudget=dict(candidates=1,builds=2))
        budget=bundle.Budget(limits)
        budget.check("candidates")
        budget.check("builds")
        new=bundle.Budget(limits,budget.report())
        new.check("builds")
        for key in ("candidates","builds"):
            with self.assertRaises(bundle.Exhausted):
                new.check(key)
