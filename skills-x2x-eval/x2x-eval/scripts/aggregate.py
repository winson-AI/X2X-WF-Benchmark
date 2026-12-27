#!/usr/bin/env python3
"""维度聚合：均值 + 达标多数决（投票）+ 加权（methodology §3.7）。

用法：aggregate.py --config eval-config.json [--adjusted]

输入：metrics/metrics.json（或 metrics-adjusted.json）
输出：metrics/dimension-agg.json

口径：
  - 维度由 stateMatrix[].dimension 字段划分（缺省按 kind 分）
  - 均值口径：对阈值定位短板
  - 投票口径：达标状态数占比，判定"整体还原"
  - 加权综合：同类维度内均值、维度间按 weights.byDimension 加权
"""
import argparse
import json

import aggregation_policy as AP
import eval_lib as L
import metric_contract as MC

STRUCT_KEYS = ['textCharF1', 'dom', 'layout', 'layoutAligned', 'style', 'interaction']
VOTE_KEYS = ['ssim', 'lpips', 'textCharF1', 'dom', 'layout', 'style', 'interaction']


def passes(key, value, thr):
    if value is None:
        return None
    limits = MC.thresholds({'thresholds': thr})
    return MC.passes(MC.checked_value(key, value), MC.operator_for(key), limits[key]) if key in limits else None


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument('--config', required=True)
    ap.add_argument('--adjusted', action='store_true', help='使用白名单豁免后的指标')
    args = ap.parse_args()
    cfg = L.load_config(args.config)
    dirs = L.out_dirs(cfg)
    src = (f'{dirs["metrics"]}/metrics-adjusted.json' if args.adjusted
           else f'{dirs["metrics"]}/metrics.json')
    with open(src, encoding='utf-8') as stream:
        data = L.load_evidence(stream.read())
    policy = AP.verify(cfg, data)
    thr, wa = policy['thresholds'], policy['weightsComposite']
    by_dim_w = policy['weightsByDimension']
    rows = AP.by_state(data['perState'])
    states = AP.by_state(cfg['stateMatrix'])
    if not cfg.get('handoffProtocol'):
        for derived in L.derived_states(cfg, args.config):
            states.setdefault(derived['state'], derived)
    dims = {}
    for st, entry in states.items():
        dim = entry.get('dimension') or entry.get('kind') or entry.get('unit') or 'default'
        dims.setdefault(dim, []).append(st)
        if st in rows:
            rows[st]['composite'] = AP.composite(rows[st], wa)

    out = {}
    for dim, states in dims.items():
        agg = {}
        votes, coverage = {}, {}
        for k in VOTE_KEYS:
            vals = [MC.checked_value(k, rows[s][k]) for s in states
                    if s in rows and rows[s].get(k) is not None]
            n_pass = sum(MC.passes(v, MC.operator_for(k), thr[k]) for v in vals)
            coverage[k] = dict(planned=len(states), comparable=len(vals), passed=n_pass,
                               missing=len(states) - len(vals))
            if vals:
                agg[k] = L.raw_mean(vals)
                votes[k] = n_pass / len(vals)
        # Only complete states can contribute. Independent means have different denominators.
        scores = [rows[s]['composite'] for s in states if s in rows and rows[s]['composite'] is not None]
        if scores:
            agg['composite'] = agg['compositeAligned'] = L.raw_mean(scores)
        coverage['composite'] = dict(planned=len(states), comparable=len(scores),
                                     missing=len(states) - len(scores))
        agg.update(votes=votes, coverage=coverage,
                   insufficientEvidence=[k for k, c in coverage.items() if AP.insufficient(c)])
        out[dim] = agg

    # 维度间加权（composite 缺失的维度不入分母——N/A 不冒充 0 分）
    scored = {d: v for d, v in out.items() if isinstance(v.get('composite'), (int, float))}
    weights = {d: MC.number(by_dim_w.get(d, 1)) for d in scored}
    total = sum(weights.values())
    weighted = float(sum(weights[d] * MC.number(v['composite']) for d, v in scored.items()) / total) if total else None
    result = {**policy, 'dimensions': out,
              'weightedComposite': weighted,
              'unscoredDimensions': sorted(d for d in out if d not in scored),
              'source': src,
              'meanOrVote': '投票口径判定整体还原，均值口径定位短板；两者分歧时以投票为准'}
    path = f'{dirs["metrics"]}/dimension-agg.json'
    with open(path, 'w', encoding='utf-8') as stream:
        json.dump(result, stream, ensure_ascii=False, indent=1, allow_nan=False)
    for d, a in out.items():
        print(f'{d}: comp={a.get("composite")} votes(ssim/dom/layout)='
              f'{a["votes"].get("ssim")}/{a["votes"].get("dom")}/{a["votes"].get("layout")}')
    print('weighted composite:', weighted if weighted is not None else 'N/A（composite 维度缺失，见 unscoredDimensions）')


if __name__ == '__main__':
    main()
