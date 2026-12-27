"""知识源、适配器与迁移流程的离线测试。"""
import json
from pathlib import Path
import shutil
import sys
import tempfile
import unittest

ROOT = Path(__file__).resolve().parents[1] / "x2x-migration/x2x-migration-orchestrator"
sys.path.insert(0, str(ROOT / "scripts"))
import x2x
import knowledge_router as router


class RouterTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.base = Path(tmp.name).resolve()
        self.project = self.base / "project"
        from projects import prepare
        prepare("price", self.project)
        self.profile = self.project / "profile.json"
        self.cfg = json.loads(self.profile.read_bytes())
        self.routing = self.cfg["routing"] = {}
        self.out = self.base / "result"

    def plan(self, strict=True):
        return router.resolve(self.cfg, [], self.project, {}, strict)

    def test_pair_workspace_isolation_and_trace(self):
        self.cfg["source"]["artifactId"] = "legacy"
        self.cfg["target"]["artifactId"] = "new-ui"
        self.profile.write_text(json.dumps(self.cfg))
        expected = {"source": "legacy", "target": "new-ui", "directory": ".legacy2new-ui"}
        self.assertEqual(self.plan()["artifactPair"], expected)
        roots = set()
        for _ in range(2):
            result = x2x.execute(self.profile, workspace=self.out)
            self.assertEqual(result["status"], "PASS")
            root = Path(result["runRoot"])
            self.assertEqual(root.parent, self.out / expected["directory"])
            self.assertEqual(result["artifactPair"], expected)
            self.assertEqual(json.loads((root / "result.json").read_bytes()), result)
            route = json.loads((root / "route.json").read_bytes())
            self.assertEqual(route["artifactPair"], expected)
            self.assertEqual(route["runRoot"], str(root))
            spec = root / "openspec/changes/migration"
            self.assertTrue((spec / "tasks.md").read_text().startswith("# 迁移任务"))
            self.assertIn("## ADDED Requirements", (spec / "specs/migration/spec.md").read_text())
            roots.add(root)
        self.assertEqual(len(roots), 2)

    def test_pair_rejects_invalid_ids_and_unsafe_outputs(self):
        for bad in ("", "../escape", "/tmp", "UPPER", "x" * 41, 2, None):
            self.cfg["source"]["artifactId"] = bad
            with self.assertRaisesRegex(ValueError, "artifactId"):
                self.plan()
        del self.cfg["source"]["artifactId"]
        with self.assertRaisesRegex(ValueError, "exactly one"):
            x2x.execute(self.profile, self.out, workspace=self.out)
        with self.assertRaisesRegex(ValueError, "outside input"):
            x2x.execute(self.profile, workspace=self.project)
        self.out.mkdir()
        link = self.out / self.plan()["artifactPair"]["directory"]
        link.symlink_to(self.base, target_is_directory=True)
        with self.assertRaisesRegex(ValueError, "symlink"):
            x2x.execute(self.profile, workspace=self.out)

    def test_local_provider_digest_and_scope(self):
        entry = dict(id="team",kind="wiki",path="docs/prd.md",match={"platform":"cli"},
                     side="target",required=True,stages=["generation"])
        self.routing["providers"] = [entry]
        docs = self.plan()["documents"]
        self.assertEqual([d["side"] for d in docs if d["id"]=="team"],["target"])
        entry["sha256"] = "invalid"
        with self.assertRaisesRegex(ValueError,"checksum"):
            self.plan()
        entry["path"] = "no-such-file"
        with self.assertRaisesRegex(ValueError,"unavailable"):
            self.plan()

    def test_environment_specificity_and_ambiguity(self):
        role = "source.build"
        original = self.cfg["plugins"].pop(role)
        env = dict(id="selected",side="source",match={"platform":"cli"},tools=["{python}"],
                   hooks={"build":original,"analyze":["must-not-override"]})
        self.routing["environments"] = [dict(id="default",side="both"),env]
        self.assertEqual("selected",self.plan()["environments"]["source"]["id"])
        self.assertEqual(original,self.cfg["plugins"][role])
        self.assertNotEqual(["must-not-override"],self.cfg["plugins"]["source.analyze"])
        env["tools"] = ["missing-x2x-tool-1234"]
        with self.assertRaisesRegex(ValueError,"missing environment tools"):
            self.plan()
        self.routing["environments"].append(dict(env,id="tie"))
        with self.assertRaisesRegex(ValueError,"ambiguous"):
            self.plan()

    def test_remote_is_opt_in_and_snapshot_is_pinned(self):
        script = self.project / "query.py"
        script.write_text(
            "import json,sys\nfrom pathlib import Path\n"
            "assert set(json.load(sys.stdin))=={'ends','topics','side'}\n"
            "Path('called').touch(exist_ok=False)\n"
            "print(json.dumps(dict(text='rule',citation='wiki://lib',version='7')))\n")
        self.routing["providers"] = [dict(id="remote",kind="mcp",side="target",
            command=["{python}","{base}/query.py"],stages=["generation"],version="7",required=True)]
        self.assertTrue(self.plan(False)["warnings"])
        with self.assertRaisesRegex(ValueError,"disabled"):
            self.plan()
        self.routing["allowNetwork"] = True
        x2x.save(self.profile,self.cfg)
        x2x.read_profile(self.profile)
        self.assertFalse(list(self.base.rglob("called")))
        result = x2x.execute(self.profile,self.out)
        self.assertEqual("PASS",result["status"])
        def get(file):
            return json.loads((self.out/file).read_bytes())
        doc = next(d for d in get("route.json")["documents"] if d["id"]=="remote")
        self.assertEqual(get("inputs.json")[doc["path"]],doc["sha256"])
        self.assertEqual(Path(doc["path"]).read_text(),"rule")
        self.assertNotIn(doc,get("analysis-source/request.json")["knowledge"])
        for attempt in ("attempt-01","attempt-02"):
            self.assertIn(doc,get(attempt+"/generate/request.json")["knowledge"])
        self.assertNotIn(doc,get("attempt-02/audit/request.json")["knowledge"])

    def test_required_invalid_reply_blocks_before_generation(self):
        self.routing.update(allowNetwork=True,providers=[
            dict(id="unverified",kind="web",command=["{python}","-c","print('{}')"],required=True)])
        x2x.save(self.profile,self.cfg)
        result = x2x.execute(self.profile,self.out)
        self.assertEqual(result["status"],"BLOCKED")
        self.assertIn("unverified",result["reason"])
        self.assertFalse((self.out / "attempt-01").exists())

    def test_same_document_once_in_cross_end_request(self):
        self.routing["providers"] = [dict(id="team",kind="wiki",path="docs/prd.md",side="both")]
        plan = self.plan()
        docs = router.for_hook({"documents":[]},plan,"generate")["documents"]
        self.assertEqual(len([d for d in docs if d["id"]=="team"]),1)
