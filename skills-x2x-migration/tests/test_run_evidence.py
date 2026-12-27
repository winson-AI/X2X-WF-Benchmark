"""在临时工程中运行完整插件流程，隔离业务证据及交互树差异。"""
import base64
import hashlib
import json
from pathlib import Path
import sys
import tempfile
import unittest

from projects import prepare

ENTRY = Path(__file__).resolve().parents[1] / "x2x-migration/x2x-migration-orchestrator"
sys.path.insert(0, str(ENTRY / "scripts"))
import x2x


# Run the actual build and observation hooks. The extra probe is a test double.
PROBE = """
import hashlib
import json
from pathlib import Path
import subprocess
import sys

mode = sys.argv[1]
request = json.load(sys.stdin)
side, stage = request["role"].split(".")
source = side == "source"
path = Path(request[side]) / ("price.py" if source else "price.js")
app = path.read_bytes()
proc = subprocess.run(sys.argv[2:], input=json.dumps(request), text=True,
                      stdout=subprocess.PIPE, check=True)
response = json.loads(proc.stdout)
if stage == "build":
    response["buildSha256"] = hashlib.sha256(app).hexdigest()
else:
    original = not source and app == (Path(__file__).parent / "target/price.js").read_bytes()
    if mode.startswith("tree-"):
        attrs = {"id": "pay", "clickable": True}
        if original:
            if mode == "tree-missing":
                del attrs["clickable"]
            else:
                attrs["clickable"] = False
        response["observations"]["tree"] = dict(attributes=attrs, children=[])
    else:
        ctx = request["evidenceContext"]
        run = side if mode == "reused" else side + "-" + ctx["verificationId"]
        record = dict(ctx, runId=run, triggerId="pay", triggerAt=1, channels={
            "network": dict(enabled=True, source="network-probe", start=0, end=5)
        }, events=[])
        if mode == "missing" and not source:
            del record["channels"]["network"]
        if (original and mode in ("repair", "reused")) or (source and mode == "source-conflict"):
            record["events"].append(dict(at=2, channel="network", payload={"action": "submit"},
                                         runId=run, triggerId="pay"))
        response["behaviorEvidence"] = record
        Path("behavior.json").write_text("raw probe")
print(json.dumps(response))
"""


def read(path):
    return json.loads(path.read_bytes())


class RunEvidence(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        base = Path(temp.name).resolve()
        project = prepare("price", base / "project")
        (project / "probe.py").write_text(PROBE)
        self.profile = project / "profile.json"
        self.cases = project / "docs/cases.json"
        self.out = base / "run"

    def execute(self, mode):
        cfg = read(self.profile)
        # This case already agrees on the amount. Only the new evidence can cause a repair.
        case = read(self.cases)[0]
        for side in ("source", "target"):
            for stage in ("build", "observe"):
                key = side + "." + stage
                cfg["plugins"][key] = ["{python}", "{base}/probe.py", mode, *cfg["plugins"][key]]
        if mode.startswith("tree-"):
            case["channels"].append("tree")
            case["interactionCoverage"] = {}
            for side in ("source", "target"):
                cfg[side]["capabilities"].append("tree")
        else:
            case["behaviorEvidence"] = dict(channels={"network": 0}, effects=[])
        if mode == "source-conflict":
            cfg["onConflict"] = "ask"
        x2x.save(self.profile, cfg)
        x2x.save(self.cases, [case])
        return x2x.execute(self.profile, self.out)

    def record(self, attempt):
        path = self.out / f"attempt-{attempt:02d}/target/cases/CASE-1/response.json"
        return read(path)["behaviorEvidence"]

    def test_zero_calls_both_sides_and_hidden_oracles(self):
        result = self.execute("zero")
        self.assertEqual(result["status"], "PASS", result)
        self.assertEqual(result["attempts"], 1)
        for side, folder in (("source", "baseline"), ("target", "attempt-01")):
            root = self.out / folder / side
            request = read(root / "cases/CASE-1/request.json")
            self.assertEqual((root / "cases/CASE-1/behavior.json").read_text(), "raw probe")
            self.assertEqual(read(root / "verification/CASE-1/behavior.json")["status"], "PASS")
            self.assertNotIn("expected", request["case"])
            self.assertNotIn("behaviorEvidence", request["case"])
            self.assertNotIn('"effects"', json.dumps(request))
            ctx = request["evidenceContext"]
            self.assertEqual(set(ctx), {"caseId", "side", "verificationId", "inputSha256", "buildSha256"})
            self.assertEqual((ctx["caseId"], ctx["side"]), ("CASE-1", side))
            self.assertTrue(ctx["verificationId"])
            canonical = json.dumps(request["case"]["input"], ensure_ascii=False,
                                   sort_keys=True, separators=(",", ":")).encode()
            self.assertEqual(ctx["inputSha256"], hashlib.sha256(canonical).hexdigest())
            self.assertEqual(request["collection"]["channels"], ["network"])
            self.assertEqual(ctx["buildSha256"], read(root / "build/response.json")["buildSha256"])
            self.assertEqual(read(root / "cases/CASE-1/response.json")["behaviorEvidence"]["events"], [])

    def test_audit_cannot_replace_measured_target(self):
        audit = self.profile.parent / "alter.py"
        audit.write_text("from pathlib import Path\n"
                         "Path('../target/cases/CASE-1/response.json').write_text('{}')\n"
                         "print('{\"ok\":true}')\n")
        cfg = read(self.profile)
        cfg["plugins"]["audit"] = ["{python}", "{base}/alter.py"]
        x2x.save(self.profile, cfg)
        result = self.execute("zero")
        self.assertEqual(result["status"], "BLOCKED", result)
        self.assertIn("frozen input changed", result["reason"])

    def test_missing_recorder_does_not_start_repair(self):
        result = self.execute("missing")
        self.assertEqual(result["status"], "BLOCKED", result)
        self.assertEqual(self.record(1)["channels"], {})
        self.assertFalse((self.out / "attempt-02").exists())

    def test_source_conflict_precedes_generation(self):
        result = self.execute("source-conflict")
        self.assertEqual(result["status"], "NEEDS_DECISION", result)
        self.assertEqual(result["route"], "SOURCE")
        self.assertEqual(result["sourceConflicts"][0]["id"], "CASE-1")
        self.assertEqual(result["sourceConflicts"][0]["channel"], "behavior")
        self.assertFalse((self.out / "attempt-01").exists())

    def test_measured_difference_repairs_and_preserves_original_events(self):
        result = self.execute("repair")
        self.assertEqual(result["status"], "PASS", result)
        self.assertEqual(result["attempts"], 2)
        first, retry = self.record(1), self.record(2)
        self.assertEqual(first["events"][0]["channel"], "network")
        self.assertEqual(retry["events"], [])
        self.assertEqual(first["inputSha256"], retry["inputSha256"])
        for name in ("verificationId", "runId", "buildSha256"):
            self.assertNotEqual(first[name], retry[name])
        gaps = read(self.out / "attempt-01/gaps.json")
        self.assertEqual([gap["channel"] for gap in gaps], ["behavior"])
        self.assertEqual(gaps[0]["route"], "IMPLEMENTATION")
        self.assertEqual(gaps[0]["actual"][0]["reason"], "event count mismatch")
        self.assertEqual(gaps[0]["inputSha256"], first["inputSha256"])
        pending = read(self.out / "attempt-01/replays.json")["CASE-1"]
        self.assertEqual(pending["inputSha256"], retry["inputSha256"])
        self.assertEqual(read(self.out / "attempt-02/replays.json"), {})
        self.assertEqual(read(self.out / "attempt-02/generate/request.json")["gaps"], gaps)
        self.assertFalse((self.out / "attempt-01/audit").exists())
        self.assertTrue((self.out / "attempt-02/audit/response.json").is_file())

    def test_reused_execution_blocks_repair_even_with_new_verification_id(self):
        result = self.execute("reused")
        self.assertEqual(result["status"], "BLOCKED", result)
        first, retry = self.record(1), self.record(2)
        self.assertEqual(first["runId"], retry["runId"])
        self.assertNotEqual(first["verificationId"], retry["verificationId"])
        self.assertFalse((self.out / "attempt-02/audit").exists())

    def test_explicit_interaction_loss_goes_to_repair(self):
        result = self.execute("tree-lost")
        self.assertEqual(result["status"], "PASS", result)
        self.assertEqual(result["attempts"], 2)
        gaps = read(self.out / "attempt-01/gaps.json")
        issue = next(gap for gap in gaps if gap["channel"] == "interactionCoverage")
        self.assertEqual(issue["actual"][0]["kind"], "capability-lost")
        self.assertEqual(issue["route"], "IMPLEMENTATION")
        self.assertEqual(read(self.out / "attempt-02/gaps.json"), [])

    def test_capture_does_not_relax_cli_png_contract(self):
        shot = self.out.with_suffix(".jpg")
        shot.write_bytes(base64.b64decode(
            "/9j/4AAQSkZJRgABAQAAAQABAAD/2wBDAAgGBgcGBQgHBwcJCQgKDBQNDAsLDBkSEw8UHRofHh0aHBwg"
            "JC4nICIsIxwcKDcpLDAxNDQ0Hyc5PTgyPC4zNDL/wAALCAABAAEBAREA/8QAFAABAAAAAAAAAAAAAAAA"
            "AAAACP/EABQQAQAAAAAAAAAAAAAAAAAAAAD/2gAIAQEAAD8AP7//2Q=="))
        cfg = dict(capture=True, viewport={"width": 1, "height": 1})
        self.assertEqual(x2x.media_digest(shot, "screenshot", host=True, **cfg),
                         hashlib.sha256(shot.read_bytes()).hexdigest())
        with self.assertRaisesRegex(ValueError, "invalid media"):
            x2x.media_digest(shot, "screenshot", host=False, **cfg)
        shot.write_bytes(base64.b64decode("iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAQAAAC1HAwCAAAAC0lEQVR42"
                                          "mNk+A8AAQUBAScY42YAAAAASUVORK5CYII="))
        self.assertEqual(x2x.media_digest(shot, "screenshot", host=False, **cfg),
                         hashlib.sha256(shot.read_bytes()).hexdigest())

    def test_unexported_interaction_requires_more_evidence(self):
        result = self.execute("tree-missing")
        self.assertEqual(result["status"], "BLOCKED", result)
        self.assertEqual(result["issues"][0]["kind"], "attribute-unknown")
        target = read(self.out / "attempt-01/target/cases/CASE-1/response.json")
        self.assertNotIn("clickable", target["observations"]["tree"]["attributes"])
        self.assertFalse((self.out / "attempt-02").exists())
