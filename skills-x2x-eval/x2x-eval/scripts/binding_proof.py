#!/usr/bin/env python3
"""逐项校验两端绑定文件的 DTO、输入哈希、校准值与交互数据。
两端均接受 JSON 或导出 FIXTURES 的模块。CLI 路径优先于配置。
"""
import argparse
import datetime
import hashlib
import json
import os
import sys

RULE = '静态绑定证明：双端绑定同一份输入'


def _load(path):
    with open(path, encoding='utf-8') as f:
        return json.load(f)


def _file_sha(path):
    with open(path, 'rb') as f:
        return hashlib.sha256(f.read()).hexdigest()


def _canon_sha(dto):
    canon = json.dumps(dto, sort_keys=True, ensure_ascii=False, separators=(',', ':'))
    return hashlib.sha256(canon.encode('utf-8')).hexdigest()


def parse_fixtures(path):
    """解析 JSON 或模块 内联的 FIXTURES JSON 字面量（自动生成文件，= 后为纯 JSON）。"""
    with open(path, encoding='utf-8') as f:
        txt = f.read()
    if txt.lstrip().startswith('{'):
        return json.loads(txt)
    i = txt.find('export const FIXTURES')
    if i < 0:
        raise ValueError(f'{path}: 未找到 export const FIXTURES')
    j = txt.find('=', i)
    if j < 0:
        raise ValueError(f'{path}: FIXTURES 赋值缺失')
    body = txt[j + 1:].strip().rstrip(';').strip()
    return json.loads(body)


def _resolve_paths(cfg, args, existing):
    binding = (cfg.get('dataContract') or {}).get('binding') or {}
    import live_capture_lib as L
    art = L.RoundPaths(cfg, args.config).art
    bindings = (cfg.get('liveCapture') or {}).get('bindings') or {}

    def resolve(side):
        path = (bindings.get(side) or {}).get('path')
        return (getattr(args, side) or binding.get(side) or (path and os.path.join(art, path))
                or (existing or {}).get(side + 'Binding'))

    src, tgt = resolve('source'), resolve('target')
    return src, tgt


def compute(cfg_path, src_path, tgt_path):
    cfg = _load(cfg_path)
    run = cfg.get('run') or {}
    import live_capture_lib as L
    paths = L.RoundPaths(cfg, cfg_path)
    ms_dir = paths.mock_set
    mock = _load(paths.manifest)
    cal = _load(paths.calibration)

    src_fx = parse_fixtures(src_path)
    tgt_fx = parse_fixtures(tgt_path)

    after_sha = {a.get('id'): a.get('afterInputSha256')
                 for a in (mock.get('after') or []) if isinstance(a, dict)}
    pad_default = cal.get('alignPadDefault')
    pad_by_fx = cal.get('alignPadByFixture') or {}

    rows, all_equal = [], bool(mock.get('fixtures')) and not os.path.samefile(src_path, tgt_path)
    for f in (mock.get('fixtures') or []):
        if not (isinstance(f, dict) and f.get('id')):
            all_equal = False
            continue
        fid = f['id']
        if fid not in src_fx or fid not in tgt_fx:
            all_equal = False
            continue
        cs, ct = _canon_sha(src_fx[fid].get('dto')), _canon_sha(tgt_fx[fid].get('dto'))
        # 口径（与既有回执一致）：页面 fixture 走冻结 replay 数据，不进双端内联对账，记 null；
        # 其余 fixture 双端 canonical dto 逐条全等才计入 allEqual。
        is_page = f.get('unit') == 'page'
        if not is_page and cs != ct:
            all_equal = False
        fx_file = os.path.join(paths.fixtures, fid + '.json')
        try:
            input_sha = _file_sha(fx_file)
        except OSError:
            input_sha = None
            all_equal = False
        if not is_page and input_sha:
            expected_dto = _canon_sha(_load(fx_file).get('dto'))
            for entry in (src_fx[fid], tgt_fx[fid]):
                if (entry.get('inputSha256') != input_sha or _canon_sha(entry.get('dto')) != expected_dto
                        or entry.get('alignPad') != pad_by_fx.get(fid, pad_default)
                        or (entry.get('after') or {}).get('afterInputSha256') != after_sha.get(fid)):
                    all_equal = False
        rows.append({
            'fixtureId': fid,
            'unit': f.get('unit'),
            'kind': f.get('kind'),
            'inputSha256': input_sha,
            'dtoCanonicalSha256': None if is_page else ct,
            'afterInputSha256': after_sha.get(fid),
            'alignPad': pad_by_fx.get(fid, pad_default),
            'alignPadProvenance': cal.get('provenance'),
        })

    doc = {
        'run': str(run.get('id') or 'eval'),
        'generatedAt': datetime.datetime.now().strftime('%Y-%m-%d'),
        'rule': RULE,
        'targetBinding': os.path.abspath(tgt_path),
        'targetSha256': _file_sha(tgt_path),
        'sourceBinding': os.path.abspath(src_path),
        'sourceSha256': _file_sha(src_path),
        'fixtures': len(rows),
        'fixturesWithAfter': sum(1 for r in rows if r['afterInputSha256']),
        'calibration': {
            'source': paths.calibration,
            'roundId': cal.get('roundId'),
            'phase': cal.get('phase'),
            'provenance': cal.get('provenance'),
            'detector': cal.get('detector'),
            'alignPadDefault': pad_default,
            'alignPadByFixtureCount': len(pad_by_fx),
        },
        'allEqual': all_equal,
        'rows': rows,
    }
    return doc, ms_dir


def check(doc, existing):
    if not existing or not doc.get('allEqual') or doc['run'] != existing.get('run'):
        return False
    if (doc.get('allEqual') != existing.get('allEqual')
            or doc.get('fixtures') != existing.get('fixtures')
            or doc.get('fixturesWithAfter') != existing.get('fixturesWithAfter')
            or doc.get('targetSha256') != existing.get('targetSha256')
            or doc.get('sourceSha256') != existing.get('sourceSha256')):
        return False
    e_rows = {r.get('fixtureId'): r for r in (existing.get('rows') or [])}
    for r in (doc.get('rows') or []):
        e = e_rows.get(r['fixtureId'])
        if not e:
            return False
        for k in ('inputSha256', 'dtoCanonicalSha256', 'afterInputSha256', 'alignPad'):
            if r.get(k) != e.get(k):
                return False
    return True


def main():
    ap = argparse.ArgumentParser(description='双端 fixture 绑定证明（binding-proof）机械化生产者')
    ap.add_argument('--config', required=True)
    ap.add_argument('--source', help='源端绑定文件')
    ap.add_argument('--target', help='目标端绑定文件')
    ap.add_argument('--out', default=None, help='默认 <mockSet>/binding-proof.json')
    ap.add_argument('--check', action='store_true', help='与既有 binding-proof.json 比对，不一致退出码 2')
    args = ap.parse_args()

    cfg = _load(args.config)
    import live_capture_lib as L
    ms_dir = L.RoundPaths(cfg, args.config).mock_set
    out = args.out or os.path.join(ms_dir, 'binding-proof.json')
    existing = None
    if os.path.exists(out):
        try:
            existing = _load(out)
        except Exception:
            existing = None

    src, tgt = _resolve_paths(cfg, args, existing)
    if not (src and tgt and os.path.exists(src) and os.path.exists(tgt)):
        print(f'绑定文件缺失：source={src} target={tgt}\n'
              '（指定 --source/--target，或在 config dataContract.binding.{source,target} 配置）',
              file=sys.stderr)
        return 1

    doc, _ = compute(args.config, src, tgt)

    if args.check:
        ok = check(doc, existing)
        print(f"fixtures {doc['fixtures']} allEqual={doc['allEqual']} · 与既有 binding-proof 比对: "
              f"{'PASS' if ok else 'FAIL'}")
        return 0 if ok else 2

    with open(out, 'w', encoding='utf-8') as f:
        json.dump(doc, f, ensure_ascii=False, indent=1)
    print(json.dumps({'out': out, 'fixtures': doc['fixtures'],
                      'allEqual': doc['allEqual']}, ensure_ascii=False))
    return 0 if doc['allEqual'] else 2


if __name__ == '__main__':
    sys.exit(main())
