"""Run from the skill root with python3 -m unittest discover -s tests."""
import json
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest

SCRIPTS = Path(__file__).resolve().parents[1] / 'scripts'
sys.path.insert(0, str(SCRIPTS))
import external_inputs as inputs
import eval_driver
import eval_extraction_gate as extraction
import feature_identity
import target_replay_preflight as target


class ExternalInputsTest(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name).resolve()
        self.config = self.root / 'round inputs' / 'eval-config.json'
        self.config.parent.mkdir()
        self.cfg = {'run': {'outputRoot': 'output'}, 'ends': {'target': {'device': 'offline'}},
                    'dataContract': {'failClosed': True}, 'stateMatrix': []}

    def cli(self, script, *args, rc=0):
        self.config.write_text(json.dumps(self.cfg), encoding='utf-8')
        result = subprocess.run([sys.executable, '-B', SCRIPTS / script, '--config',
                                 self.config, *args], cwd=self.root, capture_output=True,
                                text=True, timeout=20)
        self.assertEqual(result.returncode, rc, result.stderr + result.stdout)
        self.assertNotIn('Traceback', result.stderr)
        return result

    def preflight(self, *args, rc=0):
        return json.loads(self.cli('preflight.py', '--inputs-only', '--json', *args, rc=rc).stdout)

    def test_missing_delivery_stops_before_hooks_devices_and_scoring(self):
        self.cfg['run']['evaluationScope'] = 'ui'
        self.cfg['ends']['target'].update(project='.', requiredFiles=['pages/**/*.kt', 'entry.txt'])
        self.cfg['capture'] = {'enabled': True, 'hook': 'missing.py'}
        path = self.root / 'round.json'
        result = self.cli('eval_intent_router.py', '--phase', 'plan', '--emit-round', path, rc=2)
        self.assertEqual(json.loads(result.stdout)['failed'], ['R9'])
        self.assertFalse(path.exists())
        receipt = json.loads(Path(json.loads(result.stdout)['out']).read_text())
        self.assertIsNone(receipt['plan'])
        self.assertIn('entry.txt', receipt['checks'][-1]['detail'])
        result = self.cli('preflight.py', '--stage', 'capture', '--json', rc=1)
        self.assertEqual(json.loads(result.stdout)['missingRequired'], ['ends.target.requiredFiles'])
        for name in ('eval_driver', 'device_preflight', 'functional_migration_eval',
                     'ui_scores', 'perf_baseline', 'code_quality_metrics'):
            with self.subTest(script=name):
                result = self.cli(name + '.py', rc=2)
                self.assertIn('R9', result.stdout + result.stderr)

    def test_delivery_is_rechecked_at_execution_and_verification(self):
        self.cfg['run']['evaluationScope'] = 'ui'
        self.cfg['ends']['target'].update(project='demo', requiredFiles=['pages/**/*.kt', 'entry'])
        page = self.config.parent / 'demo/pages/nested/Page.kt'
        page.parent.mkdir(parents=True)
        page.write_text('class Page')
        entry = self.config.parent / 'demo/entry'
        entry.touch()
        self.preflight(rc=1)
        entry.write_text('Page')
        path = self.root / 'round.json'
        self.cli('eval_intent_router.py', '--phase', 'plan', '--emit-round', path)
        first = json.loads(path.read_text())['stages'][0]
        self.assertTrue(first['required'])
        self.assertEqual(first['name'], 'target-delivery')
        matches = self.preflight()['results'][0]['detail']
        self.assertEqual(matches['pages/**/*.kt'], 'pages/nested/Page.kt')
        page.unlink()
        self.cli('preflight.py', *first['cmd'][4:], rc=1)
        out = self.cli('eval_intent_router.py', '--phase', 'verify', rc=2)
        self.assertIn('R9', json.loads(out.stdout)['failed'])

    def test_invalid_or_escaping_delivery_patterns(self):
        (self.config.parent / 'link').symlink_to(self.root / 'external')
        (self.root / 'external').write_text('data')
        for patterns in ([], None, 'entry', [0], [' '], ['/tmp/foo'], ['../entry'], ['.'], ['link']):
            self.cfg['ends']['target'].update(project='.', requiredFiles=patterns)
            with self.subTest(patterns=patterns), self.assertRaises(inputs.InputError):
                inputs.target_files(self.cfg, self.config)

    def test_source_locations_and_suffix_lookup(self):
        evidence = 'Page.java:1-2,3，L4-L5；ui/State.kt:L12，build.gradle.kts:14'
        self.assertEqual(extraction.extract_locs(evidence),
                         [('Page.java', 1), ('Page.java', 3), ('Page.java', 4),
                          ('ui/State.kt', 12), ('build.gradle.kts', 14)])
        self.assertEqual(feature_identity.anchors({'sourceEvidence': evidence}),
                         ['Page.java', 'build.gradle.kts', 'ui/State.kt'])
        self.assertEqual(extraction.extract_locs('file.tsx:1,other.ets:2; bad.ktx:1'),
                         [('file.tsx', 1), ('other.ets', 2)])
        names = ('Page.java', 'State.kt', 'build.gradle.kts')
        for name in names:
            (self.config.parent / name).write_text('row1\nrow2\n')
        for name in names:
            self.assertIn('sha256', extraction._snap_lines(self.root, name, 2))
            self.assertEqual(extraction._snap_lines(self.root, name, 3)['error'], 'LINE_OUT_OF_RANGE')

    def test_unmeasured_behavior_is_distinct_from_zero(self):
        self.cfg['run']['evaluationScope'] = 'functional'
        for verdict in ('blocked', 'pending', 'fail', 'pass'):
            with self.subTest(verdict=verdict):
                # Keep each case isolated. Reports live next to the ends directory.
                root = self.root / verdict / 'ends'
                self.cfg['run']['outputRoot'] = str(root)
                data = {
                    'fp': dict(id='FP-1', title='action', module='M',
                               status='none-platform' if verdict == 'blocked' else 'part',
                               sourceEvidence='Page.java:1', targetEvidence='Page.kt:2', note='scope'),
                    'tc': dict(id='TC-1', module='M', title='case', type='正常',
                               fps=['FP-1'], result=verdict if verdict != 'pending' else None),
                    'trk': dict(id='TRK-1', name='submit', group='G', status='miss',
                                source='Page.java:3', target='缺少对应事件', note='missing')}
                me = {'measurement': {'mode': 'diagnostic'}}
                for kind, row in data.items():
                    path = self.root / (kind + '.jsonl')
                    path.write_text(json.dumps(row) + '\n')
                    me[kind] = str(path)
                self.cfg['functional'] = {'migrationEval': me}
                output = self.cli('functional_migration_eval.py').stdout
                metrics = json.loads((root / 'functional/migration-eval.json').read_text())
                gate = json.loads((root / 'functional/extraction-gate.json').read_text())
                self.assertTrue(gate['ok'], gate['failures'])
                self.assertFalse([w for w in gate['warnings'] if 'C6 ' in w])
                ratio = {'pass': 1, 'fail': 0}.get(verdict)
                self.assertEqual(metrics['behaviorEquivalence']['ratio'], ratio)
                label = 'N/A' if ratio is None else f'{ratio:.1%}'
                self.assertIn('行为等价率  : ' + label, output)
                self.assertIn('行为等价率 ' + label, (root.parent / 'report-functional.html').read_text())
                if verdict == 'blocked':
                    self.assertIn('排除平台特例 N/A', output)
                if ratio is None:
                    self.assertEqual(metrics['acceptance']['verdict'], 'BLOCK')

    def test_offline_does_not_require_tools(self):
        self.assertEqual(self.preflight()['results'], [])
        self.cfg['capture'] = {'enabled': False, 'video': {'enabled': True}}
        self.assertEqual(self.preflight()['results'], [])
        self.cfg['run']['evaluationScope'] = 'functional'
        self.cfg['capture']['enabled'] = True
        self.assertEqual(self.preflight()['results'], [])

    def test_missing_inputs_scoped_and_deduplicated(self):
        out = self.preflight('--stage', 'freeze', '--stage', 'identity', rc=1)
        self.assertCountEqual(out['missingRequired'], ['externalInputs.sourceRequestRecord',
                                                       'externalInputs.replayBundle'])
        for entry in ('target_replay_preflight.py', 'cross_end_identity.py'):
            args = ['--self-test'] if entry.startswith('cross') else []
            self.assertIn('externalInputs.replayBundle', self.cli(entry, *args, rc=2).stderr)

    def test_config_relative_paths_and_explicit_override(self):
        tool = self.config.parent / 'my tool.py'
        tool.write_text("raise RuntimeError('must not execute in preflight')")
        self.cfg['externalInputs'] = {'replayBundle': tool.name}
        self.assertEqual(self.preflight('--stage', 'identity')['results'][0]['detail'], str(tool))
        override = self.root / 'other.py'
        override.touch()
        self.assertEqual(inputs.resolve(self.cfg, self.config, 'replayBundle', str(override)),
                         str(override))
        res = self.cli('cross_end_identity.py', '--self-test', '--replay-bundle', 'other.py', rc=2)
        self.assertIn('validate_normalizations', res.stderr)

    def test_freeze_missing_inputs_leaves_workdir_untouched(self):
        log = self.root / 'empty.log'
        log.touch()
        res = self.cli('freeze_recording.py', '--log', log, '--workdir', 'work',
                       '--run-id', 'r', '--state-id', 's', '--revision', 'abc',
                       '--out-ts', 'out.ts', rc=2)
        self.assertIn('externalInputs.sourceRequestRecord', res.stderr)
        self.assertFalse((self.root / 'work').exists())

    def test_capture_fails_before_device_and_output(self):
        self.cfg['capture'] = {'dom': {'enabled': True}}
        self.assertEqual(self.preflight(rc=1)['missingRequired'], ['externalInputs.captureProducer'])
        res = self.cli('eval_driver.py', rc=2)
        self.assertIn('externalInputs.captureProducer', res.stderr)
        self.assertFalse((self.root / 'output').exists())

    def test_capture_producer_alias_and_precedence(self):
        tool = self.config.parent / 'capture.py'
        tool.write_text("""import sys
from pathlib import Path
args = sys.argv
assert '--no-video' in args and '--no-dom' not in args
assert Path(args[args.index('--dom-adapter') + 1]).is_file()
out = Path(args[args.index('--out') + 1])
(out / 's.capture.json').write_text('{"dom":{"status":"OBSERVED"}}')
""")
        self.cfg['capture'] = {'producer': str(tool), 'dom': {'enabled': True}}
        self.assertFalse(self.preflight()['missingRequired'])
        self.cfg['capture']['producer'] = 'wrong.py'
        self.cfg['externalInputs'] = {'captureProducer': tool.name}
        driver = eval_driver.EndDriver(self.cfg, 'target', {'target': str(self.root)},
                                       config_path=self.config)
        result = driver.capture_freeze({'state': 's'})
        self.assertEqual(result['status'], 'OBSERVED', result)
        self.assertEqual(result['dom'], 'OBSERVED')

    def test_replay_module_used_for_miss_diagnosis(self):
        tool = self.config.parent / 'custom.py'
        tool.write_text("""def validate_normalizations(rules): return rules
def apply_normalizations(req, rules): return req
def request_identity(req): return ','.join(sorted(req['parameters']))
""")
        self.cfg['externalInputs'] = {'replayBundle': tool.name}
        replay = inputs.load_replay(self.cfg, self.config)
        rows = [{'request': {'parameters': {'a': 1, 'b': 2}}}]
        result = target.triage('a', {}, rows, replay)
        self.assertEqual(result['suggestedRule'], {'op': 'strip', 'path': 'parameters.b'})

    def test_invalid_config_is_not_treated_as_offline(self):
        self.cfg = []
        self.assertIn('JSON', self.cli('preflight.py', '--inputs-only', rc=2).stderr)


if __name__ == '__main__':
    unittest.main()
