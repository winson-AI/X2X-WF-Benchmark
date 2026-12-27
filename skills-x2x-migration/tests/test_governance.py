import copy
from pathlib import Path
import sys
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "x2x-migration/x2x-migration-orchestrator/scripts"))
import governance as gov
import test_migration_loop as loop


class GovernanceTest(unittest.TestCase):
    def setUp(self):
        self.case = loop.MigrationLoopTest()
        self.case.setUp()
        self.addCleanup(self.case.tearDown)
        self.root = self.case.migration_dir

    def make_contract(self):
        contract = self.case.contract
        source = self.case.profile.parent / "source/app/build.gradle.kts"
        source.parent.mkdir(exist_ok=True)
        source.write_text("plugins {}\n")
        for a in contract["acceptanceItems"]:
            a["sourceEvidenceIds"] = ["src.one"]
            a["validation"][0].pop("command")
        gate = dict(required=False, availability="not_applicable", command=None,
                    evidenceKind="log", blocker=None)
        android = dict(target="android", compile=dict(gate, required=True,
                       availability="executable",command="./gradlew compileKotlin"),
                       package=gate,install=gate,runtime=gate)
        contract.update(
            scope=dict(mode="selected_feature",entries=["app"],required=["app"],
                       supporting=[],boundaries=[],outOfScope=[]),
            sourceManifest=dict(revision=dict(kind="working_tree",value="fixture"),
                                entryEvidenceIds=["src.one"],reachableEvidenceIds=["src.one"],
                                closureEdges=[],unresolvedReferences=[]),
            sourceEvidence=[dict(id="src.one",path="app/build.gradle.kts",kind="build",sha256=gov.sha(source))],
            targetCapabilities=dict(modules=["app"],sourceSets=["commonMain"],requiredTargets=["android"],
                                    buildCommands={"android":"./gradlew compileKotlin"},
                                    resourceSystem="compose",navigationSystem="none",executionMatrix=[android]),
            uiContract=dict(uiScope="none",screens=[],stateMachines=[],resources=[],navigation=[],
                            layoutClosure=[],criticalLayoutContracts=[]),
            behaviorContracts=[],dependencyDecisions=[],platformContracts=[],platformCapabilityDecisions=[])
        self.case.write_json(self.case.contract_path,contract)
        return contract

    def test_real_contract_validator_and_reviewed_revision(self):
        c = self.case
        contract = self.make_contract()
        plan = c.prepare_plan()
        c.ledger_path.unlink()
        c.run_loop("init")
        status = c.run_loop("status")
        self.assertFalse(status["ledgerPresent"])
        self.assertEqual(3, status["taskCount"])
        plan["tasks"][0]["writeFiles"] = ["new.kt"]
        c.write_json(self.root / "candidate.json", contract)
        c.write_json(self.root / "candidate-plan.json", plan)
        request = dict(c.bindings(), id="CR-1", author="spec", reviewer="reviewer",
                       evidence="dependency trace",reason="move task",rollback="restore old mapping",
                       candidateSha256=gov.digest(contract),newPlanSha256=gov.digest(plan),
                       affectedAcceptanceIds=["acc.one"])
        cr = self.root / "request.json"
        c.write_json(cr,request)
        result = c.run_loop("revise","--change",str(cr))
        self.assertEqual(["slice.one","slice.two"], result["invalidatedSliceIds"])
        self.assertEqual("WORK_READY",c.run_loop("resume")["result"])
        self.assertIn("stale",c.run_loop_raw("revise","--change",str(cr)).stderr)
        self.assertEqual(plan,gov.plan_for(self.root,c.bindings()))

    def test_route_change_never_relaxes_acceptance(self):
        old = dict(platformCapabilityDecisions=[dict(id="cap", acceptanceIds=["a"],selectedRoute="ohos_capi")])
        plan = dict(tasks=[],paths=[],testDesigner="T")
        state = dict(revision=1,contractSha256="a",planSha256="b")
        change = dict(state,author="A",reviewer="B",id="CR",reason="SDK",evidence="header",
                      rollback="revert",decisionId="cap",affectedAcceptanceIds=["a"],newPlanSha256=gov.digest(plan))
        new = copy.deepcopy(old)
        new["platformCapabilityDecisions"][0]["selectedRoute"] = "arkts_bridge"
        def check():
            change["candidateSha256"] = gov.digest(new)
            return gov.check_change(change,state,old,new,plan,plan,dict(ownerByAcceptance={"a":"s"}))
        self.assertEqual({"a"},check())
        new["acceptanceItems"] = []
        with self.assertRaises(ValueError):
            check()

    def test_review_of_generic_plan_preserves_json_types(self):
        contract = dict(acceptanceItems=[dict(id="a", expected=1)])
        original = dict(testDesigner="designer", tasks=[dict(acceptanceId="a", author="first")],
                        paths=[dict(acceptanceId="a", input={"count": 1})])
        proposal = copy.deepcopy(original)
        proposal["tasks"][0]["author"] = "second"
        state = dict(revision=1, contractSha256="contract", planSha256="plan")
        def review(candidate):
            change = dict(state, author="writer", reviewer="auditor", id="change", reason="owner",
                          evidence="review", rollback="restore", affectedAcceptanceIds=["a"],
                          candidateSha256=gov.digest(candidate), newPlanSha256=gov.digest(proposal))
            return gov.check_change(change, state, contract, candidate, original, proposal,
                                    dict(ownerByAcceptance={"a": "slice"}))

        self.assertEqual(review(contract), {"a"})
        for other in (True, 1.0):
            with self.subTest(other=other):
                with self.assertRaisesRegex(ValueError, "contract scope"):
                    review(dict(acceptanceItems=[dict(id="a", expected=other)]))
                proposal["paths"][0]["input"]["count"] = other
                with self.assertRaisesRegex(ValueError, "approved decision"):
                    review(contract)
        with self.assertRaisesRegex(ValueError, "stale revision"):
            gov.bound(dict(state, revision=True), state)

    def test_decision_binds_exact_question_and_revision(self):
        state = dict(revision=1,contractSha256="a",planSha256="b")
        subject = dict(action="change test data")
        decision = dict(state,questionId="Q",status="approved",humanReply="yes",replyEvidence="ref",
                        subjectSha256=gov.digest(subject))
        gov.check_decision(decision,state,subject)
        for d in (dict(decision,status="pending"),dict(decision,revision=0),dict(decision,subjectSha256="x")):
            with self.assertRaises(ValueError):
                gov.check_decision(d,state,subject)

    def test_scheduling_respects_dependencies_and_file_locks(self):
        def task(i,f,ds):
            return dict(id=i,writeFiles=[f],dependsOn=ds)
        self.assertEqual([["A","C"],["B"],["D"]],gov.waves([
            task("A","x",[]),task("B","x",[]),task("C","y",[]),task("D","z",["B"])]))
        with self.assertRaises(ValueError):
            gov.waves([task("A","x",["B"]),task("B","y",["A"])])

    def test_bad_or_stale_attachments(self):
        p = self.root / "test.kt"
        p.write_text("one")
        plan = {"paths":[dict(acceptanceId="A",assets=[dict(path="test.kt",sha256=gov.sha(p))])]}
        gov.verify_assets(plan,self.case.target,self.root,["A"])
        p.write_text("changed")
        with self.assertRaises(ValueError):
            gov.verify_assets(plan,self.case.target,self.root,["A"])
        with self.assertRaises(ValueError):
            gov.local(self.root,"../outside")

    def test_junit_rejects_empty_failed_skipped_and_missing(self):
        f = self.root / "result.xml"
        for value in ("",'<testcase classname="Foo" name="ok"><failure/></testcase>',
                      '<testcase classname="Foo" name="ok"><skipped/></testcase>'):
            f.write_text("<testsuite>"+value+"</testsuite>")
            with self.assertRaises(ValueError):
                gov.junit_ids([f])
        with self.assertRaises(ValueError):
            gov.verify_tests(dict(paths=[dict(id="P",acceptanceId="a",testIds=["Foo#ok"])]),
                             {},self.root,[],["a"])

    def test_observations_do_not_pass_without_real_evidence(self):
        state = dict(revision=1,contractSha256="a",planSha256="b")
        spec = dict(id="p",acceptanceId="a",acceptanceCheckId="check",kind="runtime",target="android",
                    facets=dict(telemetry=dict(event="click",count="1")))
        checks = [dict(id="C",kind="runtime",target="android",acceptanceIds=["a"],executed=True,
                       exitCode=0,acceptanceCheckIds=["check"])]
        evidence = self.root / "event.log"
        evidence.write_text("click")
        result = dict(actual=spec["facets"],checkId="C",evidence=dict(path="event.log",sha256=gov.sha(evidence)))
        self.case.write_json(self.root/"observations-r1.json",dict(state,paths={"p":result}))
        args = (dict(paths=[spec]),state,self.root,checks,["a"])
        gov.verify_observations(*args)
        evidence.write_text("tampered")
        with self.assertRaises(ValueError):
            gov.verify_observations(*args)

    def test_frozen_shard_cannot_change_after_init(self):
        c = self.case
        shard = self.root / "contract-shards/source.json"
        c.write_json(shard,dict(behaviorContracts=[]))
        c.contract["contractShards"] = [dict(id="s1",path="contract-shards/source.json",
                                             sliceIds=["slice.one","slice.two","slice.three"])]
        c.write_json(c.contract_path,c.contract)
        c.initialize()
        shard.write_text("{}")
        self.assertIn("contract shard changed",c.run_loop_raw("resume").stderr)

    def test_junit_evidence_requires_same_revision_and_unchanged_xml(self):
        report = self.root / "test.xml"
        report.write_text('<testsuite tests="1"><testcase classname="Foo" name="ok"/></testsuite>')
        log = self.root / "test.log"
        log.write_text("ran Foo#ok")
        check = dict(kind="unit-test", target="jvm", acceptanceIds=["A"], acceptanceCheckIds=["C"],
                     logPath="test.log", logSha256=gov.sha(log),exitCode=0,executed=True)
        plan = dict(paths=[dict(id="P",kind="unit-test", target="jvm", acceptanceId="A",
                                acceptanceCheckId="C", testIds=["Foo#ok"])])
        self.case.write_json(self.root / "test.log.junit.json",
                             dict(check=check,revision=2,reports={"test.xml":gov.sha(report)}))
        def verify(rev):
            gov.verify_tests(plan,dict(revision=rev),self.root,[check],["A"])
        verify(2)
        with self.assertRaises(ValueError):
            verify(3)
        report.write_text("<testsuite/>")
        with self.assertRaises(ValueError):
            verify(2)

    def test_rejects_nonindependent_or_incomplete_audit(self):
        c = self.case
        c.initialize()
        state = c.read_json(self.root/"execution_state.json")
        plan = gov.plan_for(self.root,state)
        file = self.root/"result.json"
        c.write_json(file,{"finalStatus":"PASS"})
        record = dict(c.bindings(),auditor="test-author",resultSha256=gov.sha(file),
                      status="PASS",openFindings=[],taskIds=[])
        with self.assertRaisesRegex(ValueError,"independent"):
            gov.review(plan,state,self.root,file,record)
        record["auditor"] = "auditor"
        with self.assertRaisesRegex(ValueError,"coverage"):
            gov.review(plan,state,self.root,file,record)

    def test_device_and_build_reservations(self):
        tasks = [dict(id=i,writeFiles=[i],dependsOn=[],exclusiveResources=[r])
                 for i,r in zip("ABC",["device:1","device:1","device:2"])]
        self.assertEqual([["A","C"],["B"]],gov.waves(tasks))

    def test_retrospect_does_not_advance_workflow(self):
        c = self.case
        c.initialize()
        c.set_ledger_status("acc.one", "partial")
        c.request_validation()
        r = c.slice_result(verdict="REJECT",statuses={"acc.one":"FAIL"},failure_signature="binding")
        c.run_loop("verify-current","--result",str(r))
        before = c.bindings()
        summary = c.run_loop("retrospect")
        self.assertEqual(before,c.bindings())
        self.assertEqual([dict(sliceId="slice.one",signature="binding",count=1)],summary["failures"])
