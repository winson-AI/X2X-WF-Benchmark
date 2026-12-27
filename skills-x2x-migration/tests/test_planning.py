"""双端迁移规划、知识引用和人工资料冲突的离线检查。"""
from copy import deepcopy
import json
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest

from test_detached import get, put, sha

SCRIPTS = Path(__file__).resolve().parents[1] / "x2x-migration/x2x-migration-orchestrator/scripts"
sys.path.insert(0, str(SCRIPTS))
import governance as gov
import migration_planning as planning


class Planning(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.work = Path(tmp.name).resolve()
        self.base = self.work / "project"
        self.profile = self.base / "profile.json"
        self.src = self.base / "before"
        self.dst = self.base / "after"
        self.src.mkdir(parents=True)
        self.dst.mkdir()
        self.source = self.src / "rules.dsl"
        self.source.write_text("adjust amount\n")
        self.case = dict(id="zero", anchor=dict(file="rules.dsl", symbol="adjust"),
                         input={"amount": 0}, expected={"logic": 0})
        self.req = dict(id="total", text="金额保持原值", cases=[self.case])
        self.options = dict(target=dict(bootstrap="按宿主规范建立业务模块"), requirements=[self.req])
        self.cfg = dict(source=dict(root="before", framework="rules"),
                        target=dict(root="after", framework="runtime"), planning=self.options)

    def evidence(self, rows):
        put(self.base / "proof.json", dict(assertions=rows))
        self.cfg["inputs"] = [dict(kind="reference", path="proof.json")]

    def build(self, pins=None):
        return planning.build(deepcopy(self.cfg), self.base, {} if pins is None else pins)

    def cli(self, *args, code=0):
        put(self.profile, self.cfg)
        proc = subprocess.run([sys.executable, "-B", str(SCRIPTS / "x2x.py"), "plan",
                               str(self.profile), *args], cwd=self.work, capture_output=True,
                              text=True, timeout=20)
        self.assertEqual(proc.returncode, code, proc.stderr or proc.stdout[:500])
        return proc

    def web(self):
        self.options.pop("requirements")
        (self.src / "start.html").write_text('<button id="submit" onclick="run()">确认</button>')
        self.cfg["sourceCoverage"] = dict(files=["start.html"], extractor="web")

    def test_discovery_round_trip_to_a_case_with_independent_expectation(self):
        self.web()
        self.cfg["policy"] = dict(requiredChannels=["resources"])
        out = self.work / "design"
        preview = json.loads(self.cli("--out", out, code=2).stdout)
        self.assertEqual(preview["status"], "REVIEW")
        draft, = get(out / "cases.json")
        self.assertEqual(preview["drafts"], [draft])
        self.assertEqual(preview["cases"], [])
        self.assertEqual(draft["expected"], {})
        self.assertIn("resources", draft["channels"])
        self.assertEqual(preview["trace"][draft["id"]]["origins"], ["source"])
        self.assertEqual(get(out / "test-design.json"), dict(cases=[draft], status="DRAFT"))
        self.assertFalse((out / "freeze.json").exists())
        self.assertFalse((out / "result.json").exists())
        case = dict(id=draft["id"], factRefs=draft["factRefs"], input={"order": "A"},
                    expected={"logic": "received"}, assertionBasis={
                        "expected:logic": {"kind": "test", "ref": "proof.json#order-accepted"}})
        self.options["requirements"] = [dict(id="R", text="确认订单", cases=[case])]
        self.evidence([dict(id="order-accepted", caseId=case["id"], kind="test", field="expected:logic",
                            value="received", evidence="order fixture")])
        ready = json.loads(self.cli().stdout)
        self.assertEqual(ready["status"], "PLANNED")
        self.assertEqual(ready["drafts"], [])
        filled, = ready["cases"]
        for field in ("id", "actions", "anchor", "channels", "factRefs"):
            self.assertEqual(filled[field], draft[field])
        self.assertEqual(filled["expected"], case["expected"])
        self.assertEqual(ready["trace"][case["id"]]["caseSha256"], gov.digest(filled))
        self.assertEqual(ready["trace"][case["id"]]["requirementId"], "R")
        self.assertEqual(list(self.dst.iterdir()), [])

    def test_wrong_action_does_not_discharge_an_interaction(self):
        self.web()
        draft, = self.build()[0]["drafts"]
        draft["actions"][0]["target"] = "other"
        draft.update(id="invalid", expected={"logic": True})
        self.cfg["scenarios"] = [draft]
        project = self.build()[0]
        self.assertEqual(project["status"], "REVIEW")
        self.assertIn("actionMismatch", {i.get("kind") for i in project["issues"]})
        self.assertEqual(len(project["drafts"]), 1)

    def test_case_only_unknown_source_and_empty_target_offer_reviewable_proposals(self):
        self.cfg["planning"] = {}
        self.cfg["scenarios"] = [dict(self.case, feature="汇总")]
        out = self.work / "review"
        plan = json.loads(self.cli("--out", out, code=2).stdout)
        self.assertEqual(plan["status"], "REVIEW")
        self.assertEqual(plan["sourceScope"]["unverified"], ["rules.dsl"])
        self.assertEqual(plan["target"]["bootstrapDraft"]["features"], ["汇总"])
        self.assertNotIn("bootstrap", plan["target"])
        self.assertIn("汇总", plan["requirements"][0]["candidate"])
        self.assertNotIn("requirement", plan["cases"][0])
        self.assertIn("待确认建项步骤", (out / "openspec/changes/migration/design.md").read_text())

    def test_draft_without_input_never_becomes_an_executable_null_sample(self):
        self.web()
        draft, = self.build()[0]["drafts"]
        draft["expected"] = {"logic": "received"}
        self.cfg["scenarios"] = [draft]
        project = self.build()[0]
        self.assertEqual(project["status"], "REVIEW")
        self.assertEqual(project["issues"][0]["fields"], ["input"])
        draft["input"] = None
        self.assertEqual(self.build()[0]["status"], "PLANNED")

    def test_wrong_action_on_original_draft_id_retains_the_uncovered_fact(self):
        self.web()
        draft, = self.build()[0]["drafts"]
        draft.update(input={}, expected={"logic": True})
        draft["actions"][0]["type"] = "wrong"
        self.cfg["scenarios"] = [draft]
        project, cases, _, _ = self.build()
        self.assertEqual(project["status"], "REVIEW")
        self.assertEqual([c["id"] for c in cases + project["drafts"]], [draft["id"]])
        self.assertTrue({"actionMismatch", "unassigned"}.issubset(
            {issue.get("kind") for issue in project["issues"]}))

    def test_external_entry_scope_can_be_extended_and_covered_by_new_cases(self):
        self.source.write_text("adjust amount\nrefund amount\n")
        stamp = sha(self.source)
        fact = dict(id="adjust", kind="rule", file=self.source.name, line=1,
                    symbol="adjust", sha256=stamp, required=True)
        doc = self.base / "facts.json"
        put(doc, dict(facts=[fact]))
        self.cfg["sourceCoverage"] = dict(files=[self.source.name],
                                          inventories=[dict(path=doc.name, sha256=sha(doc))])
        self.case["factRefs"] = ["adjust"]
        self.options["sourceEntries"] = {self.source.name: dict(sha256=stamp, symbols=dict(adjust=1, refund=2),
                                                               evidence="public rules from project parser")}
        project = self.build()[0]
        self.assertEqual(project["unmappedEntries"], [dict(file=self.source.name, symbol="refund", line=2)])
        self.req["cases"].append(dict(id="refund", anchor=dict(file=self.source.name, symbol="refund"),
                                      input={"amount": 10}, expected=dict(logic=10)))
        self.assertEqual(self.build()[0]["unmappedEntries"], [])
        self.options["sourceEntries"][self.source.name]["sha256"] = "0"*64
        with self.assertRaisesRegex(ValueError, "entry inventory"):
            self.build()

    def test_multiple_interactions_keep_all_ui_obligations(self):
        self.web()
        (self.src / "start.html").write_text('<button id="a" onclick="go()">A</button>'
                                             '<button id="b" onclick="save()">B</button>')
        first, second = self.build()[0]["drafts"]
        case = dict(first, input={}, expected={"logic": "saved"},
                    actions=first["actions"] + second["actions"],
                    factRefs=first["factRefs"] + second["factRefs"])
        del case["ui"], case["channels"]
        self.cfg["scenarios"] = [case]
        project, cases, _, _ = self.build()
        self.assertEqual(project["status"], "PLANNED")
        self.assertTrue(cases[0]["ui"])
        self.assertIn("after", cases[0]["channels"])
        steps = project["checkpointPlan"][case["id"]]
        self.assertEqual([s["factRef"] for s in steps], case["factRefs"])
        self.assertEqual(steps[0]["missing"]["UI"], "visualChecks.frames")
        self.assertNotIn("UI", steps[1]["missing"])
        case.update(ui=False, channels=["logic"])
        project, cases, _, _ = self.build()
        self.assertEqual(project["status"], "REVIEW")
        self.assertIn("interaction-requires-ui", {issue["reason"] for issue in project["issues"]})
        self.assertIn("screenshot", {issue.get("field") for issue in project["issues"]})

    def test_fact_cannot_be_claimed_without_a_source_inventory(self):
        self.case["factRefs"] = ["external"]
        with self.assertRaisesRegex(ValueError, "sourceCoverage"):
            self.build()

    def test_no_requirements_no_facts_cannot_produce_empty_success(self):
        self.cfg.pop("planning")
        preview = json.loads(self.cli(code=2).stdout)
        self.assertEqual(preview["status"], "REVIEW")
        self.assertIn("no-cases", {i.get("reason") for i in preview["issues"]})
        self.assertEqual(preview["slices"], [])

    def test_non_ui_project_requires_no_commands_and_never_runs_plugins(self):
        output = self.work / "draft"
        marker = self.work / "executed"
        cmd = [sys.executable, "-c", f"open({str(marker)!r}, 'w').close()"]
        self.cfg["plugins"] = {"source.analyze": cmd, "generate": cmd}
        self.cfg["routing"] = dict(allowNetwork=True, providers=[
            dict(id="vendor", kind="wiki", command=cmd)])
        project = json.loads(self.cli("--out", output).stdout)
        self.assertEqual(project["status"], "PLANNED")
        self.assertFalse(marker.exists())
        case, = project["cases"]
        self.assertEqual(case["channels"], ["logic"])
        self.assertEqual(case["actions"], [])
        self.assertEqual(case["expected"], {"logic": 0})
        self.assertEqual(project["target"]["decisions"]["zero"]["strategy"], "BOOTSTRAP")
        specs = output / "openspec/changes/migration"
        self.assertIn("金额保持原值", (specs / "specs/migration/spec.md").read_text())
        self.assertIn(project["slices"][0]["id"], (specs / "design.md").read_text())
        self.assertEqual(get(output / "planning.json")["trace"], project["trace"])
        self.assertNotIn("source", get(output / "test-design.json"))
        self.assertEqual(list(self.dst.iterdir()), [])

    def test_output_cannot_replace_a_project_or_existing_draft(self):
        for folder in (self.src, self.dst, self.base):
            self.assertIn("outside", self.cli("--out", folder / "draft", code=2).stderr)
            self.assertFalse((folder / "draft").exists())
        out = self.work / "existing"
        put(out / "cases.json", ["kept"])
        self.cli("--out", out, code=2)
        self.assertEqual(get(out / "cases.json"), ["kept"])

    def test_inputs_and_requirement_cases_merge_by_id_and_keep_all_origins(self):
        self.options.pop("requirements")
        second = dict(self.case, id="credit", input={"amount": 15}, expected={"logic": 15})
        self.cfg["scenarios"] = [dict(id="zero", feature="total"), dict(id="credit", feature="total")]
        put(self.base / "test.json", [self.case])
        put(self.base / "req.json", [dict(self.req, cases=["zero", second])])
        self.cfg["inputs"] = [dict(kind="requirements", path="req.json", id="spec"),
                              dict(kind="cases", path="test.json", id="tests")]
        project, cases, _, _ = self.build()
        self.assertEqual(project["status"], "PLANNED")
        requirement, = project["requirements"]
        self.assertEqual(requirement["origin"], "spec")
        self.assertEqual(requirement["caseIds"], ["zero", "credit"])
        self.assertEqual(project["trace"]["zero"]["origins"], ["scenarios", "cases:tests"])
        self.assertEqual(project["trace"]["credit"]["origins"], ["scenarios", "requirement:total"])
        self.assertEqual([c["expected"]["logic"] for c in cases], [0, 15])
        self.assertEqual(project["slices"][0]["caseIds"], ["credit", "zero"])

    def test_project_knowledge_and_routed_knowledge_are_distinct_and_pinned(self):
        doc, rule = self.base / "intent.md", self.base / "syntax.md"
        doc.write_text("金额按原值显示。")
        rule.write_text("使用宿主定点类型。")
        self.cfg["inputs"] = [dict(kind="prd", path=doc.name, id="intent")]
        self.cfg["knowledge"] = [dict(path=rule.name, id="syntax")]
        self.req.update(knowledgeRefs=["syntax", "shared:contract"], documentRefs=["intent"])
        pinned = {}
        project, _, route, _ = self.build(pinned)
        self.assertEqual(project["status"], "PLANNED")
        contract = next(d for d in route["documents"] if d["side"] == "shared" and d["id"] == "contract")
        self.assertEqual(project["requirements"][0]["knowledge"],
                         {"syntax": sha(rule), "shared:contract": contract["sha256"]})
        self.assertEqual(project["documents"]["intent"]["sha256"], sha(doc))
        for file in (doc, rule, self.source):
            self.assertEqual(pinned[str(file)], sha(file))
        self.assertEqual(self.build(pinned)[0], project)
        rule.write_text("新规则")
        with self.assertRaisesRegex(ValueError, "planning input changed"):
            self.build(pinned)

    def test_priorities_do_not_hide_conflicts_or_conflate_zero_and_false(self):
        self.cfg["scenarios"] = [dict(id="zero", expected={"logic": False})]
        project, cases, _, _ = self.build()
        self.assertEqual(project["status"], "REVIEW")
        conflict, = project["issues"]
        self.assertEqual(conflict["reason"], "prior-conflict")
        self.assertEqual(conflict["field"], "expected")
        self.assertEqual(conflict["sources"], ["scenarios", "requirement:total"])
        self.assertEqual(conflict["key"], "logic")
        self.assertEqual(conflict["valueDigests"], {"scenarios": gov.digest(False),
                                                    "requirement:total": gov.digest(0)})
        self.assertEqual(cases[0]["expected"], {"logic": 0})
        self.assertEqual(planning.blocker(self.cfg, project)["status"], "BLOCKED")
        self.cfg["onConflict"] = "ask"
        self.assertEqual(planning.blocker(self.cfg, project)["status"], "NEEDS_DECISION")

    def test_assertions_require_matching_pinned_evidence(self):
        assertion = dict(kind="decision", ref="proof.json#zero")
        self.case["assertionBasis"] = {"expected:logic": assertion}
        row = dict(id="zero", kind="decision", caseId="zero", field="expected:logic",
                   value=0, status="approved", evidence="confirmed by business owner")
        for rows in ([dict(row, value=False)], [dict(row, status="pending")], [row, row],
                     [dict(row, field="expected:api")], [dict(row, caseId="other")],
                     [dict(row, evidence="PASS")], [dict(row, kind="test")]):
            with self.subTest(rows=rows):
                self.evidence(rows)
                self.assertIn("unresolved-assertion", {g["reason"] for g in self.build()[0]["issues"]})
        self.evidence([row])
        pins = {}
        trace = self.build(pins)[0]["trace"]["zero"]
        self.assertEqual(trace["assertions"]["expected:logic"]["sha256"], pins[str(self.base / "proof.json")])
        assertion.update(kind="source", ref="rules.dsl#just")
        self.assertEqual(self.build()[0]["status"], "REVIEW")
        assertion["ref"] = "rules.dsl#adjust"
        self.assertEqual(self.build()[0]["status"], "PLANNED")

    def test_skipped_test_is_not_independent_evidence(self):
        self.case["assertionBasis"] = {"expected:logic": dict(kind="test", ref="proof.json#case")}
        row = dict(id="case", kind="test", caseId="zero", field="expected:logic",
                   value=0, evidence="test report")
        for flags in (dict(executed=False), dict(skipped=True), dict(status="FAILED")):
            with self.subTest(flags=flags):
                self.evidence([dict(row, **flags)])
                self.assertEqual(self.build()[0]["issues"][0]["reason"], "unresolved-assertion")

    def test_source_anchor_must_not_be_a_fragment_of_another_name(self):
        self.case["anchor"]["symbol"] = "just"
        self.assertEqual(self.build()[0]["issues"][0]["reason"], "missing-source-symbol")
        self.source.write_text("just(amount)")
        self.assertEqual(self.build()[0]["status"], "PLANNED")

    def test_source_run_basis_must_refer_to_this_inventory_and_sample(self):
        self.case["assertionBasis"] = {"expected:logic": dict(kind="source-run", ref="proof.json#run")}
        row = dict(id="run", kind="source-run", caseId="zero", field="expected:logic", value=0,
                   evidence="observed source response", executed=True,
                   sourceSha256=gov.digest({"rules.dsl": sha(self.source)}),
                   inputSha256=gov.digest(self.case["input"]), actionsSha256=gov.digest([]))
        self.evidence([row])
        self.assertEqual(self.build()[0]["status"], "PLANNED")
        for field in ("sourceSha256", "inputSha256", "actionsSha256", "executed"):
            self.evidence([dict(row, **{field: False})])
            self.assertEqual(self.build()[0]["status"], "REVIEW")

    def test_complementary_assertions_merge_without_coercing_nested_payloads(self):
        api = {"amount": 0, "status": "ok"}
        self.evidence([dict(id="response", kind="test", caseId="zero", field="expected:api",
                            value=api, evidence="response fixture"),
                       dict(id="intent", kind="decision", caseId="zero", field="expected:logic",
                            value=0, status="approved", evidence="confirmed amount")])
        self.cfg["scenarios"] = [dict(id="zero", expected={"api": api}, assertionBasis={
            "expected:api": dict(kind="test", ref="proof.json#response")})]
        self.case.update(assertionBasis={"expected:logic": dict(kind="decision", ref="proof.json#intent")})
        project, cases, _, _ = self.build()
        self.assertEqual(project["status"], "PLANNED")
        self.assertEqual(cases[0]["expected"], {"logic": 0, "api": api})
        self.assertEqual(set(cases[0]["assertionBasis"]), {"expected:logic", "expected:api"})
        self.assertCountEqual(cases[0]["channels"], ["logic", "api"])
        self.case["expected"]["api"] = {"amount": 0}
        project = self.build()[0]
        self.assertEqual(project["status"], "REVIEW")
        self.assertEqual(project["issues"][0]["key"], "api")

    def test_conflict_excludes_sources_that_supply_only_unrelated_fields(self):
        self.cfg["scenarios"] = [dict(id="zero", feature="finance")]
        put(self.base / "cases.json", [dict(id="zero", input={"amount": 2})])
        self.cfg["inputs"] = [dict(kind="cases", path="cases.json")]
        conflict, = self.build()[0]["issues"]
        self.assertEqual(conflict["field"], "input")
        self.assertEqual(conflict["sources"], ["cases:cases.json", "requirement:total"])

    def test_requirement_label_conflict_is_explicit(self):
        self.case["requirement"] = "金额翻倍"
        project = self.build()[0]
        self.assertEqual(project["status"], "REVIEW")
        self.assertEqual(project["issues"][0]["field"], "requirement")

    def test_missing_and_unlinked_material_remains_visible(self):
        self.req.update(cases=["missing"], knowledgeRefs=["unknown"], documentRefs=["absent"])
        self.options["requirements"].append(dict(id="unassigned", text="金额不为负"))
        project, cases, _, _ = self.build()
        self.assertEqual(project["status"], "REVIEW")
        self.assertTrue({"unknown-case", "uncovered-requirement", "unknown-document",
                         "unresolved-knowledge"}.issubset({row["reason"] for row in project["issues"]}))
        self.assertEqual(cases + project["drafts"], [])

    def test_ambiguous_knowledge_never_selects_a_rule_silently(self):
        (self.base / "policy.md").write_text("先复核工程范围。")
        self.cfg["knowledge"] = [dict(path="policy.md", id="shared:contract")]
        self.req["knowledgeRefs"] = ["shared:contract"]
        project = self.build()[0]
        self.assertEqual(project["status"], "REVIEW")
        self.assertEqual(project["issues"][0]["reason"], "unresolved-knowledge")
        self.assertNotIn("knowledge", project["requirements"][0])

    def test_pending_provider_cannot_borrow_a_local_rule_with_the_same_name(self):
        (self.base / "rule.md").write_text("金额规则。")
        self.cfg["routing"] = dict(allowNetwork=True, providers=[
            dict(kind="wiki", id="manual", command=["do-not-run"])])
        self.cfg["knowledge"] = [dict(id="shared:manual", path="rule.md")]
        self.req["knowledgeRefs"] = ["shared:manual"]
        project = self.build()[0]
        self.assertEqual(project["status"], "REVIEW")
        self.assertEqual(project["issues"][0]["reason"], "unresolved-knowledge")

    def test_empty_material_cannot_substantiate_a_requirement(self):
        (self.base / "intent.md").touch()
        (self.base / "rules.md").touch()
        self.cfg["inputs"] = [dict(kind="prd", path="intent.md")]
        self.cfg["knowledge"] = [dict(path="rules.md")]
        self.req.update(documentRefs=["intent.md"], knowledgeRefs=["rules.md"])
        project = self.build()[0]
        self.assertEqual(project["status"], "REVIEW")
        self.assertEqual({i["reason"] for i in project["issues"]}, {"empty-document", "unresolved-knowledge"})

    def test_overlapping_projects_are_rejected_before_export(self):
        self.cfg["target"]["root"] = "before"
        with self.assertRaisesRegex(ValueError, "separate project roots"):
            self.build()

    def test_duplicate_or_path_like_manual_id_is_rejected(self):
        for cid in ("../case", "/tmp/case", "invalid id"):
            self.case["id"] = cid
            with self.subTest(case=cid), self.assertRaisesRegex(ValueError, "invalid case ID"):
                self.build()
        self.case["id"] = "trial"
        self.cfg["scenarios"] = [self.case, self.case]
        with self.assertRaisesRegex(ValueError, "duplicate case"):
            self.build()

    def test_no_fallback_to_target_as_oracle_for_incomplete_case(self):
        del self.case["input"], self.case["expected"]
        (self.dst / "target.dsl").write_text("return 42")
        self.options.pop("target")
        project, cases, _, _ = self.build()
        self.assertEqual(project["status"], "REVIEW")
        self.assertEqual(project["issues"][0]["fields"], ["input", "expected.logic"])
        self.assertEqual(cases[0]["expected"], {})

    def test_inferred_assertion_cannot_become_a_planned_oracle(self):
        self.case["assertionBasis"] = {"expected:logic": dict(kind="inferred", ref="estimate")}
        project = self.build()[0]
        self.assertEqual(project["status"], "REVIEW")
        self.assertEqual(project["issues"][0]["reason"], "unverified-assertion")

    def test_unresolved_anchor_and_stale_files(self):
        pins = {}
        self.build(pins)
        self.source.write_text("sum amount")
        with self.assertRaisesRegex(ValueError, "planning input changed"):
            self.build(pins)
        project = self.build()[0]
        self.assertEqual(project["issues"][0]["reason"], "missing-source-symbol")
        self.assertEqual(project["status"], "REVIEW")

    def test_anchor_must_match_declared_line_and_file_digest(self):
        self.source.write_text("first\nadjust amount\n")
        self.case["anchor"].update(line=2, sha256=sha(self.source))
        self.assertEqual(self.build()[0]["status"], "PLANNED")
        self.source.write_text("adjust amount\nsecond\n")
        project = self.build()[0]
        self.assertEqual(project["status"], "REVIEW")
        self.assertEqual({i["reason"] for i in project["issues"]},
                         {"missing-source-symbol", "stale-source-anchor"})
        self.case["anchor"]["line"] = True
        with self.assertRaisesRegex(ValueError, "invalid source anchor line"):
            self.build()

    def test_imported_source_inventory_rejects_duplicate_keys(self):
        self.web()
        inventory = self.base / "inventory.json"
        inventory.write_text('{"facts":[{}],"facts":[]}')
        self.cfg["sourceCoverage"]["inventories"] = [dict(path=inventory.name, sha256=sha(inventory))]
        with self.assertRaisesRegex(ValueError, "duplicate JSON key"):
            self.build()

    def test_requirements_cannot_silently_reassign_cases(self):
        self.options["requirements"].append(dict(id="other", text="金额另计", cases=["zero"]))
        with self.assertRaisesRegex(ValueError, "ambiguous case ownership"):
            self.build()

    def test_stale_or_duplicated_human_input_is_rejected(self):
        doc = self.base / "req.json"
        put(doc, [self.req])
        ref = dict(kind="requirements", path=doc.name, sha256=sha(doc))
        self.cfg["inputs"] = [ref, ref]
        with self.assertRaisesRegex(ValueError, "duplicate inputs"):
            self.build()
        self.cfg["inputs"] = [ref]
        put(doc, [])
        with self.assertRaisesRegex(ValueError, "planning input changed"):
            self.build()

    def test_entry_scope_and_shared_support_are_discovered_without_handwritten_file_list(self):
        self.web()
        nested = self.src / "pages"
        nested.mkdir()
        (nested / "extra.html").write_text('<input id="done" onchange="done()">')
        (nested / "static.html").write_text("<strong>Title</strong>")
        self.cfg["sourceCoverage"] = dict(extractor="web", files=["start.html"],
                                           entries=[dict(directory=".", extensions=[".html"])])
        plan, _, _, report = self.build()
        self.assertEqual(len(plan["drafts"]), 2)
        self.assertEqual(plan["unassignedFiles"], ["pages/static.html"])
        self.assertEqual(report["summary"]["files"], 3)
        (nested / "link.html").symlink_to(self.src / "start.html")
        with self.assertRaisesRegex(ValueError, "symlink"):
            self.build()

    def test_empty_entry_scope_does_not_fall_back_to_a_subset(self):
        self.cfg["sourceCoverage"] = dict(extractor="web",
            entries=[dict(directory=".", extensions=[".html"])])
        with self.assertRaisesRegex(ValueError, "no matching source entries"):
            self.build()
        self.cfg["sourceCoverage"]["entries"][0]["directory"] = ".."
        with self.assertRaisesRegex(ValueError, "unsafe"):
            self.build()

    def test_preselected_channels_cannot_drop_required_measurements(self):
        self.case.update(ui=True, channels=["logic"])
        project = self.build()[0]
        self.assertEqual(project["status"], "REVIEW")
        self.assertEqual({i["field"] for i in project["issues"]},
                         {"tree", "interaction", "components", "screenshot"})

    def test_unknown_business_input_may_not_be_inferred_from_target(self):
        del self.case["anchor"]
        plan = self.build()[0]
        self.assertEqual(plan["status"], "REVIEW")
        self.assertIn("anchor", plan["issues"][0]["fields"])
        self.assertFalse(plan["slices"])
