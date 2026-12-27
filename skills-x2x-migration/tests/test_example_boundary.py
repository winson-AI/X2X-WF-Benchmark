"""检查示例特有平台与公共技能之间的边界。"""
from pathlib import Path
import re
import unittest


class ExampleBoundary(unittest.TestCase):
    def test_example_terms_stay_in_example_content(self):
        package = Path(__file__).resolve().parents[1]
        self.assertTrue((package / "package.json").exists())
        terms = re.compile(r"android|kmp|ohos|harmonyos|kotlin|gradle|a2k|rxjava|sqldelight", re.I)
        for f in package.rglob("*"):
            if not f.is_file() or f.is_relative_to(package / "x2x-migration/x2x-knowledge-manager/knowledge"):
                continue
            self.assertNotRegex(f.name, terms)
            if f.suffix == ".md":
                for heading in re.findall(r"^#+ .*", f.read_text(), re.M):
                    self.assertNotRegex(heading, terms, str(f))
            if f.is_relative_to(package / "x2x-migration") and "adapters" not in f.relative_to(package).parts and f.suffix in {".md", ".py"}:
                self.assertNotRegex(f.read_text(), terms, str(f))
