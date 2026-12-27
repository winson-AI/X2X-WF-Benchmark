"""Offline page checks use synthetic screenshots and hash-bound observations."""
import hashlib
import json
from pathlib import Path
import sys
import tempfile
import unittest

from PIL import Image, ImageDraw, ImageFont

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'scripts'))
import comparability_gate as cg
import ui_scores
import page_evidence


def sha(path):
    return hashlib.sha256(path.read_bytes()).hexdigest()


class PageEvidenceTest(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.rules = {'anchors': ['Overview', 'Continue'], 'exclude': ['Unavailable']}
        self.spec = dict(roots={s: str(self.root / s) for s in ('source', 'target')},
                         states=[dict(state='home', fixtureId='home', unit='page', kind='page')],
                         normalization=dict(cropTo='none'), pageChecks={'home': self.rules})
        for end in self.spec['roots']:
            (self.root / end).mkdir()
            self.draw(end)

    def draw(self, end, mode='text', channel='ocr'):
        folder = self.root / end
        png = folder / 'home.png'
        im = Image.new('RGB', (300, 500), 'white')
        draw = ImageDraw.Draw(im)
        if mode == 'text':
            draw.rectangle((35, 345, 264, 395), fill='navy')
        lines = []
        for i, text in enumerate(['Overview', 'Continue']):
            y = 160 + i*100
            if mode == 'skeleton':
                draw.rectangle((30, y, 160, y + 15), fill='gray')
            elif mode != 'blank':
                draw.text((30, y), text, font=ImageFont.load_default(), fill='black')
            lines.append(dict(text=text, bounds=[.1, y/500, .45, .05]))
        im.save(png, compress_level=0)
        if channel == 'ocr':
            png.with_suffix('.ocr.json').write_text(json.dumps(dict(
                state='home', end=end, sha256=sha(png), lines=lines)))
        else:
            png.with_suffix('.ocr.json').unlink(missing_ok=True)
            tree = png.with_suffix('.dom.json')
            tree.write_text(json.dumps(dict(stateId='home', viewport=[300, 500], nodes=lines)))
            png.with_suffix('.capture.json').write_text(json.dumps(dict(
                state='home', end=end, status='OBSERVED', screenshot=dict(sha256=sha(png)),
                dom=dict(sha256=sha(tree)))))

    def row(self):
        return cg.gate(self.spec)['rows'][0]

    def test_frozen_screenshot_and_after_need_distinct_visible_dom_evidence(self):
        self.draw('source', channel='dom')
        root = self.root / 'source'
        img = root / 'home.png'
        after = root / 'home#after.png'
        after.write_bytes(img.read_bytes())
        dom = root / 'home.dom.json'
        tree = json.loads(dom.read_text())
        next_dom = root / 'home#after.dom.json'
        next_dom.write_text(json.dumps(dict(tree, stateId='home#after')))
        rec = root / 'home.capture.json'
        data = dict(state='home', side='source', status='OBSERVED',
                    handoffDigests=dict(screenshot=sha(img), dom=sha(dom), after=sha(after), afterDom=sha(next_dom)))
        rec.write_text(json.dumps(data))

        def measure(path):
            return page_evidence.check(path, path.stem, 'source', self.rules, bound=True)['status']

        self.assertEqual(measure(img), 'VERIFIED')
        self.assertEqual(measure(after), 'VERIFIED')
        data['handoffDigests']['afterDom'] = sha(dom)
        rec.write_text(json.dumps(data))
        self.assertEqual(measure(after), 'UNVERIFIED')
        self.assertEqual(measure(img), 'VERIFIED')
        data['side'] = 'target'
        rec.write_text(json.dumps(data))
        self.assertEqual(measure(img), 'UNVERIFIED')

    def test_bound_aliases_require_one_unambiguous_identity(self):
        self.draw('source', channel='dom')
        png = self.root / 'source/home.png'
        path = png.with_suffix('.capture.json')
        original = json.loads(path.read_text())
        alt = dict(original, side=original.pop('end'), stateId=original.pop('state'))
        for fields, status in ((original, 'UNVERIFIED'), (alt, 'VERIFIED'),
                               (dict(alt, end='source', state='home'), 'VERIFIED'),
                               (dict(alt, end='target'), 'UNVERIFIED'),
                               (dict(alt, state='other'), 'UNVERIFIED')):
            path.write_text(json.dumps(fields))
            self.assertEqual(page_evidence.check(png, 'home', 'source', self.rules, bound=True)['status'], status)

    def test_symmetric_recovery_and_legacy_default(self):
        self.draw('source', channel='dom')
        r = self.row()
        self.assertEqual(r['verdict'], 'COMPARABLE', r)
        self.assertEqual(r['disclosures']['pageStatus'], 'LOW_INFO_VERIFIED')
        self.assertEqual(r['source']['pageCheck']['channel'], 'dom')
        del self.spec['pageChecks']
        self.assertEqual(self.row()['verdict'], 'N/A')

    def test_empty_placeholder_wrong_state_missing_and_stale(self):
        for mode in ['blank', 'skeleton']:
            self.draw('target', mode)
            self.assertEqual(self.row()['verdict'], 'N/A', mode)
        self.draw('target')
        file = self.root / 'target/home.ocr.json'
        original = file.read_text()
        for old, new in [('Overview', 'Settings'), ('Continue', 'Unavailable'), ('"home"', '"else"'),
                         ('"target"', '"source"'), ('"sha256": "', '"sha256": "oops')]:
            file.write_text(original.replace(old, new))
            self.assertEqual(self.row()['verdict'], 'N/A', new)
        file.unlink()
        self.assertEqual(self.row()['verdict'], 'N/A')
        (self.root / 'target/home.png').unlink()
        self.assertIn('TARGET_MISSING', [r['code'] for r in self.row()['reasons']])

    def test_exclusions_and_independent_gates(self):
        self.rules['exclude'] = ['Continue']
        self.assertIn('TARGET_WRONG_STATE', [r['code'] for r in self.row()['reasons']])
        self.rules['exclude'] = []
        path = self.root / 'source/manifest.json'
        path.write_text(json.dumps(dict(rows=[dict(fixtureId='home', stable=False)])))
        self.spec['captureManifests'] = {'source': str(path)}
        self.assertIn('SOURCE_UNSTABLE', [r['code'] for r in self.row()['reasons']])

    def test_marker_normalization_and_guards(self):
        file = self.root / 'source/home.ocr.json'
        file.write_text(file.read_text().replace('Overview', '• OVERVIEW'))
        self.assertEqual(self.row()['verdict'], 'COMPARABLE')
        self.rules['anchors'] = ['Overview', 'overview']
        with self.assertRaises(ValueError):
            self.row()
        self.spec['states'][0]['unit'] = 'component'
        with self.assertRaises(ValueError):
            self.row()

    def test_rich_wrong_page_and_independent_constraints(self):
        for end in self.spec['roots']:
            path = self.root / end / 'home.png'
            with Image.open(path) as original:
                image = original.resize((360, 600), Image.Resampling.NEAREST if hasattr(Image, 'Resampling') else Image.NEAREST)
            colors = Image.new('RGB', (100, 50))
            colors.putdata([(i % 256, i // 256, 100) for i in range(5000)])
            image.paste(colors, (25, 30))
            image.save(path, compress_level=0)
            record = json.loads(path.with_suffix('.ocr.json').read_text())
            record['sha256'] = sha(path)
            path.with_suffix('.ocr.json').write_text(json.dumps(record))
        self.assertEqual(self.row()['disclosures']['pageStatus'], 'VERIFIED')
        self.spec['animationSync'] = {'fixtures': ['home']}
        self.assertIn('ANIMATION_UNSYNCED', [r['code'] for r in self.row()['reasons']])
        del self.spec['animationSync']
        self.rules['anchors'][1] = 'Different'
        self.assertIn('SOURCE_WRONG_STATE', [r['code'] for r in self.row()['reasons']])
        self.draw('source')
        self.assertIn('SIZE_MISMATCH', [r['code'] for r in self.row()['reasons']])

    def test_rejects_stale_dom_rule_and_missing_gate(self):
        self.draw('source', channel='dom')
        cfg = dict(comparabilityGate=self.spec)
        row = self.row()
        self.assertEqual(page_evidence.diagnostics([row])['lowInfoVerified'], ['home'])
        with self.assertRaises(ValueError):
            page_evidence.verify_inputs(cfg, {}, self.spec['roots'])
        self.rules['exclude'].append('other')
        with self.assertRaises(ValueError):
            page_evidence.verify_inputs(cfg, {'home': row}, self.spec['roots'])
        tree = self.root / 'source/home.dom.json'
        tree.write_text(tree.read_text() + ' ')
        self.assertIn('SOURCE_UNVERIFIED', [r['code'] for r in self.row()['reasons']])

    def test_scoring_consumes_verified_gate_only(self):
        cfg = dict(run=dict(id='test', outputRoot=str(self.root), denominatorLabel='one page'),
                   dataContract=dict(mockSet=str(self.root)), comparabilityGate=self.spec,
                   stateMatrix=self.spec['states'], normalization=dict(cropTo='none',thr_lpips=.1,psnrRef=40,mseRef=6500))
        # All receipts live next to outputRoot.
        out = self.root / 'ends'
        out.mkdir()
        for e in self.spec['roots']:
            (self.root / e).rename(out / e)
            self.spec['roots'][e] = str(out / e)
        cfg['run']['outputRoot'] = str(out)
        (self.root/'manifest.json').write_text(json.dumps(dict(fixtures=[dict(id='home', unit='page')])))
        path = self.root/'config.json'
        path.write_text(json.dumps(cfg))
        (self.root/'receipts').mkdir()
        (self.root/'receipts/comparability-gate.json').write_text(json.dumps(cg.gate(self.spec)))
        ui_scores.run(str(path), no_lpips=True)
        result = json.loads((out/'metrics/ui-scores.json').read_text())
        self.assertEqual(result['summary']['scored'], 1)
        self.assertEqual(result['page']['status'], 'SCORED')
        (out/'target/home.png').write_bytes(b'broken')
        with self.assertRaises((ValueError, SystemExit)):
            ui_scores.run(str(path), no_lpips=True)

    def test_suggest_anchors_returns_common_visible_and_filters_short(self):
        self.draw('source', channel='dom')
        res = page_evidence.suggest_anchors(
            self.root / 'source/home.png', self.root / 'target/home.png', 'home')
        self.assertEqual(res['channels'], {'source': 'dom', 'target': 'ocr'})
        self.assertEqual(set(res['commonVisible']), {'Overview', 'Continue'})
        self.assertEqual(len(res['suggestedAnchors']), 2)
        res_strict = page_evidence.suggest_anchors(
            self.root / 'source/home.png', self.root / 'target/home.png', 'home', min_len=9)
        self.assertEqual(res_strict['commonVisible'], [])


if __name__ == '__main__':
    unittest.main()
