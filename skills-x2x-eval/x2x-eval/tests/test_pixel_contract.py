"""Decision boundaries, source coverage and pixel-score/report consistency."""
from fractions import Fraction
import json
from pathlib import Path
import sys
import tempfile
import unittest
from unittest.mock import patch

import numpy as np
from PIL import Image

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'scripts'))
import aggregate
import aggregation_policy as AP
import whitelist
import build_report as report
import build_report_ui as ui_report
import compute_metrics
import eval_lib as L
import geometry_contract as geo
import handoff_contract
import metric_contract as MC
import pixel_metrics as PM
import pixel_scoring as PS
import ui_scores


class PixelContractTest(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)
        self.config = self.root / 'config.json'
        self.shots = {}
        self.space = geo.capture_space([80, 96], [0, 0, 80, 96], pre_cropped=True)
        src = np.random.default_rng(73).integers(20, 230, (96, 80, 3), dtype=np.uint8)
        for side, pixels in (('source', src), ('target', src + 1)):
            folder = self.root / 'ends' / side
            folder.mkdir(parents=True)
            Image.fromarray(pixels).save(folder / 'demo.png')
            self.shots[side] = str(folder / 'demo.png')
            (folder / 'demo.capture.json').write_text(json.dumps(dict(captureSpace=self.space)))
        self.cfg = dict(run={'outputRoot': str(self.root / 'ends')}, ends={},
                        dataContract={'failClosed': True},
                        stateMatrix=[dict(state='demo', kind='page', unit='page')])
        self.config.write_text(json.dumps(self.cfg))

    def test_strip_boundaries_match_whole_frame(self):
        rng = np.random.default_rng(25)
        for shape in ((19, 31, 3), (91, 113, 3), (137, 73, 3)):
            a = rng.integers(0, 256, shape).astype(np.float64)
            for mode in ('equal', 'sparse', 'dense', 'edge'):
                b = a.copy()
                if mode == 'sparse':
                    b[::7, ::5] = 255
                elif mode == 'edge':
                    b[[0, -1, 6, 7, 8], 0] = 0
                    b[-1, -1] = 255
                elif mode == 'dense':
                    b[:] = 255 - a
                expected = PM._ssim_map(a.mean(2), b.mean(2)).mean()
                with patch.object(PM, '_STRIP_PIXELS', 7 * shape[1]):
                    self.assertEqual(PM.ssim(a, b), expected)
                    for threshold in (0, .1, .37):
                        r, c = np.nonzero(PM._above_threshold(a, b, threshold))
                        aa = PM._aa_count(a, b, r, c)
                        result = PM.pixelmatch_metrics(a, b, threshold)
                        self.assertEqual(result, dict(diffPixels=len(r) - aa, checkedPixels=a.size // 3,
                            ratio=(len(r) - aa) / (a.size // 3), aaIgnored=aa, threshold=threshold))

    def test_sparse_aa_has_two_rows_of_context(self):
        a = np.zeros((30, 40, 3))
        a[10] = 128
        a[11:] = 255
        b = a.copy()
        b[10] = 0
        with patch.object(PM, '_STRIP_PIXELS', 40):
            result = PM.pixelmatch_metrics(a, b)
        self.assertEqual(result['aaIgnored'], 40)
        self.assertEqual(result['diffPixels'], 0)

    def test_channel_change_does_not_imply_perceptual_pixel_difference(self):
        a, b = [PM.load(path, 80, 96) for path in self.shots.values()]
        self.assertTrue(((b - a) == 1).all())
        self.assertEqual(PM.pixelmatch_metrics(a, b)['ratio'], 0)

    def test_thresholds_use_exact_counts_and_open_edges(self):
        a = np.zeros((126, 251, 3))
        b = a.copy()
        b.reshape(-1, 3)[:253] = 255
        pm = PM.pixelmatch_metrics(a, b)
        self.assertEqual(pm['ratio'], 253 / 31626)
        self.assertEqual(round(pm['ratio'], 6), .008)
        self.assertEqual(PM.pixelmatch_verdict(pm['ratio'], 1), ('WARN', 'P4'))
        self.assertEqual(PM.pixelmatch_verdict(Fraction(20735, 2592000), 1), ('WARN', 'P4'))
        self.assertEqual(PM.pixelmatch_verdict(.005, .95), ('WARN', 'P4'))
        self.assertEqual(PM.pixelmatch_verdict(.005, .9499999), ('FAIL', 'P3'))
        self.assertEqual(PM.pixelmatch_verdict(.008, .9999999), ('FAIL', 'P2'))
        self.assertIsNone(PM.pixelmatch_metrics(a[:0], b[:0])['ratio'])

    def test_near_boundary_measurements_survive_summary_and_reports(self):
        with patch.object(PM, 'ssim', return_value=.9500001), patch.object(PM, 'lpips_score', return_value=.0499999):
            measurements = PM.compute(self.config)
        row, summary = measurements['perState'][0], measurements['summary']
        self.assertEqual((row['ssim'], row['lpips']), (.9500001, .0499999))
        self.assertEqual((summary['ssimGtThr'], summary['ssimGeThr'], summary['lpipsLtThr']), (1, 1, 1))
        self.assertEqual(row['crop']['selection'], 'min-ssim')
        self.assertEqual(row['crop']['perBox'][0]['verdict'], row['verdict'])
        for key, boundary in (('ssim', .95), ('lpips', .05)):
            self.assertFalse(aggregate.passes(key, boundary, {}))
            self.assertTrue(aggregate.passes(key, row[key], {}))
            self.assertNotEqual(report.badge_for(boundary, boundary, key=key), report.BADGE['pass'])
            self.assertEqual(report.badge_for(row[key], boundary, key=key), report.BADGE['pass'])
        self.assertEqual(L.raw_mean([.95] * 3), .95)

    def test_category_summary_cannot_reuse_another_runs_pixel_file(self):
        from types import SimpleNamespace
        import metrics_perceptual
        metrics = self.root / 'ends/metrics'
        metrics.mkdir()
        (metrics / 'pixel-metrics.json').write_text(json.dumps(dict(summary=dict(ssimMean=.1))))
        with patch.object(PM, 'lpips_score', return_value=None):
            category = metrics_perceptual.run(str(self.config), SimpleNamespace(states='skip-candidates'))
        measured = category['pixelMetrics']['summary']
        self.assertNotEqual(measured['ssimMean'], .1)
        self.assertEqual(category['existing']['summary']['ssimMean'], measured['ssimMean'])
        self.assertEqual(category['existing']['summary']['thresholds'], measured['thresholds'])

    def test_vote_aliases_and_gaps_keep_source_denominator(self):
        self.assertTrue(aggregate.passes('textCharF1', .6, {'text': .6}))
        with self.assertRaisesRegex(ValueError, 'conflicting'):
            aggregate.passes('textCharF1', .6, dict(text=.6, textCharF1=.7))
        self.cfg.update(thresholds=dict(text=.6))
        self.cfg['stateMatrix'].append(dict(state='missing', kind='page'))
        self.config.write_text(json.dumps(self.cfg))
        metrics = self.root / 'ends' / 'metrics'
        metrics.mkdir()
        (metrics / 'metrics.json').write_text(json.dumps(dict(
            perState=[dict(state='demo', textCharF1=.6, lpips=.05, ssim=.95)])))
        with patch.object(sys, 'argv', ['aggregate', '--config', str(self.config)]):
            aggregate.main()
        votes = json.loads((metrics / 'dimension-agg.json').read_text())['dimensions']['page']
        self.assertEqual(votes['votes'], dict(textCharF1=1, lpips=0, ssim=0))
        self.assertEqual(votes['coverage']['textCharF1'], dict(planned=2, comparable=1, passed=1, missing=1))

    def test_score_and_report_share_custom_normalization_and_redistribution(self):
        state = dict(self.cfg['stateMatrix'][0], captureSpace=self.space,
                     artifacts={e: dict(screenshot='demo.png') for e in self.shots})
        doc = dict(runId='assessment', protocol=handoff_contract.PROTOCOL, states=[state])
        cfg = handoff_contract.to_eval_config(doc, self.root / 'run', self.root)
        cfg['weights'] = dict(pixelOnly={'mse': 1, 'lpips': 3})
        cfg['normalization']['mseRef'] = 4
        self.config.write_text(json.dumps(cfg))
        result = ui_scores.run(str(self.config), no_lpips=True, write=False)
        score = result['pageStates'][0]['pixel']
        self.assertEqual(score['S_pixel'], .75)
        self.assertTrue(score['renormalized'])
        self.assertEqual(score['effectiveWeights']['mse'], 1)
        self.assertNotIn('lpips', score['effectiveWeights'])
        self.assertEqual(score['evidence']['crop']['selection'], 'min-S_pixel')
        self.assertEqual(ui_report.s_pixel_from_row(score, cfg), score['S_pixel'])
        self.assertEqual(result['summary']['formulas']['S_pixel'], '0.75·nLPIPS + 0.25·nMSE')
        self.assertIsNone(ui_report.s_pixel_from_row(score, {'weights': {'pixelOnly': {'lpips': 1}}}))

    def test_worst_region_for_composite_can_differ_from_ssim(self):
        rows = [dict(ssim=.7, mse=0, psnr=999), dict(ssim=.99, mse=90, psnr=28)]
        cfg = dict(normalization=dict(mseRef=100), weights=dict(pixelOnly=dict(mse=1)))
        self.assertAlmostEqual(ui_report.s_pixel_from_row(dict(rows[0], crop=dict(perBox=rows)), cfg), .1)
        self.assertIsNone(ui_report.s_pixel_from_row(dict(rows[0], crop=dict(perBox=[{'ssim': .7}, {'ssim': .99}])), cfg))

    def test_stale_scores_cannot_be_relabelled_with_a_different_policy(self):
        px = {'summary': {'thresholds': MC.thresholds({})}}
        scores = {'summary': {'weightsPixelOnly': PS.weights({}), 'normalization': PS.DEFAULT_REFS}}
        PS.report_policy({}, px, scores)
        for change in [dict(thresholds=dict(ssim=.96)), dict(weights=dict(pixelOnly=dict(ssim=1))),
                       dict(normalization=dict(mseRef=1000))]:
            with self.assertRaisesRegex(ValueError, 'mismatch'):
                PS.report_policy(change, px, scores)

    def test_policy_validation(self):
        for invalid in ({}, {'ssim': True}, {'ssim': -1}, {'ssim': 0},
                        {'ssim': float('inf')}, {'ssim': 2, 'typo': 1}):
            with self.assertRaises(ValueError):
                PS.weights(dict(weights=dict(pixelOnly=invalid)))
        for invalid in (0, -1, True, float('nan')):
            with self.assertRaises(ValueError):
                PS.references(dict(mseRef=invalid))
        with self.assertRaises(ValueError):
            MC.thresholds(dict(thresholds=dict(pixelmatchWarnRatio=.008)))

    def test_key_path_accepts_bound_boot_events_and_excludes_unobserved_startup(self):
        import eval_driver
        import receipts_summary
        events = [dict(phase='test.boot', stateId='demo')]
        events += [dict(phase='test.hit', requestId=str(i)) for i in range(4)]
        events += [dict(phase='test.boot', stateId='other'), dict(phase='test.hit', requestId='extra')]
        first, second = receipts_summary.rows_from_events(events, 'demo', [])
        driver = eval_driver.EndDriver(dict(ends=dict(source=dict(device='local'))),
                                       'source', dict(source=str(self.root)))
        with patch.object(driver, 'adb', return_value='\n'.join(map(json.dumps, events))):
            live = dict(driver.collect_receipts('demo'), state='demo')
        self.assertEqual(live['hits'], 4)
        self.assertTrue(L.key_path_pass(first, live))
        repeated, = receipts_summary.rows_from_events([events[0]] + [events[1]] * 4, 'demo', [])
        self.assertEqual(repeated['hits'], 1)
        self.assertIs(L.key_path_result(first, repeated), False)
        unbound, = receipts_summary.rows_from_events(events[1:5], 'demo', [])
        self.assertIsNone(L.key_path_result(first, unbound))
        self.assertIsNone(L.key_path_result(first, dict(first, hitIds=['same'] * 4)))
        self.assertFalse(L.key_path_pass(first, second))
        for boot in (None, 1, {}, 'yes', second['boot'], dict(phase='test.hit')):
            self.assertIsNone(L.key_path_result(first, dict(first, boot=boot)))
        self.assertIsNone(L.key_path_result(first, dict(hits=8)))
        self.assertIs(L.key_path_result(first, dict(first, boot=dict(first['boot'], verified=False))), False)
        self.assertTrue(L.key_path_pass(first, dict(boot=True, hits=4)))
        for limits in (dict(keyPath=0), dict(keyPath=1, keyPathPass=.8)):
            with self.assertRaises(ValueError):
                MC.thresholds(dict(thresholds=limits))

    def test_missing_and_target_boot_failure_cannot_pass_key_path(self):
        self.assertFalse(L.key_path_pass({'hits': 8}, {'boot': False, 'hits': 8}))
        self.cfg['stateMatrix'].append(dict(state='missing', kind='page'))
        self.config.write_text(json.dumps(self.cfg))
        with patch.object(L, 'load_summary', return_value=dict(demo=dict(boot=True, hits=4))), \
                patch.object(L, 'ocr_elements', return_value=[]):
            compute_metrics.run(str(self.config))
        summary = json.loads((self.root / 'ends/metrics/metrics.json').read_text())['summary']
        self.assertFalse(summary['keyPathPass'])
        self.assertEqual(summary['keyPathCoverage'], dict(planned=2, comparable=1, passed=1))


    def test_raw_values_checked_before_scoring_voting_and_reporting(self):
        for key, value in [('textCharF1', 1.1), ('lpips', -1), ('ssim', 3), ('layout', True)]:
            with self.subTest(key=key), self.assertRaises(ValueError):
                aggregate.passes(key, value, {})
            with self.subTest(key=key), self.assertRaises(ValueError):
                report.badge_for(value, MC.thresholds({})[key], key=key)
        for invalid in [dict(ssim=3), dict(ssim=1, lpips=-1), dict(ssim=.9, mse=-1), dict(ssim=.9, psnr=True)]:
            with self.assertRaises(ValueError):
                PS.score(invalid, {}, PS.weights({}))
        with patch.object(PM, 'lpips_score', return_value=-1), self.assertRaises(ValueError):
            PM.compute(self.config)
        for value, expected in [(.95, 'fail'), (.9500001, 'pass')]:
            badge = report.badge_for(value, .95, gray=[.90, .96], key='ssim')
            self.assertIn(report.BADGE[expected], badge)
            self.assertIn('复核', badge)

    def _aggregate(self, rows, **settings):
        self.config.write_text(json.dumps(self.cfg))
        directory = self.root / 'ends/metrics'
        directory.mkdir(exist_ok=True)
        (directory / 'metrics.json').write_text(json.dumps(dict(settings, perState=rows)))
        with patch.object(sys, 'argv', ['aggregate', '--config', str(self.config)]):
            aggregate.main()
        return json.loads((directory / 'dimension-agg.json').read_text())

    def test_composites_need_joint_coverage_and_positive_dimension_weights(self):
        self.cfg['stateMatrix'].append(dict(state='other', kind='page'))
        rows = [dict(state='demo', ssim=1, dom=1, composite=1),
                dict(state='other', layout=1, interaction=1)]
        result = self._aggregate(rows)
        dim = result['dimensions']['page']
        self.assertIsNone(result['weightedComposite'])
        self.assertNotIn('compositeAligned', dim)
        self.assertEqual(dim['coverage']['composite'], dict(planned=2, comparable=0, missing=2))
        self.assertIn('1/1，计划 2，缺测 1', AP.vote_label(dim, 'ssim'))
        rows[0].update(layout=0, interaction=1)
        self.cfg.update(weights=dict(byDimension=dict(page=0)))
        result = self._aggregate(rows)
        self.assertIsNone(result['weightedComposite'])
        self.assertEqual(result['dimensions']['page']['compositeAligned'], .75)
        self.cfg['weights']['byDimension']['page'] = -1
        with self.assertRaisesRegex(ValueError, 'weights.byDimension'):
            self._aggregate(rows)

    def test_weighted_composite_is_bound_to_measurement_policy(self):
        row = dict(ssim=.5, dom=1, layout=1, interaction=1)
        for invalid in [dict(ssim=10, dom=1, layout=1, interaction=1),
                        dict(ssim=True, dom=0, layout=0, interaction=0),
                        dict(ssim=-.5, dom=1, layout=.5, interaction=0), dict(ssim=1)]:
            with self.assertRaises(ValueError):
                compute_metrics.composite(row, invalid)
        weights = dict(ssim=.4, dom=.2, layout=.2, interaction=.2)
        self.assertEqual(compute_metrics.composite(row, weights), .8)
        with self.assertRaisesRegex(ValueError, 'mismatch'):
            self._aggregate([dict(state='demo', **row)], weightsComposite=weights)
        with self.assertRaisesRegex(ValueError, 'mismatch'):
            self._aggregate([], thresholds=dict(text=.5))

    def test_duplicate_measurements_and_plans_cannot_hide_a_failure(self):
        rows = [dict(state='demo', ssim=0), dict(state='demo', ssim=1)]
        with self.assertRaisesRegex(ValueError, 'duplicate state'):
            self._aggregate(rows)
        summary = self.root / 'summary.json'
        summary.write_text(json.dumps(rows))
        with self.assertRaisesRegex(ValueError, 'duplicate state'):
            L.load_summary(summary)
        summary.write_text(json.dumps(dict(demo=dict(state='other', hits=4))))
        with self.assertRaisesRegex(ValueError, 'summary state'):
            L.load_summary(summary)
        self.cfg['stateMatrix'].append(dict(state='demo', kind='page'))
        with self.assertRaisesRegex(ValueError, 'duplicate state'):
            self._aggregate(rows[:1])

    def test_handoff_summary_ignores_neighboring_gate(self):
        state = dict(self.cfg['stateMatrix'][0], captureSpace=self.space,
                     artifacts={e: dict(screenshot='demo.png') for e in self.shots})
        doc = dict(runId='assessment', protocol=handoff_contract.PROTOCOL, states=[state])
        cfg = handoff_contract.to_eval_config(doc, self.root / 'run', self.root)
        self.config.write_text(json.dumps(cfg))
        receipts = Path(cfg['run']['outputRoot']).parent / 'receipts'
        receipts.mkdir(exist_ok=True)
        (receipts / 'comparability-gate.json').write_text(json.dumps(dict(na=['demo'])))
        measured = PM.compute(self.config, no_lpips=True)
        self.assertEqual(measured['summary']['comparableOnly']['n'], 1)
        self.assertEqual(measured['summary']['comparableOnly']['source'], 'handoffSnapshot')

    def test_ocr_repeated_labels_and_adjusted_scores_share_measurement_basis(self):
        left = [('same', 100, y, 40, 20) for y in (100, 200, 300)]
        right = list(reversed(left))
        pairs = L.match_elements(left, right)
        self.assertEqual(L.dom_metrics(left, right, pairs)['dom'], 1)
        self.assertEqual(L.layout_metrics(pairs)['layout'], 1)
        directory = self.root / 'ends/metrics'
        directory.mkdir()
        raw = dict(state='demo', layout=1, style=1, dom=1, textCharF1=1,
                   interaction=1, ssim=1, composite=1)
        (directory / 'metrics.json').write_text(json.dumps(dict(
            perState=[raw], summary=dict(composite=dict(mean=1)))))
        (directory / 'ocr-cache.json').write_text(json.dumps(dict(demo=dict(a=left, b=right))))
        rule = self.root / 'exempt.jsonl'
        rule.write_text(json.dumps(dict(scope='state', match=dict(state='demo'),
                                        reason='approved', confirmed_by='owner')))
        with patch.object(sys, 'argv', ['whitelist', '--config', str(self.config), '--whitelist', str(rule)]):
            whitelist.main()
        adjusted = json.loads((directory / 'metrics-adjusted.json').read_text())['perState'][0]
        self.assertIsNone(adjusted['composite'])
        self.assertFalse({'style', 'layout', 'dom', 'textCharF1'} & adjusted.keys())
        self.assertEqual((adjusted['ssim'], adjusted['interaction']), (1, 1))


    def test_missing_or_blank_shots_keep_independent_interaction_evidence(self):
        self.cfg['stateMatrix'].append(dict(state='missing', kind='page'))
        self.config.write_text(json.dumps(self.cfg))
        metrics = self.root / 'ends/metrics'
        metrics.mkdir()
        pixels = [dict(state='demo', ssim=1, lpips=0)]
        (metrics / 'pixel-metrics.json').write_text(json.dumps(dict(perState=pixels)))
        receipts = {key: dict(hits=4, hitIds=['hit']) for key in ('demo', 'missing')}
        with patch.object(L, 'load_summary', return_value=receipts), patch.object(L, 'ocr_elements', return_value=[]):
            compute_metrics.run(str(self.config))
        summary = json.loads((metrics / 'metrics.json').read_text())['summary']
        self.assertEqual(summary['interaction'], dict(n=2, na=0, mean=1))
        self.assertEqual(summary['ssim'], dict(n=0, na=2, mean=None))
        self.assertTrue(AP.insufficient(summary['ssim']))
        self.assertFalse(AP.insufficient(dict(n=4, na=1)))
        self.assertTrue(AP.insufficient(dict(n=3, na=1)))

    def test_rendered_report_labels_actual_thresholds_weights_and_low_coverage(self):
        import build_report_parity as parity
        self.cfg['run']['id'] = 'render'
        self.cfg['weights'] = dict(composite=dict(ssim=.4, dom=.2, layout=.2, interaction=.2))
        self.cfg['thresholds'] = dict(lpips=.07)
        self.cfg['stateMatrix'].append(dict(state='missing', kind='page'))
        self.config.write_text(json.dumps(self.cfg))
        metrics = self.root / 'ends/metrics'
        metrics.mkdir()
        pixels = [dict(state='demo', ssim=.9, lpips=.05)]
        (metrics / 'pixel-metrics.json').write_text(json.dumps(dict(perState=pixels)))
        elements = [('same', 100, y, 40, 20) for y in (100, 200, 300)]
        with patch.object(L, 'load_summary', return_value=dict(demo=dict(hits=4, hitIds=['hit']))), \
                patch.object(L, 'ocr_elements', return_value=elements):
            compute_metrics.run(str(self.config))
        args = ['test', '--config', str(self.config)]
        with patch.object(sys, 'argv', args):
            aggregate.main()
        out = self.root / 'report.html'
        for renderer in (report, parity):
            with patch.object(sys, 'argv', args + ['--out', str(out)]):
                renderer.main()
            body = out.read_text()
            self.assertIn('0.4·ssim', body)
            self.assertIn('证据不足', body)
        self.assertIn('lpips&lt;0.07', body)
        self.assertIn('ssim&gt;0.95', body)


if __name__ == '__main__':
    unittest.main()
