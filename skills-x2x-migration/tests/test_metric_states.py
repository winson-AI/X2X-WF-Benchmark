"""Check state, sampling and strategy continuity across actual preview decisions."""
from copy import deepcopy
import unittest

from test_metric_convergence import scenario, observe, row, preview, fidelity, acceptance_goals, stability
import metric_closure
import repair_context


def measure(case, start, middle):
    source = observe(case, "source", before=True)
    target = observe(case, "target", middle, before=True)
    target["timeline"][0] = observe(case, "target", start, before=True)["timeline"][0]
    return fidelity.compare(case, source, target)


def timed(build, start, middle):
    result = row(build, max(start, middle))
    result["goals"] = acceptance_goals.collect(measure(scenario(), start, middle))
    return result


def sampled(build, *values):
    result = row(build, max(values))
    result["goals"]["0"].update(requiredSamples=len(values), samples=list(values))
    return result


class StateMetrics(unittest.TestCase):
    def test_peak_improvement_must_not_hide_new_local_failure(self):
        a, b = timed("a", 8, 0), timed("b", 5, 4)
        preview(None, a)
        report = preview(a, b)
        self.assertEqual(report["decision"], "REGRESSED")
        key, = report["regressed"]
        self.assertEqual(report["regressedStates"][key], ["step:open"])
        self.assertEqual(report["metricHistory"][key]["states"]["step:open"]["best"], 0)
        self.assertTrue(repair_context.needs_diagnosis(b))
        self.assertNotEqual(report["effects"][key]["action"], "CONTINUE")
        self.assertIn("a", [p["build"] for p in report["candidates"]])

    def test_count_change_cannot_earn_gain_or_replace_stronger_history(self):
        a, b, c = sampled("a", 1,1,8), sampled("b", 2), sampled("c", 3,4,5)
        preview(None, a)
        result = preview(a,b)
        self.assertNotEqual(result["decision"], "IMPROVED")
        self.assertIsNone(result["effects"]["0"]["actualReduction"])
        self.assertEqual(result["metricHistory"]["0"]["first"], 2)
        follow = preview(b,c)
        self.assertEqual(follow["metricHistory"]["0"]["first"], 8)
        self.assertEqual(follow["metricHistory"]["0"]["best"], 5)
        self.assertIsNone(follow["effects"]["0"]["actualReduction"])

    def test_revised_forecast_retains_successful_alternative(self):
        prior = None
        for build, value, forecast in (("a",8,3),("b",7,3),("c",3,4)):
            r = row(build,value)
            r["goals"]["0"].update(minImprovement=2,repair=dict(method="m1",hypothesis="spacing",
                reduction=forecast,alternatives=[dict(method="m2",hypothesis="size",reduction=2)]))
            report = preview(prior,r)
            prior = r
        self.assertEqual(report["effects"]["0"]["method"], "m2")
        self.assertEqual(report["strategies"]["0"]["action"], "CONTINUE")
        self.assertEqual(report["strategies"]["0"]["method"], "m2")

    def test_extension_keeps_new_path_failure(self):
        a,b = row("a",8),row("b",3,2)
        b["differences"] = [dict(dimension="Path",channel="actionChecks",kind="state")]
        preview(None,a)
        report = preview(a,b)
        self.assertEqual(report["decision"], "REGRESSED")
        self.assertEqual(report["newFailures"], ["actionChecks"])
        self.assertTrue(repair_context.needs_diagnosis(b))

    def test_transition_uses_last_trusted_value(self):
        a,b,c = row("a",8), row("a",0,3), row("c",5,2)
        preview(None,a)
        preview(a,b)
        result = preview(b,c)
        self.assertEqual(result["decision"], "IMPROVED")
        self.assertEqual(result["transitions"]["0"], dict(before="OVER",after="OVER"))

    def test_tighter_state_bound_is_additive_and_requires_source_presence(self):
        case = scenario()
        rule = dict(id="tight", component="confirm", dimension="DOM", phase="transition",
                    step="open", metric="maxPositionDelta", threshold=0)
        case["acceptanceGoals"].append(rule)
        fidelity.validate(case)
        report = measure(case,1,1)
        goals = acceptance_goals.collect(report)
        self.assertEqual([k for k,g in goals.items() if g["status"] == "FAIL"], ["tight"])
        self.assertEqual(goals["tight"]["stateSamples"], {"step:open":[1]})
        rule["step"] = "close"
        with self.assertRaisesRegex(ValueError,"unobserved source checkpoint"):
            observe(case,"source")
        rule["step"] = "unknown"
        with self.assertRaisesRegex(ValueError,"timeline selector"):
            fidelity.validate(case)
        rule.pop("step")
        rule["phase"] = "before"
        fidelity.validate(case)
        self.assertEqual(acceptance_goals.collect(measure(case,1,0))["tight"]["status"], "FAIL")

    def test_repeated_states_are_bound_to_the_actual_sample_and_formal_proof(self):
        case = scenario()
        series = [timed("a",1,0)["goals"],timed("a",0,1)["goals"]]
        raw = deepcopy(series)
        stability.combine(series,2)
        key, = [k for k,g in series[-1].items() if g.get("phase")]
        goal = series[-1][key]
        self.assertEqual(goal["stateSamples"], {"before":[1,0],"step:open":[0,1]})
        self.assertTrue(stability.matches(goal,[s[key] for s in raw],2))
        self.assertFalse(stability.matches(goal,[s[key] for s in reversed(raw)],2))
        r = dict(row("a",1), goals=series[-1])
        preview(None,r)
        batch = dict(final=True,outcomes={"visit":r})
        self.assertFalse(metric_closure.incomplete([case],batch))
        for invalid in ({}, {"before":[1,1]}, {"before":[1,False],"step:open":[1,1]},
                        {"before":[0,0],"step:open":[0,1]}):
            goal["stateSamples"] = invalid
            self.assertEqual(metric_closure.incomplete([case],batch), ["visit"])

    def test_sampling_change_keeps_path_diagnosis(self):
        a,b = sampled("a",8),sampled("b",2,2)
        preview(None,a)
        b["differences"] = [dict(channel="behavior",dimension="Path",kind="write")]
        result = preview(a,b)
        self.assertEqual(result["decision"], "REGRESSED")
        self.assertEqual(result["newFailures"], ["behavior"])
        self.assertIsNone(result["effects"]["0"]["actualReduction"])

    def test_scope_change_does_not_leak_measurements_between_layers(self):
        a,b = sampled("a",8,8), sampled("b",2)
        for r in (a,b):
            r.update(sampleIdentity="case",metricIdentity=r["build"])
            r["goals"]["0"]["sourceBasis"] = "fixed"
        preview(None,a)
        report = preview(a,b)
        self.assertEqual(report["metricHistory"]["0"]["first"],2)
        self.assertFalse(report["verifiedEdit"])

    def test_return_to_stronger_protocol_detects_regression(self):
        a,b,c = sampled("a",2,2),sampled("b",8),sampled("c",4,3)
        preview(None,a)
        preview(a,b)
        report = preview(b,c)
        self.assertEqual(report["decision"],"REGRESSED")
        self.assertEqual(report["metricHistory"]["0"]["best"],2)
        self.assertNotIn("metricLayers",report["metricLayers"]["1"]["preview"])

    def test_missing_reading_preserves_method_without_confirming_prediction(self):
        prior = None
        for build, value in zip("abcd",(8,7,None,3)):
            r = row(build,value or 4)
            if value is None:
                r["goals"]["0"].update(value=None,excess=None)
            options = [dict(method="m2",hypothesis="size",reduction=2),
                       dict(method="m3",hypothesis="align",reduction=3)]
            if build == "d":
                options.reverse()
            r["goals"]["0"].update(minImprovement=2,repair=dict(method="m1",hypothesis="spacing",
                reduction=3,alternatives=options))
            report = preview(prior,r)
            prior = r
        self.assertEqual(report["strategies"]["0"]["method"],"m2")
        self.assertEqual(report["strategies"]["0"]["methodIndex"],2)
        self.assertFalse(report["effects"])

    def test_assessment_exposes_state_regression_and_affected_slice(self):
        a,b = timed("a",8,0),timed("b",5,4)
        preview(None,a)
        preview(a,b)
        rounds = [dict(final=False,outcomes={"visit":r}) for r in (a,b)]
        path = dict(scenario(),status="FAIL",sliceId="part",goalHistory=acceptance_goals.history(rounds)["visit"])
        matrix = metric_closure.matrix([path],False)
        self.assertEqual(matrix["regressed"],1)
        self.assertEqual(matrix["affectedSlices"],["part"])
        self.assertFalse(matrix["converged"])
        record, = [item for item in matrix["rows"] if item["regressed"]]
        self.assertEqual(record["regressedStates"],["step:open"])

    def test_knowledge_supplement_only_resets_affected_measurement_history(self):
        import iteration
        context = dict(metricHistory={"a":{"build":"one"},"b":{"build":"two"}},sourceReference={"a":"pin"})
        iteration._apply_supplement(context, dict(affected={"a":["target"]}))
        self.assertEqual(context["metricHistory"],{"b":{"build":"two"}})
        self.assertEqual(context["sourceReference"],{"a":"pin"})

    def test_unverified_round_cannot_hide_a_new_business_failure(self):
        a,b,c = row("a",8),row("a",5),row("b",3)
        b["differences"] = c["differences"] = [dict(channel="behavior",kind="state")]
        preview(None,a)
        preview(a,b)
        report = preview(b,c)
        self.assertEqual(report["decision"], "REGRESSED")
        self.assertEqual(report["newFailures"], ["behavior"])

    def test_same_peak_cannot_mask_reordered_states_in_delivery(self):
        current = timed("a", 0, 1)
        preview(None, current)
        batch = dict(final=True, outcomes={"visit": current})
        self.assertFalse(metric_closure.incomplete([scenario()], batch))
        goal, = [g for g in current["goals"].values() if "stateSamples" in g]
        goal["stateSamples"] = {"before": [1], "step:open": [0]}
        self.assertEqual(metric_closure.incomplete([scenario()], batch), ["visit"])

    def test_repeated_delivery_binds_layer_and_order_even_with_same_summary(self):
        case = scenario()
        reports = [timed("a", v, v)["goals"] for v in (0, 1)]
        stability.combine(reports, 2)
        current = dict(row("a", 1), goals=reports[-1])
        proof = preview(None, current)
        batch = dict(final=True, outcomes={"visit": current})
        self.assertFalse(metric_closure.incomplete([case], batch))
        proof["sampleLayer"] = "1"
        self.assertEqual(metric_closure.incomplete([case], batch), ["visit"])
        proof["sampleLayer"] = "2"
        goal, = [g for g in current["goals"].values() if "stateSamples" in g]
        for series in [goal["samples"], *goal["stateSamples"].values()]:
            series.reverse()
        self.assertTrue(stability.valid(goal))
        self.assertEqual(metric_closure.incomplete([case], batch), ["visit"])

    def test_same_build_swapping_states_cannot_earn_strategy_credit(self):
        a, b, c = timed("a", 8, 0), timed("a", 0, 8), timed("c", 1, 4)
        preview(None, a)
        preview(a, b)
        result = preview(b, c)
        effect, = result["effects"].values()
        self.assertEqual(result["decision"], "REGRESSED")
        self.assertIsNone(effect["actualReduction"])
        self.assertEqual(effect["status"], "UNVERIFIED")

    def test_repackaging_trusted_code_after_interruption_is_not_an_edit(self):
        a, b, c = sampled("a", 8, 8), sampled("b", 3), sampled("c", 2, 2)
        b["goals"]["0"]["requiredSamples"] = 2
        c["code"] = a["code"]
        preview(None, a)
        preview(a, b)
        result = preview(b, c)
        self.assertFalse(result["verifiedEdit"])
        self.assertEqual(result["metricHistory"]["0"]["last"], 8)
        self.assertEqual(result["decision"], "UNVERIFIED")

    def test_extension_detects_local_regression_without_granting_progress(self):
        a, b = timed("a", 8, 0), timed("b", 5, 4)
        for r in (a, b):
            r.update(sampleIdentity="same-case", metricIdentity=r["build"])
        preview(None, a)
        result = preview(a, b)
        self.assertFalse(result["verifiedEdit"])
        self.assertEqual(result["decision"], "REGRESSED")
        self.assertEqual(list(result["regressedStates"].values()), [["step:open"]])
        self.assertIsNone(next(iter(result["effects"].values()))["actualReduction"])

    def test_scope_extension_keeps_other_sampling_layers(self):
        a, b, c = sampled("a", 4, 3), sampled("b", 8), sampled("c", 5, 2)
        for r in (a, b, c):
            r.update(sampleIdentity="same-case", metricIdentity="old" if r is a else "extended")
            r["goals"]["0"]["sourceBasis"] = "fixed"
        preview(None, a)
        preview(a, b)
        result = preview(b, c)
        self.assertEqual(result["metricHistory"]["0"]["first"], 4)
        self.assertEqual(result["decision"], "REGRESSED")
        self.assertFalse(result["verifiedEdit"])

    def test_removed_method_cannot_silently_restart_exhausted_plan(self):
        prior = None
        for i, value in enumerate((8, 7, 3)):
            r = row(str(i), value)
            rule = dict(method="spacing", hypothesis="pad", reduction=3)
            if i < 2:
                rule["alternatives"] = [dict(method="width", hypothesis="size", reduction=2)]
            r["goals"]["0"].update(minImprovement=2, repair=rule)
            result = preview(prior, r)
            prior = r
        self.assertTrue(repair_context.needs_diagnosis(r))
        self.assertEqual(result["strategies"]["0"]["action"], "CHANGE_STRATEGY")
        self.assertEqual(result["effects"]["0"]["method"], "width")

    def test_temporary_pass_preserves_method_until_path_is_resolved(self):
        prior = None
        for i, value in enumerate((8, 7, 1, 6)):
            r = row(str(i), value, 5) if i >= 2 else row(str(i), value)
            r["goals"]["0"].update(minImprovement=2, repair=dict(method="first", hypothesis="spacing",
                reduction=3, alternatives=[dict(method="second", hypothesis="size", reduction=2)]))
            result = preview(prior, r)
            prior = r
        self.assertEqual(result["decision"], "REGRESSED")
        self.assertEqual(result["strategies"]["0"]["method"], "second")
        self.assertNotIn("0", result["effects"])
