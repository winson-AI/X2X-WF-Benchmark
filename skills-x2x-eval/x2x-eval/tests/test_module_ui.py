import sys
from pathlib import Path
import unittest
sys.path.insert(0,str(Path(__file__).resolve().parents[1]/'scripts'))
import module_ui


class ModuleScoreTest(unittest.TestCase):
    def setUp(self):
        self.cfg = dict(moduleUi=dict(weights=dict(static=.6,dynamic=.4),interactivePages=['a','b']),
                        stateMatrix=[dict(state=k,unit='page',interactions=['event'] if k!='c' else [])
                                     for k in 'abc'])
        self.rows = [dict(state=k,S_pixel=v,status='SCORED',
                          video=dict(state=k+'-motion', scoringVersion='video-v2', videoComposite=w,evidence={'test':1},
                                     gestures=dict(planned=n)))
                     for k,v,w,n in [('a', .8, .4,10), ('b',.6,.8,1)]]
        self.rows.append(dict(state='c', status='N/A', S_pixel=None))

    def test_equal_page_weight_and_partial_label(self):
        s = module_ui.score(self.rows,self.cfg)
        self.assertEqual(s['score'], .66)
        self.assertEqual(s['status'],'PARTIAL')
        self.assertEqual(s['static']['missing'],['c'])
        self.rows[-1].update(status='SCORED',S_pixel=.7)
        self.assertEqual(module_ui.score(self.rows,self.cfg)['status'],'COMPLETE')

    def test_no_imputation_or_reweighting(self):
        self.rows[0]['video']['videoComposite']=0.0
        self.assertEqual(module_ui.score(self.rows,self.cfg)['score'],.58)
        self.rows[0]['video']['na']='NO_OBSERVABLE_PAGE_CHANGE'
        self.assertIsNone(module_ui.score(self.rows,self.cfg)['score'])
        self.rows[0].pop('video')
        self.assertIsNone(module_ui.score(self.rows,self.cfg)['score'])

    def test_denominator_and_weights(self):
        with self.assertRaises(ValueError):
            module_ui.score(self.rows[:-1],self.cfg)
        self.cfg['moduleUi']['weights']['dynamic']=.3
        with self.assertRaises(ValueError):
            module_ui.score(self.rows,self.cfg)

    def test_no_duplicate_clip(self):
        self.rows[1]['video']=self.rows[0]['video']
        with self.assertRaises(ValueError):
            module_ui.score(self.rows,self.cfg)

    def test_rejected_reference_keeps_denominator_and_version(self):
        self.rows[0]['video']['na'] = 'SOURCE_PAGE_MISSED'
        result = module_ui.score(self.rows, self.cfg)
        self.assertEqual(result['dynamic']['missingReasons'], {'a': 'SOURCE_PAGE_MISSED'})
        self.assertEqual(result['dynamic']['total'], 2)
        self.assertIsNone(result['score'])
        self.rows[1]['video']['scoringVersion'] = 'video-v1'
        with self.assertRaises(ValueError):
            module_ui.score(self.rows, self.cfg)
