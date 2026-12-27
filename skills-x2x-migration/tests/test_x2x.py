"""跨框架测试，无需外部网络、设备或用户配置。"""
import json
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import unittest

ROOT = Path(__file__).resolve().parents[1] / "x2x-migration/x2x-migration-orchestrator"
from projects import prepare
sys.path.insert(0,str(ROOT/"scripts"))
import x2x


class Workflow(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name).resolve()
        self.example = self.root / "example"
        prepare("price", self.example)
        self.config = self.example/"profile.json"
        self.cfg = json.loads(self.config.read_text())
        self.out = self.root/"run"

    def execute(self):
        x2x.save(self.config,self.cfg)
        return x2x.execute(self.config,self.out)

    def test_port_with_actual_mismatch_and_independent_rerun(self):
        before = x2x.manifest(self.example)
        result = x2x.execute(self.config,self.out)
        self.assertEqual(result["status"],"PASS",result)
        self.assertEqual(result["attempts"],2)
        gap = json.loads((self.out/"attempt-01/gaps.json").read_text())[0]
        self.assertEqual((gap["id"],gap["actual"],gap["expected"]), ("CASE-2",0,60))
        self.assertEqual(x2x.manifest(self.example),before)
        self.assertEqual(len(list((self.out/"openspec").rglob("*.md"))),6)
        self.assertTrue((self.out/"attempt-02/audit/response.json").exists())
        with self.assertRaises(FileExistsError):
            x2x.execute(self.config,self.out)

    def test_conflict_stops_before_generation(self):
        cases = self.example/"docs/cases.json"
        rows = json.loads(cases.read_text())
        rows[0]["expected"]["logic"] = -1
        x2x.save(cases,rows)
        self.cfg["onConflict"]="ask"
        result=self.execute()
        self.assertEqual(result["status"],"NEEDS_DECISION")
        self.assertFalse((self.out/"attempt-01").exists())

    def test_attempt_limit(self):
        self.cfg["maxAttempts"]=1
        self.assertEqual(self.execute()["status"],"NEEDS_REPLAN")
        self.assertFalse((self.out/"attempt-01/audit").exists())

    def test_wrong_asset_hash(self):
        self.cfg["knowledge"][0]["sha256"]="0"*64
        with self.assertRaisesRegex(ValueError,"input changed"):
            self.execute()

    def test_missing_target_channel(self):
        self.cfg["target"]["capabilities"].remove("api")
        with self.assertRaisesRegex(ValueError,"lacks required"):
            self.execute()

    def test_reject_self_audit(self):
        self.cfg["plugins"]["audit"]=self.cfg["plugins"]["generate"]
        with self.assertRaisesRegex(ValueError,"independent"):
            self.execute()

    def test_target_symbol_must_exist(self):
        p = self.example / "target_hook.cjs"
        p.write_text(p.read_text().replace("symbol:'payable'", "symbol:'missingName'"))
        result = self.execute()
        self.assertEqual(result["status"], "BLOCKED")
        self.assertIn("unresolved target symbol", result["reason"])
        self.assertFalse((self.out / "attempt-01/audit").exists())

    def test_required_channel_cannot_be_dropped(self):
        self.cfg["policy"]["requiredChannels"].append("resources")
        with self.assertRaisesRegex(ValueError, "missing policy channels"):
            self.execute()

    def test_no_execution_without_target_environment(self):
        self.cfg["plugins"]["target.prepare"] = [
            "{python}", "-c", "print('{\"ok\":false}')"
        ]
        result = self.execute()
        self.assertEqual(result["status"], "BLOCKED")
        self.assertTrue((self.out / "environment/target/response.json").exists())
        self.assertFalse((self.out / "baseline").exists())

    def test_logic_oracle_mandatory(self):
        path = self.example / "docs/cases.json"
        cases = json.loads(path.read_text())
        cases[0]["expected"] = {"api": ["subtotal","coupon","shipping"]}
        x2x.save(path, cases)
        with self.assertRaisesRegex(ValueError, "explicit logic assertion"):
            self.execute()

    def test_incomparable_input_does_not_trigger_repair(self):
        p=self.example/"target_hook.cjs"
        p.write_text(p.read_text().replace("consumedInput:Object.fromEntries(api.map((k,i)=>[k,args[i]]))","consumedInput:{}"))
        result=self.execute()
        self.assertEqual(result["status"],"BLOCKED")
        self.assertIn("incomparable input",result["reason"])

    def test_component_conversion_offline(self):
        # Check real generated JS event code against a minimal test double, never count it as browser proof.
        fixture = prepare("counter", self.example.parent / "counter")
        self.out.mkdir()
        shutil.copy2(fixture/"target/index.html",self.out/"index.html")
        proc=subprocess.run([sys.executable,str(fixture/"generate.py")],
                input=json.dumps(dict(source=str(fixture/"source"),target=str(self.out))),
                text=True,capture_output=True,check=True)
        self.assertTrue(json.loads(proc.stdout)["ok"])
        self.assertEqual((fixture/"source/plus.svg").read_bytes(),(self.out/"plus.svg").read_bytes())
        subprocess.run(["node","-e", """
          const fs=require('node:fs'),vm=require('node:vm'),assert=require('node:assert');
          const html=fs.readFileSync('index.html','utf8');
          assert(!html.includes(' onclick='));
          const button={},output={value:'1'};
          class HTMLElement {querySelector(s){return {button,output}[s]}}
          const customElements={define(id, C){assert.equal(id,'quantity-control');new C().connectedCallback()}};
          vm.runInNewContext(html.split('<script>')[1].split('</script>')[0],{HTMLElement,customElements});
          button.onclick();button.onclick();assert.equal(output.value,'3');
        """],cwd=self.out,check=True)
