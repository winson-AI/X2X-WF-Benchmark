"""生产文件、写集与只读复用是不同的验收依据。"""
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest

import test_detached
import test_slice_evidence
import test_slice_planning
from test_detached import get, put, sha

import delivery_review
import governance as gov


class ProductionBinding(unittest.TestCase):
    def fixture(self, cls):
        env = cls()
        self.addCleanup(env.doCleanups)
        env.setUp()
        return env

    def test_readonly_reuse_is_checked_after_delivery_without_opt_in(self):
        env = self.fixture(test_detached.Detached)
        app = env.target / "total.js"
        app.write_text("module.exports = [2,4,9].reduce((a,b)=>a+b,0);\n")
        (env.target / "check.js").write_text("require('assert').strictEqual(require('./total'), 15);")
        draft = Path(env.control("plan")["path"])
        plan = get(draft)
        plan["testDesigner"] = "designer"
        task = plan["tasks"][0]
        task.update(author="worker", requirement="sum", scenario="three inputs",
                    reuseEvidence="use existing sum function", writeFiles=[])
        task["dimensions"] = dict.fromkeys(task["dimensions"], "N/A: service only")
        plan["paths"][0].update(steps=["run check.js"], assertion=env.expected)
        put(draft, plan)
        env.control("init")
        env.finish("calculate")
        state = get(env.root / "execution_state.json")
        self.assertEqual(gov.production_files(state, "sum"), {app.name})
        self.assertEqual(state["baseline"], {})
        self.assertEqual(env.control("delivery-review")["evidenceStatus"], "CURRENT")
        original = app.read_bytes()
        for condition in ("INVALID", "MISSING"):
            if condition == "INVALID":
                app.write_text("module.exports = 999;")
            else:
                app.unlink()
            self.assertNotEqual(subprocess.run(env.cmd, cwd=env.target, capture_output=True).returncode, 0)
            report = env.control("delivery-review")
            self.assertEqual(report["evidenceStatus"], "STALE")
            issue, = report["checklist"]
            self.assertEqual((issue["reason"], issue["artifact"], issue["condition"]),
                             ("IMPLEMENTATION", app.name, condition))
            result = subprocess.run([sys.executable, "-B", env.scripts / "x2x.py",
                                     "assess", "--profile", env.profile], capture_output=True, text=True)
            self.assertEqual(result.returncode, 2, result.stderr)
            report = json.loads(result.stdout)
            self.assertEqual(report["frozenCases"]["passed"], 0)
            self.assertEqual(report["paths"][0]["targetFiles"], [app.name])
        app.write_bytes(original)
        self.assertEqual(env.control("delivery-review")["evidenceStatus"], "CURRENT")
        self.assertEqual(get(env.root / "execution_state.json"), state)
        event_file = sorted((env.root / "events").glob("*.json"))[-1]
        event = get(event_file)
        for missing in ("files", "productionBindings"):
            with self.subTest(missing=missing):
                if missing == "files":
                    event["state"]["productionBindings"]["sum"]["files"].clear()
                else:
                    del event["state"]["productionBindings"]
                del event["sha256"]
                event["sha256"] = gov.digest(event)
                put(event_file, event)
                self.assertEqual(env.control("delivery-review")["evidenceStatus"], "UNKNOWN")

    def test_replacing_readonly_ledger_and_file_cannot_rebind_a_verdict(self):
        flow = self.fixture(test_slice_evidence.SliceEvidence)
        flow.freeze(configure=lambda plan, _: plan["tasks"][0].update(
            writeFiles=["probe.py"], reuseEvidence="reuse total"))
        ready = flow.request(True)
        flow.check(ready, 0)
        path = flow.root / "implementation_ledger.json"
        ledger = get(path)
        ref = ledger["entries"][0]["targets"][0]
        ref["symbol"] = "other"
        put(path, ledger)
        self.assertIn("production mapping changed", flow.verify(ready, code=2))
        ref["symbol"] = "console.log"
        put(path, ledger)
        flow.verify(ready)
        ref["symbol"] = "other"
        put(path, ledger)
        self.assertIn("read-only production changed", flow.env.control("request-final-validation", code=2))
        ref["symbol"] = "console.log"
        app = flow.env.target / ref["path"]
        original = app.read_bytes()
        app.write_text("console.log(42);")
        ref["sha256"] = sha(app)
        put(path, ledger)
        self.assertIn("read-only production changed", flow.env.control("request-final-validation", code=2))
        app.write_bytes(original)
        ref["sha256"] = sha(app)
        put(path, ledger)
        final = flow.env.control("request-final-validation")
        flow.check(final, 0)
        app.write_text("console.log(42);")
        ref["sha256"] = sha(app)
        put(path, ledger)
        self.assertIn("production mapping changed", flow.env.control(
            "apply-final-result", "--result", final["resultPath"], code=2))

    def test_planned_existing_files_outside_authorized_writes(self):
        suite = self.fixture(test_slice_planning.PlannedSlices)
        suite.options["target"] = dict(mode="incremental")
        target = suite.p.target
        original = target / "existing.js"
        original.write_text("exports.untouched = true")
        suite.draft()
        suite.control("init")
        (target / "total.js").write_text("exports.sum = 15")
        (target / "build").mkdir()
        (target / "build/result").write_text("output")
        self.assertEqual(suite.control("resume")["result"], "WORK_READY")
        original.write_text("modified")
        self.assertIn("existing.js", suite.control("resume", code=2))
        original.unlink()
        self.assertIn("existing.js", suite.control("resume", code=2))

    def test_shared_target_drift_is_limited_to_its_consumers(self):
        with tempfile.TemporaryDirectory() as folder:
            target = Path(folder).resolve()
            root = target / "evidence"
            root.mkdir()
            put(root / "migration_contract.json", {})
            state = dict(workflowStatus="running", shards={},
                         contractSha256=sha(root / "migration_contract.json"))
            plan = dict(tasks=[], paths=[])
            entries, latest = {}, {}
            for aid, file in [("A", "shared"), ("B", "shared"), ("C", "other")]:
                (target / file).write_text("ok")
                entries[aid] = dict(acceptanceId=aid, sliceId="s", status="implemented",
                                    targets=[dict(file=file, symbol="sum")])
                plan["tasks"].append(dict(acceptanceId=aid, writeFiles=[]))
                plan["paths"].append(dict(id=aid, acceptanceId=aid, facets={}, assets=[]))
                latest[aid] = (dict(refs={}), {})
            ledger = root / "implementation_ledger.json"
            put(ledger, dict(entries=list(entries.values())))
            gov.bind_production(state, plan, root, entries, entries)
            def issues():
                return delivery_review.slice_issues(root, None, state, plan, latest)
            self.assertEqual(issues(), {})
            (target / "shared").write_text("wrong")
            self.assertEqual(set(issues()), {"A", "B"})
            (target / "shared").write_text("ok")
            entries["A"]["targets"][0]["symbol"] = "other"
            put(ledger, dict(entries=list(entries.values())))
            self.assertEqual(set(issues()), {"A"})

    @staticmethod
    def approve_write(root, owner, path):
        previous, last = gov.history(root)
        rev = last["state"]["revision"] + 1 if last else 1
        state = dict(revision=rev, lastAction="slice_approved:" + owner, baseline={path.name: sha(path)})
        event = dict(previous=previous, state=state)
        event["sha256"] = gov.digest(event)
        (root / "events").mkdir(exist_ok=True)
        put(root / "events" / f"{rev:09d}.json", event)

    def test_shared_writer_can_update_between_slices_but_test_alias_is_rejected(self):
        with tempfile.TemporaryDirectory() as folder:
            target = Path(folder).resolve()
            root = target / "evidence"
            root.mkdir()
            app = target / "shared.js"
            app.write_text("sum")
            plan = dict(tasks=[dict(acceptanceId="consumer", writeFiles=[]),
                               dict(acceptanceId="writer", sliceId="writer", writeFiles=[])],
                        paths=[dict(assets=[dict(path="test.js")])])
            entries = {aid: dict(acceptanceId=aid, sliceId=aid, status="implemented",
                                 targets=[dict(path=app.name, symbol="sum")])
                       for aid in ("consumer", "writer")}
            state = {}
            gov.bind_production(state, plan, root, entries, ["consumer"])
            # A reviewed plan extension may authorize a new writer after the consumer passed.
            plan["tasks"][1]["writeFiles"].append(app.name)
            app.write_text("sum shared")
            gov.bind_production(state, plan, root, entries, ["writer"])
            self.approve_write(root, "writer", app)
            gov.bind_production(state, plan, root, entries, entries, final=True)
            for aid in entries:
                self.assertEqual(state["productionBindings"][aid]["files"], {app.name: sha(app)})
            os.link(app, root / "test.js")
            with self.assertRaisesRegex(ValueError, "test asset"):
                gov.bind_production(state, plan, root, entries, entries, verify=True)

    def test_final_cannot_reassign_an_approved_writer_or_rebind_unreviewed_changes(self):
        flow = self.fixture(test_slice_evidence.SliceEvidence)
        flow.freeze(configure=lambda plan, _: plan["tasks"][0]["writeFiles"].append("other.js"))
        ready = flow.request(True)
        flow.check(ready, 0)
        flow.verify(ready)
        path = flow.root / "implementation_ledger.json"
        ledger = get(path)
        ref = ledger["entries"][0]["targets"][0]
        original = flow.env.target / "total.js"
        alternate = flow.env.target / "other.js"
        alternate.write_bytes(original.read_bytes())
        for name, symbol, data in (("other.js", "console.log", original.read_bytes()),
                                   ("total.js", "other", original.read_bytes()),
                                   ("total.js", "console.log", b"console.log(999)")):
            with self.subTest(name=name, symbol=symbol, data=data):
                app = flow.env.target / name
                app.write_bytes(data)
                ref.update(path=name, symbol=symbol, sha256=sha(app))
                put(path, ledger)
                self.assertIn("production", flow.env.control("request-final-validation", code=2))

    def test_mobile_mapping_dependencies_and_symbol_references_are_bound_to_their_consumers(self):
        with tempfile.TemporaryDirectory() as folder:
            target = Path(folder).resolve()
            root = target / "proof"
            root.mkdir()
            files = ["src/Value.kt", "src/Action.kt"]
            (target / "src").mkdir()
            for name in files:
                (target / name).write_text("fun value() = 15")
            entries = [dict(acceptanceId=aid, sliceId="s", status="implemented",
                            targets=["src/Value.kt#value"]) for aid in ("A", "B")]
            mapping = dict(behaviorId="submit", status="implemented", coveredAcceptanceIds=["B"],
                           targets=[dict(file="src/Action.kt", symbol="value", sourceSet="common")])
            ledger = dict(artifactKind="mobile.implementation_ledger", entries=entries, behaviorMappings=[mapping])
            put(root / "implementation_ledger.json", ledger)
            plan = dict(tasks=[dict(acceptanceId=aid, writeFiles=[]) for aid in ("A", "B")], paths=[])
            state = {}
            gov.bind_production(state, plan, root, gov.ledger_entries(root), ["A", "B"])
            self.assertEqual(gov.production_files(state, "A"), {files[0]})
            self.assertEqual(gov.production_files(state, "B"), set(files))
            (target / files[1]).write_text("fun value() = 99")
            gov.bind_production(state, plan, root, gov.ledger_entries(root), ["A"], verify=True)
            with self.assertRaisesRegex(ValueError, "production mapping"):
                gov.bind_production(state, plan, root, gov.ledger_entries(root), ["B"], verify=True)

    def test_generic_path_with_hash_is_not_a_mobile_reference(self):
        with tempfile.TemporaryDirectory() as folder:
            target = Path(folder).resolve()
            root = target / "proof"
            root.mkdir()
            app = target / "script#handler"
            app.write_text("ok")
            entry = dict(acceptanceId="A", sliceId="a", status="implemented",
                         targets=[dict(path=app.name, symbol="handler")])
            put(root / "implementation_ledger.json", dict(artifactKind="implementation_ledger", entries=[entry]))
            state = {}
            plan = dict(tasks=[dict(acceptanceId="A", writeFiles=[])], paths=[])
            gov.bind_production(state, plan, root, gov.ledger_entries(root), ["A"])
            self.assertEqual(gov.production_files(state, "A"), {app.name})

    def test_shared_writers_must_use_the_latest_approved_bytes(self):
        with tempfile.TemporaryDirectory() as folder:
            target = Path(folder).resolve()
            root = target / "proof"
            root.mkdir()
            app = target / "shared"
            owners = ["later-name", "earlier-name"]
            plan = dict(tasks=[dict(acceptanceId=aid, sliceId=aid, writeFiles=[app.name])
                              for aid in owners], paths=[])
            entries = {aid: dict(acceptanceId=aid, sliceId=aid, status="implemented",
                                 targets=[dict(path=app.name, symbol="value")]) for aid in owners}
            state = {}
            for aid in owners:
                app.write_text(aid)
                gov.bind_production(state, plan, root, entries, [aid])
                self.approve_write(root, aid, app)
            for content in ("unreviewed", owners[0]):
                app.write_text(content)
                with self.assertRaisesRegex(ValueError, "production"):
                    gov.bind_production(state, plan, root, entries, owners, final=True)
            app.write_text(owners[1])
            gov.bind_production(state, plan, root, entries, owners, final=True)
            for aid in owners:
                self.assertEqual(state["productionBindings"][aid]["files"], {app.name: sha(app)})
