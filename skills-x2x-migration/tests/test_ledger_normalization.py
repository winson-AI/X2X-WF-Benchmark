"""移动端实现台账归一化，保留验收归属与已有证据。"""
from copy import deepcopy
import json
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest


MOBILE = Path(__file__).resolve().parents[1] / "x2x-migration/x2x-migration-orchestrator/adapters/mobile"
sys.path.insert(0, str(MOBILE))
from upgrade_implementation_ledger import upgrade_ledger_document as normalize
from validate_mobile import validate_artifact


class LedgerNormalization(unittest.TestCase):
    def setUp(self):
        self.contract = dict(artifactKind="mobile.migration_contract",
                             slices=[dict(id="work", acceptanceIds=["a", "b"])],
                             behaviorContracts=[dict(id="total", acceptanceIds=["a", "b"])])
        self.row = dict(acceptanceId="a", sliceId="work", status="implemented",
                        targets=[dict(file="Task.kt", symbol="sum", sourceSet="commonMain")],
                        productionWiring=dict(implementationKind="production", binding="entry.sum"),
                        productionReadiness="ready", testRefs=["unit-sum"], gateEvidence=["run.log"])
        self.report = dict(id="a", status="implemented", targetFiles=["Task.kt"],
                           targetSymbols=["sum"], tests=["unit-sum"], gateLogs=["run.log"])

    def test_normalized_document_is_idempotent_and_preserves_wiring(self):
        first = normalize(dict(entries=[self.row], contractRef="contract/input.json"), self.contract)
        self.assertEqual(first["artifactKind"], "mobile.implementation_ledger")
        self.assertEqual(first["contractKind"], self.contract["artifactKind"])
        self.assertEqual(first["contractRef"], "contract/input.json")
        self.assertEqual(first["entries"], [self.row])
        self.assertEqual(normalize(first, self.contract), first)
        fallback = first["entries"][0]
        fallback.update(productionReadiness="blocked_by_dependency",
                        productionWiring=dict(implementationKind="source_derived_fallback",
                                              dependencyDecisionId="permission", binding="entry.adapter"))
        self.assertEqual(normalize(first, self.contract), first)

    def test_report_entries_with_contract_ref_keep_identity_and_evidence(self):
        for key in ("entries", "acceptanceItems"):
            report = {key: [self.report], "contractRef": "migration_contract.json"}
            original = deepcopy(report)
            entry = normalize(report, self.contract)["entries"][0]
            self.assertEqual(entry["acceptanceId"], "a")
            self.assertEqual(entry["sliceId"], "work")
            self.assertEqual(entry["targets"][0]["file"], "Task.kt")
            self.assertEqual(entry["targets"][0]["symbol"], "sum")
            self.assertEqual(entry["status"], "partial")
            self.assertEqual(entry["testRefs"], ["unit-sum"])
            self.assertEqual(entry["gateEvidence"], ["run.log"])
            self.assertEqual(report, original)

    def test_unverified_binding_cannot_be_accepted_by_changing_status(self):
        raw = dict(self.row, productionWiring={"implementationKind": "production"})
        ledger = normalize(dict(entries=[raw]), self.contract)
        row = ledger["entries"][0]
        self.assertEqual(row["status"], "partial")
        self.assertEqual(row["productionWiring"]["binding"], "unverified")
        self.assertEqual(normalize(ledger, self.contract), ledger)
        row["status"] = "implemented"
        self.assertIn("requires verified productionWiring.binding",
                      " ".join(validate_artifact("ledger", ledger)))
        self.assertEqual(normalize(ledger, self.contract)["entries"][0]["status"], "partial")

    def test_mixed_rows_are_mapped_independently(self):
        second = dict(self.report, id="b", productionWiring=self.row["productionWiring"])
        ledger = normalize(dict(entries=[self.row, second]), self.contract)
        self.assertEqual(ledger["entries"][0], self.row)
        self.assertEqual(ledger["entries"][1]["status"], "implemented")
        self.assertEqual(ledger["entries"][1]["acceptanceId"], "b")

    def test_missing_evidence_cannot_be_promoted_by_renaming_fields(self):
        for row in (dict(acceptanceId="a", status="implemented"),
                    dict(self.row, productionWiring={"implementationKind": "production"}),
                    dict(self.row, gateEvidence=[]), dict(self.row, testRefs=[])):
            normalized = normalize(dict(entries=[row]), self.contract)
            self.assertEqual(normalized["entries"][0]["status"], "partial")
        self.contract["slices"].append(dict(id="another", acceptanceIds=["a"]))
        with self.assertRaisesRegex(ValueError, "conflicting slice owners"):
            normalize(dict(entries=[self.row]), self.contract)

    def test_preserves_partial_coverage_and_probe_refs_with_or_without_contract_ref(self):
        mapping = dict(behaviorId="total", status="partial", targets=self.row["targets"],
                       coveredAcceptanceIds=["a"], blockerRefs=["probe:runs/proof.json"])
        ledger = dict(entries=[self.row], behaviorMappings=[mapping])
        for extra in ({}, dict(contractRef="migration_contract.json")):
            source = dict(ledger, **extra)
            original = deepcopy(source)
            result = normalize(source, self.contract)
            self.assertEqual(result["behaviorMappings"], original["behaviorMappings"])
            self.assertEqual(source, original)
            result["behaviorMappings"][0]["coveredAcceptanceIds"].append("b")
            self.assertEqual(source, original)

    def test_ambiguous_or_unsupported_data_is_rejected(self):
        mapping = dict(behaviorId="total", targets=self.row["targets"], status="partial")
        for bad in (
            dict(entries=[self.row], acceptanceItems=[self.report]),
            dict(entries=[self.row, self.report]),
            dict(entries=[dict(self.report, acceptanceId="b")]),
            dict(entries=[dict(self.report, targetSymbols=["sum", "another"])]),
            dict(entries=[dict(self.report, targets=self.row["targets"])]),
            dict(entries=[dict(self.report, testRefs=["unknown"])]),
            dict(entries=[dict(self.row, sliceId="other")]),
            dict(entries=[dict(self.row, extraEvidence=["unexpected"])]),
            dict(entries=[None]),
            dict(entries=[self.row], behaviorMappings=[mapping]),
            dict(entries=[self.row], behaviorMappings=[dict(mapping, coveredAcceptanceIds=["absent"])]),
            dict(entries=[self.row], behaviorMappings=[
                dict(mapping, status="implemented", coveredAcceptanceIds=["a"])]),
        ):
            with self.subTest(bad=bad), self.assertRaises(ValueError):
                normalize(bad, self.contract)

    def test_cli_preserves_original_on_ambiguous_input(self):
        with tempfile.TemporaryDirectory() as folder:
            contract, ledger = Path(folder) / "contract.json", Path(folder) / "ledger.json"
            contract.write_text(json.dumps(self.contract))
            command = [sys.executable, "-B", str(MOBILE / "upgrade_implementation_ledger.py"),
                       str(ledger), str(contract)]
            for doc in (dict(entries=[self.row], acceptanceItems=[self.report]),
                        dict(entries=[self.report], notes="source analyst notes")):
                ledger.write_text(json.dumps(doc))
                before = ledger.read_bytes()
                result = subprocess.run(command, capture_output=True, timeout=15)
                self.assertEqual(result.returncode, 2)
                self.assertEqual(ledger.read_bytes(), before)
            output = Path(folder) / "converted.json"
            subprocess.run([*command, "--output", str(output)], capture_output=True, check=True, timeout=15)
            self.assertEqual(ledger.read_bytes(), before)
            self.assertEqual(json.loads(output.read_bytes())["entries"][0]["acceptanceId"], "a")
