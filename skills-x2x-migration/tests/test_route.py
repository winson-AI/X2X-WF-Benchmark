"""使用实际规则验证知识路由和双端目录，无需运行移动工程或访问设备。"""
import hashlib
import json
from pathlib import Path
import sys
import unittest

PACKAGE = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(PACKAGE / "x2x-migration/x2x-migration-orchestrator/scripts"))
import knowledge_router as router
import skill_paths

KB = PACKAGE / "x2x-migration/x2x-knowledge-manager/knowledge"


class Routes(unittest.TestCase):
    def plan(self, target, *topics, source=None):
        cfg = {"source":source or {"platform":"Android","files":["Login.java"]},
               "target":target,"routing":{"topics":list(topics)}}
        return router.resolve(cfg, [], PACKAGE, {})

    def test_dom_guidance_requires_exact_side_stage_and_framework(self):
        import dom_knowledge
        import tempfile
        with tempfile.TemporaryDirectory() as folder:
            base = Path(folder)
            path = base / "guide.md"
            path.write_text("application semantic tree")
            provider = dict(id="tree", kind="local", stages=["verification"], side="source",
                            path=path.name, match=dict(language="Python", framework="SourceUI"))
            rule = dict(adapter="semantic", refs=["source:tree"])
            cfg = dict(source=dict(platform="Linux", language="Python", framework="SourceUI"),
                       target=dict(platform="Android", language="Kotlin"),
                       routing=dict(providers=[provider], domKnowledge={"source": rule}))
            route = router.resolve(cfg, [], base, {})
            self.assertFalse(dom_knowledge.select(route, dict(channels=["logic"])))
            for spec in (dict(channels=["components"]), dict(kind="ui-structure"), dict(kind="window-insets")):
                self.assertEqual(dom_knowledge.select(route, spec), route["domKnowledge"])
            binding = route["domKnowledge"]["source"]
            self.assertEqual(binding["documents"][0]["sha256"], router.fingerprint(path))
            for patch in (dict(side="target"), dict(stages=["analysis"]), dict(match=dict(language="Swift"))):
                cfg["routing"]["providers"] = [dict(provider, **patch)]
                with self.assertRaisesRegex(ValueError, "unresolved DOM"):
                    router.resolve(cfg, [], base, {})
            path.write_text("changed")
            with self.assertRaisesRegex(ValueError, "changed DOM"):
                dom_knowledge.verify(binding, dict(domKnowledgeSha256=binding["sha256"]))
            with self.assertRaisesRegex(ValueError, "changed DOM"):
                dom_knowledge.select(route, dict(channels=["tree"]))

    def test_directional_artifact_names(self):
        for target, directory in [
            ({"framework": "Kotlin Multiplatform"}, ".a2k"),
            ({"framework": ["CMP", "KuilyUI"]}, ".a2k"),
            ({"framework": "React Native"}, ".a2rn"),
            ({"framework": "RNOH", "platform": "HarmonyOS"}, ".a2rn"),
            ({"framework": "art-ui"}, ".a2arkui"),
            ({"framework": "ArkUI", "language": "ets"}, ".a2arkts"),
            ({"framework": "ArkUI", "language": "cj"}, ".a2cj"),
        ]:
            with self.subTest(target=target):
                self.assertEqual(self.plan(target)["artifactPair"]["directory"], directory)
        reverse = self.plan({"platform": "Android"}, source={"framework": "RN"})
        self.assertEqual(reverse["artifactPair"]["directory"], ".rn2a")
        other = self.plan({"framework": "KMP"}, source={"platform": "iOS"})
        self.assertEqual(other["artifactPair"]["directory"], ".ios2k")

    def test_no_legacy_or_example_roots_in_reusable_knowledge(self):
        for f in PACKAGE.rglob("*"):
            if not f.is_file() or f.suffix not in (".md", ".py", ".json", ".yaml", ".sh"):
                continue
            content = f.read_text()
            self.assertNotRegex(content, r"\.a2" + r"c(?:/|\b)", str(f))
            if f.is_relative_to(PACKAGE / "x2x-migration") and "adapters" not in f.relative_to(PACKAGE).parts:
                self.assertNotRegex(content, r"\.(?:a2k|a2rn|a2arkts|a2cj|a2arkui)/", str(f))

    def test_registry_is_local_and_deduplicated(self):
        registry = json.loads(skill_paths.REGISTRY.read_bytes())
        self.assertEqual(len(registry["rules"]),len({r["id"] for r in registry["rules"]}))
        for rule in registry["rules"]:
            for path in rule.get("paths", []) + [rule[k] for k in ("table","search","catalog") if k in rule]:
                self.assertTrue(skill_paths.asset(KB, path).exists(), path)
        hashes = {}
        for f in KB.rglob("*"):
            self.assertFalse(f.is_symlink())
            if f.is_file() and f.suffix in (".md",".json"):
                sha = hashlib.sha256(f.read_bytes()).hexdigest()
                self.assertNotIn(sha,hashes,(hashes.get(sha),f))
                hashes[sha] = f
                self.assertNotRegex(f.read_text(), r"skills-(?:android-to|x2x-eval|rn-to|x-to-dsl)|/Users/winson")
        for path in (KB / "mappings/android-arkui").glob("*.md"):
            def rows(p):
                lines = p.read_text().splitlines()
                return {line for i,line in enumerate(lines) if line.startswith("| ")
                        and not (i+1<len(lines) and lines[i+1].startswith("|---"))}
            common = rows(path)
            for lang in ("arkts","cangjie"):
                self.assertFalse(common & rows(path.parent / lang / path.name))

    def test_bindings_and_direction(self):
        target = {"platform":"OHOS","framework":"Art-UI","files":["view.cj"]}
        p = self.plan(target,"Button","ui","EditText")
        self.assertIn("java",p["ends"]["source"]["language"])
        ids = {d["id"] for d in p["documents"]}
        self.assertIn("android-arkui-cangjie-atomic-component",ids)
        self.assertIn("arkui-cj",ids)
        self.assertFalse(ids & {"api","component","arkui-ts","arkts","android-harmonyos"})
        self.assertFalse(any(d["side"]=="pair" for d in self.plan(
            {"platform":"Android"},"Button",source=target)["documents"]))

    def test_version_gate_conflicts_and_stage(self):
        target = {"platform":"HarmonyOS","framework":"ArkUI","language":"ArkTS","sdk":9}
        p = self.plan(target,"Button.labelStyle","TextInput")
        self.assertTrue(any("SDK 10" in w for w in p["warnings"]))
        self.assertTrue(any("conflicting" in w for w in p["warnings"]))
        self.assertFalse(any(d["id"]=="api" for d in p["documents"]))
        p = self.plan(dict(target,sdk=12,variant="v2"),"Button.labelStyle","@Local")
        item = next(d for d in p["documents"] if d["id"]=="api")
        self.assertEqual(item["entries"][0]["versions"],{"labelStyle":10})
        self.assertIn("state-v2",{d["id"] for d in p["documents"]})
        self.assertNotIn("state-v1",{d["id"] for d in p["documents"]})
        docs = router.for_hook({"documents":[]},p,"source.analyze")["knowledge"]
        self.assertTrue(all(d["side"] in ("source","shared") for d in docs))

    def test_runtime_and_exact_dependencies(self):
        target = {"framework":"RN","platform":"HarmonyOS","dependencies":["react-native-svg"]}
        ids = {d["id"]:d for d in self.plan(target)["documents"]}
        self.assertEqual(len(ids["rnoh-catalog"]["entries"]),1)
        self.assertTrue(ids["rnoh-library"]["path"].endswith("react-native-svg.md"))
        self.assertNotIn("rnoh",{d["id"] for d in self.plan(dict(target,platform="ios"))["documents"]})
        self.assertIn("android-rn",ids)

    def test_shared_framework_does_not_imply_host(self):
        end = {"framework":"Compose Multiplatform","dependencies":["io.ktor:ktor-client-core"]}
        ids = {d["id"] for d in self.plan(end)["documents"]}
        self.assertTrue({"kmp","kotlin","cmp","android-cmp"} <= ids)
        self.assertFalse({"kmp-host","kmp-coordinates"} & ids)
        docs = self.plan(dict(end,platform="HarmonyOS"))["documents"]
        item = next(d for d in docs if d["id"]=="kmp-coordinates")
        self.assertEqual([e["coordinate"] for e in item["entries"]],end["dependencies"])

    def test_catalog_uniqueness(self):
        api = json.loads((KB / "platforms/harmonyos/api.json").read_bytes())["entries"]
        self.assertEqual(len(api),len({i["url"] for i in api}))
        self.assertEqual(sum(bool(i.get("conflict")) for i in api),12)
        for i in api:
            if "conflict" in i:
                self.assertEqual(len({v["sha256"] for v in i["conflict"]}),2)

    def test_selection_is_a_snapshot_not_an_entire_catalog(self):
        import tempfile
        cfg = json.loads((PACKAGE / "examples/mobile/route.json").read_bytes())
        pinned = {}
        plan = router.resolve(cfg, [], PACKAGE, pinned, query="Button.labelStyle")
        with tempfile.TemporaryDirectory() as temp:
            router.materialize(plan,cfg,PACKAGE,Path(temp),pinned)
            doc = next(d for d in plan["documents"] if d["id"]=="api")
            self.assertEqual(pinned[doc["path"]],doc["sha256"])
            selection = json.loads(Path(doc["path"]).read_bytes())
            self.assertEqual([i["name"] for i in selection],["Button"])
            self.assertIn("labelStyle",selection[0]["versions"])
            self.assertFalse(any(d.get("path","").endswith("/api.json") for d in plan["documents"]))
