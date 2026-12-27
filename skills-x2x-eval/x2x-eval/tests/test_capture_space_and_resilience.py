import json
import os
import subprocess
import sys
import tempfile
import unittest
from unittest import mock

from PIL import Image

SCRIPTS = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), 'scripts')
if SCRIPTS not in sys.path:
    sys.path.insert(0, SCRIPTS)

import build_report_ui
import capture_hook
import comparability_gate
import eval_lib
import preflight


def _save_rich_png(path, size=(120, 240)):
    w, h = size
    Image.frombytes('RGB', (w, h), os.urandom(w * h * 3)).save(path)


class CaptureSpaceAndResilienceTests(unittest.TestCase):
    def test_capture_space_mismatch_flags_na_and_discloses(self):
        with tempfile.TemporaryDirectory(prefix='cs-mis-') as tmp:
            sdir = os.path.join(tmp, 'source')
            tdir = os.path.join(tmp, 'target')
            os.makedirs(sdir)
            os.makedirs(tdir)
            _save_rich_png(os.path.join(sdir, 's1.png'))
            _save_rich_png(os.path.join(tdir, 's1.png'))
            with open(os.path.join(sdir, 's1.capture.json'), 'w', encoding='utf-8') as f:
                json.dump({'captureSpace': {'mode': 'full-screen', 'preCropped': False}}, f)
            with open(os.path.join(tdir, 's1.capture.json'), 'w', encoding='utf-8') as f:
                json.dump({'captureSpace': {'mode': 'app-content', 'preCropped': True}}, f)

            cfg = {
                'minColors': 1000,
                'minStd': 8,
                'requireFixtureBound': True,
                'requireSizeEqual': True,
                'roots': {'source': sdir, 'target': tdir},
                'states': [{
                    'state': 's1', 'fixtureId': 's1', 'kind': 'static',
                    'evidence': {
                        'source': {'fixtureBound': True},
                        'target': {'fixtureBound': True},
                    },
                }],
            }
            doc = comparability_gate.gate(cfg)
            row = doc['rows'][0]
            codes = {r['code'] for r in row['reasons']}
            self.assertEqual(row['verdict'], 'N/A')
            self.assertIn('CAPTURE_SPACE_MISMATCH', codes)
            cs_disc = row['disclosures'].get('captureSpace') or {}
            self.assertTrue(cs_disc.get('mismatch'))
            self.assertEqual(cs_disc.get('sourceMode'), 'full-screen')
            self.assertEqual(cs_disc.get('targetMode'), 'app-content')

    def test_precrop_app_content_skips_content_band_double_crop(self):
        with tempfile.TemporaryDirectory(prefix='cs-pre-') as tmp:
            sdir = os.path.join(tmp, 'source')
            tdir = os.path.join(tmp, 'target')
            os.makedirs(sdir)
            os.makedirs(tdir)
            xml = (
                '<hierarchy>'
                '<node bounds="[0,0][120,240]" class="android.widget.FrameLayout">'
                '<node bounds="[0,0][120,48]" resource-id="android:id/statusBarBackground"/>'
                '<node bounds="[20,4][100,44]" class="android.view.View"/>'
                '</node></hierarchy>'
            )
            blk = Image.frombytes('RGB', (80, 40), os.urandom(80 * 40 * 3))
            for d in (sdir, tdir):
                im = Image.new('RGB', (120, 240), (245, 245, 245))
                im.paste(blk, (20, 4))
                im.save(os.path.join(d, 'topcard.png'))
                with open(os.path.join(d, 'topcard.xml'), 'w', encoding='utf-8') as f:
                    f.write(xml)
                with open(os.path.join(d, 'topcard.capture.json'), 'w', encoding='utf-8') as f:
                    json.dump({'captureSpace': {'mode': 'app-content', 'preCropped': True}}, f)

            cfg = {
                'minColors': 1000,
                'minStd': 8,
                'requireFixtureBound': True,
                'requireSizeEqual': True,
                'roots': {'source': sdir, 'target': tdir},
                'states': [{
                    'state': 'topcard', 'fixtureId': 'topcard', 'kind': 'static', 'unit': 'component',
                    'evidence': {
                        'source': {'fixtureBound': True},
                        'target': {'fixtureBound': True},
                    },
                }],
            }
            crop = eval_lib.subject_crop_box(cfg, 'topcard', {'source': sdir, 'target': tdir})
            self.assertTrue(crop.get('preCropped'))
            self.assertIsNone(crop.get('contentBand'))
            self.assertEqual(crop.get('mode'), 'subject-bbox')
            self.assertIsNotNone(crop.get('box'))
            self.assertLessEqual(crop['box']['y'], 8)

            doc = comparability_gate.gate(cfg)
            row = doc['rows'][0]
            self.assertEqual(row['verdict'], 'COMPARABLE')
            self.assertTrue(row['crop'].get('preCropped'))
            self.assertTrue((row['disclosures'].get('captureSpace') or {}).get('preCropped'))

    def test_find_bin_homebrew_and_usr_local_fallback(self):
        with mock.patch('shutil.which', return_value=None), \
             mock.patch('os.path.isfile', side_effect=lambda p: p == '/opt/homebrew/bin/ffmpeg'), \
             mock.patch('os.access', return_value=True):
            self.assertEqual(eval_lib.find_bin('ffmpeg'), '/opt/homebrew/bin/ffmpeg')
            self.assertEqual(preflight.check_binary('ffmpeg'), (True, ''))

        with mock.patch('shutil.which', return_value=None), \
             mock.patch('os.path.isfile', side_effect=lambda p: p == '/usr/local/bin/ffprobe'), \
             mock.patch('os.access', return_value=True):
            self.assertEqual(capture_hook._find_bin('ffprobe'), '/usr/local/bin/ffprobe')

    def test_build_report_ui_renders_vfr_low_fps_warning(self):
        html = build_report_ui.video_details([{
            'state': 'demo-state',
            'videoComposite': 0.912,
            'vfrLowFpsWarning': {
                'sourceFps': 1.2,
                'targetFps': 2.5,
                'thresholdFps': 4.0,
                'note': '源端等效帧率偏低，时序指标仅供参考',
            },
        }])
        self.assertIn('VFR 低等效帧率提示', html)
        self.assertIn('1.20 fps', html)
        self.assertIn('源端等效帧率偏低', html)

    def test_gesture_title_sequence_raises_runtime_error_on_vision_ocr_failure(self):
        import types
        stubbed = False
        if 'pixel_metrics' not in sys.modules:
            try:
                import pixel_metrics  # noqa: F401
            except ImportError:
                fake_pm = types.ModuleType('pixel_metrics')
                fake_pm.ssim = lambda a, b: 1.0
                sys.modules['pixel_metrics'] = fake_pm
                stubbed = True
        try:
            import gesture_metrics
            fake_proc = subprocess.CompletedProcess(
                args=['swift', 'page_ocr.swift'],
                returncode=2,
                stdout='',
                stderr='VISION_OCR_ERROR: frame.png: sandbox denied\n',
            )
            gesture = {
                'steps': [{
                    'source': {'startFrame': 0, 'lastFrame': 5},
                    'target': {'startFrame': 0, 'lastFrame': 5},
                }],
            }
            with tempfile.TemporaryDirectory(prefix='ocr-fail-') as tmp:
                with mock.patch(
                    'subprocess.run',
                    side_effect=[subprocess.CompletedProcess(['ffmpeg'], 0), fake_proc],
                ):
                    with self.assertRaises(RuntimeError) as ctx:
                        gesture_metrics.title_sequence(
                            gesture,
                            {'source': 'src.mp4', 'target': 'tgt.mp4'},
                            tmp,
                            [0.1, 0.0, 0.9, 0.2],
                        )
                    self.assertIn('page_ocr.swift failed (exit 2)', str(ctx.exception))
                    self.assertIn('VISION_OCR_ERROR', str(ctx.exception))
        finally:
            if stubbed:
                sys.modules.pop('pixel_metrics', None)
                sys.modules.pop('gesture_metrics', None)

    def test_sync_app_content_atomic_four_piece_and_verify(self):
        import sync_app_content
        with tempfile.TemporaryDirectory(prefix='sync-app-') as tmp:
            png_path = os.path.join(tmp, 'home.png')
            _save_rich_png(png_path, (100, 200))
            dom_path = os.path.join(tmp, 'home.dom.json')
            with open(dom_path, 'w', encoding='utf-8') as f:
                json.dump({
                    'stateId': 'home',
                    'viewport': [100, 200],
                    'nodes': [{'id': 'n1', 'bounds': [10, 40, 90, 120], 'rect': {'x': 10, 'y': 40, 'width': 80, 'height': 80}}],
                }, f)
            rec_path = os.path.join(tmp, 'home.capture.json')
            with open(rec_path, 'w', encoding='utf-8') as f:
                json.dump({
                    'status': 'OBSERVED',
                    'viewport': '100x200',
                    'screenshot': {'file': 'home.png', 'sha256': 'old'},
                    'dom': {'file': 'home.dom.json', 'sha256': 'old'},
                }, f)
            manifest_path = os.path.join(tmp, 'manifest.json')
            with open(manifest_path, 'w', encoding='utf-8') as f:
                json.dump({'states': [{'state': 'home', 'width': 100, 'height': 200}]}, f)

            res = sync_app_content.sync_state(tmp, 'home', status_bar_px=24, nav_bar_px=16, manifest_path=manifest_path)
            self.assertEqual(res['captureSpace']['mode'], 'app-content')
            self.assertTrue(res['captureSpace']['preCropped'])
            self.assertEqual(res['captureSpace']['contentBounds'], [0, 24, 100, 160])
            self.assertTrue(res['manifestUpdated'])

            ver = sync_app_content.verify_state(tmp, 'home', manifest_path=manifest_path)
            self.assertTrue(ver['ok'], ver)

            with open(dom_path, encoding='utf-8') as f:
                dom = json.load(f)
            self.assertEqual(dom['viewport'], [100, 160])
            self.assertEqual(dom['rectFormat'], 'xywh')
            x, y, w, h = dom['nodes'][0]['bounds']
            self.assertEqual([x, y, w, h], [10, 16, 80, 80])
            self.assertEqual([x, y, x + w, y + h], [10, 16, 90, 96])
            self.assertEqual(dom['nodes'][0]['rect'], {'x': 10, 'y': 16, 'width': 80, 'height': 80})

            with self.assertRaises(ValueError):
                sync_app_content.sync_state(tmp, 'home', status_bar_px=24)

    def test_capture_hook_timeline_advisories(self):
        no_at = capture_hook.timeline_advisories({
            'state': 'flow',
            'channels': ['screenshot', 'video'],
            'seconds': 5,
            'stateSpec': {'interactions': [{'action': 'tap', 'args': [10, 20]}]},
        })
        self.assertEqual([a['code'] for a in no_at], ['TIMELINE_NO_FIXED_OFFSET'])

        short_tail = capture_hook.timeline_advisories({
            'state': 'flow',
            'channels': ['screenshot', 'video'],
            'seconds': 4,
            'stateSpec': {'interactions': [{'action': 'swipe', 'args': [900, 500, 100, 500, 300], 'atMs': 3000}]},
        })
        self.assertEqual([a['code'] for a in short_tail], ['TIMELINE_SHORT_TAIL_WINDOW'])
        self.assertEqual(short_tail[0]['tailMs'], 700)

        healthy = capture_hook.timeline_advisories({
            'state': 'flow',
            'channels': ['screenshot', 'video'],
            'seconds': 6,
            'stateSpec': {'interactions': [{'action': 'swipe', 'args': [900, 500, 100, 500, 300], 'atMs': 3000}]},
        })
        self.assertEqual(healthy, [])


if __name__ == '__main__':
    unittest.main()
