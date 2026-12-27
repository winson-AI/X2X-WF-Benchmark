"""冻结样本的来源、数据分支与边界提示。"""
from copy import deepcopy
import json
from pathlib import Path
import sys
import tempfile
import unittest

ENTRY = Path(__file__).resolve().parents[1] / "x2x-migration/x2x-migration-orchestrator"
sys.path.insert(0, str(ENTRY / "scripts"))
from governance import digest, sha
from scenario_inputs import suggestions, validate


class ExternalInput(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name).resolve()
        self.file = self.root / "sample.json"
        origin = dict(source="catalog", purpose="render")
        self.record = dict(origin, caseId="free", data={"items": [{"price": 0, "label": "unselected"}]})
        ref = dict(origin, path=self.file.name, fields={"amount": "items.0.price"})
        self.case = dict(id="free", input={"amount": 0}, inputBinding=ref,
                         when={"path": "amount", "op": "eq", "value": 0})
        self.write()

    def write(self, raw=None):
        self.file.write_text(json.dumps(self.record) if raw is None else raw, encoding="utf-8")
        self.case["inputBinding"]["sha256"] = sha(self.file)

    def test_documented_sample(self):
        guide = (ENTRY / "references/scenario-inputs.md").read_text()
        raw, spec = (snippet.split("```")[0] for snippet in guide.split("```json\n")[1:])
        case = json.loads(spec)
        path = self.root / case["inputBinding"]["path"]
        path.parent.mkdir()
        path.write_bytes(raw.encode("utf-8"))
        self.assertEqual(validate(case, self.root)["binding"]["fieldCount"], 2)

    def test_projection_and_redacted_summary(self):
        pins = {}
        original = deepcopy(self.case)
        report = validate(self.case, self.root, pins)
        self.assertEqual(report["inputSha256"], digest({"amount": 0}))
        self.assertEqual(report["binding"]["fieldCount"], 1)
        self.assertEqual(report["conditionCount"], 1)
        self.assertEqual(pins, {str(self.file): sha(self.file)})
        self.assertEqual(self.case, original)
        for secret in ("unselected", "catalog", "items", "render", str(self.root)):
            self.assertNotIn(secret, json.dumps(report))

    def test_wrong_subject_even_with_matching_file_hash(self):
        for key in ("source", "purpose", "caseId"):
            with self.subTest(key=key):
                original = self.record[key]
                self.record[key] = "different"
                self.write()
                with self.assertRaisesRegex(ValueError, "identity"):
                    validate(self.case, self.root)
                self.record[key] = original

    def test_source_build_must_be_bound_on_both_sides(self):
        self.record["sourceBuildSha256"] = "a" * 64
        self.write()
        ref = self.case["inputBinding"]
        with self.assertRaisesRegex(ValueError, "identity"):
            validate(self.case, self.root)
        ref["sourceBuildSha256"] = "a" * 64
        validate(self.case, self.root)
        for stamp in ("b" * 64, "invalid"):
            ref["sourceBuildSha256"] = stamp
            with self.assertRaises(ValueError):
                validate(self.case, self.root)

    def test_recheck_changed_file_even_when_the_projection_matches(self):
        pins = {}
        validate(self.case, self.root, pins)
        raw = self.file.read_text() + "\n"
        self.file.write_text(raw)
        with self.assertRaisesRegex(ValueError, "digest"):
            validate(self.case, self.root)
        self.write(raw)
        with self.assertRaisesRegex(ValueError, "pinned"):
            validate(self.case, self.root, pins)

    def test_file_must_be_local_and_unlinked(self):
        (self.root / "alias").symlink_to(self.file)
        for name in ("../sample.json", str(self.file), "./sample.json", "alias", "absent"):
            self.case["inputBinding"]["path"] = name
            with self.assertRaises(ValueError, msg=name):
                validate(self.case, self.root)

    def test_missing_field_requires_explicit_absence(self):
        self.record["data"]["items"] = [{}]
        self.write()
        self.case["input"] = {}
        del self.case["when"]
        with self.assertRaisesRegex(ValueError, "missing external"):
            validate(self.case, self.root)
        self.case["when"] = dict(path="amount", op="missing")
        validate(self.case, self.root)
        self.record["data"]["items"] = [{"price": None}]
        self.write()
        with self.assertRaisesRegex(ValueError, "projection"):
            validate(self.case, self.root)

    def test_incomplete_or_overbroad_projection(self):
        del self.case["when"]
        for value in ({"amount": False}, {"amount": 0, "extra": True}, {}, {"amount": "0"}):
            with self.assertRaisesRegex(ValueError, "projection"):
                validate(dict(self.case, input=value), self.root)
        for mapping in ({}, {"amount": "items.1.price"}, {"amount": "items.*.price"},
                        {"amount": "items.-1.price"}, {"amount": "items.0..price"}):
            self.case["inputBinding"]["fields"] = mapping
            with self.assertRaises(ValueError):
                validate(self.case, self.root)

    def test_ambiguous_or_nonfinite_record(self):
        for raw in ('"price": 1, "price": 0', '"price": 0, "other": 1e999'):
            self.write(json.dumps(self.record).replace('"price": 0', raw))
            with self.assertRaises(ValueError):
                validate(self.case, self.root)


class RiskInputs(unittest.TestCase):
    def setUp(self):
        self.case = dict(id="open", input={"active": True}, when=dict(path="active", op="eq", value=True),
                         actions=["open"], stateId="cold", channels=["logic", "api"],
                         anchor=dict(file="entry", symbol="start"))

    def test_generated_inputs_do_not_change_originals_or_copy_oracles(self):
        import risk_scenarios
        before = deepcopy(self.case)
        rows = risk_scenarios.plan([self.case], [])
        self.assertEqual(rows[0]["input"], {"active": False})
        self.assertNotIn("expected", rows[0])
        self.assertEqual(self.case, before)

    def test_supplement_requires_matching_state_actions_and_checks(self):
        import risk_scenarios
        rule = dict(caseId="open", input={"active": False}, actions=["open", "back"], evidence="verify back navigation")
        case = dict(self.case, id="return", actions=rule["actions"], input=rule["input"])
        case.pop("when")
        for change in [dict(stateId="warm"), dict(actions=["back", "open"]), dict(channels=["logic"])]:
            rows = risk_scenarios.plan([self.case, dict(case, **change)], [rule])
            self.assertFalse(rows[0]["matchingCaseIds"])
        project = dict(riskScenarios=risk_scenarios.plan([self.case, case], [rule]))
        paths = [dict(caseId="return", status="PASS")]
        self.assertEqual(risk_scenarios.summary(project, paths, True)[0]["status"], "VERIFIED")
        self.assertEqual(risk_scenarios.summary(project, paths, False)[0]["status"], "UNVERIFIED")
        paths.append(dict(caseId="return", status="FAIL"))
        self.assertEqual(risk_scenarios.summary(project, paths, True)[0]["status"], "UNVERIFIED")

    def test_nested_condition_flips_exactly_one_field_and_preserves_input(self):
        import risk_scenarios
        case = dict(self.case, input={"items": [{"n": 5, "tag": "live"}]},
                    when={"all": [dict(path="items.0.n", op="gt", value=3),
                                  dict(path="items.0.tag", op="exists")]})
        before = deepcopy(case)
        rows = risk_scenarios.plan([case], [])
        self.assertEqual([r["input"] for r in rows], [
            {"items": [{"n": 3, "tag": "live"}]}, {"items": [{"n": 5}]}])
        self.assertEqual(case, before)

    def test_another_declaration_or_weaker_check_cannot_cover_the_risk(self):
        import risk_scenarios
        anchor = dict(self.case["anchor"], line=3)
        check = dict(id="control", source=[dict(id="submit")], target=[dict(id="save")])
        original = dict(self.case, anchor=anchor, layoutChecks=dict(components=[check]),
                        expected=dict(logic=1, api="open"))
        candidate = dict(original, id="other", input=dict(active=False), expected=dict(logic=0, api="closed"))
        candidate.pop("when")
        rule = dict(caseId="open", input=candidate["input"], evidence="check inactive state")
        for change in [dict(anchor=dict(anchor, line=8)), dict(layoutChecks=dict(components=[])),
                       dict(expected=dict(logic=0))]:
            row = risk_scenarios.plan([original, dict(candidate, **change)], [rule])[0]
            self.assertFalse(row["matchingCaseIds"])
        stronger = dict(candidate, layoutChecks=dict(components=[check, dict(check, id="notice")]))
        self.assertEqual(risk_scenarios.plan([original, stronger], [rule])[0]["matchingCaseIds"], ["other"])

    def test_unmeasured_intermediate_step_cannot_verify_a_reviewed_scenario(self):
        import risk_scenarios
        rule = dict(caseId="open", input=self.case["input"], evidence="inspect every step")
        project = dict(riskScenarios=risk_scenarios.plan([self.case], [rule]))
        path = dict(caseId="open", status="PASS", dimensions={"UI": dict(status="UNTESTED")})
        self.assertEqual(risk_scenarios.summary(project, [path], True)[0]["status"], "UNVERIFIED")

    def test_untrusted_prior_cannot_supply_the_answer(self):
        import risk_scenarios
        rule = dict(caseId="open", input={}, evidence="reviewed exception")
        for rules in [[dict(rule, expected={"logic": 1})], [dict(rule, evidence="TODO")], [rule, rule]]:
            with self.assertRaises(ValueError):
                risk_scenarios.plan([self.case], rules)


class BranchInputs(unittest.TestCase):
    def test_opt_in_requires_concrete_input(self):
        self.assertIsNone(validate({}, None))
        for when in ({}, None, {"all": []}, {"all": [True]}, {"path": "p", "op": "eq"},
                     {"path": "p", "op": "exists", "value": 0}, {"path": "p", "op": "unsafe"}):
            with self.assertRaises(ValueError):
                validate(dict(id="item", input={"p": 0}, when=when), None)
        with self.assertRaisesRegex(ValueError, "frozen input"):
            validate(dict(id="item", when=dict(path="p", op="missing")), None)

    def test_equality_and_inequality_preserve_json_types(self):
        values = [None, False, 0, 0.0, "", "0", [], {}, [False], [0]]
        for i, actual in enumerate(values):
            for j, expected in enumerate(values):
                case = dict(id="variant", input={"p": actual})
                rule = dict(path="p", value=expected)
                validate(dict(case, when=dict(rule, op="eq" if i == j else "ne")), None)
                with self.assertRaises(ValueError):
                    validate(dict(case, when=dict(rule, op="ne" if i == j else "eq")), None)

    def test_compound_conditions_and_bounds(self):
        rules = [dict(path="items.0.price", op="gt", value=0), dict(path="items.0.price", op="lte", value=5),
                 dict(path="items.0.name", op="nonblank"), dict(path="coupon", op="exists")]
        case = dict(id="price", when={"all": rules})
        def check(price, label="a"):
            return validate(dict(case, input={"items": [dict(price=price, name=label)], "coupon": None}), None)
        for price in (0.5, 1, 5):
            self.assertEqual(check(price)["conditionCount"], len(rules))
        for price in (-1, 0, True, "5", 6, None, float("nan"), float("inf")):
            with self.assertRaises(ValueError):
                check(price)
        with self.assertRaises(ValueError):
            check(2, "  ")
        rules[0]["op"], rules[1]["op"] = "gte", "lt"
        check(0)
        with self.assertRaises(ValueError):
            check(5)

    def test_only_missing_leaf_counts_as_absent(self):
        case = dict(id="empty", when=dict(path="rows.0.label", op="missing"))
        validate(dict(case, input={"rows": [{}]}), None)
        for value in ({}, {"rows": []}, {"rows": [None]}, {"rows": [{"label": None}]}):
            with self.assertRaises(ValueError):
                validate(dict(case, input=value), None)
        with self.assertRaises(ValueError):
            validate(dict(id="empty", input={}, when=dict(path="x", op="ne", value=None)), None)

    def test_same_context_only_and_no_plan_mutation(self):
        first = dict(path="price", op="gt", value=0)
        second = dict(path="signedIn", op="eq", value=True)
        zero = dict(path="price", op="eq", value=0)
        a = dict(id="paid", feature="details", input={"price": 4, "signedIn": True}, when={"all": [first, second]})
        b = dict(id="free", feature="details", input={"price": 0, "signedIn": True}, when={"all": [second, zero]})
        before = deepcopy([a, b])
        self.assertEqual({i["path"] for i in suggestions([a, b])}, {"signedIn"})
        self.assertEqual([a, b], before)
        for variant in (dict(b, feature="other"), dict(b, input={"price": 0}, when=zero),
                        dict(b, inputBinding={"source": "other"})):
            found = [i for i in suggestions([a, variant]) if i["path"] == "price"]
            self.assertIn(dict(caseId="paid", conditionIndex=0, path="price", op="eq", valueFrom="condition"), found)

    def test_slice_context_deduplication_and_redaction(self):
        a = dict(id="one", acceptanceId="list", target="service", input={"sku": "private"},
                 when={"path": "sku", "op": "nonblank"})
        found = suggestions([a, dict(a, id="two")])
        self.assertEqual(len(found), 1)
        self.assertEqual(found[0]["valueFrom"], "emptyString")
        self.assertNotIn("private", json.dumps(found))
        self.assertEqual(len(suggestions([a, dict(a, id="two", target="device")])), 2)
        missing = dict(id="empty", acceptanceId="list", target="service", input={},
                       when={"path": "sku", "op": "missing"})
        self.assertEqual(suggestions([missing])[0]["op"], "exists")
        self.assertEqual(suggestions([a, missing]), found)

    def test_sample_from_another_state_cannot_close_a_boundary(self):
        a = dict(id="first", feature="detail", stateId="guest", input={"visible": True},
                 when=dict(path="visible", op="eq", value=True))
        b = dict(a, id="other", stateId="member", input={"visible": False},
                 when=dict(path="visible", op="eq", value=False))
        self.assertEqual({s["caseId"] for s in suggestions([a, b])}, {"first", "other"})
        self.assertEqual(suggestions([a, dict(b, stateId="guest")]), [])
