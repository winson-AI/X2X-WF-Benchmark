"""用双端金额计算工程验证规划、冻结、修复和交付之间的衔接。"""
import json
import subprocess
import sys
import unittest
from unittest.mock import patch

import test_x2x
from test_detached import get, put, sha
from test_x2x import x2x

import delivery_review


class PlanningRun(unittest.TestCase):
    def setUp(self):
        fixture = test_x2x.Workflow()
        self.addCleanup(fixture.doCleanups)
        fixture.setUp()
        self.cfg, self.base, self.out = fixture.cfg, fixture.example, fixture.out
        self.execute = fixture.execute
        self.config = fixture.config
        self.cases = get(self.base / "docs/cases.json")
        self.ids = [c["id"] for c in self.cases]
        self.requirement = dict(id="r1", text=self.cases[0]["requirement"], cases=self.ids,
                                knowledgeRefs=["docs/rules.json"], documentRefs=["docs/prd.md"])
        decisions = {cid: dict(strategy="ADAPT", file="price.js", symbol="payable",
                               reason="沿用现有入口并核对运费处理") for cid in self.ids}
        self.plan = self.cfg["planning"] = dict(target=dict(decisions=decisions),
                                                requirements=[self.requirement])
        self.original = self.base / "target/price.js"

    def account_for_source(self):
        inventory = self.base / "source-facts.json"
        fact = dict(id="rule", kind="logic", file="price.py", line=2, symbol="max", required=True,
                    sha256=sha(self.base / "source/price.py"))
        put(inventory, dict(facts=[fact]))
        self.cfg["sourceCoverage"] = dict(files=["price.py"], inventories=[
            dict(path=inventory.name, sha256=sha(inventory))])
        self.cases[0]["factRefs"] = ["rule"]
        put(self.base / "docs/cases.json", self.cases)

    def regression(self):
        probe = self.base / "consumer.cjs"
        probe.write_text("""
const mod = require(process.cwd() + '/price.js');
const input = JSON.parse(require("fs").readFileSync(0, 'utf8')).input;
console.log(JSON.stringify({ok:true,observed:mod.calculateTax(input)}));
""")
        self.original.write_text(self.original.read_text() + "\nexports.calculateTax = x => x / 10;")
        self.plan["target"]["regressions"] = [
            dict(id="tax", files=["price.js"], command=["node", "{base}/consumer.cjs"], input=100)]
        return probe

    def test_cited_optional_snapshot_must_materialize_before_generation(self):
        import hashlib
        self.requirement["knowledgeRefs"].append("source:events")
        self.cfg.setdefault("routing", {}).update(allowNetwork=True, providers=[
            dict(id="events", side="source", kind="mcp", scope=dict(caseIds=self.ids),
                 command=["{python}", "-c", "print('{}')"], sha256=hashlib.sha256(b"rules").hexdigest())])
        put(self.config, self.cfg)
        result = x2x.execute(self.config, self.out)
        self.assertEqual(result["status"], "BLOCKED", result)
        self.assertIn("failed provider: events", result["reason"])
        self.assertFalse((self.out / "baseline").exists())

    def test_source_exploration_keeps_bootstrap_review_without_needing_target_runtime(self):
        self.cases[0].pop("expected")
        self.original.unlink()
        self.cfg["target"].pop("platform")
        self.cfg["target"]["files"] = []
        self.plan["target"] = {}
        put(self.base / "docs/cases.json", self.cases)
        put(self.config, self.cfg)
        draft = x2x.explore(self.config, self.out)
        self.assertEqual(draft["status"], "DRAFT")
        self.assertFalse((self.out / "target").exists())
        self.assertIn("missing-bootstrap", {i["reason"] for i in get(self.out / "planning.json")["issues"]})
        self.assertEqual(x2x.execute(self.config, self.out.parent / "real")["status"], "BLOCKED")

    def test_source_exploration_does_not_require_target_readiness_probe(self):
        self.cfg.setdefault("routing", {})["executionChecks"] = [
            dict(id="device", side="target", required=["run"], command=["{python}", "{base}/not-installed.py"])]
        put(self.config, self.cfg)
        self.assertEqual(x2x.explore(self.config, self.out)["status"], "DRAFT")
        with self.assertRaises((OSError, ValueError)):
            x2x.read_profile(self.config)

    def test_discovery_record_is_bound_to_state_and_entry(self):
        self.cases[0].pop("expected")
        self.cases[0]["stateId"] = "initial"
        put(self.base / "docs/cases.json", self.cases)
        put(self.config, self.cfg)
        self.assertEqual(x2x.explore(self.config, self.out)["status"], "DRAFT")
        name = "source-assertions.json"
        put(self.base / name, get(self.out / name))
        self.cfg["inputs"].append(dict(kind="evidence", path=name))
        put(self.config, self.cfg)
        for change in (dict(stateId="alternate"), dict(anchor=dict(file="price.py", symbol="max"))):
            cases = get(self.out / "cases.json")
            cases[0].update(change)
            put(self.base / "docs/cases.json", cases)
            self.assertIn("unresolved-assertion", {r["reason"] for r in x2x.preview_plan(self.config, None)["issues"]})

    def test_optional_first_sample_does_not_suppress_later_signed_boundaries(self):
        source = self.base / "source/price.py"
        source.write_text("def payable(subtotal, coupon, shipping):\n"
                          "    if coupon is not None and coupon < -5: return 0\n"
                          "    return max(subtotal, 0) + shipping\n")
        self.cases[0]["input"]["coupon"] = None
        put(self.base / "docs/cases.json", self.cases)
        put(self.config, self.cfg)
        samples = x2x.preview_plan(self.config, None)["riskScenarios"]
        guard = [r for r in samples if r.get("line") == 2]
        self.assertEqual([r["input"]["coupon"] for r in guard], [-6, -5, -4])
        self.assertTrue(all(r["required"] and r["caseId"] == self.ids[1] for r in guard))

    def test_target_site_cannot_be_a_comment_or_an_unrelated_use(self):
        import assessment
        self.refund_trace()
        self.check_refund("value - 1")
        hook = self.base / "target_hook.cjs"
        hook.write_text(hook.read_text().replace("const result = original(value);",
                                                "const result = api.payable(value,0,0);"))
        gen = self.base / "generate.py"
        gen.write_text(gen.read_text().replace("exports.returnAmount =", "// exports.returnAmount\\nexports.returnAmount ="))
        self.assertEqual(self.execute()["status"], "PASS")
        report = assessment.run(self.out)
        self.assertEqual(report["scope"]["behaviorCoverage"][0]["status"], "MISSING")
        self.assertEqual(report["projectDelivery"]["status"], "REVIEW")

    def test_target_line_verification_uses_language_scanners_and_generic_fallback(self):
        from entry_scanners import executable_site
        for suffix, raw in [("js", b'// run\n"run";\nexports.run = v => v;\nrun(1);'),
                            ("py", b'# run\n"run"\ndef run(): return 1\nrun()')]:
            name = self.base / ("service." + suffix)
            for line in (1, 2, 4):
                self.assertFalse(executable_site(name, raw, line, "run"))
            self.assertTrue(executable_site(name, raw, 3, "run"))
        self.assertTrue(executable_site(self.base / "service.dsl", b"call run", 1, "run"))

    def test_exploration_generates_replayable_priors_without_running_target(self):
        import assessment
        self.preserved_consumer()
        self.cases[0].pop("expected")
        put(self.base / "docs/cases.json", self.cases)
        put(self.config, self.cfg)
        self.assertEqual(x2x.execute(self.config, self.out.parent / "early")["status"], "BLOCKED")
        self.assertEqual(x2x.preview_plan(self.config, None)["status"], "REVIEW")
        plugins = {k: v for k, v in self.cfg["plugins"].items() if k.startswith("source.")}
        put(self.config, dict(self.cfg, plugins=plugins))
        self.assertEqual(x2x.explore(self.config, self.out)["status"], "DRAFT")
        for name in ("target", "freeze.json", "delivery.json", "attempt-01"):
            self.assertFalse((self.out / name).exists())
        self.assertEqual(get(self.out / "test-design.json")["status"], "DRAFT")
        self.assertEqual(get(self.out / "cases.json")[0]["expected"], {"logic": 1150})
        for name in ("cases.json", "source-assertions.json"):
            put(self.base / name, get(self.out / name))
        next(r for r in self.cfg["inputs"] if r["kind"] == "cases")["path"] = "cases.json"
        self.cfg["inputs"].append(dict(kind="evidence", path="source-assertions.json"))
        put(self.config, self.cfg)
        fresh = self.out.parent / "replay"
        self.assertEqual(x2x.execute(self.config, fresh)["status"], "PASS")
        self.assertEqual(assessment.run(fresh)["projectDelivery"]["status"], "READY")
        self.assertTrue((fresh / "baseline/source/observations.json").is_file())
        self.assertEqual(get(fresh / "planning.json")["trace"][self.ids[0]]["assertions"]["expected:logic"]
                         ["kind"], "source-run")
        source = self.base / "source/price.py"
        source.write_text(source.read_text() + "\n")
        inventory = self.base / "source-facts.json"
        facts = get(inventory)
        facts["facts"][0]["sha256"] = sha(source)
        put(inventory, facts)
        self.cfg["sourceCoverage"]["inventories"][0]["sha256"] = sha(inventory)
        put(self.config, self.cfg)
        self.assertIn("unresolved-assertion", {i["reason"] for i in x2x.preview_plan(self.config, None)["issues"]})

    def test_exploration_preserves_source_conflict_instead_of_overwriting_prior(self):
        self.preserved_consumer()
        self.cases[1].pop("expected")
        self.cases[0]["expected"]["logic"] = 900
        put(self.base / "docs/cases.json", self.cases)
        put(self.config, self.cfg)
        result = x2x.explore(self.config, self.out)
        self.assertEqual(result["status"], "BLOCKED")
        self.assertIn(self.ids[0], result["sourceConflicts"])
        self.assertFalse((self.out / "cases.json").exists())

    def test_cap_source_boundary_is_required_and_exposes_lost_target_limit(self):
        import assessment
        import runpy
        source = self.base / "source/price.py"
        source.write_text("def payable(subtotal, coupon, shipping):\n"
                          "    return subtotal - min(subtotal, coupon, 2000) + shipping\n")
        self.preserved_consumer()
        inventory = self.base / "source-facts.json"
        facts = get(inventory)
        facts["facts"][0]["symbol"] = "min"
        put(inventory, facts)
        self.cfg["sourceCoverage"]["inventories"][0]["sha256"] = sha(inventory)
        audit = self.base / "audit.py"
        audit.write_text(audit.read_text().replace("Math.max", "Math.min"))
        gen = self.base / "generate.py"
        gen.write_text(gen.read_text().replace("mapped = rules[n.func.id]",
            'if n.func.id=="min": return "Math.min("+emit(n.args[0])+","+emit(n.args[1])+")"\n'
            '        mapped = rules[n.func.id]'))
        put(self.config, self.cfg)
        samples = [r for r in x2x.preview_plan(self.config, None)["riskScenarios"] if r["kind"] == "source-boundary"]
        self.assertEqual([r["input"]["coupon"] for r in samples], [1999, 2000, 2001])
        self.assertTrue(all(r["required"] and r["line"] == 2 and "expected" not in r for r in samples))
        self.assertEqual(self.execute()["status"], "PASS")
        report = assessment.run(self.out)
        self.assertEqual(report["projectDelivery"], dict(status="REVIEW", reasons=["risk-scenarios"]))
        path = self.out.parent / "assessment.json"
        put(path, report)
        fn = runpy.run_path(str(source))["payable"]
        for row in samples:
            cid = "risk-" + str(row["input"]["coupon"])
            self.ids.append(cid)
            self.cases.append(dict(self.cases[0], id=cid, input=row["input"], expected=dict(logic=fn(**row["input"]))))
            self.plan["target"]["decisions"][cid] = self.plan["target"]["decisions"][self.ids[0]]
        put(self.base / "more.json", self.cases)
        next(r for r in self.cfg["inputs"] if r["kind"] == "cases")["path"] = "more.json"
        profile = self.base / "more-profile.json"
        put(profile, self.cfg)
        result = x2x.execute(profile, self.out.parent / "next", from_assessment=path)
        self.assertEqual(result["status"], "NEEDS_REPLAN", result)
        gap, = result["gaps"]
        self.assertEqual((gap["id"], gap["expected"], gap["actual"]), ("risk-2001", 51, 50))

    def test_nested_cap_needs_a_sample_where_an_outer_floor_cannot_hide_it(self):
        import runpy
        source = self.base / "source/price.py"
        source.write_text(source.read_text().replace("subtotal - coupon", "subtotal - min(coupon, 2000)"))
        self.preserved_consumer()
        gen = self.base / "generate.py"
        gen.write_text(gen.read_text().replace("mapped = rules[n.func.id]",
            'if n.func.id=="min": return emit(n.args[0])\n        mapped = rules[n.func.id]'))
        put(self.config, self.cfg)
        samples = x2x.preview_plan(self.config, None)["riskScenarios"]
        fn = runpy.run_path(str(source))["payable"]
        for i, row in enumerate(samples):
            cid = "sample-" + str(i)
            self.ids.append(cid)
            item = self.cases[0]
            self.cases.append(dict(item, id=cid, input=row["input"], expected=dict(logic=fn(**row["input"]))))
            self.plan["target"]["decisions"][cid] = self.plan["target"]["decisions"][item["id"]]
        put(self.base / "docs/cases.json", self.cases)
        result = self.execute()
        self.assertEqual(result["status"], "NEEDS_REPLAN", result)
        self.assertTrue(any(g["expected"] == 51 and g["actual"] == 50 for g in result["gaps"]))

    def test_adapter_branch_witness_is_bound_to_source_file(self):
        self.preserved_consumer()
        row = dict(caseId=self.ids[0], file="price.py", line=2, sha256=sha(self.base / "source/price.py"),
                   input=dict(subtotal=1, coupon=2, shipping=3), evidence="observed branch not yet exercised")
        self.plan["sourceConditions"] = [row]
        put(self.config, self.cfg)
        risk = x2x.preview_plan(self.config, None)["riskScenarios"][0]
        self.assertEqual((risk["kind"], risk["required"]), ("source-branch", True))
        row["sha256"] = "0" * 64
        put(self.config, self.cfg)
        with self.assertRaisesRegex(ValueError, "unbound branch"):
            x2x.preview_plan(self.config, None)

    def test_bound_sites_require_every_production_hit_and_fresh_execution(self):
        import governance as gov
        import source_execution
        root = self.base / "target"
        file = root / "service.txt"
        file.write_text("parse\ncommit\n")
        sites = [dict(file=file.name, symbol=name) for name in ("parse", "commit")]
        spec = dict(id="path", input={"x": 1}, actions=["apply"], channels=["fact:save"])
        project = dict(factChecks={"path": {"save": dict(kind="trace")}}, targetBindings={"save": sites})
        request = source_execution.target_request(project, spec, "token")
        observed = dict(written=1)
        hits = [dict(site, sha256=sha(file), count=1, line=i, observedSha256=gov.digest(observed))
                for i, site in enumerate(sites, 1)]
        trace = dict(request["targetTrace"], hits=dict(save=hits), runId="run", buildSha256="a"*64)
        response = dict(targetTrace=trace, runId="run", observations={"fact:save": observed}, buildSha256="a"*64)

        def verify(**changes):
            return source_execution.target_hits(root, [file.name], request,
                                                dict(response, targetTrace=dict(trace, **changes)))
        self.assertEqual(verify(), {"save": sites})
        for changes in (dict(runId="other"), dict(buildSha256="b"*64), dict(actionsSha256="other"),
                        dict(hits=dict(save=hits[:1])), dict(hits=dict(save=hits[:1]*2))):
            with self.subTest(changes=changes), self.assertRaises(ValueError):
                verify(**changes)
        for changes in (dict(count=0), dict(observedSha256="wrong"), dict(line=2), dict(file="check.txt"),
                        dict(symbol="other"), dict(skipped=True), dict(sha256="stale")):
            with self.subTest(changes=changes), self.assertRaises(ValueError):
                verify(hits=dict(save=[dict(hits[0], **changes), hits[1]]))

    def test_wrong_receiver_with_equal_value_does_not_verify_behavior(self):
        import assessment
        self.refund_trace()
        self.check_refund("value - 1")
        hook = self.base / "target_hook.cjs"
        hook.write_text(hook.read_text().replace("api.returnAmount(req.case.input.subtotal)",
                                                 "api.payable(req.case.input.subtotal,0,0)"))
        self.assertEqual(self.execute()["status"], "PASS")
        report = assessment.run(self.out)
        row, = report["scope"]["behaviorCoverage"]
        self.assertEqual(row["status"], "MISSING")
        self.assertEqual(report["projectDelivery"], dict(status="REVIEW", reasons=["behavior-coverage"]))
        self.assertIn("COLLECT_TARGET", report["nextActions"])

    def test_repeated_missing_target_trace_requires_real_progress(self):
        import assessment
        self.refund_trace()
        self.check_refund(trace=False)
        put(self.config, self.cfg)
        previous = None
        for i in range(2):
            folder = self.out.parent / str(i)
            self.assertEqual(x2x.execute(self.config, folder, from_assessment=previous)["status"], "PASS")
            report = assessment.run(folder)
            self.assertEqual(report["iteration"]["requiresChange"], bool(i))
            previous = self.out.parent / ("report-" + str(i) + ".json")
            put(previous, report)
        blocked = x2x.execute(self.config, self.out, from_assessment=previous)
        self.assertEqual(blocked["status"], "BLOCKED")
        self.assertIn("no progress", blocked["reason"])
        hook = self.base / "target_hook.cjs"
        probe = self.base / "instrumented.cjs"
        probe.write_text(hook.read_text().replace("if (false)", "if (hits.length)"))
        self.cfg["plugins"]["target.observe"] = ["node", "{base}/instrumented.cjs"]
        profile = self.base / "instrumented.json"
        put(profile, self.cfg)
        final = self.out.parent / "final"
        self.assertEqual(x2x.execute(profile, final, from_assessment=previous)["status"], "PASS")
        self.assertEqual(assessment.run(final)["projectDelivery"]["status"], "READY")

    def test_stale_target_receipt_cannot_replace_fresh_call(self):
        import assessment
        self.refund_trace()
        self.check_refund()
        hook = self.base / "target_hook.cjs"
        hook.write_text(hook.read_text().replace("...req.targetTrace,", "...req.targetTrace,verificationId:'old',"))
        self.assertEqual(self.execute()["status"], "PASS")
        self.assertIn("behavior-coverage", assessment.run(self.out)["projectDelivery"]["reasons"])

    def test_approved_scope_expansion_replays_without_inheriting_verdict(self):
        import assessment
        self.preserved_consumer()
        self.assertEqual(self.execute()["status"], "PASS")
        extra = self.base / "source/extra.py"
        extra.write_text("def refund(amount): return amount")
        report = assessment.run(self.out)
        delta = report["scope"]["scopeDelta"]
        self.assertEqual(delta["source"]["added"], {"extra.py": sha(extra)})
        self.assertEqual(delta["caseIds"], self.ids)
        path = self.out.parent / "assessment.json"
        put(path, report)
        self.cfg["source"]["files"].append("extra.py")
        self.cfg["sourceCoverage"]["files"].append("extra.py")
        profile = self.base / "expanded.json"
        put(profile, self.cfg)
        child = self.out.parent / "child"
        with self.assertRaisesRegex(ValueError, "source changed"):
            x2x.execute(profile, child, from_assessment=path)
        with self.assertRaisesRegex(ValueError, "stale scope approval"):
            x2x.execute(profile, child, from_assessment=path, approve_scope="0"*64)
        stamp = delta["approvalSha256"]
        extra.write_text("def refund(amount): return amount + 1")
        with self.assertRaisesRegex(ValueError, "stale or modified"):
            x2x.execute(profile, child, from_assessment=path, approve_scope=stamp)
        extra.write_text("def refund(amount): return amount")
        self.assertEqual(x2x.execute(profile, child, from_assessment=path, approve_scope=stamp)["status"], "PASS")
        current = assessment.run(child)
        self.assertEqual(current["previousIteration"]["scopeDelta"], delta)
        self.assertEqual(current["projectDelivery"]["status"], "REVIEW")
        self.assertEqual(current["scope"]["filesWithoutFacts"], ["extra.py"])
        self.assertEqual(assessment.run(self.out), report)

    def test_copy_of_old_inventory_cannot_bypass_approval_for_new_source_file(self):
        import assessment
        import shutil
        self.preserved_consumer()
        self.assertEqual(self.execute()["status"], "PASS")
        shutil.copytree(self.base / "source", self.base / "before")
        (self.base / "source/extra.py").write_text("def extra(): return 1")
        path = self.out.parent / "report.json"
        put(path, assessment.run(self.out))
        self.cfg["source"]["root"] = "before"
        profile = self.base / "old-tree.json"
        put(profile, self.cfg)
        with self.assertRaisesRegex(ValueError, "approve scope delta"):
            x2x.execute(profile, self.out.parent / "child", from_assessment=path)

    def test_branch_witness_must_belong_to_the_case(self):
        self.preserved_consumer()
        extra = self.base / "source/other.py"
        extra.write_text("def other(): return True")
        self.cfg["source"]["files"].append(extra.name)
        self.plan["sourceConditions"] = [dict(caseId=self.ids[0], file=extra.name, sha256=sha(extra),
                                              line=1, input=self.cases[0]["input"], evidence="condition in other")]
        put(self.config, self.cfg)
        with self.assertRaisesRegex(ValueError, "unrelated to case"):
            x2x.preview_plan(self.config, None)

    def test_approved_file_digest_can_change_without_losing_a_branch_obligation(self):
        import assessment
        self.preserved_consumer()
        source = self.base / "source/price.py"
        condition = dict(caseId=self.ids[0], file=source.name, line=2, sha256=sha(source),
                         input=self.cases[0]["input"], evidence="recorded first execution")
        self.plan["sourceConditions"] = [condition]
        self.assertEqual(self.execute()["status"], "PASS")
        source.write_text(source.read_text() + "\n")
        report = assessment.run(self.out)
        path = self.out.parent / "review.json"
        put(path, report)
        stamp = report["scope"]["scopeDelta"]["approvalSha256"]
        facts = get(self.base / "source-facts.json")
        facts["facts"][0]["sha256"] = sha(source)
        inventory = self.base / "next-facts.json"
        put(inventory, facts)
        self.cfg["sourceCoverage"]["inventories"][0].update(path=inventory.name, sha256=sha(inventory))
        profile = self.base / "expanded.json"
        child = self.out.parent / "child"
        self.plan["sourceConditions"] = [dict(condition, sha256=sha(source), line=1)]
        put(profile, self.cfg)
        with self.assertRaisesRegex(ValueError, "lost source conditions"):
            x2x.execute(profile, child, from_assessment=path, approve_scope=stamp)
        self.plan["sourceConditions"] = [dict(condition, sha256=sha(source))]
        put(profile, self.cfg)
        result = x2x.execute(profile, child, from_assessment=path, approve_scope=stamp)
        self.assertEqual(result["status"], "PASS", result)
        self.assertEqual(assessment.run(child)["projectDelivery"]["status"], "READY")

    def test_scope_replan_requires_live_source_and_preserves_the_case_oracle(self):
        import assessment
        self.preserved_consumer()
        self.assertEqual(self.execute()["status"], "PASS")
        source = self.base / "source/price.py"
        original = source.read_text()
        source.unlink()
        removed = assessment.run(self.out)["scope"]["scopeDelta"]
        self.assertEqual(removed["source"]["removed"], ["price.py"])
        source.write_text(original.rstrip() + " + 1\n")
        report = assessment.run(self.out)
        delta = report["scope"]["scopeDelta"]
        self.assertEqual(delta["source"]["modified"], {"price.py": sha(source)})
        path = self.out.parent / "assessment.json"
        put(path, report)
        inventory = self.base / "next-facts.json"
        facts = get(self.base / "source-facts.json")
        facts["facts"][0]["sha256"] = sha(source)
        put(inventory, facts)
        self.cfg["sourceCoverage"]["inventories"][0].update(path=inventory.name, sha256=sha(inventory))
        profile = self.base / "expanded.json"
        put(profile, self.cfg)
        child = self.out.parent / "child"
        result = x2x.execute(profile, child, from_assessment=path, approve_scope=delta["approvalSha256"])
        self.assertEqual(result["status"], "BLOCKED", result)
        self.assertIn(self.ids[0], result["sourceConflicts"])
        self.assertFalse((child / "attempt-01").exists())

    def test_existing_dynamic_consumer_runs_in_an_isolated_target_copy(self):
        probe = self.regression()
        consumer = self.original.with_name("client.js")
        consumer.write_text('module.exports = key => require("./price")[key](100);')
        self.cfg["target"]["files"].append("client.js")
        row, = self.plan["target"]["regressions"]
        row.update(files=["price.js", "client.js"], input="calculateTax")
        probe.write_text(probe.read_text().replace("/price.js", "/client.js")
                         .replace("mod.calculateTax(input)", "mod(input)") +
                         'require("fs").writeFileSync("client.js","temporary");')
        result = self.execute()
        self.assertEqual(result["status"], "NEEDS_REPLAN", result)
        self.assertTrue(any(g["channel"] == "targetRegression" for g in result["gaps"]))
        self.assertIn("require", consumer.read_text())

    def test_logic_only_comparator_needs_no_media_receipt(self):
        self.cfg["plugins"]["compare"] = ["{python}", "-c",
            'print(\'{"ok":true,"comparable":true,"evidence":"logic only","decisions":[]}\')']
        self.assertEqual(self.execute()["status"], "PASS")

    def test_empty_or_unrelated_observations_cannot_certify_existing_consumers(self):
        import target_regression
        import governance as gov
        probe = self.regression()
        snapshot = dict(files={"price.js": sha(self.original)})
        for value, valid in (({}, False), ([], False), (" ", False), ("PASS", False),
                             ({"status": "PASS"}, False), ({"ok": True}, False),
                             (0, True), (False, True), ({"enabled": False}, True)):
            with self.subTest(value=value):
                probe.write_text("console.log(" + json.dumps(json.dumps(dict(ok=True, observed=value))) + ")")
                snapshot["regressions"] = target_regression.configure(
                    self.plan["target"], snapshot["files"], self.base)
                if valid:
                    actual = target_regression.measure(snapshot, self.original.parent, self.base)
                    self.assertEqual(actual, {"tax": gov.digest(value)})
                else:
                    with self.assertRaisesRegex(ValueError, "target regression observation"):
                        target_regression.measure(snapshot, self.original.parent, self.base)
        probe.write_text('console.log(JSON.stringify({ok:true,id:"other",observed:10}));')
        self.assertEqual(self.execute()["status"], "BLOCKED")

    def test_probe_failure_cannot_supply_a_new_baseline(self):
        probe = self.regression()
        probe.write_text('console.log(JSON.stringify({ok:true,observed:10,executed:false}));')
        self.assertEqual(self.execute()["status"], "BLOCKED")
        self.assertFalse((self.out / "attempt-01").exists())

    def test_unavailable_consumer_preserves_other_measured_regressions_and_path_failures(self):
        import assessment
        probe = self.regression()
        partial = self.base / "partial.cjs"
        partial.write_text(probe.read_text().replace("mod.calculateTax(input)",
                                                     "mod.calculateTax ? mod.calculateTax(input) : {}"))
        checks = self.plan["target"]["regressions"]
        checks.insert(0, dict(checks[0], id="partial", command=["node", "{base}/partial.cjs"]))
        self.cfg["policy"]["reuseExisting"] = False
        hook = self.base / "target_hook.cjs"
        hook.write_text(hook.read_text().replace("logic:payable(...args)", "logic:'private-value'"))
        result = self.execute()
        self.assertEqual(result["status"], "BLOCKED")
        report = assessment.run(self.out)
        self.assertEqual({r["id"]: r["status"] for r in report["engineering"]["targetRegression"]},
                         {"partial": "UNTESTED", "tax": "FAIL"})
        for path in report["paths"]:
            self.assertEqual(path["dimensions"]["Path"], dict(status="DIFFERENCE", missingEvidence=True))
            self.assertIn("logic", [i["channel"] for i in path["issues"]])
        self.assertNotIn("private-value", json.dumps([result, report]))
        self.assertFalse((self.out / "attempt-01/audit").exists())

    def test_adaptation_cannot_drop_an_unrelated_existing_export(self):
        import assessment
        self.regression()
        result = self.execute()
        self.assertEqual(result["status"], "NEEDS_REPLAN", result)
        self.assertTrue(all(g["channel"] == "targetRegression" for g in result["gaps"]))
        self.assertFalse((self.out / "attempt-02/audit").exists())
        report = assessment.run(self.out)
        self.assertEqual(report["engineering"]["targetRegression"][0]["status"], "FAIL")

    def preserved_consumer(self):
        self.account_for_source()
        probe = self.regression()
        gen = self.base / "generate.py"
        gen.write_text(gen.read_text().replace("print(json.dumps(", """
if not reuse:
    target.write_text(target.read_text() + "exports.calculateTax = x => x / 10;")
print(json.dumps("""))
        return probe

    def refund_case(self):
        source = self.base / "source/price.py"
        source.write_text(source.read_text().rstrip() + "\n\ndef refund(amount): return amount\n")
        self.preserved_consumer()
        path = self.base / "source-facts.json"
        inventory = get(path)
        inventory["facts"].append(dict(inventory["facts"][0], id="refund", line=4, symbol="refund"))
        put(path, inventory)
        self.cfg["sourceCoverage"]["inventories"][0]["sha256"] = sha(path)
        self.cases[0]["factRefs"].append("refund")
        put(self.base / "docs/cases.json", self.cases)

    def test_attaching_an_unexecuted_function_does_not_prove_coverage(self):
        import assessment
        self.refund_case()
        self.assertEqual(self.execute()["status"], "PASS")
        report = assessment.run(self.out)
        self.assertEqual(report["projectDelivery"], dict(status="REVIEW", reasons=["source-execution"]))
        rows = {r["factRef"]: r for r in report["scope"]["factCoverage"]}
        self.assertEqual(rows["rule"]["basis"], "direct-call")
        self.assertEqual(rows["refund"]["status"], "UNVERIFIED")
        self.assertIn("COLLECT_SOURCE", report["nextActions"])

    def refund_trace(self):
        self.refund_case()
        hook = self.base / "source_hook.py"
        hook.write_text(hook.read_text().replace("print(json.dumps(out))", """
if "sourceTrace" in req:
    import hashlib
    binding = req["sourceTrace"]
    fact = binding.pop("facts")["refund"]
    module = runpy.run_path(str(path))
    hits = []
    def trace(frame, event, arg):
        if event == "call" and frame.f_code is module["refund"].__code__:
            hits.append((frame.f_code.co_firstlineno, dict(arguments=[frame.f_locals["amount"]])))
    sys.setprofile(trace)
    result = module["refund"](c["input"]["subtotal"])
    if "fact:refund" in c["channels"]:
        out["observations"]["fact:refund"] = result
        fact["observedSha256"] = hashlib.sha256(json.dumps(result).encode()).hexdigest()
    sys.setprofile(None)
    raw = json.dumps(dict(binding, hits=dict(refund=dict(fact, line=hits[0][0], count=len(hits), calls=[h[1] for h in hits])))).encode()
    Path("trace.json").write_bytes(raw)
    out["sourceTrace"] = dict(path="trace.json", sha256=hashlib.sha256(raw).hexdigest())
print(json.dumps(out))"""))

    def check_refund(self, expression="value", trace=True):
        self.plan["targetBindings"] = {"refund": [dict(file="price.js", symbol="returnAmount")]}
        self.cases[0]["channels"].append("fact:refund")
        put(self.base / "docs/cases.json", self.cases)
        for side in ("source", "target"):
            self.cfg[side]["capabilities"].append("fact:refund")
        file = self.base / "generate.py"
        file.write_text(file.read_text().replace("print(json.dumps(", f"""
if not reuse:
    target.write_text(target.read_text() + "\\nexports.returnAmount = value => {expression};")
print(json.dumps("""))
        hook = self.base / "target_hook.cjs"
        hook.write_text(hook.read_text().replace("console.log(JSON.stringify(out));", """
if (stage === 'observe' && req.case.channels.includes('fact:refund')) {
  const api = require(file);
  const sha = x => require('crypto').createHash('sha256').update(x).digest('hex');
  const hits = [];
  const original = api.returnAmount;
  api.returnAmount = value => {
    const result = original(value);
    hits.push({file:'price.js', symbol:'returnAmount', count:1, calls:[{arguments:[value]}], sha256:sha(src),
               line:src.split(/\\n/).findIndex(s=>s.includes('exports.returnAmount'))+1,
               observedSha256:sha(JSON.stringify(result))});
    return result;
  };
  out.observations['fact:refund'] = api.returnAmount(req.case.input.subtotal);
  if (hits.length) out.targetTrace = {...req.targetTrace, hits:{refund:hits}};
}
console.log(JSON.stringify(out));"""))
        if not trace:
            hook.write_text(hook.read_text().replace("if (hits.length)", "if (false)"))
        self.cfg["policy"]["reuseExisting"] = False

    def test_independent_source_hit_is_bound_to_case_and_delivery(self):
        import assessment
        self.refund_trace()
        self.check_refund()
        self.assertEqual(self.execute()["status"], "PASS")
        report = assessment.run(self.out)
        self.assertEqual(report["projectDelivery"]["status"], "READY", report["projectDelivery"])
        self.assertTrue(all(r["status"] == "VERIFIED" for r in report["scope"]["factCoverage"]))
        trace = self.out / "baseline/source/cases" / self.ids[0] / "trace.json"
        trace.write_text("{}")
        self.assertEqual(assessment.run(self.out)["evidenceStatus"], "STALE")

    def test_hit_without_a_target_result_needs_a_paired_check(self):
        import assessment
        self.refund_trace()
        self.assertEqual(self.execute()["status"], "PASS")
        report = assessment.run(self.out)
        self.assertEqual(report["projectDelivery"], dict(status="REVIEW", reasons=["behavior-coverage"]))
        item, = report["iteration"]["pendingBehavior"]
        self.assertEqual((item["channel"], item["status"]), ("fact:refund", "MISSING"))
        self.assertEqual(item["targetFiles"], ["price.js"])

    def test_independent_result_mismatch_fails_even_if_main_value_matches(self):
        import assessment
        self.refund_trace()
        self.check_refund("value - 1")
        result = self.execute()
        self.assertEqual(result["status"], "NEEDS_REPLAN", result)
        self.assertEqual({g["channel"] for g in result["gaps"]}, {"fact:refund"})
        self.assertEqual(assessment.run(self.out)["projectDelivery"]["status"], "BLOCKED")

    def test_project_scope_reports_unselected_siblings_on_both_sides(self):
        import assessment
        self.preserved_consumer()
        (self.base / "source/refund.py").write_text("def refund(value): return value")
        (self.base / "target/consumer.js").write_text("exports.total = require('./price').payable;")
        self.assertEqual(self.execute()["status"], "PASS")
        report = assessment.run(self.out)
        self.assertEqual(report["projectDelivery"], dict(status="REVIEW", reasons=["project-scope"]))
        audit = report["scope"]["scopeAudit"]
        self.assertEqual(audit["source"]["unselected"], ["refund.py"])
        self.assertEqual(audit["target"]["unselected"], ["consumer.js"])
        self.assertIn("REANALYZE", report["nextActions"])

    def test_delivery_rechecks_both_original_roots_after_a_successful_run(self):
        import assessment
        self.preserved_consumer()
        self.assertEqual(self.execute()["status"], "PASS")
        for side, name in (("source", "late.py"), ("target", "consumer.js")):
            file = self.base / side / name
            file.write_text("new business entry")
            review = assessment.run(self.out)
            self.assertEqual(review["historicalStatus"], "PASS")
            self.assertEqual(review["evidenceStatus"], "STALE")
            self.assertEqual(review["projectDelivery"]["status"], "BLOCKED")
            file.unlink()
        (self.base / "target/dist").mkdir()
        self.assertEqual(assessment.run(self.out)["projectDelivery"]["status"], "READY")

    def test_trace_alone_cannot_close_a_reviewed_risk(self):
        import assessment
        self.refund_trace()
        self.plan["riskScenarios"] = [dict(caseId=self.ids[0], input=self.cases[0]["input"],
                                          evidence="review independent return behavior")]
        self.assertEqual(self.execute()["status"], "PASS")
        report = assessment.run(self.out)
        self.assertEqual(report["scope"]["riskScenarios"][0]["status"], "UNVERIFIED")
        self.assertCountEqual(report["projectDelivery"]["reasons"], ["risk-scenarios", "behavior-coverage"])

    def test_capability_scope_keeps_other_files_visible_without_expanding_delivery(self):
        import assessment
        self.preserved_consumer()
        self.plan["scopeAudit"] = dict(mode="capability")
        (self.base / "source/refund.py").write_text("def refund(value): return value")
        self.assertEqual(self.execute()["status"], "PASS")
        report = assessment.run(self.out)
        self.assertEqual(report["projectDelivery"]["status"], "READY")
        self.assertEqual(report["scope"]["scopeAudit"]["source"]["outside"], ["refund.py"])

    def test_reviewed_tie_is_replayed_against_source_and_detects_a_target_defect(self):
        import assessment
        self.preserved_consumer()
        put(self.config, self.cfg)
        project = x2x.preview_plan(self.config, None)
        tie = dict(subtotal=300, coupon=300, shipping=60)
        candidate = next(r for r in project["riskScenarios"] if r["input"] == tie)
        self.assertFalse(candidate["required"])
        self.assertNotIn("expected", candidate)
        self.plan["riskScenarios"] = [dict(caseId=candidate["caseId"], input=tie,
                                           evidence="Review nonzero shipping at the discount boundary")]
        gen = self.base / "generate.py"
        gen.write_text(gen.read_text().replace("emit(fn.body[0].value)",
                          '"(subtotal === coupon ? 0 : "+emit(fn.body[0].value)+")"'))
        self.assertEqual(self.execute()["status"], "PASS")
        report = assessment.run(self.out)
        self.assertEqual(report["projectDelivery"], dict(status="REVIEW", reasons=["risk-scenarios"]))
        pending, = report["iteration"]["pendingRisks"]
        self.assertNotIn("input", pending)
        self.assertEqual(pending["sampleSha256"], candidate["sampleSha256"])
        path = self.out.parent / "report.json"
        put(path, report)
        self.ids.append("tie")
        self.cases.append(dict(self.cases[1], id="tie", input=tie, expected=dict(logic=60)))
        self.plan["target"]["decisions"]["tie"] = self.plan["target"]["decisions"][self.ids[1]]
        put(self.base / "docs/tie.json", self.cases)
        next(r for r in self.cfg["inputs"] if r["kind"] == "cases")["path"] = "docs/tie.json"
        profile = self.base / "tie.json"
        put(profile, self.cfg)
        result = x2x.execute(profile, self.out.parent / "tie", from_assessment=path)
        self.assertEqual(result["status"], "NEEDS_REPLAN", result)
        gap, = result["gaps"]
        self.assertEqual((gap["id"], gap["expected"], gap["actual"]), ("tie", 60, 0))

    def test_callable_assignment_becomes_a_candidate_without_an_invented_oracle(self):
        import assessment
        source = self.base / "source/price.py"
        source.write_text(source.read_text().rstrip() + "\n\nrefund = lambda amount: amount\n")
        self.preserved_consumer()
        self.assertEqual(self.execute()["status"], "PASS")
        project = get(self.out / "planning.json")
        self.assertEqual(project["scopeStatus"], "REVIEW")
        candidate, = project["entryCandidates"]
        self.assertEqual(candidate["anchor"], dict(file="price.py", symbol="refund", line=4))
        self.assertNotIn("expected", candidate)
        self.assertEqual(candidate["relatedCaseIds"], self.ids)
        report = assessment.run(self.out)
        self.assertEqual(report["scope"]["entryCandidates"], [candidate])
        self.assertEqual(report["projectDelivery"]["status"], "REVIEW")

    def test_partial_analysis_requires_project_inventory_before_readiness(self):
        import assessment
        source = self.base / "source/price.py"
        source.write_text(source.read_text() + "\nimport math\n")
        self.preserved_consumer()
        self.assertEqual(self.execute()["status"], "PASS")
        report = assessment.run(self.out)
        self.assertEqual(report["scope"]["incompleteInventories"], ["price.py"])
        self.assertEqual(report["projectDelivery"]["status"], "REVIEW")
        self.plan["sourceEntries"] = {"price.py": dict(sha256=sha(source), symbols=dict(payable=1),
                                                        evidence="reviewed module exports")}
        put(self.config, self.cfg)
        child = self.out.parent / "verified"
        self.assertEqual(x2x.execute(self.config, child)["status"], "PASS")
        self.assertEqual(assessment.run(child)["projectDelivery"]["status"], "READY")

    def test_replay_can_complete_a_partial_inventory_without_changing_the_source(self):
        import assessment
        source = self.base / "source/price.py"
        source.write_text(source.read_text() + "\nimport math\n")
        self.preserved_consumer()
        self.assertEqual(self.execute()["status"], "PASS")
        report = self.out.parent / "parent.json"
        put(report, assessment.run(self.out))
        self.plan["sourceEntries"] = {"price.py": dict(sha256=sha(source), symbols=dict(payable=1),
                                                        evidence="reviewed module exports")}
        profile = self.base / "expanded.json"
        put(profile, self.cfg)
        child = self.out.parent / "again"
        self.assertEqual(x2x.execute(profile, child, from_assessment=report)["status"], "PASS")
        self.assertEqual(assessment.run(child)["projectDelivery"]["status"], "READY")

    def test_literal_export_removed_by_migration_invalidates_consumer(self):
        self.preserved_consumer()
        self.original.write_text(self.original.read_text() +
                                 "\nObject.assign(exports, { refund: x => x * 2 });")
        result = self.execute()
        self.assertEqual(result["status"], "NEEDS_REPLAN")
        self.assertTrue(any(g.get("actual") == "price.js#refund" for g in result["gaps"]))

    def test_boolean_presence_probe_cannot_replace_a_business_observation(self):
        import assessment
        probe = self.preserved_consumer()
        probe.write_text(probe.read_text().replace("mod.calculateTax(input)",
                                                  'typeof mod.calculateTax === "function"'))
        self.assertEqual(self.execute()["status"], "PASS")
        report = assessment.run(self.out)
        self.assertEqual(report["engineering"]["targetRegression"][0]["evidenceKind"], "presence")
        self.assertEqual(report["projectDelivery"]["status"], "REVIEW")
        self.assertEqual(self.require_ready(), 2)

    def test_type_probe_cannot_certify_modified_indirect_behavior(self):
        import assessment
        probe = self.preserved_consumer()
        self.original.write_text(self.original.read_text().replace(
            "x => x / 10;", "x => tax(x);\nfunction tax(x) { return x / 10; }"))
        gen = self.base / "generate.py"
        gen.write_text(gen.read_text().replace("x => x / 10;", r"x => tax(x);\nfunction tax(x) { return 0; }"))
        probe.write_text(probe.read_text().replace("mod.calculateTax(input)", "typeof mod.calculateTax"))
        self.assertEqual(self.execute()["status"], "PASS")
        report = assessment.run(self.out)
        self.assertEqual(report["engineering"]["targetRegression"][0]["evidenceKind"], "presence")
        self.assertEqual(report["engineering"]["unverifiedChanges"], ["price.js"])
        self.assertEqual(report["projectDelivery"]["status"], "REVIEW")

    def test_partial_imported_symbol_is_not_a_fact(self):
        self.account_for_source()
        file = self.base / "source-facts.json"
        data = get(file)
        data["facts"][0]["symbol"] = "ax"
        put(file, data)
        self.cfg["sourceCoverage"]["inventories"][0]["sha256"] = sha(file)
        with self.assertRaisesRegex(ValueError, "invalid source anchor"):
            self.execute()

    def test_a_reference_on_another_line_cannot_discharge_a_public_definition(self):
        import assessment
        src = self.base / "source/price.py"
        src.write_text(src.read_text().rstrip() + "  # refund\n\ndef refund(amount): return amount\n")
        self.preserved_consumer()
        inventory = self.base / "source-facts.json"
        rows = get(inventory)
        rows["facts"][0]["symbol"] = "refund"
        put(inventory, rows)
        self.cfg["sourceCoverage"]["inventories"][0]["sha256"] = sha(inventory)
        self.assertEqual(self.execute()["status"], "PASS")
        report = assessment.run(self.out)
        self.assertEqual(report["scope"]["unmappedEntries"], [dict(file="price.py", symbol="refund", line=4)])
        self.assertEqual(report["projectDelivery"]["status"], "REVIEW")

    def test_unlisted_source_entry_requires_review(self):
        import assessment
        file = self.base / "source/price.py"
        file.write_text(file.read_text() + "\ndef refund(amount): return amount\n")
        self.preserved_consumer()
        self.assertEqual(self.execute()["status"], "PASS")
        report = assessment.run(self.out)
        self.assertEqual(report["scope"]["unmappedEntries"][0]["symbol"], "refund")
        self.assertEqual(report["projectDelivery"]["status"], "REVIEW")
        self.assertIn("REANALYZE", report["nextActions"])

    def test_bracket_export_in_comment_does_not_preserve_public_api(self):
        self.preserved_consumer()
        self.original.write_text(self.original.read_text() + '\nexports["calculateFee"] = x => x / 5;')
        gen = self.base / "generate.py"
        tax = "exports.calculateTax = x => x / 10;"
        gen.write_text(gen.read_text().replace(tax, tax + r"\n/*\nexports.calculateFee = x => x / 5;\n*/"))
        result = self.execute()
        self.assertEqual(result["status"], "NEEDS_REPLAN", result)
        self.assertTrue(any(g.get("actual") == "price.js#calculateFee" for g in result["gaps"]))

    def test_one_passing_probe_cannot_cover_a_deleted_export(self):
        import assessment
        self.preserved_consumer()
        self.original.write_text(self.original.read_text() + "\nexports.calculateFee = x => x / 5;")
        result = self.execute()
        self.assertEqual(result["status"], "NEEDS_REPLAN", result)
        self.assertTrue(any(g.get("actual") == "price.js#calculateFee" for g in result["gaps"]))
        self.assertNotEqual(assessment.run(self.out)["projectDelivery"]["status"], "READY")

    def test_verified_source_only_module_needs_no_legacy_oracle(self):
        import assessment
        self.account_for_source()
        self.plan["target"] = dict(capabilities=dict(amount=dict(
            kind="api", file="price.js", symbol="payable", sourceCaseIds=self.ids)))
        self.assertEqual(self.execute()["status"], "PASS")
        report = assessment.run(self.out)
        self.assertEqual(report["engineering"]["entryChanges"]["price.js"]["retained"], ["payable"])
        self.assertEqual(report["projectDelivery"]["status"], "READY", report)

    def test_one_consumer_cannot_hide_another_missing_capability(self):
        import assessment
        self.preserved_consumer()
        self.original.write_text(self.original.read_text() + "\nexports.calculateFee = x => x / 5;")
        target = self.plan["target"]
        target["capabilities"] = {i: dict(file="price.js", kind="api", symbol="calculate" + i.title())
                                  for i in ("tax", "fee")}
        target["regressions"][0]["capabilityIds"] = ["tax"]
        probe = self.base / "consumer.cjs"
        probe.write_text(probe.read_text().replace("observed:mod.calculateTax(input)",
                                                 "observed:{tax:mod.calculateTax(input)}"))
        result = self.execute()
        self.assertEqual(result["status"], "NEEDS_REPLAN", result)
        self.assertTrue(any(g["channel"] == "targetRegression" and g["actual"] == "fee"
                            for g in result["gaps"]))
        self.assertFalse((self.out / "attempt-02/audit").exists())
        self.assertIn("fee", assessment.run(self.out)["engineering"]["unverifiedCapabilities"])

    def test_source_cases_update_existing_behavior_and_keep_independent_consumers(self):
        import assessment
        self.preserved_consumer()
        target = self.plan["target"]
        del target["decisions"]
        target["capabilities"] = dict(amount=dict(file="price.js", kind="api", symbol="payable",
                                                   sourceCaseIds=self.ids),
                                      tax=dict(file="price.js", kind="api", symbol="calculateTax"))
        target["regressions"][0]["capabilityIds"] = ["tax"]
        probe = self.base / "consumer.cjs"
        probe.write_text(probe.read_text().replace("observed:mod.calculateTax(input)",
                                                 "observed:{tax:mod.calculateTax(input)}"))
        self.assertEqual("PASS", self.execute()["status"])
        report = assessment.run(self.out)
        self.assertEqual(set(report["engineering"]["strategies"].values()), {"ADAPT"})
        self.assertEqual(report["projectDelivery"]["status"], "READY", report["projectDelivery"])

    def test_unresolved_assertion_and_empty_knowledge_block_execution(self):
        self.preserved_consumer()
        self.cases[0]["assertionBasis"] = {"expected:logic": dict(kind="test", ref="NO_SUCH_TEST")}
        put(self.base / "docs/cases.json", self.cases)
        self.cfg["knowledge"].append(dict(kind="reference", path="docs/extra.txt"))
        self.requirement["knowledgeRefs"].append("docs/extra.txt")
        (self.base / "docs/extra.txt").write_text("\ufeff \n\t")
        result = self.execute()
        self.assertEqual(result["status"], "BLOCKED")
        self.assertEqual({i["reason"] for i in result["issues"]}, {"unresolved-assertion", "unresolved-knowledge"})
        self.assertFalse((self.out / "attempt-01").exists())

    def test_unrelated_implementation_anchor_cannot_certify_adaptation(self):
        self.preserved_consumer()
        hook = self.base / "target_hook.cjs"
        hook.write_text(hook.read_text().replace("symbol:'payable'", "symbol:'calculateTax'"))
        result = self.execute()
        self.assertEqual("BLOCKED", result["status"])
        self.assertIn("target adaptation anchor mismatch", result["reason"])

    def replay(self):
        import assessment
        (self.out / "target/price.js").write_text("drift")
        report = self.out.parent / "assessment.json"
        put(report, assessment.run(self.out))
        return x2x.execute(self.config, self.out.parent / "next", from_assessment=report)

    def test_replay_can_strengthen_an_existing_sample_without_losing_old_checks(self):
        import assessment
        self.preserved_consumer()
        self.assertEqual(self.execute()["status"], "PASS")
        before = get(self.out / "test-design.json")
        self.cases[0]["expected"]["api"] = before["source"][self.ids[0]]["api"]
        put(self.base / "docs/cases.json", self.cases)
        self.assertEqual(self.replay()["status"], "PASS")
        child = self.out.parent / "next"
        report = assessment.run(child)
        self.assertEqual(report["previousIteration"]["strengthenedCaseIds"], self.ids[:1])
        self.assertEqual(report["projectDelivery"]["status"], "READY")
        self.assertEqual(get(self.out / "test-design.json"), before)
        self.assertEqual(get(child / "test-design.json")["cases"][0]["expected"], self.cases[0]["expected"])

    def test_changed_design_requires_new_planning(self):
        self.preserved_consumer()
        self.assertEqual(self.execute()["status"], "PASS")
        self.cfg["design"] = "replace the old design"
        put(self.config, self.cfg)
        with self.assertRaisesRegex(ValueError, "acceptance policy changed"):
            self.replay()

    def test_identical_reviews_cannot_loop_without_new_checks(self):
        import assessment
        self.account_for_source()
        self.assertEqual(self.execute()["status"], "PASS")
        report = self.out.parent / "review.json"
        put(report, assessment.run(self.out))
        second = self.out.parent / "second"
        self.assertEqual(x2x.execute(self.config, second, from_assessment=report)["status"], "PASS")
        pending = assessment.run(second)
        self.assertTrue(pending["iteration"]["requiresChange"])
        self.assertIn("REPLAN", pending["nextActions"])
        put(report, pending)
        with self.assertRaisesRegex(ValueError, "no progress"):
            x2x.execute(self.config, self.out.parent / "same", from_assessment=report)

        self.ids.append("duplicate")
        self.cases.append(dict(self.cases[0], id="duplicate"))
        self.plan["target"]["decisions"]["duplicate"] = self.plan["target"]["decisions"][self.ids[0]]
        put(self.base / "docs/extra.json", self.cases)
        next(r for r in self.cfg["inputs"] if r["kind"] == "cases")["path"] = "docs/extra.json"
        profile = self.base / "expanded.json"
        put(profile, self.cfg)
        with self.assertRaisesRegex(ValueError, "no progress"):
            x2x.execute(profile, self.out.parent / "duplicate", from_assessment=report)
        self.cases[-1]["channels"] = list(reversed(self.cases[-1]["channels"]))
        put(self.base / "docs/extra.json", self.cases)
        with self.assertRaisesRegex(ValueError, "no progress"):
            x2x.execute(profile, self.out.parent / "permuted", from_assessment=report)
        self.cases[-1].pop("factRefs")
        put(self.base / "docs/extra.json", self.cases)
        with self.assertRaisesRegex(ValueError, "no progress"):
            x2x.execute(profile, self.out.parent / "subset", from_assessment=report)

        for name, fields in [("default", dict(ui=False)),
                             ("unrelated", dict(input=dict(subtotal=1201, coupon=100, shipping=50),
                                                expected=dict(logic=1151)))]:
            self.cases[-1].update(fields)
            put(self.base / "docs/extra.json", self.cases)
            with self.assertRaisesRegex(ValueError, "no progress"):
                x2x.execute(profile, self.out.parent / name, from_assessment=report)

    def test_stalled_target_coverage_accepts_a_real_consumer_probe(self):
        import assessment
        self.preserved_consumer()
        checks = self.plan["target"].pop("regressions")
        self.assertEqual(self.execute()["status"], "PASS")
        report = self.out.parent / "report.json"
        put(report, assessment.run(self.out))
        second = self.out.parent / "second"
        self.assertEqual(x2x.execute(self.config, second, from_assessment=report)["status"], "PASS")
        pending = assessment.run(second)
        self.assertTrue(pending["iteration"]["requiresChange"])
        self.assertEqual(pending["iteration"]["regressionFiles"], ["price.js"])
        self.assertEqual(pending["iterationProgress"]["resolved"], [])
        put(report, pending)
        weak = self.base / "weak.cjs"
        weak.write_text('console.log(JSON.stringify({ok:true,observed:{call_count:1}}));')
        self.plan["target"]["regressions"] = [dict(checks[0], command=["node", "{base}/weak.cjs"])]
        profile = self.base / "weak.json"
        put(profile, self.cfg)
        result = x2x.execute(profile, self.out.parent / "weak", from_assessment=report)
        self.assertEqual(result["status"], "BLOCKED")
        self.assertIn("no progress", result["reason"])
        self.assertFalse((self.out.parent / "weak/attempt-01").exists())

        self.plan["target"]["regressions"] = checks
        profile = self.base / "supplement.json"
        put(profile, self.cfg)
        third = self.out.parent / "third"
        self.assertEqual(x2x.execute(profile, third, from_assessment=report)["status"], "PASS")
        final = assessment.run(third)
        self.assertEqual(final["projectDelivery"]["status"], "READY")
        self.assertEqual(final["iterationProgress"]["remaining"], [])
        self.assertTrue(final["iterationProgress"]["resolved"])

    def test_stalled_capability_cannot_be_replaced_by_a_different_consumer_in_the_same_file(self):
        import assessment
        probe = self.preserved_consumer()
        target = self.plan["target"]
        target["capabilities"] = dict(tax=dict(kind="api", file="price.js", symbol="calculateTax"))
        target["regressions"][0]["capabilityIds"] = ["tax"]
        template = probe.read_text()
        probe.write_text(template.replace("mod.calculateTax(input)", "{tax:{called:true}}"))
        self.assertEqual(self.execute()["status"], "PASS")
        report = self.out.parent / "report.json"
        put(report, assessment.run(self.out))
        second = self.out.parent / "second"
        self.assertEqual(x2x.execute(self.config, second, from_assessment=report)["status"], "PASS")
        pending = assessment.run(second)
        self.assertTrue(pending["iteration"]["requiresChange"])
        self.assertEqual(pending["iteration"]["regressionCapabilities"], ["tax"])
        put(report, pending)

        new = self.base / "extra.cjs"
        new.write_text(template.replace("mod.calculateTax(input)", "mod.payable(40,2,5)"))
        check = dict(id="supplement", files=["price.js"], command=["node", "{base}/extra.cjs"], input=40)
        target["regressions"].append(check)
        profile = self.base / "extra.json"
        put(profile, self.cfg)
        with self.assertRaisesRegex(ValueError, "no progress"):
            x2x.execute(profile, self.out.parent / "other", from_assessment=report)
        check["capabilityIds"] = ["tax"]
        new.write_text(template.replace("mod.calculateTax(input)", "{tax:mod.calculateTax(input)}"))
        put(profile, self.cfg)
        third = self.out.parent / "third"
        self.assertEqual(x2x.execute(profile, third, from_assessment=report)["status"], "PASS")
        self.assertEqual(assessment.run(third)["projectDelivery"]["status"], "READY")

    def test_scope_change_cannot_hide_missing_files_on_replay(self):
        import assessment
        self.preserved_consumer()
        (self.base / "source/other.py").write_text("def other(): return 0")
        self.assertEqual(self.execute()["status"], "PASS")
        report = self.out.parent / "report.json"
        put(report, assessment.run(self.out))
        self.plan["scopeAudit"] = dict(mode="capability")
        profile = self.base / "partial.json"
        put(profile, self.cfg)
        with self.assertRaisesRegex(ValueError, "acceptance policy changed"):
            x2x.execute(profile, self.out.parent / "partial", from_assessment=report)

    def test_agreeing_adapters_cannot_replace_original_source_channel(self):
        self.preserved_consumer()
        self.assertEqual("PASS", self.execute()["status"])
        for name, before, after in (("source_hook.py", '"api":list(args)', '"api":["changed"]'),
                                    ("target_hook.cjs", 'logic:payable(...args),api',
                                     'logic:payable(...args),api:["changed"]')):
            file = self.base / name
            file.write_text(file.read_text().replace(before, after))
        result = self.replay()
        self.assertEqual(result["status"], "BLOCKED")
        self.assertCountEqual(result["sourceConflicts"], self.ids)
        self.assertFalse((self.out.parent / "next/attempt-01").exists())

    def test_iteration_cannot_rebase_independent_consumer_on_new_measurement(self):
        self.preserved_consumer()
        self.assertEqual("PASS", self.execute()["status"])
        import governance as gov
        import target_regression
        with patch.object(target_regression, "measure", return_value={"tax": gov.digest(50)}):
            result = self.replay()
        self.assertEqual(result["status"], "BLOCKED")
        self.assertIn("target regression baseline changed", result["reason"])
        self.assertFalse((self.out.parent / "next/attempt-01").exists())

    def test_iteration_retains_materials_behind_the_same_requirement(self):
        self.preserved_consumer()
        self.assertEqual("PASS", self.execute()["status"])
        self.requirement["knowledgeRefs"] = []
        put(self.config, self.cfg)
        with self.assertRaisesRegex(ValueError, "lost iteration obligations: basis"):
            self.replay()

    def test_iteration_can_extend_one_mapped_capability_with_a_new_sample(self):
        import assessment
        self.preserved_consumer()
        self.plan["target"].pop("decisions")
        self.plan["target"]["capabilities"] = dict(
            amount=dict(kind="api", file="price.js", symbol="payable", sourceCaseIds=self.ids))
        self.assertEqual("PASS", self.execute()["status"])
        self.ids.append("extra")
        self.cases.append(dict(self.cases[1], id="extra", input=dict(subtotal=0, coupon=5, shipping=8),
                               expected=dict(logic=8)))
        put(self.base / "docs/cases.json", self.cases)
        put(self.config, self.cfg)
        self.assertEqual(self.replay()["status"], "PASS")
        report = assessment.run(self.out.parent / "next")
        self.assertEqual(report["previousIteration"]["addedCaseIds"], ["extra"])
        self.assertEqual(report["frozenCases"], dict(declared=4, passed=4))
        self.assertEqual(report["projectDelivery"]["status"], "READY")

    def test_iteration_replays_frozen_cases_and_seals_parent(self):
        import assessment
        self.preserved_consumer()
        self.assertEqual("PASS", self.execute()["status"])
        (self.out / "target/price.js").write_text("drift")
        report = assessment.run(self.out)
        report_file = self.out.parent / "report.json"
        child = self.out.parent / "next"
        put(report_file, report)
        parent = x2x.manifest(self.out)
        result = x2x.execute(self.config, child, from_assessment=report_file)
        self.assertEqual("PASS", result["status"])
        self.assertEqual(parent, x2x.manifest(self.out))
        next_report = assessment.run(child)
        self.assertEqual(next_report["previousIteration"]["parent"], report["proof"])
        self.assertEqual(get(child / "attempt-01/generate/request.json")["iteration"], str(child / "iteration.json"))
        self.assertNotIn("iteration", get(child / "baseline/source/cases" / self.ids[0] / "request.json"))
        self.assertEqual(next_report["projectDelivery"]["status"], "READY")
        self.assertNotIn("iteration", next_report)
        self.assertEqual(next_report["frozenCases"], dict(declared=3, passed=3))
        self.cases[0]["input"] = self.cases[1]["input"]
        put(self.base / "docs/cases.json", self.cases)
        put(report_file, assessment.run(self.out))
        with self.assertRaisesRegex(ValueError, "frozen case"):
            x2x.execute(self.config, self.out.parent / "changed", from_assessment=report_file)

    def test_dependency_without_facts_does_not_inherit_entry_coverage(self):
        import assessment
        self.preserved_consumer()
        inventory = self.base / "source-facts.json"
        data = get(inventory)
        data["facts"].append(dict(data["facts"][0], kind="dependency", path="support.py"))
        put(inventory, data)
        (self.base / "source/support.py").write_text("def fee(value): return value+100")
        self.cfg["source"]["files"].append("support.py")
        self.cfg["sourceCoverage"]["inventories"][0]["sha256"] = sha(inventory)
        self.assertEqual(self.execute()["status"], "PASS")
        report = assessment.run(self.out)
        self.assertEqual(report["scope"]["filesWithoutFacts"], ["support.py"])
        self.assertFalse(report["scope"]["unassignedFiles"])
        self.assertEqual(report["projectDelivery"], dict(status="REVIEW", reasons=["no-source-facts"]))
        self.assertIn("REANALYZE", report["nextActions"])
        self.assertEqual(self.require_ready(), 2)

    def test_independent_target_contract_and_probe_are_frozen(self):
        import assessment
        probe = self.preserved_consumer()
        result = self.execute()
        self.assertEqual(result["status"], "PASS", result)
        report = assessment.run(self.out)
        self.assertEqual(report["engineering"]["targetRegression"][0]["status"], "PASS")
        self.assertEqual(report["engineering"]["unverifiedChanges"], [])
        self.assertEqual(report["projectDelivery"]["status"], "READY", report["projectDelivery"])
        self.assertEqual(self.require_ready(), 0)
        probe.write_text("changed")
        self.assertEqual(assessment.run(self.out)["evidenceStatus"], "STALE")

    def require_ready(self):
        return subprocess.run([sys.executable, "-B", x2x.__file__, "assess", self.out, "--require-ready"],
                              stdout=subprocess.DEVNULL, timeout=15).returncode

    def test_unchecked_changes_need_existing_consumer_review(self):
        import assessment
        self.assertEqual(self.execute()["status"], "PASS")
        r = assessment.run(self.out)
        self.assertEqual(r["engineering"]["unverifiedChanges"], ["price.js"])
        self.assertIn("target-regression", r["projectDelivery"]["reasons"])
        self.assertEqual(self.require_ready(), 2)

    def empty_target(self):
        self.original.unlink()
        self.cfg["target"]["files"] = []
        self.plan["target"] = {}

    def cli(self, mode):
        put(self.config, self.cfg)
        return json.loads(subprocess.check_output(
            [sys.executable, "-B", x2x.__file__, mode, self.config], timeout=15))

    def test_inferred_inventory_routes_both_ends_without_renaming_artifacts(self):
        for side in ("source", "target"):
            del self.cfg[side]["files"]
        self.cfg["routing"] = dict(providers=[])
        for side, language in (("source", "python"), ("target", "javascript")):
            rule = dict(id=side + "-rules", side=side, kind="local", path="docs/rules.json",
                        match=dict(language=language))
            self.cfg["routing"]["providers"].append(rule)
            self.requirement["knowledgeRefs"].append(side + ":" + rule["id"])
        preview = self.cli("route")
        self.assertEqual(preview["ends"]["source"]["language"], ["python"])
        self.assertEqual(preview["ends"]["target"]["language"], ["javascript"])
        self.assertEqual(self.cli("plan")["status"], "PLANNED")
        checked = self.cli("check")
        self.assertEqual(checked["status"], "READY")
        self.assertEqual(preview["artifactPair"], checked["route"]["artifactPair"])
        self.assertEqual(self.execute()["status"], "PASS")
        delivered = get(self.out / "planning.json")
        self.assertEqual(checked["planning"], delivered)
        self.assertCountEqual(delivered["requirements"][0]["knowledge"], self.requirement["knowledgeRefs"])

    def test_source_accounting_and_routing_work_before_target_exists(self):
        self.cfg["target"]["root"] = "future-project"
        self.account_for_source()
        self.assertEqual("READY", self.cli("route")["status"])
        coverage = self.cli("coverage")
        self.assertEqual("ACCOUNTED", coverage["status"])
        self.assertEqual(coverage["mappings"], {"rule": [self.ids[0]]})
        self.assertFalse((self.base / "future-project").exists())

    def test_incomplete_anchors_and_samples_export_reviewable_drafts(self):
        self.cases[0]["anchor"].pop("symbol")
        self.cases[1].pop("input")
        put(self.base / "docs/cases.json", self.cases)
        put(self.config, self.cfg)
        result = x2x.preview_plan(self.config, self.out)
        self.assertEqual(result["status"], "REVIEW")
        self.assertEqual(get(self.out / "test-design.json")["status"], "DRAFT")
        spec = self.out / "openspec/changes/migration"
        self.assertIn("待补输入", (spec / "specs/migration/spec.md").read_text())
        self.assertIn("待补源码符号", (spec / "tasks.md").read_text())
        self.assertFalse((self.out / "freeze.json").exists())

    def test_inconsistent_file_selection_is_reported_at_planning_time(self):
        self.cfg["source"]["files"] = []
        put(self.config, self.cfg)
        result = x2x.preview_plan(self.config, None)
        self.assertEqual(result["status"], "REVIEW")
        self.assertIn(dict(reason="source-files-outside-inventory", files=["price.py"], route="SOURCE"),
                      result["issues"])

    def test_target_changed_between_inspection_and_pinning(self):
        original = x2x.target_plan.inspect
        def inspect(*args):
            snapshot = original(*args)
            self.original.write_text("changed")
            return snapshot
        with patch.object(x2x.target_plan, "inspect", inspect), self.assertRaisesRegex(
                ValueError, "target changed during planning"):
            self.execute()
        self.assertFalse(self.out.exists())

    def test_protected_file_cannot_change_between_build_and_observation(self):
        self.plan["target"]["protected"] = ["price.js"]
        hook = self.base / "target_hook.cjs"
        hook.write_text(hook.read_text().replace("new (require('node:vm').Script)(src);",
                        "fs.appendFileSync(file, '// changed');"))
        result = self.execute()
        self.assertEqual(result["status"], "BLOCKED")
        self.assertIn("protected", result["reason"])
        self.assertFalse((self.out / "attempt-01/target/run").exists())

    def test_planning_cannot_use_a_different_interaction_viewport(self):
        self.cfg["policy"]["viewport"] = dict(width=100, height=110)
        self.cases[0]["interactionCoverage"] = dict(viewport=dict(width=90, height=110))
        put(self.base / "docs/cases.json", self.cases)
        with self.assertRaisesRegex(ValueError, "viewports differ"):
            self.execute()
        self.assertFalse(self.out.exists())

    def test_incremental_plan_is_frozen_and_used_through_repair_and_audit(self):
        original = sha(self.original)
        self.plan["target"]["decisions"][self.ids[0]]["regressionCaseIds"] = [self.ids[1]]
        result = self.execute()
        self.assertEqual(result["status"], "PASS", result)
        self.assertEqual(result["attempts"], 2)
        self.assertEqual(sha(self.original), original)
        self.assertNotEqual(sha(self.out / "target/price.js"), original)
        plan_file = self.out / "planning.json"
        plan = get(plan_file)
        self.assertEqual(plan["target"]["mode"], "incremental")
        self.assertEqual(plan["target"]["files"]["price.js"], original)
        self.assertEqual(plan["requirements"][0]["knowledge"]["docs/rules.json"],
                         sha(self.base / "docs/rules.json"))
        self.assertEqual(plan["documents"]["docs/prd.md"]["sha256"], sha(self.base / "docs/prd.md"))
        self.assertEqual(set(plan["trace"]), set(self.ids))
        design = (self.out / "openspec/changes/migration/design.md").read_text()
        for ref in ("docs/prd.md", "docs/rules.json", "关联回归 " + self.ids[1]):
            self.assertIn(ref, design)
        slices = {cid: s["id"] for s in plan["slices"] for cid in s["caseIds"]}
        for case in get(self.out / "test-design.json")["cases"]:
            cid = case["id"]
            row = plan["trace"][cid]
            self.assertEqual(row["requirementId"], "r1")
            self.assertEqual(row["caseSha256"], x2x.gov.digest(case))
            self.assertEqual(row["sliceId"], slices[cid])
            self.assertEqual(plan["target"]["decisions"][cid]["strategy"], "ADAPT")
        self.assertEqual(get(self.out / "freeze.json")[str(plan_file)], sha(plan_file))
        for folder in ("attempt-01/generate", "attempt-02/generate", "attempt-02/audit"):
            self.assertEqual(get(self.out / folder / "request.json")["planning"], str(plan_file))
        for folder in ("baseline/source", "attempt-01/target", "attempt-02/target"):
            request = get(self.out / folder / "cases/CASE-2/request.json")
            self.assertNotIn("planning", request)
            self.assertNotIn("expected", request["case"])
        self.assertEqual(get(self.out / "attempt-01/gaps.json")[0]["id"], "CASE-2")
        self.assertCountEqual(get(self.out / "attempt-02/audit/response.json")["reviewed"], self.ids)
        self.assertEqual(delivery_review.run_report(self.out)["evidenceStatus"], "CURRENT")
        plan_file.unlink()
        self.assertEqual(delivery_review.run_report(self.out)["evidenceStatus"], "STALE")

    def test_empty_target_is_built_only_in_the_output_copy(self):
        self.empty_target()
        self.plan["target"]["bootstrap"] = "创建金额模块并导出应付金额函数"
        result = self.execute()
        self.assertEqual(result["status"], "PASS", result)
        self.assertEqual(result["attempts"], 1)
        self.assertFalse(list(self.original.parent.iterdir()))
        target = get(self.out / "planning.json")["target"]
        self.assertEqual((target["mode"], target["files"]), ("empty", {}))
        self.assertEqual({d["strategy"] for d in target["decisions"].values()}, {"BOOTSTRAP"})
        self.assertIn("exports.payable", (self.out / "target/price.js").read_text())
        self.assertTrue((self.out / "attempt-01/audit/response.json").is_file())

    def test_structured_requirements_supply_cases_without_separate_inventory(self):
        self.empty_target()
        self.plan["target"]["bootstrap"] = "生成金额模块"
        self.cfg["inputs"] = [i for i in self.cfg["inputs"] if i["kind"] != "cases"]
        (self.base / "docs/cases.json").unlink()
        for case in self.cases:
            del case["requirement"], case["channels"]
        self.requirement["cases"] = self.cases
        result = self.execute()
        self.assertEqual(result["status"], "PASS", result)
        frozen = get(self.out / "test-design.json")["cases"]
        self.assertEqual([c["id"] for c in frozen], self.ids)
        for case in frozen:
            self.assertEqual(case["requirement"], self.requirement["text"])
            self.assertCountEqual(case["channels"], ["logic", "api"])
        spec = self.out / "openspec/changes/migration/specs/migration/spec.md"
        self.assertIn(self.requirement["text"], spec.read_text())

    def test_missing_bootstrap_cannot_start_generation(self):
        self.empty_target()
        result = self.execute()
        self.assertEqual(result["status"], "BLOCKED", result)
        self.assertIn("missing-bootstrap", [i["reason"] for i in result["issues"]])
        self.assertFalse((self.out / "attempt-01").exists())
        self.assertFalse(list(self.original.parent.iterdir()))

    def test_unreviewed_target_candidate_cannot_be_assumed_equivalent(self):
        del self.plan["target"]["decisions"]["CASE-2"]
        result = self.execute()
        self.assertEqual(result["status"], "BLOCKED", result)
        self.assertIn("target-candidate-review", [i["reason"] for i in result["issues"]])
        self.assertFalse((self.out / "attempt-01").exists())

    def test_conflicting_priors_require_decision_before_any_generation(self):
        self.cfg["onConflict"] = "ask"
        self.cfg["scenarios"] = [dict(self.cases[0], expected={"logic": 1})]
        result = self.execute()
        self.assertEqual(result["status"], "NEEDS_DECISION", result)
        self.assertIn("prior-conflict", [i["reason"] for i in result["issues"]])
        self.assertFalse((self.out / "attempt-01").exists())
        self.assertFalse((self.out / "freeze.json").exists())

    def test_source_disagreement_still_blocks_frozen_human_expectation(self):
        self.cfg["onConflict"] = "ask"
        self.cases[1]["expected"]["logic"] = 0
        put(self.base / "docs/cases.json", self.cases)
        result = self.execute()
        self.assertEqual(result["status"], "NEEDS_DECISION", result)
        self.assertEqual(result["sourceConflicts"], ["CASE-2"])
        self.assertFalse((self.out / "attempt-01").exists())

    def test_repair_cannot_write_a_protected_file(self):
        original = sha(self.original)
        for decision in self.plan["target"]["decisions"].values():
            decision["strategy"] = "REUSE"
        result = self.execute()
        self.assertEqual(result["status"], "BLOCKED", result)
        self.assertIn("protected", result["reason"])
        self.assertTrue((self.out / "attempt-02/generate/response.json").exists())
        self.assertFalse((self.out / "attempt-02/audit").exists())
        self.assertEqual(sha(self.original), original)

    def test_reuse_cannot_substitute_another_symbol_in_the_same_file(self):
        with self.original.open("a") as stream:
            stream.write("\nexports.otherAmount = () => 0;\n")
        for decision in self.plan["target"]["decisions"].values():
            decision["strategy"] = "REUSE"
        hook = self.base / "target_hook.cjs"
        hook.write_text(hook.read_text().replace("symbol:'payable'", "symbol:'otherAmount'"))
        result = self.execute()
        self.assertEqual(result["status"], "BLOCKED", result)
        self.assertIn("target reuse anchor mismatch", result["reason"])
        self.assertTrue((self.out / "attempt-01/analysis/response.json").is_file())
        self.assertFalse((self.out / "attempt-02").exists())

    def test_generator_cannot_rewrite_frozen_decisions(self):
        script = self.base / "generate.py"
        with script.open("a") as stream:
            stream.write('\nPath(req["planning"]).write_text("{}")\n')
        result = self.execute()
        self.assertEqual(result["status"], "BLOCKED", result)
        self.assertIn("planning.json", result["reason"])
        self.assertFalse((self.out / "attempt-01/target").exists())
        self.assertFalse((self.out / "delivery.json").exists())

    def test_unknown_knowledge_cannot_be_silently_dropped(self):
        self.requirement["knowledgeRefs"].append("missing-rule")
        result = self.execute()
        self.assertEqual(result["status"], "BLOCKED", result)
        self.assertIn("unresolved-knowledge", [i["reason"] for i in result["issues"]])
        self.assertFalse((self.out / "attempt-01").exists())

    def test_changed_knowledge_blocks_delivery_after_generation(self):
        script = self.base / "generate.py"
        with script.open("a") as stream:
            stream.write('\n(Path(__file__).parent / "docs/rules.json").write_text("{}")\n')
        result = self.execute()
        self.assertEqual(result["status"], "BLOCKED", result)
        self.assertIn("frozen input changed", result["reason"])
        self.assertFalse((self.out / "attempt-01/audit").exists())
        self.assertFalse((self.out / "delivery.json").exists())

    def test_compound_guard_suggests_joint_input_and_detects_dropped_branch(self):
        import runpy
        source = self.base / "source/price.py"
        source.write_text("def payable(subtotal, coupon, shipping):\n"
                          "    return max(0, subtotal - coupon) + (0 if coupon > 2000 and shipping == 60 else shipping)\n")
        self.preserved_consumer()
        generator = self.base / "generate.py"
        generator.write_text(generator.read_text().replace("    if isinstance(n, ast.Constant)",
            "    if isinstance(n, ast.IfExp): return emit(n.orelse)\n    if isinstance(n, ast.Constant)"))
        put(self.config, self.cfg)
        risks = x2x.preview_plan(self.config, None)["riskScenarios"]
        combined = [r for r in risks if "branches" in r]
        self.assertEqual({s["outcome"] for r in combined for s in r["branches"].values()}, {False, True})
        hit, = [r for r in combined if r["input"]["coupon"] > 2000 and r["input"]["shipping"] == 60]
        self.assertTrue(hit["required"])
        price = runpy.run_path(str(source))["payable"]
        sample = dict(self.cases[0], id="combined", input=hit["input"], expected=dict(logic=price(**hit["input"])))
        self.cases.append(sample)
        self.ids.append(sample["id"])
        self.plan["target"]["decisions"]["combined"] = self.plan["target"]["decisions"][self.ids[0]]
        put(self.base / "docs/cases.json", self.cases)
        result = self.execute()
        self.assertEqual(result["status"], "NEEDS_REPLAN", result)
        self.assertIn("combined", {gap["id"] for gap in result["gaps"]})

    def branch_witness(self):
        self.preserved_consumer()
        self.plan["sourceConditions"] = [dict(caseId=self.ids[0], file="price.py", line=2, column=11,
            sha256=sha(self.base / "source/price.py"), input=self.cases[0]["input"], outcome=True,
            evidence="源端覆盖工具记录了抵扣后余额为正的路径")]

    def test_conflict_closes_on_distinct_input_without_changing_source_history(self):
        import assessment
        self.instrument_branch()
        self.plan["sourceConditions"][0]["outcome"] = False
        self.cases[1]["factRefs"] = ["rule"]
        put(self.base / "docs/cases.json", self.cases)
        self.assertEqual(self.execute()["status"], "PASS")
        report = assessment.run(self.out)
        risk = report["scope"]["riskScenarios"][0]
        self.assertEqual(risk["conflictingCaseIds"], [self.ids[0]])
        self.assertIn("branch-conflict", report["projectDelivery"]["reasons"])
        self.assertTrue(report["iteration"]["requiresChange"])
        parent = self.out.parent / "report.json"
        put(parent, report)
        self.plan["branchCorrections"] = [dict(sampleSha256=risk["sampleSha256"], caseId=self.ids[0],
            replacementCaseId=self.ids[1], evidence="复核源端金额计算的实际触发条件")]
        profile = self.base / "corrected.json"
        put(profile, self.cfg)
        child = self.out.parent / "corrected"
        self.assertEqual(x2x.execute(profile, child, from_assessment=parent)["status"], "PASS")
        final = assessment.run(child)
        self.assertEqual(final["scope"]["riskScenarios"][0]["correctedBy"], self.ids[1])
        self.assertEqual(final["projectDelivery"]["status"], "READY", final["projectDelivery"])
        original = get(self.out / "baseline/semantics.json")
        self.assertEqual(original[self.ids[0]], get(child / "baseline/semantics.json")[self.ids[0]])

    def test_repeated_conflict_retains_both_attempts_until_real_hit(self):
        import assessment
        self.instrument_branch()
        self.plan["sourceConditions"][0]["outcome"] = False
        self.cases[2].update(input=dict(subtotal=300, coupon=100, shipping=0), expected=dict(logic=200))
        for case in self.cases:
            case["factRefs"] = ["rule"]
        put(self.base / "docs/cases.json", self.cases)
        self.assertEqual(self.execute()["status"], "PASS")
        report = assessment.run(self.out)
        corrections = self.plan["branchCorrections"] = []
        for cid in (self.ids[2], self.ids[1]):
            risk = report["scope"]["riskScenarios"][0]
            self.assertTrue(report["iteration"]["requiresChange"])
            parent = self.out.parent / (cid + "-report.json")
            put(parent, report)
            corrections.append(dict(sampleSha256=risk["sampleSha256"], caseId=self.ids[0],
                                    replacementCaseId=cid, evidence="核对抵扣后的真实余额"))
            profile = self.base / (cid + ".json")
            put(profile, self.cfg)
            child = self.out.parent / cid
            self.assertEqual(x2x.execute(profile, child, from_assessment=parent)["status"], "PASS")
            report = assessment.run(child)
        final = report["scope"]["riskScenarios"][0]
        self.assertEqual(final["correctedBy"], self.ids[1])
        self.assertEqual(final["correctionHistory"][0]["replacementCaseId"], self.ids[2])
        self.assertEqual(report["projectDelivery"]["status"], "READY")

    def test_equal_results_cannot_replace_branch_evidence(self):
        import assessment
        self.branch_witness()
        self.assertEqual(self.execute()["status"], "PASS")
        report = assessment.run(self.out)
        self.assertFalse(report["scope"]["riskScenarios"][0]["branchVerified"])
        self.assertIn("risk-scenarios", report["projectDelivery"]["reasons"])

    def instrument_branch(self):
        self.branch_witness()
        hook = self.base / "source_hook.py"
        hook.write_text(hook.read_text().replace('        out.update(id=c["id"]', '''
        if "branchTrace" in req:
            request = req["branchTrace"]
            key, = request["sites"]
            values = []
            def measured(floor, value):
                values.append(value > floor)
                return max(floor, value)
            fn.__globals__["max"] = measured
        out.update(id=c["id"]''').replace("print(json.dumps(out))", '''
if "branchTrace" in req:
    out["branchTrace"] = dict(request, hits={key: dict(request["sites"][key], count=len(values), outcome=values[0])})
print(json.dumps(out))'''))
    def test_source_branch_receipt_is_fresh_bound_and_frozen(self):
        import assessment
        self.instrument_branch()
        self.assertEqual(self.execute()["status"], "PASS")
        report = assessment.run(self.out)
        self.assertTrue(report["scope"]["riskScenarios"][0]["branchVerified"])
        self.assertEqual(report["projectDelivery"]["status"], "READY")
        put(self.out / "baseline/semantics.json", {})
        self.assertEqual(assessment.run(self.out)["evidenceStatus"], "STALE")

    def test_wrong_argument_cannot_compensate_for_wrong_implementation(self):
        self.refund_trace()
        self.check_refund("value - 1")
        hook = self.base / "target_hook.cjs"
        hook.write_text(hook.read_text().replace("api.returnAmount(req.case.input.subtotal)",
                                                 "api.returnAmount(req.case.input.subtotal+1)"))
        result = self.execute()
        self.assertEqual(result["status"], "NEEDS_REPLAN", result)
        gap, = result["gaps"]
        self.assertEqual((gap["channel"], gap["remediation"]), ("fact:refund", "REPAIR_BEHAVIOR"))

    def test_calls_without_measured_arguments_remain_for_review(self):
        import assessment
        self.refund_trace()
        self.check_refund()
        hook = self.base / "target_hook.cjs"
        hook.write_text(hook.read_text().replace("calls:[{arguments:[value]}],", ""))
        self.assertEqual(self.execute()["status"], "PASS")
        self.assertIn("behavior-coverage", assessment.run(self.out)["projectDelivery"]["reasons"])

    def failed_assessment(self):
        import assessment
        self.refund_trace()
        self.check_refund("value - 1")
        result = self.execute()
        self.assertEqual(result["status"], "NEEDS_REPLAN", result)
        report = assessment.run(self.out)
        self.assertIsNone(report["proof"])
        self.assertFalse((self.out / "delivery.json").exists())
        self.assertEqual(report["projectDelivery"]["status"], "BLOCKED")
        self.assertEqual(report["recovery"]["remaining"], self.cfg["maxAttempts"] - result["attempts"])
        path = self.out.parent / "failed.json"
        put(path, report)
        return path

    def test_failed_run_recollects_all_cases_after_explicit_replan(self):
        import assessment
        path = self.failed_assessment()
        child = self.out.parent / "retry"
        with self.assertRaisesRegex(ValueError, "recovery strategy"):
            x2x.execute(self.config, child, from_assessment=path)
        generator = self.base / "generate.py"
        generator.write_text(generator.read_text().replace("value - 1", "value"))
        result = x2x.execute(self.config, child, from_assessment=path, recovery_strategy="移除重复抵扣")
        self.assertEqual(result["status"], "PASS", result)
        report = assessment.run(child)
        self.assertEqual(report["frozenCases"]["passed"], len(self.ids))
        self.assertEqual(report["projectDelivery"]["status"], "READY")
        self.assertEqual(report["previousIteration"]["parent"], get(path)["recovery"]["parent"])
        self.assertEqual(assessment.run(self.out)["recovery"]["status"], "CLAIMED")
        with self.assertRaises(ValueError):
            x2x.execute(self.config, self.out.parent / "another", from_assessment=path, recovery_strategy="再次执行")

    def test_failure_replay_cannot_replenish_attempts(self):
        import assessment
        path = self.failed_assessment()
        child = self.out.parent / "retry"
        result = x2x.execute(self.config, child, from_assessment=path, recovery_strategy="重新生成退款函数")
        self.assertEqual((result["status"], result["attempts"]), ("NEEDS_REPLAN", 1))
        report = assessment.run(child)
        self.assertEqual(report["recovery"]["status"], "EXHAUSTED")
        put(path, report)
        with self.assertRaisesRegex(ValueError, "no eligible"):
            x2x.execute(self.config, self.out.parent / "another", from_assessment=path, recovery_strategy="更换生成器")

    def test_failure_replay_rejects_changed_cases_and_tampered_history(self):
        import assessment
        path = self.failed_assessment()
        child = self.out.parent / "retry"
        options = dict(from_assessment=path, recovery_strategy="校正退款入参")
        cases = self.base / "docs/cases.json"
        put(cases, [dict(self.cases[0], expected=dict(logic=-1)), *self.cases[1:]])
        with self.assertRaises(ValueError):
            x2x.execute(self.config, child, **options)
        put(cases, self.cases)
        put(self.out / "attempt-01/gaps.json", [])
        self.assertEqual(assessment.run(self.out)["recovery"]["status"], "INVALID")
        with self.assertRaises(ValueError):
            x2x.execute(self.config, child, **options)
        self.assertFalse(child.exists())

    def test_blocked_target_after_freeze_restarts_with_original_source(self):
        import assessment
        self.preserved_consumer()
        hook = self.base / "target_hook.cjs"
        original = hook.read_text()
        hook.write_text("throw Error('runtime unavailable');")
        result = self.execute()
        self.assertEqual(result["status"], "BLOCKED")
        parent = assessment.run(self.out)
        self.assertEqual(parent["recovery"]["status"], "AVAILABLE")
        path = self.out.parent / "interrupted.json"
        put(path, parent)
        hook.write_text(original)
        child = self.out.parent / "recovered"
        result = x2x.execute(self.config, child, from_assessment=path, recovery_strategy="修复执行环境后重新构建")
        self.assertEqual(result["status"], "PASS", result)
        self.assertEqual(assessment.run(child)["projectDelivery"]["status"], "READY")

    def audited_failure(self, category):
        import assessment
        self.preserved_consumer()
        self.cfg["maxAttempts"] = 5
        hook = self.base / "audit.py"
        original = hook.read_text()
        hook.write_text(original.replace("findings = []", "findings = [dict(id='CASE-1', "
            f"reason='boundary needs review', category='{category}')]"))
        result = self.execute()
        self.assertIn(result["status"], ("NEEDS_REPLAN", "BLOCKED"))
        self.assertEqual(len(result["auditFindings"]), 1)
        hook.write_text(original)
        path = self.out.parent / "failed-audit.json"
        put(path, assessment.run(self.out))
        return path

    def test_audit_obligations_survive_interruption_and_require_fresh_closure(self):
        import assessment
        path = self.audited_failure("SOURCE")
        first = self.out.parent / "interrupted"
        result = x2x.execute(self.config, first, from_assessment=path, recovery_strategy="重新采集边界样本")
        self.assertEqual(result["status"], "BLOCKED", result)
        self.assertIn("resolvedFindings", result["reason"])
        issue, = result["auditFindings"].values()
        self.assertEqual(issue["status"], "OPEN")
        self.assertEqual(get(first / "attempt-01/audit/request.json")["openFindings"][0]["id"], issue["id"])
        report = assessment.run(first)
        self.assertEqual(report["recovery"]["pending"][0]["route"], "COLLECT_SOURCE")
        self.assertEqual(report["recovery"]["remaining"], 2)
        put(path, report)
        hook = self.base / "audit.py"
        hook.write_text(hook.read_text().replace('dict(ok=True,reviewed=', '''
dict(ok=True, resolvedFindings=[dict(id=item["id"], status="PASS", cause="missing source replay",
    repair="replayed original boundaries", repairedBy="collector", evidence="checked all input boundaries")
    for item in req["openFindings"]], reviewed='''))
        final = self.out.parent / "closed"
        result = x2x.execute(self.config, final, from_assessment=path, recovery_strategy="补齐源端复测与独立复审")
        self.assertEqual(result["status"], "PASS", result)
        self.assertEqual(result["auditFindings"][issue["id"]]["status"], "CLOSED")
        self.assertEqual(assessment.run(final)["projectDelivery"]["status"], "READY")

    def test_scope_rejection_cannot_be_cleared_by_same_scope_retry(self):
        path = self.audited_failure("SCOPE")
        self.assertEqual(get(path)["recovery"]["status"], "REPLAN")
        with self.assertRaisesRegex(ValueError, "no eligible"):
            x2x.execute(self.config, self.out.parent / "retry", from_assessment=path, recovery_strategy="重跑")

    def test_test_rejection_requires_strengthening_the_audited_case(self):
        path = self.audited_failure("TEST")
        with self.assertRaisesRegex(ValueError, "strengthen audited test"):
            x2x.execute(self.config, self.out.parent / "retry", from_assessment=path, recovery_strategy="只更换描述")
        self.assertFalse((self.out / "recovery-use.json").exists())

    def test_recovery_seals_generated_target_before_allowing_another_run(self):
        import assessment
        path = self.failed_assessment()
        unexpected = self.out / "source/extra.py"
        unexpected.write_text("extra = True")
        self.assertEqual(assessment.run(self.out)["recovery"]["status"], "INVALID")
        unexpected.unlink()
        result = get(self.out / "result.json")
        put(self.out / "result.json", dict(result, runRoot="unrelated"))
        self.assertEqual(assessment.run(self.out)["recovery"]["status"], "INVALID")
        put(self.out / "result.json", result)
        self.assertEqual(assessment.run(self.out)["recovery"]["status"], "AVAILABLE")
        (self.out / "target/price.js").write_text("exports.returnAmount = x => x;")
        self.assertEqual(assessment.run(self.out)["recovery"]["status"], "INVALID")
        with self.assertRaises(ValueError):
            x2x.execute(self.config, self.out.parent / "retry", from_assessment=path, recovery_strategy="重建目标")

    def test_recovery_preserves_pending_semantics_when_a_later_attempt_is_interrupted(self):
        import assessment
        self.cfg["maxAttempts"] = 5
        path = self.failed_assessment()
        (self.base / "target_hook.cjs").write_text("throw Error('runtime unavailable');")
        child = self.out.parent / "interrupted"
        result = x2x.execute(self.config, child, from_assessment=path, recovery_strategy="修正退款逻辑")
        self.assertEqual(result["status"], "BLOCKED")
        report = assessment.run(child)
        self.assertEqual(report["recovery"]["pending"], get(path)["recovery"]["pending"])
        self.assertEqual(report["recovery"]["consumed"], 3)
        self.assertEqual(get(child / "attempt-01/generate/request.json")["gaps"][0]["channel"], "fact:refund")

    def test_known_call_count_difference_survives_missing_arguments(self):
        self.refund_trace()
        self.check_refund()
        hook = self.base / "target_hook.cjs"
        hook.write_text(hook.read_text().replace("count:1, calls:[{arguments:[value]}]", "count:2"))
        result = self.execute()
        self.assertEqual(result["status"], "NEEDS_REPLAN", result)
        self.assertEqual(result["gaps"][0]["remediation"], "REPAIR_BEHAVIOR")
        feedback = result["requiredEvaluation"]["rows"][0]["CASE-1"]
        self.assertEqual(feedback["differences"], [])
        self.assertIn("fact:refund", feedback["repairChannels"])

    def test_unrelated_bad_trace_cannot_hide_an_independent_argument_difference(self):
        self.refund_trace()
        self.check_refund("value - 1")
        hook = self.base / "target_hook.cjs"
        hook.write_text(hook.read_text().replace("api.returnAmount(req.case.input.subtotal)",
            "api.returnAmount(req.case.input.subtotal+1)").replace("hits:{refund:hits}", "hits:{bad:[],refund:hits}"))
        result = self.execute()
        self.assertEqual(result["status"], "NEEDS_REPLAN", result)
        self.assertEqual(result["gaps"][0]["channel"], "fact:refund")

    def test_branch_coordinate_must_be_in_the_pinned_source_line(self):
        self.branch_witness()
        self.plan["sourceConditions"][0]["column"] = 999
        put(self.config, self.cfg)
        with self.assertRaisesRegex(ValueError, "branch column"):
            x2x.preview_plan(self.config, None)

    def test_nested_branch_needs_parent_and_inner_outcomes_before_delivery(self):
        import runpy
        source = self.base / "source/price.py"
        source.write_text("def payable(subtotal, coupon, shipping):\n"
            "    return max(0, subtotal - coupon) + ((0 if shipping == 60 else shipping) if coupon > 2000 else shipping)\n")
        self.preserved_consumer()
        generator = self.base / "generate.py"
        generator.write_text(generator.read_text().replace("    if isinstance(n, ast.Constant)",
            "    if isinstance(n, ast.IfExp): return emit(n.orelse)\n    if isinstance(n, ast.Constant)"))
        put(self.config, self.cfg)
        risks = x2x.preview_plan(self.config, None)["riskScenarios"]
        hit = next(r for r in risks if r["input"]["coupon"] > 2000 and r["input"]["shipping"] == 60)
        self.assertEqual([v["outcome"] for v in hit["branches"].values()], [True, True])
        fn = runpy.run_path(str(source))["payable"]
        self.cases.append(dict(self.cases[0], id="nested", input=hit["input"], expected=dict(logic=fn(**hit["input"]))))
        self.ids.append("nested")
        self.plan["target"]["decisions"]["nested"] = self.plan["target"]["decisions"][self.ids[0]]
        put(self.base / "docs/cases.json", self.cases)
        result = self.execute()
        self.assertEqual(result["status"], "NEEDS_REPLAN", result)
        gap = next(g for g in result["gaps"] if g["id"] == "nested")
        self.assertEqual(gap["actual"] - gap["expected"], 60)

    def stateful_refund(self, observe=False, update=False):
        self.refund_trace()
        src = self.base / "source/price.py"
        src.write_text(src.read_text().replace("def refund(amount): return amount",
            'def refund(amount):\n    refund.balance = getattr(refund, "balance", 0) + amount\n    return amount'))
        file = self.base / "source-facts.json"
        facts = get(file)
        for row in facts["facts"]:
            row["sha256"] = sha(src)
        put(file, facts)
        self.cfg["sourceCoverage"]["inventories"][0]["sha256"] = sha(file)
        self.check_refund("(exports.returnAmount.balance = value, value)" if update else "value")
        if observe:
            source = self.base / "source_hook.py"
            source.write_text(source.read_text().replace("    sys.setprofile(None)",
                "    sys.setprofile(None)\n    hits[0][1]['effects']={'balance':module['refund'].balance}"))
            target = self.base / "target_hook.cjs"
            target.write_text(target.read_text().replace("arguments:[value]",
                "arguments:[value],effects:{balance:api.returnAmount.balance ?? null}"))

    def test_equal_refund_results_do_not_certify_a_missing_state_probe(self):
        import assessment
        self.stateful_refund()
        put(self.config, self.cfg)
        checks = x2x.preview_plan(self.config, None)["effectChecks"][self.ids[0]]
        self.assertEqual([(r["key"], r["line"], r["factRef"]) for r in checks], [("balance", 5, "refund")])
        self.assertEqual(self.execute()["status"], "PASS")
        report = assessment.run(self.out)
        self.assertEqual(report["projectDelivery"]["status"], "REVIEW")
        self.assertIn("effect-coverage", report["projectDelivery"]["reasons"])
        self.assertEqual(report["iteration"]["pendingEffects"][0]["key"], "balance")
        self.assertEqual(report["scope"]["behaviorCoverage"][0]["status"], "MISSING")

    def test_unmeasured_second_effect_keeps_only_that_field_pending(self):
        import assessment
        self.stateful_refund(observe=True, update=True)
        self.plan["sourceEffects"] = [dict(caseId=self.ids[0], file="price.py", line=5,
            sha256=sha(self.base / "source/price.py"), key="posted", kind="event", factRef="refund",
            evidence="复核业务记账事件")]
        self.assertEqual(self.execute()["status"], "PASS")
        report = assessment.run(self.out)
        self.assertEqual(report["projectDelivery"]["status"], "REVIEW")
        rows = report["scope"]["effectCoverage"]
        self.assertEqual({r["key"]:r["status"] for r in rows}, {"balance":"VERIFIED", "posted":"MISSING"})
        self.assertEqual([r["key"] for r in report["iteration"]["pendingEffects"]], ["posted"])

    def test_observed_missing_write_requires_implementation_repair(self):
        self.stateful_refund(observe=True)
        result = self.execute()
        self.assertEqual(result["status"], "NEEDS_REPLAN", result)
        self.assertEqual(result["gaps"][0]["remediation"], "REPAIR_BEHAVIOR")

    def test_equal_measured_state_can_close_the_effect(self):
        import assessment
        self.stateful_refund(observe=True, update=True)
        self.assertEqual(self.execute()["status"], "PASS")
        report = assessment.run(self.out)
        self.assertEqual(report["projectDelivery"]["status"], "READY", report["projectDelivery"])
        self.assertEqual(report["scope"]["effectCoverage"][0]["status"], "VERIFIED")

    def test_reviewed_effect_uses_a_bound_channel_and_survives_iteration(self):
        import assessment
        self.preserved_consumer()
        check = dict(caseId=self.ids[0], file="price.py", line=2, sha256=sha(self.base / "source/price.py"),
                     key="tax", kind="event", evidence="运行时分析确认金额事件需要核对")
        self.plan["sourceEffects"] = [check]
        self.assertEqual(self.execute()["status"], "PASS")
        report = assessment.run(self.out)
        self.assertEqual(report["iteration"]["pendingEffects"][0]["channel"], "effect:tax")
        path = self.out.parent / "report.json"
        put(path, report)
        self.plan.pop("sourceEffects")
        other = self.base / "other.json"
        put(other, self.cfg)
        with self.assertRaisesRegex(ValueError, "lost required"):
            x2x.execute(other, self.out.parent / "child", from_assessment=path)
        for change in (dict(sha256="b"*64), dict(line=0), dict(factRef="unrelated")):
            self.plan["sourceEffects"] = [dict(check, **change)]
            put(other, self.cfg)
            with self.assertRaises(ValueError):
                x2x.preview_plan(other, None)

    def test_entry_effect_replays_actual_state_on_both_sides(self):
        import assessment
        self.preserved_consumer()
        self.plan["sourceEffects"] = [dict(caseId=self.ids[0], file="price.py", line=2,
            sha256=sha(self.base / "source/price.py"), key="posted", kind="event",
            evidence="核对输出事件是否触发")]
        for side in ("source", "target"):
            self.cfg[side]["capabilities"].append("effect:posted")
        self.cases[0]["channels"].append("effect:posted")
        put(self.base / "docs/cases.json", self.cases)
        source = self.base / "source_hook.py"
        source.write_text(source.read_text().replace("fn(**args)", "post(fn(**args))").replace(
            "        c = req", """        events = []
        def post(value):
            events.append(value)
            return value
        c = req""").replace("print(json.dumps(out))", """
if stage == "observe" and "effect:posted" in c["channels"]:
    out["observations"]["effect:posted"] = events
print(json.dumps(out))"""))
        target = self.base / "target_hook.cjs"
        target.write_text("const events = []; function post(v) { events.push(v); return v; }" +
            target.read_text().replace("payable(...args)", "post(payable(...args))").replace(
            "console.log(JSON.stringify(out));", """
if (stage === 'observe' && req.case.channels.includes('effect:posted'))
  out.observations['effect:posted'] = events;
console.log(JSON.stringify(out));"""))
        result = self.execute()
        self.assertEqual(result["status"], "PASS", result)
        row, = assessment.run(self.out)["scope"]["effectCoverage"]
        self.assertEqual((row["channel"], row["status"]), ("effect:posted", "VERIFIED"))

    def review_after_failure(self, limit):
        import assessment
        self.cfg["maxAttempts"] = limit
        self.refund_trace()
        self.check_refund("value - 1")
        hook = self.base / "target_hook.cjs"
        content = hook.read_text().replace("api.returnAmount(req.case.input.subtotal)",
                                          "api.returnAmount(req.case.input.subtotal+1)")
        hook.write_text(content)
        first = self.execute()
        self.assertEqual(first["status"], "NEEDS_REPLAN")
        report = self.out.parent / "failure.json"
        put(report, assessment.run(self.out))
        hook.write_text(content.replace("if (hits.length)", "if (false)"))
        child = self.out.parent / "missing"
        result = x2x.execute(self.config, child, from_assessment=report, recovery_strategy="恢复调用记录")
        self.assertEqual(result["status"], "PASS", result)
        status = assessment.run(child)
        self.assertEqual(status["projectDelivery"]["status"], "REVIEW")
        self.assertEqual(status["repairBudget"]["consumed"], 3)
        self.assertEqual(status["repairBudget"]["remaining"], limit - 3)
        put(report, status)
        (self.base / "instrumented.cjs").write_text(content)
        self.cfg["plugins"]["target.observe"] = ["node", "{base}/instrumented.cjs"]
        updated = self.base / "updated.json"
        put(updated, self.cfg)
        return report, updated

    def test_new_execution_can_retire_repair_after_review(self):
        import assessment
        path, profile = self.review_after_failure(4)
        hook = self.base / "instrumented.cjs"
        hook.write_text(hook.read_text().replace("req.case.input.subtotal+1", "req.case.input.subtotal"))
        generator = self.base / "generate.py"
        fixed = self.base / "corrected.py"
        fixed.write_text(generator.read_text().replace("value => value - 1", "value => value"))
        config = get(profile)
        config["plugins"]["generate"] = ["python3", "{base}/corrected.py"]
        put(profile, config)
        child = self.out.parent / "fixed"
        result = x2x.execute(profile, child, from_assessment=path)
        self.assertEqual(result["status"], "PASS", result)
        report = assessment.run(child)
        self.assertNotIn("repairBudget", report)
        self.assertEqual(report["scope"]["behaviorCoverage"][0]["status"], "VERIFIED")
        self.assertEqual(report["projectDelivery"]["status"], "READY", report["projectDelivery"])

    def test_review_does_not_reset_exhausted_repair_budget(self):
        path, profile = self.review_after_failure(3)
        self.assertNotIn("iteration", get(path))
        with self.assertRaisesRegex(ValueError, "no eligible"):
            x2x.execute(profile, self.out.parent / "fresh", from_assessment=path)

    def test_review_then_interruption_keeps_call_budget_and_strategy(self):
        import assessment
        path, profile = self.review_after_failure(5)
        config = get(profile)
        (self.base / "unavailable.cjs").write_text("process.exit(1)")
        config["plugins"]["target.observe"] = ["node", "{base}/unavailable.cjs"]
        bad = self.base / "broken.json"
        put(bad, config)
        child = self.out.parent / "broken"
        result = x2x.execute(bad, child, from_assessment=path)
        self.assertEqual(result["status"], "BLOCKED")
        report = assessment.run(child)
        recovery = report["recovery"]
        self.assertEqual((recovery["consumed"], recovery["remaining"]), (4, 1))
        self.assertEqual(recovery["pending"], get(path)["repairBudget"]["pending"])
        put(path, report)
        with self.assertRaisesRegex(ValueError, "repeated strategy"):
            x2x.execute(profile, self.out.parent / "repeat", from_assessment=path, recovery_strategy="恢复调用记录")
        last = self.out.parent / "last"
        result = x2x.execute(profile, last, from_assessment=path, recovery_strategy="对照源端实参复查")
        self.assertEqual((result["status"], result["attempts"]), ("NEEDS_REPLAN", 1))
        self.assertEqual(assessment.run(last)["recovery"]["status"], "EXHAUSTED")

    def test_stale_delivery_does_not_reopen_an_exhausted_repair(self):
        import assessment
        path, profile = self.review_after_failure(3)
        parent = self.out.parent / "missing"
        (parent / "target/price.js").write_text("changed")
        report = assessment.run(parent)
        self.assertEqual(report["evidenceStatus"], "STALE")
        self.assertNotIn("iteration", report)
        self.assertNotIn("repairBudget", report)
        put(path, report)
        with self.assertRaisesRegex(ValueError, "no eligible"):
            x2x.execute(profile, self.out.parent / "stale", from_assessment=path)

    def test_reappearing_difference_keeps_original_budget_and_history(self):
        import assessment
        path, profile = self.review_after_failure(4)
        child = self.out.parent / "again"
        result = x2x.execute(profile, child, from_assessment=path)
        self.assertEqual((result["status"], result["attempts"]), ("NEEDS_REPLAN", 1))
        recovery = assessment.run(child)["recovery"]
        self.assertEqual((recovery["consumed"], recovery["status"]), (4, "EXHAUSTED"))
        with self.assertRaises(ValueError):
            x2x.execute(profile, self.out.parent / "fork", from_assessment=path)
