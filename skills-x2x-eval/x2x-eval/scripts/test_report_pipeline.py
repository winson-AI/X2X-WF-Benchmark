"""Offline integration checks for intent → template → verification (no device or network)."""
import hashlib
import json
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest

import eval_intent_router as router
import report_templates as html

HERE = Path(__file__).resolve().parent


class ReportPipeline(unittest.TestCase):
    def setUp(self):
        work = tempfile.TemporaryDirectory()
        self.addCleanup(work.cleanup)
        self.work = Path(work.name)
        self.cfg = self.work / 'config.json'
        self.art = self.work / 'review'
        self.out = self.art / 'ends'
        self.out.mkdir(parents=True)
        self.run = dict(id='synthetic', outputRoot=str(self.out))
        self.doc = dict(run=self.run, ends={end: dict(label=end, project=str(self.work / end))
                                           for end in ('source', 'target')},
                        stateMatrix=[dict(state='sample', page='sample', kind='page', unit='page')])

    def invoke(self, phase='report', expected=0):
        self.cfg.write_text(json.dumps(self.doc), encoding='utf-8')
        result = subprocess.run([sys.executable, str(HERE / 'eval_intent_router.py'),
                                 '--config', str(self.cfg), '--phase', phase],
                                capture_output=True, text=True)
        self.assertEqual(result.returncode, expected, result.stderr + result.stdout)
        return json.loads(result.stdout)

    def evidence(self, scope):
        if scope in ('functional', 'full'):
            data = dict(fp=dict(id='FP-001', module='M', title='F', status='full',
                                sourceEvidence='s.js:1', targetEvidence='t.js:1'),
                        tc=dict(id='TC-001', title='T', module='M', fps=['FP-001'],
                                type='正常', result='blocked'),
                        trk=dict(id='TRK-001', name='E', group='A', status='ok',
                                 source='s.js:1', target='t.js:1'))
            block = {'measurement': {'mode': 'diagnostic'}}
            for k, v in data.items():
                f = self.work / (k + '.jsonl')
                f.write_text(json.dumps(v) + '\n', encoding='utf-8')
                block[k] = str(f)
            self.doc['functional'] = {'migrationEval': block}
        if scope in ('code-quality', 'full'):
            for end in ('source', 'target'):
                src = self.work / end
                src.mkdir()
                (src / 'demo.js').write_text('const a = 1;', encoding='utf-8')
                receipt = self.art / 'receipts' / ('code-quality-%s.json' % end)
                receipt.parent.mkdir(exist_ok=True)
                subprocess.run([sys.executable, str(HERE / 'code_quality_metrics.py'),
                                '--paths', str(src), '--only', 'hygiene', '--no-npx',
                                '--out', str(receipt)], check=True, capture_output=True)
        if scope in ('ui', 'full'):
            # Synthetic presence fixtures for R3 only. No scores, screenshots or acceptance.
            for rel in router.required_artifacts('ui'):
                if rel.endswith('.json') and not rel.endswith('report-ui.json'):
                    p = (self.out if rel.startswith('metrics/') else self.art) / rel
                    p.parent.mkdir(exist_ok=True)
                    p.write_text('{}', encoding='utf-8')

    def test_clarification(self):
        self.run.update(intent='评估一下迁移效果', evaluationScope='full')
        for phrase in ('评估一下还原度', '看看迁移效果', '评估 /work/UI/demo 迁移到 ProjectUI 的效果'):
            self.run['intent'] = phrase
            self.assertEqual(self.invoke(expected=2)['failed'], ['R2'])
        self.assertFalse(list(self.art.rglob('*.html')))
        self.run.update(confirmedScope='ui', evaluationScope='ui')
        self.assertEqual(self.invoke('plan')['verdict'], 'PASS')
        self.run['intent'] = '只评功能'
        self.assertEqual(self.invoke('plan', 2)['failed'], ['R2'])

    def test_target_and_path_guards(self):
        self.run.update(intent='UI-only', evaluationScope='ui')
        self.doc['ends']['target']['requiredFiles'] = ['missing.kt']
        self.assertEqual(self.invoke(expected=2)['failed'], ['R9'])
        self.run['reports'] = dict(ui='same.html', functional='same.html')
        self.assertEqual(self.invoke(expected=2)['failed'], ['R1'])
        self.assertFalse(list(self.art.rglob('*.html')))

    def test_failed_generation(self):
        self.run.update(intent='只评代码质量', evaluationScope='code-quality')
        result = self.invoke(expected=2)
        self.assertEqual(result['reports'], [])
        self.assertEqual(result['failed'], ['R5'])
        self.assertFalse(list(self.art.rglob('*.html')))

    def test_single_scopes(self):
        for scope, phrase in [('ui', '只看界面'), ('functional', '只评功能'),
                              ('code-quality', '检查性能')]:
            with self.subTest(scope=scope):
                self.art = self.work / scope
                self.out = self.art / 'ends'
                self.out.mkdir(parents=True)
                self.run.update(outputRoot=str(self.out), evaluationScope=scope, intent=phrase)
                self.evidence(scope)
                result = self.invoke()
                key, = router.reports_for(scope)
                path = self.art / html.REPORTS[key][2]
                self.assertEqual(result['reports'], [str(path)])
                self.assertEqual(list(self.art.rglob('*.html')), [path])
                self.assertFalse(html.inspect_report(key, path).cross)
                path.write_text('<html>handmade</html>', encoding='utf-8')
                self.assertIn('R5', self.invoke('verify', 2)['failed'])

    def test_full(self):
        self.run.update(intent='综合评估', evaluationScope='full')
        self.evidence('full')
        self.assertEqual(len(self.invoke()['reports']), 4)
        for key in html.REPORTS:
            (self.art / html.REPORTS[key][2]).unlink()
        self.run['reports'] = dict(ui='screens/v.html', functional='f.html',
                                   codeQuality='q.html', summary='overview.html')
        result = self.invoke()
        self.assertEqual(len(result['reports']), 4)
        receipt = json.loads(Path(result['out']).read_text(encoding='utf-8'))
        for key, item in receipt['generated'].items():
            self.assertEqual(item['status'], 'GENERATED')
            self.assertEqual(item['sha256'], hashlib.sha256(Path(item['path']).read_bytes()).hexdigest())
        summary = self.art / 'overview.html'
        summary.write_text(summary.read_text(encoding='utf-8').replace('href="f.html"',
                           'href="other/f.html"'), encoding='utf-8')
        self.assertIn('R5', self.invoke('verify', 2)['failed'])

    def test_missing_proof(self):
        self.run.update(intent='只评 UI', evaluationScope='ui')
        self.evidence('ui')
        (self.art / 'mock-set/binding-proof.json').unlink()
        result = self.invoke(expected=2)
        self.assertEqual(result['failed'], ['R3'])
        self.assertTrue((self.art / 'report-ui.html').exists())


if __name__ == '__main__':
    unittest.main()
