#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""复现性核对：比对两次独立运行的核心判定与指标是否一致。

用法：
  python3 repro_check.py --a <first> --b <second> [--out strict/reproducibility-check.json]

判定口径（只看决策与指标，不看报告排版/绝对路径）：
  * strict/p3/{fp,tc,trk}.jsonl 逐字节 sha256；
  * strict/rejudge/report.json 的 summary：κ/AC1/unresolved/retention/dropRate；
  * strict/extraction-gate.json 的 ok 与 failures；
  * strict/acceptance-result.json 的 status；
  * functional/migration-eval.json 的 featureCoverage.point/ci95、
    behaviorEquivalence.all/autoDerivedShare、trackingAccuracy.aggregate、
    reliability.verdict。

退出码：0=一致；2=存在差异（差异逐项列出）。
`--self-test` 用同一目录自比，验证比较器本身可用。
"""
import argparse
import hashlib
import json
import os
import sys

P3 = ('fp', 'tc', 'trk')
SUM_KEYS = ('kappaByKind', 'kappaByStrata', 'ac1ByStrata',
            'unresolvedRateByKind', 'retentionByKind', 'dropRateByKind',
            'finalByKind')


def die(m):
    print(f'[repro] FAIL {m}', file=sys.stderr)
    sys.exit(2)


def load(path):
    if not os.path.exists(path):
        return None
    with open(path, encoding='utf-8') as f:
        return json.load(f)


def sha(path):
    if not os.path.exists(path):
        return None
    h = hashlib.sha256()
    with open(path, 'rb') as f:
        for b in iter(lambda: f.read(1 << 20), b''):
            h.update(b)
    return h.hexdigest()


def _decision_map(root, kind):
    path = os.path.join(root, f'strict/p3/{kind}.jsonl')
    out = {}
    if not os.path.exists(path):
        return out
    for line in open(path, encoding='utf-8'):
        line = line.strip()
        if not line or line.startswith('#'):
            continue
        row = json.loads(line)
        key = row.get('featureKey') or row.get('id')
        val = row.get('result') if kind == 'tc' else row.get('status')
        out[key] = val
    return out


def core(root, by='byte'):
    rep = load(os.path.join(root, 'strict/rejudge/report.json')) or {}
    su = rep.get('summary') or {}
    me = load(os.path.join(root, 'functional/migration-eval.json')) or {}
    env = me.get('metricEnvelope') or {}
    gate = load(os.path.join(root, 'strict/extraction-gate.json')) or {}
    ar = load(os.path.join(root, 'strict/acceptance-result.json')) or {}
    fc = env.get('featureCoverage') or {}
    be = env.get('behaviorEquivalence') or {}
    tm = env.get('trackingAccuracy') or {}
    return {
        'p3': ({k: _decision_map(root, k) for k in P3} if by == 'featureKey'
               else {k: sha(os.path.join(root, f'strict/p3/{k}.jsonl')) for k in P3}),
        'summary': {k: su.get(k) for k in SUM_KEYS},
        'gate': {'ok': gate.get('ok'), 'failures': gate.get('failures')},
        'status': ar.get('status'),
        'metrics': {
            'coveragePoint': fc.get('point'),
            'coverageCI95': fc.get('ci95'),
            'behaviorEquivalence': be.get('all'),
            'autoDerivedShare': be.get('autoDerivedShare'),
            'trackingAggregate': (tm.get('aggregate') or {}).get('point'),
            'reliability': (env.get('reliability') or {}).get('verdict'),
        },
    }


def compare(a, b, by='byte'):
    ca, cb = core(a, by), core(b, by)
    diffs = []

    def walk(path, x, y):
        if isinstance(x, dict) and isinstance(y, dict):
            for k in sorted(set(x) | set(y)):
                walk(f'{path}.{k}' if path else k, x.get(k), y.get(k))
        elif x != y:
            diffs.append({'field': path, 'a': x, 'b': y})

    walk('', ca, cb)
    return {'a': a, 'b': b, 'compareBy': by, 'identical': not diffs,
            'diffs': diffs, 'core': ca}


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument('--a')
    ap.add_argument('--b')
    ap.add_argument('--out')
    ap.add_argument('--by', default='byte', choices=['byte', 'featureKey'],
                    help='byte=逐字节比 p3；featureKey=按内容身份比判定（跨 ID 编排）')
    ap.add_argument('--self-test', action='store_true')
    a = ap.parse_args()
    if a.self_test:
        return _self_test()
    if not a.a or not a.b:
        die('需要 --a 与 --b')
    for d in (a.a, a.b):
        if not os.path.isdir(d):
            die(f'目录不存在: {d}')
    r = compare(os.path.abspath(a.a), os.path.abspath(a.b), a.by)
    if a.out:
        os.makedirs(os.path.dirname(os.path.abspath(a.out)) or '.', exist_ok=True)
        json.dump(r, open(a.out, 'w', encoding='utf-8'), ensure_ascii=False, indent=1)
    print(f"[repro] {'IDENTICAL' if r['identical'] else 'DRIFT'} "
          f"by={r['compareBy']} diffs={len(r['diffs'])}")
    for d in r['diffs'][:20]:
        print(f"  - {d['field']}: {d['a']!r} != {d['b']!r}")
    return 0 if r['identical'] else 2


def _self_test():
    import tempfile
    with tempfile.TemporaryDirectory() as td:
        for sub in ('strict/p3', 'strict/rejudge', 'strict', 'functional'):
            os.makedirs(os.path.join(td, sub), exist_ok=True)
        for k in P3:
            open(os.path.join(td, f'strict/p3/{k}.jsonl'), 'w').write(
                json.dumps({'id': k}) + '\n')
        json.dump({'summary': {'kappaByKind': {'fp': 0.8}, 'finalByKind': {'fp': 1}}},
                  open(os.path.join(td, 'strict/rejudge/report.json'), 'w'))
        json.dump({'ok': True, 'failures': []},
                  open(os.path.join(td, 'strict/extraction-gate.json'), 'w'))
        json.dump({'status': 'PASS'},
                  open(os.path.join(td, 'strict/acceptance-result.json'), 'w'))
        json.dump({'metricEnvelope': {
            'featureCoverage': {'point': 0.4, 'ci95': [0.4, 0.5]},
            'behaviorEquivalence': {'all': 0.25, 'autoDerivedShare': 0.0},
            'trackingAccuracy': {'aggregate': {'point': 0.1}},
            'reliability': {'verdict': 'PASS'}}},
            open(os.path.join(td, 'functional/migration-eval.json'), 'w'))
        for by in ('byte', 'featureKey'):
            r = compare(td, td, by)
            assert r['identical'] and not r['diffs'], r
    print('[repro] SELF-TEST PASS（p3/summary/gate/status/metrics 逐项比较）')
    return 0


if __name__ == '__main__':
    sys.exit(main())
