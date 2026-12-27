"""源码范围、交互归属、宿主裁剪及外部分析器边界。"""
import json
from pathlib import Path
import shutil
import sys
import tempfile
import unittest

ENTRY = Path(__file__).resolve().parents[1] / "x2x-migration/x2x-migration-orchestrator"
sys.path.insert(0, str(ENTRY / "scripts"))
from governance import digest, sha
from source_coverage import analyze


class SourceCoverage(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.base = Path(tmp.name).resolve()
        self.src = self.base / "source"
        self.src.mkdir()
        self.html = self.src / "page.html"
        self.html.write_text('<button id="add"\n onclick="add()">Add</button>\n'
                             '<script src="logic.js"></script>\n')
        self.js = self.src / "logic.js"
        self.js.write_text("""// bad.addEventListener('click', ignored)
const label = "bad.addEventListener('submit', ignored)";
document.getElementById('remove').addEventListener('click', remove);
fetch('/api');
localStorage.setItem('id', item);
history.pushState(null, '', 'item');
window.postMessage(item);
""")
        self.cfg = dict(files=["page.html"], extractor="web")

    def check(self, owners=None, **options):
        return analyze(self.cfg, self.base, self.src, owners, **options)

    def doc(self, name, value):
        file = self.base / name
        file.write_text(json.dumps(value))
        return dict(path=name, sha256=sha(file))

    def test_independent_discovery_and_stable_anchors(self):
        pins = {}
        scan = self.check(pinned=pins)
        self.assertEqual(scan["scope"], "static")
        self.assertEqual(scan["status"], "GAPS")
        self.assertEqual(scan["summary"]["required"], 2)
        self.assertEqual({f["kind"] for f in scan["facts"]},
                         {"interaction", "navigation", "network", "storage", "effect"})
        self.assertEqual([c["actions"][0]["target"] for c in scan["candidates"]], ["add", "remove"])
        self.assertEqual([c["line"] for c in scan["candidates"]], [2, 3])
        self.assertTrue(all("expected" not in c for c in scan["candidates"]))
        self.assertEqual(set(pins), {str(self.html), str(self.js)})
        self.js.write_text("\n" + self.js.read_text())
        self.assertEqual([f["id"] for f in scan["facts"]], [f["id"] for f in self.check()["facts"]])
        with self.assertRaisesRegex(ValueError, "input changed"):
            self.check(pinned=pins)

    def test_actions_cannot_cover_other_receivers(self):
        one, two = self.check()["candidates"]
        task = dict(id="task", factRefs=one["factRefs"] + two["factRefs"], actions=one["actions"])
        report = self.check([task])
        self.assertEqual(report["candidates"], [two])
        self.assertEqual(report["status"], "GAPS")
        task["actions"] = one["actions"] + [dict(two["actions"][0], target="add")]
        self.assertIn("actionMismatch", [g["kind"] for g in self.check([task])["gaps"]])
        task["actions"] = one["actions"] + two["actions"]
        result = self.check([task])
        self.assertEqual(result["status"], "ACCOUNTED")
        self.assertEqual(result["mappings"], {ref: ["task"] for ref in task["factRefs"]})
        self.cfg["requiredKinds"] = ["network"]
        self.assertEqual(len(self.check([task])["candidates"]), 1)
        task["factRefs"] += self.check([task])["candidates"][0]["factRefs"]
        self.assertEqual(self.check([task])["status"], "ACCOUNTED")
        task["factRefs"].append("unknown")
        self.assertEqual(self.check([task])["status"], "GAPS")

    def test_exclusion_subject_and_staleness(self):
        first, second = self.check()["candidates"]
        decision = dict(factRef=second["factRefs"][0], sourceSha256=sha(self.js), status="excluded",
                        reason="Remove action restricted to staff")
        self.cfg["decisions"] = [decision]
        with self.assertRaises(ValueError):
            self.check()
        proof = dict(status="approved", questionId="scope", humanReply="Agree",
                     replyEvidence="record-31", subjectSha256=digest(decision))
        decision["evidence"] = self.doc("approval.json", proof)
        self.assertEqual(self.check([dict(first, id="create")])["status"], "ACCOUNTED")
        self.assertEqual(self.check([dict(second, id="delete")])["status"], "GAPS")
        decision["reason"] = "changed"
        with self.assertRaisesRegex(ValueError, "unapproved exclusion"):
            self.check()
        self.js.write_text(self.js.read_text() + "\n")
        with self.assertRaisesRegex(ValueError, "stale source decision"):
            self.check()

    def test_cropped_host_does_not_hide_missing_input(self):
        owners = [dict(c, id=str(i)) for i, c in enumerate(self.check()["candidates"])]
        other = self.base / "debug"
        shutil.copytree(self.src, other)
        self.cfg["against"] = "debug"
        self.assertEqual(self.check(owners)["hostComparison"]["status"], "NO_STATIC_DIFFERENCE")
        (other / "logic.js").write_text("fetch('/api');\n")
        report = self.check(owners)
        self.assertEqual(report["status"], "GAPS")
        self.assertEqual(report["hostComparison"]["lostFacts"], owners[1]["factRefs"])
        self.assertEqual(report["hostComparison"]["changedFiles"], ["logic.js"])
        self.cfg["against"] = "source"
        with self.assertRaises(ValueError):
            self.check()

    def test_neutral_inventory_and_invalid_anchors(self):
        file = self.src / "feature.rule"
        file.write_text("submit Save\n")
        fact = dict(id="ev-save", file=file.name, sha256=sha(file), line=1, symbol="submit",
                    kind="interaction", receiver="Save", action="press", required=False)
        ref = self.doc("facts.json", dict(facts=[fact]))
        self.cfg = dict(files=[file.name], inventories=[ref])
        owner = dict(id="save", **self.check()["candidates"][0])
        self.assertEqual(self.check([owner])["status"], "ACCOUNTED")
        for change in (dict(line=2), dict(symbol="nope"), dict(sha256="bad"), dict(line=True)):
            self.cfg["inventories"] = [self.doc("facts.json", dict(facts=[dict(fact, **change)]))]
            with self.assertRaises(ValueError):
                self.check()
        self.cfg["inventories"] = [ref]
        with self.assertRaisesRegex(ValueError, "document digest mismatch"):
            self.check()

    def test_unsafe_and_missing_references(self):
        self.js.unlink()
        self.assertIn("missingFile", [g["kind"] for g in self.check()["gaps"]])
        self.js.symlink_to(self.html)
        with self.assertRaisesRegex(ValueError, "symlink"):
            self.check()
        self.html.write_text('<script src="../private.js"></script>')
        with self.assertRaisesRegex(ValueError, "unsafe path"):
            self.check()
        self.cfg = dict(files=["page.html"], extractor="../web")
        with self.assertRaises(ValueError):
            self.check()

    def test_mobile_recursive_resources_variants_and_cycles(self):
        self.cfg = dict(files=["Screen.kt"], extractor="mobile")
        (self.src / "Screen.kt").write_text("""
fun onCreate() {
    val view = inflate(R.layout.screen)
    val menu = R.menu.more
    // invalid.setOnClickListener {}
    val sample = "invalid.setOnClickListener {}"
    save.setOnClickListener { navigate(route) }
    client.newCall(req)
    prefs.putString(name, id)
    tracker.logEvent(name)
    val list = ProductList()
}
""")
        (self.src / "ProductList.kt").write_text("items.setOnItemClickListener { select() }\n")
        ns = 'xmlns:android="http://schemas.android.com/apk/res/android"'
        for name, xml in {
            "layout/screen.xml": '<include layout="@layout/panel"/>',
            "layout/panel.xml": '<include layout="@layout/screen"/>',
            "layout-land/panel.xml": f'<Button {ns} android:id="@+id/back" android:onClick="back"/>',
            "menu/more.xml": f'<menu {ns}><item android:id="@+id/edit"/></menu>',
        }.items():
            dest = self.src / "res" / name
            dest.parent.mkdir(parents=True, exist_ok=True)
            dest.write_text(xml)
        report = self.check()
        self.assertEqual(len(report["sources"]), 6)
        self.assertEqual({f["kind"] for f in report["facts"]},
                         {"interaction", "lifecycle", "network", "navigation", "effect", "storage"})
        self.assertEqual({c["actions"][0]["target"] for c in report["candidates"]},
                         {"save", "items", "back", "edit"})
        (self.src / "res/menu/more.xml").unlink()
        self.assertIn("unresolvedReference", [g["kind"] for g in self.check()["gaps"]])
        (self.src / "res/layout/screen.xml").write_text('<!DOCTYPE x><x/>')
        with self.assertRaisesRegex(ValueError, "unsafe XML"):
            self.check()
