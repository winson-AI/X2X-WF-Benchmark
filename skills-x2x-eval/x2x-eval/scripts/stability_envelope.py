#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""跨轮指标稳定 / 复现 / 鲁棒包络（stability envelope）。

问题：多次评估的百分比差异，可能来自实现变化，也可能来自分母枚举、判定边界、
口径选择或小样本噪声。把这些混在一起相减，就会把评估器方差误读成业务进退。

本脚本不重算 P3 指标，只消费已冻结的产物，机械回答三件事：

  1. 复现性：同内容是否同摘要？同路径双跑是否同 manifest？ID 置换是否改变指标？
  2. 稳定性：只有在同 scope + 同分母 + 同判定策略的轮次之间才计算轮间方差；
     不同分母的跨轮差异标 DESCRIPTIVE_ONLY，不冒充重复测量。
  3. 鲁棒性：四口径包络宽度、口径方向是否一致、弱映射敏感性、判定策略敏感度。

关键区分（否则会把「评估器迭代」误读成「重复抽样」）：
  - contentDigest  内容身份摘要：同内容不同 ID 应相同；
  - identityDigest 身份集合摘要：featureKey 集合；
  - decisionDigest 判定摘要：同一身份下的状态分布；
  - manifestDigest 运行字节摘要：同路径同 ID 双跑应相同，ID 置换后可变。

输入：若干轮次目录（含 functional/migration-eval.json，可选 run-manifest.json /
rejudge/report.json / enum/gate.json）或一份 rounds.json。

用法：
  stability_envelope.py --round a=pathA --round b=pathB --out report.json --md report.md
  stability_envelope.py --rounds rounds.json --config stability.json --strict
  stability_envelope.py --self-test
"""
import argparse
import json
import math
import os
import statistics as st
import sys
import tempfile

DEFAULT_CONFIG = {
    'minRounds': 2,
    'minDenominator': 20,
    'tolerance': {
        'coverageStrict': 0.05,
        'coverageLoose': 0.05,
        'behaviorEquivalence': 0.05,
        'trackingStrict': 0.05,
        'trackingLoose': 0.05,
    },
    'maxCv': {
        'coverageStrict': 0.10,
        'coverageLoose': 0.10,
        'behaviorEquivalence': 0.12,
        'trackingStrict': 0.15,
        'trackingLoose': 0.15,
    },
    'minKappa': 0.60,
    'minBoundaryKappa': 0.50,
    'maxUnresolved': 0.05,
    'minEffectiveK': 3,
    'caliberTolerance': 0.10,
    'requireEnumeration': True,
    'requireIdentity': True,
    'expectations': {},
}

METRICS = ('coverageStrict', 'coverageLoose', 'behaviorEquivalence',
           'trackingStrict', 'trackingLoose')


def die(msg):
    print(f'[stability] FAIL {msg}', file=sys.stderr)
    sys.exit(2)


def log(msg):
    print(f'[stability] {msg}', file=sys.stderr)


def _read_json(path, what, required=True):
    if not os.path.exists(path):
        if required:
            die(f'{what} 不存在: {path}')
        return None
    try:
        with open(path, encoding='utf-8') as f:
            obj = json.load(f)
    except json.JSONDecodeError as e:
        die(f'{what} JSON 解析失败: {e}')
    if not isinstance(obj, dict):
        die(f'{what} 必须是 JSON 对象')
    return obj


def wilson(k, n, z=1.96):
    if not n or k is None:
        return None
    p = k / n
    d = 1 + z * z / n
    c = (p + z * z / (2 * n)) / d
    h = z * math.sqrt(p * (1 - p) / n + z * z / (4 * n * n)) / d
    return [round(max(0.0, c - h), 5), round(min(1.0, c + h), 5)]


def normal_ci(p, n, z=1.96):
    if not n or p is None:
        return None
    h = z * math.sqrt(max(0.0, p * (1 - p)) / n)
    return [round(max(0.0, p - h), 5), round(min(1.0, p + h), 5)]


def ci_half(ci):
    return None if not ci else round((ci[1] - ci[0]) / 2.0, 5)


def mdd80(p, n, z_alpha=1.96, z_beta=0.8416):
    """两个独立比例、80% power、双侧 α=.05 的最小可检测差。"""
    if not n or p is None:
        return None
    return round((z_alpha + z_beta) * math.sqrt(2 * p * (1 - p) / n), 5)


def _metric(key, value, n=None, k=None, ci=None):
    return {'value': value, 'n': n, 'k': k, 'ci95': ci}


def _calibers(report):
    """优先用报告里的四口径包络；老轮次没有 envelope 时只回填三项，加权留空。"""
    fc = report.get('featureCoverage') or {}
    env = (((report.get('metricEnvelope') or {}).get('featureCoverage')
            or {}).get('calibers') or {})
    if env:
        return {
            'strict': env.get('strict', fc.get('ratioStrict')),
            'loose': env.get('loose', fc.get('ratioLoose')),
            'exPlatform': env.get('exPlatform', fc.get('ratioStrictExPlatform')),
            'weighted': env.get('weighted'),
        }
    return {
        'strict': fc.get('ratioStrict'),
        'loose': fc.get('ratioLoose'),
        'exPlatform': fc.get('ratioStrictExPlatform'),
        'weighted': None,
    }


def load_round(label, path):
    report = _read_json(os.path.join(path, 'functional', 'migration-eval.json'),
                        f'{label} migration-eval')
    fc, be, tr = report['featureCoverage'], report['behaviorEquivalence'], report['trackingParity']
    meas = report.get('measurement') or {}
    rec = {
        'label': label,
        'path': os.path.abspath(path),
        'report': report,
        'measurement': meas,
        'metrics': {
            'coverageStrict': _metric('coverageStrict', fc.get('ratioStrict'),
                                      fc.get('denominator'), fc.get('full'),
                                      wilson(fc.get('full'), fc.get('denominator'))),
            'coverageLoose': _metric('coverageLoose', fc.get('ratioLoose'),
                                     fc.get('denominator'), None,
                                     normal_ci(fc.get('ratioLoose'), fc.get('denominator'))),
            'behaviorEquivalence': _metric('behaviorEquivalence', be.get('ratio'),
                                           be.get('denominator'), be.get('equivalent'),
                                           wilson(be.get('equivalent'), be.get('denominator'))),
            'trackingStrict': _metric('trackingStrict', tr.get('ratioStrict'),
                                      tr.get('denominator'), tr.get('equivalent'),
                                      wilson(tr.get('equivalent'), tr.get('denominator'))),
            'trackingLoose': _metric('trackingLoose', tr.get('ratioLoose'),
                                     tr.get('denominator'), None,
                                     normal_ci(tr.get('ratioLoose'), tr.get('denominator'))),
        },
        'calibers': _calibers(report),
        'autoDerivedShare': ((report.get('metricEnvelope') or {})
                             .get('behaviorEquivalence') or {}).get('autoDerivedShare'),
        'contradictionRate': ((report.get('metricEnvelope') or {})
                              .get('behaviorEquivalence') or {}).get('contradictionRate'),
    }
    # 两处清单各管一段：轮级清单有内容/身份/判定摘要，P3 清单有图谱契约与台账。
    root_man = _read_json(os.path.join(path, 'run-manifest.json'),
                          f'{label} run-manifest', required=False) or {}
    func_man = _read_json(os.path.join(path, 'functional', 'run-manifest.json'),
                          f'{label} functional run-manifest', required=False) or {}
    man = dict(root_man)
    for k, v in func_man.items():
        man.setdefault(k, v)
    if not man.get('inputs') and func_man.get('inputs'):
        man['inputs'] = func_man['inputs']
    rec['manifest'] = man or {}
    inj = rec['manifest'].get('inputs') or {}
    rec['contentDigest'] = rec['manifest'].get('contentDigest')
    rec['identityDigest'] = rec['manifest'].get('identityDigest')
    rec['decisionDigest'] = rec['manifest'].get('decisionDigest')
    rec['manifestDigest'] = rec['manifest'].get('manifestDigest')
    rec['roundId'] = rec['manifest'].get('roundId')
    rec['scopeKey'] = ((inj.get('sourceTreeHash'), inj.get('targetTreeHash'))
                       if inj.get('sourceTreeHash') and inj.get('targetTreeHash')
                       else ('no-scope',))
    cg = rec['manifest'].get('codeGraph') or {}
    cg_src = cg.get('source') or {}
    cg_tgt = cg.get('target') or {}
    rec['codeGraph'] = cg or None
    rec['graphKey'] = (
        (cg_src.get('contractDigest'), cg_tgt.get('contractDigest'))
        if cg_src.get('contractDigest') or cg_tgt.get('contractDigest') else None)
    rec['methodKey'] = (inj.get('judgePolicyDigest')
                        or rec['manifest'].get('judgePolicyDigest')
                        or 'unknown-method')

    ident = (meas.get('identity') or {})
    kinds = ident.get('kinds') or {}
    rec['identity'] = ident
    rec['featureKeyCoverage'] = {k: v.get('coverage') for k, v in kinds.items()}
    rec['duplicateFeatureKeys'] = {k: v.get('duplicateFeatureKeys') or []
                                   for k, v in kinds.items()}
    rec['idSetSha256'] = {k: v.get('idSetSha256') for k, v in kinds.items()}
    rec['featureKeySetSha256'] = {k: v.get('featureKeySetSha256')
                                  for k, v in kinds.items()}

    if kinds:
        rec['denominatorKey'] = tuple(
            (k, kinds.get(k, {}).get('count'), kinds.get(k, {}).get('featureKeySetSha256'))
            for k in ('fp', 'tc', 'trk'))
    else:
        rec['denominatorKey'] = (('fp', fc.get('denominator'), None),
                                 ('tc', be.get('denominator'), None),
                                 ('trk', tr.get('denominator'), None))

    rej_path = os.path.join(path, 'rejudge', 'report.json')
    rec['rejudge'] = _read_json(rej_path, f'{label} rejudge', required=False)
    enum_path = ((meas.get('enumeration') or {}).get('path')
                 or os.path.join(path, 'enum', 'gate.json'))
    if enum_path and not os.path.isabs(enum_path):
        enum_path = os.path.join(path, enum_path)
    rec['enumeration'] = _read_json(enum_path, f'{label} enumeration', required=False)
    lock = meas.get('lock') or {}
    rec['lockOk'] = lock.get('ok')
    rec['formulaVersion'] = meas.get('formulaVersion')
    rec['quality'] = meas.get('quality')
    rec['qualityReasons'] = meas.get('qualityReasons') or []
    led = _read_json(os.path.join(path, 'functional', 'metric-ledger.json'),
                     f'{label} metric-ledger', required=False)
    rec['metricLedger'] = ({'ledgerDigest': led.get('ledgerDigest'),
                            'metrics': {k: {
                                'value': v.get('value'),
                                'denominatorIdsSha256': v.get('denominatorIdsSha256'),
                                'numeratorIdsSha256': v.get('numeratorIdsSha256'),
                                'weightedNumeratorSha256': v.get('weightedNumeratorSha256')}
                                for k, v in (led.get('metrics') or {}).items()}}
                           if led else None)
    return rec


def stats_of(values, ns):
    vals = [v for v in values if v is not None]
    ns = [n for n in ns if n]
    if not vals:
        return {'n': 0, 'verdict': 'INSUFFICIENT',
                'reason': '无可用点估计'}
    mean = st.mean(vals)
    sd = st.stdev(vals) if len(vals) > 1 else 0.0
    avg_n = st.mean(ns) if ns else None
    md = mdd80(mean, avg_n) if avg_n else None
    rng = max(vals) - min(vals)
    out = {
        'n': len(vals), 'mean': round(mean, 5), 'sd': round(sd, 5),
        'cv': round(sd / mean, 5) if mean else None,
        'min': min(vals), 'max': max(vals), 'range': round(rng, 5),
        'meanDenominator': round(avg_n, 2) if avg_n else None,
        'mdd80': md,
    }
    return out


def classify(stats, metric, cfg):
    if stats['n'] < cfg['minRounds']:
        stats['verdict'] = 'INSUFFICIENT'
        stats['reason'] = f"有效轮次 {stats['n']} < minRounds={cfg['minRounds']}"
        return stats
    tol = float(cfg['tolerance'].get(metric, 0.05))
    max_cv = float(cfg['maxCv'].get(metric, 0.15))
    if stats.get('meanDenominator') and stats['meanDenominator'] < cfg['minDenominator']:
        stats['verdict'] = 'FRAGILE'
        stats['reason'] = (f"平均分母 {stats['meanDenominator']} < "
                           f"minDenominator={cfg['minDenominator']}，只作方向参考")
        return stats
    if stats['cv'] is not None and stats['cv'] > max_cv:
        stats['verdict'] = 'UNSTABLE'
        stats['reason'] = f"CV {stats['cv']} > maxCv {max_cv}"
        return stats
    if stats['range'] > 2 * tol:
        stats['verdict'] = 'UNSTABLE'
        stats['reason'] = f"极差 {stats['range']} > 2×容差 {2 * tol}"
        return stats
    if stats['range'] > tol:
        stats['verdict'] = 'FRAGILE'
        stats['reason'] = f"极差 {stats['range']} > 容差 {tol}"
        return stats
    if stats.get('mdd80') and stats['range'] > stats['mdd80']:
        stats['verdict'] = 'FRAGILE'
        stats['reason'] = (f"极差 {stats['range']} 超过 80% power 最小可检测差 "
                           f"{stats['mdd80']}（样本量不足）")
        return stats
    stats['verdict'] = 'STABLE'
    stats['reason'] = '轮间极差在预注册容差与可检测噪声内'
    return stats


def group_rounds(rounds):
    """先按 scope+图谱契约+分母+判定策略分复现层；再按 scope+分母分方法比较组。"""
    strata, methods = {}, {}
    for r in rounds:
        sk = (r['scopeKey'], r.get('graphKey'), r['denominatorKey'], r['methodKey'])
        strata.setdefault(sk, []).append(r)
        mk = (r['scopeKey'], r.get('graphKey'), r['denominatorKey'])
        methods.setdefault(mk, []).append(r)
    return strata, methods


def stability_block(strata, cfg):
    out = []
    for (scope, graph, denom, method), rs in strata.items():
        if len(rs) < cfg['minRounds']:
            continue
        labels = [r['label'] for r in rs]
        metrics = {}
        for m in METRICS:
            s = stats_of([r['metrics'][m]['value'] for r in rs],
                         [r['metrics'][m]['n'] for r in rs])
            metrics[m] = classify(s, m, cfg)
        out.append({
            'labels': labels,
            'scopeKey': scope,
            'denominatorKey': denom,
            'methodKey': method,
            'metrics': metrics,
            'verdict': ('STABLE' if all(v['verdict'] == 'STABLE'
                                        for v in metrics.values())
                        else 'INSUFFICIENT' if any(v['verdict'] == 'INSUFFICIENT'
                                                   for v in metrics.values())
                        else 'UNSTABLE' if any(v['verdict'] == 'UNSTABLE'
                                               for v in metrics.values())
                        else 'FRAGILE'),
        })
    return out


def descriptive_block(rounds, cfg):
    out = {}
    for m in METRICS:
        s = stats_of([r['metrics'][m]['value'] for r in rounds],
                     [r['metrics'][m]['n'] for r in rounds])
        s['verdict'] = 'DESCRIPTIVE_ONLY'
        s['reason'] = ('轮次分母/身份不同，不能当独立重复；此表只描述既有范围，'
                       '不能作为显著性结论')
        out[m] = s
    return out


def method_block(method_groups, cfg):
    out = []
    for (scope, graph, denom), rs in method_groups.items():
        by_method = {}
        for r in rs:
            by_method.setdefault(r['methodKey'], []).append(r)
        if len(by_method) < 2:
            continue
        labels = sorted(by_method)
        base = by_method[labels[0]]
        base_vals = {m: st.mean([x['metrics'][m]['value'] for x in base
                                 if x['metrics'][m]['value'] is not None])
                     for m in METRICS}
        rows = []
        for method in labels[1:]:
            cur = by_method[method]
            for m in METRICS:
                vals = [x['metrics'][m]['value'] for x in cur
                        if x['metrics'][m]['value'] is not None]
                if not vals or base_vals[m] is None:
                    continue
                delta = round(st.mean(vals) - base_vals[m], 5)
                n = st.mean([x['metrics'][m]['n'] for x in cur
                             if x['metrics'][m]['n']])
                thresh = mdd80((st.mean(vals) + base_vals[m]) / 2.0, n)
                rows.append({
                    'metric': m,
                    'reference': labels[0],
                    'variant': method,
                    'referenceValue': round(base_vals[m], 5),
                    'variantValue': round(st.mean(vals), 5),
                    'delta': delta,
                    'mdd80': thresh,
                    'resolvable': (None if thresh is None
                                   else abs(delta) >= thresh),
                })
        out.append({'labels': [r['label'] for r in rs],
                    'scopeKey': scope, 'denominatorKey': denom,
                    'comparisons': rows})
    return out


def _same_metric_lists(a, b):
    """同一批统计列表（按 featureKey 摘要），不因 ID 置换而改变。"""
    la, lb = a.get('metricLedger'), b.get('metricLedger')
    if not la or not lb:
        return None
    ma, mb = la.get('metrics') or {}, lb.get('metrics') or {}
    keys = set(ma) | set(mb)
    if not keys:
        return None
    for k in keys:
        x, y = ma.get(k) or {}, mb.get(k) or {}
        for f in ('denominatorIdsSha256', 'numeratorIdsSha256',
                  'weightedNumeratorSha256'):
            if x.get(f) != y.get(f):
                return False
    return True


def _same_id_set(a, b):
    ai, bi = a.get('idSetSha256') or {}, b.get('idSetSha256') or {}
    return bool(ai) and ai == bi


def reproducibility_block(rounds):
    by_content = {}
    for r in rounds:
        if r.get('contentDigest'):
            by_content.setdefault(r['contentDigest'], []).append(r)
    pairs = []
    for content, rs in by_content.items():
        for i in range(len(rs)):
            for j in range(i + 1, len(rs)):
                a, b = rs[i], rs[j]
                same_metrics = all(
                    a['metrics'][m]['value'] == b['metrics'][m]['value']
                    for m in METRICS)
                same_ids = _same_id_set(a, b)
                pairs.append({
                    'a': a['label'], 'b': b['label'],
                    'contentDigestEqual': True,
                    'identityDigestEqual': a.get('identityDigest') == b.get('identityDigest'),
                    'decisionDigestEqual': a.get('decisionDigest') == b.get('decisionDigest'),
                    'manifestDigestEqual': a.get('manifestDigest') == b.get('manifestDigest'),
                    'sameIdSet': same_ids,
                    'metricsEqual': same_metrics,
                    'metricListsEqual': _same_metric_lists(a, b),
                    'idPermutationInvariant': bool((not same_ids) and same_metrics
                                                   and a.get('identityDigest')
                                                   and a.get('identityDigest')
                                                   == b.get('identityDigest')),
                })
    # 只把「同 roundId 且 ID 集合完全相同」的对当作双跑；
    # 同内容但 ID 置换的对是身份不变性检查，manifest 字节本就允许不同。
    double = []
    permutation = [{'a': p['a'], 'b': p['b'],
                    'manifestDigestEqual': p['manifestDigestEqual'],
                    'metricsEqual': p['metricsEqual']}
                   for p in pairs if not p['sameIdSet']]
    by_round = {}
    for r in rounds:
        if r.get('roundId'):
            by_round.setdefault(r['roundId'], []).append(r)
    for rid, rs in by_round.items():
        for i in range(len(rs)):
            for j in range(i + 1, len(rs)):
                a, b = rs[i], rs[j]
                if _same_id_set(a, b):
                    double.append({'a': a['label'], 'b': b['label'], 'roundId': rid,
                                   'manifestDigestEqual': (a.get('manifestDigest')
                                                           == b.get('manifestDigest'))})
    return {
        'contentPairs': pairs,
        'doubleRunPairs': double,
        'idPermutationPairs': permutation,
        'contentReproducible': bool(pairs) and all(
            p['identityDigestEqual'] and p['decisionDigestEqual']
            and p['metricListsEqual'] is not False for p in pairs),
        'idPermutationInvariant': bool(pairs) and all(
            p['idPermutationInvariant'] for p in pairs if not p['sameIdSet']),
        'doubleRunReproducible': bool(double) and all(
            p['manifestDigestEqual'] for p in double),
        'doubleRunEvidence': ('observed' if double else 'absent'),
    }


def robustness_block(rounds, cfg, crosswalks):
    tol = float(cfg['caliberTolerance'])
    out = []
    for r in rounds:
        vals = {k: v for k, v in r['calibers'].items() if v is not None}
        strict, loose = vals.get('strict'), vals.get('loose')
        # 口径定义应形成三明治：strict ≤ exPlatform / weighted ≤ loose。
        # 越过边界说明「平台特例」或「部分得分」被算反了，属实现异常。
        monotone = True
        for k in ('exPlatform', 'weighted'):
            v = vals.get(k)
            if v is None:
                continue
            if strict is not None and v + 1e-9 < strict:
                monotone = False
            if loose is not None and v - 1e-9 > loose:
                monotone = False
        # 同族口径差：平台口径对严格口径、加权的对宽松口径，
        # 超过容差说明口径选择本身会改变结论的量级。
        gaps = {}
        if 'exPlatform' in vals and strict is not None:
            gaps['exPlatformVsStrict'] = round(vals['exPlatform'] - strict, 5)
        if 'weighted' in vals and loose is not None:
            gaps['weightedVsLoose'] = round(vals['weighted'] - loose, 5)
        within = (all(abs(g) <= tol for g in gaps.values())
                  if gaps else None)
        rng = (max(vals.values()) - min(vals.values())) if len(vals) > 1 else None
        out.append({
            'label': r['label'],
            'calibers': vals,
            'missingCalibers': [k for k in
                                ('strict', 'loose', 'exPlatform', 'weighted')
                                if r['calibers'].get(k) is None],
            'caliberRange': round(rng, 5) if rng is not None else None,
            'familyGaps': gaps,
            'caliberMonotone': monotone,
            'caliberWithinTolerance': within,
            'weightedEqualsLoose': (vals.get('weighted') is not None
                                    and vals.get('weighted') == loose),
            'autoDerivedShare': r.get('autoDerivedShare'),
            'contradictionRate': r.get('contradictionRate'),
            'quality': r.get('quality'),
        })
    cw = []
    for label, path in crosswalks:
        obj = _read_json(path, f'crosswalk {label}')
        comp = (obj.get('comparability') or {})
        sens = comp.get('sensitivity') or {}
        cw.append({
            'label': label,
            'path': os.path.abspath(path),
            'coverageLabel': comp.get('coverageLabel'),
            'asMeasuredDelta': comp.get('asMeasuredDelta'),
            'commonCoreDelta': comp.get('commonCoreDelta'),
            'signStable': sens.get('signStable'),
            'strongOnlyDelta': sens.get('strongOnlyDelta'),
            'withWeakDelta': sens.get('withWeakDelta'),
        })
    return {'rounds': out, 'crosswalks': cw, 'graphPairs': _graph_pairs(rounds)}


def _graph_view(cg):
    """把 manifest 里的图谱摘要还原成 code_graph_contract.compare 需要的形状。"""
    if not cg:
        return None
    out = {}
    for side in ('source', 'target'):
        v = cg.get(side) or {}
        if not v.get('available') or not v.get('contractDigest'):
            continue
        out[side] = {
            'graphSchemaVersion': v.get('graphSchemaVersion'),
            'analyzerProfile': {'profileSha256': v.get('analyzerProfileSha256')},
            'source': {'treeHash': v.get('treeHash')},
            'snapshot': {'snapshotDigest': v.get('snapshotDigest')},
            'consistency': {'ok': v.get('consistent')},
            'contractDigest': v.get('contractDigest'),
        }
    return out or None


def _graph_pairs(rounds):
    """同 side 的图谱契约两两比对：分析逻辑/源码树/图谱产物是否一致。"""
    try:
        import code_graph_contract as CGC
    except ImportError:
        return []
    views = [(r['label'], _graph_view(r.get('codeGraph'))) for r in rounds]
    out = []
    for i in range(len(views)):
        for j in range(i + 1, len(views)):
            la, a = views[i]
            lb, b = views[j]
            if not a or not b:
                continue
            for side in ('source', 'target'):
                if not (a.get(side) and b.get(side)):
                    continue
                r = CGC.compare(a[side], b[side],
                                labels=(f'{la}/{side}', f'{lb}/{side}'))
                r['side'] = side
                r['rounds'] = [la, lb]
                out.append(r)
    return out


def _all_identity_ok(rounds, cfg):
    seen = False
    for r in rounds:
        if not r.get('identity'):
            continue
        seen = True
        if any(v is not None and v < 1.0 for v in r['featureKeyCoverage'].values()):
            return False, f"{r['label']} featureKey 覆盖不足"
        if any(r['duplicateFeatureKeys'].values()):
            return False, f"{r['label']} 存在重复 featureKey"
        if cfg.get('requireEnumeration'):
            v = (r.get('enumeration') or {}).get('verdict')
            if v is None:
                return False, f"{r['label']} 缺少枚举收敛裁决"
            if v != 'PASS':
                return False, f"{r['label']} 枚举未收敛（{v}）"
    if not seen:
        return None, '无身份契约输入'
    return True, 'featureKey 覆盖/唯一性/枚举收敛均通过'


def _all_judgment_ok(rounds, cfg):
    seen = False
    for r in rounds:
        rej = r.get('rejudge') or {}
        if not rej:
            continue
        seen = True
        summ = rej.get('summary') or {}
        kappas = summ.get('kappaByKind') or {}
        if any(v is not None and v < cfg['minKappa'] for v in kappas.values()):
            return False, f"{r['label']} 总体 κ 低于 {cfg['minKappa']}"
        boundary = ((summ.get('kappaByStrata') or {}).get('boundary') or {})
        if any(v is not None and v < cfg['minBoundaryKappa']
               for v in boundary.values()):
            return False, f"{r['label']} 边界态 κ 低于 {cfg['minBoundaryKappa']}"
        if (summ.get('effectiveK') or 0) < cfg['minEffectiveK']:
            return False, f"{r['label']} effectiveK < {cfg['minEffectiveK']}"
        rates = summ.get('unresolvedRateByKind') or {}
        if any(v is not None and v > cfg['maxUnresolved'] for v in rates.values()):
            return False, f"{r['label']} unresolved 超 {cfg['maxUnresolved']}"
    if not seen:
        return None, '无轮内复判输入'
    return True, 'κ/边界态 κ/effectiveK/unresolved 均达标'


def grade_report(rounds, stability, repro, robust, cfg):
    levels = {}
    levels['reproducible'] = {
        'ok': repro['contentReproducible'] or repro['doubleRunReproducible']
              or None,
        'detail': ('同内容 identity/decision 摘要一致' if repro['contentReproducible']
                   else '同 roundId 双跑 manifest 一致' if repro['doubleRunReproducible']
                   else '缺少同内容/双跑证据'),
    }
    ok, detail = _all_identity_ok(rounds, cfg)
    levels['identityStable'] = {'ok': ok, 'detail': detail}
    ok, detail = _all_judgment_ok(rounds, cfg)
    levels['judgmentStable'] = {'ok': ok, 'detail': detail}
    bad_cal = [x['label'] for x in robust['rounds']
               if (x['caliberMonotone'] is False
                   or x['caliberWithinTolerance'] is False)]
    bad_graph = [f"{x['rounds'][0]}↔{x['rounds'][1]}/{x['side']}:{x['verdict']}"
                 for x in robust.get('graphPairs') or []
                 if x['verdict'] != 'GRAPH_STABLE']
    levels['constructionRobust'] = {
        'ok': ((not bad_cal and not bad_graph)
               if (robust['rounds'] or robust.get('graphPairs')) else None),
        'detail': ('口径单调且同族差在容差内；代码图谱契约一致'
                   if not bad_cal and not bad_graph else
                   '；'.join(filter(None, [
                       (f"口径越界或同族差超容差: {', '.join(bad_cal)}"
                        if bad_cal else ''),
                       (f"代码图谱漂移: {', '.join(bad_graph)}"
                        if bad_graph else '')]))),
    }
    replicate_verdicts = [s['verdict'] for s in stability
                          if len(s['labels']) >= cfg['minRounds']]
    levels['predictiveStable'] = {
        'ok': ((all(v == 'STABLE' for v in replicate_verdicts))
               if replicate_verdicts else None),
        'detail': (f"复现层裁决: {', '.join(replicate_verdicts)}"
                   if replicate_verdicts else '无同分母同策略复现层'),
    }
    failed = [k for k, v in levels.items() if v['ok'] is False]
    unknown = [k for k, v in levels.items() if v['ok'] is None]
    if not failed and not unknown:
        grade = 'A'
    elif levels['reproducible']['ok'] is True and levels['identityStable']['ok'] is True:
        grade = 'B'
    else:
        grade = 'C'
    return {'grade': grade, 'levels': levels,
            'failed': failed, 'unknown': unknown,
            'policy': 'A=五层全过；B=复现+身份过、判定/构造/预测仍有缺口；'
                      'C=复现或身份未过，只能诊断'}


def expectation_block(rounds, cfg):
    """预注册期望带：每个指标给定 target ± tolerance，逐轮检查是否在带内。
    同时给出 MDD80：落在带内但差值小于噪声底的，只能算「未越界」，不能算「达方向」。"""
    exp = cfg.get('expectations') or {}
    out = []
    for r in rounds:
        rows = {}
        for m, spec in exp.items():
            if m not in r['metrics']:
                continue
            spec = spec if isinstance(spec, dict) else {'target': spec}
            target, tol = spec.get('target'), spec.get('tolerance')
            if target is None:
                continue
            if tol is None:
                tol = float(cfg['tolerance'].get(m, 0.05))
            observed = r['metrics'][m]['value']
            if observed is None:
                continue
            n = r['metrics'][m].get('n')
            noise = mdd80(observed, n) if n else None
            delta = round(observed - target, 5)
            rows[m] = {
                'target': target, 'tolerance': round(float(tol), 5),
                'observed': observed, 'delta': delta,
                'mdd80': noise,
                'withinBand': abs(delta) <= float(tol),
                'resolvable': (None if noise is None else abs(delta) >= noise),
            }
        verdict = ('NO_EXPECTATION' if not rows else
                   'IN_BAND' if all(v['withinBand'] for v in rows.values())
                   else 'OUT_OF_BAND')
        out.append({'label': r['label'], 'metrics': rows, 'verdict': verdict})
    return {'checks': out,
            'policy': 'withinBand=|observed-target|≤tolerance；resolvable=|delta|≥MDD80；'
                      '在带内但不可分辨只能说未越界，不能说达到目标'}


def build_report(rounds, cfg, crosswalks):
    strata, methods = group_rounds(rounds)
    stability = stability_block(strata, cfg)
    descriptive = descriptive_block(rounds, cfg)
    method = method_block(methods, cfg)
    repro = reproducibility_block(rounds)
    robust = robustness_block(rounds, cfg, crosswalks)
    expectations = expectation_block(rounds, cfg)
    grade = grade_report(rounds, stability, repro, robust, cfg)
    return {
        'schema': 'stability-envelope-1',
        'config': cfg,
        'rounds': [{
            'label': r['label'],
            'metrics': r['metrics'],
            'calibers': r['calibers'],
            'quality': r.get('quality'),
            'qualityReasons': r.get('qualityReasons'),
            'contentDigest': r.get('contentDigest'),
            'identityDigest': r.get('identityDigest'),
            'decisionDigest': r.get('decisionDigest'),
            'manifestDigest': r.get('manifestDigest'),
            'roundId': r.get('roundId'),
            'scopeKey': r.get('scopeKey'),
            'graphKey': r.get('graphKey'),
            'denominatorKey': r['denominatorKey'],
            'methodKey': r['methodKey'],
        } for r in rounds],
        'stability': stability,
        'descriptive': descriptive,
        'methodSensitivity': method,
        'reproducibility': repro,
        'robustness': robust,
        'expectations': expectations,
        'grade': grade,
    }


def render_md(report):
    lines = ['# 指标稳定 / 复现 / 鲁棒包络', '',
             f"总体等级：**{report['grade']['grade']}** · "
             f"失败层：{', '.join(report['grade']['failed']) or '无'} · "
             f"未知层：{', '.join(report['grade']['unknown']) or '无'}", '',
             '## 1. 轮次台账', '',
             '| 轮次 | 覆盖率严格 | 宽松 | 行为等价 | 埋点严格 | 分母 fp/tc/trk | 质量 |',
             '|---|---:|---:|---:|---:|---|---|']
    for r in report['rounds']:
        d = r['denominatorKey']
        lines.append(
            f"| {r['label']} | {r['metrics']['coverageStrict']['value']} | "
            f"{r['metrics']['coverageLoose']['value']} | "
            f"{r['metrics']['behaviorEquivalence']['value']} | "
            f"{r['metrics']['trackingStrict']['value']} | "
            f"{d[0][1]}/{d[1][1]}/{d[2][1]} | {r['quality']} |")
    lines += ['', '## 2. 稳定性（只在同 scope + 同分母 + 同判定策略内）', '']
    if not report['stability']:
        lines.append('无同层轮次；见描述性范围。')
    else:
        lines += ['| 轮次 | 指标 | 均值 | 极差 | CV | MDD80 | 裁决 | 原因 |',
                  '|---|---|---:|---:|---:|---:|---|---|']
        for s in report['stability']:
            for m, v in s['metrics'].items():
                lines.append(f"| {','.join(s['labels'])} | {m} | {v.get('mean')} | "
                             f"{v.get('range')} | {v.get('cv')} | {v.get('mdd80')} | "
                             f"**{v.get('verdict')}** | {v.get('reason')} |")
    lines += ['', '## 3. 描述性跨轮范围（不可当独立重复）', '',
              '| 指标 | 均值 | 极差 | SD | CV | 说明 |', '|---|---:|---:|---:|---:|---|']
    for m, v in report['descriptive'].items():
        lines.append(f"| {m} | {v.get('mean')} | {v.get('range')} | "
                     f"{v.get('sd')} | {v.get('cv')} | {v.get('reason')} |")
    lines += ['', '## 4. 判定策略敏感度（同分母、不同 judgePolicy）', '']
    if not report['methodSensitivity']:
        lines.append('无同分母多策略轮次。')
    else:
        lines += ['| 轮次 | 指标 | 参照 | 变体 | Δ | MDD80 | 可分辨 |',
                  '|---|---|---:|---:|---:|---:|---|']
        for g in report['methodSensitivity']:
            for c in g['comparisons']:
                lines.append(f"| {','.join(g['labels'])} | {c['metric']} | "
                             f"{c['referenceValue']} | {c['variantValue']} | "
                             f"{c['delta']} | {c['mdd80']} | {c['resolvable']} |")
    lines += ['', '## 5. 复现性', '']
    for p in report['reproducibility']['contentPairs']:
        lines.append(f"- {p['a']} ↔ {p['b']}：content={p['contentDigestEqual']} "
                     f"identity={p['identityDigestEqual']} "
                     f"decision={p['decisionDigestEqual']} "
                     f"manifest={p['manifestDigestEqual']} "
                     f"metrics={p['metricsEqual']} "
                     f"metricLists={p.get('metricListsEqual')} "
                     f"ID置换不变={p['idPermutationInvariant']}")
    for p in report['reproducibility']['doubleRunPairs']:
        lines.append(f"- 双跑 {p['a']} ↔ {p['b']}：manifest={p['manifestDigestEqual']}")
    for p in report['reproducibility'].get('idPermutationPairs') or []:
        lines.append(f"- ID 置换 {p['a']} ↔ {p['b']}：metrics={p.get('metricsEqual')} "
                     f"manifest={p['manifestDigestEqual']}（manifest 不同属预期）")
    if not report['reproducibility']['doubleRunPairs']:
        lines.append('- 未观测到「同 roundId + 同 ID 集」双跑证据；'
                     '同内容不同 ID 的对已按身份不变性单列。')
    lines += ['', '## 6. 鲁棒性', '',
              '| 轮次 | 口径范围 | 单调 | 同族差在容差内 | 加权=宽松 | autoDerivedShare | contradictionRate |',
              '|---|---:|---|---|---|---:|---:|']
    for r in report['robustness']['rounds']:
        lines.append(f"| {r['label']} | {r['caliberRange']} | {r['caliberMonotone']} | "
                     f"{r['caliberWithinTolerance']} | {r['weightedEqualsLoose']} | "
                     f"{r['autoDerivedShare']} | {r['contradictionRate']} |")
    if report['robustness']['crosswalks']:
        lines += ['', '| 映射 | coverage | as-measured Δ | common-core Δ | signStable |',
                  '|---|---|---:|---:|---|']
        for c in report['robustness']['crosswalks']:
            lines.append(f"| {c['label']} | {c['coverageLabel']} | "
                         f"{c['asMeasuredDelta']} | {c['commonCoreDelta']} | "
                         f"{c['signStable']} |")
    lines += ['', '## 7. 预注册期望带', '']
    checks = report['expectations']['checks']
    if all(c['verdict'] == 'NO_EXPECTATION' for c in checks):
        lines.append('未提供 `expectations`；跳过期望带检查。')
    else:
        lines += ['| 轮次 | 指标 | 目标 | 观测 | Δ | 容差 | MDD80 | 在带内 | 可分辨 |',
                  '|---|---|---:|---:|---:|---:|---:|---|---|']
        for c in checks:
            for m, v in c['metrics'].items():
                lines.append(f"| {c['label']} | {m} | {v['target']} | "
                             f"{v['observed']} | {v['delta']} | {v['tolerance']} | "
                             f"{v['mdd80']} | {v['withinBand']} | {v['resolvable']} |")
    lines += ['', '## 8. 五层裁决', '']
    for k, v in report['grade']['levels'].items():
        lines.append(f"- **{k}**：{v['ok']} — {v['detail']}")
    lines.append('')
    lines.append('> 稳定性只在同 scope/同分母/同判定策略的复现层内解释；'
                 '跨分母差异是描述性的，不能当显著性结论。')
    return '\n'.join(lines) + '\n'


def _write_json(path, obj):
    os.makedirs(os.path.dirname(os.path.abspath(path)) or '.', exist_ok=True)
    with open(path, 'w', encoding='utf-8') as f:
        json.dump(obj, f, ensure_ascii=False, indent=1)


def _write_text(path, text):
    os.makedirs(os.path.dirname(os.path.abspath(path)) or '.', exist_ok=True)
    with open(path, 'w', encoding='utf-8') as f:
        f.write(text)


def _synthetic_round(root, label, *, fp_den=100, fp_full=60, be_den=80, be_eq=64,
                     trk_den=40, trk_ok=10, content='c', identity='i', decision='d',
                     manifest_digest=None, scope='s', method='j', id_set='ids',
                     calibers=None, enum='PASS', kappas=None, boundary=None,
                     round_id=None):
    d = os.path.join(root, label)
    os.makedirs(os.path.join(d, 'functional'), exist_ok=True)
    calibers = calibers or {
        'strict': round(fp_full / fp_den, 5) if fp_den else 0.0,
        'loose': round(fp_full / fp_den, 5) if fp_den else 0.0,
        'exPlatform': round(fp_full / fp_den, 5) if fp_den else 0.0,
        'weighted': round(fp_full / fp_den, 5) if fp_den else 0.0,
    }
    report = {
        'featureCoverage': {
            'denominator': fp_den, 'full': fp_full, 'part': 0,
            'ratioStrict': calibers['strict'], 'ratioLoose': calibers['loose'],
            'ratioStrictExPlatform': calibers['exPlatform'],
        },
        'behaviorEquivalence': {
            'denominator': be_den, 'equivalent': be_eq,
            'ratio': round(be_eq / be_den, 5) if be_den else None,
        },
        'trackingParity': {
            'denominator': trk_den, 'equivalent': trk_ok, 'partial': 0,
            'missing': trk_den - trk_ok,
            'ratioStrict': round(trk_ok / trk_den, 5) if trk_den else None,
            'ratioLoose': round(trk_ok / trk_den, 5) if trk_den else None,
        },
        'measurement': {
            'quality': 'acceptance',
            'qualityReasons': [],
            'identity': {'kinds': {
                'fp': {'count': fp_den, 'coverage': 1.0,
                       'duplicateFeatureKeys': [],
                       'idSetSha256': id_set + '-fp',
                       'featureKeySetSha256': 'fk-fp'},
                'tc': {'count': be_den, 'coverage': 1.0,
                       'duplicateFeatureKeys': [],
                       'idSetSha256': id_set + '-tc',
                       'featureKeySetSha256': 'fk-tc'},
                'trk': {'count': trk_den, 'coverage': 1.0,
                        'duplicateFeatureKeys': [],
                        'idSetSha256': id_set + '-trk',
                        'featureKeySetSha256': 'fk-trk'},
            }},
            'lock': {'ok': True},
            'formulaVersion': 'mv-1',
            'enumeration': {'verdict': enum},
        },
    }
    _write_json(os.path.join(d, 'functional', 'migration-eval.json'), report)
    _write_json(os.path.join(d, 'run-manifest.json'), {
        'roundId': round_id or ('r-' + label),
        'contentDigest': content,
        'identityDigest': identity,
        'decisionDigest': decision,
        'manifestDigest': manifest_digest or ('m-' + label),
        'inputs': {'sourceTreeHash': scope + '-src',
                   'targetTreeHash': scope + '-tgt',
                   'judgePolicyDigest': method},
    })
    rej = {'summary': {'kappaByKind': kappas or {'fp': 0.8, 'tc': 0.9, 'trk': 0.8},
                       'kappaByStrata': {'boundary': boundary or {'fp': 0.7, 'tc': 0.9, 'trk': 0.7}},
                       'effectiveK': 3,
                       'unresolvedRateByKind': {'fp': 0.0, 'tc': 0.0, 'trk': 0.0}}}
    _write_json(os.path.join(d, 'rejudge', 'report.json'), rej)
    _write_json(os.path.join(d, 'enum', 'gate.json'), {'verdict': enum, 'metrics': {}})
    return d


def self_test():
    with tempfile.TemporaryDirectory() as tmp:
        cfg = json.loads(json.dumps(DEFAULT_CONFIG))
        # 1) 同内容同分母同策略：STABLE + 可复现
        a = _synthetic_round(tmp, 'a', content='C', identity='I', decision='D',
                             manifest_digest='M', id_set='A')
        b = _synthetic_round(tmp, 'b', content='C', identity='I', decision='D',
                             manifest_digest='M', id_set='A')
        rep = build_report([load_round('a', a), load_round('b', b)], cfg, [])
        assert rep['stability'] and rep['stability'][0]['verdict'] == 'STABLE', rep['stability']
        assert rep['reproducibility']['contentReproducible']
        assert rep['grade']['grade'] in ('A', 'B'), rep['grade']
        # 2) ID 置换：content/identity/decision 同，idSet 不同，指标同
        c = _synthetic_round(tmp, 'c', content='C', identity='I', decision='D',
                             manifest_digest='M2', id_set='B')
        rep2 = build_report([load_round('a', a), load_round('c', c)], cfg, [])
        pair = rep2['reproducibility']['contentPairs'][0]
        assert pair['idPermutationInvariant'], pair
        assert not pair['manifestDigestEqual']
        # 3) 方法变体：同分母不同 judgePolicy，指标不同
        e = _synthetic_round(tmp, 'e', fp_full=80, be_eq=72, content='C2',
                             identity='I2', decision='D2', scope='s2', method='j2',
                             id_set='A2', calibers={'strict': 0.8, 'loose': 0.85,
                                                    'exPlatform': 0.82, 'weighted': 0.85})
        f = _synthetic_round(tmp, 'f', fp_full=60, be_eq=64, content='C2',
                             identity='I2', decision='D2', scope='s2', method='j1',
                             id_set='A2')
        rep3 = build_report([load_round('e', e), load_round('f', f)], cfg, [])
        assert rep3['methodSensitivity'], rep3['methodSensitivity']
        deltas = {x['metric']: x['delta'] for x in rep3['methodSensitivity'][0]['comparisons']}
        assert deltas['coverageStrict'] > 0, deltas
        # 4) 不稳定：同层极差超容差
        g = _synthetic_round(tmp, 'g', fp_full=30, content='C3', identity='I3',
                             decision='D3', scope='s3', method='j3', id_set='A3')
        h = _synthetic_round(tmp, 'h', fp_full=90, content='C3', identity='I3',
                             decision='D3', scope='s3', method='j3', id_set='A3')
        rep4 = build_report([load_round('g', g), load_round('h', h)], cfg, [])
        assert rep4['stability'][0]['metrics']['coverageStrict']['verdict'] in (
            'UNSTABLE', 'FRAGILE'), rep4['stability']
        # 5) 分母不同：不组成稳定层，只描述
        i = _synthetic_round(tmp, 'i', fp_den=100, content='C4', identity='I4',
                             decision='D4', scope='s4', method='j4', id_set='A4')
        j = _synthetic_round(tmp, 'j', fp_den=120, fp_full=72, content='C4',
                             identity='I5', decision='D5', scope='s4', method='j4',
                             id_set='A5')
        rep5 = build_report([load_round('i', i), load_round('j', j)], cfg, [])
        assert not rep5['stability'], rep5['stability']
        assert rep5['descriptive']['coverageStrict']['verdict'] == 'DESCRIPTIVE_ONLY'
        # 6) 口径方向翻转：exPlatform < strict 且 loose > strict
        k = _synthetic_round(tmp, 'k', content='C5', identity='I6', decision='D6',
                             scope='s5', method='j5', id_set='A6',
                             calibers={'strict': 0.6, 'loose': 0.75,
                                       'exPlatform': 0.5, 'weighted': 0.75})
        rep6 = build_report([load_round('k', k)], cfg, [])
        rob = rep6['robustness']['rounds'][0]
        assert not rob['caliberMonotone'], rob
        # 7) 枚举 BLOCK → 身份层不通过
        m = _synthetic_round(tmp, 'm', content='C6', identity='I7', decision='D7',
                             scope='s6', method='j6', id_set='A7', enum='BLOCK')
        rep7 = build_report([load_round('m', m)], cfg, [])
        assert rep7['grade']['levels']['identityStable']['ok'] is False
        # 8) 真双跑：同 roundId、同 ID 集、同 manifest → 视为可复现
        q1 = _synthetic_round(tmp, 'q1', content='C7', identity='I8', decision='D8',
                              manifest_digest='M8', id_set='A8', round_id='R8')
        q2 = _synthetic_round(tmp, 'q2', content='C7', identity='I8', decision='D8',
                              manifest_digest='M8', id_set='A8', round_id='R8')
        rep8 = build_report([load_round('q1', q1), load_round('q2', q2)], cfg, [])
        assert rep8['reproducibility']['doubleRunReproducible'], rep8['reproducibility']
        assert rep8['reproducibility']['doubleRunEvidence'] == 'observed'
        assert not rep8['reproducibility']['idPermutationPairs']
        # 9) 预注册期望带：带内/带外与 MDD80 可分辨性
        cfg2 = json.loads(json.dumps(DEFAULT_CONFIG))
        cfg2['expectations'] = {'coverageStrict': {'target': 0.6, 'tolerance': 0.05}}
        rep9 = build_report([load_round('a', a)], cfg2, [])
        chk = rep9['expectations']['checks'][0]
        assert chk['verdict'] == 'IN_BAND', chk
        assert chk['metrics']['coverageStrict']['resolvable'] is False, chk
        cfg3 = json.loads(json.dumps(DEFAULT_CONFIG))
        cfg3['expectations'] = {'coverageStrict': {'target': 0.9, 'tolerance': 0.05}}
        rep10 = build_report([load_round('a', a)], cfg3, [])
        assert rep10['expectations']['checks'][0]['verdict'] == 'OUT_OF_BAND'
    print('[stability] SELF-TEST PASS（同层复现/ID 置换/方法敏感/不稳定/分母不同/'
          '口径翻转/枚举 BLOCK/双跑/期望带）')


def _merge_cfg(cfg, incoming):
    """接受顶层 stability 配置，也接受整份 eval-config（functional.stability）。"""
    if not isinstance(incoming, dict):
        return
    if isinstance(incoming.get('functional'), dict):
        incoming = incoming['functional'].get('stability') or {}
    for k, v in incoming.items():
        if isinstance(v, dict) and isinstance(cfg.get(k), dict):
            cfg[k].update(v)
        else:
            cfg[k] = v


def main():
    ap = argparse.ArgumentParser(description='跨轮指标稳定/复现/鲁棒包络')
    ap.add_argument('--round', action='append', default=[],
                    help='label=round_dir，可重复')
    ap.add_argument('--rounds', help='rounds.json：{rounds:[{label,dir}], config?}')
    ap.add_argument('--config', help='阈值配置 JSON')
    ap.add_argument('--crosswalk', action='append', default=[],
                    help='label=crosswalk.json，可重复')
    ap.add_argument('--out', help='JSON 输出')
    ap.add_argument('--md', help='Markdown 输出')
    ap.add_argument('--expect', help='预注册期望带 JSON：{metric:{target,tolerance}}')
    ap.add_argument('--strict', action='store_true',
                    help='等级 C 或同层指标 UNSTABLE 时退出 2')
    ap.add_argument('--strict-expectations', action='store_true',
                    help='任一轮超出预注册期望带时退出 2')
    ap.add_argument('--self-test', action='store_true')
    a = ap.parse_args()

    if a.self_test:
        self_test()
        return 0

    cfg = json.loads(json.dumps(DEFAULT_CONFIG))
    items = []
    if a.rounds:
        obj = _read_json(a.rounds, 'rounds')
        for x in obj.get('rounds') or []:
            items.append((x['label'], x['dir']))
        _merge_cfg(cfg, obj.get('config') or {})
    for spec in a.round or []:
        if '=' not in spec:
            die(f'--round 需要 label=dir: {spec}')
        label, path = spec.split('=', 1)
        items.append((label, path))
    if not items:
        die('至少一个 --round 或 --rounds')
    if a.config:
        _merge_cfg(cfg, _read_json(a.config, 'config'))
    if a.expect:
        obj = _read_json(a.expect, 'expect')
        cfg['expectations'] = obj

    crosswalks = []
    for spec in a.crosswalk:
        if '=' not in spec:
            die(f'--crosswalk 需要 label=path: {spec}')
        label, path = spec.split('=', 1)
        crosswalks.append((label, path))

    rounds = [load_round(label, path) for label, path in items]
    report = build_report(rounds, cfg, crosswalks)
    if a.out:
        _write_json(a.out, report)
        log(f'输出 {a.out}')
    if a.md:
        _write_text(a.md, render_md(report))
        log(f'输出 {a.md}')
    if not a.out and not a.md:
        print(json.dumps(report, ensure_ascii=False, indent=1))
    log(f"等级 {report['grade']['grade']} · "
        f"失败 {report['grade']['failed'] or '无'} · "
        f"未知 {report['grade']['unknown'] or '无'}")

    if a.strict:
        unstable = any(v['verdict'] == 'UNSTABLE'
                       for s in report['stability']
                       for v in s['metrics'].values())
        if report['grade']['grade'] == 'C' or unstable:
            die('strict：等级 C 或同层指标 UNSTABLE')
    if a.strict_expectations:
        bad = [c['label'] for c in report['expectations']['checks']
               if c['verdict'] == 'OUT_OF_BAND']
        if bad:
            die(f'strict-expectations：超出期望带 {", ".join(bad)}')
    return 0


if __name__ == '__main__':
    sys.exit(main())
