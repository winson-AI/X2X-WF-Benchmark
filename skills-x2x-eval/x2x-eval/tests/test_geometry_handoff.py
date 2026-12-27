"""Replay the producer/consumer boundary in independent interpreters."""
import copy
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import unittest

from PIL import Image

SCRIPTS = Path(__file__).resolve().parents[1] / 'scripts'
MIGRATION = Path(os.environ.get('MIGRATION_SCRIPTS', SCRIPTS.parents[2] /
                 'skills-x2x-migration/x2x-migration/x2x-migration-orchestrator/scripts'))
sys.path.insert(0, str(SCRIPTS))
import action_geometry as actions
import capture_hook
import comparability_gate
import eval_lib
import geometry_contract as geometry
import handoff_contract as contract
import pixel_metrics
import ui_scores
import dom_metrics


class GeometryHandoff(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name).resolve()
        self.row = dict(state='panel', unit='page', captureSpace={}, artifacts={}, evidence={})
        self.doc = dict(runId='round', protocol=contract.PROTOCOL, states=[self.row])
        image = Image.frombytes('RGB', (96, 120), os.urandom(96 * 120 * 3))
        for side, x, y, color in [('source', 6, 24, 'red'), ('target', 8, 12, 'green')]:
            folder = self.root / 'ends' / side
            folder.mkdir(parents=True)
            raw = Image.new('RGB', (112, 160), color)
            raw.paste(image, (x, y))
            raw.save(folder / 'original.png')
            cs = geometry.capture_space([112, 160], [x, y, 96, 120],
                                        pre_cropped=False, status_bar_px=y)
            self.row['captureSpace'][side] = cs
            self.row['artifacts'][side] = dict(screenshot='original.png')
            self.row['evidence'][side] = dict(fixtureBound=True)

    def config(self, doc=None):
        return contract.to_eval_config(doc or self.doc, self.root / 'ends', self.root)

    def test_projection_and_half_open_boundaries(self):
        cs = self.row['captureSpace']['source']
        step = dict(action='swipe', args=[0, 0, .5, .5, 340], unit='ratio', coordinateSpace='normalized')
        self.assertEqual(actions.project(step, 'source', cs)['args'], [6, 24, 54, 84, 340])
        point = dict(action='tap', args=[12, 15], unit='dp', logicalViewport=[48, 60], coordinateSpace='logical')
        self.assertEqual(actions.project(point, 'source', cs)['args'], [30, 54])
        self.assertEqual(actions.project(dict(point, rotation=90), 'source', cs)['args'], [78, 54])
        for invalid in [dict(point, args=[-1, 0]), dict(point, args=[48, 5]), dict(point, args=[True, 2]),
                        dict(point, unit='px'), dict(step, args=[0, 0, 1, 1, 100])]:
            with self.assertRaises(ValueError):
                actions.project(invalid, 'source', cs)

    def test_rejects_bad_space_receipt_and_artifact_instead_of_scoring(self):
        src = self.row['captureSpace']['source']
        for patch in (dict(rawViewport=[True, 160]), dict(statusBarPx=25), dict(rectFormat='ltrb'),
                      dict(contentBounds=[6, 24, 96, 160]), dict(contentBounds=[6, 24, 0, 2]),
                      dict(unit='dp'), dict(coordinateSpace='app-content'),
                      dict(artifactViewport=[96, 120]), dict(preCropped=1),
                      dict(preCropped=True, coordinateSpace='app-content', artifactViewport=[96, 120])):
            doc = copy.deepcopy(self.doc)
            doc['states'][0]['captureSpace']['source'].update(patch)
            self.assertFalse(contract.validate_handoff(doc, self.root)['ok'], patch)
        self.row['evidence']['source']['captureSpace'] = dict(src, statusBarPx=0)
        self.assertFalse(contract.validate_handoff(self.doc, self.root)['ok'])
        del self.row['evidence']['source']['captureSpace']
        del self.row['captureSpace']['source']
        self.assertFalse(contract.validate_handoff(self.doc, self.root)['ok'])

    def test_timeline_identity_and_device_inputs_are_separate(self):
        timeline = dict(seconds=4, timeUnit='ms', clockOrigin='video-start',
                        steps=[dict(stepId='pick', action='click', target='country', atMs=450)])
        self.row['actionTimeline'] = timeline
        row = self.config()['stateMatrix'][0]
        self.assertNotIn('interactions', row)
        self.assertEqual(row['actionTimeline'], timeline)
        step = dict(action='tap', args=[10, 20], coordinateSpace='app-content', unit='px',
                    atMs=450, startMs=461, endMs=560, stepId='go', receiver='button')
        timeline.update(steps=[step], videoBackend='native', vfrObservedFps=12)
        row = self.config()['stateMatrix'][0]
        self.assertEqual(row['interactions'][0]['stepId'], 'go')
        self.assertEqual(row['interactions'][0]['argsByEnd'], dict(source=[16, 44], target=[18, 32]))
        self.assertEqual(row['actionTimeline']['steps'][0]['endMs'], 560)
        for patch in (dict(timeUnit='s'), dict(vfrObservedFps=False), dict(steps=[step, step]),
                      dict(steps=[dict(step, atMs=100)]), dict(steps=[dict(step, atMs=4100)]),
                      dict(steps=[dict(step, index=False)]), dict(steps=[dict(step, atMs=570)])):
            doc = copy.deepcopy(self.doc)
            doc['states'][0]['actionTimeline'].update(patch)
            self.assertFalse(contract.validate_handoff(doc, self.root)['ok'], patch)
        timeline.update(clockOrigin='execution-start')
        self.assertNotIn('interactions', self.config()['stateMatrix'][0])

    def test_same_evidence_at_gate_and_score_including_after_and_content_dom(self):
        for end in ('source', 'target'):
            folder = self.root / 'ends' / end
            cs = self.row['captureSpace'][end]
            dom = dict(version=1, stateId='panel', viewport=[96,120], unit='ratio', rectFormat='xywh',
                       coordinateSpace='app-content', capabilities={'text': False},
                       nodes=[dict(depth=1, role='image', bounds=[.2, .2, .3, .3])])
            legacy = dict(rawViewport=dict(width=112, height=160), statusBarPx=cs['statusBarPx'],
                          contentBounds=geometry.ltrb(cs['contentBounds']))
            receipt = dict(state='panel', end=end, captureSpace=legacy, screenshot=dict(file='original.png'))
            (folder / 'receipt.json').write_text(json.dumps(receipt))
            (folder / 'dom.json').write_text(json.dumps(dom))
            shutil.copyfile(folder / 'original.png', folder / 'next.png')
            self.row['artifacts'][end].update(after='next.png', dom='dom.json', captureReceipt='receipt.json')
        cfg = self.config()
        output = Path(cfg['run']['outputRoot'])
        self.assertNotEqual(output, self.root / 'ends')
        cfg_path = output.parent / 'eval-config.json'
        cfg_path.write_text(json.dumps(cfg))
        self.assertEqual(comparability_gate.gate(cfg['comparabilityGate'])['rows'][0]['verdict'], 'COMPARABLE')
        scores = pixel_metrics.compute(cfg_path, no_lpips=True)['perState'][0]
        self.assertEqual(scores['ssim'], 1.0)
        result = ui_scores.run(str(cfg_path), no_lpips=True, write=False)
        self.assertEqual(result['summary']['pageStatesScored'], 1)
        self.assertEqual(dom_metrics.run(str(cfg_path)), 0)
        results = json.loads((output / 'metrics/dom-metrics.json').read_text())
        self.assertEqual(results['perState'][0]['domComposite'], 1.0)
        for end in ('source', 'target'):
            self.assertEqual(geometry.verify_png(output / end / 'panel#after.png'), [96,120])
            self.assertEqual(geometry.verify_png(self.root / 'ends' / end / 'original.png'), [112,160])
            self.assertEqual(json.loads((output / end / 'panel.dom.json').read_text()), dom)
        (output / 'source' / 'panel.png').write_bytes(b'stale')
        for op in (lambda: comparability_gate.gate(cfg['comparabilityGate']), lambda: eval_lib.load_config(cfg_path)):
            with self.assertRaisesRegex(ValueError, 'evidence changed'):
                op()

    @unittest.skipUnless((MIGRATION / 'eval_handoff.py').exists(), 'needs both independent packages')
    def test_independent_producer_with_real_files_and_stale_digest(self):
        for module in ('geometry_contract.py', 'handoff_rules.py'):
            self.assertEqual((SCRIPTS/module).read_bytes(), (MIGRATION/module).read_bytes())
        path = self.root/'inputs.json'
        path.write_text(json.dumps(self.doc))
        out = self.root/'handoff.json'
        subprocess.run([sys.executable, '-B', MIGRATION / 'eval_handoff.py', '--input', path, '--out', out,
                        '--base-dir', self.root], capture_output=True, check=True, cwd=self.root)
        data = json.loads(out.read_text())
        self.assertTrue(contract.validate_handoff(data, self.root)['ok'])
        cfg = self.config(data)
        self.assertTrue(cfg['stateMatrix'][0]['captureSpace']['source']['preCropped'])
        shutil.copyfile(self.root/'ends/target/original.png', self.root/'ends/source/original.png')
        with self.assertRaisesRegex(ValueError, 'sha256 mismatch'):
            self.config(data)

    def test_hook_projects_both_sides_and_validates_raw_archive(self):
        app = dict(package='demo.app', activity='.Main')
        item = dict(state='panel', captureSpace=self.row['captureSpace'],
                    interactions=[dict(action='tap', coordinateSpace='app-content', args=[20, 25])])
        cfg = dict(run=dict(id='sample', outputRoot=str(self.root/'result'), evaluationScope='ui'),
                   dataContract={'failClosed':True}, capture=dict(enabled=True, hook='x2x-capture', viewport='112x160'),
                   stateMatrix=[item], ends={e: dict(device=e, environment=dict(app=app)) for e in ['source','target']})
        jobs = capture_hook.plan(cfg, self.root/'config.json', resolve_tools=False)
        self.assertEqual([j['requests'][0]['stateSpec']['interactions'][0]['args'] for j in jobs], [[26,49],[28,37]])
        from unittest.mock import patch
        def fake(hook, req, out):
            if req['operation']=='capture':
                for name in ('panel.png', 'panel#after.png'):
                    shutil.copy(self.root/'ends'/req['end']/'original.png', out/name)
            return dict(requestId='capture')
        with patch.object(capture_hook, 'invoke', fake):
            self.assertEqual(capture_hook.execute(jobs, self.root/'result'), 0)
        capture_hook.verify(jobs, self.root/'result')
        dirs = {end: self.root / 'result' / end for end in cfg['ends']}
        measured = eval_lib.screenshot_spaces(cfg, 'panel', dirs)
        self.assertTrue(measured['source']['preCropped'])
        self.assertEqual(measured['target']['artifactViewport'], [96,120])
        archive = self.root/'result/source/.raw/panel'
        next(archive.iterdir()).write_bytes(b'tamper')
        with self.assertRaises(ValueError):
            capture_hook.verify(jobs, self.root/'result')


    def test_runtime_content_viewport_is_distinct_from_the_raw_artifact(self):
        path = self.root/'ends/source/capture.json'
        cs = self.row['captureSpace']['source']
        receipt = dict(viewport=dict(width=96, height=120), captureSpace=cs,
                       evidence=dict(captureSpace=cs))
        path.write_text(json.dumps(receipt))
        self.row['artifacts']['source']['captureReceipt'] = path.name
        result = Path(self.config()['run']['outputRoot']) / 'source'
        derived = json.loads((result/'panel.capture.json').read_text())
        self.assertEqual(derived['viewport'], '96x120')
        self.assertEqual(derived['evidence']['captureSpace'], derived['captureSpace'])
        self.assertEqual(derived['evidence']['rawCaptureSpace'], cs)
        self.assertEqual(json.loads(path.read_text()), receipt)
        for viewport in (dict(width=112, height=160), [96,120], '96x120'):
            path.write_text(json.dumps(dict(receipt, viewport=viewport)))
            self.assertFalse(contract.validate_handoff(self.doc, self.root)['ok'])

    def test_reimport_binds_raw_archive_and_interaction_frames(self):
        import sync_app_content as sync
        for end in ('source', 'target'):
            folder = self.root/'ends'/end
            raw = folder/'original.png'
            raw.rename(folder/'panel.png')
            frames = folder.parent/'interaction/panel'
            frames.mkdir(parents=True, exist_ok=True)
            shutil.copyfile(folder/'panel.png', frames/(end+'-before_a.png'))
            cs = self.row['captureSpace'][end]
            (folder/'panel.capture.json').write_text(json.dumps(dict(captureSpace=cs)))
            self.row['captureSpace'][end] = sync.sync_state(folder, 'panel')['captureSpace']
            self.row['artifacts'][end] = dict(screenshot='panel.png', captureReceipt='panel.capture.json')
        cfg = self.config()
        dest = Path(cfg['run']['outputRoot'])
        self.assertTrue(sync.verify_state(dest/'source', 'panel')['ok'])
        comparability_gate.gate(cfg['comparabilityGate'])
        (dest/'interaction/panel/source-before_a.png').write_bytes(b'changed')
        with self.assertRaisesRegex(ValueError, 'interaction evidence changed'):
            comparability_gate.gate(cfg['comparabilityGate'])
        archive = self.root/'ends/source/.raw/panel'
        next(archive.iterdir()).write_bytes(b'changed')
        self.assertFalse(contract.validate_handoff(self.doc, self.root)['ok'])

    @unittest.skipUnless((MIGRATION / 'eval_handoff.py').exists(), 'needs both independent packages')
    def test_native_window_array_viewport_and_after_identity_survive_full_roundtrip(self):
        import hashlib
        expected = '1' * 64
        self.row['expectedAfterSha256'] = expected
        for side in ('source', 'target'):
            folder = self.root/'ends'/side
            cs = self.row['captureSpace'][side]
            shutil.copyfile(folder/'original.png', folder/'next.png')
            sha = hashlib.sha256((folder/'original.png').read_bytes()).hexdigest()
            captures = dict(screenshot=sha, after=sha)
            window = dict(cs, source='runtime-window', stable=True, captures=captures)
            receipt = dict(side=side, viewport=[96,120], captureSpace=window, captures=captures)
            (folder/'receipt.json').write_text(json.dumps(receipt))
            dom = dict(version=1, stateId='panel', viewport=[112,160], unit='ratio', rectFormat='xywh',
                       coordinateSpace='raw-screen', capabilities={'text':False},
                       nodes=[dict(depth=1, role='image', bounds=[0,0,1,1])])
            (folder/'first.json').write_text(json.dumps(dom))
            (folder/'last.json').write_text(json.dumps(dict(dom, stateId='panel#after')))
            self.row['artifacts'][side].update(after='next.png', dom='first.json', afterDom='last.json',
                                               captureReceipt='receipt.json')
            self.row['evidence'][side].update(afterInputSha256=expected)
        for match in (True, False):
            self.row['evidence']['target']['afterInputSha256'] = expected if match else '2' * 64
            path, out = self.root/'states.json', self.root/'handoff.json'
            path.write_text(json.dumps(self.doc))
            subprocess.run([sys.executable, '-B', MIGRATION/'eval_handoff.py', '--input', path, '--out', out,
                            '--base-dir', self.root], check=True, capture_output=True)
            cfg = self.config(json.loads(out.read_text()))
            cfg_path = self.root/'config.json'
            cfg_path.write_text(json.dumps(cfg))
            self.assertEqual(dom_metrics.run(cfg_path), 0)
            dest = Path(cfg['run']['outputRoot'])
            report = json.loads((dest/'metrics/dom-metrics.json').read_text())
            self.assertEqual(report['summary']['domComposite']['n'], 1)
            after = report['afterStates'][0]
            self.assertEqual(after['state'], 'panel#after')
            if match:
                self.assertEqual(after['domComposite'], 1.0)
            else:
                self.assertIn('AFTER_IDENTITY_MISMATCH', after['na'])
                self.assertNotIn('domComposite', after)

    def test_dom_cli_does_not_report_success_when_no_tree_was_measured(self):
        p = self.root/'config.json'
        p.write_text(json.dumps(self.config()))
        result = subprocess.run([sys.executable, '-B', SCRIPTS/'dom_metrics.py', '--config', p],
                                capture_output=True, text=True)
        self.assertEqual(result.returncode, 2, result.stderr)
        self.assertIn('n=0', result.stderr)

    def test_duplicate_physical_evidence_is_not_an_independent_target(self):
        shared = dict(self.doc, ends=dict(target=dict(root='ends/source')))
        self.assertFalse(contract.validate_handoff(shared, self.root)['ok'])
        source = self.root/'ends/source/original.png'
        target = self.root/'ends/target/original.png'
        target.unlink()
        os.link(source, target)
        self.assertFalse(contract.validate_handoff(self.doc, self.root)['ok'])
        target.unlink()
        target.symlink_to(source.name.replace('original', 'copy'))
        shutil.copyfile(source, target.parent/'copy.png')
        self.assertFalse(contract.validate_handoff(self.doc, self.root)['ok'])
        target.unlink()
        shutil.copyfile(source, target)
        self.assertTrue(contract.validate_handoff(self.doc, self.root)['ok'])

    def test_snapshot_checks_same_run_state_bucket_action_and_gate(self):
        self.row['actionTimeline'] = dict(seconds=3, steps=[dict(action='tap', stepId='a', atMs=500,
                                                                  args=[25, 40])])
        cfg = self.config()
        path = self.root/'cfg.json'
        for change in (lambda c: c['run'].update(id='other'),
                       lambda c: c['stateMatrix'][0]['interactions'][0].update(atMs=700),
                       lambda c: c['stateMatrix'].clear(),
                       lambda c: c.pop('handoffProtocol'),
                       lambda c: c['comparabilityGate'].update(enabled=False),
                       lambda c: c['comparabilityGate']['states'][0].update(stateBucket='dynamic-external'),
                       lambda c: c.update(liveCapture=dict(endsDir='unrelated'))):
            value = copy.deepcopy(cfg)
            change(value)
            path.write_text(json.dumps(value))
            with self.assertRaisesRegex(ValueError, 'handoff'):
                eval_lib.load_config(path)
        gate = cfg['comparabilityGate']
        gate['minColors'] = 10  # Ordinary evaluation policy is configurable.
        comparability_gate.gate(gate)
        (Path(cfg['run']['outputRoot'])/'target/capture-manifest.json').write_text('{}')
        with self.assertRaisesRegex(ValueError, 'unbound'):
            comparability_gate.gate(gate)

    def test_timeline_uses_one_clock_and_consistent_step_identity(self):
        first = dict(action='tap', stepId='pick', atMs=500, startMs=510, endMs=710)
        for patch in (dict(startMs=480), dict(clockOrigin='execution-start'), dict(timeUnit='s'),
                      dict(treeSha256='a'), dict(index=True), dict(startMs=None,endMs=None),
                      dict(receiver='other', receiverByEnd=dict(source=dict(id='search')))):
            self.row['actionTimeline'] = dict(seconds=3, steps=[dict(first, **patch)])
            self.assertFalse(contract.validate_handoff(self.doc, self.root)['ok'], patch)

    def test_reject_bad_capture_metadata_without_creating_snapshot(self):
        folder = self.root/'ends/source'
        self.row['artifacts']['source']['captureReceipt'] = 'receipt.json'
        for patch in (dict(side='target'), dict(captures=dict(screenshot='a'*64)), dict(stateId='stale'),
                      dict(channels=dict(screenshot=dict(sha256='a'*64))), dict(channels=['after']),
                      dict(screenshot=dict(status='FAILED')), dict(fixtureId='another')):
            (folder/'receipt.json').write_text(json.dumps(patch))
            self.assertFalse(contract.validate_handoff(self.doc, self.root)['ok'], patch)
        for ambiguous in ('{"end":"target","end":"source"}', '{"measurement":NaN}', '{"value":1e999}'):
            (folder/'receipt.json').write_text(ambiguous)
            self.assertFalse(contract.validate_handoff(self.doc, self.root)['ok'])
        self.assertFalse(list((self.root/'ends').glob('.assessment-*')))

    def test_structural_errors_are_rejected_without_publishing(self):
        for patch in (dict(artifacts=None), dict(artifacts=[]), dict(digests={}), dict(digests={'target': {}}), dict(evidence=[]),
                      dict(artifacts=dict(source={'screenshot':'../target/original.png'},
                                          target={'screenshot':'original.png'}))):
            doc = dict(self.doc, states=[dict(self.row, **patch), dict(state='panel#after')])
            with self.assertRaises(ValueError):
                self.config(doc)
        self.assertEqual(sorted(p.name for p in (self.root/'ends').iterdir()), ['source', 'target'])

    @unittest.skipUnless(shutil.which('ffmpeg') and shutil.which('ffprobe'), 'requires ffmpeg/ffprobe')
    def test_video_projection_preserves_raw_bytes_and_validates_clock(self):
        import video_metrics
        self.row['actionTimeline'] = dict(seconds=4, durationBasis='estimated', clockOrigin='video-start',
                                           steps=[dict(stepId='view', action='click', atMs=650)])
        for end in ('source','target'):
            folder = self.root/'ends'/end
            subprocess.run(['ffmpeg', '-v', 'error', '-loop', '1', '-i', str(folder/'original.png'),
                            '-t', '2', '-r', '8', '-c:v', 'libx264rgb', '-crf', '0', str(folder/'clip.mp4')],
                           check=True, timeout=30)
            self.row['artifacts'][end]['video'] = 'clip.mp4'
        cfg = self.config()
        root = Path(cfg['run']['outputRoot'])
        cfg_path = root.parent/'config.json'
        cfg_path.write_text(json.dumps(cfg))
        for end in ('source','target'):
            self.assertEqual((root/end/'panel.mp4').read_bytes(), (self.root/'ends'/end/'clip.mp4').read_bytes())
        row = video_metrics.run(str(cfg_path), write=False)['perState'][0]
        self.assertEqual(row['keyframeSsimMean'], 1.0)
        for tl in [dict(seconds=4, mode='relative', durationBasis='estimated', clockOrigin='video-start',
                        steps=[dict(action='click', startMs=1900, endMs=2500)]),
                   dict(seconds=4, durationBasis='estimated', steps=[dict(action='click', atMs=2000)])]:
            broken = dict(self.doc, states=[dict(self.row, actionTimeline=tl)])
            self.assertFalse(contract.validate_handoff(broken, self.root)['ok'])
        self.row['actionTimeline']['durationBasis'] = 'declared'
        self.assertFalse(contract.validate_handoff(self.doc, self.root)['ok'])
        self.row['actionTimeline'].update(durationBasis='estimated', steps=[dict(action='click', atMs=2800)])
        self.assertFalse(contract.validate_handoff(self.doc, self.root)['ok'])
