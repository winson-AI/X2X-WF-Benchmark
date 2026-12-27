"""局部试调只读检查，不得更新正式验收。"""
from hashlib import sha256
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch

try:
    from PIL import Image
except ImportError:
    Image = None


SKILLS = Path(__file__).resolve().parents[1] / "x2x-migration"
SCRIPT = SKILLS / "x2x-visual-aligner/scripts/visual_preview.py"


def stamp(path):
    return sha256(path.read_bytes()).hexdigest()


def save(path, data):
    path.write_text(json.dumps(data), encoding="utf-8")


class PreviewDependencies(unittest.TestCase):
    def test_no_pillow_produces_a_diagnostic_without_running_other_tools(self):
        cmd = [sys.executable, "-I", "-S", "-B", str(SCRIPT), "--plan", "plan.json",
               "--source", "a.json", "--target", "b.json", "--target-build", "b"*64,
               "--target-capture", "candidate"]
        result = subprocess.run(cmd, capture_output=True, text=True, timeout=10)
        self.assertEqual(result.returncode, 2, result.stderr)
        report = json.loads(result.stdout)
        self.assertEqual(report["status"], "INCOMPLETE")
        self.assertIn("Pillow", report["reason"])
        self.assertTrue(report["diagnosticOnly"])
        self.assertFalse(report["formal"])


@unittest.skipIf(Image is None, "Pillow required for pixel diagnostics")
class PreviewTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)
        self.context = dict(caseId="details", state="loaded", locale="zh-CN", theme="light",
                            scroll=[0, 0], density=2, fontScale=1, inputSha256="f"*64,
                            viewport=dict(width=24, height=10))
        self.build = "b"*64
        self.capture = "candidate"
        self.plan = dict(context=self.context, anchor={"id": "header"},
                         idMap={"title": "heading"}, sourceBuildSha256="a"*64,
                         components=[dict(id="title", itemKey="first", attributes=["fontSize"])])
        self.source = self.make_frame("source")
        self.target = self.make_frame("target")
        self.plan.update(sourceFrameSha256=stamp(self.source))
        self.ledger = self.root / "execution_state.json"
        save(self.ledger, dict(pendingReplays=[dict(attempts=1)], maxAttemptsPerFailure=2))

    def make_frame(self, side, modify=None, point=None, color=(255, 0, 0, 255)):
        home = self.root / side
        home.mkdir(exist_ok=True)
        title = "title" if side == "source" else "heading"
        items = [dict(id="header", bounds=[0, 0, 6, 10]),
                 dict(id=title, text="hidden-test-value", fontSize=4, bounds=[6, 0, 12, 10]),
                 dict(id="price", bounds=[12, 0, 18, 10]),
                 dict(id="submit", clickable=True, bounds=[18, 0, 24, 10])]
        if modify:
            modify(items)
        tree = home / "tree.json"
        save(tree, dict(attributes=dict(itemKey="first"), children=items))
        png = home / "view.png"
        image = Image.new("RGBA", (24, 10), "white")
        if point:
            image.putpixel(point, color)
        image.save(png)
        frame = home / "frame.json"
        capture = "original" if side == "source" else self.capture
        save(frame, dict(side=side, runId=side, captureId=capture, stable=True, context=self.context,
                         buildSha256="a"*64 if side == "source" else self.build,
                         tree=dict(path=tree.name, sha256=stamp(tree), captureId=capture),
                         screenshot=dict(path=png.name, sha256=stamp(png), captureId=capture)))
        return frame

    def cli(self, status="INCOMPLETE", *, script=SCRIPT, extra=()):
        plan = self.root / "plan.json"
        save(plan, self.plan)
        def snapshot():
            return {f: stamp(f) for f in self.root.rglob("*") if f.is_file()}
        initial = snapshot()
        cmd = [sys.executable, "-B", str(script), "--plan", str(plan),
               "--source", str(self.source), "--target", str(self.target),
               "--target-build", self.build, "--target-capture", self.capture, *extra]
        proc = subprocess.run(cmd, cwd=self.root, capture_output=True, text=True, timeout=10)
        self.assertEqual(snapshot(), initial)
        self.assertEqual(proc.returncode, 2 if status == "INCOMPLETE" else 0, proc.stdout + proc.stderr)
        self.assertNotIn("hidden-test-value", proc.stdout)
        report = json.loads(proc.stdout)
        self.assertEqual(report["status"], status, report)
        self.assertTrue(report["diagnosticOnly"])
        self.assertFalse(report["formal"])
        return report

    def test_preview_accepts_equivalent_viewport_representations(self):
        self.context["viewport"] = [24, 10]
        self.cli("NO_DIFFERENCES")
        self.context["viewport"] = [23, 10]
        self.cli("INCOMPLETE")

    def test_preview_uses_bound_content_coordinates(self):
        self.plan["visualChecks"] = dict(statusBarPx=dict(source=1, target=0))
        for frame, top in ((self.source, 1), (self.target, 0)):
            data = json.loads(frame.read_bytes())
            image = frame.parent / "view.png"
            if top:
                raw = Image.new("RGBA", (24, 11), "black")
                raw.paste("white", (0, 1, 24, 11))
                raw.save(image)
            data["screenshot"]["sha256"] = stamp(image)
            data["captureSpace"] = dict(rawViewport=dict(width=24, height=10+top), contentBounds=[0, top, 24, 10+top],
                                        source="runtime-window", stable=True, captures=dict(screenshot=stamp(image)))
            save(frame, data)
        self.plan["sourceFrameSha256"] = stamp(self.source)
        self.cli("NO_DIFFERENCES")
        self.plan["visualChecks"]["statusBarPx"]["target"] = 1
        self.assertIn("geometry", self.cli()["reason"])

    def test_detached_role_without_project_or_workflow(self):
        self.ledger.unlink()
        script = self.root / "independent role" / SCRIPT.name
        script.parent.mkdir()
        shutil.copyfile(SCRIPT, script)
        entry = SKILLS / "x2x-migration-orchestrator"
        result = self.cli("NO_DIFFERENCES", script=script, extra=("--entry", str(entry)))
        self.assertEqual(result["screen"]["changed"], 0)
        self.assertEqual(result["components"][0]["deltaPx"], [0, 0, 0, 0])

    def test_invalid_entry_does_not_fall_back_to_another_installation(self):
        scripts = SKILLS / "x2x-migration-orchestrator/scripts"
        with patch.dict(os.environ, PYTHONPATH=str(scripts)):
            report = self.cli(extra=("--entry", str(self.root / "missing")))
        self.assertIn("--entry", report["reason"])

    def test_refresh_requires_current_candidate_and_keeps_reference(self):
        before = self.cli("NO_DIFFERENCES")
        self.capture = "next"
        self.assertIn("stale", self.cli()["reason"])
        self.build = "c"*64
        self.make_frame("target", point=(8, 5))
        after = self.cli("DIFFERENCES")
        self.assertEqual(before["sourceFrameSha256"], after["sourceFrameSha256"])
        self.assertNotEqual(before["targetFrameSha256"], after["targetFrameSha256"])
        self.assertEqual(after["components"][0]["pixels"]["changed"], 1)

    def test_exact_pixels_include_alpha_and_outside_selected_area(self):
        self.make_frame("target", point=(22, 2), color=(255, 255, 255, 0))
        report = self.cli("DIFFERENCES")
        self.assertEqual(report["screen"]["region"], [22, 2, 1, 1])
        self.assertTrue(all(not r["different"] for r in report["components"]))

    def test_shared_invalid_attributes_are_not_evidence(self):
        for key, value in (("fontSize", None), ("resourceSha256", "missing")):
            self.plan["components"][0]["attributes"] = [key]
            for side in ("source", "target"):
                self.make_frame(side, lambda nodes: nodes[1].update({key: value}))
            self.plan["sourceFrameSha256"] = stamp(self.source)
            self.assertIn("gap", self.cli()["components"][0])

    def test_duplicate_tree_attributes_cannot_hide_a_difference(self):
        tree = self.target.parent / "tree.json"
        tree.write_text(tree.read_text().replace('"fontSize": 4', '"fontSize": 40, "fontSize": 4'))
        manifest = json.loads(self.target.read_bytes())
        manifest["tree"]["sha256"] = stamp(tree)
        save(self.target, manifest)
        self.cli()

    def test_nested_project_style_is_compared_without_exposing_values(self):
        for side, flag in (("source", True), ("target", 1)):
            self.make_frame(side, lambda items: items[1].update(style={"emphasis": flag}))
        self.plan["sourceFrameSha256"] = stamp(self.source)
        row = self.cli("DIFFERENCES")["components"][0]
        self.assertEqual(row["changedAttributes"], ["style"])
        self.assertNotIn("emphasis", json.dumps(row))

    def test_layout_text_and_style_even_if_same_pixels(self):
        self.make_frame("target", lambda nodes: nodes[1].update(
            text="different", fontSize=5, bounds=[8, 0, 14, 10]))
        row = self.cli("DIFFERENCES")["components"][0]
        self.assertEqual(row["deltaPx"], [2, 0, 2, 0])
        self.assertEqual(row["region"], [6, 0, 8, 10])
        self.assertEqual(row["changedAttributes"], ["fontSize", "text"])

    def test_component_matches_but_adjacent_layout_and_unselected_control_regress(self):
        def regress(items):
            items[2].update(bounds=[12, 2, 18, 9])
            items[3].update(clickable=False)
        self.make_frame("target", regress)
        report = self.cli("DIFFERENCES")
        self.assertFalse(report["components"][0]["different"])
        self.assertTrue(report["components"][2]["different"])
        self.assertEqual(report["interactions"]["issues"][0]["kind"], "capability-lost")

    def test_missing_ambiguous_or_private_data_never_matched_by_position(self):
        for mutate in (lambda items: items[1].pop("fontSize"),
                       lambda items: items.append(items[1]),
                       lambda items: items[1].update(password=True),
                       lambda items: items[1].update(itemKey="second"),
                       lambda items: items[1].update(hidden=True)):
            self.make_frame("target", mutate)
            self.assertIn("gap", self.cli()["components"][0])

    def test_context_anchor_identity_and_capture_must_match(self):
        self.make_frame("target", lambda items: items[0].update(hidden=True))
        self.assertIn("anchor", self.cli()["reason"])
        self.make_frame("target")
        original = json.loads(self.target.read_bytes())
        for update in [dict(stable=False), dict(runId="source"), dict(buildSha256="a"*64),
                       dict(tree=dict(original["tree"], captureId="original")),
                       *[dict(context=dict(self.context, **{k: v})) for k, v in
                         dict(locale="en", state="other", theme="dark", fontScale=2,
                              inputSha256="e"*64, scroll=[0, 1]).items()]]:
            save(self.target, dict(original, **update))
            self.cli()

    def test_stale_source_or_corrupt_target(self):
        data = self.source.read_bytes()
        self.source.write_bytes(data + b" ")
        self.assertIn("reference", self.cli()["reason"])
        self.source.write_bytes(data)
        for name in ("tree.json", "view.png"):
            self.make_frame("target")
            media = self.target.parent / name
            media.write_bytes(b"invalid")
            self.assertIn("modified", self.cli()["reason"])
        manifest = json.loads(self.target.read_bytes())
        manifest["screenshot"].update(sha256=stamp(media))
        save(self.target, manifest)
        self.assertIn("screenshot", self.cli()["reason"])

    def test_false_image_dimensions_and_bad_png_integrity(self):
        image = self.target.parent / "view.png"
        manifest = json.loads(self.target.read_bytes())
        damaged = bytearray(image.read_bytes())
        damaged[damaged.index(b"IDAT") + 4] ^= 1
        image.write_bytes(damaged)
        manifest["screenshot"]["sha256"] = stamp(image)
        save(self.target, manifest)
        self.assertIn("screenshot", self.cli()["reason"])
        Image.new("RGBA", (24, 11)).save(image)
        manifest["screenshot"]["sha256"] = stamp(image)
        save(self.target, manifest)
        self.assertIn("dimensions", self.cli()["reason"])

    def test_high_precision_png_cannot_collapse_to_equal_rgba(self):
        for frame, value in ((self.source, 512), (self.target, 1024)):
            path = frame.parent / "view.png"
            Image.new("I;16", (24, 10), value).save(path)
            manifest = json.loads(frame.read_bytes())
            manifest["screenshot"]["sha256"] = stamp(path)
            save(frame, manifest)
        self.plan["sourceFrameSha256"] = stamp(self.source)
        self.assertIn("bit depth", self.cli()["reason"])

    def test_explicit_rename_and_implicit_identity_must_not_share_one_target(self):
        self.make_frame("source", lambda items: items.append(dict(id="heading", bounds=[0, 0, 1, 1])))
        self.plan["sourceFrameSha256"] = stamp(self.source)
        self.assertIn("ambiguous", self.cli()["components"][0]["gap"])

    def test_sibling_with_repeated_key_cannot_be_paired_by_position(self):
        self.make_frame("target", lambda items: items.append(items[2]))
        self.assertEqual(self.cli()["components"][2]["gap"], "neighbor-identity")

    def test_anchor_must_be_independent_and_components_unique(self):
        self.plan["anchor"] = dict(id="title")
        self.assertIn("anchor", self.cli()["reason"])
        self.plan["anchor"] = dict(id="header")
        self.plan["components"] *= 2
        self.assertIn("duplicate", self.cli()["reason"])

    def test_escape_or_reused_media_rejected_even_if_bytes_are_identical(self):
        manifest = json.loads(self.target.read_bytes())
        manifest["screenshot"]["path"] = "../source/view.png"
        save(self.target, manifest)
        self.cli()
        self.make_frame("target")
        media = self.target.parent / "view.png"
        media.unlink()
        os.link(self.source.parent / media.name, media)
        self.assertIn("reused", self.cli()["reason"])
