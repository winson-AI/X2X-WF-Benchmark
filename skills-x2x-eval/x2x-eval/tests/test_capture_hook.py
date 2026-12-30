"""Hook contract regression tests. No devices, SDK, network, or app installation."""
import json
from pathlib import Path
import shutil
import subprocess
import runpy
import sys
import tempfile
import unittest
from unittest.mock import patch

from PIL import Image

SCRIPTS = Path(__file__).resolve().parents[1] / 'scripts'
sys.path.insert(0, str(SCRIPTS))
import capture_hook
import eval_intent_router


class HookTest(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory(prefix='x2x capture ')
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.out = self.root / 'ends'
        self.path = self.root / 'config.json'
        self.cfg = {'run': {'id': 'test', 'evaluationScope': 'ui', 'outputRoot': str(self.out),
                            'denominatorLabel': '页面状态清单'},
                    'dataContract': {'failClosed': True}, 'ends': {'source': {}, 'target': {}},
                    'capture': {'enabled': True, 'hook': 'hook.py', 'viewport': '128x240'},
                    'normalization': {'thr_lpips': 0.1, 'psnrRef': 40, 'mseRef': 6500},
                    'stateMatrix': [{'state': 'initial', 'unit': 'page', 'observeMs': 0}]}
        Image.merge('RGB', [Image.effect_noise((128, 240), 60) for _ in range(3)]).save(self.root / 'image.png')
        self.hook = self.root / 'hook.py'
        self.hook.write_text("""import json, sys, shutil
from pathlib import Path
req = json.load(sys.stdin)
base = Path(req['configDir'])
with (base / 'calls').open('a') as log:
    print(req['operation'], req['end'], req.get('state'), file=log)
if req['operation'] == 'capture':
    out = Path(req['out'])
    shutil.copy(base/'image.png', out/(req['state']+'.png'))
    if req['environment'].get('wrong'):
        req['state'] = 'other'
req['status'] = 'OBSERVED'
print(json.dumps(req))
""")

    def cli(self, script='eval_driver', *args, rc=0):
        self.path.write_text(json.dumps(self.cfg))
        p = subprocess.run([sys.executable, '-B', SCRIPTS / (script + '.py'), '--config',
                            self.path, *args], text=True, cwd=self.root, capture_output=True, timeout=35)
        self.assertEqual(p.returncode, rc, p.stderr + p.stdout)
        self.assertNotIn('Traceback', p.stderr)
        return p.stdout

    def test_parallel_ends_have_independent_writers_and_order(self):
        import threading
        from unittest.mock import patch

        self.cfg['capture']['parallelEnds'] = True
        self.cfg['ends'] = {'source': {'device': 'left'}, 'target': {'device': 'right'}}
        self.cfg['stateMatrix'].append({'state': 'detail', 'unit': 'page'})
        jobs = capture_hook.plan(self.cfg, self.path)
        barrier = threading.Barrier(2, timeout=10)
        original = capture_hook.invoke

        def rendezvous(hook, request, out):
            if request['operation'] == 'prepare':
                barrier.wait()
            return original(hook, request, out)

        with patch.object(capture_hook, 'invoke', rendezvous):
            self.assertEqual(capture_hook.execute(jobs, self.out), 0)
        capture_hook.verify(jobs, self.out)
        calls = (self.root / 'calls').read_text().splitlines()
        for end in self.cfg['ends']:
            self.assertEqual([v for v in calls if end in v], [
                f'prepare {end} None', f'capture {end} initial', f'capture {end} detail'])
        with self.assertRaises(ValueError):
            capture_hook.execute(jobs, self.out)
        self.assertEqual(json.loads(self.cli('eval_driver', '--recovery-plan'))['verifiedPairs'],
                         ['initial', 'detail'])
        self.assertEqual(calls, (self.root / 'calls').read_text().splitlines())

    def test_parallel_config_conflicts_before_dispatch(self):
        self.cfg['capture']['parallelEnds'] = True
        for a, b in [({}, {}), ({'device': 'one'}, {'device': 'one'}),
                     ({'device': 'a'}, {'device': 'b', 'environment': {'avd': 'bad'}}),
                     ({'device': 'a', 'environment': {'avd': {'name': 'demo'}}},
                      {'device': 'b', 'environment': {'avd': {'name': 'demo'}}})]:
            self.cfg['ends'] = dict(source=a, target=b)
            with self.assertRaises(ValueError):
                capture_hook.plan(self.cfg, self.path)
        self.cfg['capture']['parallelEnds'] = 'true'
        self.cli(rc=2)
        self.assertFalse(self.out.exists())

    def test_recovery_plan_preserves_failed_and_changed_pairs(self):
        self.cfg['capture']['parallelEnds'] = True
        self.cfg['ends'] = {'source': {'device': 'left'},
                            'target': {'device': 'right', 'environment': {'wrong': True}}}
        self.cfg['stateMatrix'].append({'state': 'pending', 'unit': 'page'})
        self.cli('eval_driver', '--states', 'initial', rc=2)
        calls = (self.root / 'calls').read_bytes()
        self.hook.unlink()  # Inspection cannot require an executable hook.
        def inspect():
            return json.loads(self.cli('eval_driver', '--recovery-plan', rc=2))
        self.assertEqual(inspect()['incompletePairs'], [
            dict(state='initial', incomplete=['target']),
            dict(state='pending', incomplete=['source', 'target'])])
        (self.out / 'source/initial.png').write_bytes(b'corrupt')
        self.assertEqual(inspect()['review'][0]['state'], 'initial')
        self.cfg['ends']['target']['device'] = 'changed'
        self.assertIn('target', inspect()['review'][0]['issues'])
        (self.out / 'target/pending.png').touch()
        self.assertEqual(len(inspect()['review']), 2)
        self.cli('eval_driver', '--recovery-plan', '--ends', 'source', rc=2)
        self.assertEqual(calls, (self.root / 'calls').read_bytes())

    def test_plan_preflight_and_scope(self):
        self.cli('eval_driver', '--plan')
        result = json.loads(self.cli('preflight', '--inputs-only', '--json'))
        self.assertEqual(result['results'][0]['id'], 'capture.hook')
        verdict, _, plan = eval_intent_router.check(self.cfg, self.path, 'plan')
        self.assertEqual(verdict, 'PASS')
        names = [s['name'] for s in plan['stages']]
        self.assertLess(names.index('capture-hook'), names.index('comparability'))
        self.assertNotIn('live-capture-batch', names)
        self.assertIn('source/initial.png', plan['requiredArtifacts'])
        self.cfg['run']['evaluationScope'] = 'code-quality'
        self.cli(rc=2)
        self.assertFalse((self.root / 'calls').exists())
        self.assertFalse(self.out.exists())

    def test_capture_once_per_side_and_state_and_verify(self):
        self.cfg['stateMatrix'].append({'state': 'detail', 'unit': 'page'})
        self.cli()
        self.assertEqual((self.root / 'calls').read_text().splitlines(),
                         [f'{op} {side} {state}' for side in ('source', 'target')
                          for op, state in [('prepare', 'None'), ('capture', 'initial'), ('capture', 'detail')]])
        jobs = capture_hook.plan(self.cfg, self.path)
        capture_hook.verify(jobs, self.out)
        self.cli('comparability_gate', '--out', 'receipts/comparability-gate.json')
        gate = json.loads((self.root / 'receipts/comparability-gate.json').read_text())
        self.assertEqual({r['state'] for r in gate['rows']}, {'initial', 'detail'})
        self.cli('ui_scores', '--no-lpips')
        scores = json.loads((self.out / 'metrics/ui-scores.json').read_text())
        self.assertEqual(scores['summary']['pageStatesScored'], 2)
        self.assertEqual(scores['summary']['denominator']['componentScenarios'], 0)
        page = scores['page']
        self.assertEqual(page['status'], 'SCORED', page)
        self.cli(rc=2)  # refuse stale evidence
        (self.out / 'target/initial.png').write_bytes(b'changed')
        with self.assertRaisesRegex(ValueError, '摘要'):
            capture_hook.verify(jobs, self.out)
        self.cli('ui_scores', '--no-lpips', rc=1)

    def test_wrong_receipt_and_missing_channel_are_rejected(self):
        self.cfg['ends']['source']['environment'] = {'wrong': True}
        self.cfg['capture']['dom'] = {'enabled': True}
        self.cli(rc=2)
        for side, message in [('source', '身份'), ('target', '.dom.json')]:
            folder = self.out / side
            self.assertFalse((folder / 'initial.png').exists())
            receipt = json.loads((folder / 'initial.capture.json').read_text())
            self.assertIn(message, receipt['reason'])
            self.assertEqual(receipt['status'], 'FAILED')

    def test_invalid_request_does_not_run_hook(self):
        for name in ('../escape', '', 'a/b'):
            self.cfg['stateMatrix'][0]['state'] = name
            self.cli(rc=2)
        self.assertFalse((self.root / 'calls').exists())

    def test_per_state_channels_and_selection(self):
        self.cfg['stateMatrix'].append({'state': 'motion', 'capture': {'video': True, 'seconds': 3},
                                         'interactions': [{'action': 'tap', 'args': [30, 30]}]})
        jobs = json.loads(self.cli('eval_driver', '--plan'))
        for job in jobs:
            still, motion = job['requests']
            self.assertEqual(still['channels'], ['screenshot'])
            self.assertEqual(motion['channels'], ['screenshot', 'after', 'video'])
            self.assertEqual(motion['seconds'], 3)
        self.cli('eval_driver', '--states', 'initial')
        self.assertFalse((self.out / 'source/motion.capture.json').exists())

    def test_prepare_failure_skips_states_and_does_not_run_legacy_driver(self):
        self.hook.write_text("import sys\nsys.exit('environment unavailable')")
        self.cli(rc=2)
        for end in self.cfg['ends']:
            evidence = json.loads((self.out / end / 'initial.capture.json').read_text())
            self.assertEqual(evidence['status'], 'FAILED')
            self.assertIn('prepare:', evidence['reason'])
            self.assertFalse((self.out / end / 'initial.png').exists())

    def test_disabled_or_missing_hook_never_touches_device(self):
        self.cfg['capture']['enabled'] = False
        self.cli(rc=2)
        self.cfg['capture']['enabled'] = True
        self.cfg['capture']['hook'] = 'unknown.py'
        result = json.loads(self.cli('preflight', '--inputs-only', '--json', rc=1))
        self.assertEqual(result['missingRequired'], ['capture.hook'])
        self.cli(rc=2)
        self.assertFalse(self.out.exists())

    def test_builtin_avd_and_apk(self):
        # An explicit fake device and executable paths keep this test fully offline.
        for name, code in [('avd', """
if '-list-avds' in args: print('demo')
else: (base/'boot').touch()
"""), ('adb', """
assert args[:2] == ['-s','emulator-5554']
args = args[2:]
with (base/'commands').open('a') as log: print(*args,file=log)
if args == ['get-state']: sys.exit(1)
elif 'getprop' in args:
    # The fake launcher exits once it has written the boot marker.
    import time
    for _ in range(200):
        if (base/'boot').exists(): break
        time.sleep(.01)
    print('1' if (base/'boot').exists() else '0')
elif 'emu' in args: print('demo')
elif 'install' in args: (base/'installed').touch(); print('Success')
elif 'pm' in args and (base/'installed').exists(): print('package:app.apk')
elif 'am' in args: print('Status: ok')
elif 'dumpsys' in args: print('mResumedActivity: demo.app/.Main')
elif 'screencap' in args: sys.stdout.buffer.write((base/'image.png').read_bytes())
elif 'pull' in args and args[1].endswith('.xml'):
    Path(args[-1]).write_text('<hierarchy><node text="ok" bounds="[0,0][100,100]"/></hierarchy>')
""")]:
            exe = self.root / name
            exe.write_text('#!/usr/bin/env python3\nimport sys\nfrom pathlib import Path\n'
                           'base=Path(__file__).parent\nargs=sys.argv[1:]\n' + code)
            exe.chmod(0o755)
        (self.root / 'app.apk').touch()
        self.cfg['adbPath'] = str(self.root / 'adb')
        self.cfg['ends']['source'] = {'captureHook': 'x2x-capture', 'device': 'emulator-5554',
            'environment': {'app': {'package': 'demo.app', 'activity': '.Main', 'install': True,
                                     'apk': 'app.apk'},
                            'avd': {'name': 'demo', 'autoProvision': True, 'emulator': str(self.root/'avd')}}}
        self.cfg['capture']['dom'] = {'enabled': True}
        self.cfg['stateMatrix'][0]['interactions'] = [{'action': 'tap', 'args': [20, 20]}]
        self.cli('eval_driver', '--ends', 'source')
        folder = self.out / 'source'
        self.assertTrue((folder / 'initial#after.png').exists())
        self.assertTrue((folder / 'initial.dom.json').exists())
        after = json.loads((folder / 'initial#after.dom.json').read_text())
        self.assertEqual(after['stateId'], 'initial#after')
        jobs = capture_hook.plan(self.cfg, self.path, ends=['source'])
        capture_hook.verify(jobs, self.out)
        (folder / 'initial#after.dom.json').write_text('{}')
        with self.assertRaisesRegex(ValueError, '摘要'):
            capture_hook.verify(jobs, self.out)
        self.assertEqual((self.root / 'commands').read_text().count('install '), 1)
        self.assertIn('shell input tap 20 20', (self.root / 'commands').read_text())
        self.assertTrue(json.loads((folder / 'initial.capture.json').read_text())['preparation']['installed'])

    @unittest.skipUnless(shutil.which('ffmpeg') and shutil.which('ffprobe'), 'requires ffmpeg/ffprobe')
    def test_video_validation(self):
        self.cfg['capture']['video'] = {'enabled': True, 'seconds': 2}
        subprocess.run(['ffmpeg', '-v', 'error', '-f', 'lavfi', '-i', 'testsrc2=size=128x240:rate=10',
                        '-t', '2', '-c:v', 'mpeg4', str(self.root/'clip.mp4')], check=True, timeout=15)
        self.hook.write_text(self.hook.read_text().replace("    if req['environment']",
            "    shutil.copy(base/'clip.mp4', out/(req['state']+'.mp4'))\n    if req['environment']"))
        self.cli('eval_driver', '--ends', 'source')
        self.assertTrue((self.out / 'source/initial.mp4').exists())
        self.cfg['capture']['video']['seconds'] = 4
        self.cli('eval_driver', '--ends', 'target', rc=2)
        self.assertFalse((self.out / 'target/initial.mp4').exists())

    def test_carousel_requires_timed_video(self):
        state = self.cfg['stateMatrix'][0]
        step = dict(action='swipe', args=[100, 80, 20, 80, 250], atMs=500)
        state['interactions'] = [step]
        jobs = capture_hook.plan(self.cfg, self.path)
        req = jobs[0]['requests'][0]
        self.assertIn('video', req['channels'])
        verdict, _, plan = eval_intent_router.check(self.cfg, self.path, 'plan')
        self.assertEqual(verdict, 'PASS')
        names = [s['name'] for s in plan['stages']]
        self.assertLess(names.index('video-metrics'), names.index('ui-scores'))
        self.assertIn('metrics/video-metrics.json', plan['requiredArtifacts'])
        event = dict(index=0, action='swipe', startMs=501, endMs=793)
        capture_hook.validate_timeline(req, dict(videoTimeline=[event]))
        for items in ([], [dict(event, endMs=5001)], [dict(event, startMs=100)],
                      [dict(event, action='tap')], [dict(event, index=1)]):
            with self.assertRaises(ValueError):
                capture_hook.validate_timeline(req, dict(videoTimeline=items))
        self.cfg['capture']['video'] = dict(enabled=False)
        with self.assertRaises(ValueError):
            capture_hook.plan(self.cfg, self.path)
        state['capture'] = dict(video=True, seconds=2)
        capture_hook.plan(self.cfg, self.path)
        step['atMs'] = 1700
        with self.assertRaises(ValueError):
            capture_hook.plan(self.cfg, self.path)

    @unittest.skipUnless(shutil.which('ffmpeg') and shutil.which('ffprobe'), 'requires ffmpeg/ffprobe')
    def test_recorded_page_roundtrip_and_stale_metrics(self):
        self.cfg['stateMatrix'][0].update(behaviorClass='carousel', capture=dict(seconds=2),
            interactions=[dict(action='swipe', args=[100, 90, 20, 90, 250], atMs=500)])
        subprocess.run(['ffmpeg', '-v', 'error', '-f', 'lavfi', '-i', 'testsrc2=size=128x240:rate=12',
                        '-t', '2', '-c:v', 'mpeg4', str(self.root/'clip.mp4')], check=True, timeout=15)
        self.hook.write_text(self.hook.read_text().replace("    if req['environment']", """
    shutil.copy(base/'clip.mp4', out/(req['state']+'.mp4'))
    shutil.copy(base/'image.png', out/(req['state']+'#after.png'))
    req['evidence'] = dict(videoTimeline=[dict(index=0,action='swipe',startMs=500,endMs=800)])
    if req['environment']"""))
        self.cli()
        self.cli('comparability_gate', '--out', 'receipts/comparability-gate.json')
        self.cli('video_metrics')
        self.cli('ui_scores', '--no-lpips')
        scores = json.loads((self.out/'metrics/ui-scores.json').read_text())
        rows = json.loads((self.out/'metrics/video-metrics.json').read_text())['perState']
        self.assertEqual(scores['summary']['videoScored'], 1)
        self.assertEqual(scores['videoStates'], rows)
        self.assertEqual(scores['page']['video'], rows[0])
        self.assertEqual(rows[0]['gestures']['bothChanged'], 1)
        self.assertAlmostEqual(rows[0]['videoComposite'], 1)
        receipt = self.out/'target/initial.capture.json'
        doc = json.loads(receipt.read_text())
        doc['evidence']['videoTimeline'][0]['endMs'] += 1
        receipt.write_text(json.dumps(doc))
        self.cli('ui_scores', '--no-lpips', rc=1)

    def test_avd_transcode_error_reports_codec_reason_not_command(self):
        device = runpy.run_path(str(capture_hook.BUNDLED))['Device'](dict(
            device='emulator-5554', state='video', out=str(self.root), viewport='128x240',
            stateSpec=dict(observeMs=0), channels=['screenshot', 'video'], seconds=2,
            environment=dict(videoBackend='avd', app=dict(package='demo.app',
                                                           activity='.Main', reuseForeground=True))))

        def adb(*args, **kw):
            if args[:2] == ('exec-out', 'screencap'):
                return (self.root / 'image.png').read_bytes()
            if args[:3] == ('emu', 'screenrecord', 'start'):
                Path(args[-1]).write_bytes(b'raw')
                return 'OK'
            raise AssertionError(args)

        failed = subprocess.CompletedProcess(['ffmpeg'], 17, stderr=b'invalid first frame')
        with patch.object(device, 'command', side_effect=adb), patch.object(device, 'foreground'), \
                patch('time.sleep'), patch.object(subprocess, 'run', return_value=failed):
            with self.assertRaisesRegex(ValueError, 'ffmpeg 17.*invalid first frame'):
                device.capture()

    def test_avd_failure_is_retained_but_never_scoreable(self):
        self.cfg['capture'].update(hook='x2x-capture', video=dict(enabled=True, seconds=2))
        for i, side in enumerate(('source', 'target')):
            self.cfg['ends'][side] = dict(device='emulator-' + str(5554 + i * 2),
                environment=dict(videoBackend='avd', app=dict(package='demo.app', activity='.Main')))
        jobs = capture_hook.plan(self.cfg, self.path, resolve_tools=False)

        def transcode_failure(hook, req, folder):
            if req['operation'] == 'prepare':
                return {}
            (folder / 'initial.webm').write_bytes(b'raw clip')
            (folder / 'initial.mp4').write_bytes(b'partial')
            raise ValueError('ffmpeg rejected clip')

        with patch.object(capture_hook, '_find_bin', return_value='ffprobe'), \
                patch.object(capture_hook, 'invoke', side_effect=transcode_failure):
            self.assertEqual(capture_hook.execute(jobs, self.out), 2)
            with self.assertRaises(ValueError):
                capture_hook.execute(jobs, self.out)
        for side in ('source', 'target'):
            folder = self.out / side
            info = json.loads((folder / 'initial.capture.json').read_text())
            self.assertEqual(info['status'], 'FAILED')
            self.assertNotIn('video', info)
            self.assertFalse((folder / 'initial.mp4').exists())
            self.assertFalse((folder / 'initial.webm').exists())
            file = folder / info['failedRecording']['file']
            self.assertEqual(file.read_bytes(), b'raw clip')
            self.assertEqual(capture_hook.sha256(file), info['failedRecording']['sha256'])
        with self.assertRaises(ValueError):
            capture_hook.verify(jobs, self.out)
        plan = capture_hook.recovery_plan(jobs, self.out)
        self.assertEqual(plan['verifiedPairs'], [])
        self.assertEqual(plan['incompletePairs'][0]['incomplete'], ['source', 'target'])
        file.write_bytes(b'changed')
        self.assertIn('target', capture_hook.recovery_plan(jobs, self.out)['review'][0]['issues'])

    def test_failure_archive_refuses_linked_paths(self):
        job = dict(hook=str(capture_hook.BUNDLED))
        req = dict(state='screen', channels=['video'], environment={'videoBackend': 'avd'})
        evidence = {}
        with self.assertRaisesRegex(ValueError, 'failed'):
            with capture_hook._staging(job, req, self.root, evidence) as staging:
                (staging / 'screen.webm').symlink_to(self.root / 'image.png')
                raise ValueError('failed')
        self.assertFalse(evidence)
        self.assertFalse((self.root / '.failed').exists())

    def test_avd_raw_artifact_and_per_end_duration(self):
        self.cfg['capture'].update(hook='x2x-capture', video=dict(enabled=True, seconds=2))
        for i, end in enumerate(('source','target')):
            self.cfg['ends'][end] = dict(device='emulator-'+str(5554+2*i),
                environment=dict(videoBackend='avd',app=dict(package='demo.app',activity='.Main')))
        step = dict(action='swipe', atMs=800,
                    argsByEnd=dict(source=[90,100,20,100,200], target=[96,100,22,100,300]))
        self.cfg['stateMatrix'][0]['interactions']=[step]
        jobs=capture_hook.plan(self.cfg,self.path,resolve_tools=False)
        self.assertIn('target/initial.webm',capture_hook.artifacts(jobs))
        step['argsByEnd']['target'][-1]=1000
        with self.assertRaises(ValueError):
            capture_hook.plan(self.cfg,self.path,resolve_tools=False)

    def test_projected_action_identity_and_edge_pixels(self):
        from action_geometry import project
        from geometry_contract import capture_space
        cs = capture_space([128,240], [10,20,100,200], pre_cropped=False)
        tap = dict(action='tap', stepId='pick', coordinateSpace='normalized',
                   args=[.999, .999], atMs=400)
        projected = project(tap, 'source', cs)
        self.assertEqual(projected['stepId'], 'pick')
        self.assertEqual(projected['args'], [109,219])
        for rotation, expected in ((90,[109,20]), (180,[109,219]), (270,[10,219])):
            self.assertEqual(project(dict(tap, args=[0,0], rotation=rotation), 'target', cs)['args'], expected)
        req = dict(stateSpec=dict(interactions=[projected]), channels=['video'], seconds=2)
        event = dict(index=0, stepId='pick', action='tap', startMs=405, endMs=478)
        capture_hook.validate_timeline(req, dict(videoTimeline=[event]))
        for kw in (dict(stepId=None), dict(stepId='other'), dict(timeUnit='s')):
            with self.assertRaises(ValueError):
                capture_hook.validate_timeline(req, dict(videoTimeline=[dict(event, **kw)]))
        self.cfg['ends']['source']['captureSpace'] = cs
        with self.assertRaisesRegex(ValueError, 'CAPTURE_SPACE_MISMATCH'):
            capture_hook.plan(self.cfg, self.path)

    def test_custom_after_tree_is_validated_and_projected_with_first_tree(self):
        from geometry_contract import capture_space
        cs = capture_space([128,240], [10,20,100,200], pre_cropped=False)
        self.cfg['capture'].update(captureSpace=cs, dom=dict(enabled=True))
        item = self.cfg['stateMatrix'][0]
        item.update(interactions=[dict(action='tap', args=[30,40])], capture=dict(afterDom=True))
        self.hook.write_text(self.hook.read_text().replace("    if req['environment']", """
    shutil.copy(base/'image.png', out/(req['state']+'#after.png'))
    for key in (req['state'],req['state']+'#after'):
        tree = dict(version=1, stateId=key, viewport=[128,240], unit='ratio', capabilities={},
                    nodes=[dict(role='text',depth=0,bounds=[0,0,1,1])])
        if key.endswith('#after') and req['end']=='target': tree['stateId'] = req['state']
        (out/(key+'.dom.json')).write_text(json.dumps(tree))
    if req['environment']"""))
        self.cli('eval_driver', '--ends', 'source')
        folder = self.out / 'source'
        for name in ('initial', 'initial#after'):
            self.assertEqual(json.loads((folder / (name+'.dom.json')).read_text())['viewport'], [100,200])
        capture_hook.verify(capture_hook.plan(self.cfg, self.path, ends=['source']), self.out)
        self.cli('eval_driver', '--ends', 'target', rc=2)
        self.assertFalse((self.out/'target/initial.png').exists())
        self.assertFalse((self.out/'target/.raw/initial').exists())

    def test_publish_failure_never_leaves_partial_hook_files(self):
        from unittest.mock import patch
        import os
        stage = self.root/'stage'
        stage.mkdir()
        self.out.mkdir()
        for name in ('initial.png','initial.capture.json'):
            (stage/name).write_text('test')
        replace = os.replace
        def fail(src,dest):
            if dest == self.out/'initial.capture.json':
                raise OSError('full')
            replace(src, dest)
        with patch('capture_hook.os.replace', side_effect=fail):
            with self.assertRaises(OSError):
                capture_hook._publish_capture(stage, self.out, 'initial',
                                               {'screenshot':{'file':'initial.png'}}, False, False)
        self.assertEqual(list(self.out.iterdir()), [])

    def test_no_mixed_recorders(self):
        self.cfg['capture'].update(hook='x2x-capture', video=dict(enabled=True))
        for end in ('source', 'target'):
            self.cfg['ends'][end] = dict(device=end, environment=dict(
                videoBackend='avd' if end == 'source' else 'screenrecord',
                app=dict(package='demo.app', activity='.Main')))
        with self.assertRaisesRegex(ValueError, 'videoBackend'):
            capture_hook.plan(self.cfg, self.path, resolve_tools=False)

    def test_missing_pager_titles_warns_before_recording(self):
        swipe = dict(action='swipe', args=[90, 90, 30, 90, 200])
        self.cfg['stateMatrix'][0].update(behaviorClass='pager', interactions=[swipe, swipe])
        verdict, checks, _ = eval_intent_router.check(self.cfg, self.path, 'plan')
        self.assertEqual(verdict, 'PASS')
        self.assertTrue(any('gestureTitleRegions' in item['detail'] and item['severity'] == 'warn'
                            for item in checks))
        self.cfg['videoScoring'] = dict(version='unknown')
        self.assertEqual(eval_intent_router.check(self.cfg, self.path, 'plan')[0], 'BLOCKED')
