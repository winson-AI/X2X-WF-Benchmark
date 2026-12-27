"""End-to-end metric policy, history and repeated target executions."""
from copy import deepcopy
import unittest

from test_metric_closure import row, preview, fixture, assessment, put
import acceptance_goals as goals
import metric_closure
import metric_policy
import governance as gov
import iteration


class Workflow(unittest.TestCase):
    def test_new_goal_keeps_old_best_without_synthesizing_a_build(self):
        a, b, c = row("a", 2), row("b", 9), row("c", 6, 3)
        preview(None, a)
        preview(a, b)
        result = preview(b, c)
        self.assertEqual(result["decision"], "BEHIND")
        self.assertEqual(result["metricHistory"]["0"]["bestBuild"], "a")
        self.assertEqual(result["metricHistory"]["1"]["first"], 3)
        self.assertEqual([p["build"] for p in result["candidates"]], ["c"])

    def test_changed_source_starts_new_initial(self):
        rule = fixture.position()
        rounds = []
        last = None
        for build, value in (("a", 8), ("b", 1)):
            r = dict(row(build, value), source=build)
            r["goals"] = dict(alignment=dict(rule, unit="px", operator="<=", **r["goals"]["0"]))
            preview(last, r)
            last = r
            rounds.append(dict(final=True, outcomes={"p":r}))
        paths = [dict(id="p", status="PASS", acceptanceGoals=[rule],
                      goalHistory=goals.history(rounds)["p"])]
        self.assertEqual(metric_closure.matrix(paths, True)["rows"][0]["initial"], 1)

    def test_repair_revision_cannot_weaken_acceptance(self):
        old = fixture.position(repair=dict(hypothesis="parent", reduction=3, targetRef="view"))
        new = deepcopy(old)
        new["repair"]["hypothesis"] = "spacing"
        def retained(rule):
            return iteration.retains(dict(acceptanceGoals=[old]), dict(acceptanceGoals=[rule]))
        self.assertTrue(retained(new))
        self.assertFalse(retained(dict(new, threshold=2)))
        self.assertFalse(retained(dict(new, repair=dict(new["repair"], targetRef="other"))))

    def test_single_repeats_formal_build(self):
        from unittest.mock import patch
        f = fixture.Goals()
        self.addCleanup(f.doCleanups)
        def write(path, data):
            if isinstance(data, dict) and "plugins" in data:
                data.setdefault("policy", {}).update(targetSamples=2, finalSamples=3)
            put(path, data)
        with patch.object(fixture, "put", side_effect=write):
            flow, result = f.single_run(2)
        self.assertEqual(result["status"], "PASS", result)
        attempt = flow.out / "attempt-02"
        self.assertFalse((attempt / "sample-02/target/build").exists())
        report = assessment.run(flow.out)
        self.assertEqual(report["paths"][0]["goalHistory"][-1]["goals"]["image"]["samples"], [0]*3)
        self.assertEqual(report["evidenceStatus"], "CURRENT", report.get("issues"))
        (attempt / "sample-02/target/cases/CASE-1/response.json").write_text("{}")
        self.assertEqual(assessment.run(flow.out)["evidenceStatus"], "STALE")

    def test_engineering_scope_expands_each_source_point(self):
        rules = [dict(id=k, metric=m, threshold=0) for k, m in (
            ("paint", "maxDelta"), ("layout", "maxSizeDelta"), ("delay", "checkpointDeltaMs"))]
        case = dict(id="p", ui=True, actions=[{}], actionChecks=[dict(id="tap")],
                    visualChecks=dict(frames=[dict(id="busy")]),
                    layoutChecks=dict(components=[dict(id="title"), dict(id="title", step="tap")]))
        cfg = dict(metricPolicy=dict(coverage=rules))
        planned, = metric_policy.apply(cfg, [deepcopy(case)], None, {})
        goals.validate(planned, ["screenshot", "after"])
        ids = {g["id"] for g in planned["acceptanceGoals"]}
        self.assertEqual(len(ids), 6)
        case["layoutChecks"]["components"].reverse()
        again, = metric_policy.apply(cfg, [deepcopy(case)], None, {})
        self.assertEqual(ids, {g["id"] for g in again["acceptanceGoals"]})
        for field in ("actionChecks", "visualChecks", "layoutChecks"):
            broken = deepcopy(case)
            del broken[field]
            with self.assertRaises(ValueError):
                metric_policy.apply(cfg, [broken], None, {})

    def test_unplanned_interactive_source_blocks(self):
        import metric_coverage
        rule = dict(id="controls", select=dict(interactive=True), metric="maxSizeDelta", threshold=0)
        case = dict(id="case", layoutChecks=fixture.runs.layout())
        metric_policy.apply(dict(metricPolicy=dict(coverage=[rule])), [case], None, {})
        tree = dict(id="result", role="button", bounds=[0,0,2,2], clickable=True)
        metric_coverage.reconcile(case, tree, {}, None)
        with self.assertRaisesRegex(ValueError, "uncovered source"):
            metric_coverage.reconcile(case, dict(tree, id="extra"), {}, None)

    def test_method_switch_keeps_verified_span_and_miss_count_per_method(self):
        rule = dict(method="padding", targetRef="view", hypothesis="spacing", reduction=4,
                    alternatives=[dict(method="width", targetRef="view", hypothesis="size", reduction=3)])
        prior = None
        for build, value in zip("abcd", [9,8,7,6]):
            case = row(build, value)
            case["spans"] = dict(view=dict(path="view", file=build, snippet=build))
            case["goals"]["0"]["repair"] = rule
            report = preview(prior, case)
            if build == "c":
                effect = report["effects"]["0"]
                self.assertEqual(effect["action"], "SWITCH_METHOD")
                self.assertEqual(effect["edit"][0]["span"]["snippet"], "b")
                self.assertEqual(case["strategies"]["0"]["method"], "width")
            prior = case
        self.assertEqual(report["effects"]["0"]["consecutiveMisses"], 1)
        with self.assertRaises(ValueError):
            goals.validate(dict(acceptanceGoals=[fixture.position(repair=rule)],
                                layoutChecks=fixture.runs.layout()), [])

    def test_slice_repeated_measurements(self):
        import evidence
        f = fixture.runs.FidelityRun()
        self.addCleanup(f.doCleanups)
        flow = f.slice()
        flow.spec["channels"].append("tree")
        flow.spec.update(layoutChecks=fixture.runs.layout(), acceptanceGoals=[fixture.position(component="title")])
        tree = dict(id="result", role="text", bounds=[0,0,4,4])
        for side, rec in flow.pair.items():
            rec["tree"] = flow.store(side, tree)
        target = flow.pair["target"]
        repeat = dict(target, runId="repeat", tree=flow.store("extra", tree))
        def route(extras):
            return evidence.evaluate(flow.root, dict(paths=[flow.spec], targetSamples=2), flow.check,
                                     "v", {"path":dict(flow.pair, targetRepeats=extras)}, set())["path"]
        result = route([repeat])
        self.assertIsNone(result["route"], result)
        self.assertEqual(goals.collect(result["results"])["alignment"]["samples"], [0, 0])
        for invalid in ([], [target], [dict(repeat, build=flow.pair["source"]["build"])],
                        [dict(repeat, buildSha256="0"*64)], [dict(repeat, tree=target["tree"])]):
            self.assertEqual(route(invalid)["route"], "TEST")
        bad = dict(repeat, tree=flow.store("bad", dict(tree, bounds=[2,0,6,4])))
        self.assertEqual(route([bad])["route"], "IMPLEMENTATION")

    def test_repeat_policy_and_worst_sample(self):
        import stability
        for value in (True, 0, 1.5, "3"):
            with self.assertRaises(ValueError):
                stability.policy(dict(policy=dict(targetSamples=value)))
        series = [row("a", v)["goals"] for v in (1,0,0)]
        stability.combine(series)
        goal = series[-1]["0"]
        self.assertTrue(stability.valid(goal, 3))
        self.assertEqual(goal["value"], 1)
        self.assertFalse(stability.valid(dict(goal, value=0), 3))

    def test_drifted_metric_alone_gets_new_basis(self):
        a, b = row("a", 4, 2), row("b", 3, 5)
        for r in (a, b):
            r["goals"]["0"]["sourceBasis"] = r["build"]
            r["goals"]["1"]["sourceBasis"] = "stable"
        preview(None, a)
        report = preview(a, b)
        self.assertEqual(report["metricHistory"]["0"]["first"], 3)
        self.assertEqual(report["metricHistory"]["1"]["bestBuild"], "a")
        self.assertEqual(report["regressed"], ["1"])

    def test_tightening_bound_recomputes_best_and_never_credits_progress(self):
        a, b = row("a", 2), row("b", 2)
        preview(None, a)
        b["goals"]["0"].update(threshold=0, excess=2)
        report = preview(a, b)
        self.assertEqual(report["metricHistory"]["0"]["bestExcess"], 2)
        self.assertEqual(report["decision"], "BASELINE")

    def test_rule_cannot_drop_future_cases(self):
        import metric_coverage
        metric_coverage.retain_scopes({"controls": ["a"]}, {"controls": []})
        for proposed in ({}, {"controls": ["a"]}):
            with self.assertRaisesRegex(ValueError, "narrowed"):
                metric_coverage.retain_scopes({"controls": []}, proposed)

    def test_threshold_change_resets_only_its_own_prediction(self):
        a, b = row("a", 6, 7), row("b", 1, 1)
        preview(None, a)
        b["goals"]["0"].update(threshold=0, excess=1, status="FAIL")
        report = preview(a, b)
        self.assertEqual(report["effects"]["0"]["status"], "UNVERIFIED")
        self.assertEqual(report["effects"]["1"]["status"], "SUPPORTED")

    def test_same_case_extended_checks_keep_only_matching_source_basis(self):
        a, b = row("a", 4, 7), row("b", 3, 6)
        for r in (a, b):
            r.update(sampleIdentity="sample", metricIdentity=r["build"])
            r["goals"]["0"]["sourceBasis"] = "same"
            r["goals"]["1"]["sourceBasis"] = r["build"]
        preview(None, a)
        inherited = iteration._passed_metrics(dict(outcomes={"p":dict(a, status="PASS", refs={"raw":1})}))
        self.assertNotIn("refs", inherited["p"])
        report = preview(inherited["p"], b)
        self.assertEqual(report["metricHistory"]["0"]["first"], 4)
        self.assertEqual(report["metricHistory"]["1"]["first"], 6)
        self.assertFalse(report["verifiedEdit"])

    def test_channel_only_source_cases_cannot_escape_project_scope(self):
        for metric, channel, declared in (
            ("maxDelta", "screenshot", dict(visualChecks={})),
            ("maxDelta", "video", dict(visualChecks=dict(frames=[dict(id="busy")]))),
            ("maxSizeDelta", "tree", dict(layoutChecks=fixture.runs.layout())),
        ):
            rules = [dict(id="scope", metric=metric, threshold=0)]
            second = dict(id="extra", channels=[channel])
            if channel == "video":
                second["visualChecks"] = {}
            with self.subTest(channel=channel), self.assertRaisesRegex(ValueError, "missing source"):
                metric_policy.apply(dict(metricPolicy=dict(coverage=rules)),
                                    [dict(id="first", **declared), second], None, {})

    def test_extension_preserves_comparable_transitions_and_later_regression_guard(self):
        previous = None
        for r in (row("a", 2), row("b", 9), row("c", 6, 3), row("d", 5, 2)):
            report = preview(previous, r)
            if r["build"] == "c":
                self.assertEqual(report["transitions"]["0"]["before"], "OVER")
                self.assertIsNone(report["transitions"]["1"]["before"])
            previous = r
        self.assertEqual(report["behindMetrics"], ["0"])
        self.assertEqual(report["decision"], "BEHIND")
        self.assertEqual(preview(previous, row("e", 1, 1))["decision"], "IMPROVED")

    def test_revised_prediction_does_not_inherit_misses_by_name(self):
        previous = None
        for build, value, hypothesis in (("a", 9, "one"), ("b", 8, "two"), ("c", 7, "two")):
            current = row(build, value)
            current["goals"]["0"]["repair"] = dict(method="size", hypothesis=hypothesis, reduction=3)
            report = preview(previous, current)
            previous = current
        self.assertEqual(report["effects"]["0"]["consecutiveMisses"], 1)
        self.assertEqual(report["effects"]["0"]["action"], "CHECK_CAUSE")

    def test_span_feedback_does_not_credit_unrelated_edits(self):
        a, b = row("a", 6), row("b", 3)
        for r in (a, b):
            r["goals"]["0"]["repair"] = dict(targetRef="view", hypothesis="size", reduction=1)
            r["spans"] = dict(view=dict(path="view", file=r["build"], snippet="unchanged"))
        preview(None, a)
        result = preview(a, b)["effects"]["0"]
        self.assertFalse(result["spanChanged"])
        self.assertEqual(result["status"], "UNVERIFIED")
        self.assertNotIn("edit", result)

    def test_one_measurement_contract_per_series(self):
        import stability
        a = dict(row("a", 1)["goals"]["0"], sourceBasis="a")
        for patch in (dict(sourceBasis="b"), dict(threshold=2), dict(samples=[1])):
            with self.assertRaises(ValueError):
                stability.combine([{"0":a}, {"0":dict(a, **patch)}])
            self.assertFalse(stability.matches(dict(a, samples=[1, 1]), [a, dict(a, **patch)], 2))
        self.assertFalse(stability.valid(dict(a, value=True, samples=[1])))

    def test_multiple_sampled_cases_recheck_each_delivery_receipt(self):
        from pathlib import Path
        from tempfile import TemporaryDirectory
        import delivery_review
        import repair_context
        specs, samples, outcomes = [], [{}, {}], {}
        with TemporaryDirectory() as folder:
            root = Path(folder)
            record = dict(files={}, mapping={})
            def seal(path, data):
                file = root / path
                file.parent.mkdir(parents=True, exist_ok=True)
                put(file, data)
                record["files"][path] = gov.sha(file)
            seal("acceptance-policy.json", dict(policy=dict(finalSamples=2)))
            seal("baseline/source/build/response.json", dict(buildSha256="baseline"))
            seal("attempt-01/target/build/response.json", dict(buildSha256="build"))
            for pid in ("first", "second"):
                rule = fixture.position()
                spec = dict(id=pid, acceptanceGoals=[rule])
                specs.append(spec)
                goal = dict(rule, unit="px", operator="<=", value=0, status="PASS", excess=0, sourceBasis=pid)
                for sample in samples:
                    sample[pid] = {"alignment":goal}
                r = dict(row("build", 0), identity=gov.digest(spec), fileBasis=repair_context.file_basis({pid:"hash"}),
                         goals=dict(alignment=dict(goal, samples=[0,0])))
                record["files"]["target/" + pid] = "hash"
                record["mapping"][pid] = [pid]
                preview(None, r)
                outcomes[pid] = r
            seal("verification-history.json", dict(rounds=[dict(final=True, outcomes=outcomes)]))
            def issues():
                seal("attempt-01/stability.json", dict(required=2, passed=True, samples=samples))
                return delivery_review._metric_issues(root, record, specs, "attempt-01")
            self.assertFalse(issues())
            samples[1]["second"]["alignment"] = dict(goal, sourceBasis="other")
            self.assertEqual(set(issues()), {"second"})
