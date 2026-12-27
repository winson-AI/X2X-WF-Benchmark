"""Controller acceptance, repeated evidence and repair decisions for both metric directions."""
from copy import deepcopy
from pathlib import Path
import tempfile
from fractions import Fraction
import unittest
from unittest.mock import patch

from test_metric_closure import fixture, preview, put, row, assessment
import acceptance_goals as goals
import fidelity_checks as fidelity
import governance as gov
import metric_closure
import metric_contract
import metric_history
import metric_policy
import preview_control
import source_reference
import stability


def agreement(**fields):
    return dict(fixture.pixels(metric="pixelAgreementRatio", threshold=.75), **fields)


def candidate(build, value, **fields):
    data = row(build, 1)
    rule = agreement(operator=">", **fields)
    status = "PASS" if metric_policy.passes(rule, value) else "FAIL"
    data.update(status=status, goals=dict(image=dict(rule, status=status, value=value,
                                                     unit="ratio", excess=metric_policy.gap(rule, value))))
    return data


class MetricDirections(unittest.TestCase):
    def test_catalogue_defaults_and_tightening(self):
        for name, (dimension, _, unit, limit, *_) in metric_policy.METRICS.items():
            d = metric_contract.METRICS[name]
            self.assertEqual((dimension, unit, limit), (d["dimension"], d["unit"], d["range"][1]))
            self.assertEqual(metric_policy.operator(dict(metric=name)), d["operator"])
        original = agreement()
        for new, ok in [(dict(operator=">"), True), (dict(operator="<="), False),
                        (dict(threshold=.5), False), (dict(threshold=.8), True)]:
            self.assertEqual(metric_policy.retains([original], [dict(original, **new)]), ok)
        self.assertFalse(metric_policy.retains([agreement(operator=">")], [original]))
        self.assertTrue(metric_policy.retains([agreement(operator=">")], [agreement(threshold=.8)]))
        cfg = dict(metricPolicy=dict(coverage=[dict(id="image", metric="pixelAgreementRatio",
                                                     operator=">", threshold=.75)]))
        spec, = metric_policy.apply(cfg, [dict(id="a", visualChecks={})], None, {})
        goals.validate(spec, ["screenshot"])
        self.assertEqual(spec["acceptanceGoals"][0]["operator"], ">")
        for bad in [agreement(operator="<"), agreement(operator=">", threshold=1),
                    agreement(threshold=1.1), fixture.pixels(operator="<")]:
            with self.assertRaises(ValueError):
                goals.validate(dict(spec, acceptanceGoals=[bad]), ["screenshot"])

    def test_mixed_units_require_pinned_normalization(self):
        weights = dict(maxDelta=1, changedPixelRatio=1)
        raw = dict(weights=weights, unit="ms", sha256="a"*64)
        normalized = dict(raw, normalization=dict(maxDelta=255, changedPixelRatio=1), unit="score")
        for invalid in [raw, dict(raw, unit="ratio"), dict(raw, weights=dict(maxDelta=1)),
                        dict(raw, unit="ratio", weights=dict(changedPixelRatio=1, pixelAgreementRatio=1)),
                        dict(normalized, normalization=dict(maxDelta=255)), dict(normalized, unit="ratio"),
                        dict(normalized, normalization=dict(maxDelta=0, changedPixelRatio=1))]:
            with self.subTest(invalid=invalid), self.assertRaises(ValueError):
                metric_policy.validate_provider(invalid)
        with tempfile.TemporaryDirectory() as dirname:
            f = Path(dirname) / "catalog.json"
            definition = {k: v for k, v in normalized.items() if k != "sha256"}
            put(f, dict(visualError=definition))
            cfg = dict(metricPolicy=dict(providers=[dict(path=f.name, sha256=gov.sha(f))]))
            spec = dict(id="a", visualChecks={}, acceptanceGoals=[fixture.pixels(metric="visualError", threshold=.5)])
            metric_policy.apply(cfg, [spec], f.parent, {})
            goals.validate(spec, ["screenshot"])
            goal, = spec["acceptanceGoals"]
            self.assertEqual(metric_policy.measure(goal, dict(maxDelta=255, changedPixelRatio=.01)), .505)
            self.assertIsNone(metric_policy.measure(goal, dict(maxDelta=255)))
            for name in ("ssim", "text", "keyPathPass"):
                put(f, {name: definition})
                cfg["metricPolicy"]["providers"][0]["sha256"] = gov.sha(f)
                with self.assertRaises(ValueError):
                    metric_policy.apply(cfg, [], f.parent, {})

    def test_provider_output_keeps_raw_unit_range_unless_normalized(self):
        for name, unit, limit in (("maxDelta", "channel", 255), ("changedPixelRatio", "ratio", 1),
                                  ("pixelAgreementRatio", "ratio", 1)):
            prov = dict(weights={name: 2}, unit=unit, sha256="b"*64)
            with self.assertRaisesRegex(ValueError, "unit range"):
                metric_policy.validate_provider(prov)
            scaled = dict(prov, unit="score", normalization={name: limit})
            metric_policy.validate_provider(scaled)
            raw = dict(prov, weights={name: 1})
            metric_policy.validate_provider(raw)
            goal = fixture.pixels(metric="aggregate", provider=raw, threshold=limit+1)
            self.assertFalse(metric_policy.valid_reading(goal, limit+1))
            with self.assertRaises(ValueError):
                goals.validate(dict(visualChecks={}, acceptanceGoals=[goal]), ["screenshot"])
        for name, unit in (("maxSizeDelta","px"), ("checkpointDeltaMs", "ms")):
            metric_policy.validate_provider(dict(weights={name: 2}, unit=unit, sha256="c"*64))

    def test_weighted_gain_bound_must_be_reachable_on_a_perfect_match(self):
        raw = dict(weights=dict(pixelAgreementRatio=.5), unit="ratio", sha256="d"*64)
        scaled = dict(raw, normalization=dict(pixelAgreementRatio=2), unit="score")
        for provider in (raw, scaled):
            rule = fixture.pixels(metric="gain", provider=provider, threshold=.5)
            goals.validate(dict(visualChecks={}, acceptanceGoals=[rule]), ["screenshot"])
            self.assertEqual(metric_policy.measure(rule, dict(changedPixels=0, checkedPixels=3)), .5)
            observed = dict(rule, value=.5, unit=provider["unit"], operator=">=", status="PASS", excess=0)
            self.assertEqual(metric_closure._measurement(rule, observed), "MET")
            self.assertEqual(metric_closure._measurement(rule, dict(observed, value=.6)), "MISSING")
            for bad in (dict(rule, threshold=.6), dict(rule, operator=">")):
                self.assertFalse(metric_policy.retains([rule], [bad]))
                with self.assertRaises(ValueError):
                    goals.validate(dict(visualChecks={}, acceptanceGoals=[bad]), ["screenshot"])

    def test_ratio_comes_from_counts_and_cannot_round_a_failure_to_pass(self):
        sample = dict(changedPixels=8, checkedPixels=10)
        self.assertEqual(metric_policy.measure(agreement(threshold=.2), sample), Fraction(1, 5))
        below = 1 / 3
        for name, changed, op, expected in (("changedPixelRatio", 1, "<=", "FAIL"),
                                             ("pixelAgreementRatio", 2, ">", "PASS")):
            rule = fixture.pixels(metric=name, threshold=below, operator=op)
            report = dict(visualChecks=dict(status="PASS", issues=[], measurements=[
                dict(frame="screenshot", changedPixels=changed, checkedPixels=3)]))
            goals.evaluate(dict(acceptanceGoals=[rule]), report, {}, {})
            result = goals.collect(report)["image"]
            self.assertEqual(result["status"], expected)
            self.assertEqual(result["value"], below)
            self.assertEqual(result["ratioSamples"], [[1,3]])
            self.assertEqual(metric_closure._measurement(rule, result), "MET" if expected == "PASS" else "OVER")
            first = dict(row("a", 1), goals={"image":result}, status=expected)
            history = preview(None, first)["metricHistory"]["image"]
            self.assertEqual(metric_history.reading(history, "best"), Fraction(1, 3))
            again = dict(first, code="new", build="b")
            self.assertEqual(preview(first, again)["decision"], "MET" if expected == "PASS" else "STALLED")
            series = [dict(image=deepcopy(result)) for _ in range(2)]
            stability.combine(series)
            combined = series[-1]["image"]
            self.assertEqual(stability.summary(combined)["status"], "PASS" if expected == "PASS" else "OVER")
            self.assertFalse(stability.valid(dict(combined, ratioSamples=[[1,3],[2,6]])))
            self.assertFalse(stability.valid(dict(combined, ratioSamples=[[1,3],[True,3]])))
            self.assertFalse(stability.valid(dict(combined, ratioSamples=[[1,3],[2,3]])))

    @unittest.skipUnless(fixture.checks.Image, "Pillow")
    def test_frame_localizes_strict_boundary_and_retains_original_hard_gate(self):
        f = fixture.checks.VisualChecks()
        self.addCleanup(f.doCleanups)
        f.setUp()
        f.spec.update(acceptanceGoals=[agreement(frame="loader", operator=">"),
                                      fixture.pixels(id="delta", frame="loader", metric="maxDelta",
                                                     operator="<", threshold=25)])
        fidelity.validate(f.spec)
        source = f.observe("source", f.capture("s"))
        target = f.observe("target", f.capture("t", (230,255,255,255)))
        result = fidelity.compare(f.spec, source, target)
        first, second = [i for i in result["visualChecks"]["issues"] if "goal" in i]
        for issue, value in ((first, .75), (second, 25)):
            self.assertEqual(issue["diffBounds"], [0,0,1,1])
            self.assertEqual(issue["goal"]["value"], value)
            self.assertEqual(issue["goal"]["excess"], 0)
            self.assertEqual(issue["goal"]["status"], "FAIL")
        for g in f.spec["acceptanceGoals"]:
            del g["operator"]
        result = fidelity.compare(f.spec, source, target)
        self.assertTrue(all(g["status"] == "PASS" for g in goals.collect(result).values()))
        self.assertEqual(result["visualChecks"]["status"], "FAIL")

    def test_strict_layout_goal_checks_original_source_for_exact_equality(self):
        f = fixture.checks.LayoutChecks()
        f.setUp()
        f.spec["layoutChecks"]["tolerancePx"] = 8
        f.spec["acceptanceGoals"] = [fixture.position(operator="<", threshold=2)]
        def snapshot():
            observed = fidelity.observe(None, f.spec, "source", {}, f.source, None)
            return source_reference.snapshot(f.spec, {}, {}, observed)
        first = snapshot()
        self.assertFalse(source_reference.differences(first, snapshot(), None, None))
        f.source["children"][0]["bounds"][0] += 1
        self.assertIn("layout", source_reference.differences(first, snapshot(), None, None))

    def test_exact_gains_drive_progress_and_forecasts_in_both_directions(self):
        for name, limit in (("pixelAgreementRatio", 1), ("changedPixelRatio", 0)):
            def measured(build, changed, **kwargs):
                rule = fixture.pixels(metric=name, threshold=limit, minImprovement=.5, **kwargs)
                report = dict(visualChecks=dict(status="PASS", issues=[], measurements=[
                    dict(frame="screenshot", changedPixels=changed, checkedPixels=6)]))
                goals.evaluate(dict(acceptanceGoals=[rule]), report, {}, {})
                return dict(row(build, 1), goals=goals.collect(report), status=report["visualChecks"]["status"])

            first, next_ = measured("a", 4), measured("b", 1)
            preview(None, first)
            result = preview(first, next_)
            self.assertEqual(result["decision"], "IMPROVED")
            self.assertEqual(result["effects"]["image"]["actualReduction"], .5)
            self.assertEqual(result["effects"]["image"]["status"], "MISSED")
            initial = measured("c", 5)
            preview(None, initial)
            effect = preview(initial, measured("d", 0))["effects"]["image"]
            self.assertEqual(effect["status"], "SUPPORTED")
            # An explicit forecast above the exact gain still fails, even if it rounds to the same float.
            forecast = dict(repair=dict(hypothesis="restore contrast", reduction=5/6))
            initial = measured("e", 5, **forecast)
            preview(None, initial)
            effect = preview(initial, measured("f", 0, **forecast))["effects"]["image"]
            self.assertEqual(effect["status"], "MISSED")

    def test_worst_gain_sample_is_minimum_and_all_samples_must_be_valid(self):
        series = [candidate("a", v)["goals"] for v in [.9,.75,.8]]
        stability.combine(series)
        current = series[-1]["image"]
        self.assertEqual(current["value"], .75)
        summary = stability.summary(current)
        self.assertEqual((summary["best"],summary["worst"],summary["failedSamples"]), (.9,.75,[2]))
        self.assertEqual(summary["status"], "INTERMITTENT")
        self.assertTrue(stability.valid(current))
        self.assertFalse(stability.valid(dict(current, value=.9)))
        self.assertFalse(stability.valid(dict(current, samples=[1.1,.75,.8])))
        forged = dict(current, status="PASS")
        self.assertEqual(metric_closure._measurement(agreement(operator=">"), forged), "MISSING")
        self.assertEqual(metric_closure._measurement(agreement(operator=">"), current), "OVER")

    def test_tied_gap_does_not_hide_regression_or_award_false_progress(self):
        a, b, c = (candidate(k, v) for k, v in zip("abc", (.75, .75, .8)))
        preview(None, a)
        same = preview(a, b)
        self.assertEqual(same["decision"], "STALLED")
        self.assertEqual(same["effects"]["image"]["status"], "MISSED")
        better = preview(b, c)
        self.assertEqual(better["decision"], "IMPROVED")
        self.assertEqual(better["effects"]["image"]["actualReduction"], .05)
        self.assertEqual([p["build"] for p in better["candidates"]], ["c"])
        loss = preview(c, candidate("d", .75))
        self.assertEqual(loss["decision"], "REGRESSED")
        self.assertEqual(loss["transitions"]["image"], dict(before="MET",after="OVER"))
        self.assertEqual(loss["metricHistory"]["image"]["best"], .8)
        self.assertEqual([p["build"] for p in loss["candidates"]], ["c"])

    def test_tightening_preserves_raw_history_and_invalidates_predictions(self):
        a, b = candidate("a", .7), candidate("b", .75)
        a["goals"]["image"]["operator"] = ">="
        self.assertFalse(metric_history.comparable(a["goals"]["image"], b["goals"]["image"]))
        preview(None, a)
        proof = preview(a, b)
        self.assertEqual(proof["decision"], "BASELINE")
        self.assertEqual(proof["metricHistory"]["image"]["first"], .7)
        self.assertEqual(proof["effects"]["image"]["status"], "UNVERIFIED")

    def test_effective_progress_and_preview_require_new_measurement(self):
        old = candidate("a", .7, minImprovement=.1)["goals"]["image"]
        edit = dict(caseId="case", goalId="image", measurement=old,
                    observations=dict(target=dict(buildSha256="a")))
        for value, effective in ((.75,False), (.76,True), (.6,False)):
            current = candidate("b", value, minImprovement=.1)
            result = preview_control.feedback(edit, dict(case=current["goals"]), "b")
            self.assertEqual(result["effective"], effective)
        base = candidate("a", .7, minImprovement=.1)
        preview(None, base)
        self.assertEqual(preview(base,candidate("b", .75, minImprovement=.1))["decision"], "STALLED")

    @unittest.skipUnless(fixture.checks.Image, "Pillow")
    def test_repair_rebuild_and_final_repeat_keep_gain_direction(self):
        f = fixture.Goals()
        self.addCleanup(f.doCleanups)
        def write(path, data):
            if isinstance(data, dict) and "plugins" in data:
                data["policy"].update(targetSamples=2, finalSamples=3)
            if isinstance(data, list) and "acceptanceGoals" in data[0]:
                data[0]["acceptanceGoals"] = [agreement(operator=">", threshold=0, frame="after", region="title")]
            put(path, data)
        with patch.object(fixture, "put", side_effect=write):
            flow, result = f.single_run(2)
        self.assertEqual(result["status"], "PASS", result)
        report = assessment.run(flow.out)
        self.assertEqual(report["evidenceStatus"], "CURRENT")
        first, last = report["paths"][0]["goalHistory"]
        self.assertEqual(first["goals"]["image"]["status"], "FAIL")
        self.assertEqual(first["goals"]["image"]["excess"], 0)
        self.assertEqual(last["goals"]["image"]["samples"], [1,1,1])
        self.assertTrue(report["engineering"]["metricCoverage"]["converged"])
        self.assertEqual(report["engineering"]["metricCoverage"]["rows"][0]["operator"], ">")
