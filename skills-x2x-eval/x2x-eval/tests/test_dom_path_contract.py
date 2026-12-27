"""Cross-check source coverage, gated UI effects and step-based video diagnostics."""
import io
import json
import sys
import tempfile
import unittest
from contextlib import redirect_stderr, redirect_stdout
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

import numpy as np
from PIL import Image

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'scripts'))
import dom_metrics as dom
import eval_lib as lib
import ext_metrics_lib as ext
import gesture_metrics as gestures
import metrics_behavioral
import metrics_structural
import render_fidelity
import sync_app_content
import ui_scores
import video_metrics as video
import video_scoring as scoring


def tree(*nodes):
    return dict(version=1, stateId='page', viewport=[32, 32], unit='ratio', rectFormat='xywh',
                coordinateSpace='raw-screen', capabilities={'text': True}, nodes=list(nodes))


def node(x=0, role='text', text='A'):
    return dict(role=role, bounds=[x, 0, .5, .5], text=text, depth=1)


class MetricTest(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)
        self.ends = self.root / 'ends'
        self.cfg = dict(run=dict(id='sample', outputRoot=str(self.ends)),
                        dataContract=dict(failClosed=True, mockSet=str(self.root)),
                        ends={}, stateMatrix=[dict(state='page', kind='page', unit='page')])
        self.config = self.root / 'eval-config.json'
        self.config.write_text(json.dumps(self.cfg))
        self.before = self.root / 'before.png'
        self.after = self.root / 'after.png'
        Image.new('RGB', (32, 32), (0, 0, 0)).save(self.before)

    def test_matched_bounds_have_independent_overlap_text_and_role_coverage(self):
        src, dst = tree(node()), tree(node(.25, text='B'))
        row = dom.compare(src, dst)
        self.assertEqual(row['domComposite'], 1)
        self.assertEqual(row['boundsIoUMean'], 1)
        self.assertEqual(row['boundsMatchRatio'], 1)
        self.assertAlmostEqual(row['matchedIoUMean'], 1/3)
        self.assertEqual(row['textDomF1'], 0)
        src['nodes'] += [node(), node(role='image')]
        dst['nodes'] += [node(role='container')]
        row = dom.compare(src, dst)
        self.assertEqual(row['boundsCoverage'], dict(source=3, target=2, matched=1,
                                                    minIoU=.3, unmatchedSource=2, unmatchedTarget=1,
                                                    unmatchedSourceByRole={'text': 1, 'image': 1}))
        self.assertEqual(row['boundsMatchRatio'], 1/3)
        self.assertEqual(row['boundsIoUMean'], .33333)
        self.assertEqual(row['matchedIoUMean'], 1/3)
        self.assertIsNone(dom.compare(tree(), dst)['boundsMatchRatio'])
        self.assertIsNone(dom.compare(tree(node(role='image')), dst)['matchedIoUMean'])

    def test_decimal_iou_stays_in_range_and_accepts_exact_threshold(self):
        rect = [.1, .1, .2, .2]
        self.assertEqual(dom.iou(rect, rect), 1)
        src = tree(dict(node(), bounds=[.1, .1, .39, .2]))
        dst = tree(dict(node(), bounds=[.31, .1, .39, .2]))
        self.assertEqual(dom.compare(src, dst)['matchedIoUMean'], .3)
        self.assertEqual(ext.node_match_pr(src, dst)['matched'], 1)
        self.assertEqual(ext.node_match_pr(src, dst, min_iou=.300001)['matched'], 0)

    def test_category_contains_the_same_tree_document_instead_of_an_exit_code(self):
        for end in ('source', 'target'):
            folder = self.ends / end
            folder.mkdir(parents=True)
            (folder / 'page.png').write_bytes(self.before.read_bytes())
            (folder / 'page.dom.json').write_text(json.dumps(tree(node())))
        with redirect_stdout(io.StringIO()):
            direct = dom.compute(str(self.config))
            category = metrics_structural.run(str(self.config), SimpleNamespace(states=''))
        self.assertEqual(direct['perState'][0]['matchedIoUMean'], 1)
        self.assertEqual(category['domMetrics'], direct)
        self.assertEqual(category['existing']['summary']['boundsMatchRatio']['n'], 1)

    def event(self, **kwargs):
        return ui_scores.event_ui(self.before, self.after, self.before, self.after,
                                  cfg=self.cfg, **kwargs)

    def test_unobservable_grayscale_delta_is_not_a_perfect_event(self):
        Image.new('RGB', (32, 32), (0, 0, 4)).save(self.after)
        self.assertFalse(lib.interaction_effect(self.before, self.after)['changed'])
        event = self.event()
        self.assertIsNone(event['eventUi'])
        self.assertTrue(event['na'].startswith('NO_OBSERVABLE_CHANGE'))
        self.assertEqual(event['pixelEffect']['source']['mae'], 0)
        self.assertTrue(lib.interaction_effect(self.before, self.after, data_changed=True)['changed'])

    def test_missing_current_samples_do_not_reuse_previous_category_scores(self):
        metrics = self.ends / 'metrics'
        metrics.mkdir(parents=True)
        self.cfg['run']['denominatorLabel'] = 'planned'
        self.cfg['normalization'] = dict(thr_lpips=.1, psnrRef=40, mseRef=6500)
        self.config.write_text(json.dumps(self.cfg))
        (self.root / 'manifest.json').write_text(json.dumps(dict(fixtures=[dict(id='page')])))
        (self.ends / 'interaction').mkdir()
        for end in ('source', 'target'):
            (self.ends / end).mkdir()
            (self.ends / end / 'capture-manifest.json').write_text('{"rows":[]}')
            (self.ends / 'interaction' / f'capture-manifest-{end}.json').write_text('{"rows":[]}')
        (metrics / 'ui-scores.json').write_text('{"summary":{"scored":99}}')
        (metrics / 'video-metrics.json').write_text('{"summary":{"videoComposite":{"mean":1}}}')
        with redirect_stdout(io.StringIO()), redirect_stderr(io.StringIO()):
            self.assertEqual(ui_scores.run(str(self.config), write=False), 2)
            category = metrics_behavioral.run(str(self.config), SimpleNamespace(video_a=None, video_b=None))
        self.assertEqual(category['existing']['eventInteraction']['scored'], 0)
        self.assertEqual(category['uiScores']['summary']['scored'], 0)
        self.assertIsNone(category['existing']['video']['videoComposite']['mean'])
        self.assertEqual(category['videoMetrics']['summary']['videoComposite']['n'], 0)

    def test_gate_and_event_use_same_config_noise_floor_and_ratio_boundary(self):
        image = Image.new('RGB', (32, 32))
        image.putpixel((0, 0), (128, 128, 128))
        image.save(self.after)
        self.cfg['interactionEffect'] = dict(pixelMaeMin=.1, pixelDiffRatioMin=.01)
        self.assertEqual(self.event()['eventUi'], 1)
        nf = self.ends / 'metrics' / 'noise-floor.json'
        nf.parent.mkdir(parents=True)
        nf.write_text(json.dumps(dict(suggestedThresholds=dict(interactionMae=.2))))
        self.assertIsNone(self.event()['eventUi'])
        self.assertFalse(lib.interaction_effect(self.before, self.after, cfg=self.cfg)['changed'])
        self.cfg['interactionEffect']['pixelDiffRatioMin'] = 1/1024
        self.assertTrue(lib.interaction_effect(self.before, self.after, cfg=self.cfg)['changed'])
        self.assertEqual(self.event()['eventUi'], 1)
        self.assertEqual(self.event()['pixelEffect']['target']['maeMin'], .2)
        for bad in (False, float('nan'), float('inf'), 0, 1.1):
            self.cfg['interactionEffect']['pixelDiffRatioMin'] = bad
            with self.assertRaises(ValueError):
                self.event()

    def test_target_only_changes_are_diagnosed_and_source_only_is_a_miss(self):
        Image.new('RGB', (32, 32), 'white').save(self.after)
        target = ui_scores.event_ui(self.before, self.before, self.before, self.after)
        self.assertEqual(target['na'], 'EXTRA_INTERACTION_EFFECT')
        source = ui_scores.event_ui(self.before, self.after, self.before, self.before)
        self.assertEqual(source['pixelVerdict'], 'MISSING_INTERACTION_EFFECT')
        self.assertLess(source['eventUi'], 1)

    def test_current_artifacts_override_stale_capture_verdict_without_losing_data_receipt(self):
        (self.root / 'manifest.json').write_text(json.dumps(dict(after=[{'id': 'page'}])))
        interaction = self.ends / 'interaction' / 'page'
        interaction.mkdir(parents=True)
        for end in ('source', 'target'):
            folder = self.ends / end
            folder.mkdir()
            for tag in ('page', 'page#after'):
                (folder / (tag+'.png')).write_bytes(self.before.read_bytes())
                (folder / (tag+'.dom.json')).write_text(json.dumps(tree(node())))
            for phase in ('before', 'after'):
                for rep in ('a', 'b'):
                    (interaction / f'{end}-{phase}_{rep}.png').write_bytes(self.before.read_bytes())
            (interaction / f'{end}.log').write_text('EVAL_INTERACTION FIXTURE_BOUND')
            row = dict(fixtureId='page', interactionEffect=dict(changed=True, data=False),
                       inputSha256s=['1'*64], afterInputSha256s=[('2' if end == 'source' else '1')*64])
            (interaction.parent / f'capture-manifest-{end}.json').write_text(json.dumps(dict(rows=[row])))
        doc, _ = render_fidelity.compute(self.config)
        effect = doc['interactionValidationSamples']['effect']['page']
        self.assertEqual(effect['verdict'], 'MISSING_INTERACTION_EFFECT')
        self.assertEqual(effect['source']['channels'], ['data'])
        self.assertFalse(effect['target']['changed'])
        Image.new('RGB', (32, 32), 'white').save(self.ends / 'target' / 'page#after.png')
        current, _ = render_fidelity.compute(self.config, doc)
        self.assertFalse(render_fidelity.check(current, doc))
        path = interaction.parent / 'capture-manifest-source.json'
        source = json.loads(path.read_text())['rows'][0]
        source['interactionEffect']['data'] = True
        partial = dict(source)
        del partial['inputSha256s']
        for bad in (dict(run='previous', rows=[source]), dict(end='target', rows=[source]),
                    dict(rows=[partial]), dict(rows=[source, source])):
            path.write_text(json.dumps(bad))
            current, _ = render_fidelity.compute(self.config)
            self.assertEqual(current['interactionValidationSamples']['effect']['page']['verdict'],
                             'EXTRA_INTERACTION_EFFECT')

    def test_step_denominators_separate_reference_miss_from_target_miss(self):
        def step(i, a, b):
            return dict(stepId=str(i), action='tap', source=dict(changed=a), target=dict(changed=b))
        g = dict(planned=2, steps=[step(0, True, True), step(1, False, False)], settledSsimMean=1)
        row = dict(gestures=g, keyframeSsimMean=1, sceneChangeParity=1)
        result = scoring.evaluate(row, scoring.V2, 'navigation')
        self.assertEqual(result['stepAgreement'], .5)
        report = result['stepCoverage']
        self.assertEqual((report['planned'], report['sourceValid'], report['comparable'], report['matched']),
                         (2, 1, 1, 1))
        self.assertEqual(report['steps'][1]['reason'], 'SOURCE_EFFECT_UNVERIFIED')
        result = scoring.evaluate(row, scoring.V2, 'pager')
        self.assertEqual(result['na'], 'SOURCE_PAGE_MISSED')
        self.assertEqual(result['stepCoverage']['comparable'], 0)
        g['steps'][1] = step(1, True, False)
        report = scoring.evaluate(row, scoring.V2, 'navigation')['stepCoverage']
        self.assertEqual((report['sourceValid'], report['comparable'], report['matched']), (2, 2, 1))
        self.assertEqual(report['steps'][1]['reason'], 'TARGET_EFFECT_MISSING')
        with self.assertRaisesRegex(ValueError, 'GESTURE_STEP_MISMATCH'):
            scoring.evaluate(row, scoring.V2, 'navigation', [dict(stepId='1'), dict(stepId='0')])

    def test_missing_recording_keeps_source_plan_and_step_ids(self):
        state = self.cfg['stateMatrix'][0]
        state.update(behaviorClass='navigation', actionTimeline=dict(steps=[
            dict(stepId='open', action='tap'), dict(stepId='back', action='tap')]))
        self.config.write_text(json.dumps(self.cfg))
        with redirect_stdout(io.StringIO()):
            doc = video.run(str(self.config), write=False)
        row = doc['perState'][0]
        self.assertEqual([s['stepId'] for s in row['stepCoverage']['steps']], ['open', 'back'])
        self.assertEqual(doc['summary']['stepCoverage'], dict(planned=2, sourceValid=0, comparable=0, matched=0))
        self.assertNotIn('videoComposite', row)

    def test_moving_frame_duration_and_step_binding(self):
        a = np.zeros((20, 32, 32), dtype=np.uint8)
        b = a.copy()
        b[8:] = 255
        event = dict(stepId='next', startMs=500, endMs=600, action='tap')
        pair = gestures.compare(a, b, [event], [event])
        self.assertEqual(pair['motionBasis'], 'moving-frame-count')
        self.assertEqual(pair['steps'][0]['motionDeltaMs'], 1000/gestures.FPS)
        self.assertEqual(pair['steps'][0]['stepId'], 'next')
        self.assertNotIn('checkpointDeltaMs', pair['steps'][0])
        with self.assertRaisesRegex(ValueError, 'GESTURE_STEP_MISMATCH'):
            gestures.compare(a, b, [event], [dict(event, stepId='other')])


    def test_data_and_calibration_only_use_well_formed_observations(self):
        digest = 'a'*64
        for bad in (None, [], [None], 'a'*64, ['abc'], [digest, 'q'*64]):
            self.assertIsNone(lib.interaction_effect_data_changed(bad, [digest]))
            self.assertIsNone(lib.interaction_effect_data_changed([digest], bad))
        self.assertFalse(lib.interaction_effect_data_changed([digest], [digest.upper()]))
        for field in ('calibrated', 'basisConsistent'):
            with self.assertRaisesRegex(ValueError, 'calibration'):
                lib.interaction_pixel_rule(self.cfg, {field: 'false'})

    def test_gesture_clock_and_cached_motion_cannot_change_units(self):
        frame = np.zeros((20, 32, 32), dtype=np.uint8)
        frame[8:] = 255
        event = dict(stepId='next', index=0, startMs=500, endMs=600, action='tap')
        for bad in (dict(timeUnit='s'), dict(clockOrigin='boot'), dict(index=False),
                    dict(startMs=True), dict(startMs=600), dict(endMs=600.5)):
            with self.assertRaisesRegex(ValueError, 'INVALID_GESTURE_TIMELINE'):
                gestures.compare(frame, frame, [event], [dict(event, **bad)])
        pair = gestures.compare(frame, frame, [event], [event])
        row = dict(state='page', evidence={}, gestures=pair, keyframeSsimMean=1)
        row.update(scoring.evaluate(row, scoring.V2, 'navigation'))
        requests = dict(page=dict(stateSpec=dict(behaviorClass='navigation')))
        summary = dict(videoComposite=lib.mean_agg([row], 'videoComposite'), scoringVersion=scoring.V2)
        doc = dict(perState=[row], summary=summary)
        with patch.object(video, 'evidence', return_value={}):
            video.checked_rows(self.cfg, requests, doc)
            for data, field, bad in ((pair, 'motionUnit', 's'), (pair, 'sampleFps', 24),
                                     (pair['steps'][0], 'motionDeltaMs', 12),
                                     (pair['steps'][0]['source'], 'movingFrames', True),
                                     (row['stepCoverage'], 'matched', True)):
                with self.subTest(field=field), patch.dict(data, {field: bad}):
                    with self.assertRaises(ValueError):
                        video.checked_rows(self.cfg, requests, doc)

    def test_step_effect_and_coverage_require_boolean_and_independent_title_evidence(self):
        step = dict(stepId='next', action='tap', source=dict(changed=True), target=dict(changed=True))
        row = dict(gestures=dict(planned=1, steps=[step], settledSsimMean=1), keyframeSsimMean=1)
        for side in ('source', 'target'):
            for value in (1, 'true', None):
                with patch.dict(step[side], changed=value):
                    with self.assertRaisesRegex(ValueError, 'INVALID_GESTURE_EFFECT'):
                        scoring.evaluate(row, scoring.V2, 'navigation')
        row['evidence'] = dict(titleRegion=[0, 0, 1, 1])
        labels = dict(source=['A', 'A'], target=['A', None])
        row['gestures']['titles'] = dict(labels=labels)
        result = scoring.evaluate(row, scoring.V2, 'pager')
        self.assertEqual(result['na'], 'TITLE_EVIDENCE_INCOMPLETE')
        self.assertEqual(result['stepCoverage']['sourceValid'], 0)
        labels['source'][1] = 'B'
        del labels['target']
        result = scoring.evaluate(row, scoring.V2, 'pager')
        self.assertEqual(result['stepCoverage']['sourceValid'], 1)
        self.assertEqual(result['stepCoverage']['comparable'], 0)


    def test_app_content_rechecks_partial_data_and_dom_provenance(self):
        files = {self.root / ('page'+suffix): self.before.read_bytes() for suffix in ('.png', '#after.png')}
        before, after = self.root / 'page.dom.json', self.root / 'page#after.dom.json'
        files[before] = json.dumps(tree(node())).encode()
        final = dict(tree(node()), stateId='page#after', captureTime=100)
        files[after] = json.dumps(final).encode()
        row = dict(afterInputSha256s=['a'*64], interactionEffect=dict(data=True))
        sync_app_content._refresh_interaction(row, self.root, 'page', files)
        self.assertFalse(row['interactionEffect']['changed'])
        self.assertIsNone(row['interactionEffect']['data'])
        for path, value in files.items():
            path.write_bytes(value)
        sync_app_content._refresh_interaction(row, self.root, 'page', None)
        row['interactionEffect']['data'] = True
        with self.assertRaisesRegex(ValueError, 'manifest interaction effect mismatch'):
            sync_app_content._refresh_interaction(row, self.root, 'page', None)
        final['nodes'] = [node(text='B')]
        after.write_text(json.dumps(final))
        self.assertTrue(lib.interaction_effect(None, None, before, after)['changed'])
        for bad in (dict(stateId='other'), dict(viewport=[32, 64]), dict(unit='px')):
            after.write_text(json.dumps(dict(final, **bad)))
            self.assertFalse(lib.interaction_effect(None, None, before, after)['changed'])
