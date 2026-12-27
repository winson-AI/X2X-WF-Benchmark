"""分片命令按规划中的输入、动作、预期和双端实际值核验。"""
from copy import deepcopy
import json
from pathlib import Path
import struct
import sys
import tempfile
import unittest
from unittest.mock import patch
import zlib

from test_detached import put, sha

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "x2x-migration/x2x-migration-orchestrator/scripts"))
import case_quality
import evidence
import image_evidence
import joint_assessment as joint
import scenario_retrospect


def grayscale(width, height, *streams, interlace=0):
    def chunk(kind, data):
        return struct.pack(">I", len(data)) + kind + data + struct.pack(">I", zlib.crc32(kind + data))
    header = struct.pack(">IIBBBBB", width, height, 8, 0, 0, 0, interlace)
    return (b"\x89PNG\r\n\x1a\n" + chunk(b"IHDR", header)
            + b"".join(chunk(b"IDAT", payload) for payload in streams) + chunk(b"IEND", b""))


def pixel(value):
    return grayscale(1, 1, zlib.compress(bytes([0, value])))


def video_probes(captures):
    return {side: dict(decoded=True, durationMs=100, sha256=values["video"],
                       frames=[dict(atMs=6, sha256=evidence.gov.digest(side))])
            for side, values in captures.items()}


class PlannedObservations(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name).resolve()
        self.check = dict(acceptanceIds=["sum"], acceptanceCheckIds=["read"], kind="integration-test",
                          target="terminal")
        self.spec = dict(id="path", plannedCaseId="sum", acceptanceId="sum", acceptanceCheckId="read",
                         kind="integration-test", target="terminal", input={"price": 20},
                         actions=[{"type": "click", "target": "submit"}],
                         channels=["logic", "balance"], expected={"logic": "secret"})
        self.pair = {side: dict(caseId="path", side=side, runId=side, verificationId="v",
                                consumedInput=self.spec["input"], actions=self.spec["actions"],
                                observations={"logic": "secret", "balance": 0})
                     for side in ("source", "target")}

    def route(self, expected):
        report = evidence.evaluate(self.root, {"paths": [self.spec]}, self.check, "v", {"path": self.pair}, set())
        self.assertEqual(report["path"]["route"], expected, report)
        self.assertNotIn("secret", json.dumps(report))
        return report["path"]

    def store(self, name, payload):
        put(self.root / name, payload)
        return dict(path=name, sha256=sha(self.root / name))

    def test_requests_omit_oracles_and_use_file_tree(self):
        self.spec.update(ui=True, channels=["logic", "tree", "components", "interaction", "video",
                                           "screenshot", "after"],
                         assertionBasis={"expected:logic": {"kind": "test", "ref": "private"}})
        evidence.require_ready([self.spec])
        request = evidence.request(self.spec)
        self.assertEqual(request["actions"], self.spec["actions"])
        self.assertEqual(request["mediaChannels"], ["after", "screenshot", "video"])
        self.assertTrue(request["tree"])
        self.assertEqual(request["observationChannels"], ["logic", "components", "interaction"])
        self.assertNotIn("secret", json.dumps(request))
        self.assertNotIn("private", json.dumps(request))
        self.assertEqual(case_quality.output_refs(self.spec, False), {"expected:logic"})
        self.spec["assertionBasis"]["expected:logic"]["kind"] = "inferred"
        with self.assertRaisesRegex(ValueError, "unverified-assertion"):
            evidence.require_ready([self.spec])

    def test_reject_unsupported_or_unbound_oracles_before_execution(self):
        for key in ("video", "screenshot", "after"):
            path = dict(self.spec, channels=["logic", key], expected={"logic": "secret", key: "digest"})
            with self.subTest(key=key), self.assertRaisesRegex(ValueError, "media expectations"):
                evidence.require_ready([path])
        for delta in (dict(expected={}), dict(expected={"logic": None}), dict(channels=[]),
                      dict(channels=["logic", "logic"]), dict(actions=None), dict(ui=True)):
            with self.subTest(delta=delta), self.assertRaisesRegex(ValueError, "planned observations"):
                evidence.require_ready([dict(self.spec, **delta)])
        gaps = evidence.preflight([self.spec], {"target": {"capabilities": ["logic"]}}, self.root)
        self.assertEqual(gaps["issues"], [dict(caseId="path", field="balance", side="target",
                                              reason="unsupported-channel")])

    def test_oracle_failure_routes_reflect_which_side_disagrees(self):
        self.route(None)
        self.pair["target"]["observations"]["logic"] = "other"
        self.route("IMPLEMENTATION")
        self.pair["source"]["observations"]["logic"] = "other"
        self.route("REVIEW")
        self.pair["target"]["observations"]["logic"] = "secret"
        self.route("SOURCE")

    def test_unasserted_channels_must_match_with_exact_json_types(self):
        self.pair["target"]["observations"]["balance"] = False
        result = self.route("IMPLEMENTATION")
        self.assertEqual(result["results"]["targetChannels"]["issues"][0]["channel"], "balance")
        self.pair["target"]["observations"]["balance"] = 0.0
        self.route("IMPLEMENTATION")

    def test_missing_measurements_and_incomparable_actions_are_not_repairs(self):
        target = self.pair["target"]
        for key in ("actions", "observations"):
            saved = target.pop(key)
            self.route("TEST")
            target[key] = saved
        target["actions"] = []
        self.route("DATA")
        target["actions"] = self.spec["actions"]
        target["observations"].pop("balance")
        self.route("TEST")
        target["observations"]["balance"] = None
        self.route("TEST")
        target["observations"]["balance"] = 0
        target["runId"] = self.pair["source"]["runId"]
        self.route("TEST")

    def test_late_missing_media_preserves_known_path_difference_without_a_partial_pass(self):
        self.captures("screenshot")
        self.pair["target"]["observations"]["logic"] = "wrong"
        del self.pair["target"]["screenshot"]
        result = self.route("TEST")
        self.assertEqual(set(result["results"]), {"targetChannels"})
        issues = joint.measured(result)
        self.assertEqual({(i["channel"], i["remediation"]) for i in issues},
                         {("logic", "REPAIR_BEHAVIOR"), ("screenshot", "COLLECT_TARGET")})
        dims = joint.dimensions(self.spec, "BLOCKED", issues)
        self.assertEqual(dims["UI"], {"status": "MISSING"})
        self.assertEqual(dims["Path"], {"status": "DIFFERENCE"})

    def test_invalid_tree_or_viewport_cannot_erase_measured_values(self):
        self.captures("screenshot")
        self.spec["channels"].append("tree")
        for side, row in self.pair.items():
            row["tree"] = self.store(side, {"id": "root"})
        target = self.pair["target"]
        target["observations"]["balance"] = 5
        for key, channel in (("tree", "tree"), ("viewport", "screenshot")):
            with self.subTest(key=key):
                original = target.pop(key)
                issues = joint.measured(self.route("TEST"))
                self.assertEqual({(i["channel"], i["measurement"]) for i in issues},
                                 {("balance", "FAIL"), (channel, "BLOCKED")})
                target[key] = original

    def test_missing_channel_cannot_erase_another_observed_defect(self):
        for side in ("source", "target"):
            with self.subTest(side=side):
                row = self.pair[side]
                original = row["observations"]
                row["observations"] = {"logic": "wrong"}
                issues = joint.measured(self.route("TEST"))
                self.assertEqual({(i["channel"], i["measurement"]) for i in issues},
                                 {("logic", "FAIL"), ("balance", "BLOCKED")})
                self.assertEqual(joint.dimensions(self.spec, "BLOCKED", issues)["Path"],
                                 {"status": "DIFFERENCE", "missingEvidence": True})
                row["observations"] = original

    def test_partial_values_preserve_independent_tree_and_all_missing_channels(self):
        self.spec["channels"].append("tree")
        for side, row in self.pair.items():
            row["tree"] = self.store(side, {"id": "secret-" + side})
        target = self.pair["target"]
        target["observations"] = {"logic": "wrong"}
        for available in (True, False):
            if not available:
                del target["tree"]
            result = self.route("TEST")
            issues = joint.measured(result)
            self.assertCountEqual([(i["channel"], i["remediation"]) for i in issues],
                                  [("logic", "REPAIR_BEHAVIOR"), ("balance", "COLLECT_TARGET"),
                                   ("tree", "REPAIR_LAYOUT" if available else "COLLECT_TARGET")])
            self.assertEqual(joint.dimensions(self.spec, "BLOCKED", issues)["DOM"]["status"],
                             "DIFFERENCE" if available else "MISSING")

    def test_absent_value_record_cannot_erase_verified_dom_difference(self):
        self.spec["channels"].append("tree")
        for side, row in self.pair.items():
            row["tree"] = self.store(side, {"id": side})
        del self.pair["target"]["observations"]
        issues = joint.measured(self.route("TEST"))
        self.assertCountEqual([(i["channel"], i["measurement"]) for i in issues],
                              [("tree", "FAIL"), ("logic", "BLOCKED"), ("balance", "BLOCKED")])

    def test_absent_tree_has_only_a_tree_blocker_even_with_an_explicit_oracle(self):
        self.spec["channels"].append("tree")
        self.spec["expected"]["tree"] = {"id": "declared"}
        result = self.route("TEST")
        self.assertEqual([(i["channel"], i["remediation"]) for i in joint.measured(result)],
                         [("tree", "COLLECT_SOURCE")])

    def test_file_trees_are_bound_and_compared_even_without_interaction_checks(self):
        self.spec["channels"].append("tree")
        one, two = {"id": "first"}, {"id": "second"}
        for side, row in self.pair.items():
            row["tree"] = self.store(side, one)
        self.route(None)
        self.pair["target"]["tree"] = self.store("target", two)
        self.route("IMPLEMENTATION")
        self.spec["expected"]["tree"] = two
        self.route("SOURCE")
        self.pair["source"]["observations"]["tree"] = two
        self.route("TEST")
        self.pair["source"].pop("tree")
        self.route("TEST")

    def test_probe_can_supply_business_values_and_agreement_without_mutating_raw_rows(self):
        self.spec.update(expected={"logic": "secret", "balance": 0},
                         observationSources={"source": {"service": ["channel:logic", "channel:balance"]}},
                         observationAgreement={"group": "order", "slots": ["channel:balance"]})
        evidence.require_ready([self.spec])
        row = self.pair["source"]
        row.pop("observations")
        row["build"] = self.store("artifact", {"compiled": True})
        ctx = evidence.context(self.spec, "source", "v", row["build"]["sha256"])
        row["observationRefs"] = {"service": self.store("values", dict(
            ctx, probe="service", runId="source", values={"channel:logic": "secret", "channel:balance": 0}))}
        before = deepcopy(row)
        report = self.route(None)
        self.assertIn("channel:balance", report["agreements"]["source"]["values"])
        self.assertEqual(before, row)
        row["observations"] = {"logic": "different"}
        self.route("REVIEW")

    def captures(self, *keys):
        self.spec["channels"].extend(keys)
        for side, row in self.pair.items():
            row.update(stable=True, viewport=dict(width=1, height=1))
            for key in keys:
                file = self.root / (side + "-" + key)
                file.write_bytes(b"\x00\x01recording fixture" if key == "video" else pixel(0))
                row[key] = dict(path=file.name, sha256=sha(file))
        return {side: {k: row[k]["sha256"] for k in keys} for side, row in self.pair.items()}

    def test_same_symbol_and_redefined_function_do_not_inherit_a_call(self):
        import entry_inventory
        import source_execution
        path = self.root / "amount.py"
        path.write_text("def amount(x): return abs(x)\n"
                        "def amount(x): return x  # amount\n")
        files = {path.name: sha(path)}
        facts = [dict(file=path.name, sha256=sha(path), kind="logic", line=1, id=s, symbol=s)
                 for s in ("abs", "amount")]
        coverage = dict(facts=facts, mappings={f["id"]: ["pay"] for f in facts}, decisions=[])
        cases = [dict(id="pay", anchor=dict(file=path.name, symbol="amount"))]
        scope, calls = entry_inventory.scope_plan(self.root, files, {}, cases, coverage)
        self.assertEqual(scope["scopeStatus"], "REVIEW")
        checks = source_execution.obligations(coverage, cases, scope["sourceEntries"], calls)
        self.assertEqual([checks["pay"][k]["kind"] for k in ("abs", "amount")], ["trace", "trace"])

    def test_independent_result_is_bound_to_the_actual_source_hit(self):
        import source_execution
        import governance as gov
        fact = dict(kind="trace", file="handler", line=12, symbol="notify", sha256="b"*64)
        spec = dict(self.spec, channels=["logic", "fact:n"])
        req = source_execution.request({"factChecks": {"sum": {"n": fact}}}, spec, "nonce")
        hit = dict(fact, count=1, observedSha256=gov.digest({"enabled": False}))
        trace = dict(req["sourceTrace"], hits={"n": hit})
        ref = self.store("trace", trace)
        for value in [dict(enabled=True), None, dict(called=True)]:
            with self.assertRaisesRegex(ValueError, "source behavior"):
                source_execution.collect(self.root, req, dict(sourceTrace=ref, observations={"fact:n": value}))
        self.assertEqual(["n"], source_execution.collect(self.root, req, dict(
            sourceTrace=ref, observations={"fact:n": {"enabled": False}})))
        self.assertNotIn("outputChannel", fact)

    def test_invocation_metadata_is_not_a_business_measurement(self):
        for value in [False, {}, {"exists": True}, {"called": True}, {"durationMs": 1}, {"ok": True}]:
            self.assertEqual(evidence.collect_channels({"fact:x": value}, ["fact:x"]), ({}, ["fact:x"]))
        for value in [0, {"enabled": False}, {"balance": 0}, ["changed"]]:
            self.assertEqual(evidence.collect_channels({"fact:x": value}, ["fact:x"]), ({"fact:x": value}, []))

    def test_status_labels_and_formatted_call_counts_are_not_results(self):
        for key in ("passed", "verified", "skipped", "success", "call_count", "timing-ms", "verification_id"):
            values = {"fact:save": {"nested": {key: 1}}}
            self.assertEqual(evidence.collect_channels(values, ["fact:save"]), ({}, ["fact:save"]))
        self.assertEqual(case_quality.measurement_strength({"called": True, "balance": 0}), "behavior")

    def test_source_trace_must_bind_facts_and_execution(self):
        import source_execution
        import governance as gov
        fact = dict(kind="trace", file="handler", line=12, symbol="refund", sha256="b"*64)
        request = source_execution.request({"factChecks": {"sum": {"refund": fact}}}, self.spec, "nonce")
        trace = dict(request["sourceTrace"])
        trace.pop("facts")
        trace["hits"] = {"refund": dict(fact, count=1)}
        def collect(value):
            return source_execution.collect(self.root, request, dict(sourceTrace=self.store("trace", value)))
        self.assertEqual(["refund"], collect(trace))
        for forged in (dict(trace, side="target"), dict(trace, verificationId="old"),
                       dict(trace, caseId="other"), dict(trace, inputSha256=gov.digest([])),
                       dict(trace, hits={"refund": dict(fact, count=True)}),
                       dict(trace, hits={"refund": dict(fact, count=1, line=2)})):
            with self.assertRaisesRegex(ValueError, "source (hit|trace)"):
                collect(forged)

    def test_source_traces_share_action_state_run_and_build(self):
        import source_execution as sx
        import branch_witnesses as bw
        fact = dict(kind="trace", file="handler", line=2, symbol="pay", sha256="b"*64)
        project = dict(factChecks={"sum": {"pay": fact}}, riskScenarios=[
            dict(matchingCaseIds=["sum"], branches=bw.obligation("handler", "b"*64, 2, 0, True))])
        req = sx.request(project, dict(self.spec, actions=["pay"], stateId="paid"), "nonce")
        req["evidenceContext"] = dict(buildSha256="d"*64)
        for kind in ("sourceTrace", "branchTrace"):
            trace = dict(req[kind], runId="run", buildSha256="d"*64, hits={})
            def collect(row):
                item = self.store("trace", row) if kind == "sourceTrace" else row
                sx.collect(self.root, req, dict(runId="run", **{kind: item}), {})
            collect(trace)
            for key in ("runId", "buildSha256", "stateId", "actionsSha256"):
                with self.subTest(kind=kind, key=key), self.assertRaises(ValueError):
                    collect(dict(trace, **{key: "other"}))

    def test_unresolved_guard_requires_both_outcomes_and_actual_hits(self):
        import risk_scenarios as risk
        file = self.root / "logic.py"
        file.write_text("def pay(account, amount):\n    if account.get('vip'):\n        if amount == 60: return 1")
        base = dict(anchor=dict(file=file.name, symbol="pay"), channels=["logic"], actions=[])
        cases = [dict(base, id=str(i), input=dict(account=dict(vip=v), amount=n))
                 for i, (v, n) in enumerate([(True, 60), (True, 20), (False, 20)])]
        def plan(conditions):
            return risk.plan(cases, [], root=self.root, sources={file.name: sha(file)}, conditions=conditions)
        pending = [r for r in plan([]) if r["kind"] == "unresolved"]
        self.assertTrue(pending)
        self.assertTrue(all(not row["matchingCaseIds"] for row in pending))
        rules = [dict(caseId=c["id"], input=c["input"], file=file.name, sha256=sha(file),
                      line=line, column=col, outcome=outcome, evidence="已核对入口分支及实测条件")
                 for c in cases for line, col, outcome in [(2, 7, c["id"] != "2"), (3, 11, c["id"] == "0")]
                 if line == 2 or c["id"] != "2"]
        project = dict(riskScenarios=plan(rules))
        paths = [dict(id=c["id"], caseId=c["id"], status="PASS") for c in cases]
        rows = [r for r in risk.summary(project, paths, True) if r["kind"] == "unresolved"]
        self.assertTrue(all(r["matchingCaseIds"] and r["status"] == "UNVERIFIED" for r in rows))
        import branch_witnesses as bw
        hits = {c["id"]: dict(branches={k: v["outcome"] for k,v in bw.checks(project, c["id"]).items()})
                for c in cases}
        self.assertTrue(all(r["status"] == "VERIFIED" for r in risk.summary(project, paths, True, evidence=hits)
                            if r["kind"] == "unresolved"))

    def test_search_bound_is_diagnosed_without_executing_source(self):
        import branch_witnesses as bw
        keys = ["v" + str(i) for i in range(13)]
        raw = ("def check(" + ",".join(keys) + "): return 1 if " + " and ".join(keys) + " else 0").encode()
        guard, params = bw.guards("rules.py", raw)["check"][0]
        issues = []
        self.assertFalse(list(bw.samples(guard, params, dict.fromkeys(keys, True), issues=issues)))
        self.assertEqual(issues, ["search-limit"])

    def test_mutations_on_external_objects_and_aliases_exclude_local_collections(self):
        import source_flow
        raw = b"def save(account, ledger):\n    account['debit']=1\n    alias=ledger\n    alias.update({'credit':1})\n    tmp=[]\n    tmp.append(1)"
        self.assertEqual(set(source_flow.writes(source_flow.functions("rule.py", raw)["save"])),
                         {(2, "debit"), (4, "ledger")})

    def test_per_call_effects_keep_partial_progress_and_differences(self):
        import source_execution as sx
        import effect_checks
        calls = [dict(arguments=[], effects=dict(balance=0, posted=False)), dict(arguments=[], effects=dict(balance=2))]
        source = dict(counts=dict(save=2), callFields=dict(save=sx._call_fields(calls)))
        fields = sx._effect_status(source, "save", [dict(count=2, calls=calls)], ["balance", "posted"])
        project = dict(effectChecks=dict(order=[dict(key=k, factRef="save", kind="state", channel="fact:save")
                                                for k in fields]))
        rows = effect_checks.coverage(project, [dict(id="p", caseId="order", status="PASS")], [],
            [dict(pathId="p", factRef="save", status="MISSING")], True, {"p": {"save": fields}})
        self.assertEqual([r["status"] for r in rows], ["VERIFIED", "MISSING"])
        self.assertEqual(rows[1]["calls"], ["VERIFIED", "MISSING"])
        changed = deepcopy(calls)
        changed[0]["effects"]["balance"] = False
        sites = [dict(count=2, calls=c) for c in (calls, changed)]
        self.assertEqual(sx._effect_status(source, "save", sites, ["balance"])["balance"], ["DIFFERENCE", "VERIFIED"])

    def test_partial_progress_requires_fresh_proof_at_the_missing_index(self):
        import iteration
        row = dict(caseId="p", channel="fact:pay", key="posted", calls=["VERIFIED", "MISSING"])
        link = dict(pendingEffects=[row])
        def check(values):
            return iteration.effect_progress(link, dict(p=dict(pay=dict(posted=values))))
        self.assertFalse(check([]))
        self.assertFalse(check(["VERIFIED", "MISSING"]))
        self.assertFalse(check(["VERIFIED", "DIFFERENCE"]))
        self.assertTrue(check(["VERIFIED", "VERIFIED"]))

    def test_business_conditions_propose_both_typed_outcomes(self):
        import branch_witnesses as bw
        for expr, value, expected in [
                ("kind == 'vip'", "guest", "vip"), ("kind", False, True),
                ("not kind", True, False), ("kind is None", "guest", None),
                ("kind not in ('vip', 'member')", "guest", "member")]:
            raw = ("def pay(kind): return 0 if " + expr + " else 1").encode()
            guard, params = bw.guards("rule.py", raw)["pay"][0]
            rows = list(bw.samples(guard, params, dict(kind=value)))
            self.assertEqual({outcome for _, outcome in rows}, {True, False}, expr)
            self.assertIn(expected, [x["kind"] for x, _ in rows])

    def test_explicit_members_and_reviewed_classes_keep_distinct_inputs(self):
        import risk_scenarios as risk
        file = self.root / "rule.py"
        file.write_text("def pay(kind): return 1 if kind in ('vip','member') else 0")
        case = dict(id="pay", anchor=dict(file=file.name, symbol="pay"), channels=["logic"],
                    actions=[], input=dict(kind="guest"))
        rows = risk.plan([case], [], root=self.root, sources={file.name: sha(file)})
        self.assertEqual({r["input"]["kind"] for r in rows if r.get("branches")}, {"vip","member","guest"})
        domain = dict(caseId="pay", classes={"paid":[dict(kind="vip"), dict(kind="member")]},
                      evidence="核对源端付费会员范围")
        rows = risk.plan([case], [], domains=[domain])
        self.assertEqual([r["businessClasses"] for r in rows], [["paid"], ["paid"]])
        self.assertTrue(all(r["required"] and not r["matchingCaseIds"] for r in rows))
        domain["classes"]["paid"] *= 33
        with self.assertRaises(ValueError):
            risk.plan([case], [], domains=[domain])

    def test_short_circuit_cannot_cover_skipped_members(self):
        import branch_witnesses as bw
        for op, initial in (("and", False), ("or", True)):
            raw = f"def pay(on,x): return 1 if on {op} x in ('vip','member') else 0"
            guard, params = bw.guards("rule.py", raw.encode())["pay"][0]
            rows = bw.samples(guard, params, dict(on=initial, x="guest"))
            reached = {row["x"] for row, _ in rows if row["on"] != initial}
            self.assertTrue({"vip", "member"} <= reached)

    def test_loop_exit_preserves_only_reachable_aliases(self):
        import source_flow
        for jump in ("break", "continue"):
            raw = f"def f(a,b,c,items):\n x=a\n for i in items:\n  x=b\n  {jump}\n  x=c\n x.clear()"
            fn = source_flow.functions("rule.py", raw.encode())["f"]
            self.assertEqual(set(source_flow.writes(fn)), {(7, "a"), (7, "b")})

    def test_zero_and_nonzero_iterations_and_adapter_gaps(self):
        import risk_scenarios as risk
        import source_flow
        file = self.root / "rule.py"
        file.write_text("def pay(a,b,items):\n x=a\n for i in items:\n  x=b\n x.clear()")
        fn = source_flow.functions(file.name, file.read_bytes())["pay"]
        self.assertEqual(set(source_flow.writes(fn)), {(5, "a"), (5, "b")})
        case = dict(id="pay", anchor=dict(file=file.name, symbol="pay"), channels=["logic"],
                    actions=[], input=dict(items=[]))
        def plan(gaps):
            return risk.plan([case], [], root=self.root, sources={file.name:sha(file)}, gaps=gaps)
        pending = [r for r in plan([]) if r.get("reason") == "analysis-For"]
        self.assertEqual(len(pending), 2)
        self.assertTrue(all(not r["matchingCaseIds"] for r in pending))
        gap = dict(caseId="pay", file=file.name, sha256=sha(file), line=4, column=2,
                   evidence="工程分析器标注的条件路径")
        self.assertEqual(sum(r.get("reason") == "analysis-adapter" for r in plan([gap])), 2)
        with self.assertRaises(ValueError):
            plan([dict(gap, sha256="stale")])
        file.write_text("def pay(:")
        broken, = [r for r in plan([]) if r.get("reason") == "analysis-parse"]
        self.assertEqual(broken["matchingCaseIds"], [])

    def test_data_dependency_requires_source_proof_and_all_production_sites(self):
        import causal_order as order
        import iteration
        import source_execution
        project = dict(causalGroups=dict(pay=[["notify", "save"]]))
        rule = dict(producer=["save", 0, "result", "id"], consumer=["notify", 0, "arguments", 0])
        project["dataLinks"] = order.links(project, {"pay": [rule]})
        source = dict(save=dict(count=1, ordinals=[1], calls=[dict(arguments=[], result=dict(id=1))]),
                      notify=dict(count=1, ordinals=[2], calls=[dict(arguments=[1])]))
        semantic = {}
        order.capture_links([rule], source, semantic)
        self.assertTrue(semantic["links"])
        with self.assertRaises(ValueError):
            source_execution.retain(semantic, {}, "pay")
        with self.assertRaises(ValueError):
            iteration._retain_risks(project, dict(causalGroups=project["causalGroups"]))
        with self.assertRaises(ValueError):
            order.links(project, dict(pay=[dict(rule, consumer=["notify", True, "arguments"])]))
        target = {k:[deepcopy(v), deepcopy(v)] for k,v in source.items()}
        def check(frozen):
            verified, differences = dict.fromkeys(source), set()
            order.compare_links([rule], target, frozen, verified, differences)
            return set(verified), differences
        self.assertEqual(check({}), (set(),set()))
        self.assertEqual(check(semantic), (set(source),set()))
        target["notify"][1]["calls"][0]["arguments"] = [True]
        self.assertEqual(check(semantic), (set(),set(source)))
        target["notify"][1]["ordinals"] = [True]
        with self.assertRaises(ValueError):
            order.compare([list(source)], target, {}, {}, set())
        source["notify"]["ordinals"] = [0]
        self.assertFalse(order.relation(rule, source))

    def test_missing_and_contradictory_links_are_distinct(self):
        import causal_order as order
        import governance as gov
        import source_execution
        rule = dict(producer=["a", 0, "result"], consumer=["b", 0, "arguments", 0])
        def capture(left, right):
            semantic = {}
            hits = dict(a=dict(ordinals=[1], calls=[dict(result=left)]),
                        b=dict(ordinals=[2], calls=[dict(arguments=[right])]))
            order.capture_links([rule], hits, semantic)
            return semantic
        for value in (" ", "TODO", {}, None, {"executed": True}):
            self.assertEqual(capture(value, value), {})
        self.assertTrue(capture(0, 0)["links"][gov.digest(rule)])
        conflict = capture(0, False)
        self.assertFalse(conflict["links"][gov.digest(rule)])
        import assessment
        project = dict(dataLinks={"pay": [rule]})
        fact = dict(pathId="p", caseId="pay", factRef="a", basis="trace", status="VERIFIED")
        report = dict(evidenceStatus="CURRENT", scope=dict(factCoverage=[fact]),
                      paths=[dict(id="p", caseId="pay", status="PASS", targetFiles=["impl"])])
        for baseline, reason in (({}, "needsSource"), (conflict, "sourceLinkConflict")):
            assessment._behavior(report, project, [dict(id="p", channels=["fact:a"])], {"p": baseline})
            row, = report["scope"]["behaviorCoverage"]
            self.assertTrue(row[reason])
            self.assertEqual(row["status"], "MISSING")
        with self.assertRaises(ValueError):
            source_execution.retain(conflict, capture(0, 0), "pay")

    def test_partial_group_validates_each_position_and_keeps_independent_difference(self):
        import causal_order as order
        groups = [["a", "b"], ["c", "d"]]
        for bad in (True, 1.0, -1, "1"):
            with self.assertRaises(ValueError):
                order.sequence(groups[0], {"b": dict(count=1, ordinals=[bad])})
        hits = {fid:dict(count=1, ordinals=[i]) for i, fid in enumerate("abcd")}
        semantic = {}
        order.capture(groups, hits, semantic)
        target = {fid:[hit] for fid, hit in hits.items()}
        target["b"].append(dict(count=1, ordinals=[True]))
        target["c"] = [dict(count=1, ordinals=[4])]
        differences = set()
        with self.assertRaises(ValueError):
            order.compare(groups, target, semantic, {}, differences)
        self.assertEqual(differences, {"c","d"})

    def test_conflicting_alternatives_are_not_recaptured(self):
        import iteration
        row = dict(branches={"k": {}}, matchingCaseIds=["a"], conflictingCaseIds=["a", "b"],
                   correction=dict(replacementCaseId="b"))
        link = dict(pendingRisks=[row], pendingBehavior=[], pendingHits=[])
        paths = [dict(id=cid, plannedCaseId=cid) for cid in "abc"]
        self.assertEqual(iteration.source_refresh(link, paths), set())
        row.update(correctionHistory=[row["correction"]], correction=dict(replacementCaseId="c"))
        self.assertEqual(iteration.source_refresh(link, paths), {"c"})

    def test_nullable_literal_and_reversed_membership(self):
        import branch_witnesses as bw
        def samples(expr):
            raw = ("def check(x): return 1 if " + expr + " else 0").encode()
            guard, params = bw.guards("rules.py", raw)["check"][0]
            return list(bw.samples(guard, params, dict(x=None)))
        self.assertIn((dict(x="vip"), True), samples("x == 'vip'"))
        self.assertFalse(samples("('vip', 'guest') in x"))
        self.assertFalse(samples("x is not None and x < -5"))

    def test_aliases_merge_live_paths_and_exclude_terminated_arms(self):
        import source_flow
        def writes(body):
            fn = source_flow.functions("pay.py", ("def pay(a,b,flag):\n" + body).encode())["pay"]
            return {key for _, key in source_flow.writes(fn)}
        self.assertEqual(writes(" x=a\n if flag: x=b\n x.update({})"), {"a", "b"})
        self.assertEqual(writes(" x=a.wallet if flag else b['wallet']\n x.clear()"),
                         {"a.wallet", "b.wallet"})
        self.assertEqual(writes(" x=a if flag else b\n x.clear()"), {"a", "b"})
        self.assertEqual(writes(" x=a\n if flag:\n  x=b\n  return\n x.clear()"), {"a"})
        self.assertEqual(writes(" if flag: x=a\n else: x=b\n x.balance=0"), {"a.balance", "b.balance"})

    def test_causal_order_checks_interleaved_occurrences_without_global_serialization(self):
        import causal_order as order
        import source_execution
        import iteration
        group = ["notify", "save"]
        project = dict(factChecks=dict(pay={k:dict(kind="trace") for k in group}),
                       targetBindings={k:[dict(file="api", symbol=k)] for k in group})
        case = dict(id="pay", actions=[], input={}, channels=["fact:save", "fact:notify"])
        project["causalGroups"] = order.plan(project, [case], dict(pay=[group]))
        self.assertEqual(source_execution.request(project, case, "r")["causalGroups"], [group])
        self.assertEqual(source_execution.target_request(project, case, "r")["causalGroups"], [group])
        source = dict(save=dict(count=2, ordinals=[1, 8]), notify=dict(count=1, ordinals=[4]))
        semantic = {}
        order.capture([group], source, semantic)
        def compare(position):
            verified = dict(save=True, notify=True, independent=True)
            differences = set()
            hits = dict(save=[dict(count=2, ordinals=[3, 10])], notify=[dict(count=1, ordinals=position)])
            order.compare([group], hits, semantic, verified, differences)
            return set(verified), differences
        self.assertEqual(compare([6]), ({"independent", "save", "notify"}, set()))
        self.assertEqual(compare([2]), ({"independent"}, set(group)))
        self.assertEqual(compare(None), ({"independent"}, set()))
        for invalid in ([3], [True], [-1], [6, 7]):
            with self.assertRaises(ValueError):
                compare(invalid)
        with self.assertRaisesRegex(ValueError, "lost causal"):
            iteration._retain_risks(project, {})
        with self.assertRaisesRegex(ValueError, "source execution changed"):
            source_execution.retain(semantic, {}, "pay")
        for invalid in (["save", "save"], ["save", "unknown"]):
            with self.assertRaises(ValueError):
                order.plan(project, [case], dict(pay=[invalid]))

    def test_bound_production_hits_reject_reversed_order_with_equal_values(self):
        import causal_order
        import governance as gov
        import source_execution as sx
        file = self.root / "flow.txt"
        file.write_text("save\nnotify\n")
        group = ["save", "notify"]
        facts = {fid: dict(kind="trace", symbol=fid, file=file.name, line=i, sha256=sha(file))
                 for i, fid in enumerate(group, 1)}
        project = dict(factChecks=dict(pay=facts), causalGroups=dict(pay=[group]),
                       targetBindings={fid:[dict(file=file.name, symbol=fid)] for fid in group})
        spec = dict(id="pay", actions=[], input={}, channels=["fact:" + fid for fid in group])
        values = {key: 5 for key in spec["channels"]}
        req = sx.request(project, spec, "capture")
        hits = {fid:dict(fact, calls=[dict(arguments=[5])], count=1, ordinals=[fact["line"]],
                         observedSha256=gov.digest(5)) for fid, fact in facts.items()}
        trace = dict(req["sourceTrace"], hits=hits)
        semantic = {}
        sx.collect(self.root, req, dict(sourceTrace=self.store("receipt", trace), observations=values), semantic)
        request = sx.target_request(project, spec, "replay")
        target = dict(request["targetTrace"], hits={fid:[hit] for fid, hit in hits.items()})
        def verify():
            differences = set()
            matched = sx.target_hits(self.root, [file.name], request,
                dict(targetTrace=target, observations=values), semantic, differences)
            return set(matched), differences
        self.assertEqual(verify(), (set(group), set()))
        link = dict(producer=["save", 0, "result"], consumer=["notify", 0, "arguments", 0])
        project["dataLinks"] = {"pay": [link]}
        self.assertEqual(sx.request(project, spec, "again")["dataLinks"], [link])
        request.update(sx.target_request(project, spec, "replay"))
        self.assertEqual(verify(), (set(), set()))
        hits["save"]["calls"][0]["result"] = 5
        semantic.clear()
        sx.collect(self.root, sx.request(project, spec, "capture"),
                   dict(sourceTrace=self.store("linked", trace), observations=values), semantic)
        self.assertEqual(verify(), (set(group), set()))
        hits["notify"]["calls"][0]["arguments"] = [6]
        self.assertEqual(verify(), (set(), set(group)))
        hits["notify"]["calls"][0]["arguments"] = [5]
        hits["notify"]["ordinals"] = [0]
        self.assertEqual(verify(), (set(), set(group)))
        target["hits"]["unbound"] = []
        self.assertEqual(verify(), (set(), set(group)))
        hits["notify"]["sha256"] = "0" * 64
        self.assertEqual(verify(), (set(), set()))
        hits["notify"]["sha256"] = sha(file)
        del target["hits"]["unbound"]
        del hits["notify"]["ordinals"]
        self.assertEqual(verify(), (set(), set()))

    def test_risk_matches_preserve_business_requirements(self):
        import risk_scenarios as risk
        cases = [dict(id=cid, input=dict(x=i), anchor=dict(symbol="run"), actions=[], channels=["logic"])
                 for i, cid in enumerate(("old", "new"))]
        rules = [dict(caseId="old", input=dict(x=1), evidence="核对实际触发条件")]
        for key, checks in (("causalGroups", [["a", "b"]]), ("effectChecks", [dict(key="balance")])):
            project = {key: {"old": checks}}
            def matches():
                return risk.plan(cases, rules, project=project)[0]["matchingCaseIds"]
            self.assertEqual(matches(), [])
            project[key]["new"] = checks
            self.assertEqual(matches(), ["new"])

    def test_branch_correction_requires_new_input_and_original_proof(self):
        import risk_scenarios as risk
        base = dict(actions=[], anchor=dict(file="a.py", symbol="pay"), channels=["logic"])
        cases = [dict(base, id=k, input=dict(n=i)) for i,k in enumerate(["old", "new"])]
        row = dict(required=True, matchingCaseIds=["old"], caseId="old", sampleSha256="key",
                   branches=dict(site=dict(outcome=True)))
        rule = dict(caseId="old", replacementCaseId="new", sampleSha256="key", evidence="核对实际触发条件")
        with self.assertRaises(ValueError):
            risk.correct([row], cases, [dict(rule, replacementCaseId="old")])
        duplicate = dict(cases[1], id="copy")
        with self.assertRaisesRegex(ValueError, "repeated"):
            risk.correct([deepcopy(row)], cases + [duplicate], [rule, dict(rule, replacementCaseId="copy")])
        risk.correct([row], cases, [rule])
        paths = [dict(id=c["id"], caseId=c["id"], status="PASS") for c in cases]
        proof = dict(new=dict(branches=dict(site=True)))
        def check():
            return risk.summary(dict(riskScenarios=[row]), paths, True, evidence=proof)[0]
        self.assertEqual(check()["status"], "UNVERIFIED")
        proof["old"] = dict(branches=dict(site=False))
        self.assertEqual(check()["correctedBy"], "new")
        paths[0]["status"] = "FAIL"
        self.assertEqual(check()["status"], "UNVERIFIED")

    def test_outer_identity_must_be_valid_even_when_trace_agrees(self):
        import source_execution as sx
        for invalid in (dict(runId=" "), dict(runId=None), dict(buildSha256="bad"), dict(buildSha256=True)):
            with self.subTest(invalid=invalid), self.assertRaises(ValueError):
                sx._execution({}, invalid, invalid)

    def test_nested_trace_records_cannot_switch_execution(self):
        import source_execution as sx
        trace = dict(runId="run", verificationId="capture", stateId="paid")
        sx._bound_hit(trace, dict(runId="run", calls=[dict(arguments=[])]))
        for record in (dict(runId="other"), dict(stateId="pending"),
                       dict(calls=[dict(arguments=[], verificationId="stale")])):
            with self.assertRaises(ValueError):
                sx._bound_hit(trace, record)

    def test_identity_is_checked_separately_from_business_arguments(self):
        import source_execution as sx
        calls = [dict(arguments=dict(runId="order"), runId="one", side="source")]
        other = [dict(calls[0], runId="two", side="target")]
        for rows in (calls, other):
            sx._bound_hit(rows[0], dict(calls=rows))
        self.assertEqual(sx._calls(dict(count=1, calls=calls)), sx._calls(dict(count=1, calls=other)))
        self.assertEqual(sx._call_fields(calls), sx._call_fields(other))
        other[0]["arguments"] = dict(runId="changed")
        self.assertNotEqual(sx._call_fields(calls), sx._call_fields(other))

    def test_alias_chain_and_rebinding_respect_execution_order(self):
        import source_flow
        raw = b"def save(ledger):\n    a=ledger; a.update({})\n    b: list=a\n    b.clear()\n    ledger=[]\n    ledger.append(1)\n    b=[]\n    b.clear()"
        self.assertEqual(set(source_flow.writes(source_flow.functions("rule.py", raw)["save"])),
                         {(2, "ledger"), (4, "ledger")})

    def test_partial_branch_retains_missing_outcome_until_another_sample_hits_it(self):
        import risk_scenarios as risk
        import iteration
        file = self.root / "a.py"
        file.write_text("def pay(kind, active):\n    if active:\n        if kind == 'vip': return 1")
        def project(kinds):
            cases = [dict(id=k, input=dict(kind=k, active=True), actions=[], channels=["logic"],
                          anchor=dict(file=file.name, symbol="pay")) for k in kinds]
            return dict(riskScenarios=risk.plan(cases, [], root=self.root, sources={file.name:sha(file)}))
        before = project(["vip"])
        gap, = [r for r in before["riskScenarios"] if r["kind"] == "unresolved"]
        self.assertEqual((gap["reason"], gap["matchingCaseIds"]), ("missing-outcome", []))
        after = project(["vip", "guest"])
        iteration._retain_risks(before, after)
        row, = [r for r in after["riskScenarios"] if r["sampleSha256"] == gap["sampleSha256"]]
        self.assertEqual(row["matchingCaseIds"], ["guest"])
        status = next(r for r in risk.summary(after, [], True) if r["sampleSha256"] == gap["sampleSha256"])
        self.assertFalse(status["branchVerified"])

    def test_equal_effect_from_wrong_argument_is_not_verified(self):
        import source_execution as sx
        calls = [dict(arguments=[1], effects=dict(balance=5))]
        source = dict(counts=dict(save=1), callFields=dict(save=sx._call_fields(calls)))
        calls[0]["arguments"] = [2]
        self.assertEqual(sx._effect_status(source, "save", [dict(count=1, calls=calls)], ["balance"]),
                         {"balance": ["DIFFERENCE"]})

    def test_rotating_missing_indices_cannot_restart_a_stalled_iteration(self):
        import iteration
        row = dict(pathId="p", caseId="p", channel="fact:pay", key="posted", calls=["VERIFIED", "MISSING"])
        link = dict(pendingEffects=[row], verifiedEffects=list(iteration._effect_indices([row])), outstanding=["prior"])
        flipped = ["MISSING", "VERIFIED"]
        self.assertFalse(iteration.effect_progress(link, dict(p=dict(pay=dict(posted=flipped)))))
        report = dict(previousIteration=link, evidenceStatus="CURRENT", paths=[], engineering={},
                      projectDelivery=dict(reasons=[]), scope=dict(reviewCandidates=[],
                      effectCoverage=[dict(row, status="MISSING", calls=flipped)]))
        iteration.progress(report)
        self.assertFalse(report["iterationProgress"]["resolved"])

    def test_skipped_source_trace_or_hit_cannot_certify_a_call(self):
        import source_execution
        fact = dict(kind="trace", file="handler", line=12, symbol="refund", sha256="b"*64)
        request = source_execution.request({"factChecks": {"sum": {"refund": fact}}}, self.spec, "v")
        hit = dict(fact, count=1)
        trace = dict(request["sourceTrace"], hits={"refund": hit})
        for row in (dict(trace, executed=False), dict(trace, status="skipped"),
                    dict(trace, hits={"refund": dict(hit, blocked=True)}),
                    dict(trace, hits={"refund": dict(hit, skipped=True)})):
            with self.assertRaises(ValueError):
                source_execution.collect(self.root, request, {"sourceTrace": self.store("trace", row)})

    def test_slice_source_reference_retains_frozen_media_across_runs(self):
        import source_reference
        self.captures("screenshot", "after")
        baseline = evidence.source_baseline(self.root, self.spec, self.pair["source"], "v", set())
        current = self.route(None)["results"]["sourceChannels"]
        self.assertEqual(baseline["reference"], current["reference"])
        self.assertEqual(source_reference.differences(baseline["reference"], current["reference"],
                                                      self.root, self.root), [])

    def test_source_steps_ignore_recording_clocks_but_not_transient_state(self):
        import source_reference
        def trace(at, enabled):
            frames = [dict(at=at+i, tree=dict(enabled=state)) for i, state in enumerate([True, enabled, True])]
            return source_reference.snapshot({"actionChecks": [{}, {}]}, {"actionEvidence": {"frames": frames}},
                                             {}, {})
        first = trace(0, False)
        self.assertEqual(source_reference.differences(first, trace(5, False), None, None), [])
        self.assertEqual(source_reference.differences(first, trace(5, True), None, None), ["steps"])

    def test_changed_recording_requires_samples_and_does_not_become_a_visual_failure(self):
        import source_reference
        left = source_reference.snapshot({}, {}, {"video": "before"}, {})
        right = source_reference.snapshot({}, {}, {"video": "after"}, {})
        self.assertEqual(source_reference.differences(left, right, None, None), ["needs-video-samples"])

    def test_tolerance_cannot_accumulate_when_the_source_is_remeasured(self):
        import source_reference
        from test_fidelity_checks import Image
        if Image is None:
            self.skipTest("optional Pillow decoder")
        def reference(name, value):
            folder = self.root / name
            folder.mkdir()
            file = folder / "current.png"
            file.write_bytes(pixel(value))
            image = dict(path=file.name, sha256=sha(file))
            return dict(images=dict(screenshot=image), visualChecks=dict(deltaThreshold=3))
        first, second, third = [reference(str(n), n) for n in (1, 3, 5)]
        self.assertFalse(source_reference.inherit(first, second, self.root / "1", self.root / "3"))
        self.assertEqual((self.root / "3/current.png").read_bytes(), pixel(3))
        (self.root / "1/current.png").unlink()
        self.assertEqual(source_reference.inherit(second, third, self.root / "3", self.root / "5"), ["visual"])

    def test_source_frames_obey_frozen_visual_tolerance(self):
        import source_reference
        from test_fidelity_checks import Image
        if Image is None:
            self.skipTest("optional Pillow decoder")
        def reference(value):
            file = self.root / str(value)
            file.write_bytes(pixel(value))
            image = dict(path=file.name, sha256=sha(file))
            return dict(images=dict(screenshot=image, middle=image),
                        visualChecks=dict(deltaThreshold=3, frames=[dict(id="middle", step="open", offsetMs=1)]))
        original = reference(1)
        self.assertEqual(source_reference.differences(original, reference(3), self.root, self.root), [])
        changed = reference(7)
        changed["images"]["screenshot"] = original["images"]["screenshot"]
        self.assertEqual(source_reference.differences(original, changed, self.root, self.root), ["visual"])

    def test_planned_screens_are_required_once_and_compared(self):
        self.captures("screenshot", "after")
        self.route(None)
        target = self.pair["target"]
        original = target.pop("after")
        self.route("TEST")
        target["after"] = target["screenshot"]
        self.route("TEST")
        target["after"] = original
        file = self.root / original["path"]
        file.write_bytes(pixel(255))
        self.route("TEST")
        original["sha256"] = sha(file)
        result = self.route("IMPLEMENTATION")
        self.assertEqual(result["results"]["targetMedia"]["issues"][0]["channel"], "after")

    def test_planned_capture_must_have_stable_matching_viewport_and_valid_image(self):
        self.captures("screenshot")
        target = self.pair["target"]
        for key, change in (("stable", False), ("viewport", dict(width=2, height=1))):
            original = target[key]
            target[key] = change
            self.route("TEST")
            target[key] = original
        target["screenshot"] = self.store("bad", {"text": "invalid"})
        self.route("TEST")

    def test_both_ends_must_match_the_frozen_capture_and_interaction_viewports(self):
        self.captures("screenshot")
        self.spec["viewport"] = dict(width=2, height=1)
        self.route("TEST")
        self.assertEqual(evidence.request(self.spec)["viewport"], self.spec["viewport"])
        self.spec["viewport"] = dict(width=True, height=1)
        with self.assertRaisesRegex(ValueError, "viewport"):
            evidence.require_ready([self.spec])
        self.spec["viewport"] = dict(width=1, height=1)
        self.spec["channels"].append("tree")
        self.spec["interactionCoverage"] = dict(viewport=dict(width=2, height=1))
        with self.assertRaisesRegex(ValueError, "viewport"):
            evidence.require_ready([self.spec])
        del self.spec["viewport"]
        for side, row in self.pair.items():
            row["tree"] = self.store(side, {"id": "button", "clickable": True})
        self.route("TEST")
        self.spec["interactionCoverage"]["viewport"]["width"] = 1
        self.route(None)

    def test_invalid_comparison_cannot_be_ignored_or_enter_delivery_review(self):
        self.pair["target"]["mediaComparison"] = {}
        self.route("TEST")
        self.captures("screenshot")
        self.pair["source"]["mediaComparison"] = self.pair["target"].pop("mediaComparison")
        self.route("TEST")
        del self.pair["source"]["mediaComparison"]
        self.pair["target"]["observations"]["screenshot"] = "conflicting-inline-digest"
        self.route("TEST")

    def test_capture_and_business_trigger_must_bind_to_the_actual_tree_and_screen(self):
        self.captures("screenshot", "after")
        self.spec["channels"].append("tree")
        self.spec["behaviorEvidence"] = dict(channels=dict(log=0), effects=[], capture=True)
        evidence.require_ready([self.spec])
        for side, row in self.pair.items():
            row["tree"] = self.store(side, {"id": "complete"})
            row["build"] = self.store(side + "-build", {"app": side})
            ctx = evidence.context(self.spec, side, "v", row["build"]["sha256"])
            events = [dict(verificationId="v", runId=side, captureId="capture-" + side,
                           inputSha256=ctx["inputSha256"], buildSha256=ctx["buildSha256"], event=stage)
                      for stage in ("loaded", "consumed", "ready", "snapshot")]
            media = {key: row[key]["sha256"] for key in ("tree", "screenshot")}
            row["behaviorEvidence"] = dict(ctx, runId=side, triggerId="submit", triggerAt=1, events=[],
                                          channels=dict(log=dict(enabled=True, source="probe", start=0, end=2)),
                                          capture=dict(captureId="capture-" + side, media=media, events=events))
        self.route(None)
        self.pair["source"]["behaviorEvidence"]["capture"]["media"]["tree"] = "f" * 64
        self.route("TEST")

    def test_comparator_failure_with_evidence_requests_repair_and_retains_all_raw_files(self):
        captures = self.captures("screenshot", "after")
        decisions = [dict(id="path", channel=key, status=status, evidence="comparison")
                     for key, status in (("screenshot", "PASS"), ("after", "FAIL"))]
        report = dict(status="FAIL", verificationId="v", captures=captures, evidence="review",
                      comparable=True, decisions=decisions)
        target = self.pair["target"]
        target["mediaComparison"] = self.store("comparison", report)
        self.route("IMPLEMENTATION")
        decisions[-1]["status"] = "PASS"
        target["mediaComparison"] = self.store("comparison", report)
        self.route("TEST")
        target["mediaComparison"] = self.store("comparison", dict(report, status="PASS"))
        self.route(None)
        log = self.store("check", {"checked": True})
        raw = self.store("observations", {"path": self.pair})
        self.store("check.receipt.json", dict(observations=raw))
        check = dict(logPath=log["path"], logSha256=log["sha256"])
        refs, _, _ = scenario_retrospect._measure(self.root, check, self.spec, {})
        self.assertEqual(set(refs), {p.name for p in self.root.iterdir()})
        (self.root / "target-after").write_bytes(pixel(255))
        self.assertEqual([key for key, digest in refs.items() if digest != sha(self.root / key)], ["target-after"])

    def test_screenshot_integrity_even_without_pixel_comparison(self):
        valid = pixel(19)
        bad_crc = bytearray(valid)
        bad_crc[-13] ^= 1
        bad_stream = bytearray(valid)
        start = valid.index(b"IDAT")
        end = start + 4 + int.from_bytes(valid[start-4:start], "big")
        bad_stream[start + 4] = 0
        bad_stream[end:end + 4] = zlib.crc32(bad_stream[start:end]).to_bytes(4, "big")
        for modules in ({}, {"PIL": None}):
            with self.subTest(modules=modules), patch.dict(sys.modules, modules):
                self.assertEqual(image_evidence.image_format(valid), "png")
                for image in (valid[:8], valid[:-1], bytes(bad_crc), bytes(bad_stream)):
                    with self.assertRaises(ValueError):
                        image_evidence.image_format(image)
                with self.assertRaisesRegex(ValueError, "dimensions"):
                    image_evidence.image_format(valid, {"width": 2, "height": 1})
        self.captures("screenshot")
        ref = self.pair["target"]["screenshot"]
        (self.root / ref["path"]).write_bytes(bad_stream)
        ref["sha256"] = sha(self.root / ref["path"])
        self.assertEqual(self.route("TEST")["side"], "target")

    def test_png_stream_must_end_exactly_at_the_last_scanline_with_or_without_pillow(self):
        valid = zlib.compress(bytes([0, 19]))
        for modules in ({}, {"PIL": None}):
            with self.subTest(modules=modules), patch.dict(sys.modules, modules):
                split = grayscale(1, 1, valid[:3], valid[3:])
                self.assertEqual(image_evidence.image_format(split), "png")
                for stream in (valid[:-2], valid + valid, zlib.compress(bytes([0, 19, 20]))):
                    with self.assertRaises(ValueError):
                        image_evidence.image_format(grayscale(1, 1, stream))
                rows = bytearray(3 * (32769 + 1))
                self.assertEqual(image_evidence.image_format(grayscale(32769, 3, zlib.compress(rows))), "png")
                rows[2 * 32770] = 5
                with self.assertRaises(ValueError):
                    image_evidence.image_format(grayscale(32769, 3, zlib.compress(rows)))

    def test_empty_recording_is_not_evidence_even_with_a_fresh_digest(self):
        self.captures("video", "screenshot")
        ref = self.pair["source"]["video"]
        (self.root / ref["path"]).write_bytes(b"")
        ref["sha256"] = sha(self.root / ref["path"])
        self.assertEqual(self.route("TEST")["side"], "source")

    def test_media_and_each_decision_need_substantive_evidence(self):
        captures = self.captures("video")
        verdict = dict(id="path", channel="video", status="PASS", evidence={"differentFrames": 0},
                       videoProbes=video_probes(captures))
        report = dict(verificationId="v", comparable=True, captures=captures, decisions=[verdict],
                      evidence=[{"reviewedFrames": 12}])
        target = self.pair["target"]
        target["mediaComparison"] = self.store("comparison", report)
        self.route(None)
        for status in ("NOT_RUN", "not-run", "not executed", "INCOMPLETE", "NOT_EXECUTED"):
            for changed in (dict(report, status=status), dict(report, decisions=[dict(verdict, status=status)])):
                target["mediaComparison"] = self.store("comparison", changed)
                self.route("TEST")
        for invalid in (True, " ", "  TODO attach", "{{result}}", {"ok": True}, [" "], {"status": "PASS"}):
            for changed in (dict(report, evidence=invalid), dict(report, decisions=[dict(verdict, evidence=invalid)])):
                with self.subTest(report=changed):
                    target["mediaComparison"] = self.store("comparison", changed)
                    result = self.route("TEST")
                    self.assertEqual(result["side"], "target")
                    self.assertEqual(result["missingChannels"], ["targetMedia"])

    def test_comparison_cannot_relabel_a_prior_or_cross_sample_decision(self):
        pair = {s: {"after": evidence.gov.digest(s)} for s in ("source", "target")}
        captures = {"a": pair, "b": pair}
        rows = [dict(id=k, status="PASS", channel="after", evidence={"pixels": 10}) for k in captures]
        report = dict(verificationId="now", captures=captures, comparable=True, evidence="compared", decisions=rows)
        evidence.media_decisions(report, "now", captures)
        for conflict in (dict(verificationId="old"), dict(caseId="b"), dict(targetSha256="0"*64),
                         dict(evidence={"channel": "before", "pixels": 10})):
            with self.subTest(conflict=conflict), self.assertRaises(ValueError):
                evidence.media_decisions(dict(report, decisions=[dict(rows[0], **conflict), rows[1]]),
                                         "now", captures)

    def test_still_frame_cannot_substitute_for_recording(self):
        recording = self.root / "recording"
        recording.write_bytes(pixel(0))
        with self.assertRaisesRegex(ValueError, "still image"):
            evidence.validate_video(recording)
        recording.write_text("纯文本" * 50000, encoding="utf-8-sig")
        with self.assertRaisesRegex(ValueError, "text"):
            evidence.validate_video(recording)
        recording.write_bytes(b"\x00\x01video")
        with patch.object(Path, "read_bytes", side_effect=AssertionError("unbounded read")):
            evidence.validate_video(recording)

    def test_recording_and_decoding_proof_must_match(self):
        captures = self.captures("video")
        probes = video_probes(captures)
        for change in (dict(decoded=False), dict(executed=False), dict(durationMs=0), dict(sha256="wrong"),
                       dict(frames=[]), dict(frames=[dict(atMs=110, sha256="a"*64)])):
            decision = dict(id="path", channel="video", status="PASS", evidence="reviewed recording",
                            videoProbes=dict(probes, target=dict(probes["target"], **change)))
            self.pair["target"]["mediaComparison"] = self.store("comparison", dict(
                verificationId="v", captures=captures, comparable=True, evidence="review", decisions=[decision]))
            self.assertEqual(self.route("TEST")["missingChannels"], ["targetMedia"])
        ref = self.pair["source"]["video"]
        (self.root / ref["path"]).write_text("this is not a movie")
        ref["sha256"] = sha(self.root / ref["path"])
        self.assertEqual(self.route("TEST")["side"], "source")

    def test_video_needs_comparison_bound_to_current_files_and_path(self):
        captures = self.captures("video", "screenshot")
        self.route("TEST")
        decisions = [dict(id="path", channel=k, status="PASS", evidence="review")
                     for k in ("screenshot", "video")]
        comparison = dict(verificationId="v", comparable=True, evidence="comparison",
                          captures=captures, decisions=decisions)
        def check(report, route):
            self.pair["target"]["mediaComparison"] = self.store("comparison", report)
            self.route(route)
        check(comparison, "TEST")
        decisions[1]["videoProbes"] = video_probes(captures)
        check(comparison, None)
        check(dict(comparison, verificationId="old"), "TEST")
        check(dict(comparison, captures={}), "TEST")
        check(dict(comparison, decisions=decisions[:1]), "TEST")
        check(dict(comparison, skipped=True), "TEST")
        decisions[0]["status"] = "FAIL"
        check(comparison, "IMPLEMENTATION")

    def test_unplanned_slice_keeps_original_transport(self):
        self.spec.pop("plannedCaseId")
        request = evidence.request(self.spec)
        self.assertNotIn("observationChannels", request)
        self.assertNotIn("actions", request)
        self.assertFalse(case_quality.output_refs(self.spec, False))
        for row in self.pair.values():
            del row["observations"], row["actions"]
        self.route(None)
        self.spec["observationSources"] = {"target": {"service": ["channel:logic"]}}
        with self.assertRaisesRegex(ValueError, "undeclared observation slot"):
            evidence.require_ready([self.spec])

    def test_branch_receipt_cannot_copy_expected_outcome_or_another_execution(self):
        import source_execution
        import branch_witnesses
        sites = branch_witnesses.obligation("handler", "c"*64, 3, 4, False)
        project = dict(riskScenarios=[dict(matchingCaseIds=["sum"], branches=sites)])
        request = source_execution.request(project, dict(self.spec, actions=[]), "capture")
        binding = request["branchTrace"]
        key, = sites
        self.assertNotIn("outcome", binding["sites"][key])
        hit = dict(sites[key], count=1)
        trace = dict(binding, hits={key: hit})
        self.assertEqual(branch_witnesses.collect(request, dict(branchTrace=trace)), {key: False})
        for changed in (dict(trace, side="target"), dict(trace, verificationId="previous"),
                        dict(trace, actionsSha256="b"*64), dict(trace, stateId="alt"),
                        *(dict(trace, hits={key: dict(hit, **diff)}) for diff in (
                            dict(line=1), dict(column=0), dict(sha256="f"*64), dict(count=0),
                            dict(skipped=True), dict(outcome=0)))):
            with self.assertRaises(ValueError):
                source_execution.collect(self.root, request, dict(branchTrace=changed), {})

    def test_compound_boolean_witnesses_are_typed_and_never_execute_project_code(self):
        import branch_witnesses
        def samples(expr):
            source = ("def rule(a, b, c):\n    if " + expr + ": return 1").encode()
            node, params = branch_witnesses.guards("rule.py", source)["rule"][0]
            return list(branch_witnesses.samples(node, params, dict(a=0, b=False, c="x")))
        rows = samples("not (a < -1 or not b) and c == 'y'")
        self.assertEqual({outcome for _, outcome in rows}, {True, False})
        for case, outcome in rows:
            self.assertIs(case["a"] >= -1 and case["b"] and case["c"] == "y", outcome)
        self.assertFalse(samples("a > 2 and unknown(b)"))
        self.assertFalse(samples("a == True and b"))

    def test_ordered_call_digest_preserves_types_effects_and_multiplicity(self):
        import source_execution
        calls = [dict(arguments={"amount": 1}, effects={"saved": True}), dict(arguments=[2])]
        stamp = source_execution._calls(dict(count=2, calls=calls))
        for other in (calls[::-1], [dict(arguments={"amount": True}), calls[1]],
                      [dict(calls[0], effects={"saved": False}), calls[1]]):
            self.assertNotEqual(stamp, source_execution._calls(dict(count=2, calls=other)))
        for other in (calls[:1], [{}, {}], [dict(arguments=1), calls[1]]):
            with self.assertRaises(ValueError):
                source_execution._calls(dict(count=2, calls=other))

    def test_nested_guard_exercises_each_independent_input_despite_short_circuit(self):
        import branch_witnesses
        source = b"def rule(x, y, vip):\n    if (x > 0 and y > 0) or vip: return 1"
        node, params = branch_witnesses.guards("rule.py", source)["rule"][0]
        cases = list(branch_witnesses.samples(node, params, dict(x=0, y=0, vip=False)))
        self.assertTrue(any(row["x"] > 0 and row["y"] > 0 and not row["vip"] for row, _ in cases))
        for field in params:
            self.assertTrue(any(a != b and all(left[k] == right[k] for k in params - {field})
                                for left, a in cases for right, b in cases))

    def test_repeated_helper_calls_keep_opposite_decisions_at_distinct_call_sites(self):
        import branch_witnesses
        import risk_scenarios
        import source_execution
        file = self.root / "rule.py"
        file.write_text("def adjust(n): return 5 if n == 60 else 0\ndef rule(x,y): return adjust(x) + adjust(y)")
        case = dict(id="sum", input=dict(x=60, y=0), anchor=dict(file=file.name, symbol="rule"),
                    channels=["logic"], actions=[])
        risks = risk_scenarios.plan([case], [], root=self.root, sources={file.name: sha(file)})
        request = source_execution.request(dict(riskScenarios=risks), case, "run")
        binding = request["branchTrace"]
        sites = binding["sites"]
        self.assertEqual(len(sites), 2)
        self.assertEqual(len({site["caller"]["column"] for site in sites.values()}), 2)
        first, second = sites
        hits = {first: dict(sites[first], count=1, outcome=True), second: dict(sites[second], count=1, outcome=False)}
        trace = dict(branchTrace=dict(binding, hits=hits))
        self.assertEqual(branch_witnesses.collect(request, trace), {first: True, second: False})
        hits[second]["caller"] = hits[first]["caller"]
        with self.assertRaisesRegex(ValueError, "unbound branch"):
            branch_witnesses.collect(request, trace)

    def test_shadowed_function_name_is_not_a_direct_helper_call(self):
        import branch_witnesses
        source = b"def adjust(n): return 1 if n == 60 else 0\ndef rule(y):\n    adjust = int\n    return adjust(y)"
        self.assertEqual(branch_witnesses.guards("rule.py", source)["rule"], [])

    def test_guarded_helper_is_reached_through_condition_and_short_circuit(self):
        import branch_witnesses
        for expr in ("if helper(y): return 1", "return x > 0 and helper(y)", "return x <= 0 or helper(y)"):
            source = ("def helper(n): return 1 if n == 60 else 0\ndef rule(x, y):\n    " + expr).encode()
            guards = branch_witnesses.guards("rule.py", source)["rule"]
            guard, params = next(row for row in guards if row[0].test.lineno == 1)
            cases = list(branch_witnesses.samples(guard, params, dict(x=0, y=0)))
            self.assertEqual({outcome for _, outcome in cases}, {True, False})
            if not expr.startswith("if"):
                self.assertTrue(all(row["x"] > 0 for row, _ in cases))

    def test_early_exit_and_helper_preserve_conditions_at_original_sites(self):
        import branch_witnesses
        source = b"def adjust(n):\n    return 5 if n == 60 else 0\ndef rule(x, y):\n    if x <= 2000: return 0\n    return adjust(y)"
        guards = branch_witnesses.guards("rule.py", source)["rule"]
        guard, params = next(row for row in guards if row[0].parents)
        self.assertEqual([(node.lineno, outcome) for node, outcome in guard.sites(True)], [(4, False), (2, True)])
        cases = list(branch_witnesses.samples(guard, params, dict(x=0, y=0)))
        self.assertEqual({outcome for _, outcome in cases}, {True, False})
        for row, outcome in cases:
            self.assertGreater(row["x"], 2000)
            self.assertIs(row["y"] == 60, outcome)

    def test_adapter_caller_is_pinned_and_cannot_be_outside_source_file(self):
        import risk_scenarios
        file = self.root / "logic.txt"
        file.write_text("condition\ncaller")
        case = dict(id="order", input={}, anchor=dict(file=file.name, symbol="order"), actions=[], channels=[])
        rule = dict(caseId="order", file=file.name, sha256=sha(file), line=1, input={},
                    outcome=True, evidence="复核业务入口的调用位置", caller=dict(line=2, column=1))
        def plan(condition):
            return risk_scenarios.plan([case], [], root=self.root, sources={file.name: sha(file)}, conditions=[condition])
        row, = plan(rule)
        site, = row["branches"].values()
        self.assertEqual(site["caller"], rule["caller"])
        for bad in [None, dict(line=3, column=0), dict(line=True, column=0), dict(line=2, column=99)]:
            with self.assertRaisesRegex(ValueError, "branch caller"):
                plan(dict(rule, caller=bad))

    def test_effect_measurements_reject_placeholders_and_retain_false_and_zero(self):
        values = {"effect:checked": False, "effect:remaining": 0, "effect:written": {"ok": True}}
        measured, missing = evidence.collect_channels(values, list(values))
        self.assertEqual(measured, {"effect:checked": False, "effect:remaining": 0})
        self.assertEqual(missing, ["effect:written"])

    def test_only_visible_stores_are_proposed_as_state_changes(self):
        import source_flow
        source = b"def save(record):\n    tmp = {}\n    tmp['hidden'] = 1\n    record['balance'] = 2\n    del record.pending"
        self.assertEqual(set(source_flow.writes(source_flow.functions("save.py", source)["save"])),
                         {(4, "balance"), (5, "pending")})

    def test_same_named_writes_on_different_objects_need_distinct_measurements(self):
        import source_flow
        source = b"def transfer(a, b):\n    a.balance -= 1\n    b.balance += 1"
        self.assertEqual(set(source_flow.writes(source_flow.functions("transfer.py", source)["transfer"])),
                         {(2, "a.balance"), (3, "b.balance")})

    def test_partial_effects_do_not_mask_observed_call_differences(self):
        import source_execution as execution
        calls = [dict(arguments=[1], effects=dict(balance=0)), dict(arguments=[2], effects=dict(balance=None))]
        source = dict(counts=dict(save=2), calls=dict(save=execution._calls(dict(count=2, calls=calls))),
                      missingEffects=dict(save=["balance"]),
                      callFields=dict(save=execution._call_fields(calls, ["balance"])))
        target = deepcopy(calls)
        target[1]["effects"]["balance"] = 15
        changes = set()
        self.assertFalse(execution._matching_calls("save", source, [dict(count=2, calls=target)], changes))
        self.assertFalse(changes)
        for change in (dict(arguments=[3]), dict(effects=dict(balance=False)), dict(result=5)):
            different = [dict(target[0], **change), target[1]]
            changes = set()
            self.assertFalse(execution._matching_calls("save", source, [dict(count=2, calls=different)], changes))
            self.assertEqual(changes, {"save"})

    def test_only_pending_source_paths_are_remeasured(self):
        import iteration
        link = dict(pendingHits=[dict(pathId="fact")], pendingBehavior=[
            dict(pathId="effect", needsSource=True), dict(pathId="target")],
            pendingRisks=[dict(branches={"decision": {}}, matchingCaseIds=["a"], branchVerified=False),
                          dict(branches={"other": {}}, matchingCaseIds=["b"], branchVerified=True)])
        paths = [dict(id="p", plannedCaseId="a"), dict(id="q", plannedCaseId="b")]
        self.assertEqual(iteration.source_refresh(link, paths), {"p", "effect", "fact"})

    def test_iteration_cannot_downgrade_a_traced_obligation_to_a_static_anchor(self):
        import iteration
        def plan(kind):
            return dict(factChecks=dict(case=dict(debit=dict(kind=kind, sha256="a"*64))))
        with self.assertRaisesRegex(ValueError, "lost fact check"):
            iteration._retain_risks(plan("trace"), plan("anchor"))

    def test_additive_effect_measurement_preserves_other_source_fields(self):
        import source_execution as execution
        def semantic(amount, **effects):
            calls = [dict(arguments=[amount], effects=effects)]
            return dict(calls=dict(save=execution._calls(dict(count=1, calls=calls))),
                        callFields=dict(save=execution._call_fields(calls)))
        complete = semantic(3, balance=5)
        partial = dict(semantic(3), counts=dict(save=1), missingEffects=dict(save=["balance"]))
        complete["counts"] = dict(save=1)
        execution.retain(partial, complete, "path")
        with self.assertRaisesRegex(ValueError, "source execution changed"):
            execution.retain(partial, dict(semantic(3, unrelated=1), counts=dict(save=1)), "path")
        for changed in (semantic(4, balance=5), semantic(3, balance=6), semantic(3)):
            changed["counts"] = dict(save=1)
            with self.assertRaisesRegex(ValueError, "source execution changed"):
                execution.retain(complete, changed, "path")

    def test_non_sampled_path_does_not_require_business_trace_inputs(self):
        import source_execution
        project = dict(targetBindings={"other": []})
        spec = dict(id="compile")
        self.assertEqual(source_execution.target_request(project, spec, "capture"), {})
        self.assertEqual(source_execution.request(project, spec, "capture"), {})
