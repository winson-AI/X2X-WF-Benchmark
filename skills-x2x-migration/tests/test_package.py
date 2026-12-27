"""公共技能名称、文档和包边界测试。"""
import json
from pathlib import Path
import re
import runpy
import tempfile
import unittest


PACKAGE = Path(__file__).resolve().parents[1]
CORE = PACKAGE / "x2x-migration"


class PackageTests(unittest.TestCase):
    def test_entrypoints(self):
        skills = list(PACKAGE.rglob("SKILL.md"))
        self.assertEqual(len(skills), 13)
        for f in skills:
            self.assertEqual(f.parent.parent, CORE)
            self.assertTrue(f.parent.name.startswith("x2x-"))
            text = f.read_text()
            self.assertIn("name: " + f.parent.name + "\n", text)
            self.assertIn("\n# X2X ", text)
            self.assertIn("```mermaid", text)
            self.assertNotIn("examples/", text)

    def test_document_language_boundaries(self):
        for path in PACKAGE.rglob("*.md"):
            doc = path.read_text()
            self.assertRegex(doc, r"[\u4e00-\u9fff]", str(path))
            if path.name != "SKILL.md":
                continue
            self.assertRegex(doc, r"(?m)^description: .*[\u4e00-\u9fff]", str(path))
            sections = re.split(r"(?m)^## (?:Execution rules|Routing and authorization|Execution and handoff)$", doc)
            self.assertGreater(len(sections), 1, str(path))
            for section in sections[1:]:
                controls = section.split("相关说明见")[0]
                self.assertRegex(controls, r"(?m)^1\. [A-Za-z\[]", str(path))
                self.assertNotRegex(controls, r"[\u4e00-\u9fff]", str(path))

    def test_examples_do_not_define_the_core(self):
        # Only optional examples may select a concrete project or runtime.
        for path in (PACKAGE / "tests/fixtures").glob("*/profile.json"):
            profile = json.loads(path.read_text())
            for f in CORE.rglob("SKILL.md"):
                self.assertNotIn(profile["scope"], f.read_text())
        for f in CORE.rglob("*.md"):
            if f.is_relative_to(CORE / "x2x-knowledge-manager/knowledge") or "adapters" in f.relative_to(CORE).parts:
                continue
            self.assertNotIn("plugins/", f.read_text())
            self.assertNotIn("guide.md", f.read_text())
        for script in CORE.glob("*/scripts/*.py"):
            self.assertNotIn("examples/", script.read_text())

    def test_installed_package_has_no_developer_assets(self):
        for f in CORE.rglob("*"):
            if f.suffix in {".py", ".json", ".md", ".yaml", ".js"}:
                self.assertNotRegex(f.read_text(), r"(?:^|[ /'\x22])(?:examples/|tests/fixtures/)", str(f))
            if f.suffix == ".md":
                for link in re.findall(r"\]\(([^ )#]+)", f.read_text()):
                    if "://" not in link:
                        self.assertTrue((f.parent / link).resolve().is_relative_to(CORE.resolve()), str(f))

    def test_local_manual_links(self):
        for f in PACKAGE.rglob("*.md"):
            for link in re.findall(r"\]\(([^ )#]+)", f.read_text()):
                if "://" not in link:
                    self.assertTrue((f.parent / link).exists(), f"{f}: {link}")

    def test_build_record_discriminator_and_required_evidence(self):
        runtime = CORE / "x2x-knowledge-manager/knowledge/runtimes/rnoh"
        example = (runtime / "build-check.md").read_text().split("```json\n", 1)[1].split("```", 1)[0]
        sample = json.loads(example)
        checker = runpy.run_path(str(runtime / "scripts/check_build.py"))["Checker"]
        with tempfile.TemporaryDirectory() as temp:
            spec = Path(temp) / "build.json"
            result = checker(sample, spec).run()
            self.assertEqual(result["artifact_kind"], "build_result")
            self.assertNotEqual(result["status"], "passed")
            self.assertNotIn("unsupported_schema", {f["code"] for f in result["findings"]})
            invalid = checker(dict(sample, artifact_kind="other", sdk={}), spec).run()
            self.assertTrue({"unsupported_schema", "sdk_evidence_missing"} <=
                            {f["code"] for f in invalid["findings"]})

    def test_knowledge_references(self):
        for index in PACKAGE.rglob("index.json"):
            for item in json.loads(index.read_text()).get("entries", []):
                for key in ("file", "cookbook", "evidence_file"):
                    if item.get(key):
                        self.assertTrue((index.parent / item[key]).is_file(), item[key])
