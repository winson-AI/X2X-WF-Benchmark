"""Exercise diagnostic reports, immutable input boundaries and independent stages."""
import contextlib
import io
import hashlib
import json
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch

SCRIPTS = Path(__file__).resolve().parents[1] / 'scripts'
sys.path.insert(0, str(SCRIPTS))
import code_quality_metrics as quality
import eval_intent_router
import functional_migration_eval as functional
import measurement_lock
import metric_ledger
import report_templates


class ExperimentTests(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.root = Path(folder.name).resolve()
        self.fp, self.tc, self.trk = [self.root / (k + '.jsonl') for k in ('fp', 'tc', 'trk')]
        self.fp.write_text(json.dumps(dict(id='f', module='list', title='Filter', status='full',
                                           sourceEvidence='a.kt:1', targetEvidence='b.kt:2')))
        self.tc.write_text(json.dumps(dict(id='t', module='list', title='Retry', fps=['f'],
                                           result='blocked', type='异常', note='offline')))
        self.trk.touch()
        self.reason = 'No events in the selected views <scope>'
        self.inventory = [str(p) for p in (self.fp, self.tc, self.trk)]
        self.measurement = dict(mode='diagnostic', expectedTrk=0, emptyTrackingReason=self.reason)

    def test_zero_inventory_locked_diagnostic_roundtrip(self):
        args = dict(empty_tracking_reason=self.reason)
        lock = measurement_lock.build(*self.inventory, **args)
        self.assertEqual(lock['inputs']['trk']['count'], 0)
        self.assertTrue(measurement_lock.verify_lock(lock, *self.inventory)['ok'])
        with contextlib.redirect_stderr(io.StringIO()), self.assertRaises(SystemExit):
            measurement_lock.build(*self.inventory)
        path = self.root / 'lock.json'
        path.write_text(json.dumps(lock))
        ledger = metric_ledger.build(*self.inventory, **args)
        other = metric_ledger.build(*self.inventory, empty_tracking_reason='Different source scope')
        self.assertEqual(metric_ledger.diff(ledger, other)['verdict'], 'METRIC_INPUTS_DRIFT')
        led = self.root / 'ledger.json'
        led.write_text(json.dumps(ledger))
        cfg = dict(zip(('fp', 'tc', 'trk'), self.inventory))
        cfg['measurement'] = dict(self.measurement, lock=str(path), metricLedger=str(led))
        with contextlib.redirect_stdout(io.StringIO()), contextlib.redirect_stderr(io.StringIO()):
            functional.run_eval(cfg, str(self.root), 'demo', {})
        report = self.root / 'functional/migration-eval.json'
        doc = json.loads(report.read_text())
        self.assertEqual(doc['measurement']['quality'], 'diagnostic')
        self.assertEqual(doc['measurement']['emptyTrackingReason'], self.reason)
        self.assertEqual(doc['trackingParity']['denominator'], 0)
        self.assertIsNone(doc['trackingParity']['ratioStrict'])
        self.assertIsNone(doc['trackingParity']['ratioLoose'])
        self.assertIsNone(doc['behaviorEquivalence']['ratio'])
        self.assertEqual(doc['featureCoverage']['ratioStrict'], 1)
        for metric in ('trackingStrict', 'trackingLoose', 'behaviorEquivalence'):
            self.assertIsNone(ledger['metrics'][metric]['value'])
        self.assertTrue(metric_ledger.verify(ledger, *self.inventory, report=str(report))['ok'])
        html = (self.root / 'report-functional.html').read_text()
        self.assertIn('埋点准确率 N/A', html)
        self.assertIn('行为等价率 N/A', html)
        self.assertIn('&lt;scope&gt;', html)
        self.assertNotIn('<scope>', html)
        self.assertEqual(json.loads((self.root/'functional/run-manifest.json').read_text())
                         ['inputs']['trk']['count'], 0)
        doc['trackingParity']['denominator'] = 1
        report.write_text(json.dumps(doc))
        self.assertFalse(metric_ledger.verify(ledger, *self.inventory, report=str(report))['ok'])
        doc['trackingParity']['denominator'] = 0
        with contextlib.redirect_stderr(io.StringIO()), self.assertRaises(SystemExit):
            functional.run_eval(dict(cfg, measurement=dict(cfg['measurement'], emptyTrackingReason='other')),
                                str(self.root), 'different', {})
        for bad in (0, 1, False):
            doc['trackingParity']['ratioStrict'] = bad
            report.write_text(json.dumps(doc))
            self.assertFalse(metric_ledger.verify(ledger, *self.inventory, report=str(report))['ok'])
        del doc['trackingParity']['ratioStrict']
        report.write_text(json.dumps(doc))
        self.assertFalse(metric_ledger.verify(ledger, *self.inventory, report=str(report))['ok'])
        self.trk.write_text(json.dumps(dict(id='e', name='Event', group='list', status='ok')))
        self.assertFalse(measurement_lock.verify_lock(lock, *self.inventory)['ok'])

    def test_identity_conflicts_are_reported_before_overwriting_contract(self):
        output = self.root / 'contract.jsonl'
        output.write_text('prior')
        cmd = [sys.executable, '-B', SCRIPTS/'feature_identity.py', 'build', '--kind', 'tc',
               '--input', self.tc, '--out', output, '--require-unique']
        rows = [dict(id=key, title='Launch', precondition=value, expected=value)
                for key, value in [('A1', 'resume'), ('A2', 'start')]]
        self.tc.write_text(''.join(json.dumps(row) + '\n' for row in rows))
        result = subprocess.run(cmd, capture_output=True, text=True)
        self.assertEqual(result.returncode, 2)
        self.assertIn('A1', result.stderr)
        self.assertIn('A2', result.stderr)
        self.assertEqual(output.read_text(), 'prior')
        for row in rows:
            row['acceptance'] = 'Launch and ' + row['expected']
        self.tc.write_text(''.join(json.dumps(row) + '\n' for row in rows))
        subprocess.run(cmd, capture_output=True, text=True, check=True)
        self.assertEqual(len(output.read_text().splitlines()), 2)

    def test_plan_warns_before_expensive_capture_without_changing_scope(self):
        inputs = dict(zip(('fp', 'tc', 'trk'), self.inventory))
        cfg = dict(run=dict(id='demo', evaluationScope='full', outputRoot=str(self.root/'ends')),
                   functional=dict(migrationEval=inputs), ends={})
        for mode, warning in [({}, True), (self.measurement, False)]:
            inputs['measurement'] = mode
            file = self.root / 'config.json'
            file.write_text(json.dumps(cfg))
            verdict, checks, plan = eval_intent_router.check(cfg, str(file), 'plan')
            self.assertEqual(verdict, 'PASS')
            self.assertEqual(plan['scope'], 'full')
            self.assertEqual(any(c['id']=='R7' and not c['ok'] and c['severity']=='warn'
                                 for c in checks), warning)

    def test_empty_is_not_a_fallback_for_missing_or_conflicting_evidence(self):
        cfg = dict(zip(('fp', 'tc', 'trk'), self.inventory))
        for mc in ({}, dict(mode='diagnostic'), dict(mode='diagnostic', expectedTrk=0),
                   dict(self.measurement, mode='acceptance'), dict(self.measurement, mode='release'),
                   dict(self.measurement, expectedTrk=False), dict(self.measurement, expectedTrk=1),
                   dict(self.measurement, emptyTrackingReason=' ')):
            with self.subTest(mc=mc), contextlib.redirect_stderr(io.StringIO()), self.assertRaises(SystemExit):
                functional.run_eval(dict(cfg, measurement=mc), str(self.root), 'bad', {})
        with contextlib.redirect_stderr(io.StringIO()), self.assertRaises(SystemExit):
            metric_ledger.build(*self.inventory)
        for content in ('# not an inventory', ' ', '{}', '{"id":"e"}', None):
            if content is None:
                self.trk.unlink()
            else:
                self.trk.write_text(content)
            with self.subTest(content=content), contextlib.redirect_stderr(io.StringIO()), self.assertRaises(SystemExit):
                functional.run_eval(dict(cfg, measurement=self.measurement), str(self.root), 'bad', {})
        self.assertFalse((self.root / 'report-functional.html').exists())

    def test_blocked_detail_does_not_stop_siblings_or_reuse_old_summary(self):
        templates = report_templates.template_plan({'outputRoot': str(self.root/'ends')},
                                                    ['summary', 'functional', 'ui', 'codeQuality'])
        summary = Path(templates['summary']['path'])
        summary.write_text('prior')
        stages = [dict(name=v['stage'], cmd=['python3', k]) for k, v in templates.items()]
        def execute(cmd, **kwargs):
            key = cmd[-1]
            if key == 'functional':
                return subprocess.CompletedProcess(cmd, 2, 'invalid input')
            Path(templates[key]['path']).write_text(key)
            return subprocess.CompletedProcess(cmd, 0, '')
        with patch.object(subprocess, 'run', side_effect=execute) as runner, \
                patch.object(report_templates, 'inspect_report'):
            results = report_templates.render(dict(templates=templates, stages=stages))
        self.assertEqual(runner.call_count, 3)
        self.assertEqual({k: v['status'] for k, v in results.items()},
                         dict(functional='BLOCKED', summary='BLOCKED', ui='GENERATED', codeQuality='GENERATED'))
        self.assertEqual(summary.read_text(), 'prior')

    def test_verify_rejects_stale_files_or_an_earlier_failed_generation(self):
        path = self.root / 'report.html'
        path.write_text('initial')
        plan = {'templates': {'ui': {'path': str(path)}}}
        row = dict(path=str(path), status='GENERATED', sha256=hashlib.sha256(path.read_bytes()).hexdigest())
        report = dict(phase='report', verdict='PASS', configSha256='a', generated={'ui':row})
        receipt = self.root / 'receipt.json'
        receipt.write_text(json.dumps(report))
        self.assertEqual(report_templates.verify_generation(plan, receipt, 'a'), [])
        self.assertTrue(report_templates.verify_generation(plan, receipt, 'b'))
        path.write_text('changed')
        self.assertTrue(report_templates.verify_generation(plan, receipt, 'a'))
        path.write_text('initial')
        receipt.write_text(json.dumps(dict(report, verdict='BLOCKED')))
        self.assertTrue(report_templates.verify_generation(plan, receipt, 'a'))

    def test_detached_scope_stops_before_home_including_aliases(self):
        home = self.root / 'home'
        scope = home / 'samples' / 'src'
        scope.mkdir(parents=True)
        (home / 'package.json').write_text('{}')
        other = home / 'other' / 'tests'
        other.mkdir(parents=True)
        (other / 'a.test.js').touch()
        alias = self.root / 'alias'
        alias.symlink_to(home, target_is_directory=True)
        with patch.dict('os.environ', HOME=str(home)):
            project = quality.project_root_of(alias/'samples/src')
            self.assertEqual(project, str(scope))
            self.assertEqual(quality._walk_tests(dict(projectRoot=project, paths=[str(scope)])), [])
            (scope.parent / '.git').mkdir()
            self.assertEqual(quality.project_root_of(scope), str(scope.parent))
        p = subprocess.run([sys.executable, '-B', SCRIPTS/'code_quality_metrics.py',
                            '--paths', scope, '--project-root', other, '--no-npx'],
                           capture_output=True, text=True, cwd=self.root)
        self.assertEqual(p.returncode, 2)
        self.assertIn('--project-root', p.stderr)
