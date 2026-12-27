import json
import os
import sys
import tempfile
import unittest

from PIL import Image

SCRIPTS = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), 'scripts')
if SCRIPTS not in sys.path:
    sys.path.insert(0, SCRIPTS)

import comparability_gate
import handoff_contract


def _save_rich_png(path, size=(120, 240)):
    w, h = size
    Image.frombytes('RGB', (w, h), os.urandom(w * h * 3)).save(path)


class HandoffContractTests(unittest.TestCase):
    def test_valid_handoff_bridges_to_eval_config_and_gate(self):
        with tempfile.TemporaryDirectory(prefix='handoff-ok-') as tmp:
            sdir = os.path.join(tmp, 'ends', 'source')
            tdir = os.path.join(tmp, 'ends', 'target')
            os.makedirs(sdir)
            os.makedirs(tdir)
            for st in ('home', 'remote-banner'):
                _save_rich_png(os.path.join(sdir, f'{st}.png'))
                _save_rich_png(os.path.join(tdir, f'{st}.png'))

            cs = {
                'mode': 'app-content',
                'preCropped': True,
                'rawViewport': [120, 264],
                'contentBounds': [0, 24, 120, 240],
                'statusBarPx': 24,
            }
            manifest = {
                'protocol': 'x2x.handoff/v1',
                'runId': 'handoff-01',
                'ends': {
                    'source': {'root': 'ends/source', 'label': 'Android'},
                    'target': {'root': 'ends/target', 'label': 'HarmonyOS'},
                },
                'states': [
                    {
                        'state': 'home',
                        'unit': 'page',
                        'kind': 'page',
                        'stateBucket': 'deterministic',
                        'captureSpace': {'source': cs, 'target': cs},
                        'artifacts': {
                            'source': {'screenshot': 'home.png'},
                            'target': {'screenshot': 'home.png'},
                        },
                        'evidence': {
                            'source': {'fixtureBound': True},
                            'target': {'fixtureBound': True},
                        },
                        'actionTimeline': {
                            'mode': 'fixed-offset',
                            'seconds': 6,
                            'steps': [
                                {'index': 0, 'action': 'tap', 'atMs': 1500, 'startMs': 1505, 'endMs': 1600, 'args': [60, 120]},
                                {'index': 1, 'action': 'tap', 'atMs': 3500, 'startMs': 3505, 'endMs': 3600, 'args': [60, 120]},
                            ],
                        },
                    },
                    {
                        'state': 'remote-banner',
                        'unit': 'component',
                        'kind': 'static',
                        'stateBucket': 'remote-controlled',
                        'bucketReason': 'live backend promo slot without frozen mock',
                        'artifacts': {
                            'source': {'screenshot': 'remote-banner.png'},
                            'target': {'screenshot': 'remote-banner.png'},
                        },
                    },
                ],
            }
            val = handoff_contract.validate_handoff(manifest, base_dir=tmp)
            self.assertTrue(val['ok'], val)
            self.assertEqual(val['warnings'], [])
            self.assertEqual(val['summary']['byBucket'], {'deterministic': 1, 'remote-controlled': 1})

            cfg = handoff_contract.to_eval_config(manifest, output_root=os.path.join(tmp, 'ends'), base_dir=tmp)
            self.assertEqual(cfg['handoffProtocol'], 'x2x.handoff/v1')
            self.assertEqual(len(cfg['stateMatrix'][0]['interactions']), 2)

            gate_cfg = dict(cfg['comparabilityGate'], minColors=1000, minStd=8)
            doc = comparability_gate.gate(gate_cfg)
            by = {r['state']: r for r in doc['rows']}
            self.assertEqual(by['home']['verdict'], 'COMPARABLE')
            self.assertEqual(by['remote-banner']['verdict'], 'N/A')
            codes = {r['code'] for r in by['remote-banner']['reasons']}
            self.assertIn('REMOTE_CONTROLLED_BUCKET', codes)
            self.assertEqual(by['remote-banner']['disclosures']['stateBucket']['bucket'], 'remote-controlled')

    def test_validation_rejects_capture_space_mismatch_and_missing_bucket_reason(self):
        bad = {
            'protocol': 'x2x.handoff/v1',
            'runId': 'bad-01',
            'states': [
                {
                    'state': 's1',
                    'stateBucket': 'remote-controlled',
                    'captureSpace': {
                        'source': {'mode': 'full-screen', 'preCropped': False},
                        'target': {'mode': 'app-content', 'preCropped': True},
                    },
                    'actionTimeline': {
                        'mode': 'fixed-offset',
                        'seconds': 4,
                        'steps': [{'index': 0, 'action': 'tap', 'atMs': 3200, 'startMs': 3200, 'endMs': 3300}],
                    },
                }
            ],
        }
        val = handoff_contract.validate_handoff(bad)
        self.assertFalse(val['ok'])
        joined = '\n'.join(val['errors'])
        self.assertIn('CAPTURE_SPACE_MISMATCH', joined)
        self.assertIn('requires non-empty bucketReason', joined)
        self.assertTrue(any('tail steady window' in w for w in val['warnings']))


if __name__ == '__main__':
    unittest.main()
