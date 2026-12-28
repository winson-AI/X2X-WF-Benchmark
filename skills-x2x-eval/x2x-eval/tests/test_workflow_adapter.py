"""Use only the published evaluator, without migration modules or project plugins."""
import json
from pathlib import Path
import subprocess
import sys
import unittest


class WorkflowAdapter(unittest.TestCase):
    def execute(self, data, valid=True):
        script = Path(__file__).resolve().parents[1] / "scripts/workflow_adapter.py"
        proc = subprocess.run([sys.executable, "-I", "-B", str(script)], capture_output=True,
                              input=data if isinstance(data, bytes) else json.dumps(data).encode())
        self.assertEqual(proc.returncode == 0, valid, proc.stderr)
        if valid:
            return json.loads(proc.stdout)["result"]

    def setUp(self):
        stamp = "a" * 64
        self.rule = dict(id="a", source=stamp, basis="paired", dimensions=["functional"], exact=["logic"], goals={})
        self.pair = dict(source=dict(logic=stamp), target=dict(logic=stamp), route=None, proof=stamp,
                         exitCodes=[], readings={}, failedChecks=[])
        self.request = dict(protocol="x2x.workflow-evaluation", action="evaluate", cases=[self.rule],
                            pairs={"a": self.pair}, context=dict(attempt=1, sample=1, count=1, final=True,
                                                               candidate=stamp, plan=stamp))

    def test_source_scope_and_channel_are_mandatory(self):
        self.assertTrue(self.execute(self.request)["accepted"])
        self.pair["target"]["logic"] = "b" * 64
        self.assertEqual(self.execute(self.request)["rows"]["a"]["differences"], ["logic"])
        self.pair["target"].clear()
        self.execute(self.request, False)
        self.request["pairs"].clear()
        self.execute(self.request, False)
        self.execute(b'{"action":"plan","action":"evaluate"}', False)

    def test_thresholds_use_exact_counts_and_strict_operators(self):
        self.rule["dimensions"].extend(["ui", "dom", "path"])
        for key, unit, dimension in (("changedPixelRatio", "ratio", "UI"), ("maxPositionDelta", "px", "DOM"),
                                     ("checkpointDeltaMs", "ms", "Path")):
            self.rule["goals"][key] = dict(metric=key, dimension=dimension, operator="<", threshold=1, unit=unit)
            self.pair["readings"][key] = dict(value=1)
        self.pair["readings"]["changedPixelRatio"] = dict(value=1.0, ratio=[10**20 - 1, 10**20])
        row = self.execute(self.request)["rows"]["a"]
        self.assertEqual(row["goals"], dict(changedPixelRatio="MET", maxPositionDelta="OVER", checkpointDeltaMs="OVER"))
        self.assertEqual(row["route"], "IMPLEMENTATION")
        self.pair["readings"].clear()
        self.execute(self.request, False)

    def test_assertion_requires_executed_check(self):
        self.rule.update(basis="assertion", exact=[])
        self.pair.update(source={}, target={})
        self.execute(self.request, False)
        self.pair["exitCodes"] = [False]
        self.execute(self.request, False)
        self.pair["exitCodes"] = [1]
        self.assertEqual(self.execute(self.request)["rows"]["a"]["route"], "TEST")

    def test_unmeasured_pair_never_passes(self):
        self.rule.update(exact=[])
        self.pair.update(source={}, target={})
        self.execute(self.request, False)
        self.pair["verifiedChecks"] = dict(targetBehavior="FAIL")
        row = self.execute(self.request)["rows"]["a"]
        self.assertEqual(row["repairChannels"], ["targetBehavior"])
        self.pair["verifiedChecks"]["targetBehavior"] = "PASS"
        self.assertTrue(self.execute(self.request)["accepted"])

    def test_metric_semantics_must_match_frozen_catalogue(self):
        goal = dict(dimension="DOM", unit="px", metric="maxPositionDelta", operator="<=", threshold=1)
        self.rule["dimensions"].extend(["dom", "ui"])
        self.pair["readings"]["g"] = dict(value=0)
        for changes in [dict(dimension="UI"), dict(unit="ratio"), dict(operator=">="),
                        dict(operator="<", threshold=0), dict(threshold=True)]:
            self.rule["goals"]["g"] = dict(goal, **changes)
            self.execute(self.request, False)
        self.rule["goals"]["g"] = goal
        for reading in [dict(value=0, ratio=[0, 1]), dict(value=-1), dict(value=True)]:
            self.pair["readings"]["g"] = reading
            self.execute(self.request, False)
