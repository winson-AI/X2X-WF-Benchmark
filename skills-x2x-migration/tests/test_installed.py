"""独立项目与平铺安装目录下的公开命令行测试。"""
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch

ENTRY = Path(__file__).resolve().parents[1] / "x2x-migration/x2x-migration-orchestrator"
MANAGER = ENTRY.parent / "x2x-knowledge-manager"
sys.path.insert(0,str(ENTRY / "scripts"))
import skill_paths


class Installed(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.base = Path(temp.name).resolve()
        self.root = self.base / "my skills"
        self.entry = self.root / ENTRY.name
        shutil.copytree(ENTRY, self.entry, ignore=shutil.ignore_patterns("tests", "__pycache__"))
        from workflow_fixture import install_evaluator
        install_evaluator(self.root)
        self.target = self.root / MANAGER.name
        self.project = self.base / "project"
        from projects import prepare
        prepare("price", self.project)
        self.profile = self.project / "profile.json"
        self.cfg = json.loads(self.profile.read_bytes())

    def cli(self, *args, mode="route", expected=0, roots=""):
        self.profile.write_text(json.dumps(self.cfg))
        cmd = [sys.executable, "-B", str(self.entry / "scripts/x2x.py"), mode, str(self.profile), *args]
        proc = subprocess.run(cmd, cwd=self.project, env=dict(os.environ,X2X_SKILL_ROOTS=roots),
                              text=True, input="", capture_output=True, timeout=30)
        self.assertEqual(proc.returncode, expected, proc.stderr or proc.stdout[:500])
        return json.loads(proc.stdout) if expected!=2 else proc.stderr

    def test_single_run_does_not_require_slice_file_locks(self):
        shutil.copytree(MANAGER, self.target)
        code = ("import sys,runpy; sys.modules['fcntl']=None; "
                "sys.path.insert(0,sys.argv.pop(1)); sys.argv.pop(0); "
                "runpy.run_path(sys.argv[0],run_name='__main__')")
        scripts = self.entry / "scripts"
        cmd = [sys.executable, "-B", "-c", code, str(scripts), str(scripts / "x2x.py"),
               "check", str(self.profile)]
        proc = subprocess.run(cmd, cwd=self.project, capture_output=True, text=True, timeout=30)
        self.assertEqual(proc.returncode, 0, proc.stderr)
        self.assertEqual(json.loads(proc.stdout)["status"], "READY")

    def test_absent_is_actionable_and_does_not_run(self):
        out = self.base / "output"
        for mode in ("route","check","run"):
            r = self.cli("--out",str(out),mode=mode,expected=3)
            self.assertEqual(r["status"],"NEEDS_INSTALL")
            self.assertEqual(len(r["missingSkills"]),1)
            missing = r["missingSkills"][0]
            self.assertEqual(missing["skill"],MANAGER.name)
            self.assertEqual(missing["destination"],str(self.target))
            self.assertIn("contract",{i["rule"] for i in missing["matches"]})
            self.assertFalse(out.exists())
        self.cli("--install-from",str(MANAGER),expected=3)
        self.assertFalse(self.target.exists())

    def test_rejected_and_wrong_approval_do_not_install(self):
        req = self.cli(expected=3)["missingSkills"][0]
        with patch.object(skill_paths,"ENTRY",self.entry), patch("sys.stdin") as stdin:
            stdin.isatty.return_value = True
            stdin.readline.return_value = "no\n"
            with patch("sys.stderr"):
                self.assertFalse(skill_paths.install(req,MANAGER,None))
        self.cli("--install-from",str(MANAGER),"--approve-install","other",expected=2)
        self.assertFalse(self.target.exists())

    def test_approved_then_reroute_and_run(self):
        result = self.cli("--install-from",str(MANAGER),"--approve-install",MANAGER.name)
        self.assertEqual(result["status"],"READY")
        self.assertEqual(result["skills"][0]["root"],str(self.target))
        self.assertTrue(all(Path(d["path"]).is_relative_to(self.target) for d in result["documents"]))
        out = self.base/"result"
        self.assertEqual(self.cli("--out",str(out),mode="run")["status"],"PASS")
        pinned = json.loads((out/"inputs.json").read_bytes())
        for path in ("SKILL.md","knowledge/index.json","knowledge/common/capability-contract.md"):
            self.assertIn(str(self.target / path),pinned)

    def test_path_map_guard_and_integrity(self):
        custom = self.base / "provided"
        shutil.copytree(MANAGER, custom)
        self.cfg["routing"] = {"skillPaths":{MANAGER.name:str(custom/"SKILL.md")}}
        self.assertEqual(self.cli()["skills"][0]["root"], str(custom))
        (custom / "knowledge/common/capability-contract.md").write_text("changed")
        self.assertIn("checksum mismatch",self.cli(expected=2))
        (custom / "SKILL.md").write_text("---\nname: other\n---")
        self.assertIn("identity",self.cli(expected=2))
        self.assertFalse(self.target.exists())

    def test_unmatched_optional_and_required_indexes(self):
        team = self.base / "tenant" / "team-docs"
        provider = dict(id="team",kind="skill",side="target",skill=team.name,
                        index="refs/team.md",topics=["signin"])
        self.cfg["routing"] = dict(providers=[provider],skillRoots=["../tenant"])
        roots = str(MANAGER.parent)
        self.assertFalse(self.cli(roots=roots)["warnings"])
        self.cfg["routing"]["topics"] = ["signin"]
        self.assertEqual(self.cli(roots=roots,expected=3)["missingSkills"][0]["skill"],team.name)
        provider["required"] = False
        self.assertIn("team-docs",self.cli(roots=roots)["warnings"][0])
        (team/"refs").mkdir(parents=True)
        (team/"SKILL.md").write_text("---\nname: team-docs\n---")
        (team/"refs/team.md").write_text("team rules")
        result = self.cli(roots=roots)
        self.assertIn(str(team/"refs/team.md"),{d["path"] for d in result["documents"]})
        provider["index"] = "../outside.md"
        self.assertIn("invalid skill asset",self.cli(roots=roots,expected=2))

    def test_corrupt_install_is_not_published(self):
        source = self.base / MANAGER.name
        shutil.copytree(MANAGER,source)
        (source/"knowledge/common/capability-contract.md").unlink()
        self.assertIn("incomplete",self.cli("--install-from",str(source),"--approve-install",
                                             MANAGER.name,expected=2))
        self.assertFalse(self.target.exists())
