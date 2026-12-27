#!/usr/bin/env python3
"""噪声底标定：先测底，再定阈值（methodology §3.8）。

用法：noise_floor.py --config eval-config.json [--no-ocr]

两种输入（eval-config `noiseFloor.*`，二选一；都没有 = 未标定，如实写回执）：

1. `noiseFloor.pairsDir` —— 人工确认合格的成对截图目录：
   <pairsDir>/<name>.a.png + <name>.b.png（每对两张，同法合格或同端两次采集）。
   可选 <name>.a.xml / <name>.b.xml（布局树，用来定宿主内容带）。

2. `noiseFloor.repeatRuns` —— 同一 fixture 同一端重复采集的 2 个及以上 outputRoot 目录：
   每个 <run>/<end>/<fid>.png（+ .xml） 按 fixture × 端 两两配对（相邻两次为一对）。
  只统计两次采集都合格的对（各自 <run>/<end>/capture-manifest.json 行：fixtureBound ∧ ready ∧
  nonBlank ∧ stable），其余列入回执 `invalidPairs`（启动页/桌面/空白/动画未停之间的差异是采集失败，
  不是噪声）。
   这是「重复截图」口径：量的是采集噪声（就绪判定、图片加载时序、动画相位、状态栏），
   不含跨端渲染差异。采集方法：用只改 run.id / run.outputRoot 的配置副本对同一 mock-set
   跑两遍 `live_capture_batch.py --end both --only-static`，不触碰评估轮目录。

比较区域与 pixel_metrics.py 一致：cropTo≠none 时每对图按 eval_lib.score_candidates
（默认 crop.scoreAlign=own：各端自身主体框、左上角对齐的交集）取区域；回执
`scoringBasis` 记录实际比较区域，`scoringBasisExpected` 是计分口径，报告据此披露
「噪声底与计分口径是否一致」。cropTo=none 为整图。

输出：outputRoot/metrics/noise-floor.json
  每指标 {min/max, mean, std, p95, n} + 建议阈值 = p95 ± noiseFloor.margin
  相似类（ssim/dom/textCharF1/layout/style）阈值取下限 p95 − margin，差异类（lpips）取上限
  p95 + margin；`identicalShare` 是逐像素完全一致的对占比——重复截图噪声为 0 时它是 1.0，
  此时建议阈值 = 1 − margin，只说明「低于阈值不是采集噪声」，不代表跨端可达到。
  OCR 类指标（dom/textCharF1/layout/style）是既有口径，--no-ocr 可跳过。
"""
import argparse
import glob
import itertools
import json
import os

import numpy as np

import eval_lib as L
from pixel_metrics import ssim

SIMILARITY = ('ssim', 'dom', 'textCharF1', 'layout', 'style')


def pair_list(nf):
    """→ [(name, pa, pb, xa, xb, kind)]。"""
    out = []
    pd = nf.get('pairsDir')
    if pd and os.path.isdir(pd):
        names = sorted({os.path.basename(p)[:-6] for p in glob.glob(f'{pd}/*.a.png')})
        for n in names:
            pa, pb = f'{pd}/{n}.a.png', f'{pd}/{n}.b.png'
            if os.path.exists(pa) and os.path.exists(pb):
                xml = lambda p: (p[:-4] + '.xml') if os.path.exists(p[:-4] + '.xml') else None   # noqa: E731
                out.append((n, pa, pb, xml(pa), xml(pb), 'pairsDir'))
        return out, 'pairsDir'
    runs = [r for r in (nf.get('repeatRuns') or []) if r and os.path.isdir(r)]
    if len(runs) >= 2:
        for ra, rb in itertools.pairwise(runs) if hasattr(itertools, 'pairwise') else zip(runs, runs[1:]):
            for end in ('source', 'target'):
                da, db = os.path.join(ra, end), os.path.join(rb, end)
                if not (os.path.isdir(da) and os.path.isdir(db)):
                    continue
                for pa in sorted(glob.glob(f'{da}/*.png')):
                    fid = os.path.basename(pa)[:-4]
                    pb = os.path.join(db, fid + '.png')
                    if not os.path.exists(pb):
                        continue
                    xml = lambda p: (p[:-4] + '.xml') if os.path.exists(p[:-4] + '.xml') else None   # noqa: E731
                    out.append((f'{fid}.{end}', pa, pb, xml(pa), xml(pb), 'same-end-repeat'))
        return out, 'repeatRuns'
    return out, None


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument('--config', required=True)
    ap.add_argument('--ocr-venv', default=None)
    ap.add_argument('--no-ocr', action='store_true', help='跳过 OCR 类既有指标（dom/text/layout/style），只标定像素指标')
    ap.add_argument('--out', default=None, help='默认 <outputRoot>/metrics/noise-floor.json')
    args = ap.parse_args()
    cfg = L.load_config(args.config)
    dirs = L.out_dirs(cfg)
    nf = cfg.get('noiseFloor', {})
    margin = float(nf.get('margin', 0.05))
    crop_on = L.crop_cfg(cfg)['cropTo'] != 'none'
    expected = ('own-boxes' if L.crop_cfg(cfg)['scoreAlign'] == 'own' else 'subject-bbox') if crop_on else 'full-frame'
    pairs, kind = pair_list(nf)
    if not pairs:
        out = {'calibrated': False,
               'reason': ('noiseFloor.repeatRuns 不足 2 个有效目录' if nf.get('repeatRuns')
                          else 'pairsDir 未提供或不存在') + '（使用验收阈值，报告中须披露）',
               'scoringBasisExpected': expected}
        _dump(args.out or f'{dirs["metrics"]}/noise-floor.json', out)
        print(json.dumps(out, ensure_ascii=False))
        return

    metrics = {'ssim': [], 'dom': [], 'textCharF1': [], 'layout': [], 'style': [], 'lpips': []}
    used, identical = 0, 0
    bases, bandless, skipped, rows = set(), 0, 0, []
    invalid = []
    runs = [r for r in (nf.get('repeatRuns') or []) if r and os.path.isdir(r)]
    _mcache = {}

    def fid_of(name):
        return name[:-(len('.source') if name.endswith('.source') else len('.target'))]

    def _runs_of(name):
        end = name.rsplit('.', 1)[1]
        return [(r, end) for r in runs if os.path.isdir(os.path.join(r, end))]

    def _manifest_row(run, end):
        mp = os.path.join(run, end, 'capture-manifest.json')
        if mp not in _mcache:
            doc = json.load(open(mp, encoding='utf-8')) if os.path.exists(mp) else {}
            _mcache[mp] = {r.get('fixtureId'): r for r in (doc.get('rows') or []) if r.get('fixtureId')}
        return _mcache[mp]
    for name, pa, pb, xa, xb, pk in pairs:
        used += 1
        if pk == 'same-end-repeat':
            # 重复截图只在两次采集都合格时才量噪声：未绑定 / 未就绪 / 空白 / 未过稳定门槛的截图
            # （启动页、桌面、动画未停）之间的差异是采集失败，不是采集噪声
            why = []
            for run, end in _runs_of(name):
                row = (_manifest_row(run, end) or {}).get(fid_of(name))
                if row is None:
                    why.append('%s 无 capture-manifest 行' % os.path.basename(os.path.dirname(run)))
                    continue
                for key, label in (('fixtureBound', '未绑定'), ('ready', '未就绪'),
                                   ('nonBlank', '空白'), ('stable', '未过稳定门槛')):
                    if not row.get(key):
                        why.append('%s %s' % (os.path.basename(os.path.dirname(run)), label))
            if why:
                invalid.append({'pair': name, 'reasons': why})
                continue
        a, b = L.load_rgb(pa), L.load_rgb(pb)
        basis, mode = 'full-frame', 'full-frame'
        if crop_on:
            # 与 pixel_metrics 同一比较区域（eval_lib.score_candidates）；逐候选算完取最差
            cands = L.score_candidates(a, b, L.crop_from_pair(pa, pb, xa, xb, cfg), cfg)
            cands = [r for r in cands if r['a'] is not None]
            if not cands:
                skipped += 1
                print(f'{name}: 跳过（两端主体框交集过小）')
                continue
            bandless += int(xa is None) + int(xb is None)
            scored = [(ssim(r['a'], r['b']), r) for r in cands]
            s_val, r = min(scored, key=lambda t: t[0])
            a, b, mode = r['a'], r['b'], r['meta']['mode']
            basis = mode
        else:
            s_val = ssim(a, b)
        bases.add(basis)
        same = bool(np.array_equal(a, b))
        identical += int(same)
        metrics['ssim'].append(float(s_val))
        row = {'pair': name, 'kind': pk, 'basis': basis, 'ssim': round(float(s_val), 6), 'identical': same}
        try:
            from pixel_metrics import lpips_score
            lp = lpips_score(a, b)
            if lp is not None:
                metrics['lpips'].append(lp)
                row['lpips'] = round(lp, 6)
        except Exception:
            pass
        if not args.no_ocr:
            ea = L.ocr_elements(pa, venv_py=args.ocr_venv)
            eb = L.ocr_elements(pb, venv_py=args.ocr_venv)
            if len(ea) >= 3 and len(eb) >= 3:
                metrics['textCharF1'].append(L.text_metrics(ea, eb)['textCharF1'])
                pr = L.match_elements(ea, eb)
                metrics['dom'].append(L.dom_metrics(ea, eb, pr)['dom'])
                lm = L.layout_metrics(pr)
                if lm:
                    metrics['layout'].append(lm['layout'])
                sm = L.style_metrics(pr, a, b)
                if sm:
                    metrics['style'].append(sm['style'])
        rows.append(row)

    floor, suggest = {}, {}
    for k, vals in metrics.items():
        if not vals:
            continue
        arr = np.array(vals, dtype=float)
        p95 = float(np.percentile(arr, 95))
        floor[k] = {'min': round(float(arr.min()), 5), 'max': round(float(arr.max()), 5),
                    'mean': round(float(arr.mean()), 5), 'std': round(float(arr.std()), 5),
                    'p95': round(p95, 5), 'n': len(vals)}
        suggest[k] = (round(max(0.0, p95 - margin), 5) if k in SIMILARITY
                      else round(min(1.0, p95 + margin), 5))
    n_px = len(metrics['ssim'])
    n_valid = used - len(invalid)
    out = {'calibrated': bool(floor), 'pairKind': kind, 'pairs': used, 'validPairs': n_valid,
           'invalidPairCount': len(invalid), 'scoredPairs': n_px,
           'skippedPairs': skipped, 'margin': margin,
           'invalidPairs': invalid,
           'scoringBasis': sorted(bases), 'scoringBasisExpected': expected,
           'bandlessPairs': bandless,
           'identicalShare': round(identical / n_px, 4) if n_px else None,
           'floor': floor, 'suggestedThresholds': suggest, 'perPair': rows,
           'acceptanceThresholds': cfg.get('thresholds') or {},
           'note': '阈值=噪声底p95±margin；报告须同时列验收阈值与噪声阈值'}
    if out['scoringBasis'] and expected not in out['scoringBasis']:
        out['basisConsistent'] = False
        out['reason'] = '噪声底比较区域 %s 与计分口径 %s 不一致，建议阈值不可用' % (sorted(bases), expected)
    else:
        out['basisConsistent'] = True
    if kind == 'repeatRuns':
        out['semantics'] = ('same-end-repeat = 同一 fixture 同一端两次采集的差异分布，只含量化采集噪声；'
                            '只统计两次采集都合格的 fixture × 端（绑定/就绪/非空白/稳定），不合格的列入 invalidPairs；'
                            'identicalShare 接近 1 表示采集几乎确定，此时建议阈值≈1−margin 只说明'
                            '「低于阈值不是采集噪声」，不说明跨端渲染（字体栅格化等）能达到该值')
    if not floor:
        out['reason'] = (f'{used} 对均未产出指标分布（检查图像是否空白）——使用验收阈值，报告中须披露')
    _dump(args.out or f'{dirs["metrics"]}/noise-floor.json', out)
    print(json.dumps({k: v for k, v in out.items() if k != 'perPair'}, ensure_ascii=False, indent=1))


def _dump(path, doc):
    os.makedirs(os.path.dirname(os.path.abspath(path)), exist_ok=True)
    json.dump(doc, open(path, 'w', encoding='utf-8'), ensure_ascii=False, indent=1)


if __name__ == '__main__':
    main()
