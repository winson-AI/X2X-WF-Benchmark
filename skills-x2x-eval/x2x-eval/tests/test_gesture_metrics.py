import sys
import unittest
from pathlib import Path

import numpy as np

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'scripts'))
import gesture_metrics as g
import video_metrics as video


class GestureTest(unittest.TestCase):
    def test_roundtrip_and_static_peer(self):
        a = np.zeros((36, 64, 64), dtype=np.uint8)
        a[9:25, 10:38, 10:38] = 255
        b = np.zeros_like(a)
        events = [dict(startMs=t, endMs=t+300, action='swipe') for t in (500, 1800)]
        both = g.compare(a, a, events, events)
        self.assertEqual(both['bothChanged'], 2)
        self.assertEqual(both['settledSsimMean'], 1)
        self.assertEqual(both['motionDeltaMeanMs'], 0)
        self.assertEqual(g.compare(a, b, events, events)['steps'][1]['effect'], 'SOURCE_ONLY')
        self.assertEqual(g.compare(b, a, events, events)['steps'][0]['effect'], 'TARGET_ONLY')
        self.assertEqual(g.compare(b, b, events, events)['steps'][0]['effect'], 'NEITHER_CHANGED')
        with self.assertRaisesRegex(ValueError, 'INCOMPLETE'):
            g.compare(a[:20], a, events, events)
        with self.assertRaisesRegex(ValueError, 'MISSING'):
            g.compare(a, a, events, [])

    def test_title_sequence_keeps_unreadable_steps_unscored(self):
        titles = g.summarize_titles(dict(source=['A','B','C','A'], target=['a','C',None,'A']), [0,0,1,1])
        self.assertEqual(titles['steps'], [False, None, True])
        self.assertEqual((titles['matched'], titles['measured']), (1, 2))

    def test_keyframe_shift_is_bounded(self):
        self.assertEqual(video.pair_ssim([(0,'a')], [(10,'b')], max_shift=3), [])
