#!/usr/bin/env python3
"""[x2x-eval] 差异包围盒对齐裁剪（diff-bbox-aligned-v2）重算 + 独立诊断报告。

裁剪策略（左上作为起点·相同屏幕逐像素差；详见 references/diff-bbox-crop.md）：
  1. 两张截图首行对齐（同坐标系），做像素差（RGB 逐通道最大绝对差）；
  2. 裁剪上边 = 像素差非全 0 的第一行；
  3. 裁剪下边 = 像素差非全 0 的最后一行；
  4. 裁剪左边 = 像素差非全 0 的第一列；
  5. 裁剪右边 = 像素差非全 0 的最后一列。
双端裁到**同一个** diff-bbox（同坐标对齐），修正 scoreAlign=own 各端自身主体框起点不一致
导致的视觉错位（部件在宿主里真实位置差被 own 对齐掩盖）。

在该对齐区上复用 pixel_metrics 同式重算 SSIM/MSE/PSNR/LPIPS/Edge/MAE/colorDist 与 S_pixel，
生成独立 report-ui-diffcrop.html（复用 ui_report_template 主题 + build_report_ui.cmp4 四列 + 叠加 JS）。
四列同时附**裁剪前原图（源/目标全帧）file:// 链接**备佐证查询。

用法：diff_crop_report.py --config eval-config.json [--viewport <WxH>] [--no-lpips]
                          [--reuse] [--out <html>]
  --reuse  复用 receipts/diffcrop-pixel.json 已算指标仅重建 HTML（不重跑 LPIPS）。

诚实边界（诊断口径，不替代正式验收）：
  - 不可比态（comparability_gate N/A：宿主闪屏/空白/过渡帧/缺绑定）仍 N/A 留分母，整图仅作证据，不计分；
  - diff 全 0（双端逐像素一致）→ 回退整图、S_pixel≈1，标注 identical；
  - diff-bbox 聚焦差异区、排除完全一致像素，比较区域≠subject-bbox，分数不可直接互比（可能高也可能低）；
    逐态并列正式 subject-bbox S_pixel 参照；可能含宿主状态栏等双端固有差异，按策略保留并披露；
  - 正式 report-ui.html 与全部回执保持不动（既有保留）。
零臆造：所有数值由截图实测确定性派生；路径/端标签/run_id 全部 config 驱动。
"""
import argparse
import json
import os
import re
import statistics
import sys

import numpy as np
from PIL import Image

S = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, S)
import eval_lib as L
import live_capture_lib as LC
import pixel_metrics as PM
import pixel_scoring as PS
import build_report_ui as BR


def diff_bbox(pa, pb, band=None):
    """五步策略：RGB 逐通道最大绝对差 → 非全 0 的首/末行、首/末列围成包围盒。
    band=[y0,y1] 内容带：先剔状态栏/导航栏再求差（状态栏属 OS chrome，不入比较区）；
    返回框为整图坐标（y 已加回 band 起点）。返回 (box|None, identical, diffAreaRatio)。"""
    a = np.asarray(Image.open(pa).convert('RGB'), dtype=np.int16)
    b = np.asarray(Image.open(pb).convert('RGB'), dtype=np.int16)
    if a.shape != b.shape:
        b = np.asarray(Image.open(pb).convert('RGB').resize((a.shape[1], a.shape[0])),
                       dtype=np.int16)
    yoff = 0
    if band:
        yoff = int(band[0])
        a, b = a[yoff:int(band[1])], b[yoff:int(band[1])]
    d = np.abs(a - b).max(axis=2)            # 逐像素跨通道最大差（色偏也算差异）
    nz = d > 0
    rows = np.where(nz.any(axis=1))[0]
    cols = np.where(nz.any(axis=0))[0]
    area = float(nz.mean())
    if len(rows) == 0 or len(cols) == 0:
        return None, True, 0.0
    y0, y1 = int(rows[0]) + yoff, int(rows[-1]) + yoff
    x0, x1 = int(cols[0]), int(cols[-1])
    return {'x': x0, 'y': y0, 'w': x1 - x0 + 1, 'h': y1 - y0 + 1}, False, area


def metrics_on(pa, pb, box, no_lpips, w, h, cfg=None):
    """在 diff-bbox（双端同框）上复用 pixel_metrics 同式重算。box=None → 整图。"""
    fa, fb = PM.load(pa, w, h), PM.load(pb, w, h)
    if box:
        x, y, bw, bh = box['x'], box['y'], box['w'], box['h']
        a, b = fa[y:y + bh, x:x + bw], fb[y:y + bh, x:x + bw]
    else:
        a, b = fa, fb
    mse = float(((a - b) ** 2).mean())
    psnr = float(10 * np.log10(255 ** 2 / mse)) if mse > 0 else 999.0
    if not L.has_ssim_window(a):
        return {'S_pixel': None, 'na': 'NO_VALID_SSIM_WINDOW'}
    s_ = PM.ssim(a, b)
    lp = None if no_lpips or min(a.shape[0], a.shape[1]) < 64 else PM.lpips_score(a, b)
    row = {'ssim': s_, 'mse': mse, 'psnr': psnr,
           'edgeSsim': round(PM.edge_ssim(a, b), 5),
           'mae': round(PM.mean_abs_error(a, b), 2),
           'colorDist': round(PM.mean_color_distance(a, b), 2),
           'compare': {'w': int(a.shape[1]), 'h': int(a.shape[0])}}
    if lp is not None:
        row['lpips'] = lp
    else:
        row['lpipsNA'] = True
    row['S_pixel'] = BR.s_pixel_from_row(row, cfg)
    return row


def extract_template_assets():
    tpl = open(os.path.join(S, '..', 'assets', 'ui_report_template.html'), encoding='utf-8').read()
    css = re.search(r'<style>[\s\S]*?</style>', tpl).group(0)
    js = re.search(r'function mdeOv[\s\S]*?function initCmp4[\s\S]*?\n}', tpl).group(0)
    return css, js


def self_test():
    """合成图验证五步包围盒：identical→None；单端块→精确框；纵向错位→跨双端位置并集框。"""
    import tempfile
    failures = []
    with tempfile.TemporaryDirectory() as d:
        def png(name, arr):
            p = os.path.join(d, name)
            Image.fromarray(arr.astype(np.uint8)).save(p)
            return p
        white = np.full((100, 100, 3), 255)
        # 1) 逐像素一致 → identical
        pa, pb = png('a1.png', white), png('b1.png', white)
        box, ident, area = diff_bbox(pa, pb)
        if box is not None or not ident or area != 0.0:
            failures.append('identical 应返回 None/True/0')
        # 2) 仅目标端有黑块 rows20..40 cols10..30 → 精确包围盒
        b2 = white.copy()
        b2[20:41, 10:31] = 0
        box, ident, _ = diff_bbox(png('a2.png', white), png('b2.png', b2))
        if ident or box != {'x': 10, 'y': 20, 'w': 21, 'h': 21}:
            failures.append('单端块包围盒应 x10,y20,w21,h21，实得 %s' % box)
        # 3) 纵向错位：源块 y10..19、目标块 y30..39（同 x）→ 框跨 y10..39
        a3, b3 = white.copy(), white.copy()
        a3[10:20, 5:15] = 0
        b3[30:40, 5:15] = 0
        box, ident, _ = diff_bbox(png('a3.png', a3), png('b3.png', b3))
        if ident or box != {'x': 5, 'y': 10, 'w': 10, 'h': 30}:
            failures.append('错位并集框应 x5,y10,w10,h30，实得 %s' % box)
        # 4) 纯色偏（同亮度不同色）也应算差异（RGB 逐通道）
        b4 = white.copy()
        b4[50:60, 50:60] = [255, 255, 254]   # 仅蓝通道 -1
        box, ident, _ = diff_bbox(png('a4.png', white), png('b4.png', b4))
        if ident or box != {'x': 50, 'y': 50, 'w': 10, 'h': 10}:
            failures.append('色偏（单通道差）应被捕获 x50,y50,w10,h10，实得 %s' % box)
        # 5) 内容带剔状态栏：带外（状态栏区）差异不参与包围盒
        a5, b5 = white.copy(), white.copy()
        a5[5:15, 5:15] = 0        # 源状态栏区差异（应被剔除）
        b5[50:60, 50:60] = 0      # 内容带内差异
        box, ident, _ = diff_bbox(png('a5.png', a5), png('b5.png', b5), band=[40, 100])
        if ident or box != {'x': 50, 'y': 50, 'w': 10, 'h': 10}:
            failures.append('band 外状态栏差异应剔除，框应 x50,y50,w10,h10，实得 %s' % box)
    if failures:
        print('SELF-TEST FAIL: ' + '; '.join(failures))
        return 1
    print('SELF-TEST PASS（identical 回退 + 单端块精确框 + 纵向错位并集框 + RGB 色偏捕获 + 内容带剔状态栏）')
    return 0


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument('--config', required=False)
    ap.add_argument('--viewport', default=None,
                    help='缺省取 config capture.viewport（无设备分辨率硬编码）')
    ap.add_argument('--no-lpips', action='store_true')
    ap.add_argument('--reuse', action='store_true',
                    help='复用 receipts/diffcrop-pixel.json 已算指标仅重建 HTML（不重跑 LPIPS）')
    ap.add_argument('--out', default=None)
    ap.add_argument('--self-test', action='store_true')
    args = ap.parse_args()
    if args.self_test:
        return self_test()
    if not args.config:
        ap.error('--config 必填（或使用 --self-test）')

    cfg = L.load_config(args.config)
    viewport = args.viewport or (cfg.get('capture') or {}).get('viewport')
    if not viewport:
        ap.error('--viewport 或 config capture.viewport 必填（无设备分辨率硬编码）')
    args.viewport = viewport
    w, h = (int(x) for x in viewport.split('x'))
    inpt = BR.Inputs(cfg, args.config)
    _, _, pixel_formula = PS.report_policy(cfg, inpt.px, inpt.ui_scores)
    pt = inpt.paths
    art = pt.art
    out = args.out or os.path.join(art, 'report-ui-diffcrop.html')
    receipt = os.path.join(pt.receipts, 'diffcrop-pixel.json')

    # 内容原点：截图操作记录的 contentBand（树宿主内容带）优先；缺则现场同函数实测（回退披露）
    man = {}
    for end in ('source', 'target'):
        mp = os.path.join(pt.end_dir(end), 'capture-manifest.json')
        mj = json.load(open(mp)) if os.path.exists(mp) else {}
        man[end] = {r.get('fixtureId'): r for r in (mj.get('rows') or [])}

    def band_for(st):
        bands, provs = {}, {}
        base = st.split('#')[0]
        for end in ('source', 'target'):
            row = man[end].get(st) or man[end].get(base) or {}
            b, prov = row.get('contentBand'), row.get('contentBandProvenance')
            if st.endswith('#after'):
                xml_a = os.path.join(pt.end_dir(end), st + '.xml')
                if os.path.exists(xml_a):
                    b, prov = LC.content_band(os.path.join(pt.end_dir(end), st + '.png'),
                                              xml_a, (w, h))
                elif row.get('afterContentBand'):
                    b, prov = row.get('afterContentBand'), row.get('afterContentBandProvenance')
            if not b:
                png = os.path.join(pt.end_dir(end), st + '.png')
                xml = os.path.join(pt.end_dir(end), st + '.xml')
                b, prov = LC.content_band(png, xml if os.path.exists(xml) else None, (w, h))
            bands[end], provs[end] = b, prov
        return L.bands_intersection(bands), bands, provs

    cache = {}
    if args.reuse:
        cj = json.load(open(receipt)) if os.path.exists(receipt) else {}
        if str((cj.get('summary') or {}).get('caliber', '')).startswith('diff-bbox-aligned-v2'):
            cache = {r['state']: r for r in (cj.get('perState') or []) if 'ssim' in r}

    CMP, _ = BR.comparability(inpt)
    cmp_ok = lambda st: len(CMP.get(st, ['未采集'])) == 0
    cmp_why = lambda st: CMP.get(st) or ['未采集']
    formal_px = {r['state']: r for r in (inpt.px.get('perState') or [])}
    formal_ui = {r['scenarioId']: r for r in (inpt.ui_scores.get('perScenario') or [])}

    def formal_sp(st):
        r = formal_ui.get(st)
        if r and 'S_pixel' in r:
            return r['S_pixel']
        fr = formal_px.get(st)
        return BR.s_pixel_from_row(fr, cfg) if (fr and cmp_ok(st)) else None

    states = inpt.state_list()
    rows_json = []
    scored_sp, scored_ssim, formal_sp_list = [], [], []
    n_scored = n_na = n_identical = 0
    css, js = extract_template_assets()
    esc, fmt = BR.esc, BR.fmt

    body = []
    for unit in sorted({s.get('unit', 'component') for s in states}):
        ustates = [s for s in states if s.get('unit', 'component') == unit]
        body.append('<section class="sec"><h2>unit=%s（%d）</h2>' % (esc(unit), len(ustates)))
        for s in ustates:
            st = s['state']
            pa = os.path.join(pt.end_dir('source'), st + '.png')
            pb = os.path.join(pt.end_dir('target'), st + '.png')
            if not (os.path.exists(pa) and os.path.exists(pb)):
                body.append('<div class="ic"><div class="ic-h mono small">%s</div>'
                            '<div class="na">双端截图缺失（N/A，留分母）</div></div>' % esc(st))
                rows_json.append({'state': st, 'na': 'MISSING_SCREENSHOT'})
                n_na += 1
                continue
            fsp = formal_sp(st)
            if not cmp_ok(st):
                n_na += 1
                head = ('%s · 不可比 N/A（%s）· 正式 subject-bbox S_pixel=%s'
                        % (st, '；'.join(cmp_why(st))[:70], fmt(fsp, 4)))
                c4 = BR.cmp4(inpt, pa, pb, 300, head, boxes=None,
                             note_missing='双端截图缺失')
                body.append('<div class="ic" id="fx-%s">%s</div>' % (esc(st), c4))
                rows_json.append({'state': st, 'na': 'GATE_NA',
                                  'reasons': cmp_why(st), 'formalSubjectBboxS_pixel': fsp})
                continue
            cb, bands, provs = band_for(st)
            if args.reuse and st in cache:
                cr = cache[st]
                box = cr['crop']['box']
                identical = str(cr['crop']['mode']).startswith('identical')
                area = cr['crop'].get('diffAreaRatio', 0.0)
                cb = cr['crop'].get('contentBand') or cb
                m = {k: cr[k] for k in ('ssim', 'mse', 'psnr', 'edgeSsim', 'mae',
                                        'colorDist', 'S_pixel', 'compare') if k in cr}
                if cr.get('lpips') is not None:
                    m['lpips'] = cr['lpips']
                m['S_pixel'] = BR.s_pixel_from_row(m, cfg)
            else:
                box, identical, area = diff_bbox(pa, pb, cb)
                if identical and cb:
                    box = {'x': 0, 'y': cb[0], 'w': w, 'h': cb[1] - cb[0]}
                m = metrics_on(pa, pb, box, args.no_lpips, w, h, cfg)
            if m['S_pixel'] is None:
                reason = m.get('na', 'NO_WEIGHTED_PIXEL_EVIDENCE')
                n_na += 1
                body.append(BR.cmp4(inpt, pa, pb, 300, st + ' · N/A · ' + reason))
                rows_json.append(dict(state=st, na=reason))
                continue
            n_scored += 1
            scored_sp.append(m['S_pixel'])
            scored_ssim.append(m['ssim'])
            if fsp is not None:
                formal_sp_list.append(fsp)
            if identical:
                n_identical += 1
            band_txt = ('内容带 [%d,%d]（剔状态栏/导航栏）· ' % (cb[0], cb[1])) if cb else ''
            box_txt = (band_txt + ('diff 全 0（双端逐像素一致）→ 内容带整幅' if identical else
                       'diff-bbox [x=%d,y=%d,w=%d,h=%d] · 差异像素占比 %.2f%%'
                       % (box['x'], box['y'], box['w'], box['h'], area * 100)))
            head = ('%s · %s · SSIM %s · MSE %s · PSNR %s · LPIPS %s · '
                    'S_pixel(diff-bbox) %s ‖ 正式 subject-bbox S_pixel=%s'
                    % (st, box_txt, fmt(m['ssim'], 4), fmt(m['mse'], 1), fmt(m['psnr'], 2),
                       fmt(m.get('lpips'), 4) if m.get('lpips') is not None else 'N/A',
                       fmt(m['S_pixel'], 4), fmt(fsp, 4)))
            c4 = BR.cmp4(inpt, pa, pb, 300, head,
                         boxes=None if identical else (box, box),
                         crop_note='差异包围盒对齐裁剪（diff-bbox-aligned-v2 · 双端同框同坐标对齐 · '
                                   '内容原点剔状态栏 · 诊断口径）')
            body.append('<div class="ic" id="fx-%s">%s</div>' % (esc(st), c4))
            rows_json.append({'state': st, 'unit': unit, 'crop': {
                'mode': 'diff-bbox' if not identical else (
                    'identical-content-frame' if cb else 'identical-full-frame'),
                'box': box, 'boxes': None if identical else [box, box],
                'contentBand': cb, 'contentBands': bands, 'bandProvenance': provs,
                'diffAreaRatio': round(area, 5)},
                'ssim': m['ssim'], 'mse': m['mse'], 'psnr': m['psnr'],
                'lpips': m.get('lpips'), 'edgeSsim': m['edgeSsim'], 'mae': m['mae'],
                'colorDist': m['colorDist'], 'S_pixel': m['S_pixel'],
                'formalSubjectBboxS_pixel': fsp, 'compare': m['compare'],
                'sourcePng': pa, 'targetPng': pb})
        body.append('</section>')

    mean_sp = round(statistics.mean(scored_sp), 5) if scored_sp else None
    mean_ssim = round(statistics.mean(scored_ssim), 5) if scored_ssim else None
    mean_fsp = round(statistics.mean(formal_sp_list), 5) if formal_sp_list else None
    summary = {
        'caliber': 'diff-bbox-aligned-v2（五步差异包围盒 + 内容原点剔状态栏，双端同框对齐）',
        'runId': inpt.run_id, 'viewport': args.viewport,
        'states': len(states), 'scored': n_scored, 'na': n_na, 'identical': n_identical,
        'S_pixel_mean_diffbbox': mean_sp, 'ssimMean_diffbbox': mean_ssim,
        'S_pixel_mean_subjectbbox_reference': mean_fsp,
        'note': ('diff-bbox 聚焦双端差异区（排除完全一致像素），比较区域与 subject-bbox 不同，分数不可直接互比，'
                 '仅作差异定位诊断，不替代 subject-bbox 正式验收；'
                 '不可比态（宿主闪屏/空白/过渡帧）N/A 留分母不计分；正式 report-ui.html 与回执保持不动。'),
    }
    os.makedirs(pt.receipts, exist_ok=True)
    json.dump({'perState': rows_json, 'summary': summary}, open(receipt, 'w'),
              ensure_ascii=False, indent=1)

    def kc(label, val, hint=''):
        return ('<div class="kpi-c"><div class="k">%s</div><div class="v">%s</div>'
                '<div class="h">%s</div></div>' % (label, val, hint))

    kpis = ('<div class="kpi">'
            + kc('状态分母', len(states), 'stateMatrix 派生')
            + kc('diff-bbox 计分', n_scored, '差异包围盒对齐区重算')
            + kc('N/A 留分母', n_na, '不可比·闪屏/空白/过渡帧')
            + kc('逐像素一致', n_identical, 'diff 全 0 → 整图')
            + kc('S_pixel 均值（diff-bbox）', fmt(mean_sp, 5), '诊断口径')
            + kc('SSIM 均值（diff-bbox）', fmt(mean_ssim, 5), '对齐差异区')
            + kc('S_pixel 均值（subject-bbox 参照）', fmt(mean_fsp, 5), '正式验收口径')
            + '</div>')
    caliber = ('<section class="sec"><h2>口径与诚实边界</h2><div class="legend">'
               '裁剪策略（左上起点·相同屏幕）：① 首行对齐双端截图做像素差（RGB 逐通道最大差）；'
               '② 上边=差非全 0 第一行；③ 下边=差非全 0 最后一行；④ 左边=差非全 0 第一列；'
               '⑤ 右边=差非全 0 最后一列。双端裁到<b>同一</b> diff-bbox，坐标对齐，修正 own-subject-box 各端起点不一致。'
               '<br/><b>内容原点（content-origin-v1）</b>：截图操作逐态记录 contentBand（布局树宿主内容带，'
               '状态栏/导航栏在宿主容器之外自然排除；无树回退像素实测状态栏底缘并披露 provenance）。'
               '像素差与指标<b>仅在双端内容带交集内</b>计算——状态栏属 OS chrome 而非项目代码，不入比较区；'
               '比较从代码预览第一行开始。'
               '<br/>指标在该对齐区上复用 pixel_metrics 同式重算（SSIM/MSE/PSNR/LPIPS/Edge/MAE/colorDist），'
               f'S_pixel={pixel_formula}（缺 LPIPS 按可用权重重归一）。'
               '<br/><b>诊断口径</b>：diff-bbox 排除完全一致像素、聚焦差异区，比较区域与 subject-bbox 不同，'
               '分数不可直接互比（可能高也可能低），仅作差异定位诊断，<b>不替代正式验收</b>；逐态并列正式 subject-bbox S_pixel 参照。'
               'diff-bbox 可能含宿主状态栏（时钟/信号图标）等双端固有差异，属真实像素差，按策略保留。'
               '<br/>不可比态（comparability_gate N/A：宿主闪屏/空白/过渡帧/缺绑定）仍 N/A 留分母，整图仅作证据，不计分。'
               'diff 全 0 → 回退整图、S_pixel≈1（identical）。正式 report-ui.html 与全部回执保持不动（既有保留）。'
               '<br/>每块附**裁剪前原图（源/目标全帧）file:// 链接**，点击可打开原始截图备佐证查询。'
               '</div></section>')
    html = ('<!DOCTYPE html><html lang="zh-CN"><head><meta charset="utf-8"/>'
            '<meta name="viewport" content="width=device-width,initial-scale=1"/>'
            '<title>双端 UI 还原度 · diff-bbox 对齐裁剪重算 · %s</title>' % esc(inpt.run_id)
            + css + '</head><body>'
            '<div style="max-width:1560px;margin:0 auto;padding:24px 28px 70px">'
            '<header class="top"><h1>双端 UI 还原度 · diff-bbox 对齐裁剪重算</h1>'
            '<div class="legend">%s · 源 %s ‖ 目标 %s · %s · 同冻结数据双端隔离实拍 · '
            '裁剪口径 diff-bbox-aligned-v2（内容原点剔状态栏·诊断，不替代正式验收）</div></header>'
            % (esc(inpt.run_id), esc(inpt.end_labels['source']),
               esc(inpt.end_labels['target']), esc(args.viewport))
            + kpis + caliber
            + '<section class="sec"><h2>逐态四列对比（diff-bbox 同框对齐）</h2>'
            '<div class="legend">① 源端 ② 目标端（双端同 diff-bbox 裁剪，坐标对齐）③ 差异热力图（|Δ灰度|×3）'
            '④ 叠加（源底层/目标蒙板，黄线可拖）。白边=另一端主体外延。不可比态整图证据 N/A。'
            '每块附裁剪前原图链接备佐证。</div>'
            + ''.join(body) + '</section>'
            + '<div class="legend" style="margin-top:24px">生成：scripts/diff_crop_report.py · '
            '指标函数复用 pixel_metrics.py · 四列复用 build_report_ui.cmp4 · '
            '回执 receipts/diffcrop-pixel.json · 正式验收见 report-ui.html（subject-bbox，未改动）。</div>'
            '</div><script>' + js + '\ninitCmp4();</script></body></html>')
    with open(out, 'w', encoding='utf-8') as f:
        f.write(html)
    print(json.dumps({'out': out, 'bytes': os.path.getsize(out), **summary},
                     ensure_ascii=False, indent=1))


if __name__ == '__main__':
    main()