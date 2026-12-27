#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""边界分层诊断（只读）：模式分解 + 反事实 + bootstrap 分布 + κ 悖论解释。

定位：
  - **不参与门禁**，只把“边界态 κ 为什么达标/不达标”拆成可复核的数字；
  - 不读取任何既有评估目录；输入只来自本轮 `strict/rounds/r*/{kind}.full.jsonl`
    与 `strict/rejudge/report.json`；
  - 输出 `strict/boundary-diagnostics.json`，供报告/复核引用。

核心口径：
  * 边界态 = 任一 pass 判成“不确定态”（`fp: part/none/...`、`trk: part/miss`、
    `tc: blocked/pending/auto`）。`tc.fail` 是可判定负例，**不再计入边界**：
    否则边界层≈全体未通过项，95% fail 时 Pe≈Po，κ 会因悖论变为负值。
  * 每个分歧模式给出“若该模式按多数值收敛”的反事实 κ/CI，直接定位
    “哪一条规则的分歧在拉低 κ、拉低多少”；
  * bootstrap 给出均值/标准差/2.5%/97.5%/低于门槛的比例，解释 CI 下界。

用法：
  python3 boundary_diagnostics.py --rounds-dir <strict/rounds> \
      --report <strict/rejudge/report.json> --out <strict/boundary-diagnostics.json> \
      [--boot 500] [--seed 42] [--threshold 0.50] [--prevalence-cap 0.85]
  python3 boundary_diagnostics.py --self-test
"""
import argparse
import glob
import json
import math
import os
import random
import re
import sys
from collections import Counter

import confidence as CONF

try:
    import intra_round_rejudge as IR
    BOUNDARY_VALS = IR.BOUNDARY_VALS
    LEGACY_BOUNDARY_VALS = getattr(IR, 'LEGACY_BOUNDARY_VALS', {})
except Exception:                                        # 允许独立拷贝时降级
    BOUNDARY_VALS = {
        'fp': ('part', 'none', 'none-platform', 'none-dissolved'),
        'tc': ('blocked', 'pending', 'auto'),
        'trk': ('part', 'miss'),
    }
    LEGACY_BOUNDARY_VALS = {'tc': ('fail', 'blocked', 'pending', 'auto')}

FIELD = {'fp': 'status', 'tc': 'result', 'trk': 'status'}
KINDS = ('fp', 'tc', 'trk')


def die(msg):
    print(f'[boundary-diagnostics] FAIL {msg}', file=sys.stderr)
    sys.exit(2)


def log(msg):
    print(f'[boundary-diagnostics] {msg}', file=sys.stderr)


def _val(kind, row):
    v = row.get(FIELD[kind])
    return 'auto' if kind == 'tc' and v is None else v


def _round_key(path):
    m = re.search(r'/r(\d+)/', path.replace(os.sep, '/'))
    return int(m.group(1)) if m else 0


def load_rounds(rounds_dir):
    """返回 {kind: [id->row map, ...]}，按 r1/r2/r3 排序。"""
    out = {}
    for kind in KINDS:
        paths = sorted(glob.glob(os.path.join(rounds_dir, 'r*', f'{kind}.full.jsonl')),
                       key=_round_key)
        maps = []
        for p in paths:
            m = {}
            for line in open(p, encoding='utf-8'):
                if not line.strip():
                    continue
                r = json.loads(line)
                if r['id'] in m:
                    die(f'{p} 重复 id: {r["id"]}')
                m[r['id']] = r
            maps.append(m)
        if maps:
            out[kind] = maps
    return out


def _matrix(kind, maps):
    ids = sorted(set.intersection(*[set(m) for m in maps]))
    return ids, [[_val(kind, m[i]) for m in maps] for i in ids]


def _subset(ids, matrix, vals):
    keep = [(i, r) for i, r in zip(ids, matrix) if any(v in vals for v in r)]
    return [i for i, _ in keep], [r for _, r in keep]


def _round(x, n=4):
    return None if x is None else round(float(x), n)


def _kappa(matrix, vals):
    if not matrix:
        return None
    k = CONF.fleiss_kappa(matrix)
    if k is None and len({tuple(r) for r in matrix}) == 1:
        return 1.0
    return k


def _bootstrap(matrix, boot, seed, threshold):
    if not matrix:
        return None
    rows = sorted((list(r) for r in matrix), key=lambda r: tuple(str(x) for x in r))
    rng = random.Random(seed)
    vals, n = [], len(rows)
    for _ in range(boot):
        sample = [rows[rng.randrange(n)] for _ in range(n)]
        k = CONF.fleiss_kappa(sample)
        if k is not None:
            vals.append(k)
    if not vals:
        return None
    vals.sort()
    mean = sum(vals) / len(vals)
    sd = math.sqrt(sum((v - mean) ** 2 for v in vals) / len(vals))
    return {
        'reps': len(vals),
        'mean': _round(mean),
        'sd': _round(sd),
        'p2_5': _round(vals[int(0.025 * len(vals))]),
        'p97_5': _round(vals[min(len(vals) - 1, int(0.975 * (len(vals) - 1)))]),
        'belowThreshold': sum(1 for v in vals if v < threshold),
        'belowThresholdShare': _round(sum(1 for v in vals if v < threshold) / len(vals)),
        'threshold': threshold,
    }


def _reasons(maps, ids, pattern, kind):
    """取模式代表行的规则原因（只作归因，不参与统计）。"""
    reps = []
    last = maps[-1]
    for i in ids:
        row = last.get(i) or {}
        cur = tuple(_val(kind, m[i]) for m in maps if i in m)
        if cur == pattern:
            reps.append(row)
    notes = Counter((r.get('note') or '').strip() for r in reps if (r.get('note') or '').strip())
    details = Counter((r.get('detail') or '').strip() for r in reps
                      if (r.get('detail') or '').strip())
    return {
        'notes': [{'value': k, 'count': v} for k, v in notes.most_common(6)],
        'details': [{'value': k, 'count': v} for k, v in details.most_common(6)],
    }


def _patterns(kind, maps, ids, matrix, vals, threshold, boot, seed, cap):
    """模式分解 + 每模式反事实 + 全分歧收敛反事实。"""
    bids, bmat = _subset(ids, matrix, vals)
    counts = Counter(tuple(r) for r in bmat)
    base_k = _kappa(bmat, vals)
    rows = []
    for pattern, count in sorted(counts.items(), key=lambda kv: (-kv[1], kv[0])):
        maj = Counter(pattern).most_common(1)[0][0]
        unanimous = len(set(pattern)) == 1
        item = {'pattern': list(pattern), 'count': count,
                'share': _round(count / len(bmat)) if bmat else None,
                'unanimous': unanimous,
                'majority': maj,
                'outlierPasses': [] if unanimous else
                [f'p{i + 1}' for i, v in enumerate(pattern) if v != maj]}
        if not unanimous:
            cf = [[maj] * len(r) if tuple(r) == pattern else list(r) for r in bmat]
            cf_ids, cf_mat = _subset(bids, cf, vals)
            cf_k = _kappa(cf_mat, vals)
            cf_ci = CONF.bootstrap_kappa_ci(cf_mat, boot=boot, seed=seed) if cf_mat else None
            item['counterfactual'] = {
                'resolvedTo': maj,
                'items': len(cf_mat),
                'kappa': _round(cf_k),
                'deltaKappa': (_round(cf_k - base_k)
                               if cf_k is not None and base_k is not None else None),
                'kappaCI95': ([_round(cf_ci[0]), _round(cf_ci[1])] if cf_ci else None),
            }
            item['reasons'] = _reasons(maps, bids, pattern, kind)
        rows.append(item)
    # 把所有分歧条目收敛到各自多数值后的上界（仍按边界值重新分层）
    cf_all = [[Counter(r).most_common(1)[0][0]] * len(r) for r in bmat]
    cf_all_ids, cf_all_mat = _subset(bids, cf_all, vals)
    cf_all_k = _kappa(cf_all_mat, vals)
    cf_all_ci = CONF.bootstrap_kappa_ci(cf_all_mat, boot=boot, seed=seed) if cf_all_mat else None
    return {
        'boundaryValues': list(vals),
        'items': len(bmat),
        'disagreementItems': sum(1 for r in bmat if len(set(r)) > 1),
        'unanimousItems': sum(1 for r in bmat if len(set(r)) == 1),
        'kappa': _round(base_k),
        'kappaCI95': (lambda ci: [_round(ci[0]), _round(ci[1])] if ci else None)(
            CONF.bootstrap_kappa_ci(bmat, boot=boot, seed=seed) if bmat else None),
        'pairwiseAgreement': ({k: _round(v) for k, v in
                               CONF.pairwise_agreement(bmat).items()} if bmat else {}),
        'bootstrap': _bootstrap(bmat, boot, seed, threshold),
        'marginal': (lambda s: ({
            'po': s['po'], 'pe': s['pe'], 'kappa': s['kappa'],
            'ac1': s['ac1'], 'pabak': s['pabak'],
            'majority': s['majority'], 'majorityShare': s['majorityShare'],
            'prevalence': s['prevalence'],
            'admissible': bool(s['majorityShare'] < cap),
        }) if s else None)(CONF.marginal_skew(bmat) if bmat else None),
        'patterns': rows,
        'counterfactualAllUnanimous': {
            'items': len(cf_all_mat),
            'kappa': _round(cf_all_k),
            'kappaCI95': ([_round(cf_all_ci[0]), _round(cf_all_ci[1])] if cf_all_ci else None),
            'note': '把所有分歧条目按各自多数值收敛后的上界；用于定位规则分歧的总代价',
        },
    }


def _cross_check(kind, computed, report, seed):
    """与 rejudge/report.json 的同一分层核对，防止脚本与门禁口径漂移。"""
    detail = ((((report or {}).get('summary') or {}).get('kappaByStrataDetail') or {})
              .get(kind) or {}).get('boundary') or {}
    got = {'items': computed.get('items'), 'kappa': computed.get('kappa'),
           'kappaCI95': computed.get('kappaCI95')}
    exp = {'items': detail.get('items'), 'kappa': detail.get('kappa'),
           'kappaCI95': detail.get('kappaCI95')}
    ok = (got['items'] == exp['items'] and
          (got['kappa'] is None or exp['kappa'] is None
           or abs(float(got['kappa']) - float(exp['kappa'])) <= 5e-4) and
          (got['kappaCI95'] is None or exp['kappaCI95'] is None
           or all(abs(float(a) - float(b)) <= 5e-4
                  for a, b in zip(got['kappaCI95'], exp['kappaCI95']))))
    return {'ok': ok, 'computed': got, 'report': exp,
            'note': '诊断脚本按同一 BOUNDARY_VALS 重算；不等说明脚本与门禁口径漂移'}


def build_report(rounds_dir, report_path, boot=500, seed=42,
                 threshold=0.50, prevalence_cap=0.85):
    maps = load_rounds(rounds_dir)
    if not maps:
        die(f'未找到 round 文件: {rounds_dir}/r*/{{fp,tc,trk}}.full.jsonl')
    report = {}
    if report_path and os.path.exists(report_path):
        report = json.load(open(report_path, encoding='utf-8'))
    kinds, actions, notes = {}, [], []
    for kind in KINDS:
        if kind not in maps:
            continue
        ids, matrix = _matrix(kind, maps[kind])
        cur = _patterns(kind, maps[kind], ids, matrix, BOUNDARY_VALS[kind],
                        threshold, boot, seed, prevalence_cap)
        cur['definition'] = 'any-pass / non-decisive'
        cur['empty'] = cur['items'] == 0
        cur['crossCheck'] = _cross_check(kind, cur, report, seed)
        if cur['empty']:
            notes.append(
                f"{kind}: 新边界口径只收不确定态（{'/'.join(BOUNDARY_VALS[kind])}），"
                '本轮边界层为空。边界 κ 不可测，不等于“一致性完美”；'
                f"该项由总体 κ={((report.get('summary') or {}).get('kappaByKind') or {}).get(kind)} "
                '与 CI 裁决，报告中必须标 N/A。')
        legacy = None
        lvals = LEGACY_BOUNDARY_VALS.get(kind)
        if lvals and tuple(lvals) != tuple(BOUNDARY_VALS[kind]):
            legacy = _patterns(kind, maps[kind], ids, matrix, tuple(lvals),
                               threshold, boot, seed, prevalence_cap)
            legacy['definition'] = 'legacy any-pass（含 fail，仅诊断对照，不参与门禁）'
            legacy['empty'] = legacy['items'] == 0
            m = legacy.get('marginal') or {}
            if m:
                legacy['paradox'] = {
                    'triggered': bool(m.get('majorityShare') is not None
                                      and m['majorityShare'] >= prevalence_cap),
                    'rule': '多数类占比 ≥cap 时 Pe 接近 Po，κ 的分子趋近 0，'
                            '符号和大小都不再稳定（κ 悖论）',
                }
                if legacy['paradox']['triggered']:
                    notes.append(
                        f"{kind}: 旧边界口径把 fail 计入边界，{legacy['items']} 条中 "
                        f"{m['majorityShare']:.1%} 为 fail，Po={m['po']:.4f}、"
                        f"Pe={m['pe']:.4f}，κ={m['kappa']:.4f}（AC1={m['ac1']:.4f}）。"
                        '这是 κ 悖论（Pe≈Po），不代表判定随机；'
                        '新口径只保留 blocked/pending/auto，边界层为空时由总体 κ 裁决。')
        cur['legacy'] = legacy
        kinds[kind] = cur

        # 可执行结论（只描述“下一步该修什么”，不改变本轮结果）
        if cur['empty']:
            actions.append(
                f"{kind}: 新边界口径下无边界条目（N/A）；边界一致性不可测，"
                f"改由总体 κ={((report.get('summary') or {}).get('kappaByKind') or {}).get(kind)} "
                '与 CI 裁决。')
        else:
            ci = cur.get('kappaCI95') or [None, None]
            if ci[0] is not None and ci[0] < threshold:
                low = [p for p in cur['patterns']
                       if p.get('counterfactual') and p['counterfactual'].get('deltaKappa')]
                low.sort(key=lambda p: -p['counterfactual']['deltaKappa'])
                top = low[0] if low else None
                actions.append(
                    f"{kind}: 边界 κ={cur['kappa']}，CI 下界 {ci[0]} < {threshold}；"
                    + (f"最大单项分歧是 {top['pattern']} ×{top['count']}"
                       f"（收敛后 Δκ={top['counterfactual']['deltaKappa']:+.4f}），"
                       '应先修对应规则/证据，而不是下调门槛。' if top else
                       '分歧分散，需增加边界样本或 K。'))
            else:
                actions.append(
                    f"{kind}: 边界 κ={cur['kappa']}，CI 下界 {ci[0]} ≥ {threshold}；"
                    '点估计与区间同时达标，规则分歧未击穿门槛。')

    return {
        'contractVersion': 'mc-1',
        'formulaVersion': 'bd-1',
        'generatedBy': 'boundary_diagnostics.py',
        'inputs': {'roundsDir': rounds_dir, 'rejudgeReport': report_path,
                   'boot': boot, 'seed': seed, 'threshold': threshold,
                   'prevalenceCap': prevalence_cap,
                   'rounds': {k: len(v) for k, v in maps.items()}},
        'boundaryDefinition': 'any-pass',
        'kinds': kinds,
        'actions': actions,
        'notes': notes,
    }


def _write(path, obj):
    os.makedirs(os.path.dirname(os.path.abspath(path)) or '.', exist_ok=True)
    with open(path, 'w', encoding='utf-8') as f:
        json.dump(obj, f, ensure_ascii=False, indent=1)


def _self_test():
    """合成数据：验证模式计数、反事实、空边界与旧口径悖论。"""
    import tempfile
    with tempfile.TemporaryDirectory() as td:
        rounds = os.path.join(td, 'rounds')
        for pi in (1, 2, 3):
            d = os.path.join(rounds, f'r{pi}')
            os.makedirs(d, exist_ok=True)
            fp = ([{'id': f'F{n:03d}', 'status': 'none'} for n in range(10)] +
                  [{'id': f'P{n:03d}', 'status': ('part', 'part', 'full')[pi - 1]}
                   for n in range(17)] +
                  [{'id': f'N{n:03d}', 'status': ('none', 'part', 'part')[pi - 1]}
                   for n in range(3)])
            tc = ([{'id': f'T{n:03d}', 'result': 'fail'} for n in range(154)] +
                  [{'id': f'U{n:03d}', 'result': ('fail', 'fail', 'pass')[pi - 1]}
                   for n in range(23)] +
                  [{'id': 'V001', 'result': ('fail', 'pass', 'fail')[pi - 1]},
                   {'id': 'V002', 'result': ('fail', 'pass', 'pass')[pi - 1]}])
            trk = ([{'id': f'K{n:03d}', 'status': 'miss'} for n in range(5)] +
                   [{'id': f'L{n:03d}', 'status': ('part', 'part', 'ok')[pi - 1]}
                    for n in range(2)])
            for kind, rows in (('fp', fp), ('tc', tc), ('trk', trk)):
                with open(os.path.join(d, f'{kind}.full.jsonl'), 'w',
                          encoding='utf-8') as f:
                    for r in rows:
                        f.write(json.dumps(r, ensure_ascii=False) + '\n')
        rep = build_report(rounds, None, boot=120, seed=42,
                           threshold=0.50, prevalence_cap=0.85)
        fp = rep['kinds']['fp']
        assert fp['items'] == 30, fp['items']
        counts = {tuple(p['pattern']): p['count'] for p in fp['patterns']}
        assert counts[('part', 'part', 'full')] == 17, counts
        cf = next(p for p in fp['patterns'] if p['pattern'] == ['part', 'part', 'full'])
        assert cf['counterfactual']['deltaKappa'] > 0.5, cf['counterfactual']
        tc = rep['kinds']['tc']
        assert tc['items'] == 0 and tc['empty'] is True, tc['items']
        leg = tc['legacy']
        assert leg['items'] == 179 and leg['marginal']['kappa'] < 0, leg['marginal']
        assert leg['marginal']['majorityShare'] == 0.9516, leg['marginal']
        assert rep['notes'] and any('κ 悖论' in n for n in rep['notes']), rep['notes']
        assert any('边界 κ 不可测' in n for n in rep['notes']), rep['notes']
        # 输出可序列化
        _write(os.path.join(td, 'boundary-diagnostics.json'), rep)
        json.load(open(os.path.join(td, 'boundary-diagnostics.json'), encoding='utf-8'))
    print('[boundary-diagnostics] SELF-TEST PASS（模式分解/反事实/空边界/旧口径悖论）')
    return 0


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument('--rounds-dir', help='strict/rounds（含 r1/r2/r3）')
    ap.add_argument('--report', default=None, help='strict/rejudge/report.json（用于交叉核对）')
    ap.add_argument('--out', default=None)
    ap.add_argument('--boot', type=int, default=500)
    ap.add_argument('--seed', type=int, default=42)
    ap.add_argument('--threshold', type=float, default=0.50)
    ap.add_argument('--prevalence-cap', type=float, default=0.85)
    ap.add_argument('--self-test', action='store_true')
    a = ap.parse_args()
    if a.self_test:
        return _self_test()
    if not (a.rounds_dir and a.out):
        print('需要 --rounds-dir 与 --out（或 --self-test）', file=sys.stderr)
        return 2
    rep = build_report(a.rounds_dir, a.report, boot=a.boot, seed=a.seed,
                       threshold=a.threshold, prevalence_cap=a.prevalence_cap)
    _write(a.out, rep)
    for kind, v in rep['kinds'].items():
        print(f"[boundary-diagnostics] {kind}: items={v['items']} "
              f"kappa={v['kappa']} CI={v['kappaCI95']} empty={v['empty']}")
    log(f'写出 {a.out}')
    return 0


if __name__ == '__main__':
    sys.exit(main())
