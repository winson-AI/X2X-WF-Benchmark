#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""指标台账（metric ledger）· 固化「计算同一指标时采样到的统计列表」。

问题：两轮算出同一个百分比，不代表用的是同一批条目。分母总数相同、featureKey
集合相同，但分子成员、状态分布或 gating 结果可能不同；只比百分比会把「换了
统计列表」误读成「指标稳定」。

本脚本把 P3 的输入列表投影为可复核台账：

  - 每个 kind（fp/tc/trk）的 count / id 集 / featureKey 集 / 状态分布 /
    规范化行摘要；
  - 每个指标的 denominator / numerator 列表摘要与加权摘要；
  - gating 解析轨迹摘要（TC 显式优先、null 走 FP 状态）；
  - ledgerDigest：除自身外全部字段的哈希。

于是「同指标是否采样到同一列表」变成逐位比较，而不是看百分比是否相等。

用法：
  metric_ledger.py build  --fp f.jsonl --tc t.jsonl --trk k.jsonl --out ledger.json
  metric_ledger.py verify --ledger ledger.json --fp f.jsonl --tc t.jsonl --trk k.jsonl
  metric_ledger.py verify --round DIR            # 读 functional/metric-ledger.json + 输入
  metric_ledger.py diff   --a A.json --b B.json  # 列表漂移 vs 数值漂移
  metric_ledger.py --self-test
"""
import argparse
import json
import os
import sys

import functional_migration_eval as FME
import measurement_lock as ML

LEDGER_SCHEMA = 'metric-ledger-1'


def die(msg):
    print(f'[metric-ledger] FAIL {msg}', file=sys.stderr)
    sys.exit(2)


def log(msg):
    print(f'[metric-ledger] {msg}', file=sys.stderr)


def _read(path, what):
    if not os.path.exists(path):
        die(f'{what} 不存在: {path}')
    try:
        with open(path, encoding='utf-8') as f:
            return json.load(f)
    except json.JSONDecodeError as e:
        die(f'{what} JSON 解析失败: {e}')


def _rows(path, what):
    return FME.load_jsonl(path, what)


def build(fp_path, tc_path, trk_path, *, empty_tracking_reason=None):
    return FME.build_metric_ledger(
        _rows(fp_path, 'FP'), _rows(tc_path, 'TC'), FME.load_tracking(trk_path, empty_tracking_reason),
        empty_tracking_reason=empty_tracking_reason)


def _write(path, obj):
    os.makedirs(os.path.dirname(os.path.abspath(path)) or '.', exist_ok=True)
    with open(path, 'w', encoding='utf-8') as f:
        json.dump(obj, f, ensure_ascii=False, indent=1)


def verify(ledger, fp_path, tc_path, trk_path, report=None):
    reason = ledger.get('kinds', {}).get('trk', {}).get('emptyTrackingReason')
    fresh = build(fp_path, tc_path, trk_path, empty_tracking_reason=reason)
    drifts = []
    if FME._sha({k: v for k, v in ledger.items() if k != 'ledgerDigest'}) != ledger.get('ledgerDigest'):
        drifts.append({'check': 'LEDGER_CONTENT'})
    if fresh['ledgerDigest'] != ledger.get('ledgerDigest'):
        drifts.append({'check': 'LEDGER_DIGEST',
                       'expected': ledger.get('ledgerDigest'),
                       'actual': fresh['ledgerDigest']})
    for kind, want in (ledger.get('kinds') or {}).items():
        got = fresh['kinds'].get(kind) or {}
        for field in ('count', 'idSetSha256', 'featureKeySetSha256',
                      'canonicalRowsSha256'):
            if want.get(field) != got.get(field):
                drifts.append({'check': f'KIND_{field.upper()}', 'kind': kind,
                               'expected': want.get(field), 'actual': got.get(field)})
        if want.get('statusCounts') != got.get('statusCounts'):
            drifts.append({'check': 'KIND_STATUS_COUNTS', 'kind': kind,
                           'expected': want.get('statusCounts'),
                           'actual': got.get('statusCounts')})
    for metric, want in (ledger.get('metrics') or {}).items():
        got = fresh['metrics'].get(metric) or {}
        for field in ('value', 'denominatorCount', 'denominatorIdsSha256',
                      'numeratorIdsSha256', 'weightedNumeratorSha256',
                      'gatingTraceSha256'):
            if want.get(field) != got.get(field):
                drifts.append({'check': f'METRIC_{field.upper()}', 'metric': metric,
                               'expected': want.get(field), 'actual': got.get(field)})
    parity = None
    if report:
        rep = _read(report, 'migration-eval')
        parity = _report_parity(fresh, rep)
    return {'ok': not drifts and (parity is None or parity['ok']),
            'ledgerDigest': fresh['ledgerDigest'], 'drifts': drifts,
            'reportParity': parity}


def _report_parity(ledger, rep):
    """台账重算值 vs 已发布报告值（证明发布数字可被独立复算）。"""
    mapping = {
        'coverageStrict': ('featureCoverage', 'ratioStrict'),
        'coverageLoose': ('featureCoverage', 'ratioLoose'),
        'coverageStrictExPlatform': ('featureCoverage', 'ratioStrictExPlatform'),
        'behaviorEquivalence': ('behaviorEquivalence', 'ratio'),
        'trackingStrict': ('trackingParity', 'ratioStrict'),
        'trackingLoose': ('trackingParity', 'ratioLoose'),
    }
    bad = []
    for metric, (section, field) in mapping.items():
        group = rep.get(section) or {}
        node = group.get(field)
        want = ledger['metrics'][metric]['value']
        equal = (node is None if want is None else
                 type(node) in (int, float) and abs(want - node) <= 1e-9)
        if field not in group or not equal:
            bad.append({'metric': metric, 'ledger': want, 'report': node})
    reason = ledger['kinds']['trk'].get('emptyTrackingReason')
    if reason is not None:
        measurement = rep.get('measurement') or {}
        denominator = (rep.get('trackingParity') or {}).get('denominator')
        if (type(denominator) is not int or denominator != 0 or measurement.get('quality') != 'diagnostic'
                or measurement.get('emptyTrackingReason') != reason):
            bad.append({'metric': 'trackingParity', 'ledger': reason, 'report': '零分母或诊断声明不一致'})
    return {'ok': not bad, 'mismatches': bad,
            'note': '台账按 fp/tc/trk 输入重算；报告按 P3 汇聚口径发布，二者应逐位相等'}


def diff(a, b, labels=('a', 'b')):
    out = []
    for metric in sorted(set((a.get('metrics') or {})) | set((b.get('metrics') or {}))):
        ma = (a.get('metrics') or {}).get(metric) or {}
        mb = (b.get('metrics') or {}).get(metric) or {}
        same_den = ma.get('denominatorIdsSha256') == mb.get('denominatorIdsSha256')
        same_num = ma.get('numeratorIdsSha256') == mb.get('numeratorIdsSha256')
        same_w = ma.get('weightedNumeratorSha256') == mb.get('weightedNumeratorSha256')
        same_val = ma.get('value') == mb.get('value')
        if same_den and same_num and same_w:
            verdict = 'LIST_IDENTICAL' if same_val else 'VALUE_DRIFT'
        else:
            verdict = 'LIST_DRIFT'
        out.append({'metric': metric,
                    'value': [ma.get('value'), mb.get('value')],
                    'delta': (None if ma.get('value') is None or mb.get('value') is None
                              else round(mb['value'] - ma['value'], 5)),
                    'sameDenominatorList': same_den,
                    'sameNumeratorList': same_num,
                    'sameWeightedNumerator': same_w,
                    'sameValue': same_val,
                    'verdict': verdict})
    kinds = {}
    for kind in sorted(set((a.get('kinds') or {})) | set((b.get('kinds') or {}))):
        ka = (a.get('kinds') or {}).get(kind) or {}
        kb = (b.get('kinds') or {}).get(kind) or {}
        kinds[kind] = {'count': [ka.get('count'), kb.get('count')],
                       'sameIdSet': ka.get('idSetSha256') == kb.get('idSetSha256'),
                       'sameFeatureKeySet': (ka.get('featureKeySetSha256')
                                             == kb.get('featureKeySetSha256')),
                       'sameStatusCounts': ka.get('statusCounts') == kb.get('statusCounts')}
    reasons = [((doc.get('kinds') or {}).get('trk') or {}).get('emptyTrackingReason')
               for doc in (a, b)]
    same_scope = reasons[0] == reasons[1]
    if 'trk' in kinds and any(reasons):
        kinds['trk']['sameEmptyTrackingReason'] = same_scope
    verdict = ('SAME_METRIC_INPUTS'
               if same_scope and all(r['verdict'] == 'LIST_IDENTICAL' for r in out)
               else 'METRIC_INPUTS_DRIFT')
    return {'a': labels[0], 'b': labels[1], 'verdict': verdict,
            'kinds': kinds, 'metrics': out,
            'ledgerDigest': [a.get('ledgerDigest'), b.get('ledgerDigest')]}


def _round_paths(directory):
    f = os.path.join(directory, 'functional')
    fp = os.path.join(f, 'fp.jsonl')
    tc = os.path.join(f, 'tc.jsonl')
    trk = os.path.join(f, 'trk.jsonl')
    for label, p in (('fp', fp), ('tc', tc), ('trk', trk)):
        if not os.path.exists(p):
            die(f'--round 需要 {label} 输入: {p}')
    ledger = os.path.join(f, 'metric-ledger.json')
    if not os.path.exists(ledger):
        die(f'--round 缺少台账: {ledger}')
    report = os.path.join(f, 'migration-eval.json')
    return ledger, fp, tc, trk, (report if os.path.exists(report) else None)


def self_test():
    import tempfile
    tmp = tempfile.mkdtemp(prefix='metric-ledger-')
    fp = [
        {'id': 'F1', 'module': 'M', 'title': 'a', 'status': 'full', 'featureKey': 'k1'},
        {'id': 'F2', 'module': 'M', 'title': 'b', 'status': 'part', 'featureKey': 'k2'},
        {'id': 'F3', 'module': 'M', 'title': 'c', 'status': 'none', 'featureKey': 'k3'},
    ]
    tc = [
        {'id': 'T1', 'title': 't1', 'fps': ['F1'], 'result': None, 'featureKey': 'q1'},
        {'id': 'T2', 'title': 't2', 'fps': ['F3'], 'result': None, 'featureKey': 'q2'},
    ]
    trk = [
        {'id': 'K1', 'name': 'a', 'group': 'G', 'status': 'ok', 'featureKey': 'r1'},
        {'id': 'K2', 'name': 'b', 'group': 'G', 'status': 'part', 'featureKey': 'r2'},
    ]

    def write(rows, name):
        p = os.path.join(tmp, name)
        with open(p, 'w', encoding='utf-8') as f:
            for r in rows:
                f.write(json.dumps(r, ensure_ascii=False) + '\n')
        return p

    fp_p, tc_p, trk_p = write(fp, 'fp.jsonl'), write(tc, 'tc.jsonl'), write(trk, 'trk.jsonl')
    led = build(fp_p, tc_p, trk_p)
    assert led['ledgerDigest'] and led['schema'] == LEDGER_SCHEMA, led

    # 与 P3 compute 的公式逐位一致
    m = FME.compute(fp, tc, trk, 0.85, boot=200)
    assert led['metrics']['coverageStrict']['value'] == m['featureCoverage']['ratioStrict']
    assert led['metrics']['coverageLoose']['value'] == m['featureCoverage']['ratioLoose']
    assert led['metrics']['behaviorEquivalence']['value'] == m['behaviorEquivalence']['ratio']
    assert led['metrics']['trackingStrict']['value'] == m['trackingParity']['ratioStrict']
    assert led['metrics']['trackingLoose']['value'] == m['trackingParity']['ratioLoose']

    # 同输入重算 → 同摘要
    led2 = build(fp_p, tc_p, trk_p)
    assert led2['ledgerDigest'] == led['ledgerDigest']
    assert verify(led, fp_p, tc_p, trk_p)['ok']

    # 改一条状态（part→full）→ 分母列表不变、分子列表/数值变
    fp_b = [dict(x) for x in fp]
    fp_b[1]['status'] = 'full'
    fp_b_p = write(fp_b, 'fp-b.jsonl')
    led_b = build(fp_b_p, tc_p, trk_p)
    d = diff(led, led_b)
    row = {r['metric']: r for r in d['metrics']}['coverageStrict']
    assert row['verdict'] == 'LIST_DRIFT', row
    assert row['sameDenominatorList'] and not row['sameNumeratorList'], row
    assert d['verdict'] == 'METRIC_INPUTS_DRIFT'

    # 改 featureKey 但保持 id/状态 → 身份漂移必须体现
    fp_c = [dict(x) for x in fp]
    fp_c[0]['featureKey'] = 'k1-renamed'
    fp_c_p = write(fp_c, 'fp-c.jsonl')
    led_c = build(fp_c_p, tc_p, trk_p)
    assert led_c['ledgerDigest'] != led['ledgerDigest']
    assert diff(led, led_c)['verdict'] == 'METRIC_INPUTS_DRIFT'

    # 篡改台账 → verify 失败
    bad = json.loads(json.dumps(led))
    bad['metrics']['coverageStrict']['numeratorIdsSha256'] = 'tampered'
    v = verify(bad, fp_p, tc_p, trk_p)
    assert not v['ok'] and any(x['check'] == 'METRIC_NUMERATORIDSSHA256'
                               for x in v['drifts']), v

    import shutil
    shutil.rmtree(tmp)
    print('[metric-ledger] SELF-TEST PASS（公式一致/重算同摘要/状态漂移/身份漂移/篡改拦截）')


def main():
    ap = argparse.ArgumentParser(description='指标台账：统计列表身份与数值可复核')
    sub = ap.add_subparsers(dest='cmd')
    b = sub.add_parser('build', help='从输入 JSONL 生成台账')
    b.add_argument('--fp', required=True)
    b.add_argument('--tc', required=True)
    b.add_argument('--trk', required=True)
    b.add_argument('--empty-tracking-reason', help='仅诊断，须提供零字节 TRK 文件并说明检索范围和原因')
    b.add_argument('--out', required=True)
    v = sub.add_parser('verify', help='从输入重算并核对台账/报告')
    v.add_argument('--ledger')
    v.add_argument('--round')
    v.add_argument('--fp')
    v.add_argument('--tc')
    v.add_argument('--trk')
    v.add_argument('--report')
    d = sub.add_parser('diff', help='比较两份台账的列表与数值漂移')
    d.add_argument('--a', required=True)
    d.add_argument('--b', required=True)
    d.add_argument('--out')
    ap.add_argument('--self-test', action='store_true')
    a = ap.parse_args()

    if a.self_test:
        self_test()
        return 0

    if a.cmd == 'build':
        led = build(a.fp, a.tc, a.trk, empty_tracking_reason=a.empty_tracking_reason)
        _write(a.out, led)
        log(f"台账 {a.out} · digest={led['ledgerDigest'][:16]}… · "
            f"FP {led['kinds']['fp']['count']} / TC {led['kinds']['tc']['count']} / "
            f"TRK {led['kinds']['trk']['count']}")
        return 0

    if a.cmd == 'verify':
        if a.round:
            ledger_p, fp_p, tc_p, trk_p, report = _round_paths(a.round)
        else:
            ledger_p, fp_p, tc_p, trk_p = a.ledger, a.fp, a.tc, a.trk
            report = a.report
        if not all((ledger_p, fp_p, tc_p, trk_p)):
            die('verify 需要 --round，或 --ledger + --fp/--tc/--trk')
        r = verify(_read(ledger_p, '台账'), fp_p, tc_p, trk_p, report)
        print(json.dumps(r, ensure_ascii=False, indent=1))
        if not r['ok']:
            die('台账与输入不一致（统计列表或数值漂移）')
        log('台账与输入逐位一致')
        return 0

    if a.cmd == 'diff':
        r = diff(_read(a.a, '台账 A'), _read(a.b, '台账 B'))
        if a.out:
            _write(a.out, r)
        print(json.dumps(r, ensure_ascii=False, indent=1))
        log(f"裁决 {r['verdict']}")
        return 0 if r['verdict'] == 'SAME_METRIC_INPUTS' else 3

    die('需要 build / verify / diff 之一，或 --self-test')
    return 2


if __name__ == '__main__':
    sys.exit(main())
