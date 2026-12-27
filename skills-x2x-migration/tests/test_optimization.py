"""Frozen source series, controlled metric extension and production candidate history."""
from copy import deepcopy
import tempfile
from pathlib import Path
import unittest
from unittest.mock import patch

import test_acceptance_goals as fixture
import test_slice_planning as slices
import slice_planning
from test_detached import get, put
import acceptance_goals
import assessment
import fidelity_checks
import governance as gov
import iteration
import joint_assessment
import metric_policy
import repair_context
import source_reference


def row(build, *values):
    goals = {str(i): dict(status="FAIL" if v > 1 else "PASS", threshold=1, value=v, excess=max(0, v-1))
             for i, v in enumerate(values)}
    return dict(identity="case", files="set", source="baseline", build=build, code=build+"-code",
                status="FAIL" if max(values)>1 else "PASS", goals=goals)


class Optimization(unittest.TestCase):
    def test_personal_best_survives_local_improvement_and_new_regression(self):
        previous = None
        for build, value, expected in zip("abcd", (4, 9, 6, 7), ("BASELINE", "REGRESSED", "BEHIND", "REGRESSED")):
            current = row(build, value)
            repair_context.preview(previous, current)
            report = current["preview"]
            self.assertEqual(report["decision"], expected)
            self.assertEqual([p["build"] for p in report["candidates"]], ["a"])
            self.assertEqual(repair_context.needs_diagnosis(current), build != "a")
            previous = current
        self.assertEqual(report["candidate"], "a")

    def test_independent_failures_keep_their_own_selector_across_builds(self):
        for kind, key in (("relation", "other"), ("attribute", "attribute"), ("state", "phase"),
                          ("action", "id"), ("audit", "findingId")):
            def failure(value):
                return joint_assessment.issue("layoutChecks", "IMPLEMENTATION",
                                              dict(kind=kind, component="view", **{key: value}))
            a = dict(row("a", 7), differences=[failure("first")])
            b = dict(row("b", 3), differences=[failure("second")])
            repair_context.preview(None, a)
            repair_context.preview(a, b)
            self.assertEqual(b["preview"]["decision"], "REGRESSED", key)
            self.assertEqual(len(b["preview"]["candidates"]), 2)
            c = dict(row("c", 2), differences=[failure("second")])
            repair_context.preview(b, c)
            self.assertEqual(c["preview"]["decision"], "TRADEOFF")
            self.assertEqual([p["build"] for p in c["preview"]["candidates"]], ["a", "c"])

    def test_tighter_threshold_is_not_a_repair_or_a_budget_reset(self):
        previous = row("a", 5)
        current = row("b", 3)
        current["goals"]["0"].update(threshold=0, excess=3)
        repair_context.preview(previous, current)
        self.assertEqual(current["preview"]["decision"], "BASELINE")

    def test_tradeoff_keeps_whole_builds_until_dominated(self):
        previous = None
        for build, values, expected in (("a", (2,6), ["a"]), ("b", (5,3), ["a","b"]),
                                        ("c", (4,2), ["a","c"]), ("d", (1,1), ["d"])):
            current = row(build, *values)
            repair_context.preview(previous, current)
            self.assertEqual([p["build"] for p in current["preview"]["candidates"]], expected)
            previous = current

    def test_failed_code_or_build_cannot_retire_replay_after_intervening_failure(self):
        pending = {}
        def replay(r):
            repair_context.reconcile([dict(id="path", visualChecks={})], dict(outcomes={"path":r}), pending,
                                     accepted=r["status"]=="PASS")
        replay(row("a",4))
        replay(row("b",5))
        for r in (row("a",1), dict(row("a",1), build="repack"), dict(row("new",1), build="a")):
            with self.assertRaisesRegex(ValueError,"unverified"):
                replay(r)
            self.assertIn("path",pending)
        replay(row("c",1))
        self.assertEqual(pending,{})

    def test_replay_without_goals_keeps_failed_and_interrupted_builds(self):
        pending = {}
        spec = dict(id="path", layoutChecks={})
        def replay(build, passed=False):
            current = dict(status="PASS" if passed else "FAIL", source="same", files="names",
                           code=build, build=build)
            repair_context.reconcile([spec], dict(outcomes={"path": current}), pending, accepted=passed)
        replay("first")
        failure = dict(route="TEST", results=dict(layoutChecks=dict(status="FAIL")))
        for build in ("second", "third"):
            repair_context.interrupted(spec, failure, {"view": build},
                {("path", "target"): build, ("path", "source"): "same"}, pending)
        replay("fourth")
        for build in ("first", "second", "third"):
            with self.assertRaisesRegex(ValueError, "unverified"):
                replay(build, True)
        replay("fixed", True)
        self.assertFalse(pending)

    def test_prediction_requires_declared_span_and_actual_edit(self):
        a = row("a", 8)
        a["goals"]["0"]["repair"] = dict(hypothesis="check parent", targetRef="parent", reduction=3)
        span = dict(path="view", file="old", snippet="old")
        a["spans"] = dict(parent=span)
        repair_context.preview(None, a)
        for v, snippet, status in [(4,"old","UNVERIFIED"),(4,"new","SUPPORTED"),(6,"new","MISSED")]:
            b = dict(row("b",v), spans=dict(parent=dict(span,file="new",snippet=snippet)))
            b["goals"]["0"]["repair"] = a["goals"]["0"]["repair"]
            repair_context.preview(a,b)
            self.assertEqual(b["preview"]["effects"]["0"]["status"],status)

    def test_strategy_cannot_claim_success_after_contract_change_or_missing_measurement(self):
        a = row("a", 5)
        repair_context.preview(None, a)
        b = row("b", 1)
        b["goals"]["0"].update(threshold=0, excess=1, status="FAIL")
        repair_context.preview(a, b)
        self.assertEqual(b["preview"]["effects"]["0"]["status"], "UNVERIFIED")
        self.assertEqual(len(b["preview"]["samples"]), 1)
        c = row("c", 3)
        c["goals"]["0"].update(value=None, excess=None)
        repair_context.preview(a, c)
        self.assertEqual(c["preview"]["effects"]["0"]["status"], "UNVERIFIED")
        self.assertIsNone(c["preview"]["effects"]["0"]["actualReduction"])

    def test_missing_span_cannot_be_verified_by_other_edits(self):
        a = row("a", 8)
        a["goals"]["0"]["repair"] = dict(hypothesis="parent", targetRef="parent", reduction=1)
        repair_context.preview(None, a)
        with self.assertRaisesRegex(ValueError, "missing repair target"):
            repair_context.preview(a, row("b", 1))

    def test_changed_source_cannot_inherit_candidates(self):
        a = row("a", 4)
        repair_context.preview(None, a)
        b = dict(row("b", 3), source="other")
        repair_context.preview(a, b)
        self.assertEqual(b["preview"]["candidates"], [])
        self.assertEqual(b["preview"]["decision"], "UNVERIFIED")
        self.assertEqual(b["preview"]["effects"]["0"]["status"], "UNVERIFIED")

    def test_unselected_provider_cannot_shadow_or_mix_metrics(self):
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / "catalog.json"
            for name, weights in (("maxDelta", dict(maxSizeDelta=1)),
                                  ("mixed", dict(maxSizeDelta=1, maxDelta=1)),
                                  ("unknown", dict(unknown=1))):
                put(path, {name: dict(unit="score", weights=weights)})
                cfg = dict(metricPolicy=dict(providers=[dict(path=path.name, sha256=gov.sha(path))]))
                with self.assertRaises(ValueError):
                    metric_policy.apply(cfg, [], path.parent, {})

    def test_rounding_cannot_hide_provider_violation(self):
        for value, threshold in ((1e-200, 0), (1, 1)):
            weights = dict(maxPositionDelta=1e-200, maxSizeDelta=1)
            goal = dict(provider=dict(weights=weights), threshold=threshold)
            sample = dict(maxPositionDelta=value, maxSizeDelta=threshold)
            with self.assertRaisesRegex(ValueError, "precision"):
                metric_policy.measure(goal, sample)
            self.assertEqual(metric_policy.measure(goal, dict(sample, maxPositionDelta=0)), threshold)

    def test_tighten_only_without_rebinding_or_changing_progress_policy(self):
        g = fixture.pixels(threshold=.2)
        old = dict(visualChecks={}, acceptanceGoals=[g])
        for changed, ok in ((dict(threshold=.1),True),(dict(threshold=.3),False),
                            (dict(threshold=True),False),(dict(frame="after"),False),
                            (dict(minImprovement=.1),False)):
            new = dict(old, acceptanceGoals=[dict(g,**changed)])
            self.assertEqual(iteration.retains(old,new),ok)
            self.assertEqual(not source_reference.differences(dict(goals=[g]),
                             dict(goals=new["acceptanceGoals"]),None,None),ok)
        self.assertTrue(iteration.retains(dict(visualChecks={}),old))
        self.assertFalse(iteration.retains(old,dict(visualChecks={})))

    def test_rules_preserve_global_obligations_and_reject_ambiguous_configuration(self):
        def resolved(key, value):
            cases = [dict(id="a"), dict(id="b")]
            policy = dict(rules=[dict(caseIds=[key], goals=[fixture.pixels(threshold=value)]),
                                 dict(goals=[fixture.pixels(threshold=.2)])])
            return metric_policy.apply(dict(metricPolicy=policy),cases,None,{})
        self.assertEqual([c["acceptanceGoals"][0]["threshold"] for c in resolved("a",.1)], [.1,.2])
        for args in (("other",.1),("a",.3)):
            with self.assertRaises(ValueError):
                resolved(*args)

    def test_provider_is_pinned_and_cannot_replace_existing_measurements(self):
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            path = root/"layout.json"
            put(path,dict(box=dict(unit="px",weights=dict(maxSizeDelta=2,maxPositionDelta=1))))
            cfg = dict(metricPolicy=dict(providers=[dict(path=path.name,sha256=gov.sha(path))]))
            f = fixture.checks.LayoutChecks()
            f.setUp()
            f.spec.update(id="layout", acceptanceGoals=[fixture.position(metric="box",threshold=1)])
            f.spec["layoutChecks"]["tolerancePx"]=10
            pins = {}
            metric_policy.apply(cfg,[f.spec],root,pins)
            fidelity_checks.validate(f.spec)
            self.assertEqual(pins[str(path.resolve())],gov.sha(path))
            f.button["bounds"]=f.button["children"][0]["bounds"]=[3,2,15,12]
            self.assertEqual(f.check_pair()["goals"][0]["value"],8)
            for key in ("maxDelta","missing"):
                bad=deepcopy(f.spec)
                bad["acceptanceGoals"][0]["provider"]["weights"][key]=1
                with self.assertRaises(ValueError):
                    fidelity_checks.validate(bad)
            put(path,{})
            with self.assertRaisesRegex(ValueError,"changed metric"):
                metric_policy.apply(cfg,[],root,{})

    def test_source_samples_are_independent_and_sealed_for_slices(self):
        f=slices.PlannedSlices()
        self.addCleanup(f.doCleanups)
        f.setUp()
        f.p.cfg.setdefault("policy",{})["sourceSamples"]=2
        f.generate()
        f.draft()
        self.assertEqual(f.control("init")["result"],"WORK_READY")
        receipt,=get(f.p.root/"slice-route.json")["sourceBaselines"].values()
        first,second=receipt["samples"]
        self.assertNotEqual(first["path"],second["path"])
        self.assertEqual(first["witness"],second["witness"])
        (f.p.root/second["path"]).write_text("{}")
        self.assertIn("frozen input changed",f.control("resume",code=2))

    def test_repeated_measurements_precede_inheritance_of_tolerated_layout(self):
        f = fixture.checks.LayoutChecks()
        f.setUp()
        f.spec["layoutChecks"]["tolerancePx"] = 8

        def measurement():
            observed = fidelity_checks.observe(None, f.spec, "source", {}, f.source, None)
            ref = source_reference.snapshot(f.spec, {}, {}, observed)
            return dict(reference=ref, observedSha256="same", sourceHits=[], semantics={})

        first = measurement()
        f.source["children"][0]["bounds"][0] += 1
        second = measurement()
        self.assertFalse(source_reference.differences(first["reference"], second["reference"], None, None))
        spec = dict(id="view", plannedCaseId="view", input={}, channels=["logic"], actions=[])
        cfg = dict(policy=dict(sourceSamples=2))
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            response = dict(sourceSha256=gov.digest({}))
            put(root / "original", response)
            receipt = dict(path="original", reference=deepcopy(first["reference"]))
            prior = dict(view=dict(root=root, receipt=receipt, values=None))
            with patch.object(slice_planning.project_probe, "execute") as probe, patch.object(
                    slice_planning.evidence, "source_baseline", side_effect=[first, second]):
                probe.return_value.returncode = 0
                probe.return_value.stdout = (root / "original").read_bytes()
                with self.assertRaisesRegex(ValueError, "unstable source sample"):
                    slice_planning._series(cfg, root, root, root, dict(sources={}), {}, spec, set(), {}, prior)

    def test_invalid_sampling_policy(self):
        for count in (0,-1,True,1.5,"2"):
            with self.assertRaises(ValueError):
                source_reference.sample_count(dict(policy=dict(sourceSamples=count)))

    def test_single_source_drift_prevents_attempt_and_stable_source_is_replayed(self):
        for drift in (True,False):
            f=fixture.runs.FidelityRun()
            self.addCleanup(f.doCleanups)
            flow,cfg,case=f.prepare_single(["tree"])
            cfg["policy"]["sourceSamples"]=2
            cfg["metricPolicy"]=dict(rules=[dict(goals=[fixture.position(component="title")])])
            if drift:
                probe=flow.profile.parent/"probe.py"
                probe.write_text(probe.read_text().replace("selected=bool(original)",
                    'selected=bool(original) or "sample-01" in Path.cwd().parts'))
            put(flow.profile,cfg)
            put(flow.cases,[case])
            result=fixture.runs.single.x2x.execute(flow.profile,flow.out)
            self.assertEqual(result["status"],"BLOCKED" if drift else "PASS",result)
            self.assertEqual(len(get(flow.out/"baseline/source-samples.json")["samples"]),2)
            if drift:
                self.assertEqual(result["route"],"SOURCE")
                self.assertFalse((flow.out/"attempt-01").exists())
            else:
                report = assessment.run(flow.out)
                self.assertEqual(report["evidenceStatus"],"CURRENT")
                self.assertEqual(report["engineering"]["sourceSampleCounts"], {case["id"]: 2})
                changed = flow.out/"sample-01/source/cases"/case["id"]/"response.json"
                changed.write_text("{}")
                self.assertNotEqual(assessment.run(flow.out)["evidenceStatus"], "CURRENT")

    def test_optional_source_build_drift_blocks_logic_only_migration(self):
        f = fixture.runs.FidelityRun()
        self.addCleanup(f.doCleanups)
        flow, cfg, case = f.prepare_single([])
        del case["layoutChecks"]
        cfg["policy"]["sourceSamples"] = 2
        probe = flow.profile.parent / "probe.py"
        probe.write_text(fixture.runs.single.PROBE.split('    if mode.startswith("tree-")')[0].replace(
            "hashlib.sha256(app).hexdigest()", '"a"*64 if "sample-01" in Path.cwd().parts else "b"*64')
            + "print(json.dumps(response))\n")
        put(flow.profile, cfg)
        put(flow.cases, [case])
        result = fixture.runs.single.x2x.execute(flow.profile, flow.out)
        self.assertEqual(result["status"], "BLOCKED", result)
        self.assertEqual(result["sourceDrift"], {case["id"]: ["build"]})
        self.assertFalse((flow.out / "attempt-01").exists())

    def test_project_threshold_can_tighten_across_runs_but_never_relax(self):
        f = fixture.runs.FidelityRun()
        self.addCleanup(f.doCleanups)
        flow, cfg, case = f.prepare_single(["tree"])
        goal = fixture.position(component="title", threshold=12)
        cfg["metricPolicy"] = dict(rules=[dict(goals=[goal])])
        put(flow.profile, cfg)
        put(flow.cases, [case])
        run = fixture.runs.single.x2x.execute
        self.assertEqual(run(flow.profile, flow.out)["status"], "PASS")
        report = flow.profile.parent/"report.json"
        put(report, assessment.run(flow.out))
        profile = flow.profile.parent/"new.json"
        goal["threshold"] = 13
        put(profile, cfg)
        with self.assertRaises(ValueError):
            run(profile, flow.out.parent/"weaker", from_assessment=report)
        goal["threshold"] = 10
        put(profile, cfg)
        child = flow.out.parent/"stronger"
        self.assertEqual(run(profile, child, from_assessment=report)["status"], "PASS")
        self.assertEqual(get(child/"test-design.json")["cases"][0]["acceptanceGoals"][0]["threshold"], 10)
