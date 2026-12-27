"""单次交付复查仅信任有效终态和本轮材料。"""
import json
import subprocess
import sys
import unittest
from unittest.mock import patch

import test_browser
import test_run_evidence
from test_detached import get, sha, put
from test_run_evidence import x2x

import delivery_review


class RunReview(unittest.TestCase):
    def fixture(self, suite=test_run_evidence.RunEvidence):
        project = suite()
        self.addCleanup(project.doCleanups)
        project.setUp()
        self.root = project.out
        return project

    def review(self, expected):
        with patch("subprocess.run", side_effect=AssertionError("unexpected execution")):
            report = delivery_review.run_report(self.root)
        self.assertEqual(expected, report["evidenceStatus"], report)
        return report["checklist"]

    def test_final_round_only_raw_evidence_and_inputs(self):
        project = self.fixture()
        result = project.execute("repair")
        self.assertEqual(result["status"], "PASS", result)
        self.assertEqual(sha(self.root / "delivery.json"), result["deliverySha256"])
        self.assertEqual(get(self.root / "result.json"), result)
        (self.root / "attempt-01/target/cases/CASE-1/response.json").unlink()
        self.assertEqual(self.review("CURRENT"), [])
        for relative, reason in (("attempt-02/target/cases/CASE-1/behavior.json", "OBSERVATION"),
                                 ("attempt-02/audit/response.json", "AUDIT"),
                                 ("baseline/source/cases/CASE-1/response.json", "OBSERVATION"),
                                 ("inputs.json", "INPUT"), (project.cases, "INPUT")):
            with self.subTest(file=relative):
                path = self.root / relative
                data = path.read_bytes()
                path.unlink()
                missing = self.review("STALE")
                self.assertEqual((missing[0]["reason"], missing[0]["pathId"]), (reason, "CASE-1"))
                path.write_bytes(data + b" ")
                self.assertEqual(missing[0]["condition"], "MISSING")
                self.assertEqual(self.review("STALE")[0]["condition"], "INVALID")
                path.write_bytes(data)
                self.assertEqual(self.review("CURRENT"), [])
        self.assertEqual(get(self.root / "result.json"), result)

    def test_original_hook_receipts_are_pinned_before_audit(self):
        project = self.fixture()
        cfg = get(project.profile)
        wrapper = project.profile.parent / "replace.py"
        wrapper.write_text(
            "from pathlib import Path\nimport sys, subprocess\n"
            "Path('../analysis/response.json').write_text('{}')\n"
            "subprocess.run(sys.argv[1:], check=True)\n")
        cfg["plugins"]["audit"] = ["{python}", "{base}/replace.py", *cfg["plugins"]["audit"]]
        put(project.profile, cfg)
        self.assertEqual(project.execute("zero")["status"], "PASS")
        self.assertEqual(self.review("STALE")[0]["artifact"], "attempt-01/analysis/response.json")

    def test_relative_run_path_matches_absolute_review(self):
        project = self.fixture()
        self.assertEqual(project.execute("zero")["status"], "PASS")
        response = subprocess.check_output([sys.executable, "-B", x2x.__file__, "delivery-review",
                                            "./" + self.root.name], cwd=self.root.parent)
        self.assertEqual(json.loads(response)["evidenceStatus"], "CURRENT")

    def test_workspace_identity_survives_archive_move_but_rejects_drift(self):
        project = self.fixture()
        result = x2x.execute(project.profile, workspace=self.root)
        self.assertEqual(result["status"], "PASS", result)
        self.root = (self.root / result["runRoot"]).rename(self.root / "archived")
        self.review("CURRENT")
        for changed in (dict(artifactPair={}), dict(runRoot="other")):
            put(self.root / "result.json", dict(result, **changed))
            self.assertEqual(self.review("STALE")[0]["reason"], "RESULT")

    def test_provider_handoff_requires_matching_records(self):
        project = self.fixture(test_browser.BrowserTests)
        project.hooks["target.observe"] = test_browser.UNAVAILABLE
        result = project.execute()
        self.assertEqual(result["status"], "PASS", result)
        self.review("CURRENT")
        route = self.root / "fallback.json"
        route.unlink()
        self.assertEqual(self.review("STALE")[0]["condition"], "MISSING")
        put(route, result["fallback"])
        put(self.root / "result.json", dict(result, fallback={}))
        self.assertEqual(self.review("STALE")[0]["artifact"], "fallback.json")

    def test_read_only_cli_and_case_scope_with_workspace(self):
        project = self.fixture()
        result = x2x.execute(project.profile, workspace=self.root)
        self.assertEqual(result["status"], "PASS", result)
        self.root = project.out / result["runRoot"]
        self.assertEqual(self.review("CURRENT"), [])
        file = self.root / f"attempt-{result['attempts']:02d}/target/cases/CASE-2/response.json"
        outside = project.profile.parent / "saved"
        file.rename(outside)
        file.symlink_to(outside)
        before = {f: sha(f) for f in self.root.rglob("*") if f.is_file()}
        report = json.loads(subprocess.check_output(
            [sys.executable, "-B", x2x.__file__, "delivery-review", self.root], text=True))
        self.assertEqual((report["result"], report["historicalStatus"], report["evidenceStatus"]),
                         ("DELIVERY_REVIEW", "PASS", "STALE"))
        self.assertEqual([item["pathId"] for item in report["checklist"]], ["CASE-2"])
        self.assertEqual(before, {f: sha(f) for f in self.root.rglob("*") if f.is_file()})
        file.unlink()
        outside.rename(file)
        extra = self.root / "target/untracked"
        extra.write_text("new target")
        self.assertEqual(len(self.review("STALE")), result["caseCount"])
        extra.unlink()
        (self.root / "target" / result["changed"][0]).write_text("changed target")
        self.assertEqual(self.review("STALE")[0]["reason"], "IMPLEMENTATION")

    def test_partial_history_and_diagnostic_never_promote_delivery(self):
        project = self.fixture()
        result = project.execute("source-conflict")
        self.assertNotEqual(result["status"], "PASS")
        self.assertFalse((self.root / "delivery.json").exists())
        self.review("UNKNOWN")
        put(self.root / "runtime-coverage.json", dict(status="PASS"))
        put(self.root / "result.json", dict(result, status="PASS"))
        self.assertEqual(self.review("UNKNOWN")[0]["reason"], "MANIFEST")

    def test_manifest_and_result_binding(self):
        project = self.fixture()
        result = project.execute("zero")
        self.review("CURRENT")
        put(self.root / "result.json", dict(result, attempts=9))
        self.assertEqual(self.review("STALE")[0]["reason"], "RESULT")
        put(self.root / "result.json", result)
        manifest = self.root / "delivery.json"
        partial = get(manifest)
        del partial["files"]["baseline/source/cases/CASE-1/response.json"]
        put(manifest, partial)
        self.assertEqual(self.review("STALE")[0]["reason"], "MANIFEST")
        put(self.root / "result.json", dict(result, deliverySha256=sha(manifest)))
        self.review("UNKNOWN")
        manifest.unlink()
        self.review("UNKNOWN")
        self.assertFalse(manifest.exists())

    def test_capture_cannot_replace_earlier_file_or_change_acceptance(self):
        project = self.fixture()
        original = delivery_review.capture

        def occupied(root, *args):
            (root / "delivery.json").write_text("reserved")
            original(root, *args)

        with patch.object(delivery_review, "capture", occupied):
            self.assertEqual(project.execute("zero")["status"], "PASS")
        self.assertEqual((self.root / "delivery.json").read_text(), "reserved")
        self.review("UNKNOWN")

    def test_provider_fallback_uses_actual_run(self):
        project = self.fixture(test_browser.BrowserTests)
        project.hooks["target.observe"] = test_browser.UNAVAILABLE
        result = project.execute()
        self.assertEqual(result["status"], "PASS", result)
        file = "baseline/source/cases/count/response.json"
        (self.root / file).unlink()
        self.review("CURRENT")
        (self.root / result["evidenceRoot"] / file).unlink()
        self.review("STALE")
        put(self.root / "result.json", dict(result, evidenceRoot="../outside"))
        self.review("UNKNOWN")
