"""独立检查与执行入口使用同一份源端事实。"""
import hashlib
import json
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest

from projects import prepare
import test_detached as detached


CLI = Path(__file__).resolve().parents[1] / "x2x-migration/x2x-migration-orchestrator/scripts/x2x.py"


def sha(file):
    return hashlib.sha256(file.read_bytes()).hexdigest()


class SourceEntry(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name).resolve()
        self.project = prepare("price", self.root / "example")
        self.profile = self.project / "profile.json"
        self.cases = self.project / "docs/cases.json"
        file = self.project / "source/price.py"
        inventory = self.project / "source-facts.json"
        fact = dict(id="rule", kind="logic", file="price.py", line=2, symbol="max",
                    required=True, sha256=sha(file))
        inventory.write_text(json.dumps(dict(facts=[fact])))
        cfg = json.loads(self.profile.read_text())
        cfg["sourceCoverage"] = dict(files=["price.py"], inventories=[
            dict(path=inventory.name, sha256=sha(inventory))
        ])
        self.profile.write_text(json.dumps(cfg))

    def cli(self, command, *args, code=0):
        result = subprocess.run([sys.executable, "-B", str(CLI), command, str(self.profile),
                                 *map(str, args)], text=True, capture_output=True, timeout=30, cwd=self.root)
        self.assertEqual(result.returncode, code, result.stderr or result.stdout[:500])
        return json.loads(result.stdout)

    def test_coverage_rejects_stale_or_ambiguous_inventories_but_discovery_is_independent(self):
        cfg = json.loads(self.profile.read_bytes())
        selected = next(i for i in cfg["inputs"] if i["kind"] == "cases")
        selected["sha256"] = sha(self.cases)
        rows = json.loads(self.cases.read_bytes())
        rows[1]["factRefs"] = ["rule"]
        self.cases.write_text(json.dumps(rows))
        for diagnostic in ("pinned input changed", "supply a normalized case inventory"):
            self.profile.write_text(json.dumps(cfg))
            for mode in ("coverage", "check"):
                proc = subprocess.run([sys.executable, "-B", str(CLI), mode, str(self.profile)],
                                      text=True, capture_output=True, timeout=30, cwd=self.root)
                self.assertEqual(proc.returncode, 2)
                self.assertIn(diagnostic, proc.stderr)
            self.assertEqual(self.cli("coverage", "--discover")["summary"]["required"], 1)
            selected["sha256"] = sha(self.cases)
            cfg["inputs"].append(dict(selected))

    def test_discover_account_and_run(self):
        original = self.cases.read_bytes()
        self.cases.unlink()
        report = self.cli("coverage", "--discover")
        self.assertEqual(report["candidates"][0]["factRefs"], ["rule"])
        self.assertFalse(self.cases.exists())
        self.cases.write_bytes(original)
        self.assertEqual(self.cli("coverage", code=2)["status"], "GAPS")
        blocked = self.root / "blocked"
        self.assertEqual(self.cli("run", "--out", blocked, code=2)["status"], "BLOCKED")
        self.assertFalse((blocked / "attempt-01").exists())
        rows = json.loads(original)
        rows[1]["factRefs"] = ["rule"]
        self.cases.write_text(json.dumps(rows))
        covered = self.cli("coverage")
        self.assertEqual(covered["status"], "ACCOUNTED")
        self.assertEqual(covered["mappings"]["rule"], ["CASE-2"])
        out = self.root / "verified"
        self.assertEqual(self.cli("run", "--out", out)["status"], "PASS")
        self.assertTrue((out / "attempt-02/audit/response.json").is_file())


class SliceSourceEntry(unittest.TestCase):
    def test_installed_plan_requires_accounted_facts_and_pins_inventory(self):
        project = detached.Detached()
        self.addCleanup(project.doCleanups)
        project.setUp()
        inventory = project.profile.parent / "facts.json"
        fact = dict(id="total", kind="logic", file=project.src.name, line=1,
                    symbol="sum", required=True, sha256=project.original)
        detached.put(inventory, dict(facts=[fact]))
        project.cfg["sourceCoverage"] = dict(files=[project.src.name], inventories=[
            dict(path=inventory.name, sha256=sha(inventory))
        ])
        detached.put(project.profile, project.cfg)
        plan_path = Path(project.control("plan")["path"])
        discovery = detached.get(project.root / "source-candidates.json")
        self.assertEqual(discovery["candidates"][0]["factRefs"], ["total"])
        plan = detached.get(plan_path)
        plan["testDesigner"] = "designer"
        task = plan["tasks"][0]
        task.update(author="implementer", writeFiles=["total.js"], requirement="sum all inputs",
                    scenario="three values", dimensions=dict.fromkeys(task["dimensions"], "CLI sum"))
        plan["paths"][0].update(steps=["run check.js"], assertion=project.expected)
        detached.put(plan_path, plan)
        self.assertIn("unresolved source facts", project.control("init", code=2))
        state_path = project.root / "execution_state.json"
        self.assertFalse(state_path.exists())
        task["factRefs"] = ["total"]
        detached.put(plan_path, plan)
        report = project.call("coverage", project.profile, "--plan", plan_path)
        self.assertEqual(report["mappings"], {"total": [task["id"]]})
        # The global evidence inventory alone cannot justify an unrelated task.
        other = project.source / "other.txt"
        other.write_text("unrelated")
        project.contract["sourceEvidence"].append(dict(id="other", path=other.name, sha256=sha(other)))
        project.contract["acceptanceItems"][0]["sourceEvidenceIds"] = ["other"]
        detached.put(project.root / "migration_contract.json", project.contract)
        self.assertIn("outside acceptance evidence", project.control("init", code=2))
        project.contract["acceptanceItems"][0]["sourceEvidenceIds"] = ["S"]
        detached.put(project.root / "migration_contract.json", project.contract)
        self.assertEqual(project.control("init")["result"], "WORK_READY")
        stamp = detached.get(state_path)["coverageSha256"]
        frozen = project.root / "frozen" / (stamp + ".json")
        self.assertEqual(sha(frozen), stamp)
        self.assertEqual(detached.get(frozen), report)
        project.control("status")
        detached.put(inventory, dict(facts=[]))
        self.assertIn("frozen input changed", project.control("status", code=2))
