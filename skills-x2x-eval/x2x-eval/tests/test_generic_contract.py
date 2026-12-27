"""Exercise project-independent inputs using isolated, synthetic examples."""
import json
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch

SCRIPTS = Path(__file__).resolve().parents[1] / 'scripts'
sys.path.insert(0, str(SCRIPTS))
import binding_proof
import component_map
import eval_driver
import external_inputs
import receipts_summary


class GenericContractTest(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory(prefix='evaluation inputs ')
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name).resolve()
        self.config = self.root / 'config.json'
        self.cfg = {'run': {'id': 'test', 'outputRoot': 'ends'},
                    'ends': {k: {'device': 'offline'} for k in ('source', 'target')}}

    def invoke(self, script, *args, expected=0):
        self.config.write_text(json.dumps(self.cfg))
        result = subprocess.run([sys.executable, '-B', SCRIPTS / script, '--config',
                                 self.config, *args], cwd=self.root, text=True,
                                capture_output=True, timeout=15)
        self.assertEqual(result.returncode, expected, result.stderr + result.stdout)

    def test_adapter_paths_and_invalid_entry(self):
        path = self.root / 'probe script'
        path.touch()
        adapters = [path.name, str(path)]
        self.cfg['externalInputs'] = {'adapterFiles': adapters}
        self.assertEqual(external_inputs.resolve(self.cfg, self.config, 'adapterFiles'),
                         [str(path), str(path)])
        self.invoke('preflight.py', '--inputs-only', '--stage', 'adapters')
        adapters.append(None)
        with self.assertRaisesRegex(external_inputs.InputError, r'adapterFiles\[2\]'):
            external_inputs.resolve(self.cfg, self.config, 'adapterFiles')

    def test_component_discovery_uses_each_project_layout(self):
        for side, layout, ext in [('source', 'ui', '.a'), ('target', 'nested/views', '.b')]:
            base = self.root / layout / 'section'
            base.mkdir(parents=True)
            (base / ('main' + ext)).touch()
            (base / 'ignore.js').touch()
            items = component_map.discover_components(self.root, side, {
                'componentRoots': [layout], 'componentExtensions': [ext]})
            self.assertEqual(items['section']['files'], [layout + '/section/main' + ext])

    def test_state_and_channel_are_independent(self):
        spec = {'eventMarker': 'EVENT:', 'runId': 'a'}
        self.cfg['ends']['source']['receipts'] = spec
        events = [{'runId': 'a', 'phase': 'replay.hit', 'stateId': 'one', 'requestId': '1'},
                  {'runId': 'a', 'phase': 'replay.hit', 'stateId': 'two', 'requestId': '2'},
                  {'runId': 'b', 'phase': 'replay.hit', 'stateId': 'one', 'requestId': '3'}]
        log = '\n'.join(('EVENT:' if i else '') + json.dumps(e) for i, e in enumerate(events))
        parsed, errors = receipts_summary.parse_events(log, spec)
        self.assertEqual(errors, 0)
        rows = receipts_summary.rows_from_events(parsed, 'fallback', [])
        self.assertEqual([(r['state'], r['hitIds']) for r in rows], [('one', ['1']), ('two', ['2'])])
        driver = eval_driver.EndDriver(self.cfg, 'source', {'source': str(self.root)})
        with patch.object(driver, 'adb', return_value=log):
            self.assertEqual(driver.collect_receipts()['hitIds'], ['1', '2'])

    def test_fragments_are_isolated_and_conflicts_fail(self):
        def part(run, i, chunk):
            return 'P:' + json.dumps(dict(seq=1, runId=run, part=i, count=2, chunk=chunk))
        first = part('a', 0, '{"phase":')
        end = part('a', 1, '"replay.hit"}')
        spec = {'fragmentMarker': 'P:'}
        parse = lambda *lines: receipts_summary.parse_events('\n'.join(lines), spec)
        self.assertEqual(parse(end, first, first), ([{'phase': 'replay.hit'}], 0))
        self.assertEqual(parse(first, part('b', 1, '"replay.hit"}')), ([], 2))
        self.assertEqual(parse(first, end, part('a', 1, '"replay.miss"}')), ([], 1))

    def test_both_sides_accept_tree_templates(self):
        self.cfg['externalInputs'] = {'captureProducer': str(self.config)}
        self.config.touch()
        dom = {'enabled': True}
        self.cfg['capture'] = {'dom': dom, 'video': {'enabled': False}}
        for side in self.cfg['ends']:
            dom[side + 'Tree'] = side + '/{state}.json'
            dom[side + 'Format'] = 'runtime-tree'
            driver = eval_driver.EndDriver(self.cfg, side, {side: str(self.root)})
            with patch('eval_driver.subprocess.run') as run:
                run.return_value.returncode = 0
                driver.capture_freeze({'state': 'sample'})
                argv = run.call_args.args[0]
                self.assertEqual(argv[argv.index('--tree') + 1], side + '/sample.json')
                self.assertEqual(argv[argv.index('--dom-format') + 1], 'runtime-tree')

    def test_report_uses_custom_labels_without_assuming_evidence(self):
        cfg = json.loads((SCRIPTS.parent / 'config/eval-config.example.json').read_text())
        cfg['run']['outputRoot'] = str(self.root / 'ends')
        cfg['ends']['source']['label'] = 'Baseline Alpha'
        cfg['ends']['target']['label'] = 'Candidate Beta'
        self.cfg = cfg
        self.invoke('build_report_ui.py')
        self.invoke('build_report_parity.py', '--mode', 'summary')
        for file in ('report-ui.html', 'report.html'):
            report = (self.root / file).read_text()
            self.assertIn('Baseline Alpha', report)
            self.assertIn('Candidate Beta', report)
            self.assertIn('N/A', report)
        self.assertIn('缺少可比性回执', report)
        self.assertIn('未提供目标端隔离渲染回执', report)

    def test_bindings_can_switch_formats_and_detect_drift(self):
        root = self.root / 'mock-set'
        (root / 'fixtures').mkdir(parents=True)
        (root / 'fixtures/a.json').write_text('{"id":"a","dto":{"value":1}}')
        (root / 'manifest.json').write_text('{"fixtures":[{"id":"a","unit":"component"}]}')
        (root / 'calibration.json').write_text(json.dumps(dict(
            roundId='test', phase='raw-measure', provenance='pre-calibration-zero', alignPadDefault=0)))
        for formats in [('ts', 'json'), ('json', 'ts'), ('json', 'json'), ('ts', 'ts')]:
            with self.subTest(formats=formats):
                bindings = {side: {'path': side + '.' + fmt, 'format': fmt}
                            for side, fmt in zip(('source', 'target'), formats)}
                self.cfg['liveCapture'] = {'bindings': bindings}
                self.invoke('live_capture_fixtures_sync.py')
                self.invoke('binding_proof.py')
                self.invoke('binding_proof.py', '--check')
                for spec in bindings.values():
                    path = self.root / spec['path']
                    self.assertEqual(binding_proof.parse_fixtures(path)['a']['dto'], {'value': 1})
                    path.write_text(path.read_text().replace('"value":1', '"value":2'))
                self.invoke('binding_proof.py', expected=2)
                self.invoke('binding_proof.py', '--check', expected=2)


if __name__ == '__main__':
    unittest.main()
