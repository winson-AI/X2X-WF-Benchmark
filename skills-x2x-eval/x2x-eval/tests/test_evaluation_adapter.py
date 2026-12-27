"""Cross-package diagnostics with independent native execution identities."""
from copy import deepcopy
import hashlib
import json
import os
from pathlib import Path
import random
import subprocess
import sys
import tempfile
from types import SimpleNamespace
import unittest
from unittest.mock import patch

from PIL import Image

SCRIPTS = Path(__file__).resolve().parents[1] / 'scripts'
MIGRATION = Path(os.environ.get('MIGRATION_SCRIPTS', SCRIPTS.parents[2] /
                 'skills-x2x-migration/x2x-migration/x2x-migration-orchestrator/scripts'))
sys.path.insert(0, str(SCRIPTS))
import evaluation_adapter as adapter
import handoff_contract
import handoff_rules
import metric_observations
import metric_plan


class EvaluationAdapter(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        image = Image.frombytes('RGB', (128, 192), random.Random(67).randbytes(128*192*3))
        state = dict(state='home', kind='page', unit='page', artifacts={}, executionBindings={}, digests={})
        self.doc = dict(protocol=handoff_contract.PROTOCOL, runId='batch', states=[state], metricPlan=dict(goals=[
            dict(metric='checkpointDeltaMs', state='home', stepId='open', threshold=15)]))
        self.action = dict(type='click', target='open')
        receivers = dict(source=dict(id='open'), target=dict(id='openButton'))
        state['actionTimeline'] = dict(seconds=3, steps=[dict(stepId='open', action='click', target='open',
            atMs=10, receiverByEnd=receivers, actionSha256=metric_plan.digest(self.action))])
        self.state, self.receipts = state, {}
        for end in ('source', 'target'):
            directory = self.root / 'ends' / end
            directory.mkdir(parents=True)
            image.save(directory / 'capture.png')
            binding = dict(caseId='home', runId=end+'-native', verificationId=end+'-session',
                           buildSha256=metric_plan.digest(end), inputSha256=metric_plan.digest('fixture'))
            state['executionBindings'][end] = binding
            state['artifacts'][end] = dict(screenshot='capture.png', captureReceipt='receipt.json')
            events = dict(binding, timeUnit='ms', steps=[dict(binding, id='open', triggerAt=10, executed=True,
                          command=dict(action=self.action, receiver=receivers[end]))],
                          frames=[dict(binding, at=1), dict(binding, at=40 if end == 'source' else 60)])
            self.receipts[end] = dict(binding, state='home', side=end, actionEvidence=events)
        self.freeze()

    def freeze(self):
        for end, receipt in self.receipts.items():
            folder = self.root / 'ends' / end
            (folder / 'receipt.json').write_text(json.dumps(receipt))
            self.state['digests'][end] = {k: hashlib.sha256((folder / filename).read_bytes()).hexdigest()
                                          for k, filename in self.state['artifacts'][end].items()}
        self.doc['metricPlanSha256'] = metric_plan.digest(metric_plan.compile_plan(self.doc))
        (self.root / 'handoff.json').write_text(json.dumps(self.doc))

    def launch(self, *args, script=SCRIPTS/'evaluation_adapter.py', success=True):
        result = subprocess.run([sys.executable, '-B', str(script), *args], cwd=self.root,
                                capture_output=True, text=True)
        self.assertEqual(result.returncode == 0, success, result.stderr)
        return result

    def test_probe_is_independent_of_capture_and_optional_models(self):
        capability = json.loads(self.launch('--describe').stdout)
        self.assertTrue(capability['ready'])
        self.assertTrue(capability['diagnosticOnly'])
        self.assertEqual(capability['protocol'], handoff_contract.PROTOCOL)
        expected = {p.name: hashlib.sha256(p.read_bytes()).hexdigest() for p in SCRIPTS.glob('*.py')}
        self.assertEqual(capability['artifactSha256'], metric_plan.digest(expected))
        self.assertEqual(capability['metricContractSha256'], metric_plan.contract_digest())
        self.assertIn('checkpointDeltaMs', capability['metrics'])
        self.assertIn('screenshot', capability['channels'])
        self.assertNotIn('keyPath', capability['metrics'])
        with patch.object(adapter.importlib, 'import_module', side_effect=ImportError):
            failed = adapter.describe()
        self.assertFalse(failed['ready'])
        self.assertEqual(failed['metrics'], [])

    def test_optional_dependencies_preserve_planned_rows_and_other_measurements(self):
        self.doc['metricPlan']['goals'].append(dict(metric='lpips', state='home'))
        self.freeze()
        with patch.object(adapter, '_local_lpips', return_value=False), \
                patch.object(adapter.capture_evidence, '_find_bin', return_value=None):
            caps = adapter.describe()
        self.assertTrue(caps['ready'])
        self.assertNotIn('video', caps['channels'])
        self.assertIn('lpips', caps['unavailable'])
        args = SimpleNamespace(handoff=self.root/'handoff.json', base_dir=self.root,
                               output_root=self.root/'measurements', out=self.root/'result.json')
        with patch('pixel_metrics.lpips_score', side_effect=AssertionError('unavailable model')), \
                patch('video_metrics.run', side_effect=AssertionError('unavailable tool')):
            adapter.evaluate(args, caps)
        report = json.loads(args.out.read_text())
        metric_plan.review(self.doc, report)
        rows = {r['metric']: r for r in report['rows']}
        self.assertEqual(rows['pixelmatch.ratio']['status'], 'PASS')
        self.assertEqual(rows['checkpointDeltaMs']['value'], 20)
        self.assertEqual(rows['checkpointDeltaMs']['status'], 'FAIL')
        for name in ('stepEffect', 'lpips'):
            self.assertEqual(rows[name]['status'], 'N/A')
            self.assertEqual(rows[name]['reason'], caps['unavailable'][name])

    def test_rehashed_conflicting_native_claims_never_publish(self):
        original = deepcopy(self.receipts['target'])
        for path, key, value in [([], 'runId', 'batch'), ([], 'buildSha256', 'a'*64),
                                 (['actionEvidence'], 'caseId', 'wrong'),
                                 (['actionEvidence', 'steps', 0], 'verificationId', 'stale'),
                                 (['actionEvidence', 'steps', 0, 'command'], 'side', 'source'),
                                 (['actionEvidence', 'frames', 1], 'inputSha256', 'b'*64),
                                 (['actionEvidence', 'frames', 0], 'runId', 'other')]:
            record = self.receipts['target'] = deepcopy(original)
            for part in path:
                record = record[part]
            record[key] = value
            self.freeze()
            with self.subTest(path=path, key=key), self.assertRaisesRegex(ValueError, key):
                handoff_contract.to_eval_config(self.doc, self.root/'output', self.root)
            self.assertFalse((self.root/'output').exists())
        self.launch('--handoff', 'handoff.json', '--output-root', 'output', '--out', 'result.json', success=False)
        self.assertFalse((self.root/'result.json').exists())

    def test_shared_source_is_allowed_but_cross_end_reuse_is_rejected(self):
        owners = {}
        handoff_rules.check_execution_bindings(self.state, owners)
        other = deepcopy(self.state)
        other['executionBindings']['target']['runId'] = 'second'
        handoff_rules.check_execution_bindings(other, owners)
        other['executionBindings']['target']['runId'] = 'source-native'
        with self.assertRaisesRegex(ValueError, 'across sides'):
            handoff_rules.check_execution_bindings(other, owners)
        for change in (dict(runId=''), dict(inputSha256='x'*64), dict(caseId='other'), dict(runId=True)):
            other = deepcopy(self.state)
            other['executionBindings']['target'].update(change)
            with self.assertRaises(ValueError):
                handoff_rules.check_execution_bindings(other, {})
        del other['executionBindings']['target']
        with self.assertRaises(ValueError):
            handoff_rules.check_execution_bindings(other, {})

    def test_projected_frame_digests_bind_both_endpoints_without_raw_trees(self):
        for receipt in self.receipts.values():
            events = receipt['actionEvidence']
            for key, frame in zip(('before', 'after'), events['frames']):
                sha = metric_plan.digest(dict(tree=key))
                frame.update(id=key, treeSha256=sha)
                events['steps'][0][key] = dict(id=key, sha256=sha)

        def measure():
            rule = dict(state='home', selector=dict(stepId='open'))
            return metric_observations.checkpoint(rule, 'batch', self.state['actionTimeline']['steps'],
                                                  self.receipts, self.state['executionBindings'])

        self.assertEqual(measure()['value'], 20)
        events = self.receipts['target']['actionEvidence']
        frame, step = events['frames'][0], events['steps'][0]
        frame['tree'] = dict(tree='before')
        self.assertEqual(measure()['value'], 20)
        frame['tree'] = dict(tree='wrong')
        self.assertIn('reason', measure())
        del frame['tree']
        frame['treeSha256'] = 'b'*64
        self.assertIn('reason', measure())
        frame['treeSha256'] = step['before']['sha256'] = 'not-a-digest'
        self.assertIn('reason', measure())
        del step['before'], step['after']
        frame['treeSha256'] = 'c'*64
        self.assertIn('reason', measure())

    def test_bound_checkpoint_rejects_substituted_or_missing_action_command(self):
        rule = dict(state='home', selector=dict(stepId='open'))
        actions = self.state['actionTimeline']['steps']
        target = self.receipts['target']['actionEvidence']['steps'][0]
        for command in ({}, dict(action=self.action), dict(action='click'),
                        dict(action=dict(self.action, value='different'), receiver=dict(id='openButton')),
                        dict(action=dict(self.action, target='other'), receiver=dict(id='openButton'))):
            target['command'] = command
            actual = metric_observations.checkpoint(rule, 'batch', actions, self.receipts,
                                                    self.state['executionBindings'])
            self.assertEqual(actual['reason'], 'UNEXECUTED_CHECKPOINT:target')
            self.assertTrue(actual['sourceValid'])

    @unittest.skipUnless((MIGRATION/'metric_review.py').is_file(), 'requires migration package')
    def test_export_evaluate_review_keep_native_ids_and_original_bytes(self):
        self.launch('--input', 'handoff.json', '--out', 'bound.json', '--base-dir', '.',
                    script=MIGRATION/'eval_handoff.py')
        bound = json.loads((self.root/'bound.json').read_text())
        self.assertEqual(bound['states'][0]['executionBindings'], self.state['executionBindings'])
        args = ('--handoff', 'bound.json', '--base-dir', '.', '--output-root', 'out', '--out', 'result.json')
        summary = json.loads(self.launch(*args).stdout)
        report = json.loads((self.root/'result.json').read_text())
        self.assertEqual(summary['resultSha256'], report['resultSha256'])
        self.assertEqual(report['runId'], 'batch')
        self.assertEqual(next(r for r in report['rows'] if r['metric'] == 'checkpointDeltaMs')['value'], 20)
        self.launch('--handoff', 'bound.json', '--result', 'result.json', script=MIGRATION/'metric_review.py')
        self.launch(*args, success=False)
        for end, hashes in self.state['digests'].items():
            raw = (self.root/'ends'/end/'receipt.json').read_bytes()
            self.assertEqual(hashlib.sha256(raw).hexdigest(), hashes['captureReceipt'])
            staged = json.loads((self.root/'out'/end/'home.capture.json').read_text())
            self.assertEqual(staged['runId'], end+'-native')

    def test_target_only_gate_does_not_invalidate_source(self):
        import metric_reconcile
        rule = dict(state='home', metric='pixelmatch.ratio', selector={})
        for reasons, valid in ((['TARGET_BLANK'], True), (['SOURCE_BLANK', 'TARGET_BLANK'], False),
                               (['CAPTURE_SPACE_MISMATCH'], False)):
            gate = dict(home=dict(verdict='N/A', reasons=[dict(code=code) for code in reasons]))
            row = metric_reconcile._observe(rule, {}, {}, gate, {}, {})
            self.assertIs(row['sourceValid'], valid)
            self.assertNotIn('value', row)

    def test_normalized_native_pixels_on_strict_and_inclusive_boundaries(self):
        for name, axis in (('maxPositionDelta', 0), ('maxSizeDelta', 2)):
            for start, stop, op, status in ((4, 5, '<', 'FAIL'), (1, 2, '<=', 'PASS'),
                                             (1, 2.000001, '<=', 'FAIL'), (1, 1.999999, '<', 'PASS')):
                goal = dict(metric=name, component='buy', threshold=1, operator=op)
                rule = metric_plan._rule(dict(state='cart'), goal, {})
                trees = {}
                for end, value in zip(('source', 'target'), (start, stop)):
                    box = [0, 0, .1, .1]
                    box[axis] = value / 1080
                    trees[end] = dict(viewport=[1080, 1920], nodes=[dict(id='buy', bounds=box)])
                sample = metric_observations.component(rule, trees)
                self.assertEqual(metric_plan._evaluate(rule, sample)['status'], status)
                if stop == start + 1:
                    self.assertEqual(sample['value'], 1)
