"""同一条真实验证命令覆盖两个样本，按路径归因并复验原始记录。"""
import json
from pathlib import Path
import shlex
import shutil
import sys
import unittest

import test_detached
from test_detached import get, put, sha


PROBE = """
import hashlib
import json
import os
from pathlib import Path
import subprocess
import sys

request = json.loads(Path(os.environ["X2X_EVIDENCE_REQUEST"]).read_bytes())
root = Path(request["root"])
token = request["verificationId"]
if (root / "probe_crash").exists():
    sys.exit(7)

def store(name, data):
    file = root / "captures" / token / name
    file.parent.mkdir(parents=True, exist_ok=True)
    with file.open("xb") as fp:
        fp.write(data)
    return dict(path=file.relative_to(root).as_posix(), sha256=hashlib.sha256(data).hexdigest())

source = Path.cwd().parent / "before" / "total.py"
target = Path("total.js")
rows = {}
for case in request["paths"]:
    pid = case["caseId"]
    rows[pid] = {}
    for side in ("source", "target"):
        command = [sys.executable, str(source)] if side == "source" else ["node", str(target)]
        total = int(subprocess.check_output([*command, case["input"]["action"]]))
        run = pid + side + token
        row = dict(verificationId=token, side=side, caseId=pid, consumedInput=case["input"])
        if case["tree"]:
            fault = side == "target" and (root / "disabled").exists()
            tree = dict(id="total", clickable=total > 0 and not fault)
            row.update(runId=run, tree=store(side + ".json", json.dumps(tree).encode()))
        else:
            if REUSE and side == "target":
                run = "reused-target-run"
            build = store(side + ".build", (source if side == "source" else target).read_bytes())
            event = dict(triggerId="compute", runId=run, channel="result", at=2,
                         payload={"sum": total})
            row.update(build=build, behaviorEvidence=dict(
                verificationId=token, caseId=pid, side=side, runId=run,
                inputSha256=case["inputSha256"], buildSha256=build["sha256"],
                triggerId="compute", triggerAt=1, events=[event],
                channels={"result": dict(enabled=True, source="stdout", start=0, end=3)}))
        rows[pid][side] = row
if (root / "probe_incomplete").exists():
    del rows["B"]
Path(request["output"]).write_text(json.dumps(rows))
"""


class SliceEvidence(unittest.TestCase):
    def setUp(self):
        # Reuse the installed-package fixture without inheriting its unrelated tests.
        env = self.env = test_detached.Detached()
        self.addCleanup(env.doCleanups)
        env.setUp()
        self.root = env.root
        self.state = self.root / "execution_state.json"
        self.cmd = [sys.executable, "-B", "probe.py"]
        env.contract["slices"][0]["gates"][0]["command"] = shlex.join(self.cmd)
        env.contract["acceptanceItems"][0]["validation"][0]["command"] = shlex.join(self.cmd)
        put(self.root / "migration_contract.json", env.contract)

    def freeze(self, reuse=False, attempts=3, configure=None):
        path = Path(self.env.control("plan")["path"])
        plan = get(path)
        plan["testDesigner"] = "designer"
        task = plan["tasks"][0]
        task.update(author="writer", writeFiles=["total.js", "probe.py"],
                    requirement="calculate and present total", scenario="inspect and submit")
        task["dimensions"] = dict.fromkeys(task["dimensions"], "N/A: isolated calculation")
        task["dimensions"].update(logic="sum of inputs", ui="total control")
        probe = self.root / "assets/probe.py"
        probe.parent.mkdir()
        probe.write_text(PROBE.replace("REUSE", str(reuse)))
        base = dict(plan["paths"][0], assets=[dict(path="assets/probe.py", sha256=sha(probe),
                                                  target="probe.py")])
        plan["paths"] = [
            dict(base, id="A", input={"action": "inspect"}, steps=["inspect control"],
                 assertion="total can be clicked", interactionCoverage={}),
            dict(base, id="B", input={"action": "submit"}, steps=["submit values"],
                 assertion="sum emitted once", behaviorEvidence=dict(
                     channels={"result": 1}, effects=[dict(channel="result", payload={"sum": 15})])),
        ]
        if configure:
            configure(plan, probe)
        put(path, plan)
        self.assertEqual(self.env.control("init", "--max-attempts", attempts)["result"], "WORK_READY")
        shutil.copy2(probe, self.env.target / "probe.py")

    def request(self, repaired):
        app = self.env.target / "total.js"
        value = "15" if repaired else "process.argv[2] === 'inspect' ? 0 : 15"
        app.write_text("console.log(" + value + ");\n")
        entry = dict(acceptanceId="sum", sliceId="calculate", status="implemented",
                     targets=[dict(path="total.js", symbol="console.log", sha256=sha(app))])
        put(self.root / "implementation_ledger.json", dict(artifactKind="implementation_ledger",
                                                           entries=[entry]))
        return self.env.control("request-validation")

    def check(self, ready, exit_code, command_exit=0):
        rev = ready["revision"]
        log = f"runs/{rev}.log"
        output = f"runs/{rev}.json"
        self.env.call("--artifact-root", self.root, "--cwd", self.env.target, "--id", "probe",
                      "--acceptance-id", "sum", "--acceptance-check-id", "compare",
                      "--kind", "integration-test", "--target", "cli", "--phase", "runtime",
                      "--log", log, "--output", output, "--revision", rev, "--", *self.cmd,
                      script="run_validation_check.py", code=exit_code)
        receipt = get(self.root / (log + ".receipt.json"))
        self.assertEqual(receipt["commandExitCode"], command_exit)
        check = get(self.root / output)
        self.assertEqual(check["exitCode"], exit_code)
        request = get(self.root / (log + ".request.json"))
        self.assertEqual({p["caseId"] for p in request["paths"]}, {"A", "B"})
        self.assertNotIn('"effects"', json.dumps(request))
        raw = self.root / receipt["observations"]["path"]
        self.assertEqual(sha(raw) if raw.exists() else None, receipt["observations"]["sha256"])
        item = dict(acceptanceId="sum", status="FAIL" if exit_code else "PASS",
                    checkIds=["probe"], responsibleLayer="logic", rerunCommands=[shlex.join(self.cmd)])
        if ready["result"] == "FINAL_VALIDATION_REQUIRED":
            result = Path(ready["resultPath"])
            put(result, dict(self.binding(), artifactKind="validation_result",
                            finalStatus=item["status"], checks=[check],
                            acceptanceResults=[dict(item, ownerSlice="calculate")]))
            return raw
        put(Path(ready["resultPath"]), dict(
            artifactKind="slice_validation_result", contractRef=get(self.state)["contractRef"],
            stateRevision=rev, sliceId="calculate", verdict="REJECT" if exit_code else "APPROVE",
            acceptanceResults=[item], checks=[check], proofs=[], externalBlockers=[], failureSignature=""))
        return raw

    def binding(self):
        state = get(self.state)
        return {key: state[key] for key in ("revision", "planSha256", "contractSha256")}

    def verify(self, ready, code=0):
        return self.env.control("verify-current", "--result", ready["resultPath"], code=code)

    def reject_first(self):
        ready = self.request(repaired=False)
        raw = self.check(ready, 1)
        self.assertEqual(self.verify(ready)["result"], "WORK_READY")
        pending = get(self.state)["pendingReplays"]
        self.assertEqual([row["pathId"] for row in pending], ["A"])
        self.assertEqual(pending[0]["route"], "IMPLEMENTATION")
        groups = get(self.root / "work_packet.json")["repairGroups"]
        self.assertEqual(len(groups), 1)
        self.assertEqual(groups[0]["paths"], pending)
        return get(raw)

    def test_probe_crash_and_partial_report_leave_retryable_failures(self):
        self.freeze()
        for flag, expected, command_exit in (("probe_crash", 7, 7), ("probe_incomplete", 2, 0)):
            fault = self.root / flag
            fault.touch()
            ready = self.request(repaired=True)
            raw = self.check(ready, expected, command_exit)
            if flag == "probe_crash":
                self.assertFalse(raw.exists())
                put(raw, {})
                self.assertIn("invalid raw evidence", self.verify(ready, code=2))
                raw.unlink()
            self.assertEqual(self.verify(ready)["result"], "WORK_READY")
            pending = get(self.state)["pendingReplays"]
            self.assertEqual({(p["pathId"], p["route"], p["attempts"]) for p in pending},
                             {("A", "TEST", 0), ("B", "TEST", 0)})
            fault.unlink()
        ready = self.request(repaired=True)
        self.check(ready, 0)
        self.assertEqual(self.verify(ready)["result"], "FINAL_READY")
        self.assertEqual(get(self.state)["pendingReplays"], [])

    def test_repair_one_path_replays_both_with_new_runs(self):
        self.freeze()
        first = self.reject_first()
        rows = get(self.state)["workflowFeedback"]
        self.assertEqual((rows["A"]["status"], rows["B"]["status"]), ("FAIL", "PASS"))
        decision = rows["A"]["receipts"][0]["reply"]["result"]["rows"]["A"]
        self.assertIn("interactions", decision["repairChannels"])
        ready = self.request(repaired=True)
        retry = get(self.check(ready, 0))
        for pid in ("A", "B"):
            for side in ("source", "target"):
                old, new = first[pid][side], retry[pid][side]
                self.assertEqual(old["consumedInput"], new["consumedInput"])
                self.assertNotEqual(old["verificationId"], new["verificationId"])
                self.assertNotEqual(old.get("behaviorEvidence", old)["runId"],
                                    new.get("behaviorEvidence", new)["runId"])
        self.assertEqual(self.verify(ready)["result"], "FINAL_READY")
        self.assertEqual(get(self.state)["pendingReplays"], [])

    def test_repeated_final_failure_retains_sample_through_replan_and_audit(self):
        self.freeze(attempts=2)
        fault = self.root / "disabled"
        for count, expected in enumerate(("WORK_READY", "NEEDS_REPLAN"), 1):
            ready = self.request(repaired=True)
            self.check(ready, 0)
            self.assertEqual(self.verify(ready)["result"], "FINAL_READY")
            if count > 1:
                self.assertTrue(get(self.state)["pendingReplays"][0]["final"])
            fault.touch()
            final = self.env.control("request-final-validation")
            self.check(final, 1)
            outcome = self.env.control("apply-final-result", "--result", final["resultPath"])
            self.assertEqual(outcome["result"], expected)
            pending = get(self.state)["pendingReplays"]
            self.assertEqual([(r["pathId"], r["attempts"]) for r in pending], [("A", count)])
            fault.unlink()

        diag = self.root / "diagnosis.json"
        put(diag, dict(self.binding(), acceptanceIds=["sum"], confidence="suspected",
                       symptom="disabled", hypothesis="late load", owner="ui",
                       evidence="control tree", nextAction="check readiness"))
        self.env.control("replan", "--diagnosis", diag, "--strategy", "bind after load")
        self.assertEqual(get(self.state)["pendingReplays"][0]["firstFailure"], pending[0]["firstFailure"])
        ready = self.request(repaired=True)
        self.check(ready, 0)
        self.assertEqual(self.verify(ready)["result"], "FINAL_READY")
        final = self.env.control("request-final-validation")
        raw = self.check(final, 0)
        result = Path(final["resultPath"])
        audit = dict(self.binding(), auditor="reviewer", taskIds=["TASK-sum"], status="PASS",
                     resultSha256=sha(result), openFindings=[])
        for key, name in (("inventory", "implementation_ledger.json"), ("reuse", "migration_contract.json"),
                          ("regression", get(result)["checks"][0]["logPath"])):
            audit[key] = dict(path=name, sha256=sha(self.root / name))
        put(self.root / "audit.json", audit)
        original = raw.read_bytes()
        raw.write_bytes(original + b" ")
        self.assertIn("invalid raw evidence", self.env.control(
            "apply-final-result", "--result", result, code=2))
        raw.write_bytes(original)
        self.assertEqual("COMPLETE", self.env.control("apply-final-result", "--result", result)["result"])
        self.assertEqual(get(self.state)["pendingReplays"], [])

    def test_tampered_raw_or_tree_cannot_approve(self):
        self.freeze()
        self.reject_first()
        ready = self.request(repaired=True)
        raw = self.check(ready, 0)
        tree = self.root / get(raw)["A"]["target"]["tree"]["path"]
        for path, message in ((raw, "invalid raw evidence"), (tree, "unresolved observation")):
            with self.subTest(path=path):
                original = path.read_bytes()
                path.write_bytes(original + b" ")
                self.assertIn(message, self.verify(ready, code=2))
                self.assertEqual([p["pathId"] for p in get(self.state)["pendingReplays"]], ["A"])
                path.write_bytes(original)

    def test_old_passing_sample_is_not_reusable_on_repair(self):
        self.freeze(reuse=True)
        self.reject_first()
        ready = self.request(repaired=True)
        self.check(ready, 2)
        self.assertIn("reused runId", (self.root / f"runs/{ready['revision']}.log").read_text())
        self.assertEqual(self.verify(ready)["result"], "WORK_READY")
        self.assertIn(("B", "TEST"), [(r["pathId"], r["route"]) for r in get(self.state)["pendingReplays"]])
