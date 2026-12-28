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

    def test_local_effect_requires_equivalent_endpoints_with_same_public_step(self):
        a,b = "a"*64,"b"*64
        self.rule["signals"] = dict(effects=dict(select=dict(kind="node", step="tap", expect="change", binding="f"*64)))
        self.pair["signals"] = dict(source=dict(effects=dict(select=[a,b])), target=dict(effects=dict(select=[a,a])))
        result = self.execute(self.request)
        self.assertFalse(result["accepted"])
        self.assertEqual(result["rows"]["a"]["local"], {"local:select": "outcome"})
        self.pair["signals"]["target"]["effects"]["select"] = [b,b]
        self.assertEqual(self.execute(self.request)["rows"]["a"]["local"], {"local:select": "initial"})
        self.pair["signals"]["target"]["effects"]["select"] = [a,b]
        self.assertTrue(self.execute(self.request)["accepted"])
        self.pair["signals"]["source"]["effects"]["select"] = [a,a]
        self.execute(self.request, False)
        self.pair["signals"].clear()
        self.execute(self.request, False)

    def test_dynamic_selector_cannot_silently_disappear(self):
        self.rule["signals"] = dict(content=dict(balance=dict(channel="logic", kind="semantic-dynamic",
                                                             binding="a"*64)), facts=dict(balance="semantic-dynamic"))
        self.execute(self.request, False)
        self.pair["signals"] = dict(source=dict(facts=dict(balance="a"*64)), target=dict(facts=dict(balance="b"*64)))
        self.assertEqual(self.execute(self.request)["rows"]["a"]["repairChannels"], ["dynamic:balance"])
        self.rule["signals"]["content"]["balance"]["kind"] = "uncontrolled"
        self.execute(self.request, False)

    def test_dynamic_media_cannot_disappear_or_replace_native_comparison(self):
        self.rule["dimensions"].append("ui")
        self.rule["signals"] = dict(content=dict(clip=dict(channel="video", kind="transient", binding="b"*64)))
        self.execute(self.request, False)
        self.pair["signals"] = dict(source=dict(media=dict(video="a"*64)), target=dict(media=dict(video="b"*64)))
        self.execute(self.request, False)
        self.pair["verifiedChecks"] = {"video": "PASS"}
        self.assertTrue(self.execute(self.request)["accepted"])
        self.pair["verifiedChecks"]["video"] = "FAIL"
        self.assertEqual(self.execute(self.request)["rows"]["a"]["repairChannels"], ["video"])
        del self.pair["signals"]["target"]["media"]["video"]
        self.execute(self.request, False)

    def test_invalid_dynamic_basis_and_extra_fact_are_rejected(self):
        for kind, channel in (("transient","logic"), ("render-noise","video"), ("semantic-dynamic","after")):
            self.rule["signals"] = dict(content=dict(a=dict(kind=kind,channel=channel,binding="c"*64)))
            self.execute(self.request, False)
        self.rule["signals"] = dict(facts=dict(orphan="deterministic"))
        self.pair["signals"] = {k:dict(facts=dict(orphan="a"*64)) for k in ("source","target")}
        self.execute(self.request, False)

    def test_no_change_is_a_separate_measured_business_assertion(self):
        self.rule["dimensions"].append("path")
        self.rule["signals"] = dict(effects=dict(stay=dict(kind="node", step="submit", expect="unchanged",
                                                          binding="c"*64)))
        self.pair["signals"] = {side:dict(effects=dict(stay=["a"*64,"a"*64])) for side in ("source","target")}
        row = self.execute(self.request)["rows"]["a"]
        self.assertEqual(row["effects"]["stay"], dict(step="submit", kind="node", expected="unchanged",
                                                      observed="unchanged", status="PASS"))
        self.assertNotIn("stepEffect", row["goals"])
        self.pair["signals"]["target"]["effects"]["stay"][1] = "b"*64
        row = self.execute(self.request)["rows"]["a"]
        self.assertEqual(row["effects"]["stay"]["phase"], "outcome")
        self.assertEqual(row["repairChannels"], ["local:stay"])
