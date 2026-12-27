"""从独立安装目录核对规划、分片、恢复、实测和交付复核。"""
from pathlib import Path
import os
import shlex
import shutil
import sys
import unittest
from unittest.mock import patch

import test_detached as installed
from test_detached import get, put, sha

SCRIPTS = Path(__file__).resolve().parents[1] / "x2x-migration/x2x-migration-orchestrator/scripts"
sys.path.insert(0, str(SCRIPTS))
import slice_planning
import governance as gov
import migration_loop


PROBE = r"""
const fs = require('fs');
const req = JSON.parse(fs.readFileSync(process.env.X2X_EVIDENCE_REQUEST));
const result = {};
for (const path of req.paths) {
  const pair = result[path.caseId] = {};
  const actual = require('./total');
  const baseline = require('child_process').execFileSync('python3', ['../before/total.py'], {encoding:'utf8'}).trim();
  for (const side of ['source','target']) {
    pair[side] = {verificationId:req.verificationId, caseId:path.caseId, side, actions:path.actions,
      runId:side + path.caseId + req.verificationId, consumedInput:path.input,
      observations:{logic:side === 'source' ? baseline : String(actual)}};
  }
}
fs.writeFileSync(req.output, JSON.stringify(result));
"""


class PlannedSlices(unittest.TestCase):
    def setUp(self):
        self.p = p = installed.Detached()
        self.addCleanup(p.doCleanups)
        p.setUp()
        self.control = p.control
        self.contract = p.root / "migration_contract.json"
        self.plan_file = p.root / "plan.json"
        self.case = dict(id="sum", feature="total", anchor=dict(file="total.py", symbol="sum"),
                         input=[2, 4, 9], expected=dict(logic=p.expected))
        self.req = dict(id="REQ", text="sum all inputs", cases=[self.case], knowledgeRefs=["shared:contract"])
        self.options = p.cfg["planning"] = dict(target=dict(bootstrap="Create a CLI module"),
                                               requirements=[self.req])
        p.cfg["routing"] = dict(topics=["contract"])
        self.source_probe = p.profile.parent / "source_probe.py"
        self.source_probe.write_text("""
import json, subprocess, sys
req = json.load(sys.stdin)
assert "expected" not in req and "assertion" not in req
actual = subprocess.check_output([sys.executable, "total.py"], text=True).strip()
row = {key:req[key] for key in ("verificationId","side","caseId","actions","sourceSha256")}
row.update(runId=req["verificationId"], consumedInput=req["input"],
           observations={"logic":json.loads(actual) if actual.startswith("{") else actual})
print(json.dumps(row))
""")
        self.options["sourceBaseline"] = ["{python}", "{base}/source_probe.py"]

    def generate(self):
        self.contract.unlink()
        self.options["checks"] = dict(sum=[dict(id="compare", kind="integration-test",
                                               requiredTargets=["cli"], command=shlex.join(self.p.cmd))])

    def draft(self):
        p = self.p
        put(p.profile, p.cfg)
        self.assertEqual("PLAN_DRAFT", self.control("plan")["result"])
        plan = get(self.plan_file)
        plan["testDesigner"] = "designer"
        task = plan["tasks"][0]
        task.update(author="worker", writeFiles=["total.js", "check.js"],
                    dimensions=dict.fromkeys(task["dimensions"], "N/A CLI only"))
        task["dimensions"]["logic"] = "sum numeric arguments"
        asset = p.root / "assets/check.js"
        asset.parent.mkdir()
        asset.write_text(PROBE)
        plan["paths"][0]["assets"] = [dict(path="assets/check.js", target="check.js", sha256=sha(asset))]
        put(self.plan_file, plan)
        return plan

    def existing_target(self, value):
        p = self.p
        self.generate()
        (p.target / "total.js").write_text(f"module.exports = {value};")
        probe = p.profile.parent / "consumer.cjs"
        probe.write_text('console.log(JSON.stringify({ok:true,observed:require(process.cwd()+"/total.js")}))')
        self.options["target"] = dict(regressions=[
            dict(id="existing", files=["total.js"], command=[p.node, "{base}/consumer.cjs"])])
        self.draft()
        self.control("init")
        shutil.copy2(p.root / "assets/check.js", p.target / "check.js")
        return get(p.root / "work_packet.json")["sliceId"]

    def test_scoped_execution_probe_is_frozen_before_slice_work(self):
        probe = self.p.profile.parent / "ready.py"
        probe.write_text("import json,sys; r=json.load(sys.stdin); print(json.dumps(dict(r, ok=True, available=['run'])))")
        self.p.cfg["routing"]["executionChecks"] = [
            dict(id="ready", side="target", required=["run"], scope=dict(caseIds=["sum"]),
                 command=["{python}", "{base}/ready.py"])]
        self.generate()
        plan = self.draft()
        self.control("init")
        route = get(self.p.root / "slice-route.json")
        self.assertEqual(route["executionReceipts"][0]["pathIds"], [plan["paths"][0]["id"]])
        self.assertEqual(route["pinnedFiles"][str(probe.resolve())], sha(probe))

    def test_existing_consumer_rechecked_at_validation_and_delivery(self):
        import assessment
        self.p.finish(self.existing_target(15))
        report = assessment.slices(self.p.profile)
        self.assertEqual(report["engineering"]["targetRegression"][0]["status"], "PASS")
        self.assertEqual(report["engineering"]["unverifiedChanges"], [])

    def test_target_only_regression_blocks_slice_validation(self):
        owner = self.existing_target(17)
        with self.assertRaisesRegex(AssertionError, "target regression failed"):
            self.p.finish(owner)
        self.assertIn("target regression failed", self.control("request-validation", code=2))

    def test_intra_slice_dependency_orders_disjoint_writes_and_cannot_be_removed(self):
        self.generate()
        self.req["cases"].append(dict(self.case, id="sum2", dependsOn=["sum"]))
        self.options["checks"]["sum2"] = self.options["checks"]["sum"]
        plan = self.draft()
        second = plan["tasks"][1]
        self.assertEqual(second["dependsOn"], ["TASK-sum"])
        second.update(author="worker2", writeFiles=["other.js"], dimensions=plan["tasks"][0]["dimensions"])
        second["dependsOn"] = []
        put(self.plan_file, plan)
        self.assertIn("planned task dependency", self.control("init", code=2))
        second["dependsOn"] = ["TASK-sum"]
        put(self.plan_file, plan)
        self.control("init")
        self.assertEqual(get(self.p.root / "work_packet.json")["taskWaves"], [["TASK-sum"], ["TASK-sum2"]])

    def test_merged_groups_propagate_all_local_tasks_but_no_remote_edges(self):
        cases = {cid: dict(id=cid) for cid in ("a", "b", "c")}
        project = dict(cases=cases, slices=[dict(id="one", caseIds=["a"], dependsOn=[]),
                                            dict(id="two", caseIds=["b"], dependsOn=["one"]),
                                            dict(id="three", caseIds=["c"], dependsOn=["two"])])
        tasks = [dict(id=tid, acceptanceId=tid[0], sliceId="remote" if tid=="c" else "merged",
                      dependsOn=[]) for tid in ("a1", "a2", "b", "c")]
        tasks[1]["dependsOn"] = ["a1"]
        plan = dict(tasks=tasks)
        slice_planning._dependencies(plan, project, draft=True)
        self.assertEqual([t["dependsOn"] for t in tasks], [[], ["a1"], ["a1", "a2"], []])
        tasks[2]["dependsOn"].remove("a1")
        with self.assertRaisesRegex(ValueError, "missing planned task dependency"):
            slice_planning._dependencies(plan, project)

    def test_adaptation_requires_a_real_matching_symbol_in_the_ledger(self):
        dest = self.p.target / "total.js"
        dest.write_text("exports.add = x => x; exports.sub = x => -x")
        self.options["target"] = dict(decisions=dict(sum=dict(strategy="ADAPT", file="total.js",
                                                               symbol="add", reason="existing entry")))
        plan = self.draft()
        target = dict(file="total.js", symbol="sub")
        entries = {"sum": dict(targets=[target])}
        def check():
            slice_planning.verify_targets(plan, self.p.target, entries, ["sum"], self.p.root)
        with self.assertRaisesRegex(ValueError, "not implemented"):
            check()
        target["symbol"] = "add"
        dest.write_text("exports.addition = x => x")
        with self.assertRaisesRegex(ValueError, "not implemented"):
            check()
        dest.write_text("\nexports.add = x => x + 1")
        check()

    def test_wrong_source_expectation_never_dispatches(self):
        self.generate()
        self.case["expected"]["logic"] = "999"
        self.draft()
        self.assertIn("source baseline conflicts", self.control("init", code=2))
        self.assertFalse((self.p.root / "work_packet.json").exists())

    def test_wrong_input_cannot_establish_baseline(self):
        self.generate()
        self.source_probe.write_text(self.source_probe.read_text().replace(
            'consumedInput=req["input"]', 'consumedInput=[]'))
        self.draft()
        self.assertIn("incomparable input", self.control("init", code=2))

    def test_changed_source_probe_after_draft_requires_review(self):
        self.generate()
        self.draft()
        self.source_probe.write_text("raise SystemExit(1)")
        self.assertIn("planning baseline changed", self.control("init", code=2))

    def test_skipped_source_run_cannot_establish_baseline(self):
        self.generate()
        self.source_probe.write_text(self.source_probe.read_text().replace(
            'row.update(runId=', 'row.update(executed=False, runId='))
        self.draft()
        self.assertIn("execution did not complete", self.control("init", code=2))

    def test_missing_source_probe_cannot_dispatch(self):
        self.generate()
        del self.options["sourceBaseline"]
        self.draft()
        self.assertIn("planning.sourceBaseline", self.control("init", code=2))

    def test_source_receipt_is_pinned_and_rechecked(self):
        self.generate()
        self.draft()
        self.control("init")
        record, = get(self.p.root / "slice-route.json")["sourceBaselines"].values()
        original = self.p.root / record["path"]
        self.assertEqual(record["sha256"], sha(original))
        original.write_text("{}")
        self.assertIn("frozen input changed", self.control("resume", code=2))

    def test_empty_project_through_final_audit(self):
        self.generate()
        plan = self.draft()
        contract = get(self.contract)
        self.assertEqual(contract["sourceEvidence"][0]["sha256"], self.p.original)
        self.assertEqual(contract["acceptanceItems"][0]["validation"][0]["oracle"]["expected"],
                         self.case["expected"])
        self.assertEqual(plan["tasks"][0]["requirementId"], "REQ")
        self.assertEqual(plan["paths"][0]["input"], self.case["input"])
        self.assertEqual("WORK_READY", self.control("init")["result"])
        packet = get(self.p.root / "work_packet.json")
        self.assertIn("shared:contract", packet["planning"]["cases"]["sum"]["knowledge"])
        rule, = [ref for ref in packet["knowledgeRefs"] if ref["id"] == "shared:contract"]
        self.assertTrue(Path(rule["path"]).is_file())
        self.assertIn("requirement:REQ", rule["reasonRefs"])
        self.assertEqual(packet["planning"]["bootstrap"], "Create a CLI module")
        self.assertEqual("WORK_READY", self.control("resume")["result"])
        shutil.copy2(self.p.root / "assets/check.js", self.p.target / "check.js")
        self.p.finish(packet["sliceId"])
        self.assertEqual("CURRENT", self.control("delivery-review")["evidenceStatus"])

    def test_existing_contract_and_protected_reuse(self):
        original = self.p.target / "library.js"
        original.write_text("exports.add = (x,y) => x+y")
        self.options["target"] = dict(decisions=dict(sum=dict(strategy="REUSE", file="library.js",
                                                               symbol="add", reason="tested adder")))
        plan = self.draft()
        self.assertEqual(plan["tasks"][0]["sliceId"], "calculate")
        self.assertEqual(self.control("init")["result"], "WORK_READY")
        packet = get(self.p.root / "work_packet.json")
        row = packet["planning"]["cases"]["sum"]
        self.assertEqual("calculate", row["sliceId"])
        self.assertEqual(plan["planning"]["slices"][0]["id"], row["planningGroupId"])
        original.write_text("exports.add = () => 0")
        self.assertIn("frozen input changed", self.control("resume", code=2))

    def test_does_not_accept_forged_path_or_requirement(self):
        plan = self.draft()
        for row, key in [(plan["paths"][0], "input"), (plan["paths"][0], "assertion"),
                         (plan["tasks"][0], "requirement")]:
            previous = row[key]
            row[key] = "unrelated"
            put(self.plan_file, plan)
            self.assertIn("planned", self.control("init", code=2))
            row[key] = previous

    def test_file_in_writes_cannot_be_protected(self):
        (self.p.target / "total.js").write_text("module.exports = 0")
        self.options["target"] = dict(protected=["total.js"])
        self.draft()
        self.assertIn("protected file", self.control("init", code=2))

    def test_protected_baseline_cannot_appear_under_a_write_alias(self):
        path = self.p.target / "protected.js"
        path.write_text("exports.total = 0")
        os.link(path, self.p.target / "total.js")
        self.options["target"] = dict(protected=["protected.js"])
        self.draft()
        self.assertIn("protected file", self.control("init", code=2))

    def test_read_only_adaptation_is_rechecked_on_resume_and_recovery(self):
        path = self.p.target / "service.js"
        path.write_text("exports.service = 0")
        self.options["target"] = dict(decisions=dict(sum=dict(strategy="ADAPT", file="service.js",
                                                                symbol="service", reason="service wrapper")))
        self.draft()
        self.control("init")
        self.assertEqual(["service.js"], get(self.p.root / "work_packet.json")["planning"]["protectedFiles"])
        path.write_text("exports.service = 1")
        for command in ("recover", "resume"):
            self.assertIn("protected target", self.control(command, code=2))

    def test_pinned_command_is_deferred_until_init_then_scoped_by_path(self):
        import hashlib
        script = self.p.profile.parent / "snapshot.py"
        script.write_text("import json; print(json.dumps(dict(text='rule', citation='team')))")
        stamp = hashlib.sha256(b"rule").hexdigest()
        self.p.cfg["routing"].update(allowNetwork=True, providers=[
            dict(id="remote", kind="mcp", side="source", scope=dict(caseIds=["sum"]),
                 command=["{python}", "{base}/snapshot.py"], sha256=stamp, stages=["generation"])])
        self.req["knowledgeRefs"].append("source:remote")
        plan = self.draft()
        self.assertFalse(list(self.p.root.rglob("reference-*.md")))
        self.control("init")
        case = get(self.p.root / "work_packet.json")["planning"]["cases"]["sum"]
        docs = case["knowledgeByPath"][plan["paths"][0]["id"]]
        doc, = [d for d in docs["generation"] if d["id"] == "remote"]
        self.assertEqual(Path(doc["path"]).read_text(), "rule")
        self.assertEqual(case["knowledge"]["source:remote"], stamp)
        self.assertFalse(any(d["id"] == "remote" for d in docs.get("verification", [])))
        self.assertEqual(self.control("resume")["result"], "WORK_READY")

    def test_recovery_rediscovers_knowledge_selected_by_source_files(self):
        team = self.p.skills / "team-docs"
        team.mkdir()
        (team / "SKILL.md").write_text("---\nname: team-docs\n---")
        (team / "rules.md").write_text("Preserve numeric inputs.")
        self.p.cfg["routing"]["providers"] = [
            dict(id="math", kind="skill", side="source", skill=team.name, index="rules.md",
                 match=dict(language="python"))]
        self.req["knowledgeRefs"].append("source:math")
        self.draft()
        self.control("init")
        packet = get(self.p.root / "work_packet.json")
        self.assertIn(str(team / "rules.md"), {d["path"] for d in packet["knowledgeRefs"]})
        shutil.rmtree(team)
        result = self.control("resume", code=3)
        self.assertEqual(result["missingSkills"][0]["skill"], team.name)

    def test_work_packet_separates_human_assertions_from_executable_commands(self):
        self.generate()
        self.case["anchor"]["symbol"] = "print"
        self.p.src.write_text("""print('{"command": "business event"}')""")
        self.case["expected"] = {"logic": {"command": "business event"}}
        local = self.p.profile.parent / "rule.txt"
        local.write_text("round every amount")
        self.p.cfg["knowledge"] = [dict(id="rules", path=local.name)]
        self.req["knowledgeRefs"].append("rules")
        self.draft()
        self.control("init")
        packet = get(self.p.root / "work_packet.json")
        self.assertEqual([shlex.join(self.p.cmd)], packet["requiredCommands"])
        files = packet["planning"]["cases"]["sum"]["knowledgeFiles"]
        self.assertEqual(files["rules"], dict(path=local.name, sha256=sha(local)))
        copy = local.with_name("copy.txt")
        local.rename(copy)
        local.symlink_to(copy)
        self.assertIn("frozen input changed", self.control("resume", code=2))

    def revise_paths(self, plan, code=0):
        root = self.p.root
        state = get(root / "execution_state.json")
        binding = {key: state[key] for key in ("revision", "contractSha256", "planSha256")}
        contract = get(self.contract)
        put(root / "candidate.json", contract)
        put(root / "candidate-plan.json", plan)
        change = dict(binding, id="extra", author="worker", reviewer="reviewer", reason="cover omitted step",
                      rollback="restore plan", evidence="review", affectedAcceptanceIds=["sum"],
                      candidateSha256=gov.digest(contract), newPlanSha256=gov.digest(plan))
        change["decision"] = dict(binding, status="approved", subjectSha256=gov.digest(change),
                                  questionId="additional path", humanReply="yes", replyEvidence="approval")
        put(root / "request.json", change)
        return self.control("revise", "--change", root / "request.json", code=code)

    def prepare_trace_probe(self, *, delayed=False):
        self.generate()
        file = self.p.profile.parent / "facts.json"
        stamp = sha(self.p.src)
        put(file, dict(facts=[dict(id="output", file="total.py", symbol="print", line=1,
                                   sha256=stamp, kind="logic", required=True)]))
        self.p.cfg["sourceCoverage"] = dict(files=["total.py"], inventories=[
            dict(path=file.name, sha256=sha(file))])
        self.options["sourceEntries"] = {"total.py": dict(sha256=stamp, symbols=dict(print=1, sum=1),
                                                         evidence="reviewed CLI entry points")}
        self.case["factRefs"] = ["output"]
        self.source_probe.write_text(self.source_probe.read_text().replace("print(json.dumps(row))", """
import hashlib, pathlib
request = req["sourceTrace"]
fact = request.pop("facts")["output"]
count = len(actual.splitlines())
payload = json.dumps(dict(request, runId=row["runId"], hits={"output": dict(fact, count=count, calls=[dict(arguments=[]) for _ in range(count)])})).encode()
(pathlib.Path(req["outputRoot"]) / "trace.json").write_bytes(payload)
row["sourceTrace"] = dict(path="trace.json", sha256=hashlib.sha256(payload).hexdigest())
print(json.dumps(row))"""))
        if delayed:
            self.source_probe.write_text(self.source_probe.read_text().replace(
                'request = req["sourceTrace"]',
                'if not pathlib.Path(__file__).with_name("ready").exists(): print(json.dumps(row)); sys.exit()\n'
                'request = req["sourceTrace"]'))

    def test_source_only_probe_drafts_missing_assertion_with_no_target_work(self):
        self.case.pop("expected")
        put(self.p.profile, self.p.cfg)
        out = self.p.home / "draft"
        result = self.p.call("explore", self.p.profile, "--out", out)
        self.assertEqual(result["status"], "DRAFT")
        row, = get(out / "cases.json")
        self.assertEqual(row["expected"], dict(logic=self.p.expected))
        self.assertEqual(row["assertionBasis"]["expected:logic"]["kind"], "source-run")
        self.assertFalse((self.p.root / "execution_state.json").exists())

    def test_exploration_checks_external_input_even_without_expected_value(self):
        self.case.pop("expected")
        self.case["inputBinding"] = dict(path="absent.json", sha256="0"*64, source="pricing",
                                         purpose="sum", fields={"amount": "data"})
        put(self.p.profile, self.p.cfg)
        out = self.p.home / "sample"
        self.assertIn("missing external input", self.p.call("explore", self.p.profile, "--out", out, code=2))
        self.assertFalse(out.exists())

    def test_exploration_detects_changed_source_during_probe(self):
        self.case.pop("expected")
        self.source_probe.write_text(self.source_probe.read_text() +
            "\nfrom pathlib import Path\nPath(__file__).with_name('before').joinpath('total.py').write_text('print(7)')\n")
        put(self.p.profile, self.p.cfg)
        out = self.p.home / "sample"
        self.assertIn("input changed", self.p.call("explore", self.p.profile, "--out", out, code=2))
        self.assertFalse((out / "cases.json").exists())

    def test_scope_approval_cannot_replace_validation_command(self):
        args, stamp, _, _ = self.prepare_handoff()
        self.options["checks"]["sum"][0]["command"] = "node -e 'console.log(15)'"
        self.draft()
        self.assertIn("lost validation", self.control(*args, stamp, code=2))
        self.assertFalse((self.p.root / "execution_state.json").exists())

    def test_scope_approval_cannot_overwrite_source_measurements(self):
        self.case["channels"] = ["logic", "api"]
        self.source_probe.write_text(self.source_probe.read_text().replace("print(json.dumps(row))", """
import pathlib
marker = pathlib.Path(__file__).with_name("changed")
row["observations"]["api"] = "changed" if marker.is_file() else "original"
print(json.dumps(row))"""))
        with patch(__name__ + ".PROBE", PROBE.replace("observations:{logic:", "observations:{api:'original',logic:")):
            args, stamp, _, _ = self.prepare_handoff()
            self.draft()
        self.source_probe.with_name("changed").touch()
        self.assertIn("changed source observation", self.control(*args, stamp, code=2))
        self.assertFalse((self.p.root / "execution_state.json").exists())

    def prepare_handoff(self):
        import assessment
        self.generate()
        self.draft()
        self.control("init")
        p = self.p
        root, original = p.root, p.profile
        shutil.copy2(root / "assets/check.js", p.target / "check.js")
        p.finish(get(root / "work_packet.json")["sliceId"])
        (p.source / "extra.py").write_text("def extra(): return 4")
        report = assessment.slices(original)
        delta = report["scope"]["scopeDelta"]
        self.assertEqual(delta["caseIds"], ["sum"])
        path = p.home / "assessment.json"
        put(path, report)
        p.cfg["source"]["files"] = ["total.py", "extra.py"]
        p.target = original.parent / "next"
        p.target.mkdir()
        p.cfg["target"]["root"] = "next"
        p.root, p.profile = p.target / root.name, original.with_name("next.json")
        self.plan_file = p.root / "plan.json"
        args = ("init", "--from-assessment", path, "--previous-profile", original, "--approve-scope")
        return args, delta["approvalSha256"], original, report

    def test_scope_handoff_starts_new_slice_history_and_rechecks_obligations(self):
        import assessment
        args, stamp, original, report = self.prepare_handoff()
        p = self.p
        self.draft()
        self.assertIn("stale scope approval", self.control(*args, "unapproved", code=2))
        result = self.control(*args, stamp)
        self.assertEqual(result["result"], "WORK_READY")
        self.assertEqual(get(p.root / "execution_state.json")["iterationSha256"], sha(p.home / "assessment.json"))
        shutil.copy2(p.root / "assets/check.js", p.target / "check.js")
        p.finish(get(p.root / "work_packet.json")["sliceId"])
        child = assessment.slices(p.profile)
        self.assertEqual(child["evidenceStatus"], "CURRENT")
        self.assertEqual(child["previousIteration"]["parent"], report["proof"])
        self.assertEqual(child["projectDelivery"]["status"], "REVIEW")
        self.assertEqual(assessment.slices(original), report)

    def test_late_unplanned_files_invalidate_slice_delivery_but_task_outputs_are_allowed(self):
        import assessment
        self.generate()
        self.draft()
        self.control("init")
        root = self.p.root
        shutil.copy2(root / "assets/check.js", self.p.target / "check.js")
        self.p.finish(get(root / "work_packet.json")["sliceId"])
        self.assertEqual(assessment.slices(self.p.profile)["evidenceStatus"], "CURRENT")
        for side in [self.p.source, self.p.target]:
            extra = side / "unplanned.ext"
            extra.write_text("another entry")
            result = assessment.slices(self.p.profile)
            self.assertEqual(result["evidenceStatus"], "STALE")
            self.assertEqual(result["projectDelivery"]["status"], "BLOCKED")
            extra.unlink()

    def test_trace_hits_survive_slice_resume_and_final_assessment(self):
        import assessment
        self.prepare_trace_probe()
        self.draft()
        self.control("init")
        self.assertEqual(self.control("resume")["result"], "WORK_READY")
        root = self.p.root
        packet = get(root / "work_packet.json")
        checks = packet["planning"]["cases"]["sum"]["factChecks"]
        self.assertEqual(checks["output"]["kind"], "trace")
        shutil.copy2(root / "assets/check.js", self.p.target / "check.js")
        self.p.finish(packet["sliceId"])
        report = assessment.slices(self.p.profile)
        row, = report["scope"]["factCoverage"]
        self.assertEqual((row["factRef"], row["status"]), ("output", "VERIFIED"))
        self.assertIn("behavior-coverage", report["projectDelivery"]["reasons"])

    def test_paired_fact_measurement_survives_slice_baseline_and_final_audit(self):
        report = self.paired_measurement("[]")
        row, = report["scope"]["behaviorCoverage"]
        self.assertEqual((row["channel"], row["status"]), ("fact:output", "VERIFIED"))
        self.assertNotIn("behavior-coverage", report["projectDelivery"]["reasons"])

    def test_slice_different_call_arguments_block_delivery_despite_equal_output(self):
        report = self.paired_measurement("[1]")
        self.assertEqual(report["projectDelivery"]["status"], "BLOCKED")
        self.assertEqual(report["scope"]["behaviorCoverage"][0]["status"], "DIFFERENCE")
        self.assertIn("REPAIR_BEHAVIOR", report["nextActions"])

    def test_slice_requires_source_effect_measurements_even_with_equal_calls(self):
        self.options["sourceEffects"] = [
            dict(caseId="sum", file="total.py", sha256=sha(self.p.src), line=1, factRef="output",
                 key="published", kind="event", evidence="复核输出事件的可见状态")]
        report = self.paired_measurement("[]")
        self.assertEqual(report["projectDelivery"]["status"], "REVIEW")
        row, = report["scope"]["effectCoverage"]
        self.assertEqual((row["status"], row["channel"]), ("MISSING", "fact:output"))
        self.assertIn("effect-coverage", report["projectDelivery"]["reasons"])

    def test_iteration_can_complete_missing_call_effect_without_replacing_source(self):
        import assessment
        self.options["sourceEffects"] = [
            dict(caseId="sum", file="total.py", sha256=sha(self.p.src), line=1, factRef="output",
                 key="published", kind="event", evidence="复核输出事件的可见状态")]
        report = self.paired_measurement("[]", delayed_effect=True)
        self.assertEqual(report["projectDelivery"]["status"], "REVIEW", report["projectDelivery"])
        self.assertEqual(report["iteration"]["pendingHits"], [])
        self.assertTrue(report["iteration"]["pendingBehavior"][0]["needsSource"])
        path = self.p.home / "review.json"
        put(path, report)
        self.source_probe.with_name("ready").touch()
        self.assertEqual(self.control("iterate", "--assessment", path)["result"], "WORK_READY")
        self.p.finish(get(self.p.root / "work_packet.json")["sliceId"])
        final = assessment.slices(self.p.profile)
        self.assertEqual(final["scope"]["effectCoverage"][0]["status"], "VERIFIED")
        self.assertEqual(report["engineering"]["sourceBaselines"], final["engineering"]["sourceBaselines"])
        self.assertEqual(len(final["engineering"]["sourceExtensions"]), 1)
        self.assertNotIn("effect-coverage", final["projectDelivery"]["reasons"])
        self.assertEqual(final["iterationProgress"]["remaining"], [])

    def paired_measurement(self, arguments, *, delayed_effect=False):
        import assessment
        self.prepare_trace_probe()
        self.options["targetBindings"] = {"output": [dict(file="total.js", symbol="module.exports")]}
        self.case["channels"] = ["logic", "fact:output"]
        self.source_probe.write_text(self.source_probe.read_text().replace(
            'count = len(actual.splitlines())',
            'count = len(actual.splitlines())\nrow["observations"]["fact:output"] = actual\n'
            'fact["observedSha256"] = hashlib.sha256(json.dumps(actual).encode()).hexdigest()'))
        instrumented = PROBE.replace("const actual = require('./total');", """
  const actual = require('./total');
  const sha = x => require('crypto').createHash('sha256').update(x).digest('hex');
  const hit = {file:'total.js', symbol:'module.exports', count:1, line:1, calls:[{arguments:[]}],
    sha256:sha(fs.readFileSync('./total.js')), observedSha256:sha(JSON.stringify(String(actual)))};
""").replace("observations:{logic:", """
      targetTrace:{...path.targetTrace, hits:{output:[hit]},runId:side + path.caseId + req.verificationId},
      observations:{'fact:output':side === 'source' ? baseline : String(actual),logic:""")
        if delayed_effect:
            self.source_probe.write_text(self.source_probe.read_text().replace(
                "dict(arguments=[])", "dict(arguments=[], effects=dict(published=actual if "
                "pathlib.Path(__file__).with_name('ready').exists() else None))"))
            instrumented = instrumented.replace("arguments:[]", "arguments:[],effects:{published:String(actual)}")
        with patch(__name__ + ".PROBE", instrumented.replace("arguments:[]", "arguments:" + arguments)):
            self.draft()
        self.control("init")
        root = self.p.root
        shutil.copy2(root / "assets/check.js", self.p.target / "check.js")
        self.p.finish(get(root / "work_packet.json")["sliceId"])
        return assessment.slices(self.p.profile)

    def test_iteration_recollects_pending_source_hits_without_a_plan_change(self):
        import assessment
        self.prepare_trace_probe(delayed=True)
        self.draft()
        self.control("init")
        root = self.p.root
        packet = get(root / "work_packet.json")
        shutil.copy2(root / "assets/check.js", self.p.target / "check.js")
        self.p.finish(packet["sliceId"])
        report = assessment.slices(self.p.profile)
        self.assertIn("source-execution", report["projectDelivery"]["reasons"])
        self.assertEqual(report["iteration"]["pendingHits"][0]["factRef"], "output")
        path = self.p.home / "review.json"
        put(path, report)
        self.source_probe.with_name("ready").touch()
        self.assertEqual(self.control("iterate", "--assessment", path)["result"], "WORK_READY")
        self.assertEqual(self.control("resume")["result"], "WORK_READY")
        self.p.finish(packet["sliceId"])
        final = assessment.slices(self.p.profile)
        self.assertEqual(final["scope"]["factCoverage"][0]["status"], "VERIFIED")
        self.assertEqual(final["engineering"]["sourceExtensions"][0]["receipt"]["sourceHits"], ["output"])
        self.assertEqual(report["engineering"]["sourceBaselines"], final["engineering"]["sourceBaselines"])
        self.assertNotIn("source-execution", final["projectDelivery"]["reasons"])

    def test_source_drift_on_a_supplementary_channel_cannot_be_rebased(self):
        self.generate()
        self.source_probe.write_text(self.source_probe.read_text().replace(
            "observations={", "observations={'extra':len(req['observationChannels']), 'new':1,"))
        plan = self.draft()
        self.control("init")
        path = plan["paths"][0]
        path["channels"] = [*path["channels"], "extra"]
        self.assertEqual(self.revise_paths(plan)["result"], "WORK_READY")
        path["channels"].append("new")
        self.assertIn("changed source observation", self.revise_paths(plan, code=2))

    def test_added_channel_becomes_part_of_the_next_source_baseline(self):
        import assessment
        self.generate()
        self.source_probe.write_text(self.source_probe.read_text().replace(
            "observations={", "observations={'count':len(req['input']),"))
        plan = self.draft()
        root = self.p.root
        path = plan["paths"][0]
        asset = root / "assets/check.js"
        asset.write_text(PROBE.replace("observations:{", "observations:{count:path.input.length,"))
        path["assets"][0]["sha256"] = sha(asset)
        put(self.plan_file, plan)
        self.control("init")
        path["channels"] = [*path["channels"], "count"]
        self.assertEqual(self.revise_paths(plan)["result"], "WORK_READY")
        path["expected"] = dict(path["expected"], count=3)
        self.assertEqual(self.revise_paths(plan)["result"], "WORK_READY")
        self.control("recover")
        shutil.copy2(asset, self.p.target / "check.js")
        self.p.finish(get(root / "work_packet.json")["sliceId"])
        report = assessment.slices(self.p.profile)
        self.assertEqual(report["evidenceStatus"], "CURRENT")
        original = report["engineering"]["sourceBaselines"][path["id"]]
        first, second = report["engineering"]["sourceExtensions"]
        self.assertNotEqual(original["observedSha256"], first["receipt"]["observedSha256"])
        self.assertEqual(first["receipt"]["observedSha256"], second["receipt"]["observedSha256"])

    def test_approved_stronger_check_retains_sample_and_requires_independent_source(self):
        import assessment
        self.generate()
        self.case["channels"] = ["logic", "count"]
        self.source_probe.write_text(self.source_probe.read_text().replace(
            "observations={", "observations={'count':len(req['input']),"))
        plan = self.draft()
        root = self.p.root
        asset = root / "assets/check.js"
        asset.write_text(PROBE.replace("observations:{", "observations:{count:path.input.length,"))
        path = plan["paths"][0]
        path["assets"][0]["sha256"] = sha(asset)
        put(self.plan_file, plan)
        self.control("init")
        baseline = get(root / "slice-route.json")["sourceBaselines"]
        path["expected"] = dict(path["expected"], count=4)
        self.assertIn("source baseline conflicts", self.revise_paths(plan, code=2))
        path["expected"]["count"] = 3
        self.assertEqual(self.revise_paths(plan)["result"], "WORK_READY")
        path["expected"].pop("count")
        self.assertIn("retain frozen path checks", self.revise_paths(plan, code=2))
        self.control("recover")
        shutil.copy2(asset, self.p.target / "check.js")
        self.p.finish(get(root / "work_packet.json")["sliceId"])
        report = assessment.slices(self.p.profile)
        self.assertEqual(report["engineering"]["sourceBaselines"], baseline)
        extra, = report["engineering"]["sourceExtensions"]
        self.assertEqual(extra["pathId"], path["id"])
        self.assertEqual(report["frozenPaths"], dict(declared=1, passed=1))
        (root / extra["receipt"]["path"]).write_text("{}")
        self.assertEqual(assessment.slices(self.p.profile)["evidenceStatus"], "STALE")

    def test_approved_additional_path_gets_a_fresh_baseline_and_full_reaudit(self):
        import assessment
        self.generate()
        plan = self.draft()
        self.control("init")
        root = self.p.root
        route = sha(root / "slice-route.json")
        old, = plan["paths"]
        plan["paths"].append(dict(old, id="extra"))
        self.assertEqual(self.revise_paths(plan)["result"], "WORK_READY")
        self.assertEqual(sha(root / "slice-route.json"), route)
        self.control("recover")
        shutil.copy2(root / "assets/check.js", self.p.target / "check.js")
        self.p.finish(get(root / "work_packet.json")["sliceId"])
        report = assessment.slices(self.p.profile)
        self.assertEqual(report["frozenPaths"], dict(declared=2, passed=2))
        baselines = report["engineering"]["sourceBaselines"]
        self.assertEqual(set(baselines), {old["id"], "extra"})
        self.assertNotEqual(baselines[old["id"]]["sha256"], baselines["extra"]["sha256"])
        (root / baselines["extra"]["path"]).write_text("{}")
        self.assertEqual(assessment.slices(self.p.profile)["evidenceStatus"], "STALE")
        self.assertIn("frozen input changed", self.control("resume", code=2))

    def test_reviewed_revision_cannot_replace_an_existing_source_sample(self):
        self.generate()
        plan = self.draft()
        self.control("init")
        plan["paths"][0]["id"] = "replacement"
        self.assertIn("retain frozen planned path", self.revise_paths(plan, code=2))
        self.assertEqual(self.control("resume")["result"], "WORK_READY")

    def test_revision_cannot_add_a_second_oracle_under_a_planned_case(self):
        self.generate()
        plan = self.draft()
        self.control("init")
        plan["paths"].append(dict(plan["paths"][0], id="extra", expected=dict(logic=999)))
        self.assertIn("missing planned test path", self.revise_paths(plan, code=2))

    def test_revision_cannot_discard_planning_and_reopens_declared_consumers(self):
        self.generate()
        self.req["cases"].append(dict(self.case, id="consumer", feature="display"))
        self.options["checks"]["consumer"] = self.options["checks"]["sum"]
        self.options["target"]["decisions"] = dict(sum=dict(
            strategy="IMPLEMENT", regressionCaseIds=["consumer"], reason="shared amount"))
        plan = self.draft()
        for task in plan["tasks"]:
            task.update(author="worker", dimensions=plan["tasks"][0]["dimensions"],
                        writeFiles=["total.js", "check.js"])
        put(self.plan_file, plan)
        self.control("init")
        root = self.p.root
        state = get(root / "execution_state.json")
        contract = get(self.contract)
        put(root / "candidate.json", contract)
        change = dict(id="change", author="worker", reviewer="reviewer", reason="extend writer",
                      evidence="assessment", rollback="restore writer", candidateSha256=gov.digest(contract),
                      affectedAcceptanceIds=["sum"])
        change.update({k: state[k] for k in ("revision", "contractSha256", "planSha256")})
        next(t for t in plan["tasks"] if t["acceptanceId"] == "sum")["writeFiles"].append("extra.js")
        request = root / "request.json"
        for candidate, code in [(dict(plan, planning={}), 2), (plan, 0)]:
            put(root / "candidate-plan.json", candidate)
            put(request, dict(change, newPlanSha256=gov.digest(candidate)))
            result = self.control("revise", "--change", request, code=code)
            if code:
                self.assertIn("planning baseline changed", result)
            else:
                self.assertCountEqual(result["invalidatedSliceIds"], [t["sliceId"] for t in plan["tasks"]])

    def test_reopened_consumers_include_dependents_and_terminate_on_cycles(self):
        decisions = dict(a=dict(regressionCaseIds=["b"]), b=dict(regressionCaseIds=["a"]))
        model = dict(ownerByAcceptance=dict(a="first", b="second"),
                     sliceById={x: dict(dependsOn=["second"] if x == "third" else [])
                                for x in ("first", "second", "third", "other")},
                     plan=dict(planning=dict(target=dict(decisions=decisions))))
        self.assertEqual(migration_loop._dependents(model, {"first"}), {"first", "second", "third"})

    def test_target_drift_requires_another_review(self):
        dest = self.p.target / "starter.js"
        dest.write_text("module.exports = []")
        self.options["target"] = dict(mode="scaffold")
        self.draft()
        dest.write_text("module.exports = {}")
        self.assertIn("planning baseline changed", self.control("init", code=2))

    def test_generated_contract_requires_explicit_checks(self):
        self.contract.unlink()
        put(self.p.profile, self.p.cfg)
        self.assertIn("planning.checks", self.control("plan", code=2))
        self.assertFalse(self.contract.exists())
        self.assertFalse(self.plan_file.exists())

    def test_missing_acceptance_is_not_silently_dropped(self):
        self.req["cases"].append(dict(self.case, id="other"))
        put(self.p.profile, self.p.cfg)
        self.assertIn("acceptance IDs", self.control("plan", code=2))

    def test_protected_reuse_requires_matching_ledger_symbol(self):
        dest = self.p.target / "total.js"
        dest.write_text("exports.add = (x,y) => x+y")
        self.options["target"] = dict(decisions=dict(sum=dict(strategy="REUSE", file="total.js",
                                                               symbol="add", reason="tested adder")))
        plan = self.draft()
        plan["tasks"][0]["writeFiles"] = ["check.js"]
        put(self.plan_file, plan)
        self.control("init")
        shutil.copy2(self.p.root / "assets/check.js", self.p.target / "check.js")
        self.assertEqual("WORK_READY", self.control("resume")["result"])
        packet = get(self.p.root / "work_packet.json")
        self.assertEqual(packet["planning"]["protectedFiles"], ["total.js"])
        entries = {"sum": {"targets": [{"path": "total.js", "symbol": "other"}]}}
        with self.assertRaisesRegex(ValueError, "not implemented"):
            slice_planning.verify_targets(plan, self.p.target, entries, ["sum"], self.p.root)
        entries["sum"]["targets"][0]["symbol"] = "add"
        slice_planning.verify_targets(plan, self.p.target, entries, ["sum"], self.p.root)
        entries["sum"]["targets"] = [dict(file="total.js", symbol="add")]
        slice_planning.verify_targets(plan, self.p.target, entries, ["sum"], self.p.root)
        entries["sum"]["targets"][0]["sha256"] = "1" * 64
        with self.assertRaisesRegex(ValueError, "not implemented"):
            slice_planning.verify_targets(plan, self.p.target, entries, ["sum"], self.p.root)
        entries["sum"]["targets"][0]["path"] = "alias.js"
        with self.assertRaisesRegex(ValueError, "conflicting ledger target"):
            slice_planning.verify_targets(plan, self.p.target, entries, ["sum"], self.p.root)

    def test_check_script_and_its_alias_cannot_establish_a_new_implementation(self):
        plan = self.draft()
        shutil.copy2(self.p.root / "assets/check.js", self.p.target / "check.js")
        os.link(self.p.target / "check.js", self.p.target / "total.js")
        for name in ("check.js", "total.js"):
            entries = {"sum": {"targets": [dict(path=name, symbol="probe")]}}
            with self.assertRaisesRegex(ValueError, "not implemented"):
                slice_planning.verify_targets(plan, self.p.target, entries, ["sum"], self.p.root)

    def test_another_acceptances_write_cannot_prove_this_implementation(self):
        plan = self.draft()
        plan["tasks"].append(dict(acceptanceId="other", writeFiles=["other.js"]))
        (self.p.target / "other.js").write_text("module.exports = true")
        entries = {"sum": {"targets": [dict(path="other.js", symbol="module.exports")]}}
        with self.assertRaisesRegex(ValueError, "not implemented"):
            slice_planning.verify_targets(plan, self.p.target, entries, ["sum"], self.p.root)

    def test_generated_check_cannot_be_substituted_before_freeze(self):
        self.generate()
        self.draft()
        contract = get(self.contract)
        contract["acceptanceItems"][0]["validation"][0]["command"] = "node other.js"
        contract["slices"][0]["gates"][0]["command"] = "node other.js"
        put(self.contract, contract)
        self.assertIn("planning.checks", self.control("init", code=2))

    def test_supplied_contract_needs_independent_matching_oracle_and_anchor(self):
        p = self.p
        put(p.profile, p.cfg)
        oracle = p.contract["acceptanceItems"][0]["validation"][0]["oracle"]
        oracle["expected"] = 0
        put(self.contract, p.contract)
        self.assertIn("oracle differs", self.control("plan", code=2))
        oracle["expected"] = p.expected
        extra = p.source / "other.py"
        extra.write_text("print('other')")
        p.contract["sourceEvidence"][0].update(path=extra.name, sha256=sha(extra))
        put(self.contract, p.contract)
        self.assertIn("missing planned source", self.control("plan", code=2))

    def test_ui_must_contract_real_visual_comparison(self):
        self.case["ui"] = True
        self.p.cfg["policy"] = dict(viewport=dict(width=100, height=125))
        put(self.p.profile, self.p.cfg)
        self.assertIn("visual facet", self.control("plan", code=2))
        self.p.contract["acceptanceItems"][0]["validation"][0]["kind"] = "ui-runtime"
        put(self.contract, self.p.contract)
        self.case["facets"] = {"visual": dict(page="total", state="result", coverage="viewport",
                                               baseline="reference")}
        self.case["observationSources"] = {"source": {"ui": ["channel:tree", "treeOrigin"]}}
        plan = self.draft()
        path = plan["paths"][0]
        self.assertEqual(path["observationSources"]["source"]["ui"], ["tree", "treeOrigin"])
        self.assertEqual(path["facets"], self.case["facets"])
        self.assertEqual(path["viewport"], self.p.cfg["policy"]["viewport"])
        del path["facets"]["visual"]
        put(self.plan_file, plan)
        self.assertIn("missing planned test path", self.control("init", code=2))

    def test_reviewed_case_sample_is_pinned_before_projecting_to_paths(self):
        sample = self.p.profile.parent / "values.json"
        record = dict(caseId="sum", source="document", purpose="check", data=dict(raw=[2, 4, 9]))
        put(sample, record)
        self.case.update(input={"values": record["data"]["raw"]}, inputBinding=dict(
            path=sample.name, sha256=sha(sample), source="document", purpose="check", fields={"values":"raw"}))
        plan = self.draft()
        self.assertNotEqual(plan["paths"][0]["id"], record["caseId"])
        self.assertEqual(plan["paths"][0]["input"], self.case["input"])
        self.assertEqual("WORK_READY", self.control("init")["result"])
        put(sample, dict(record, caseId=plan["paths"][0]["id"]))
        self.assertIn("frozen input changed", self.control("resume", code=2))
