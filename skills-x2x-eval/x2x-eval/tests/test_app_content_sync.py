"""Cross-channel capture geometry, provenance, and transaction boundaries."""
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch

from PIL import Image

SCRIPTS = Path(__file__).resolve().parents[1] / 'scripts'
sys.path.insert(0, str(SCRIPTS))
import dom_adapter
import geometry_contract as geometry
import live_capture_batch
import live_capture_lib
import sync_app_content as sync


class AppContentSyncTest(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name).resolve()
        self.end = self.root / 'source'
        self.end.mkdir()
        self.png = self.end / 'panel.png'
        self.dom = self.end / 'panel.dom.json'
        self.receipt = self.end / 'panel.capture.json'
        self.raw = Image.new('RGB', (100, 200), 'navy')
        self.raw.putpixel((10, 40), (255, 0, 0))
        self.raw.save(self.png)

    def test_frozen_dom_projection_preserves_content_and_ignores_system_nodes(self):
        for state in ('panel', 'panel#after'):
            xml = self.end / (state + '.xml')
            xml.write_text('<hierarchy><node bounds="[10,40][90,120]" class="Button"/>'
                           '<node bounds="[0,0][100,24]" class="View"/></hierarchy>')
            dom = dom_adapter.from_uiautomator(xml, state, (100, 200), 'device')
            (self.end / (state + '.dom.json')).write_text(json.dumps(dom))
            self.raw.save(self.end / (state + '.png'))
        d4 = self.root / 'interaction' / 'panel'
        d4.mkdir(parents=True)
        for suffix in ('before_a', 'before_b', 'after_a', 'after_b', 'after_e0'):
            self.raw.save(d4 / f'source-{suffix}.png')
        self.raw.save(d4 / 'target-before_a.png')
        manifest = self.end / 'capture-manifest.json'
        manifest.write_text(json.dumps({'rows': [{'fixtureId': 'panel', 'size': '100x200',
            'subjectBox': {'x': 10, 'y': 40, 'w': 80, 'h': 80}, 'contentBand': [24, 184]}]}))
        sync.sync_state(self.end, 'panel', status_bar_px=24, nav_bar_px=16)
        result = sync.verify_state(self.end, 'panel')
        self.assertTrue(result['ok'], result)
        row = json.loads(manifest.read_text())['rows'][0]
        self.assertEqual(row['size'], '100x160')
        self.assertEqual(row['subjectBox']['y'], 16)
        for path in self.end.glob('*.dom.json'):
            doc = dom_adapter.load_dom(path)
            self.assertEqual(doc['viewport'], [100, 160])
            self.assertEqual(doc['coordinateSpace'], 'app-content')
            self.assertEqual(doc['nodeCount'], 1)
            for actual, expected in zip(doc['nodes'][0]['bounds'], (.1, .1, .8, .5)):
                self.assertAlmostEqual(actual, expected)
        for path in d4.glob('source-*.png'):
            with Image.open(path) as im:
                self.assertEqual(im.size, (100, 160))
                self.assertEqual(im.getpixel((10, 16)), (255, 0, 0))
        self.assertEqual(geometry.verify_png(d4 / 'target-before_a.png'), [100, 200])
        (d4 / 'source-after_e0.png').unlink()
        self.assertFalse(sync.verify_state(self.end, 'panel')['ok'])

    def test_nested_hook_geometry_must_match_and_follow_derivation(self):
        cs = geometry.capture_space([100, 200], [10, 30, 80, 150], pre_cropped=False)
        for conflict in (dict(cs, contentBounds=[11,30,80,150]),
                         dict(cs, captures=dict(screenshot='0' * 64))):
            self.receipt.write_text(json.dumps(dict(captureSpace=cs, evidence=dict(captureSpace=conflict))))
            with self.assertRaises(ValueError):
                sync.sync_state(self.end, 'panel')
        self.receipt.write_text(json.dumps(dict(captureSpace=cs, evidence=dict(captureSpace=cs))))
        sync.sync_state(self.end, 'panel')
        self.assertTrue(sync.verify_state(self.end, 'panel')['ok'])
        data = json.loads(self.receipt.read_text())
        self.assertEqual(data['evidence']['rawCaptureSpace'], cs)
        data['evidence']['captureSpace'] = cs
        self.receipt.write_text(json.dumps(data))
        self.assertFalse(sync.verify_state(self.end, 'panel')['ok'])

    def test_old_raw_status_bar_change_does_not_count_as_tap_effect(self):
        d4 = self.root / 'interaction' / 'panel'
        d4.mkdir(parents=True)
        self.raw.putpixel((5, 8), (0, 255, 255))
        self.raw.save(d4 / 'source-after_e0.png')
        self.raw.save(self.end / 'panel#after.png')
        manifest = d4.parent / 'capture-manifest-source.json'
        manifest.write_text(json.dumps({'rows': [{
            'fixtureId': 'panel', 'gestures': [{'type': 'tap', 'index': 0, 'afterChangedPx': 1}],
            'interactionEffect': {'changed': True, 'data': False,
                                  'pixel': {'maeMin': .25, 'diffRatioMin': .005}}}]}))
        sync.sync_state(self.end, 'panel', status_bar_px=24)
        row = json.loads(manifest.read_text())['rows'][0]
        self.assertFalse(row['interactionEffect']['changed'])
        self.assertEqual(row['interactionEffect']['pixel']['maeMin'], .25)
        self.assertEqual(row['gestures'][0]['afterChangedPx'], 0)
        self.assertTrue(sync.verify_state(self.end, 'panel')['ok'])
        row['gestures'][0]['afterChangedPx'] = 1
        manifest.write_text(json.dumps({'rows': [row]}))
        self.assertFalse(sync.verify_state(self.end, 'panel')['ok'])

    @unittest.skipUnless(shutil.which('node'), 'requires node')
    def test_interactivity_asset_passes_explicit_space_to_real_parser(self):
        asset = SCRIPTS.parent / 'assets' / 'interactivity_receipt.js'
        probe = asset.read_text() + """
        emitInteractivityReceipt('panel', {
            root: {}, viewport: [25, 40], rotation: 90, coordinateSpace: 'logical',
            captureSpace: {mode: 'app-content', preCropped: false, rawViewport: [100, 200],
                           contentBounds: [10, 24, 80, 160]}, handlers: () => ['tap'],
            children: () => [], rect: () => ({x: 5, y: 10, width: 10, height: 20}), send: console.log
        })
        """
        log = subprocess.check_output(['node', '-e', probe], text=True)
        receipt, err = dom_adapter.receipt_from_log(log, 'panel')
        self.assertIsNone(err)
        rect = receipt['elements'][0]['rect']
        self.assertEqual(rect, [5, 10, 10, 20])
        self.assertEqual(dom_adapter.receipt_rect(receipt, rect, [100, 200]), [30, 56, 40, 64])

    def test_nonzero_origin_pixel_xywh_and_crop_tamper(self):
        self.dom.write_text(json.dumps(dict(viewport=[100, 200], rectFormat='xywh', unit='px',
                                           nodes=[{'bounds': [10, 40, 80, 80]}])))
        sync.sync_state(self.end, 'panel', [15, 24, 80, 160])
        self.assertEqual(json.loads(self.dom.read_text())['nodes'][0]['bounds'], [0, 16, 75, 80])
        self.assertTrue(sync.verify_state(self.end, 'panel')['ok'])
        receipt = json.loads(self.receipt.read_text())
        receipt['captureSpace']['contentBounds'][0] = 6
        self.receipt.write_text(json.dumps(receipt))
        self.assertFalse(sync.verify_state(self.end, 'panel')['ok'])

    def test_dom_or_after_failure_does_not_publish_partial_crops(self):
        original = self.png.read_bytes()
        self.dom.write_text('{bad')
        with self.assertRaises(ValueError):
            sync.sync_state(self.end, 'panel', status_bar_px=24)
        self.dom.unlink()
        Image.new('RGB', (100, 192)).save(self.end / 'panel#after.png')
        with self.assertRaisesRegex(ValueError, 'full-size raw PNG'):
            sync.sync_state(self.end, 'panel', status_bar_px=24)
        self.assertEqual(self.png.read_bytes(), original)
        self.assertFalse(self.receipt.exists())

    def test_publish_failure_rolls_back_all_channels(self):
        original = self.png.read_bytes()
        replace = os.replace

        def fail_receipt(src, dest):
            if dest == self.receipt:
                raise OSError('no space')
            replace(src, dest)

        with patch('sync_app_content.os.replace', side_effect=fail_receipt):
            with self.assertRaisesRegex(OSError, 'no space'):
                sync.sync_state(self.end, 'panel', status_bar_px=23)
        self.assertEqual(self.png.read_bytes(), original)
        self.assertFalse(self.receipt.exists())

    def test_geometry_digest_and_unit_contradictions_rejected(self):
        space = geometry.capture_space([100, 200], [10, 15, 80, 160], pre_cropped=False)
        self.receipt.write_text(json.dumps({'captureSpace': space}))
        with self.assertRaisesRegex(ValueError, 'contentBounds'):
            sync.sync_state(self.end, 'panel', [10, 24, 80, 160])
        self.receipt.write_text(json.dumps({'screenshot': {'sha256': '0'*64}}))
        with self.assertRaisesRegex(ValueError, 'sha256'):
            sync.sync_state(self.end, 'panel', status_bar_px=24)
        self.receipt.unlink()
        self.dom.write_text(json.dumps({'unit': 'ratio', 'nodes': [{'bounds': [1, 2, 3, 4]}]}))
        with self.assertRaises(ValueError):
            sync.sync_state(self.end, 'panel', status_bar_px=24)
        self.assertEqual(geometry.verify_png(self.png), [100, 200])

    @unittest.skipUnless(shutil.which('ffmpeg') and shutil.which('ffprobe'), 'requires ffmpeg')
    def test_raw_video_preserved_and_bound_to_content_projection(self):
        path = self.end / 'panel.mp4'
        subprocess.run(['ffmpeg', '-loglevel', 'error', '-f', 'lavfi', '-i',
                        'color=size=100x200:duration=1', str(path)], check=True)
        original = path.read_bytes()
        sync.sync_state(self.end, 'panel', status_bar_px=24)
        self.assertEqual(path.read_bytes(), original)
        self.assertTrue(sync.verify_state(self.end, 'panel')['ok'])
        receipt = json.loads(self.receipt.read_text())
        self.assertFalse(receipt['videoCaptureSpace']['preCropped'])
        self.assertEqual(receipt['videoCaptureSpace']['contentBounds'], [0, 24, 100, 176])
        path.write_bytes(original + b'changed')
        self.assertFalse(sync.verify_state(self.end, 'panel')['ok'])

    def test_content_rotation_and_placement_agree_for_dom_and_tap(self):
        screen = [1080, 2400]
        space = geometry.capture_space(screen, [0, 96, 1080, 2304], pre_cropped=False)
        path = self.end / 'panel.interactivity.json'
        for rotation in (0, 90, 180, 270):
            rect = [40, 90, 20, 20]
            meta = dict(viewport=[360, 768], captureSpace=space, coordinateSpace='logical', rotation=rotation)
            path.write_text(json.dumps(dict(meta, elements=[{'rect': rect}])))
            item = live_capture_lib.clickable_inventory_from_receipt(path, screen)[0]
            tree = dict(meta, nodes=[dict(id='probe', rect={'x': 40, 'y': 90, 'width': 20, 'height': 20})])
            self.dom.write_text(json.dumps(tree))
            doc = dom_adapter.from_runtime_tree(self.dom, 'panel', screen, 'probe')
            x, y, w, h = doc['nodes'][0]['bounds']
            self.assertAlmostEqual((x+w/2)*1080, item['center'][0], delta=1)
            self.assertAlmostEqual((y+h/2)*2400, item['center'][1], delta=1)
            if rotation == 0:
                self.assertEqual(item['center'], [150, 396])
        path.write_text(json.dumps(dict(meta, elements=[{'rect': [900, 80, 20, 20]}])))
        with self.assertRaisesRegex(ValueError, 'outside'):
            live_capture_lib.clickable_inventory_from_receipt(path, screen)

    def test_probe_and_frozen_tree_reject_mixed_geometry(self):
        for space, unit in [('raw-screen','dp'), ('app-content','ratio'), ('normalized','px'), ('logical','px')]:
            with self.assertRaisesRegex(ValueError, 'unit'):
                dom_adapter.receipt_rect(dict(coordinateSpace=space, unit=unit, viewport=[50,100]),
                                         [0,0,1,1], [100,200])
        node = dict(rect=dict(left=10, top=25, right=30, bottom=45), rectFormat='ltrb', boundsUnit='dp')
        self.dom.write_text(json.dumps(dict(viewport=[50,100], coordinateSpace='logical', nodes=[node])))
        doc = dom_adapter.from_runtime_tree(self.dom, 'panel', [100,200], 'runtime')
        self.assertEqual(doc['nodes'][0]['bounds'], [.2,.25,.4,.2])
        for key, value in [('rectFormat','ltrb'), ('boundsUnit','px'), ('coordinateSpace','app-content')]:
            item = dict(doc['nodes'][0], **{key:value})
            self.dom.write_text(json.dumps(dict(doc, nodes=[item])))
            with self.assertRaisesRegex(ValueError, 'node geometry'):
                dom_adapter.load_dom(self.dom)

    def test_receipt_units_are_not_inferred_from_coordinate_values(self):
        rect = [0, 0, 1, 1]
        self.assertEqual(dom_adapter.receipt_rect({'coordinateSpace': 'normalized'}, rect, [100, 200]),
                         [0, 0, 100, 200])
        self.assertEqual(dom_adapter.receipt_rect({'coordinateSpace': 'device-px'}, rect, [100, 200]), rect)
        with self.assertRaisesRegex(ValueError, 'viewport'):
            dom_adapter.receipt_rect({}, rect, [100, 200])

    def test_repeated_probe_never_combines_old_and_new_fragments(self):
        def part(i, value, **fields):
            row = dict(stateId='panel', elements=[value], **fields)
            return f'[INTERACTIVITY_RECEIPT {i}/2] ' + json.dumps(row)
        complete = [part(1, 'a'), part(2, 'b')]
        for pieces in (complete+[part(1,'new')], [part(1,'a'),part(3,'b')],
                       [part(1,'a', unit='px'),part(2,'b', unit='dp')]):
            doc, error = dom_adapter.receipt_from_log('\n'.join(pieces), 'panel')
            self.assertIsNone(doc)
            self.assertTrue(error)
        latest = '[INTERACTIVITY_RECEIPT] ' + json.dumps(dict(stateId='panel', elements=['new']))
        doc, error = dom_adapter.receipt_from_log('\n'.join(complete+[latest]), 'panel')
        self.assertIsNone(error)
        self.assertEqual(doc['elements'], ['new'])

    def test_project_then_merge_keeps_node_units_identity_and_viewport(self):
        cs = geometry.capture_space([100,200], [10,30,80,160], pre_cropped=False)
        node = dict(bounds=[.2,.2,.2,.1], role='button', text='Pay', coordinateSpace='raw-screen')
        tree = dict(version=1, stateId='panel', viewport=[100,200], unit='ratio',
                    coordinateSpace='raw-screen', capabilities={}, nodes=[node])
        self.dom.write_text(json.dumps(dict(tree,nodes=[dict(node,boundsUnit='px')])))
        with self.assertRaisesRegex(ValueError, 'node geometry'):
            sync.sync_state(self.end, 'panel', cs['contentBounds'])
        self.dom.write_text(json.dumps(tree))
        sync.sync_state(self.end, 'panel', cs['contentBounds'])
        local = dom_adapter.load_dom(self.dom)
        self.assertEqual(local['nodes'][0]['coordinateSpace'], 'app-content')
        receipt = dict(stateId='panel', coordinateSpace='raw-screen', captureSpace=cs,
                       elements=[dict(rect=[20,40,20,20],handler='tap')])
        self.assertEqual(dom_adapter.merge_interactivity_receipt(local, receipt), (1,0))
        probe = self.end/'panel.interactivity.json'
        probe.write_text(json.dumps(receipt))
        with self.assertRaisesRegex(ValueError, 'requested state'):
            live_capture_lib.clickable_inventory_from_receipt(probe, [100,200], state='other')
        with self.assertRaisesRegex(ValueError, 'another state'):
            dom_adapter.merge_interactivity_receipt(local, dict(receipt,stateId='stale'))

    def test_bound_capture_hashes_stats_and_raw_space_survive_derivation(self):
        cs = geometry.capture_space([100,200], [10,30,80,160], pre_cropped=False)
        self.raw.paste('black',(0,0,100,200))
        self.raw.paste('white',(0,0,100,30))
        self.raw.save(self.png)
        before = sync._sha256(self.png)
        self.receipt.write_text(json.dumps(dict(captureSpace=cs,captures={'screenshot':'0'*64})))
        with self.assertRaisesRegex(ValueError, 'digest mismatch'):
            sync.sync_state(self.end, 'panel')
        self.receipt.write_text(json.dumps(dict(captureSpace=cs,captures={'screenshot':before})))
        manifest = self.end/'capture-manifest.json'
        manifest.write_text(json.dumps([dict(state='panel', colors=2,std=90,nonBlank=True)]))
        sync.sync_state(self.end, 'panel')
        self.assertTrue(sync.verify_state(self.end,'panel')['ok'])
        doc = json.loads(self.receipt.read_text())
        self.assertEqual(doc['rawCaptures']['screenshot'], before)
        self.assertEqual(doc['captures']['screenshot'], sync._sha256(self.png))
        row = json.loads(manifest.read_text())[0]
        self.assertEqual((row['colors'],row['std'],row['nonBlank']), (1,0,False))
        doc['rawCaptureSpace']['contentBounds'][0] = 5
        self.receipt.write_text(json.dumps(doc))
        self.assertFalse(sync.verify_state(self.end,'panel')['ok'])

    def test_boolean_history_cannot_supply_event_names_but_keeps_tap_evidence(self):
        import metrics_behavioral
        outcomes = [{'index': 0, 'eventTriggered': True, 'afterChangedPx': 64}]
        ends, gestures = {}, {}
        for end in ('source', 'target'):
            folder = self.root / end
            folder.mkdir(exist_ok=True)
            ends[end] = str(folder)
            gestures[end] = {'panel': outcomes}
            (folder / 'panel.dom.json').write_text(json.dumps({
                'nodes': [{'clickable': True, 'bounds': [.1, .1, .5, .2], 'text': 'A'}]}))
        for source in (True, ['submit']):
            events = {'source': {'panel': source}, 'target': {'panel': True}}
            row = metrics_behavioral._interaction_row('panel', events, gestures, str(self.root), ends)
            self.assertIsNone(row['uiTestMigration'])
            self.assertIn('EVENT_NAMES_UNAVAILABLE', row['uiTestMigrationNA'])
            self.assertEqual(row['interactiveElements']['usableRate'], 1.0)

    def test_event_occurrences_preserve_order_and_duplicates(self):
        events = ['B', 'A', 'A', 'C'] * 3
        text = '\n'.join(json.dumps({'eventTriggered': e}) for e in events)
        row = live_capture_batch.parse_receipts(text, live_capture_lib.DEFAULTS)
        self.assertEqual(row['eventsTriggered'], events)
        self.assertEqual(row['eventTriggeredCount'], len(events))
        mixed = '\n'.join(json.dumps(dict(eventTriggered=e)) for e in (False, None, '', True, 'save'))
        mixed += '\n' + json.dumps(dict(eventTriggeredCount=42))
        row = live_capture_batch.parse_receipts(mixed, live_capture_lib.DEFAULTS)
        self.assertEqual(row['eventTriggeredCount'], 2)
        self.assertEqual(row['eventsTriggered'], ['save'])


if __name__ == '__main__':
    unittest.main()
