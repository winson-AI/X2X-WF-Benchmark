"""用文件探针核对关联、冲突、复算和跨命令独立取证。"""
from copy import deepcopy
from pathlib import Path
import sys
import tempfile
import unittest

import test_build_groups
from test_detached import get, put, sha
import test_slice_evidence

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "x2x-migration/x2x-migration-orchestrator/scripts"))
import evidence
import governance as gov
import observation_sources as probes


class Sources(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name).resolve()
        self.spec = dict(id="P", input={"units": 3}, channels=["logic", "tree"],
                         observationSources={"source": {"ui": ["channel:tree", "treeOrigin"],
                                                         "service": ["channel:logic"]}})
        self.ctx = evidence.context(self.spec, "source", "v", "a" * 64)
        self.tree = dict(id="a", text="confirmed")
        origin = dict(raw=self.store("raw.json", {"message": "confirmed"}), treeSha256=gov.digest(self.tree))
        self.row = dict(runId="r", observationRefs={
            "ui": self.probe("ui", {"channel:tree": self.tree, "treeOrigin": origin}),
            "service": self.probe("service", {"channel:logic": {"ok": False}})})

    def store(self, name, data):
        file = self.root / name
        put(file, data)
        return dict(path=name, sha256=sha(file))

    def probe(self, name, values):
        return self.store(name + ".json", dict(self.ctx, probe=name, runId="r", values=values))

    def resolve(self):
        return probes.resolve(self.root, self.spec, "source", self.row, self.ctx, inline=True)

    def test_merge_disjoint_values_without_overwriting_raw_or_disclosing_answers(self):
        probes.validate(self.spec, single=True)
        orig = deepcopy(self.row)
        row, files = self.resolve()
        self.assertEqual(row["observations"], dict(tree=self.tree, logic={"ok": False}))
        self.assertEqual(set(files), {"raw.json", "service.json", "ui.json"})
        self.assertEqual(self.row, orig)
        self.assertNotIn("observationSources", evidence.request(self.spec, "target"))
        self.assertEqual(evidence.request(self.spec, "source")["observationSources"],
                         self.spec["observationSources"]["source"])
        with self.assertRaisesRegex(ValueError, "unexpected observationRefs"):
            probes.resolve(self.root, self.spec, "target", self.row, None)

    def test_declarations_are_closed_and_nonempty(self):
        for sources in ({}, [], {"other": {}}, {"source": {}}, {"source": {"": ["channel:logic"]}},
                        *({"source": {"a": slots}} for slots in (
                            [], ["status"], ["fieldValues"], ["treeOrigin"], ["channel:unknown"],
                            ["channel:logic"] * 2, ["actionEvidence"], ["build"], ["behaviorEvidence"]))):
            with self.subTest(sources=sources), self.assertRaises(ValueError):
                evidence.preflight([dict(self.spec, observationSources=sources)], {}, self.root, single=True)
        for slot in ("channel:tree", "treeOrigin", "channel:api"):
            with self.assertRaises(ValueError):
                probes.validate(dict(self.spec, observationAgreement=dict(group="g", slots=[slot])), single=True)

    def test_all_dimensions_bound_and_no_extra_verdict_or_skip(self):
        doc = get(self.root / "service.json")
        for key in (*self.ctx, "runId", "probe", "skipped", "status"):
            self.row["observationRefs"]["service"] = self.store("service.json", dict(doc, **{key: "foreign"}))
            with self.subTest(key=key), self.assertRaisesRegex(ValueError, "mixed observation"):
                self.resolve()
        for bad in ({}, {"status": "PASS"}, dict(doc["values"], skip=False)):
            self.row["observationRefs"]["service"] = self.probe("service", bad)
            with self.assertRaisesRegex(ValueError, "probe value"):
                self.resolve()
        del self.row["observationRefs"]["service"]
        with self.assertRaisesRegex(ValueError, "probe"):
            self.resolve()

    def test_digest_and_paths_are_checked_again_even_with_an_identical_main_row(self):
        raw = self.root / "raw.json"
        original = raw.read_bytes()
        raw.write_bytes(b"altered")
        with self.assertRaisesRegex(ValueError, "invalid raw evidence"):
            self.resolve()
        raw.rename(self.root / "copy")
        (self.root / "copy").write_bytes(original)
        raw.symlink_to(self.root / "copy")
        with self.assertRaisesRegex(ValueError, "symlink"):
            self.resolve()
        self.row["observationRefs"]["ui"]["path"] = "../ui.json"
        with self.assertRaisesRegex(ValueError, "unsafe"):
            self.resolve()

    def test_cyclic_reference_returns_a_test_error_instead_of_escaping_the_runner(self):
        file = self.root / "service.json"
        file.unlink()
        file.symlink_to("service.json")
        with self.assertRaises(ValueError) as caught:
            self.resolve()
        self.assertEqual(evidence.blocked_route(caught.exception), "TEST")

    def test_normalized_tree_is_bound_and_duplicate_keys_are_not_accepted(self):
        doc = get(self.root / "ui.json")
        doc["values"]["channel:tree"]["text"] = "changed"
        self.row["observationRefs"]["ui"] = self.store("ui.json", doc)
        with self.assertRaisesRegex(ValueError, "normalized"):
            self.resolve()
        file = self.root / "ui.json"
        file.write_text('{"x":1,"x":2}')
        self.row["observationRefs"]["ui"]["sha256"] = sha(file)
        with self.assertRaisesRegex(ValueError, "duplicate JSON"):
            self.resolve()

    def test_separate_tree_files_compare_contents_and_preserve_both_references(self):
        spec = dict(id="P", input=self.spec["input"], interactionCoverage={},
                    observationSources={"source": {"ui": ["tree", "treeOrigin"]}})
        probes.validate(spec, single=False)
        raw = get(self.root / "ui.json")["values"]["treeOrigin"]
        first = self.store("tree.json", self.tree)
        other = self.store("separate.json", self.tree)
        ref = self.probe("ui", dict(tree=other, treeOrigin=raw))
        row = dict(runId="r", tree=first, observationRefs={"ui": ref})
        merged, files = probes.resolve(self.root, spec, "source", row, self.ctx)
        self.assertEqual(merged["tree"], first)
        self.assertEqual(set(files), {"raw.json", "ui.json", "separate.json"})
        (self.root / "separate.json").write_text("{}")
        with self.assertRaisesRegex(ValueError, "invalid raw evidence"):
            probes.resolve(self.root, spec, "source", row, self.ctx)
        row["observationRefs"]["ui"] = self.probe("ui", dict(tree=first, treeOrigin=dict(raw, raw=first)))
        with self.assertRaisesRegex(ValueError, "distinct"):
            probes.resolve(self.root, spec, "source", row, self.ctx)

    def test_supplemental_context_cannot_point_to_other_execution(self):
        for key in ("buildContext", "fieldContext"):
            self.row[key] = dict(self.ctx, runId="old")
            with self.assertRaisesRegex(ValueError, "mixed observation context"):
                self.resolve()
            del self.row[key]

    def test_agreement_supports_independently_asserted_project_channels(self):
        spec = dict(self.spec, expected={"balance": 0}, channels=["balance"],
                    observationSources={"target": {"service": ["channel:balance"]}},
                    observationAgreement=dict(group="pay", slots=["channel:balance"]))
        probes.validate(spec, single=True)
        with self.assertRaisesRegex(ValueError, "business observations"):
            probes.validate(dict(spec, expected={}), single=True)
        with self.assertRaisesRegex(ValueError, "agreement group"):
            probes.validate(dict(spec, observationAgreement=dict(group="pay ", slots=["channel:balance"])),
                            single=True)
        with self.assertRaisesRegex(ValueError, "business observations"):
            probes.validate(dict(self.spec, expected={"tree": {}},
                                 observationAgreement=dict(group="ui", slots=["channel:tree"])), single=True)

    def test_optional_action_endpoint_files_are_bound_even_without_a_tree_channel(self):
        import test_action_evidence as steps
        spec = steps.scenario()
        spec["observationSources"] = {"source": {"capture": ["afterTree"]}}
        evidence.validate(spec)
        start, _, final = steps.states()
        before = self.store("before.json", start)
        after = self.store("after.json", final)
        row = dict(beforeTree=before, afterTree=after, tree=after)
        self.assertEqual(evidence.tree_names(spec, row), row.keys())
        self.assertEqual(evidence._slice_trees(self.root, spec, row, set()), (start, final))
        row["tree"] = self.store("other.json", {"id": "different"})
        with self.assertRaisesRegex(ValueError, "conflicting final trees"):
            evidence._slice_trees(self.root, spec, row, set())
        (self.root / "after.json").unlink()
        with self.assertRaisesRegex(ValueError, "invalid raw evidence"):
            evidence._slice_trees(self.root, spec, row, set())

    def test_no_last_writer_wins_and_typed_conflicts_hide_values(self):
        self.row["observations"] = {"logic": {"ok": 0}}
        with self.assertRaises(probes.Conflict) as caught:
            self.resolve()
        self.assertEqual(evidence.blocked_route(caught.exception), "REVIEW")
        self.assertNotIn("ok", str(caught.exception))
        del self.row["observations"]
        self.spec["observationSources"]["source"]["second"] = ["channel:logic"]
        self.row["observationRefs"]["second"] = self.probe("second", {"channel:logic": {"ok": False}})
        self.resolve()
        self.row["observationRefs"]["second"] = self.probe("second", {"channel:logic": {"ok": 0}})
        with self.assertRaises(probes.Conflict):
            self.resolve()

    def test_opt_in_only_same_side_build_input_state_and_operations(self):
        self.spec.update(observationAgreement=dict(group="g", slots=["channel:logic"]))
        row = dict(observations=dict(logic=True))
        first = probes.fingerprint(self.spec, "source", row, "a")
        row["observations"]["logic"] = 1
        for change in ("input", "stateId", "actions", "steps", "when", "build", None):
            other = dict(self.spec, id="other")
            if change and change != "build":
                other[change] = "other"
            second = probes.fingerprint(other, "source", row, "b" if change == "build" else "a")
            report = {"one": dict(agreements={"source": first}), "two": dict(agreements={"source": second})}
            probes.reconcile(report)
            self.assertEqual([r.get("route") for r in report.values()],
                             [None] * 2 if change else ["REVIEW"] * 2)
        self.assertIsNone(probes.fingerprint(self.spec, "target", {}, None))

    def test_equivalent_operations_ignore_step_labels_and_oracles(self):
        self.spec.update(observationAgreement=dict(group="g", slots=["channel:logic"]),
                         actions=["open"], actionChecks=[dict(id="read", source={"id":"details"})])
        other = deepcopy(self.spec)
        other["actionChecks"][0].update(id="inspect", after={"value": {"expected": 42}})
        report = {}
        for i, case in enumerate((self.spec, other)):
            row = dict(observations=dict(logic=i))
            mark = probes.fingerprint(case, "source", row, "build")
            report[str(i)] = dict(agreements={"source": mark})
        probes.reconcile(report)
        self.assertTrue(all(item["route"] == "REVIEW" for item in report.values()))

    def test_equivalent_guards_and_conjuncts_compare_but_another_receiver_does_not(self):
        import test_action_evidence as steps
        spec = steps.scenario()
        conditions = [dict(op="eq", path="count", value=3), dict(op="exists", path="count")]
        spec.update(input={"count": 3}, when={"all": conditions}, channels=["logic"],
                    observationSources={"target": {"client": ["channel:logic"]}},
                    observationAgreement=dict(group="g", slots=["channel:logic"]))
        first = spec["actionChecks"][0]["target"]
        first["required"].append("ready")
        del first["forbidden"]
        other = deepcopy(spec)
        other["when"]["all"].reverse()
        target = other["actionChecks"][0]["target"]
        target["forbidden"] = []
        target["required"].reverse()
        different = deepcopy(spec)
        different["actionChecks"][0]["target"]["id"] = "other"
        report = {}
        for i, case in enumerate((spec, other, different)):
            evidence.validate(case, single=True)
            mark = probes.fingerprint(case, "target", dict(observations=dict(logic=i)), "build")
            report[str(i)] = dict(agreements={"target": mark})
        probes.reconcile(report)
        self.assertEqual([r.get("route") for r in report.values()], ["REVIEW", "REVIEW", None])

    def test_cross_command_conflict_keeps_both_paths_and_rejects_passing_receipts(self):
        env = test_build_groups.Builds()
        self.addCleanup(env.doCleanups)
        env.setUp()
        original = env.raw

        def collect(path, stamp):
            rows = original(path, stamp)
            row = rows["target"]
            value = path["fieldChecks"]["amount"]["expected"]
            file = env.root / (row["runId"] + ".json")
            put(file, dict(id="total", text=value))
            row["tree"] = dict(path=file.name, sha256=sha(file))
            ctx = evidence.context(path, "target", row["verificationId"], row["build"]["sha256"])
            file = file.with_suffix(".probe")
            put(file, dict(ctx, runId=row["runId"], probe="ui", values=dict(fieldValues={"amount": value})))
            row["observationRefs"] = dict(ui=dict(path=file.name, sha256=sha(file)))
            rows["source"]["tree"] = row["tree"].copy()
            (env.root / (file.name + ".source")).write_bytes((env.root / row["tree"]["path"]).read_bytes())
            rows["source"]["tree"]["path"] = file.name + ".source"
            return rows

        env.raw = collect
        for i, path in enumerate(env.paths):
            path.update(observationSources={"target": {"ui": ["fieldValues"]}},
                        observationAgreement=dict(group="order", slots=["fieldValues"]),
                        fieldChecks=dict(amount=dict(source={"id": "total"}, target={"id": "total"},
                                                     expected=str(i))))
        with self.assertRaisesRegex(ValueError, "REVIEW: conflicting observations"):
            env.verify(env.document(["a", "a"]))
        self.assertNotIn("usedObservations", env.state)
        env.paths[1]["fieldChecks"]["amount"]["expected"] = "0"
        env.verify(env.document(["a", "a"]))


COLLECT = """
        if "observationSources" in case:
            assert case["observationSources"][side] == {"events": ["behaviorEvidence"]}
            record = row.pop("behaviorEvidence")
            ctx = {key:record[key] for key in ("caseId","side","verificationId","runId","buildSha256","inputSha256")}
            row["runId"] = record["runId"]
            doc = dict(ctx, probe="events", values=dict(behaviorEvidence=record))
            row["observationRefs"] = dict(events=store(side + ".events", json.dumps(doc).encode()))
"""


class SliceSources(unittest.TestCase):
    def setUp(self):
        s = self.s = test_slice_evidence.SliceEvidence()
        self.addCleanup(s.doCleanups)
        s.setUp()

        def prepare(plan, probe):
            marker = "        rows[pid][side] = row"
            probe.write_text(probe.read_text().replace(marker, COLLECT + marker))
            for path in plan["paths"]:
                path["assets"][0]["sha256"] = sha(probe)
            plan["paths"][1].update(observationSources={s: {"events": ["behaviorEvidence"]}
                                                         for s in ("source", "target")},
                                    observationAgreement=dict(group="submit", slots=["behaviorEvidence"]))

        s.freeze(configure=prepare)

    def test_controller_reopens_probe_and_refuses_tampering_after_receipt(self):
        s = self.s
        ready = s.request(repaired=True)
        raw = get(s.check(ready, 0))
        ref = raw["B"]["target"]["observationRefs"]["events"]
        record = s.root / ref["path"]
        original = record.read_bytes()
        record.write_bytes(b"{}")
        self.assertIn("measurements disagree", s.verify(ready, code=2))
        record.write_bytes(original)
        self.assertEqual(s.verify(ready)["result"], "FINAL_READY")
