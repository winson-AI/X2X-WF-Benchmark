#!/usr/bin/env python3
"""实拍轮前置 L3 · 锚选型验证探测（深色顶缘画像 → receipts/anchor-selection.json）。

起点校准（live_capture_start_origin.py）必须用**本次测量合格**的锚 fixture，
禁止按组件名/其他轮次印象指定：本脚本把 mock-set 候选（默认 unit 过滤）逐个在
指定端（默认目标端——pad 施加端）冷启渲染，测前若干行「深色占比逐行画像」，
按门槛（y0≥ratioHit 且持续 sustainRows 行≥ratioSustain）判合格，
产出 anchorsRaw / anchorsResidual 两份锚清单（start-alignment.md P0.5 的输入）。

纪律：
  - 浅色顶缘卡 / 持续动画卡**不得作校准锚**（动画会破坏稳定性与顶缘判定）；
    合格不足 2 个即 fail-closed（blocked），报告留分母，不放宽门槛凑锚。
  - 探测命令全部来自 config.liveCapture（launchTemplate / device / settle），
    本脚本零硬编码仓库/设备/宿主。
  - 输出回执 provenance=measured、roundId=本轮，供 start_alignment_gate SA2 消费。

用法：
  python3 live_capture_anchor_probe.py --config <eval-config.json>
      [--end target] [--only fidA,fidB] [--settle 9] [--dry-run]
退出码：0=合格锚≥2 且回执落盘 / 2=blocked / 1=运行错误。
"""
import argparse
import json
import os
import sys
import time

HERE = os.path.dirname(os.path.abspath(__file__))
if HERE not in sys.path:
    sys.path.insert(0, HERE)
import live_capture_lib as L


def candidates(paths, cfg, unit_filter):
    out = []
    if not os.path.isdir(paths.fixtures):
        L.fail('mock-set/fixtures 不存在：%s（先生成 mock 集）' % paths.fixtures)
    for f in sorted(os.listdir(paths.fixtures)):
        if not f.endswith('.json'):
            continue
        try:
            d = json.load(open(os.path.join(paths.fixtures, f), encoding='utf-8'))
        except Exception:
            continue
        if unit_filter and d.get('unit') not in unit_filter:
            continue
        out.append((d.get('id') or os.path.splitext(f)[0], d.get('unit', '')))
    if not out:
        L.fail('候选 fixture 为空（unit 过滤=%s）' % unit_filter)
    return out


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument('--config', required=True)
    ap.add_argument('--end', default='target', choices=['source', 'target'])
    ap.add_argument('--only', default='')
    ap.add_argument('--unit', default='card',
                    help='逗号分隔 unit 过滤；空串=全部（默认 card：顶缘画像最稳）')
    ap.add_argument('--settle', type=float, default=None)
    ap.add_argument('--dry-run', action='store_true')
    args = ap.parse_args()

    cfg = L.load_json(args.config)
    paths = L.RoundPaths(cfg, args.config)
    p = L.live_params(cfg, args.end)
    if args.unit:
        unit_filter = set(x for x in args.unit.split(',') if x)
    else:
        unit_filter = set()
    cands = ([((f, '') ) for f in args.only.split(',') if f] if args.only
             else candidates(paths, cfg, unit_filter))
    ee = L.end_cfg(cfg, args.end)
    dev = ee.get('device') or L.fail('liveCapture.ends.%s.device 缺失' % args.end)
    settle = args.settle if args.settle is not None else float(ee.get('probeSettleSec', 9.0))

    if args.dry_run:
        print('[dry-run] end=%s device=%s 候选=%d fixtures=%s'
              % (args.end, dev, len(cands), paths.fixtures))
        for fid, unit in cands[:5]:
            vars_ = L.launch_vars(cfg, paths, args.end, fid, unit)
            tmpl = (ee.get('launchTemplates') or {}).get('fixture') or ee.get('launchTemplate') or ''
            print('   %s → %s' % (fid, L.render_launch(tmpl, vars_)[:120]))
        return 0

    probe_dir = os.path.join(paths.root, 'calibration')
    os.makedirs(probe_dir, exist_ok=True)
    rows = []
    for fid, unit in cands:
        L.logcat_clear(cfg, dev)
        L.launch(cfg, paths, args.end, fid, unit)
        png = os.path.join(probe_dir, 'anchorprobe-%s.png' % fid)
        # 按媒体就绪、绑定与帧稳定性取证，超时保留最后观测帧。
        try:
            _stable, _waited, _content, _info = L.wait_stable_ex(
                cfg, paths, args.end, png, settle_min=settle,
                timeout_max=float(ee.get('stableTimeoutSec', 45) or 45))
            print('    [settle] %s stable=%s waited=%.1fs contentRun=%s mode=%s'
                  % (fid, _stable, _waited, _content, _info.get('settleMode')))
        except Exception as _e:
            print('    [settle] %s wait_stable_ex 失败：%s（回退固定 settle %.1fs）'
                  % (fid, _e, settle))
            time.sleep(settle)
            L.screencap(cfg, dev, png)
        ratios, w, h = L.row_dark_ratios(png, p['darkLuma'])
        if ratios is None:
            rows.append({'fixtureId': fid, 'ok': False, 'error': 'screenshot failed'})
            print('  %-40s --  截图失败 ✗' % fid)
            continue
        head = [round(float(ratios[y]), 4) for y in range(48)]
        ok = (head[0] >= p['ratioHit']
              and all(head[y] >= p['ratioSustain'] for y in range(1, int(p['sustainRows']) + 1)))
        rows.append({'fixtureId': fid, 'y0': head[0], 'rowsHead': head, 'ok': bool(ok),
                     'png': os.path.relpath(png, paths.root)})
        print('  %-40s y0=%.3f  %s' % (fid, head[0], '✓ 合格' if ok else '✗'))

    ok_rows = sorted([r for r in rows if r.get('ok')], key=lambda r: -r['y0'])
    if len(ok_rows) < 2:
        L.receipt_write(os.path.join(paths.receipts, 'anchor-selection.json'), {
            'roundId': paths.run_id, 'provenance': 'measured', 'verdict': 'BLOCKED',
            'reason': '合格深色顶缘锚 <2', 'detector': 'dark-ratio-row',
            'params': {k: p[k] for k in ('darkLuma', 'ratioHit', 'ratioSustain', 'sustainRows')},
            'candidates': rows})
        L.fail('合格锚不足 2 个（见 receipts/anchor-selection.json）：'
               '浅色/动画顶缘卡不得入锚，先补 mock 或换候选', 2)

    raw = [r['fixtureId'] for r in ok_rows[:2]]
    residual = [r['fixtureId'] for r in ok_rows[2:5]] or list(raw)
    receipt = {
        'roundId': paths.run_id, 'provenance': 'measured',
        'detector': 'dark-ratio-row',
        'params': {k: p[k] for k in ('darkLuma', 'ratioHit', 'ratioSustain', 'sustainRows')},
        'probeEnd': args.end,
        'candidates': rows,
        'anchorsRaw': raw, 'anchorsResidual': raw + residual,
        'selectionRule': '合格卡（y0≥ratioHit 且持续 sustainRows 行）按 y0 降序取前 2 为测量锚；'
                         '其后 ≤3 个为复测交叉锚；不足则复测锚=测量锚（同锚复测）',
    }
    out = L.receipt_write(os.path.join(paths.receipts, 'anchor-selection.json'), receipt)
    print('  测量轮锚 = %s' % raw)
    print('  复测交叉锚 = %s' % receipt['anchorsResidual'])
    print('  → %s' % out)
    return 0


if __name__ == '__main__':
    sys.exit(main())
