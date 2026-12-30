"""Offline source replay checks stay separate from formal migration decisions."""
from pathlib import Path
import sys
import tempfile
import unittest

from PIL import Image

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "x2x-migration/x2x-migration-orchestrator/scripts"))
import geometry_contract as geometry
import governance as gov
import source_stability
from test_detached import put


class SourceStabilityTest(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)
        (self.root / 'build').write_bytes(b'app')

    def sample(self, tag, *, bar=0, body=0, text='ready', run=None):
        def ref(name):
            return dict(path=name, sha256=gov.sha(self.root / name))

        image = Image.new('RGB', (64, 80))
        image.putpixel((1, 0), (bar, 0, 0))
        image.putpixel((1, 40), (0, body, 0))
        image.save(self.root / (tag + '.png'))
        shot, build = ref(tag + '.png'), ref('build')
        captures = dict(screenshot=shot['sha256'])
        space = geometry.capture_space([64, 80], [0, 8, 64, 72], pre_cropped=False, status_bar_px=8)
        data = dict(caseId='screen', side='source', runId=run or tag, verificationId=tag,
                    captures=captures, inputSha256=gov.digest(text), buildSha256=build['sha256'],
                    device="test-device", installedSha256=build['sha256'])
        put(self.root / (tag + '.receipt'), data)
        row = dict(data, build=build, consumedInput=text, screenshot=shot,
                   executionReceipt=ref(tag + '.receipt'), stable=True, viewport=[64, 72],
                   captureSpace=dict(space, source='runtime-window', stable=True, captures=captures))
        put(self.root / tag, dict(screen=dict(source=row)))
        return tag

    def test_measured_strip_is_not_application_drift(self):
        first = self.sample('one')
        report = source_stability.inspect(self.root, [first, self.sample('two', bar=1)])
        self.assertEqual(report['status'], 'STABLE')
        self.assertEqual(report['rawOnly'], [dict(caseId='screen', channel='screenshot')])
        report = source_stability.inspect(self.root, [first, 'two', self.sample('three', body=1)])
        self.assertEqual(report['status'], 'REVIEW')
        self.assertEqual(report['changed'], [dict(caseId='screen', channel='screenshot')])
        self.assertEqual(report['rawOnly'], [])

    def test_mismatched_identity_and_missing_samples_block(self):
        a = self.sample('one')
        for paths in ([a], [a, self.sample('two', run=a)], [a, self.sample('three', text='other')]):
            with self.assertRaises(ValueError):
                source_stability.inspect(self.root, paths)
        b = self.sample('four')
        (self.root / 'four.png').write_bytes(b'invalid')
        with self.assertRaises(ValueError):
            source_stability.inspect(self.root, [a, b])

    def test_missing_deployment_is_not_a_stable_baseline(self):
        a, b = self.sample('one'), self.sample('two')
        doc = gov.read(self.root / b)
        receipt = gov.read(self.root / 'two.receipt')
        del receipt['installedSha256']
        put(self.root / 'two.receipt', receipt)
        doc['screen']['source']['executionReceipt']['sha256'] = gov.sha(self.root / 'two.receipt')
        put(self.root / b, doc)
        with self.assertRaisesRegex(ValueError, "installed build mismatch"):
            source_stability.inspect(self.root, [a, b])

    def test_wrong_geometry_and_mixed_build_block(self):
        a, b = self.sample('one'), self.sample('two')
        doc = gov.read(self.root / b)
        doc['screen']['source']['captureSpace']['statusBarPx'] = 12
        put(self.root / b, doc)
        with self.assertRaises(ValueError):
            source_stability.inspect(self.root, [a, b])
        (self.root / 'build').write_bytes(b'other')
        with self.assertRaises(ValueError):
            source_stability.inspect(self.root, [a, self.sample('three')])
