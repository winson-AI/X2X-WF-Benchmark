#!/usr/bin/env python3
"""评估粒度拆分指标（component / floor / page 三层单元；methodology §6）。

用法：units_metrics.py --config eval-config.json [--units units.json]

输入：units.json（discover_units.py 产物）+ 双端截图 + OCR 元素缓存
输出：outputRoot/metrics/units-metrics.json

单元区域解析（公平性：双端同区域裁剪后同法测量）：
  region  = 归一化 [x, y, w, h]（config 声明或人工输入）
  anchor  = OCR 锚文本在源端截图中定位（元素框外扩 padding）后同区域用于目标端
  都无    → 单元计入分母但指标 N/A（REGION_UNRESOLVED——不虚构区域）
指标（与整态口径同实现）：
  ssim（裁剪图）/ 文本 bigram F1 / DOM 元素 F1 / 布局严格 / 样式 / 综合
聚合：byLevel（component/floor/page）+ byCardType（weights.byCardType 加权键）
"""
import argparse
import json
import os

import numpy as np
from PIL import Image

import eval_lib as L
from pixel_metrics import ssim

OCR_PAD = 80  # anchor 定位外扩（像素）


def crop(png, region, w=1080, h=2400):
    x, y, rw, rh = region
    box = (int(x * w), int(y * h), int((x + rw) * w), int((y + rh) * h))
    im = Image.open(png).convert('RGB')
    if im.size != (w, h):
        im = im.resize((w, h), Image.LANCZOS)
    return im.crop(box), box


def region_of_anchor(elements, anchor, pad=OCR_PAD, w=1080, h=2400):
    target = L.norm_text(anchor)
    cands = [e for e in elements if e[0] == target]
    if not cands:
        return None
    _, cx, cy, cw, ch = cands[0]
    x0 = max(0, cx - cw / 2 - pad)
    x1 = min(w, cx + cw / 2 + pad)
    y0 = max(0, cy - ch / 2 - pad)
    y1 = min(h, cy + ch / 2 + pad)
    return [x0 / w, y0 / h, (x1 - x0) / w, (y1 - y0) / h]


def in_region(e, region):
    _, cx, cy, _, _ = e
    x, y, w, h = region
    return x <= cx / 1080 <= x + w and y <= cy / 2400 <= y + h


def unit_states(unit, cfg):
    if unit['level'] == 'page':
        return unit.get('states', [])
    if unit.get('state'):
        return [unit['state']]
    return []


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument('--config', required=True)
    ap.add_argument('--units', default=None)
    args = ap.parse_args()
    cfg = L.load_config(args.config)
    dirs = L.out_dirs(cfg)
    units_path = args.units or f'{dirs["root"]}/units.json'
    if not os.path.exists(units_path):
        raise SystemExit(f'units.json 不存在（先运行 discover_units.py）: {units_path}')
    units = json.load(open(units_path))['units']
    ocr_cache = json.load(open(f'{dirs["metrics"]}/ocr-cache.json')) \
        if os.path.exists(f'{dirs["metrics"]}/ocr-cache.json') else {}

    weights = cfg.get('weights', {}).get(
        'composite', {'ssim': 0.3, 'dom': 0.25, 'layout': 0.25, 'interaction': 0.2})
    rows = []
    for unit in units:
        row = {'unitId': unit['unitId'], 'level': unit['level'],
               'cardType': unit.get('cardType'), 'discovery': unit.get('discovery')}
        sts = unit_states(unit, cfg)
        region = unit.get('region')
        anchor = unit.get('anchor')
        if not sts:
            row['na'] = 'STATE_UNBOUND'
            rows.append(row)
            continue
        # anchor 在源端首态定位；页面层缺省全幅（完整页面对象）
        if region is None and unit['level'] == 'page':
            region = [0.0, 0.0, 1.0, 1.0]
        if region is None and anchor:
            st0 = sts[0]
            region = region_of_anchor(ocr_cache.get(st0, {}).get('a', []), anchor)
            if region is None:
                row['na'] = 'ANCHOR_NOT_FOUND_IN_SOURCE'
                rows.append(row)
                continue
        if region is None:
            row['na'] = 'REGION_UNRESOLVED（需 region 或 anchor；抽取单元不虚构区域）'
            rows.append(row)
            continue
        row['region'] = [round(v, 4) for v in region]
        vals = {k: [] for k in ('ssim', 'textCharF1', 'dom', 'layout', 'style')}
        for st in sts:
            pa, pb = L.shot_path(dirs['source'], st), L.shot_path(dirs['target'], st)
            if not (os.path.exists(pa) and os.path.exists(pb)):
                continue
            imga, boxa = crop(pa, region)
            imgb, boxb = crop(pb, region)
            vals['ssim'].append(ssim(np.asarray(imga, dtype=np.float64),
                                     np.asarray(imgb, dtype=np.float64)))
            ea = [e for e in ocr_cache.get(st, {}).get('a', []) if in_region(e, region)]
            eb = [e for e in ocr_cache.get(st, {}).get('b', []) if in_region(e, region)]
            if not (ea and eb):
                continue
            vals['textCharF1'].append(L.text_metrics(ea, eb)['textCharF1'])
            pairs = L.match_elements(ea, eb)
            vals['dom'].append(L.dom_metrics(ea, eb, pairs)['dom'])
            lm = L.layout_metrics(pairs)
            if lm:
                vals['layout'].append(lm['layout'])
            sm = L.style_metrics(
                pairs, np.asarray(imga), np.asarray(imgb))
            if sm:
                vals['style'].append(sm['style'])
        measured = {k: round(float(np.mean(v)), 5) for k, v in vals.items() if v}
        row.update(measured)
        if measured and all(k in measured for k in weights if k != 'interaction'):
            row['composite'] = round(sum(
                weights[k] * measured[k] for k in weights if k != 'interaction'), 5)
        elif not measured:
            row['na'] = 'NO_STATE_EVIDENCE'
        rows.append(row)

    def agg(sel, key):
        v = [r[key] for r in rows if sel(r) and isinstance(r.get(key), (int, float))]
        return round(float(np.mean(v)), 5) if v else None

    by_level = {lv: {'denominator': sum(1 for r in rows if r['level'] == lv),
                     'measured': sum(1 for r in rows if r['level'] == lv
                                     and 'composite' in r),
                     'compositeMean': agg(lambda r: r['level'] == lv, 'composite'),
                     'ssimMean': agg(lambda r: r['level'] == lv, 'ssim')}
                for lv in ('component', 'floor', 'page')}
    by_card = {}
    for r in rows:
        ct = r.get('cardType') or 'unknown'
        e = by_card.setdefault(ct, {'denominator': 0, 'compositeMean': []})
        e['denominator'] += 1
        if isinstance(r.get('composite'), (int, float)):
            e['compositeMean'].append(r['composite'])
    for ct, e in by_card.items():
        e['compositeMean'] = round(float(np.mean(e['compositeMean'])), 5) \
            if e['compositeMean'] else None

    out = {'perUnit': rows,
           'byLevel': by_level, 'byCardType': by_card,
           'note': ('三层粒度：component=抽取∪人工（区域 anchor/region）；floor='
                    '回放状态绑定的楼层；page=状态矩阵聚合。REGION_UNRESOLVED '
                    '计入分母不缩分母')}
    path = f'{dirs["metrics"]}/units-metrics.json'
    json.dump(out, open(path, 'w'), ensure_ascii=False, indent=1)
    print(json.dumps({'byLevel': by_level,
                      'byCardType': dict(list(by_card.items())[:6])},
                     ensure_ascii=False, indent=1))


if __name__ == '__main__':
    main()
