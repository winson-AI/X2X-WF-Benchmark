"""分组构建核对，覆盖跨命令、独立分片及全量审计。"""
from pathlib import Path
import sys
import tempfile
import unittest
from unittest.mock import patch

from test_detached import get, put, sha
import test_slice_evidence

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "x2x-migration/x2x-migration-orchestrator/scripts"))
import build_groups
import evidence
import governance as gov


class Builds(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name).resolve()
        self.state = dict(revision=3, planSha256="plan", contractSha256="contract")
        self.paths = [dict(id=pid, input={}, acceptanceId=pid, acceptanceCheckId="execute",
                           target="cli", kind="runtime", buildGroups={"source": "app", "target": "app"})
                      for pid in ("load", "submit")]

    def raw(self, path, build):
        pid = path["id"]
        rows = {}
        for side, stamp in (("source", "reference"), ("target", build)):
            file = self.root / (pid + "-" + side)
            file.write_text(stamp)
            rows[side] = dict(caseId=pid, side=side, verificationId=pid, consumedInput={},
                              runId=file.name, build=dict(path=file.name, sha256=sha(file)))
        return rows

    def test_archive_deduplicates_builds_without_aliasing_live_file(self):
        from concurrent.futures import ThreadPoolExecutor

        product = self.root / 'live.bin'
        product.write_bytes(b'binary')
        with ThreadPoolExecutor(max_workers=4) as pool:
            refs = list(pool.map(lambda _: build_groups.archive_build(self.root, product), range(8)))
        self.assertTrue(all(ref == refs[0] for ref in refs))
        archived = gov.artifact(self.root, refs[0])
        self.assertEqual(list(archived.parent.iterdir()), [archived])
        product.write_bytes(b'new')
        self.assertEqual(archived.read_bytes(), b'binary')
        self.assertNotEqual(build_groups.archive_build(self.root, product), refs[0])
        archived.write_bytes(b'corrupt')
        product.write_bytes(b'binary')
        with self.assertRaises(ValueError):
            build_groups.archive_build(self.root, product)
        self.assertEqual(archived.read_bytes(), b'corrupt')

    def test_shared_build_read_scope_and_sample_ownership(self):
        paths = self.paths + [dict(self.paths[0], id='third')]
        check = dict(kind='runtime', target='cli', acceptanceIds=['load', 'submit'],
                     acceptanceCheckIds=['execute'])
        rows = {p['id']: self.raw(p, 'binary') for p in paths}
        for pair in rows.values():
            for side, row in pair.items():
                row['verificationId'] = 'bound'
                row['build'] = rows['load'][side]['build']
        with patch.object(gov, 'sha', wraps=gov.sha) as hashes:
            for n in (1, 2):
                report = evidence.evaluate(self.root, dict(paths=paths), check, 'bound', rows, set())
                self.assertTrue(all(not v['route'] for v in report.values()), report)
                self.assertEqual(hashes.call_count, n * 4)
        rows['third']['target']['runId'] = rows['load']['target']['runId']
        result = evidence.evaluate(self.root, dict(paths=paths), check, 'bound', rows, set())
        self.assertIsNotNone(result['third']['route'])

    def test_shared_build_checks_each_reference_and_rehashes(self):
        path = self.root / 'shared'
        path.write_bytes(b'abc')
        ref = dict(path=path.name, sha256=sha(path))
        artifacts = build_groups.BuildArtifacts(self.root)
        artifacts.check(ref)
        with self.assertRaises(ValueError):
            artifacts.check(dict(ref, sha256='0' * 64))
        with self.assertRaises(ValueError):
            artifacts.check(dict(ref, path='../shared'))
        artifacts.check(ref)
        path.write_bytes(b'def')
        with self.assertRaises(ValueError):
            artifacts.check(ref)
        with self.assertRaises(ValueError):
            artifacts.finish()
        again = build_groups.BuildArtifacts(self.root)
        with self.assertRaises(ValueError):
            again.check(ref)
        ref['sha256'] = sha(path)
        again.check(ref)
        again.check(ref)
        path.rename(self.root / 'moved')
        path.symlink_to(self.root / 'moved')
        with self.assertRaises(ValueError):
            again.finish()

    def document(self, stamps):
        rows, checks = [], []
        for path, stamp in zip(self.paths, stamps):
            pid = path["id"]
            raw = {pid: self.raw(path, stamp)}
            log = self.root / (pid + ".log")
            log.write_text(pid)
            check = dict(id=pid, target="cli", kind="runtime", acceptanceIds=[pid],
                         acceptanceCheckIds=["execute"], executed=True, exitCode=0,
                         logPath=log.name, logSha256=sha(log))
            file = log.with_name(log.name + ".observations.json")
            put(file, raw)
            ref, report = evidence.measure(self.root, dict(paths=self.paths), check, pid, file.name, set())
            self.assertIsNone(report[pid]["route"])
            put(log.with_name(log.name + ".receipt.json"),
                dict(self.state, check=check, verificationId=pid, commandExitCode=0,
                     observations=ref, reportSha256=gov.digest(report)))
            checks.append(check)
            rows.append(dict(acceptanceId=pid, status="PASS", checkIds=[pid]))
        return dict(acceptanceResults=rows, checks=checks)

    def verify(self, document):
        measured = {}
        evidence.verify_paths(self.root, self.state, dict(paths=self.paths), document,
                              ["load", "submit"], verified_builds=measured)
        return measured

    def test_only_explicit_nonempty_groups_with_frozen_input(self):
        for groups in ({}, [], {"other": "app"}, {"source": ""}, {"target": " app"}, {"target": 0}):
            with self.subTest(groups=groups), self.assertRaises(ValueError):
                evidence.preflight([dict(id="A", input={}, buildGroups=groups)], {}, self.root)
        with self.assertRaisesRegex(ValueError, "frozen input"):
            evidence.preflight([dict(id="A", buildGroups={"source": "app"})], {}, self.root)

    def test_cross_command_conflict_is_retryable_and_lists_affected_paths(self):
        document = self.document(["first", "second"])
        with self.assertRaisesRegex(ValueError, "TEST: mixed builds.*load.*submit"):
            self.verify(document)
        self.assertNotIn("usedObservations", self.state)
        fixed = self.verify(self.document(["second", "second"]))
        self.assertEqual(fixed["target"]["app"], sha(self.root / "submit-target"))
        self.assertNotEqual(fixed["source"], fixed["target"])

    def test_separate_products_and_independent_endpoints(self):
        self.paths[1]["buildGroups"]["target"] = "module"
        result = self.verify(self.document(["one", "two"]))
        self.assertEqual(set(result["target"]), {"app", "module"})
        self.assertEqual(set(result["source"]), {"app"})

    def test_ungrouped_checks_are_unchanged(self):
        for path in self.paths:
            del path["buildGroups"]
        self.assertEqual(self.verify(self.document(["first", "second"])), {})

    def test_command_receipt_and_nested_check_must_both_report_execution(self):
        for nested in (False, True):
            with self.subTest(nested=nested):
                result = self.document(["first", "first"])
                check = result["checks"][0]
                path = self.root / (check["logPath"] + ".receipt.json")
                receipt = get(path)
                if nested:
                    check["skipped"] = True
                    receipt["check"] = check
                else:
                    receipt["executed"] = False
                put(path, receipt)
                with self.assertRaisesRegex(ValueError, "execution"):
                    self.verify(result)
                self.assertNotIn("usedObservations", self.state)

    def test_bad_or_missing_product_never_counts_as_a_code_failure(self):
        path = self.paths[0]
        for change in (dict(build=None), dict(buildSha256="other"), dict(buildContext={"runId": "other"}),
                       dict(build=dict(path="../outside", sha256="bad"))):
            pair = self.raw(path, "current")
            pair["target"].update(change)
            check = dict(target="cli", kind="runtime", acceptanceIds=["load"],
                         acceptanceCheckIds=["execute"])
            result = evidence.evaluate(self.root, dict(paths=[path]), check, "load", {"load": pair}, set())
            self.assertEqual(result["load"]["route"], "TEST")

    def test_slice_and_inline_use_the_same_build_context(self):
        path = self.paths[0]
        raw = self.raw(path, "current")
        for side, row in raw.items():
            ctx = evidence.context(path, side, "load", row["build"]["sha256"])
            row["buildContext"] = dict(ctx, runId=row["runId"])
        check = dict(target="cli", kind="runtime", acceptanceIds=["load"], acceptanceCheckIds=["execute"])
        for stale in (False, True):
            if stale:
                raw["target"]["buildContext"]["verificationId"] = "old"
            report = evidence.evaluate(self.root, dict(paths=[path]), check, "load", {"load": raw}, set())
            self.assertEqual(report["load"]["route"], "TEST" if stale else None)

    def test_large_conflict_records_member_paths_once(self):
        report = {str(i): dict(builds=dict(target=dict(group="app", sha256=str(i % 2)))) for i in range(200)}
        stamps, conflicts = build_groups.reconcile(report)
        self.assertFalse(stamps)
        self.assertEqual(conflicts, [dict(side="target", group="app", paths=sorted(report))])
        for row in report.values():
            self.assertEqual(row["route"], "TEST")
            self.assertEqual(row["buildConflicts"], [dict(side="target", group="app")])

    def test_audit_requires_exact_manifest_and_current_bytes(self):
        pair = self.raw(self.paths[0], "final")
        ref = pair["target"]["build"]
        measured = {"target": {"app": ref["sha256"]}}
        for builds in (None, {}, {"target": {}}, {"target": dict(app=ref, extra=ref)}):
            with self.assertRaises(ValueError):
                build_groups.check_audit(self.root, measured, dict(builds=builds))
        (self.root / ref["path"]).write_text("modified")
        with self.assertRaisesRegex(ValueError, "invalid raw evidence"):
            build_groups.check_audit(self.root, measured, dict(builds={"target": {"app": ref}}))


class InstalledBuilds(unittest.TestCase):
    def setUp(self):
        fixture = self.flow = test_slice_evidence.SliceEvidence()
        self.addCleanup(fixture.doCleanups)
        fixture.setUp()

    def freeze(self, side="target"):
        def configure(plan, probe):
            for path in plan["paths"]:
                path["buildGroups"] = {side: path["id"] if side == "source" else "app"}
            probe.write_text(probe.read_text().replace("row.update(runId=run, tree=",
                                                       extra + "row.update(runId=run, tree="))
            for path in plan["paths"]:
                path["assets"][0]["sha256"] = sha(probe)

        extra = '''if side in case["buildGroups"]:
                data = (source if side == "source" else target).read_bytes()
                if (root / "mixed").exists():
                    data += b"changed"
                row["build"] = store(side + ".alternate", data)
            '''
        self.flow.freeze(configure=configure)

    def test_changed_reference_cannot_count_as_a_repair(self):
        self.freeze(side="source")
        f = self.flow
        first = f.reject_first()
        # B tests another reference product. Change A only in the next attempt.
        (f.root / "mixed").touch()
        ready = f.request(repaired=True)
        retry = get(f.check(ready, 0))
        self.assertNotEqual(first["A"]["source"]["build"]["sha256"], retry["A"]["source"]["build"]["sha256"])
        self.assertEqual(f.verify(ready)["result"], "FINAL_READY")
        result = f.env.control("retrospect")["scenarioRetrospect"]
        self.assertEqual(result["history"]["failedThenPassed"], 0)

    def test_mixed_build_recollects_both_samples_without_implementation_charge(self):
        self.freeze()
        f = self.flow
        (f.root / "mixed").touch()
        ready = f.request(repaired=True)
        f.check(ready, 2)
        self.assertEqual(f.verify(ready)["result"], "WORK_READY")
        pending = get(f.state)["pendingReplays"]
        self.assertEqual({(p["pathId"], p["route"], p["attempts"]) for p in pending},
                         {("A", "TEST", 0), ("B", "TEST", 0)})
        (f.root / "mixed").unlink()
        ready = f.request(repaired=True)
        f.check(ready, 0)
        self.assertEqual(f.verify(ready)["result"], "FINAL_READY")

    def test_only_the_audited_product_can_complete(self):
        self.freeze()
        f = self.flow
        ready = f.request(repaired=True)
        f.check(ready, 0)
        self.assertEqual(f.verify(ready)["result"], "FINAL_READY")
        final = f.env.control("request-final-validation")
        raw = get(f.check(final, 0))
        result = Path(final["resultPath"])
        audit = dict(f.binding(), auditor="reviewer", taskIds=["TASK-sum"], status="PASS",
                     resultSha256=sha(result), openFindings=[])
        for key, name in (("inventory", "implementation_ledger.json"), ("reuse", "migration_contract.json"),
                          ("regression", get(result)["checks"][0]["logPath"])):
            audit[key] = dict(path=name, sha256=sha(f.root / name))
        audit["builds"] = {"target": {"app": raw["B"]["source"]["build"]}}
        put(f.root / "audit.json", audit)
        self.assertIn("audited build differs", f.env.control("apply-final-result", "--result", result, code=2))
        self.assertEqual(get(f.state)["workflowStatus"], "final_validating")
        audit["builds"]["target"]["app"] = raw["B"]["target"]["build"]
        put(f.root / "audit.json", audit)
        receipt = f.root / (get(result)["checks"][0]["logPath"] + ".receipt.json")
        valid = get(receipt)
        put(receipt, dict(valid, skipped=True))
        self.assertIn("marked skipped", f.env.control("apply-final-result", "--result", result, code=2))
        put(receipt, valid)
        put(f.root / "audit.json", dict(audit, executed=False))
        self.assertIn("did not complete", f.env.control("apply-final-result", "--result", result, code=2))
        put(f.root / "audit.json", audit)
        self.assertEqual(f.env.control("apply-final-result", "--result", result)["result"], "COMPLETE")
