#!/usr/bin/env python3
#!/usr/bin/env python3
"""x2x-eval 离线冒烟测试：合成双端截图 + 摘要，全流水线自验证。

用法（解释器需含 numpy/scipy/PIL/lpips/ocrmac）：
  python3 smoke_test.py

不依赖设备/真网：截图由 PIL 合成（文本可控），OCR 用真实 ocrmac 通道；
短视频（ffmpeg 合成，缺则跳过）与统一 DOM schema 离线合成以验证
video_metrics/dom_metrics 消费契约；指标/聚合/白名单/噪声底/功能还原度/报告
全部真实执行。产物落在系统临时目录，不污染技能目录。本文件为抽象层测试，
仅含合成数据。
"""
import json
import os
import shutil
import subprocess
import sys
import tempfile

from PIL import Image, ImageDraw, ImageFont

TMP = os.path.join(tempfile.gettempdir(), 'x2x-eval-smoke')
VENV = sys.executable          # 运行器自身解释器：需含 numpy/scipy/PIL/lpips/ocrmac
SKILL = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))  # 脚本即技能目录
W, H = 1080, 2400
FONT = ImageFont.truetype('/System/Library/Fonts/Helvetica.ttc', 96)
FONT_S = ImageFont.truetype('/System/Library/Fonts/Helvetica.ttc', 64)


def draw(path, title, sub, dy=0):
    im = Image.new('RGB', (W, H), (24, 26, 38))
    d = ImageDraw.Draw(im)
    d.text((80, 200), title, fill=(240, 240, 240), font=FONT)
    d.text((80, 400 + dy), sub, fill=(180, 220, 255), font=FONT_S)
    d.rectangle([80, 800 + dy, 1000, 1400 + dy], outline=(90, 120, 200), width=6)
    d.text((120, 850 + dy), 'Alpha Card', fill=(255, 255, 255), font=FONT_S)
    d.text((120, 1000 + dy), 'Beta Card', fill=(255, 255, 255), font=FONT_S)
    im.save(path)


def main():
    os.makedirs(TMP, exist_ok=True)
    for sub in ('source', 'target', 'pairs', 'metrics'):
        os.makedirs(f'{TMP}/{sub}', exist_ok=True)
    # 合成截图：state-a 完全一致；state-b 目标端整体下移 50px（平移差）
    draw(f'{TMP}/source/state-a.png', 'Smoke Title One', 'Subtitle alpha', 0)
    draw(f'{TMP}/target/state-a.png', 'Smoke Title One', 'Subtitle alpha', 0)
    draw(f'{TMP}/source/state-b.png', 'Smoke Title Two', 'Subtitle beta', 0)
    draw(f'{TMP}/target/state-b.png', 'Smoke Title Two', 'Subtitle beta', 50)
    # 噪声底对：合格对（完全一致的两次采集）
    draw(f'{TMP}/pairs/pair-1.a.png', 'Smoke Title One', 'Subtitle alpha', 0)
    draw(f'{TMP}/pairs/pair-1.b.png', 'Smoke Title One', 'Subtitle alpha', 0)
    draw(f'{TMP}/pairs/pair-2.a.png', 'Smoke Title Two', 'Subtitle beta', 0)
    draw(f'{TMP}/pairs/pair-2.b.png', 'Smoke Title Two', 'Subtitle beta', 0)

    # 双端 summary（回执）——规范形状为 list rows，与 C.merge_summary /
    # receipts_summary.py 产出一致；build_report/compute_metrics 经 L.load_summary
    # 亦兼容 dict-by-state。
    for end in ('source', 'target'):
        json.dump([
            {'state': 'state-a', 'boot': True, 'hits': 5, 'misses': 1,
             'hitIds': ['r1', 'r2', 'r3', 'r4', 'r5'], 'missIds': ['r9'],
             'tabs': [{'label': 'Alpha', 'ok': True}]},
            {'state': 'state-b', 'boot': True, 'hits': 5, 'misses': 1,
             'hitIds': ['r1', 'r2', 'r3', 'r4', 'r5'], 'missIds': ['r9'],
             'tabs': [{'label': 'Alpha', 'ok': True}, {'label': 'Beta', 'ok': False}]},
        ], open(f'{TMP}/{end}/summary.json', 'w'))

    # 多通道冻结产物（离线合成）：短视频 + 统一 DOM schema，验证
    # video_metrics/dom_metrics 消费契约（不依赖设备/真网；与真实采集同 schema）。
    sys.path.insert(0, os.path.join(SKILL, 'scripts'))
    import eval_lib as L
    ffmpeg = L.find_bin('ffmpeg')
    for end in ('source', 'target'):
        is_source = end == 'source'
        for st in ('state-a', 'state-b'):
            dom = {
                'version': 1, 'stateId': st, 'engine': end,
                'format': 'uiautomator' if is_source else 'runtime-tree',
                'capabilities': {'text': is_source, 'role': True,
                                 'clickable': is_source},
                'viewport': [W, H], 'nodeCount': 2,
                'nodes': [
                    {'id': 'n1', 'role': 'text', 'text': 'Alpha Card' if is_source else None,
                     'bounds': [0.07, 0.08, 0.4, 0.05], 'depth': 2,
                     'clickable': False},
                    {'id': 'n2', 'role': 'image', 'text': None,
                     'bounds': [0.07, 0.33, 0.86, 0.25], 'depth': 2,
                     'clickable': False},
                ],
            }
            json.dump(dom, open(f'{TMP}/{end}/{st}.dom.json', 'w'))
            if ffmpeg:
                # 2s 带位移矩形的合成录屏 → 有持续帧差，规避静止退化
                subprocess.run([
                    ffmpeg, '-y', '-loglevel', 'error', '-f', 'lavfi',
                    '-i', 'color=c=0x181a26:s=270x600:d=2:r=8',
                    '-vf', "drawbox=x='mod(t*40,120)':y=200:w=60:h=60:color=white:t=fill",
                    '-pix_fmt', 'yuv420p', '-c:v', 'libx264',
                    f'{TMP}/{end}/{st}.mp4'],
                    capture_output=True, timeout=120)

    # 白名单 + 功能还原度输入
    with open(f'{TMP}/whitelist.jsonl', 'w') as f:
        f.write(json.dumps({'scope': 'text', 'match': {'pattern': 'AlphaCard'},
                            'reason': 'smoke exempt', 'confirmed_by': 'smoke-designer'}) + '\n')
    with open(f'{TMP}/routes-source.txt', 'w') as f:
        f.write('page/one\npage/two\npage/three\n')
    with open(f'{TMP}/routes-target.txt', 'w') as f:
        f.write('page/one\npage/two\n')
    with open(f'{TMP}/checklist.jsonl', 'w') as f:
        f.write(json.dumps({'id': 'f1', 'implemented': True, 'proofId': 'r1'}) + '\n')
        f.write(json.dumps({'id': 'f2', 'implemented': True}) + '\n')
    with open(f'{TMP}/cases.jsonl', 'w') as f:
        f.write(json.dumps({'case': 'c1', 'resultSource': 'ok', 'resultTarget': 'ok'}) + '\n')
        f.write(json.dumps({'case': 'c2', 'resultSource': 'ok', 'resultTarget': 'fail'}) + '\n')
    with open(f'{TMP}/tracking.jsonl', 'w') as f:
        f.write(json.dumps({'event': 'pv', 'source': 'x=1', 'target': 'x=1'}) + '\n')
        f.write(json.dumps({'event': 'click', 'source': 'y=1', 'target': 'y=2'}) + '\n')

    # eval-config
    cfg = {
        'run': {'id': 'SMOKE', 'outputRoot': TMP, 'notes': '冒烟验证'},
        'adbPath': 'adb',
        'ends': {
            'source': {'project': 'x', 'device': 'smoke-none', 'engine': 'native',
                       'driver': {'package': 'no.pkg', 'activity': 'no.Act'}},
            'target': {'project': 'y', 'device': 'smoke-none', 'container': 'mini',
                       'driver': {'package': 'no.pkg', 'activity': 'no.Act',
                                  'probeMarker': 'SMOKE_PROBE'}},
        },
        'dataContract': {
            'bundle': f'{TMP}/bundle-none', 'routeParams': {'smoke': '1'},
            'failClosed': True, 'knownBarrierMisses': ['r9'],
            'viewport': {'headerExtraVw': None, 'hideContainerBar': False},
        },
        'stateMatrix': [
            {'page': 'page/one', 'unit': 'page', 'state': 'state-a', 'kind': 'default', 'inject': None,
             'observeMs': 500, 'interactions': []},
            {'page': 'page/one', 'unit': 'page', 'state': 'state-b', 'kind': 'interaction', 'inject': None,
             'observeMs': 500,
             'interactions': [{'action': 'tap', 'anchor': 'Alpha', 'expectRequestId': 'r1'}]},
        ],
        'weights': {'composite': {'ssim': 0.3, 'dom': 0.25, 'layout': 0.25, 'interaction': 0.2},
                    'byDimension': {}, 'byCardType': {}},
        'thresholds': {'ssim': 0.95, 'lpips': 0.05, 'dom': 0.99, 'text': 0.99,
                       'layout': 0.98, 'style': 0.98, 'interaction': 0.97, 'keyPath': 1.0},
        'grayBand': {'ssim': [0.85, 0.95]},
        'noiseFloor': {'pairsDir': f'{TMP}/pairs', 'margin': 0.05},
        'whitelist': f'{TMP}/whitelist.jsonl',
        'functional': {
            'checklist': f'{TMP}/checklist.jsonl',
            'routeManifest': {'source': f'{TMP}/routes-source.txt', 'target': f'{TMP}/routes-target.txt'},
            'cases': f'{TMP}/cases.jsonl',
            'tracking': {'mode': 'manual', 'manifest': f'{TMP}/tracking.jsonl'},
        },
        'perf': {'metrics': ['cold-start', 'mem', 'cpu'], 'runs': 1, 'baseline': None},
    }
    cfg_path = f'{TMP}/eval-config.json'
    json.dump(cfg, open(cfg_path, 'w'), ensure_ascii=False, indent=1)

    # 全量矩阵口径冒烟（mock-matrix.md）：轴系展开 / 未启用回退 / 剔除留痕 / dataState 分支
    import importlib.util
    _spec = importlib.util.spec_from_file_location('mf', f'{SKILL}/scripts/mock_factory.py')
    mf = importlib.util.module_from_spec(_spec)
    _spec.loader.exec_module(mf)
    assert mf.resolve_variants({}) == [(v, None) for v in mf.VARIANTS], 'legacy fallback'
    mm_cfg = {'mockMatrix': {'enabled': True, 'axes': {
        'dataState': ['normal', 'empty', 'null', 'fail', 'hidden'],
        'theme': ['light', 'dark']}}}
    combos = mf.resolve_variants(mm_cfg)
    assert len(combos) == 10 and combos[0][0] == mf.canonical_default_key(mm_cfg), 'cartesian'
    mm_cfg['mockMatrix']['excludedCombos'] = [
        {'axes': {'dataState': 'null', 'theme': 'dark'}, 'reason': 'smoke exclusion'}]
    assert len(mf.resolve_variants(mm_cfg)) == 9, 'excludedCombos'
    sm = mf.apply_axes('comp:X', {'correspondence': 'aligned'},
                       [{'file': 'f.tsx', 'props': {}}], {'dataState': 'null', 'theme': 'dark'})
    assert sm['data']['item'] is None and sm['data']['theme'] == 'dark', 'null branch + modifier'
    print('[OK] mock_matrix axes (legacy fallback / cartesian 5x2 / exclusion / dataState branches)')

    steps = [
        ['pixel_metrics.py', '--config', cfg_path],
        ['compute_metrics.py', '--config', cfg_path],
    ]
    if ffmpeg:  # 短视频帧层（缺 ffmpeg 时跳过，走 N/A 降级口径）
        steps.append(['video_metrics.py', '--config', cfg_path])
    steps += [
        ['dom_metrics.py', '--config', cfg_path],   # 统一 DOM 冻结层
        ['noise_floor.py', '--config', cfg_path],
        ['whitelist.py', '--config', cfg_path, '--whitelist', f'{TMP}/whitelist.jsonl'],
        ['aggregate.py', '--config', cfg_path, '--adjusted'],
        ['functional_coverage.py', '--config', cfg_path],
        ['perf_baseline.py', '--config', cfg_path],
        ['build_report.py', '--config', cfg_path],
    ]
    fails = 0
    for cmd in steps:
        r = subprocess.run([VENV, *cmd], cwd=f'{SKILL}/scripts',
                           capture_output=True, text=True, timeout=600)
        tail = (r.stdout + r.stderr).strip().splitlines()[-3:]
        status = 'OK' if r.returncode == 0 else 'FAIL'
        print(f'[{status}] {" ".join(cmd[:2])}')
        for line in tail:
            print('   ', line[:150])
        if r.returncode != 0:
            fails += 1
    # 合成样本是整页截图。避免误按缺少组件树的样本处理，导致整轮像素 N/A 仍报 PASS。
    if not fails:
        with open(f'{TMP}/metrics/pixel-metrics.json', encoding='utf-8') as f:
            scores = {r['state']: r.get('ssim') for r in json.load(f)['perState']}
        shifted = scores.get('state-b')
        if scores.get('state-a') != 1.0 or shifted is None or not -1 <= shifted < 1.0:
            print('[FAIL] page SSIM:', scores)
            fails += 1
    report = f'{TMP}/metrics/report.html'
    print('\nreport exists:', os.path.exists(report),
          '| size', os.path.getsize(report) // 1024, 'KB' if os.path.exists(report) else '')
    print('PIPELINE', 'PASS' if fails == 0 and os.path.exists(report) else f'FAIL({fails})')
    return 1 if fails else 0


if __name__ == '__main__':
    sys.exit(main())
