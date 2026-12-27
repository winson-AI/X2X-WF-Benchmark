"""Regression tests for reference validity, sequencing and recorder independence."""
import sys
import unittest
from pathlib import Path
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'scripts'))
import video_metrics
import video_scoring as vs


class VideoScoringTest(unittest.TestCase):
    def setUp(self):
        self.labels = dict(source=['A', 'B', 'C', 'D'], target=[' a ', 'b', 'c', 'd'])
        self.steps = [dict(source=dict(changed=True), target=dict(changed=True)) for _ in range(3)]
        self.row = dict(state='guide', evidence=dict(titleRegion=[0, 0, 1, 1]),
                        durationRatio=1, frameCountRatio=1, keyframeSsimMean=.8, sceneChangeParity=1,
                        gestures=dict(planned=3, steps=self.steps, settledSsimMean=.9,
                                      titles=dict(labels=self.labels)))

    def score(self, behavior='pager'):
        return vs.evaluate(self.row, vs.version({}), behavior)

    def test_recorder_variation_only_affects_v1(self):
        self.assertEqual(self.score()['videoComposite'], .89)
        self.assertEqual(vs.evaluate(self.row, vs.V1, 'pager')['videoComposite'], .9)
        self.row.update(durationRatio=.8, frameCountRatio=.2)
        self.assertEqual(self.score()['videoComposite'], .89)
        self.assertEqual(vs.evaluate(self.row, vs.V1, 'pager')['videoComposite'], .75)

    def test_order_matters_even_when_both_sides_move(self):
        self.labels['target'][1:3] = ['C', 'B']
        result = self.score()
        self.assertEqual(result['stepCheck']['mismatches'], [1, 2])
        self.assertEqual(result['videoComposite'], .69)

    def test_reference_miss_invalidates_but_target_miss_counts_once(self):
        self.labels['target'][1] = 'A'
        self.steps[0]['target']['changed'] = False
        self.assertEqual(self.score()['stepCheck']['failed'], [1])
        self.assertEqual(self.score()['videoComposite'], .79)
        self.labels['source'][1] = 'A'
        self.assertEqual(self.score()['na'], 'SOURCE_PAGE_MISSED')
        self.assertNotIn('videoComposite', self.score())

    def test_reference_motion_without_page_change(self):
        self.labels['source'][2] = 'B'
        self.assertEqual(self.score()['stepCheck']['sourceMisses'], [2])
        self.assertEqual(self.score()['na'], 'SOURCE_PAGE_MISSED')

    def test_unreadable_or_wrong_start_never_falls_back(self):
        self.labels['target'][0] = 'B'
        self.assertEqual(self.score()['na'], 'INITIAL_TITLE_MISMATCH')
        self.labels['target'][0] = None
        self.assertEqual(self.score()['na'], 'TITLE_EVIDENCE_INCOMPLETE')
        del self.row['gestures']['titles']
        self.assertEqual(self.score()['na'], 'TITLE_EVIDENCE_MISSING')
        self.row['evidence'].clear()
        self.assertEqual(self.score()['na'], 'PAGE_SEQUENCE_UNVERIFIED')

    def test_navigation_counts_all_planned_steps(self):
        self.row['evidence'].clear()
        for end in ('source', 'target'):
            self.steps[0][end]['changed'] = False
        result = self.score('navigation')
        self.assertEqual(result['stepCheck']['basis'], 'change-only')
        self.assertEqual(result['stepCheck']['matched'], 2)
        self.assertEqual(result['videoComposite'], .79)
        for step in self.steps:
            step['source']['changed'] = False
        self.assertEqual(self.score('navigation')['na'], 'NO_SOURCE_TRANSITION')

    def test_no_timeline_or_missing_metrics(self):
        del self.row['gestures']
        self.assertEqual(self.score()['na'], 'GESTURE_TIMELINE_MISSING')
        self.assertEqual(self.score('transient')['videoComposite'], .86)
        self.row['keyframeSsimMean'] = -.1
        self.assertEqual(self.score('transient')['videoComposite'], .3)
        self.row['keyframeSsimMean'] = float('nan')
        self.assertEqual(self.score('transient')['na'], 'VIDEO_METRIC_MISSING')

    def test_version_and_cached_decision(self):
        for config in ([], 'video-v2', dict(version='video-v3')):
            with self.assertRaises(ValueError):
                vs.version(dict(videoScoring=config))
        doc = dict(summary={}, perState=[self.row])
        self.row['videoComposite'] = .9
        requests = {'guide': dict(stateSpec=dict(behaviorClass='pager'))}
        with patch.object(video_metrics, 'evidence', return_value=self.row['evidence']):
            with self.assertRaisesRegex(ValueError, '版本'):
                video_metrics.checked_rows({}, requests, doc)
            video_metrics.checked_rows({'videoScoring': {'version': vs.V1}}, requests, doc)
            doc['summary']['scoringVersion'] = vs.V2
            self.row.update(self.score())
            doc['summary']['videoComposite'] = video_metrics.L.mean_agg([self.row], 'videoComposite')
            video_metrics.checked_rows({}, requests, doc)
            self.labels['target'][2] = 'D'
            with self.assertRaisesRegex(ValueError, '步骤证据'):
                video_metrics.checked_rows({}, requests, doc)

    def test_decode_failure_and_vfr_low_fps_disclosure(self):
        import json
        import tempfile
        from PIL import Image
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            for end in ('source', 'target'):
                (root / 'ends' / end).mkdir(parents=True)
                (root / 'ends' / end / 'demo.mp4').write_bytes(b'fake-mp4')
            cfg_path = root / 'eval-config.json'
            cfg_path.write_text(json.dumps({
                'run': {'id': 't', 'outputRoot': str(root / 'ends')},
                'ends': {'source': {'project': str(root)}, 'target': {'project': str(root)}},
                'dataContract': {'failClosed': True},
                'stateMatrix': [{'state': 'demo', 'unit': 'page', 'kind': 'page'}],
            }))
            with patch.object(video_metrics, '_find_bin', return_value='/opt/homebrew/bin/ffmpeg'), \
                 patch.object(video_metrics, 'probe', return_value=(5.0, 20)), \
                 patch.object(video_metrics, 'extract_frames', side_effect=RuntimeError('DECODE_ERROR: -12911')):
                doc = video_metrics.run(str(cfg_path), write=False)
            self.assertEqual(doc['perState'][0]['na'], 'VIDEO_DECODE_FAILED')
            self.assertTrue(any('视频解码失败' in n for n in doc['summary']['naNotes']))

            frames_dir = root / 'frames'
            frames_dir.mkdir()
            fake_frames = []
            for i in range(6):
                fp = frames_dir / f'f{i:04d}.png'
                Image.new('L', (64, 64), 40 + i * 20).save(fp)
                fake_frames.append(str(fp))
            with patch.object(video_metrics, '_find_bin', return_value='/opt/homebrew/bin/ffmpeg'), \
                 patch.object(video_metrics, 'probe', return_value=(10.0, 40)), \
                 patch.object(video_metrics, 'extract_frames', return_value=fake_frames):
                doc_vfr = video_metrics.run(str(cfg_path), write=False)
            warn = doc_vfr['perState'][0].get('vfrLowFpsWarning')
            self.assertIsNotNone(warn)
            self.assertEqual(warn['sourceFps'], 4.0)
            self.assertEqual(warn['targetFps'], 4.0)
