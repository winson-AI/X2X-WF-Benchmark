#!/usr/bin/env python3
"""使用同一组输入生成两端绑定。每端可选 JSON 或导出 FIXTURES 的 TS 模块。
通过 liveCapture.bindings.<side>.path 和 format 指定输出，仅写评估副本。
"""
import argparse
import hashlib
import json
import os
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
if HERE not in sys.path:
    sys.path.insert(0, HERE)
import live_capture_lib as L

DEFAULT_TS_PREFIX = ('/* x2x-eval fixtures_sync 自动生成 · 勿手改。fixture 身份与 '
                     'mock-set/fixtures/*.json 同字节同哈希；after=刷新后数据；'
                     'alignPad=宿主起点校准（mock-set/calibration.json 实测规范源）。 */\n'
                     'export const FIXTURES: Record<string, any> = ')


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument('--config', required=True)
    ap.add_argument('--dry-run', action='store_true')
    args = ap.parse_args()

    cfg = L.load_json(args.config)
    paths = L.RoundPaths(cfg, args.config)
    lc = cfg.get('liveCapture') or {}
    bind = lc.get('bindings') or {}
    paths_by_side = {}
    for side in ('source', 'target'):
        spec = bind.get(side) or {}
        path = spec.get('path')
        if not path or spec.get('format', 'json') not in ('json', 'ts'):
            L.fail(f'liveCapture.bindings.{side} 需要 path 和有效的 format (json/ts)')
        paths_by_side[side] = os.path.abspath(os.path.join(paths.art, path))
    src_path, tgt_path = paths_by_side['source'], paths_by_side['target']
    if os.path.realpath(src_path) == os.path.realpath(tgt_path):
        L.fail('两端绑定文件必须独立')

    # ---- calibration 规范源校验（fail-closed） ----
    if not os.path.exists(paths.calibration):
        L.fail('mock-set/calibration.json 不存在：先跑 live_capture_start_origin.py --init')
    cal = L.load_json(paths.calibration)
    if cal.get('roundId') != paths.run_id:
        L.fail('calibration roundId=%r 非本轮 %r' % (cal.get('roundId'), paths.run_id))
    phase, prov = cal.get('phase'), cal.get('provenance')
    if phase == 'raw-measure':
        if prov != 'pre-calibration-zero' or cal.get('alignPadDefault') != 0:
            L.fail('raw-measure 轮必须 provenance=pre-calibration-zero 且 alignPadDefault=0')
    elif phase == 'calibrated':
        if prov != 'measured':
            L.fail('calibrated 轮 provenance=%r 非法（唯一合法 measured）' % prov)
    else:
        L.fail('calibration phase=%r 非法' % phase)
    pad_default = cal.get('alignPadDefault')
    if not isinstance(pad_default, (int, float)) or pad_default < 0:
        L.fail('calibration.alignPadDefault=%r 非法' % pad_default)
    pad_by = cal.get('alignPadByFixture') or {}

    # ---- fixtures + after 装配 ----
    if not os.path.isdir(paths.fixtures):
        L.fail('mock-set/fixtures 不存在：%s' % paths.fixtures)
    entries, order = {}, []
    for f in sorted(os.listdir(paths.fixtures)):
        if not f.endswith('.json'):
            continue
        d = L.load_json(os.path.join(paths.fixtures, f))
        fid = d.get('id')
        if fid != os.path.splitext(f)[0]:
            L.fail('fixture id=%r 与文件名 %s 不一致（身份锚定失败）' % (fid, f))
        if fid in entries:
            L.fail('fixture id 重复：%s' % fid)
        d['inputSha256'] = hashlib.sha256(
            open(os.path.join(paths.fixtures, f), 'rb').read()).hexdigest()
        af = os.path.join(paths.after, fid + '.json')
        if os.path.exists(af):
            a = L.load_json(af)
            if not (a.get('dto') is not None and a.get('afterInputSha256')):
                L.fail('after/%s.json 缺 dto/afterInputSha256' % fid)
            d['after'] = {'dto': a['dto'],
                          'afterInputSha256': a['afterInputSha256'],
                          'afterProvenance': a.get('afterProvenance', 'synthetic')}
        pad = pad_by.get(fid, pad_default)
        if not isinstance(pad, (int, float)) or pad < 0:
            L.fail('fixture %s alignPad=%r 非法' % (fid, pad))
        d['alignPad'] = pad
        entries[fid] = d
        order.append(fid)
    if not order:
        L.fail('fixtures 目录为空')

    payload = json.dumps(entries, ensure_ascii=False, separators=(',', ':'))

    if args.dry_run:
        print('[dry-run] fixtures=%d（含 after %d）alignPad default=%s byFixture=%d'
              % (len(order), sum(1 for e in entries.values() if 'after' in e),
                 pad_default, len(pad_by)))
        print('  target → %s' % tgt_path)
        print('  source → %s' % src_path)
        return 0

    for side, dest in paths_by_side.items():
        prefix = DEFAULT_TS_PREFIX if bind[side].get('format') == 'ts' else ''
        os.makedirs(os.path.dirname(dest), exist_ok=True)
        with open(dest, 'w', encoding='utf-8') as f:
            f.write(prefix + payload + '\n')

    print('  fixtures: %d entries (%d with after) → %s / %s'
          % (len(order), sum(1 for e in entries.values() if 'after' in e),
             tgt_path, src_path))
    print('  target sha: %s' % L.sha256_file(tgt_path)[:16])
    print('  source sha: %s' % L.sha256_file(src_path)[:16])
    print('  下一步：python3 binding_proof.py --config %s'
          '   # 生成 mock-set/binding-proof.json（静态绑定证明 N/N）' % args.config)
    print('  然后：双端 rebuild/deploy；calibrated 轮后复跑 live_capture_start_origin.py --measure')
    return 0


if __name__ == '__main__':
    sys.exit(main())
