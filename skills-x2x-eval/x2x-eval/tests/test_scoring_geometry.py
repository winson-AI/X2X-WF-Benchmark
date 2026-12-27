"""Geometry shared by still, after, video and gesture scoring."""
from contextlib import redirect_stderr
import hashlib
import io
import json
from types import SimpleNamespace
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest

import numpy as np
from PIL import Image

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'scripts'))
import comparability_gate
import eval_lib as L
import geometry_contract as geo
import gesture_metrics as gesture
import pixel_metrics as pixel
import video_metrics as video


class ScoringGeometryTest(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.ends = {end: self.root / 'ends' / end for end in ('source', 'target')}
        self.config = self.root / 'config.json'
        self.cfg = dict(run={'outputRoot': str(self.root / 'ends')}, ends={},
                        dataContract={'failClosed': True},
                        stateMatrix=[dict(state='demo', kind='page', unit='page')])
        self.config.write_text(json.dumps(self.cfg))
        self.bounds = [7, 11, 80, 96]
        self.cs = geo.capture_space([96, 128], self.bounds, pre_cropped=True)
        self.vs = geo.capture_space([96, 128], self.bounds, pre_cropped=False)
        self.image = Image.fromarray(np.random.default_rng(1).integers(0, 256, (96, 80, 3), dtype=np.uint8))
        for path in self.ends.values():
            path.mkdir(parents=True)
            self.image.save(path / 'demo.png')
            (path / 'demo.capture.json').write_text(json.dumps(dict(captureSpace=self.cs,
                                                                   videoCaptureSpace=self.vs)))

    def test_pixelmatch_uses_the_same_srgb_scale_on_both_sides_of_the_knee(self):
        import ext_metrics_lib as ext
        self.assertTrue(np.all(np.diff(pixel._SRGB_LIN) > 0))
        self.assertAlmostEqual(pixel._SRGB_LIN[10], 10 / 255 / 12.92)
        np.testing.assert_allclose(pixel._SRGB_LIN, ext._SRGB_LIN, rtol=1e-7)
        gray = np.full((10, 10, 3), 10, dtype=np.uint8)
        with np.errstate(invalid='raise'):
            self.assertEqual(pixel.pixelmatch_metrics(gray, gray + 1)['diffPixels'], 0)
            self.assertEqual(pixel.pixelmatch_metrics(gray, gray + 245)['diffPixels'], 100)

    def test_layout_profile_is_valid_json_for_constant_offsets(self):
        def profile(offsets):
            pairs = [dict(ax=10, bx=10, aw=12, bw=12, ay=20*i, by=20*i-dy)
                     for i, dy in enumerate(offsets)]
            with np.errstate(invalid='raise', divide='raise'):
                row = L.layout_metrics(pairs)
            json.dumps(row, allow_nan=False)
            self.assertEqual((row['layout'], row['layoutAligned']), (1, 1))
            return row['offsetProfile']['depthCorrelation']
        self.assertIsNone(profile([0, 0, 0]))
        self.assertIsNone(profile([8, 8, 8]))
        self.assertIsNone(profile([4, 0]))
        self.assertEqual(profile([1, 2, 3]), 1)
        self.assertEqual(profile([1, 2, 1]), 0)

    def test_direct_screenshot_and_after_are_bound_to_declared_digests(self):
        folder = self.ends['source']
        receipt = folder / 'demo.capture.json'
        expected = hashlib.sha256((folder / 'demo.png').read_bytes()).hexdigest()
        self.image.save(folder / 'demo#after.png')
        data = dict(captureSpace=self.cs, screenshot=dict(sha256=expected), after=dict(sha256=expected))
        receipt.write_text(json.dumps(data))
        for state in ('demo', 'demo#after'):
            L.screenshot_spaces(self.cfg, state, self.ends)
            path = folder / (state + '.png')
            Image.new('RGB', (80,96), 'white').save(path)
            with self.assertRaisesRegex(ValueError, 'digest mismatch'):
                L.screenshot_spaces(self.cfg, state, self.ends)
            self.image.save(path)
        data['evidence'] = dict(captureSpace=dict(self.cs, statusBarPx=1))
        receipt.write_text(json.dumps(data))
        with self.assertRaisesRegex(ValueError, 'statusBarPx'):
            L.screenshot_spaces(self.cfg, 'demo', self.ends)

    def test_raw_screen_crops_content_then_subject_and_validates_dimensions(self):
        path = self.ends['source']
        movie = path / 'demo.mp4'
        frame = path / 'frame.png'
        raw = Image.new('RGB', (96, 128), 'red')
        raw.paste(self.image, tuple(self.bounds[:2]))
        raw.save(frame)
        content = L.video_content_box(movie, raw.size)
        self.assertEqual(content, self.bounds)
        with self.assertRaisesRegex(ValueError, 'videoCaptureSpace'):
            L.video_content_box(movie, self.image.size)
        with self.assertRaisesRegex(ValueError, 'subject'):
            L.crop_video_frames([frame], content, [78, 15, 5, 6])
        L.crop_video_frames([frame], content, [10, 15, 5, 6])
        with Image.open(frame) as actual:
            self.assertEqual(actual.size, (5, 6))
            self.assertEqual(actual.tobytes(), self.image.crop((10, 15, 15, 21)).tobytes())

    def test_receipt_controls_video_cropping_and_rejects_stale_bytes(self):
        path = self.ends['source']
        movie = path / 'demo.mp4'
        receipt = path / 'demo.capture.json'
        receipt.write_text(json.dumps(dict(captureSpace=self.cs, videoCaptureSpace=self.cs)))
        self.assertEqual(L.video_content_box(movie, self.image.size), [0, 0, 80, 96])
        receipt.write_text(json.dumps(dict(captureSpace=self.cs)))
        self.assertEqual(L.video_content_box(movie, (96, 128)), self.bounds)
        with self.assertRaises(ValueError):
            L.video_content_box(movie, (97, 128))
        receipt.write_text(json.dumps(dict(captureSpace=self.cs, video={'sha256': 'a'*64})))
        movie.write_bytes(b'wrong video')
        with self.assertRaisesRegex(ValueError, 'digest'):
            L.video_content_box(movie, self.image.size)

    def test_gate_preserves_original_pixels_and_refuses_unprojected_after(self):
        row = pixel.compute(self.config, no_lpips=True)['perState'][0]
        self.assertEqual(row['crop']['comparisonViewport'], [80, 96])
        self.assertEqual(row['ssim'], 1)
        for path in self.ends.values():
            self.image.save(path / 'demo#after.png')
        self.assertTrue(L.subject_crop_box(self.cfg, 'demo#after', self.ends)['preCropped'])
        Image.new('RGB', (96, 128)).save(self.ends['target'] / 'demo#after.png')
        with self.assertRaisesRegex(ValueError, 'size'):
            L.subject_crop_box(self.cfg, 'demo#after', self.ends)
        (self.ends['target'] / 'demo.capture.json').write_text(json.dumps(dict(captureSpace=self.vs)))
        row = pixel.compute(self.config, no_lpips=True)['perState'][0]
        self.assertEqual(row['na'], 'CAPTURE_SPACE_MISMATCH')
        self.assertNotIn('ssim', row)
        doc = comparability_gate.gate(dict(states=self.cfg['stateMatrix'], roots=self.ends))
        self.assertIn('CAPTURE_SPACE_MISMATCH', [r['code'] for r in doc['rows'][0]['reasons']])

    def test_canvas_projection_is_applied_to_roi_and_bands_not_original_delta(self):
        rect = dict(x=123, y=1152, w=49, h=24)
        delta = dict(dx=2, dy=1, iou=.9)
        crop = dict(mode='subject-bbox', box=rect, subjectDelta=delta,
                    ends={end: {'box': rect} for end in self.ends}, contentBand=[96, 2208])
        scaled = L.comparison_crop(crop, {e: [1080, 2304] for e in self.ends}, [1080, 2400])
        self.assertEqual(scaled['box'], dict(x=123, y=1200, w=49, h=25))
        self.assertEqual(scaled['ends']['target']['box'], scaled['box'])
        self.assertEqual(scaled['contentBand'], [100, 2300])
        self.assertEqual(scaled['subjectDelta'], delta)
        self.assertEqual(crop['box']['y'], 1152)

    def test_legacy_and_xywh_title_regions_are_explicit(self):
        xywh = dict(unit='ratio', rectFormat='xywh', bounds=[.25, .25, .25, .5])
        self.assertEqual(gesture.title_box(xywh), gesture.title_box([.25, .25, .5, .75]))
        with self.assertRaises(ValueError):
            gesture.title_box(dict(xywh, bounds=[.5, 0, .75, .25]))
        with self.assertRaises(ValueError):
            gesture.title_box(dict(xywh, unit='px'))

    def test_after_artifact_suffix_alone_does_not_count_as_dom_change(self):
        before, after = self.root / 'demo.dom.json', self.root / 'demo#after.dom.json'
        before.write_text(json.dumps(dict(stateId='demo', nodes=[{'text': 'A'}])))
        after.write_text(json.dumps(dict(stateId='demo#after', nodes=[{'text': 'A'}])))
        self.assertFalse(L.interaction_effect(None, None, before, after)['changed'])
        after.write_text(json.dumps(dict(stateId='demo#after', nodes=[{'text': 'B'}])))
        self.assertTrue(L.interaction_effect(None, None, before, after)['changed'])

    @unittest.skipUnless(L.find_bin('ffmpeg'), 'video decoding requires ffmpeg')
    def test_real_video_and_gestures_exclude_system_bars_and_keep_app_edges(self):
        movies = self._movies()
        a, b = (gesture.samples(m, self.bounds) for m in movies)
        self.assertEqual(a.shape, (24, 480, 216))
        np.testing.assert_array_equal(a, b)
        row = video.run(str(self.config), write=False)['perState'][0]
        self.assertEqual(row['transientCrop']['frameContentBounds']['source'], self.bounds)
        self.assertEqual(row['keyframeSsimMean'], 1)

    def _movies(self):
        movies = []
        for end, path in self.ends.items():
            movie = path / 'demo.mp4'
            movies.append(movie)
            # Encode lossless RGB with different margins and identical app pixels.
            raw = Image.new('RGB', (96, 128), 'red' if end == 'source' else 'blue')
            raw.paste(self.image, tuple(self.bounds[:2]))
            subprocess.run([L.find_bin('ffmpeg'), '-v', 'error', '-f', 'rawvideo',
                            '-pix_fmt', 'rgb24', '-s', '96x128', '-framerate', '12', '-i', '-',
                            '-c:v', 'png', '-f', 'mov', str(movie)], input=raw.tobytes()*24,
                           timeout=30, check=True)
        return movies

    @unittest.skipUnless(L.find_bin('ffmpeg'), 'video decoding requires ffmpeg')
    def test_raw_interaction_and_explicit_video_pair_consume_content_receipt(self):
        import ext_metrics_lib as ext
        import metrics_behavioral
        import ui_scores
        a, b = self._movies()
        args = SimpleNamespace(video_a=str(a), video_b=str(b), gesture_times=None, video_label=None)
        row = metrics_behavioral._recording(args)
        self.assertEqual(row['evidence']['frameContentBounds']['source'], self.bounds)
        scores = ui_scores.video_score(str(a), str(b), {}, '')
        self.assertEqual(scores['frameSsim'], 1)
        interaction = self.root / 'ends' / 'interaction' / 'demo' / 'source.mp4'
        interaction.parent.mkdir(parents=True)
        interaction.write_bytes(a.read_bytes())
        receipt = a.with_suffix('.capture.json')
        doc = json.loads(receipt.read_text())
        doc['interactionDigests'] = {'source.mp4': hashlib.sha256(a.read_bytes()).hexdigest()}
        receipt.write_text(json.dumps(doc))
        frames, _, na = ext._video_frames(interaction, downscale=1)
        self.assertIsNone(na)
        self.assertEqual(frames[0].shape, (96, 80))
        interaction.write_bytes(b.read_bytes())
        self.assertIn('digest mismatch', ext._video_frames(interaction)[2])
        b.with_suffix('.capture.json').unlink()
        self.assertEqual(metrics_behavioral._recording(args)['na'], 'VIDEO_CAPTURE_SPACE_MISMATCH')
        self.assertEqual(ext._video_frames(b, downscale=1)[0][0].shape, (128, 96))

    def _recorded_tree(self):
        return dict(version=1, stateId='demo', viewport=[80,96], unit='ratio',
                    rectFormat='xywh', coordinateSpace='app-content', capabilities={'text': False},
                    nodes=[dict(depth=1, role='image', bounds=[.1, .1, .6, .6])])

    def test_dom_scoring_requires_same_state_viewport_and_bound_bytes(self):
        import dom_metrics
        dom = self._recorded_tree()
        for side in self.ends.values():
            (side/'demo.dom.json').write_text(json.dumps(dom))
        self.assertEqual(dom_metrics.run(self.config, write=False), 0)
        for patch in (dict(stateId='other'), dict(viewport=[96,128]), dict(coordinateSpace='raw-screen'), {}):
            side = self.ends['source']
            (side/'demo.dom.json').write_text(json.dumps(dict(dom, **patch)))
            if not patch:
                (side/'demo.capture.json').write_text(json.dumps(dict(captureSpace=self.cs,
                    channels={'dom': {'sha256': 'a'*64}})))
            with redirect_stderr(io.StringIO()):
                self.assertEqual(dom_metrics.run(self.config), 2)
            doc = json.loads((self.root/'ends/metrics/dom-metrics.json').read_text())
            self.assertEqual(doc['perState'][0]['na'], 'DOM_CAPTURE_MISMATCH')
            self.assertEqual(doc['summary']['domComposite']['n'], 0)

    def test_mismatched_views_are_not_silently_trimmed_to_a_common_corner(self):
        import ui_scores
        left = self.ends['source'] / 'demo.png'
        right = self.ends['target'] / 'demo.png'
        after = self.ends['target'] / 'next.png'
        self.image.crop((0, 0, 79, 95)).save(after)
        self.assertEqual(ui_scores.event_ui(left, left, right, after)['na'], 'EVENT_VIEWPORT_MISMATCH')
        self.assertEqual(ui_scores.pixel_score(left, after, {}, False)['na'], 'SIZE_MISMATCH')

    def test_native_content_without_valid_ssim_window_keeps_na(self):
        short = geo.capture_space([96,128], [7,11,80,12], pre_cropped=True)
        for side in self.ends.values():
            self.image.crop((0,0,80,12)).save(side/'demo.png')
            (side/'demo.capture.json').write_text(json.dumps(dict(captureSpace=short)))
        result = pixel.compute(self.config, no_lpips=True)
        self.assertEqual(result['perState'][0]['na'], 'NO_VALID_SSIM_WINDOW')
        json.dumps(result, allow_nan=False)

    def test_synchronized_frozen_dom_supports_component_without_platform_xml(self):
        for side in self.ends.values():
            (side/'demo.dom.json').write_text(json.dumps(self._recorded_tree()))
        self.cfg['stateMatrix'][0].update(unit='component', kind='static')
        self.config.write_text(json.dumps(self.cfg))
        row = pixel.compute(self.config, no_lpips=True)['perState'][0]
        self.assertEqual(row['ssim'], 1)
        (self.ends['target']/'demo.dom.json').unlink()
        row = pixel.compute(self.config, no_lpips=True)['perState'][0]
        self.assertNotIn('ssim', row)
        self.assertIn('missing', row['na'])

    def test_after_receipt_cannot_hide_base_digest_or_mismatched_identity(self):
        for path in self.ends.values():
            self.image.save(path/'demo#after.png')
            (path/'demo#after.capture.json').write_text(json.dumps(dict(captureSpace=self.cs)))
        source = self.ends['source']
        base = source/'demo.capture.json'
        base.write_text(json.dumps(dict(captureSpace=self.cs, after=dict(sha256='a'*64))))
        with self.assertRaisesRegex(ValueError, 'after digest mismatch'):
            L.screenshot_spaces(self.cfg, 'demo#after', self.ends)
        for patch in (dict(end='target'), dict(state='wrong'), dict(status='FAILED'),
                      dict(captureSpace=dict(mode='app-content', unit='dp'))):
            base.write_text(json.dumps({**dict(captureSpace=self.cs), **patch}))
            with self.assertRaises(ValueError):
                L.screenshot_spaces(self.cfg, 'demo', self.ends)

    def test_gate_validates_the_overridden_png_and_receipt(self):
        alternate = self.ends['source'] / 'override.png'
        self.image.save(alternate)
        alternate.with_suffix('.capture.json').write_text(json.dumps(dict(
            captureSpace=self.cs, screenshot=dict(sha256='a'*64))))
        state = dict(self.cfg['stateMatrix'][0], sourcePng=str(alternate))
        doc = comparability_gate.gate(dict(states=[state], roots=self.ends))
        self.assertIn('CAPTURE_SPACE_MISMATCH', [r['code'] for r in doc['rows'][0]['reasons']])

    def _import(self, states, run='round'):
        import handoff_contract as hc
        doc = dict(runId=run, protocol=hc.PROTOCOL, states=states)
        cfg = hc.to_eval_config(doc, self.root/run, self.root)
        self.config.write_text(json.dumps(cfg))
        return cfg

    def test_state_beats_colliding_fixture_alias_at_the_ui_gate(self):
        import ui_scores
        a = dict(state='demo', kind='page', unit='page', fixtureId='other', captureSpace=self.cs,
                 artifacts={e: dict(screenshot='demo.png') for e in self.ends})
        b = dict(a, state='other', fixtureId='another-fixture',
                 stateBucket='remote-controlled', bucketReason='external')
        self._import([a, b])
        result = ui_scores.run(str(self.config), no_lpips=True, write=False)
        self.assertEqual([r['status'] for r in result['pageStates']], ['SCORED', 'N/A'])

    @unittest.skipUnless(L.find_bin('ffmpeg') and L.find_bin('ffprobe'), 'requires ffmpeg and ffprobe')
    def test_handoff_navigation_uses_only_measured_per_end_video_windows(self):
        import ui_scores
        state = dict(state='demo', kind='page', unit='page', behaviorClass='navigation',
                     actionTimeline=dict(seconds=2, mode='fixed-offset', clockOrigin='video-start',
                                         steps=[dict(stepId='move', index=0, action='tap', atMs=400)]),
                     captureSpace=self.cs, artifacts={})
        for side, folder in self.ends.items():
            timeline = [dict(stepId='move', index=0, action='tap', startMs=450 if side=='source' else 500,
                             endMs=600)]
            receipt = dict(state='demo', end=side, captureSpace=self.cs, videoCaptureSpace=self.vs,
                           evidence=dict(videoTimeline=timeline))
            (folder/'demo.capture.json').write_text(json.dumps(receipt))
            state['artifacts'][side] = dict(screenshot='demo.png', captureReceipt='demo.capture.json',
                                            video='demo.mp4')
            raw = Image.new('RGB', (96, 128), 'blue' if side=='source' else 'green')
            raw.paste(self.image, tuple(self.bounds[:2]))
            frames = raw.tobytes()*12
            raw.paste('white', (7, 11, 87, 107))
            frames += raw.tobytes()*12
            subprocess.run([L.find_bin('ffmpeg'), '-v','error','-f','rawvideo','-pix_fmt','rgb24',
                            '-s','96x128','-framerate','12','-i','-', '-c:v','libx264rgb','-crf','0',
                            str(folder/'demo.mp4')], input=frames, check=True, timeout=30)
        self._import([state])
        result = ui_scores.run(str(self.config), no_lpips=True, write=False)
        record = result['pageStates'][0]['video']
        self.assertEqual(record['videoComposite'], 1)
        step = record['gestures']['steps'][0]
        self.assertEqual([step[e]['startMs'] for e in self.ends], [450,500])
        for side in self.ends:
            del state['artifacts'][side]['captureReceipt']
        self._import([state], 'no-window')
        result = ui_scores.run(str(self.config), no_lpips=True, write=False)
        self.assertEqual(result['videoStates'][0]['na'], 'GESTURE_TIMELINE_MISSING')
        self.assertNotIn('videoComposite', result['videoStates'][0])
