#!/usr/bin/env python3
"""实拍轮前置 L4 · P0.5 起点零硬编码校准闭环（start-origin calibration loop）。

本脚本负责测量，start_alignment_gate.py 核验 SA1–SA9。校准值仅适用于当前运行。

阶段（写入 mock-set/calibration.json 的 phase 状态机）：
  --init      raw-measure：显式 alignPad=0（provenance=pre-calibration-zero），
              designPxScale=device_px/designWidthPx（实测 wm size，非设计稿常量）
  --measure   ① phase=raw-measure：锚双端实拍 → hostTop 深色逐行探测 →
                raw Δ 中位数 → alignPad = -Δ/scale（design px），padRevision+1；
                锚间 Δ 极差、歧义带、负 pad、双端回执缺失全部 fail-closed。
              ② phase=calibrated（sync→双端 rebuild/deploy 之后复测）：
                残余 |Δ| ≤ thresholdPx 即写 receipts/start-origin-calibration.json
                （provenance=measured + roundId 本轮，SA 门直接消费）；
                超阈先按实测 scale（(target_re−target_raw)/appliedPad）重算 pad
                并以退出码 2 要求再走一轮 sync→build→复测；禁止手改常量收敛。

锚来源唯一：receipts/anchor-selection.json（live_capture_anchor_probe.py 本轮产出）。
用法：
  python3 live_capture_start_origin.py --config <eval-config.json> --init
  python3 live_capture_start_origin.py --config <eval-config.json> --measure [--anchors a,b]
退出码：0=通过（init 完成 / 残余达标） / 2=blocked（需下一轮校准） / 1=运行错误。
"""
import argparse
import json
import os
import re
import statistics
import sys
import time

HERE = os.path.dirname(os.path.abspath(__file__))
if HERE not in sys.path:
    sys.path.insert(0, HERE)
import live_capture_lib as L

CAL_KEYS = ('roundId', 'phase', 'provenance', 'detector', 'designPxScale',
            'alignPadDefault', 'alignPadByFixture', 'padRevision')


def anchor_selection(paths):
    p = os.path.join(paths.receipts, 'anchor-selection.json')
    if not os.path.exists(p):
        L.fail('receipts/anchor-selection.json 缺失：先跑 live_capture_anchor_probe.py'
               '（锚必须本次测量，禁止手点）')
    sel = L.load_json(p)
    if sel.get('roundId') != paths.run_id:
        L.fail('anchor-selection roundId=%r 非本轮 %r（跨轮携带即陈旧校准）'
               % (sel.get('roundId'), paths.run_id))
    raw = [a for a in (sel.get('anchorsRaw') or []) if a]
    residual = [a for a in (sel.get('anchorsResidual') or []) if a]
    if len(raw) < 2:
        L.fail('实测锚不足 2 个：%r' % raw)
    return raw, residual or raw


def fixture_unit(paths, fid):
    f = os.path.join(paths.fixtures, fid + '.json')
    if not os.path.exists(f):
        L.fail('锚 fixture 不存在：%s' % f)
    return (L.load_json(f) or {}).get('unit', '')


def measure_anchor(cfg, paths, fid, applied_pad, p, scan_from):
    cal_dir = os.path.join(paths.root, 'calibration')
    os.makedirs(cal_dir, exist_ok=True)
    out = {'fixtureId': fid, 'appliedAlignPad': applied_pad, 'scanFrom': scan_from}
    for end in ('source', 'target'):
        dev = L.end_cfg(cfg, end).get('device') or L.fail('liveCapture.ends.%s.device 缺失' % end)
        png = os.path.join(cal_dir, '%s-%s.png' % (end, fid))
        L.logcat_clear(cfg, dev)
        L.launch(cfg, paths, end, fid, fixture_unit(paths, fid))
        stable, waited, _crun = L.wait_stable(cfg, paths, end, png, p=p)
        top, ratios, w, h = L.host_top_edge(png, scan_from, p)
        log = os.path.join(cal_dir, '%s-%s.log' % (end, fid))
        txt = L.logcat_dump(cfg, end, dev)
        open(log, 'w', encoding='utf-8', errors='replace').write(txt)
        bound = bool(re.search(p['boundPattern'], txt))
        miss = bool(re.search(p['missPattern'], txt))
        out[end + 'HostTopEdge'] = top
        out[end + 'Size'] = '%dx%d' % (w, h)
        out[end + 'StatusBarBottom'] = L.status_bar_bottom(ratios)
        out[end + 'FixturesBound'] = bound
        out[end + 'FailClosedMiss'] = miss
        out[end + 'Stable'] = stable
        out.setdefault('screenshots', []).append(os.path.relpath(png, paths.root))
    s, t = out['sourceHostTopEdge'], out['targetHostTopEdge']
    out['deltaAfterCalibration'] = None if (s is None or t is None) else t - s
    return out


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument('--config', required=True)
    ap.add_argument('--init', action='store_true')
    ap.add_argument('--measure', action='store_true')
    ap.add_argument('--anchors', default='')
    ap.add_argument('--threshold', type=float, default=None)
    ap.add_argument('--scale', type=float, default=None)
    ap.add_argument('--dry-run', action='store_true')
    args = ap.parse_args()

    cfg = L.load_json(args.config)
    paths = L.RoundPaths(cfg, args.config)
    p = L.live_params(cfg)
    threshold = args.threshold if args.threshold is not None else float(p['thresholdPx'])

    def device_scale():
        w, _h = L.screen_size(cfg, L.end_cfg(cfg, 'target').get('device') or '')
        return round(w / float(p['designWidthPx']), 3)

    if args.init:
        os.makedirs(os.path.dirname(paths.calibration), exist_ok=True)
        scale = args.scale or device_scale()
        cal = {'roundId': paths.run_id, 'phase': 'raw-measure',
               'provenance': 'pre-calibration-zero', 'detector': 'dark-ratio-row',
               'designPxScale': scale, 'alignPadDefault': 0, 'alignPadByFixture': {},
               'padRevision': 0,
               'note': '测量轮脚手架：alignPad=0（显式零，非回退常量）；'
                       '--measure 实测后写入本轮校准值。'}
        L.receipt_write(paths.calibration, cal)
        print('[init] %s\n  phase=raw-measure alignPadDefault=0 scale=%s'
              % (paths.calibration, scale))
        return 0

    if not args.measure:
        ap.error('需要 --init 或 --measure')
    if not os.path.exists(paths.calibration):
        L.fail('mock-set/calibration.json 不存在：先 --init')
    cal = L.load_json(paths.calibration)
    if cal.get('roundId') != paths.run_id:
        L.fail('calibration roundId=%r 非本轮（禁止跨轮携带校准值）' % cal.get('roundId'))
    phase = cal.get('phase')
    applied = float(cal.get('alignPadDefault') or 0)
    scale = float(args.scale or cal.get('designPxScale') or device_scale())
    raw_anchors, residual_anchors = anchor_selection(paths)
    cli_anchors = [a for a in args.anchors.split(',') if a]
    # 起扫带优先级：config 显式（可审计） > raw 轮实测带 > 默认兜底（披露 fallback）
    lc = cfg.get('liveCapture') or {}
    if 'skipStatusRows' in lc:
        skip_eff, skip_prov = int(lc['skipStatusRows']), 'config-explicit'
    elif cal.get('skipStatusRowsMeasured'):
        skip_eff, skip_prov = int(cal['skipStatusRowsMeasured']), 'measured-raw-round'
    else:
        skip_eff, skip_prov = int(p['skipStatusRows']), 'default-fallback'
    if phase == 'raw-measure':
        anchors = cli_anchors or list(raw_anchors)
    elif phase == 'calibrated':
        anchors = cli_anchors or list(residual_anchors)
        if applied > 0 and applied * scale <= skip_eff + 4:
            L.fail('alignPad×scale=%s ≤ %s（内容会侵入状态栏跳过带）'
                   % (applied * scale, skip_eff + 4))
    else:
        L.fail('phase=%r 非法（raw-measure/calibrated）' % phase)
    scan_from = 0 if applied == 0 else skip_eff

    if args.dry_run:
        print('[dry-run] phase=%s anchors=%s appliedPad=%s scale=%s threshold=%s'
              % (phase, anchors, applied, scale, threshold))
        return 0
    print('[measure] phase=%s appliedAlignPad=%s scale=%s anchors=%s'
          % (phase, applied, scale, anchors))
    rows = [measure_anchor(cfg, paths, fid, applied, p, scan_from) for fid in anchors]
    deltas = [r['deltaAfterCalibration'] for r in rows]

    # 自适应起扫带：raw 轮顺带实测双端状态栏图标带底缘（仅在歧义带内寻找），
    # 写入 calibration.json 供复测轮使用；config 显式 skipStatusRows 仍优先（可审计）。
    if phase == 'raw-measure':
        raw_ratios = []
        for r in rows:
            for end in ('source', 'target'):
                png = os.path.join(paths.root, 'calibration', '%s-%s.png'
                                   % (end, r['fixtureId']))
                ratios, _w, _h = L.row_dark_ratios(png, p['darkLuma'])
                if ratios is not None:
                    raw_ratios.append(ratios)
        cal['skipStatusRowsMeasured'] = L.adaptive_skip_rows(raw_ratios, p)
        cal['skipStatusRowsProvenance'] = 'measured' if raw_ratios else 'fallback-default'

    if any(d is None for d in deltas):
        for r in rows:
            print('  ✘ %s: %s' % (r['fixtureId'], r))
        L.fail('hostTop 探测失败（见 ends/calibration/）：先解决渲染/稳定性再校准', 2)
    if any(r['sourceFailClosedMiss'] or r['targetFailClosedMiss'] for r in rows):
        L.fail('双端出现 FIXTURE_MISS/ALIGN_PAD_MISS——绑定/校准链路破损，先修链路', 2)
    if any(not (r['sourceFixturesBound'] and r['targetFixturesBound']) for r in rows):
        L.fail('锚 fixture 双端 FIXTURE_BOUND 回执缺失——同数据未证明，不进入校准', 2)

    if phase == 'raw-measure':
        lo, hi = p['ambigBandPx']
        for r in rows:
            for side in ('sourceHostTopEdge', 'targetHostTopEdge'):
                v = r[side]
                if v is not None and lo <= v <= hi:
                    L.fail('%s 的 %s=%s 落在歧义带 [%s,%s]（状态栏图标混淆，换锚）'
                           % (r['fixtureId'], side, v, lo, hi))
        spread = max(deltas) - min(deltas)
        if spread > threshold:
            for r in rows:
                print('  ✘ %s: Δ=%s' % (r['fixtureId'], r['deltaAfterCalibration']))
            L.fail('锚间 Δ 极差 %spx > %spx——锚画像不一致，重新选锚' % (spread, threshold), 2)
        delta0 = statistics.median(deltas)
        pad = L.pad_from_delta(delta0, scale)
        print('  raw Δ 中位数 = %s device px → alignPad = %s design px' % (delta0, pad))
        if pad < 0:
            L.fail('需要负 alignPad（源端起点更深）：按 start-alignment.md '
                   '只做评估侧调整，禁止改产品源码', 2)
        cal.update({
            'phase': 'calibrated', 'provenance': 'measured',
            'alignPadDefault': pad, 'alignPadByFixture': {},
            'rawRows': [{'fixtureId': r['fixtureId'],
                         'sourceHostTopEdge': r['sourceHostTopEdge'],
                         'targetHostTopEdge': r['targetHostTopEdge'],
                         'delta0': r['deltaAfterCalibration']} for r in rows],
            'padRevision': int(cal.get('padRevision') or 0) + 1,
            'measuredAt': time.strftime('%Y-%m-%dT%H:%M:%S'),
        })
        L.receipt_write(paths.calibration, cal)
        print('  → phase=calibrated alignPadDefault=%s padRevision=%s'
              % (pad, cal['padRevision']))
        print('  → 下一步：live_capture_fixtures_sync.py → 双端 rebuild/deploy → 复跑 --measure 复测残余')
        return 0

    # ---- calibrated 复测轮 ----
    worst = max(abs(d) for d in deltas)
    stale = [r for r in rows
             if r['targetHostTopEdge'] is not None
             and r['targetHostTopEdge'] <= skip_eff + 4]
    if stale and applied > 0:
        L.fail('目标端顶缘命中状态栏跳过带（≤%s）——疑 alignPad 未生效（旧包/未注入）：'
               '%s' % (skip_eff + 4, [r['fixtureId'] for r in stale]), 2)
    # 几何。参考端契约：只校验存在性（fail-closed），绝不作 top/margin 位移；补偿仅目标端。
    # 双端同移时残余永不收敛——直接指名根因，避免误诊「旧包/未注入」反复清缓存重部署。
    if applied > 0 and worst > threshold:
        raw_by0 = {r['fixtureId']: r for r in (cal.get('rawRows') or [])}
        s_shifts, t_shifts, d_re, d_raw = [], [], [], []
        for r in rows:
            raw0 = raw_by0.get(r['fixtureId']) or {}
            if raw0.get('sourceHostTopEdge') is not None and r['sourceHostTopEdge'] is not None:
                s_shifts.append(r['sourceHostTopEdge'] - raw0['sourceHostTopEdge'])
            if raw0.get('targetHostTopEdge') is not None and r['targetHostTopEdge'] is not None:
                t_shifts.append(r['targetHostTopEdge'] - raw0['targetHostTopEdge'])
            if raw0.get('delta0') is not None and r['deltaAfterCalibration'] is not None:
                d_re.append(r['deltaAfterCalibration'])
                d_raw.append(raw0['delta0'])
        expect = applied * scale
        tol = max(4.0, expect * 0.15)
        if s_shifts and t_shifts and d_re:
            s_med, t_med = statistics.median(s_shifts), statistics.median(t_shifts)
            if abs(s_med - expect) <= tol and abs(t_med - expect) <= tol \
                    and abs(statistics.median(d_re) - statistics.median(d_raw)) <= threshold:
                L.fail('双端同移 ≈alignPad×scale（源 %spx / 目标 %spx）且 Δ 不变——'
                       '源端误消费 alignPad 几何。参考端契约：只校验存在性，不作 top/margin '
                       '位移；补偿仅注入目标端（start-alignment.md 单端补偿）。'
                       '修源宿主脚手架（top=0）→ rebuild/deploy → 复测' % (s_med, t_med), 2)
    scale_emp = None
    raw_by = {r['fixtureId']: r for r in (cal.get('rawRows') or [])}
    if applied != 0 and raw_by:
        svals = []
        for r in rows:
            raw0 = (raw_by.get(r['fixtureId']) or {}).get('targetHostTopEdge')
            if raw0 is not None and r['targetHostTopEdge'] is not None:
                es = L.empirical_scale(raw0, r['targetHostTopEdge'], applied)
                if es:
                    svals.append(es)
        if svals:
            scale_emp = round(statistics.median(svals), 3)

    rows_out = [{
        'fixtureId': r['fixtureId'],
        'sourceHostTopEdge': r['sourceHostTopEdge'],
        'targetHostTopEdge': r['targetHostTopEdge'],
        'deltaAfterCalibration': r['deltaAfterCalibration'],
        'appliedAlignPad': applied, 'alignPadProvenance': 'measured',
        'screenshotSize': r['sourceSize'] if r['sourceSize'] == r['targetSize'] else None,
        'sourceSize': r['sourceSize'], 'targetSize': r['targetSize'],
        'sourceStatusBarBottom': r['sourceStatusBarBottom'],
        'targetStatusBarBottom': r['targetStatusBarBottom'],
        'stable': {'source': r['sourceStable'], 'target': r['targetStable']},
        'scanFrom': scan_from,
    } for r in rows]
    receipt = {
        'roundId': paths.run_id, 'provenance': 'measured', 'detector': 'dark-ratio-row',
        'designPxScale': scale, 'designPxScaleEmpirical': scale_emp,
        'designPxScaleEvidence': '目标屏宽 device px / designWidthPx；'
                                 '复测轮以 (target_re−target_raw)/appliedPad 复核',
        'adjustmentPolicy': (cfg.get('alignment') or {}).get('startOrigin', {})
                            .get('calibration', {}).get('adjustmentPolicy', 'source-reference'),
        'thresholdPx': threshold, 'residualMaxPx': worst,
        'anchorsRaw': raw_anchors, 'anchorsResidual': anchors,
        'rows': rows_out,
        'sourceAdjustments': [],      # 源端产品/宿主零改动；如需调整只经评估脚手架并在此留痕
        'targetAdjustments': ((cfg.get('liveCapture') or {}).get('targetAdjustments') or []),
        'detectorSpec': {
            'method': 'dark-ratio-row（逐行深色占比）',
            'darkLuma': p['darkLuma'], 'ratioHit': p['ratioHit'],
            'ratioSustain': p['ratioSustain'], 'sustainRows': p['sustainRows'],
            'skipStatusRows': skip_eff,
            'skipProvenance': skip_prov,
            'skipPolicy': '仅复测轮（appliedPad>0）从起扫带扫；带优先级 '
                          'config 显式 > raw 轮实测（adaptive_skip_rows，歧义带内） > 默认兜底；'
                          '双端同型设备对称同跳，Δ 无偏',
            'note': 'first-non-white-row 被禁（SA3）',
        },
    }
    out = L.receipt_write(os.path.join(paths.receipts, 'start-origin-calibration.json'), receipt)
    for r in rows_out:
        mark = 'PASS' if abs(r['deltaAfterCalibration']) <= threshold else 'FAIL'
        print('  [%s] %s: source=%s target=%s Δ=%spx'
              % (mark, r['fixtureId'], r['sourceHostTopEdge'],
                 r['targetHostTopEdge'], r['deltaAfterCalibration']))
    print('  实测 scale=%s（声明 %s）· worst |Δ|=%spx（阈值 %s）'
          % (scale_emp, scale, worst, threshold))
    if worst <= threshold:
        print('  → %s\n  [PASS] 校准闭环完成；下一步 live_capture_batch.py 批量采集' % out)
        return 0
    if scale_emp is not None and abs(scale_emp - scale) / scale > 0.05:
        raw_deltas = [r.get('delta0') for r in (cal.get('rawRows') or [])
                      if r.get('delta0') is not None]
        if raw_deltas:
            pad2 = L.pad_from_delta(statistics.median(raw_deltas), scale_emp)
            if pad2 >= 0:
                cal.update({'alignPadDefault': pad2, 'designPxScale': scale_emp,
                            'padRevision': int(cal.get('padRevision') or 0) + 1,
                            'residualRetry': {'at': time.strftime('%Y-%m-%dT%H:%M:%S'),
                                              'measuredWorstPx': worst,
                                              'empiricalScale': scale_emp}})
                L.receipt_write(paths.calibration, cal)
                print('  [blocked] 残余超阈且实测 scale≠声明：已重算 alignPad=%s，'
                      '请 sync→rebuild→再复测' % pad2)
                return 2
    print('  [blocked] 残余超阈（未写 PASS 回执；禁止手改常量收敛）')
    return 2


if __name__ == '__main__':
    sys.exit(main())
