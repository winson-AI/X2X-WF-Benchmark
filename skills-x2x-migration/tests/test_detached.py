"""只安装正式技能，在新的双端工程中验证分片迁移与证据链。"""
import hashlib
import json
import os
from pathlib import Path
import shlex
import shutil
import subprocess
import sys
import tempfile
import unittest


def sha(file):
    return hashlib.sha256(file.read_bytes()).hexdigest()


def put(file, data):
    file.parent.mkdir(parents=True, exist_ok=True)
    file.write_text(json.dumps(data) + "\n")


def get(file):
    return json.loads(file.read_bytes())


class Detached(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.home = Path(tmp.name).resolve()
        self.skills = self.home / "installed roles"
        core = Path(__file__).resolve().parents[1] / "x2x-migration"
        for skill in core.glob("*/SKILL.md"):
            shutil.copytree(skill.parent, self.skills / skill.parent.name,
                            ignore=shutil.ignore_patterns("__pycache__", ".DS_Store"))
        from workflow_fixture import install_evaluator
        install_evaluator(self.skills)
        self.scripts = self.skills / "x2x-migration-orchestrator/scripts"
        self.profile = self.home / "customer/project.json"
        self.source = self.profile.parent / "before"
        self.target = self.profile.parent / "after"
        self.source.mkdir(parents=True)
        self.target.mkdir()
        self.root = self.target / ".python2nodejs"
        self.cfg = dict(source=dict(root="before", framework="Python"),
                        target=dict(root="after", framework="Node.js"))
        put(self.profile, self.cfg)
        self.src = self.source / "total.py"
        self.src.write_text("print(sum([2, 4, 9]))\n")
        self.original = sha(self.src)
        self.expected = subprocess.check_output([sys.executable, str(self.src)], text=True).strip()
        self.node = shutil.which("node")
        self.assertIsNotNone(self.node)
        self.cmd = [self.node, "check.js"]
        self.contract = dict(artifactKind="migration_contract",
            sourceEvidence=[dict(id="S", path="total.py", sha256=self.original)],
            slices=[dict(id="calculate", gates=[dict(command=shlex.join(self.cmd))], dependsOn=[], acceptanceIds=["sum"],knowledgeTags=["contract"])],
            acceptanceItems=[dict(id="sum",kind="logic",sourceEvidenceIds=["S"],
                validation=[dict(id="compare",kind="integration-test",requiredTargets=["cli"],
                    command=shlex.join(self.cmd),oracle=dict(type="output",expected=self.expected))])])
        put(self.root / "migration_contract.json", self.contract)

    def call(self, *args, code=0, script="x2x.py"):
        p = subprocess.run([sys.executable, "-B", str(self.scripts / script),
                            *map(str, args)], cwd=self.home, capture_output=True, text=True,
                           env=dict(os.environ, PYTHONPATH="", X2X_SKILL_ROOTS=""), timeout=20)
        self.assertEqual(code, p.returncode, p.stderr or p.stdout[:300])
        return p.stderr if code == 2 else json.loads(p.stdout or "{}")

    def control(self, *args, code=0):
        return self.call("slices","--profile",self.profile,*args,code=code)

    def init(self):
        plan_file = Path(self.control("plan")["path"])
        plan = get(plan_file)
        plan["testDesigner"] = "designer"
        task = plan["tasks"][0]
        task.update(author="implementer",writeFiles=["total.js","check.js"],
                    requirement="sum all inputs",scenario="three values")
        task["dimensions"] = dict.fromkeys(task["dimensions"],"N/A: CLI only")
        task["dimensions"]["logic"] = "sum to reduce"
        test = self.root / "assets/check.js"
        test.parent.mkdir()
        test.write_text("require('assert').strictEqual(require('./total'), "+self.expected+");\n")
        plan["paths"][0].update(steps=["run check.js"],assertion=self.expected,
            assets=[dict(path="assets/check.js",sha256=sha(test),target="check.js")])
        put(plan_file, plan)
        self.assertEqual("WORK_READY", self.control("init")["result"])
        shutil.copy2(test, self.target / "check.js")

    def check(self, rev):
        log = f"runs/{rev}.log"
        out = f"runs/{rev}.json"
        self.call("--artifact-root", self.root, "--cwd", self.target, "--id", "probe",
                  "--acceptance-id","sum","--acceptance-check-id","compare",
                  "--kind","integration-test","--target","cli","--phase","runtime",
                  "--log",log,"--output",out,"--revision",rev,"--",*self.cmd,
                  script="run_validation_check.py")
        return get(self.root / out)

    def test_install_only_and_finish(self):
        self.assertFalse((self.home / "examples").exists())
        route = self.call("route",self.profile)
        self.assertEqual(route["artifactPair"]["directory"], self.root.name)
        self.init()
        packet = self.root / "work_packet.json"
        self.assertTrue(get(packet)["requiredEvaluation"]["cases"])
        self.assertTrue(Path(get(packet)["knowledgeRefs"][0]["path"]).is_file())
        packet.unlink()
        self.assertEqual("RECOVERED", self.control("recover")["result"])
        self.assertTrue(packet.is_file())
        self.finish("calculate")

    def finish(self, owner):
        dst = self.target / "total.js"
        dst.write_text("module.exports = [2,4,9].reduce((a,b)=>a+b,0);\n")
        put(self.root / "implementation_ledger.json",dict(artifactKind="implementation_ledger",
            entries=[dict(acceptanceId="sum",sliceId=owner,status="implemented",
                          targets=[dict(path="total.js",symbol="module.exports",sha256=sha(dst))])]))
        ready = self.control("request-validation")
        state = get(self.root / "execution_state.json")
        item = dict(acceptanceId="sum",status="PASS",checkIds=["probe"],
                    responsibleLayer="logic",rerunCommands=[shlex.join(self.cmd)])
        receipt = self.check(ready["revision"])
        result = Path(ready["resultPath"])
        put(result, dict(artifactKind="slice_validation_result",contractRef=state["contractRef"],
            stateRevision=ready["revision"],sliceId=owner,verdict="APPROVE",
            acceptanceResults=[item],checks=[receipt],proofs=[],externalBlockers=[],failureSignature=""))
        self.control("verify-current","--result",result)
        final = self.control("request-final-validation")
        result = Path(final["resultPath"])
        state = get(self.root / "execution_state.json")
        binding = {key:state[key] for key in ("revision","planSha256","contractSha256")}
        doc = dict(binding,artifactKind="validation_result",finalStatus="PASS",
                   acceptanceResults=[dict(item,ownerSlice=owner)],checks=[receipt])
        put(result,doc)
        self.assertIn("stale", self.control("apply-final-result","--result",result,code=2))
        doc["checks"] = [self.check(final["revision"])]
        put(result, doc)
        audit = dict(binding,auditor="reviewer",taskIds=["TASK-sum"],status="PASS",
                     resultSha256=sha(result),openFindings=[])
        for name, path in (("inventory","implementation_ledger.json"),("reuse","migration_contract.json"),
                           ("regression",doc["checks"][0]["logPath"])):
            audit[name] = dict(path=path,sha256=sha(self.root / path))
        put(self.root / "audit.json",audit)
        self.assertEqual("COMPLETE",self.control("apply-final-result","--result",result)["result"])
        self.assertEqual(self.original,sha(self.src))
        self.assertEqual("RETROSPECTIVE",self.control("retrospect")["result"])

    def test_frozen_identity_and_source(self):
        self.init()
        self.cfg["target"]["framework"] = "different"
        self.cfg["target"]["artifactId"] = "nodejs"
        put(self.profile,self.cfg)
        self.assertIn("profile",self.control("resume",code=2))

    def test_reject_source_drift_and_wrong_adapter(self):
        self.cfg["sliceAdapter"] = "mobile"
        put(self.profile, self.cfg)
        self.assertIn("incompatible", self.control("plan",code=2))
        del self.cfg["sliceAdapter"]
        put(self.profile, self.cfg)
        self.init()
        self.src.write_text("print(1)")
        self.assertIn("frozen input changed", self.control("resume",code=2))

    def test_visual_tools(self):
        try:
            from PIL import Image
        except ImportError:
            self.skipTest("optional Pillow is unavailable")
        scripts = self.skills / "x2x-visual-aligner/scripts"
        one, two = self.home / "one.png", self.home / "two.png"
        Image.new("RGB",(96, 128),"red").save(one)
        Image.new("RGB",(96, 128),"blue").save(two)
        score = self.home / "score"
        self.call("--reference",one,"--candidate",one,"--out",score,
                  script=scripts / "ui_visual_score.py")
        self.assertEqual(get(score / "score.json")["ignored_top_px"],0)
        for other, expected in [(one,0),(two,1)]:
            self.call("--source",one,"--target",other,"--out-json",score / "metrics.json",
                      "--out-diff",score / "diff.png",script=scripts / "compare_screenshots.py",
                      code=expected)
            self.assertEqual(get(score / "metrics.json")["status"],"PASS" if not expected else "FAIL")

        for png, y in ((one, 16), (two, 8)):
            image = Image.open(png).convert("RGB")
            image.paste("white", (4, y, 92, y + 106))
            image.save(png)
            put(png.with_suffix(".capture.json"), dict(captureSpace=dict(
                mode="app-content", preCropped=False, rawViewport=[96,128],
                contentBounds=[4,y,88,106], statusBarPx=y)))
        self.call("--source",one,"--target",two,"--out-json",score / "metrics.json",
                  "--out-diff",score / "diff.png",script=scripts / "compare_screenshots.py")
        self.assertEqual(get(score / "metrics.json")["compared_size"], [88, 106])
        self.call("--reference",one,"--candidate",two,"--profile","mobile-app","--out",score,
                  script=scripts / "ui_visual_score.py")
        self.assertEqual(get(score / "score.json")["ignored_top_px"], 0)
        self.assertEqual(get(score / "score.json")["metrics"]["mean_abs_error"], 0)
        two.with_suffix(".capture.json").unlink()
        self.call("--reference",one,"--candidate",two,"--out",score,
                  script=scripts / "ui_visual_score.py",code=2)

        # Full-screen inputs can bind a digest without supplying a crop.
        put(one.with_suffix(".capture.json"), dict(screenshot=dict(sha256="0" * 64),
                                                    after=dict(sha256="0" * 64)))
        after = self.home / "one#after.png"
        shutil.copyfile(one, after)
        for png in (one, after):
            self.call("--reference",png,"--candidate",two,"--out",score,
                      script=scripts / "ui_visual_score.py",code=2)

    def test_visual_tools_require_consistent_sidecars_and_readable_images(self):
        try:
            from PIL import Image
        except ImportError:
            self.skipTest("optional Pillow is unavailable")
        scripts = self.skills / "x2x-visual-aligner/scripts"
        first, second = self.home / "first.png", self.home / "second.png"
        score = self.home / "score"
        space = dict(mode="app-content", rawViewport=[96,128], preCropped=False,
                     contentBounds=[4, 8, 88, 100])
        for img in (first, second):
            Image.new("RGB", (96, 128), "blue").save(img)
            put(img.with_suffix(".capture.json"), dict(evidence=dict(captureSpace=space)))

        def compare(code):
            self.call("--reference",first,"--candidate",second,"--out",score,
                      script=scripts / "ui_visual_score.py",code=code)
            self.call("--source",first,"--target",second,"--out-json",score / "metrics.json",
                      "--out-diff",score / "diff.png",script=scripts / "compare_screenshots.py",code=code)
        compare(0)
        self.assertEqual(get(score / "metrics.json")["compared_size"], [88, 100])
        receipt = second.with_suffix(".capture.json")
        for bad in (dict(status="FAILED"), dict(channels=dict(screenshot=dict(sha256="a"*64))),
                    dict(evidence=dict(captureSpace=dict(space, contentBounds=[4, 9, 88, 100])))):
            put(receipt, dict(bad, captureSpace=space))
            compare(2)
        put(receipt, dict(captureSpace=dict(space,contentBounds=[4,8,88,110])))
        compare(2)
        second.write_bytes(b"corrupt")
        compare(2)
        for name in ("score.json", "metrics.json"):
            self.assertEqual(get(score / name)["status"], "BLOCKED")

    def test_missing_knowledge_on_resume(self):
        self.init()
        shutil.rmtree(self.skills / "x2x-knowledge-manager")
        self.assertEqual("NEEDS_INSTALL", self.control("resume",code=3)["status"])

    def test_preflight_before_writes(self):
        shutil.rmtree(self.skills / "x2x-knowledge-manager")
        self.assertEqual("NEEDS_INSTALL",self.control("plan",code=3)["status"])
        self.assertFalse((self.root / "controller.lock").exists())
        self.assertFalse((self.root / "plan.json").exists())
