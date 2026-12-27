#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""跨评估可比性门禁（comparability gate · 两份测量记录能不能直接比）。

问题：两次独立评估各自冻结、各自计算，数字都「可复现」，但**未必可比**。
直接拿两个百分比相减，会把公式版本差异、分母构成变化误读成业务进退。

本脚本不重算指标，只做机械裁决：

  1. 公式版本一致？      不一致 → 不可比（先升版本/重跑）
  2. 契约版本一致？      不一致 → 不可比
  3. 分母是否一致？      一致 → 可直接比（DIRECT）
  4. 分母不同时：        必须有共同核心映射（crosswalk），并按覆盖率分级
  5. 测量锁是否漂移？    漂移 → 不可比（先解释构成变化或重建基线）

裁决档位（按严格度递减）：

  COMPARABLE_DIRECT          同公式/同契约/同分母，可直接比较
  COMPARABLE_COMMON_CORE     分母不同，但共同核心映射覆盖率 HIGH 且自检通过
  COMPARABLE_WITH_DISCLOSURE 只能并列披露（覆盖率 MEDIUM / 分母未锁定）
  NOT_COMPARABLE             公式/契约不一致、锁漂移、覆盖率 LOW 或缺少映射

输入可以是 report（migration-eval.json）、lock（measurement.lock.json）、
crosswalk（crosswalk.json），或包含它们的目录。

用法：
  compare_gate.py --a runA/ --b runB/ --out compare-gate.json
  compare_gate.py --a a.lock.json --b b.lock.json --crosswalk crosswalk.json
  compare_gate.py --self-test
"""
import argparse
import json
import os
import sys

import measurement_lock as ML

AUTO_DERIVED_DISCLOSE = 0.10
AUTO_DERIVED_BLOCK = 0.25


def die(msg):
    print(f'[compare-gate] FAIL {msg}', file=sys.stderr)
    sys.exit(2)


def log(msg):
    print(f'[compare-gate] {msg}', file=sys.stderr)


def _read_json(path, what):
    if not os.path.exists(path):
        die(f'{what} 不存在: {path}')
    try:
        obj = json.load(open(path, encoding='utf-8'))
    except json.JSONDecodeError as e:
        die(f'{what} JSON 解析失败: {e}')
    if not isinstance(obj, dict):
        die(f'{what} 必须是 JSON 对象')
    return obj


def resolve(path):
    """把 report / lock / crosswalk / 目录统一解析为 side 对象。"""
    side = {'path': path, 'report': None, 'lock': None, 'crosswalk': None}
    if os.path.isdir(path):
        rp = os.path.join(path, 'functional', 'migration-eval.json')
        if os.path.exists(rp):
            side['report'] = _read_json(rp, 'report')
        mp = os.path.join(path, 'functional', 'run-manifest.json')
        if os.path.exists(mp):
            side['manifest'] = _read_json(mp, 'run-manifest')
        lp = os.path.join(path, 'measurement.lock.json')
        if os.path.exists(lp):
            side['lock'] = _read_json(lp, 'lock')
        cp = os.path.join(path, 'crosswalk.json')
        if os.path.exists(cp):
            side['crosswalk'] = _read_json(cp, 'crosswalk')
        if not any(side[k] for k in ('report', 'lock', 'crosswalk')):
            die(f'目录中未找到 report/lock/crosswalk: {path}')
        return side

    obj = _read_json(path, '输入')
    if 'denominator' in obj and 'inputs' in obj:
        side['lock'] = obj
    elif 'commonCore' in obj and 'comparability' in obj:
        side['crosswalk'] = obj
    elif 'measurement' in obj or 'featureCoverage' in obj:
        side['report'] = obj
    else:
        die(f'无法识别输入类型（需 report/lock/crosswalk）: {path}')
    return side


def _kind(side):
    found = [k for k in ('report', 'lock', 'crosswalk') if side.get(k)]
    return 'directory' if len(found) > 1 else (found[0] if found else 'unknown')


def _formula(side):
    if side.get('report'):
        return side['report'].get('formulaVersion') or \
            (side['report'].get('measurement') or {}).get('formulaVersion')
    if side.get('lock'):
        return side['lock'].get('formulaVersion')
    return None


def _contract(side):
    for key in ('report', 'lock', 'crosswalk'):
        obj = side.get(key)
        if not obj:
            continue
        if obj.get('contractVersion'):
            return obj['contractVersion']
        inner = obj.get('measurement') or {}
        if inner.get('contractVersion'):
            return inner['contractVersion']
    return None


def _denominator(side):
    if side.get('lock'):
        return side['lock'].get('denominator')
    if side.get('report'):
        return ((side['report'].get('measurement') or {}).get('lock') or {}).get('denominator')
    return None


def _lock_ok(side):
    if side.get('report'):
        return ((side['report'].get('measurement') or {}).get('lock') or {}).get('ok')
    return None


def _denominator_compare(a, b):
    da, db = _denominator(a), _denominator(b)
    if not da or not db:
        return {'known': False, 'equal': False, 'diffKinds': []}
    keys = sorted(set(da) | set(db))
    diff = []
    for k in keys:
        x, y = (da.get(k) or {}), (db.get(k) or {})
        if x.get('count') != y.get('count') or x.get('idsSha256') != y.get('idsSha256'):
            diff.append(k)
    return {'known': True, 'equal': not diff, 'diffKinds': diff,
            'a': {k: {'count': (da.get(k) or {}).get('count'),
                      'idsSha256': (da.get(k) or {}).get('idsSha256')} for k in keys},
            'b': {k: {'count': (db.get(k) or {}).get('count'),
                      'idsSha256': (db.get(k) or {}).get('idsSha256')} for k in keys}}


def _crosswalk_info(explicit, *sides):
    cw, source = explicit, 'explicit'
    if not cw:
        for s in sides:
            if s.get('crosswalk'):
                cw, source = s['crosswalk'], 'input'
                break
            rep = s.get('report') or {}
            summary = (rep.get('measurement') or {}).get('crosswalk')
            if summary:
                cw, source = summary, 'report'
                break
    if not cw:
        return {'present': False, 'coverageLabel': None, 'selfCheckOk': None,
                'source': None}
    comp = cw.get('comparability') or {}
    self_ok = (cw.get('selfCheck') or {}).get('ok')
    if self_ok is None:
        self_ok = cw.get('selfCheckOk')
    return {'present': True, 'coverageLabel': comp.get('coverageLabel'),
            'selfCheckOk': self_ok, 'source': source,
            'asMeasuredDelta': comp.get('asMeasuredDelta'),
            'commonCoreDelta': comp.get('commonCoreDelta'),
            'commonCoreShare': comp.get('commonCoreShare'),
            'sensitivity': comp.get('sensitivity')}


def _module_map(side):
    """取模块映射摘要（measurement.lock.moduleMap 或报告 measurement.moduleMap）。"""
    for key in ('lock', 'report'):
        obj = side.get(key) or {}
        mm = obj.get('moduleMap') or (obj.get('measurement') or {}).get('moduleMap')
        if mm:
            return mm
    return {}


def _construct(side):
    """取指标构造信息：锁/报告里的 construct，或从 behaviorEquivalence 兜底。"""
    for key in ('lock', 'report'):
        obj = side.get(key) or {}
        c = obj.get('construct') or (obj.get('measurement') or {}).get('construct')
        if c:
            return c
    be = (side.get('report') or {}).get('behaviorEquivalence') or {}
    den = be.get('denominator') or 0
    if be:
        return {'autoDerivedShare': round(be.get('autoDerived', 0) / den, 5) if den else None,
                'gatingPolicySha256': None}
    return {}


def _identity_version(side):
    for key in ('lock', 'report'):
        obj = side.get(key) or {}
        ident = obj.get('identity') or (obj.get('measurement') or {}).get('identity')
        if ident:
            return ident.get('version') or ident.get('featureKeyVersion')
    return None


def _code_graph(side):
    man = side.get('manifest') or {}
    if man.get('codeGraph'):
        return man['codeGraph']
    meas = (side.get('report') or {}).get('measurement') or {}
    return meas.get('codeGraph') or None


def _ledger_metrics(side):
    man = side.get('manifest') or {}
    led = man.get('metricLedger') or {}
    if not led:
        meas = (side.get('report') or {}).get('measurement') or {}
        led = meas.get('metricLedger') or {}
    metrics = led.get('metrics') or {}
    if not metrics:
        return None
    return {k: {f: v.get(f) for f in ('denominatorIdsSha256',
                                      'numeratorIdsSha256',
                                      'weightedNumeratorSha256')}
            for k, v in metrics.items()}


def _graph_compare(ga, gb):
    """同项目两轮的图谱契约比对，只返回会影响可比性的字段。"""
    out = {'analyzerProfileMismatch': False, 'schemaMismatch': False,
           'stale': False, 'snapshotMismatchOnSameTree': False,
           'treeChanged': False, 'known': False}
    ga, gb = ga or {}, gb or {}
    sides = [s for s in ('source', 'target')
             if (ga.get(s) or {}).get('available')
             and (gb.get(s) or {}).get('available')]
    if not sides:
        return out
    out['known'] = True
    for s in sides:
        a, b = ga[s], gb[s]
        if a.get('analyzerProfileSha256') != b.get('analyzerProfileSha256'):
            out['analyzerProfileMismatch'] = True
        if (a.get('graphSchemaVersion') is not None
                and b.get('graphSchemaVersion') is not None
                and a.get('graphSchemaVersion') != b.get('graphSchemaVersion')):
            out['schemaMismatch'] = True
        if a.get('consistent') is False or b.get('consistent') is False:
            out['stale'] = True
        if a.get('treeHash') != b.get('treeHash'):
            out['treeChanged'] = True
        elif a.get('snapshotDigest') != b.get('snapshotDigest'):
            out['snapshotMismatchOnSameTree'] = True
    return out


def _ledger_compare(la, lb):
    if not la or not lb:
        return None
    for k in set(la) | set(lb):
        x, y = la.get(k) or {}, lb.get(k) or {}
        for f in ('denominatorIdsSha256', 'numeratorIdsSha256',
                  'weightedNumeratorSha256'):
            if x.get(f) != y.get(f):
                return False
    return True


def _side_summary(side):
    return {
        'path': side.get('path'),
        'kind': _kind(side),
        'contractVersion': _contract(side),
        'formulaVersion': _formula(side),
        'lockOk': _lock_ok(side),
        'identityVersion': _identity_version(side),
        'denominator': _denominator(side),
        'codeGraph': _code_graph(side),
    }


def compare(a_side, b_side, crosswalk=None):
    """返回可比性裁决（不落盘）。"""
    checks = []

    def check(name, ok, detail):
        checks.append({'name': name, 'ok': bool(ok), 'detail': detail})

    fa, fb = _formula(a_side), _formula(b_side)
    formula_known = fa is not None and fb is not None
    formula_equal = formula_known and fa == fb
    check('formula-present', formula_known,
          f'{fa!r} vs {fb!r}' if formula_known else '至少一侧缺少 formulaVersion')
    check('formula-equal', formula_equal, f'{fa!r} vs {fb!r}')

    ca, cb = _contract(a_side), _contract(b_side)
    contract_equal = ca is not None and cb is not None and ca == cb
    check('contract-equal', contract_equal, f'{ca!r} vs {cb!r}')

    la, lb = _lock_ok(a_side), _lock_ok(b_side)
    lock_ok = not (la is False or lb is False)
    check('lock-not-drifted', lock_ok, f'lockOk {la!r} / {lb!r}')

    dc = _denominator_compare(a_side, b_side)
    check('denominator-known', dc['known'],
          '双方均提供分母摘要' if dc['known'] else '至少一侧无分母摘要（as-measured only）')
    if dc['known']:
        check('denominator-equal', dc['equal'],
              '一致' if dc['equal'] else f'不同: {dc["diffKinds"]}')

    cw = _crosswalk_info(crosswalk, a_side, b_side)
    if dc['known'] and not dc['equal']:
        check('crosswalk-present', cw['present'],
              '分母不同必须提供共同核心映射' if not cw['present'] else cw['source'])
        if cw['present']:
            check('crosswalk-selfcheck', cw['selfCheckOk'] is not False,
                  f'selfCheckOk={cw["selfCheckOk"]}')
            check('crosswalk-coverage',
                  cw['coverageLabel'] in ('HIGH', 'MEDIUM'),
                  f'coverageLabel={cw["coverageLabel"]}')

    # 指标构造可比性：gating 策略 / autoDerived 占比 / 身份版本
    con_a, con_b = _construct(a_side), _construct(b_side)
    construct_known = bool(con_a) and bool(con_b)
    gating_a = con_a.get('gatingPolicySha256')
    gating_b = con_b.get('gatingPolicySha256')
    gating_mismatch = bool(gating_a and gating_b and gating_a != gating_b)
    share_a, share_b = con_a.get('autoDerivedShare'), con_b.get('autoDerivedShare')
    auto_gap = (abs(share_a - share_b)
                if share_a is not None and share_b is not None else None)
    if construct_known:
        check('construct-gating-equal', not gating_mismatch,
              f'{gating_a!r} vs {gating_b!r}')
        check('construct-auto-derived-gap',
              auto_gap is None or auto_gap <= AUTO_DERIVED_DISCLOSE,
              f'autoDerivedShare gap={auto_gap}')
    ida, idb = _identity_version(a_side), _identity_version(b_side)
    identity_mismatch = bool(ida and idb and ida != idb)
    if ida and idb:
        check('identity-version-equal', not identity_mismatch, f'{ida!r} vs {idb!r}')

    mma, mmb = _module_map(a_side), _module_map(b_side)
    mm_a_sha, mm_b_sha = mma.get('sha256'), mmb.get('sha256')
    module_map_mismatch = bool(mm_a_sha and mm_b_sha and mm_a_sha != mm_b_sha)
    module_map_known = bool(mm_a_sha and mm_b_sha)
    if module_map_known:
        check('module-map-equal', not module_map_mismatch,
              f'{mm_a_sha[:12] if mm_a_sha else None}… vs '
              f'{mm_b_sha[:12] if mm_b_sha else None}…')

    ga, gb = _code_graph(a_side), _code_graph(b_side)
    gc = _graph_compare(ga, gb)
    if gc['known']:
        check('code-graph-analyzer-profile-equal',
              not gc['analyzerProfileMismatch'],
              '分析器画像不同（版本/规则/跳过目录/模块映射）')
        check('code-graph-schema-equal', not gc['schemaMismatch'],
              '图谱 schema 版本不同')
        check('code-graph-consistent', not gc['stale'],
              '至少一侧图谱与源码树不一致（图谱过期）')
        check('code-graph-snapshot-equal-on-same-tree',
              not gc['snapshotMismatchOnSameTree'],
              '同源码树 + 同逻辑，图谱快照不同（重建非确定性）')
    la = _ledger_metrics(a_side)
    lb = _ledger_metrics(b_side)
    ledger_same = _ledger_compare(la, lb)
    if ledger_same is not None:
        check('metric-lists-equal', ledger_same,
              '计算各指标时采样到的统计列表一致' if ledger_same
              else '统计列表不同（分母/分子成员变化）')

    reasons = []
    if not formula_known:
        verdict = 'NOT_COMPARABLE'
        reasons.append('公式版本缺失，无法证明同口径')
    elif not formula_equal:
        verdict = 'NOT_COMPARABLE'
        reasons.append(f'公式版本不一致（{fa} ≠ {fb}）：不可直接横比')
    elif not contract_equal:
        verdict = 'NOT_COMPARABLE'
        reasons.append('契约版本缺失或不一致')
    elif not lock_ok:
        verdict = 'NOT_COMPARABLE'
        reasons.append('测量锁漂移：先解释构成变化或重建基线，再比较')
    elif dc['known'] and dc['equal']:
        verdict = 'COMPARABLE_DIRECT'
        reasons.append('同公式/同契约/同分母，可直接比较')
    elif not dc['known']:
        verdict = 'COMPARABLE_WITH_DISCLOSURE'
        reasons.append('分母未锁定/未验证：只能按 as-measured 并列披露，不得声称同分母')
    elif not cw['present']:
        verdict = 'NOT_COMPARABLE'
        reasons.append('分母不同且未提供共同核心映射')
    elif cw['selfCheckOk'] is False:
        verdict = 'NOT_COMPARABLE'
        reasons.append('共同核心映射自检未通过（权重/桶不守恒）')
    elif cw['coverageLabel'] == 'HIGH':
        verdict = 'COMPARABLE_COMMON_CORE'
        reasons.append('分母不同，按共同核心（HIGH 覆盖）比较；as-measured 仍需并列')
    elif cw['coverageLabel'] == 'MEDIUM':
        verdict = 'COMPARABLE_WITH_DISCLOSURE'
        reasons.append('分母不同且共同核心覆盖 MEDIUM：common-core 只作参考，需并列披露')
    elif cw['coverageLabel'] == 'LOW':
        verdict = 'NOT_COMPARABLE'
        reasons.append('分母不同且共同核心覆盖 LOW：映射不足以支撑比较')
    else:
        verdict = 'NOT_COMPARABLE'
        reasons.append('分母不同且共同核心覆盖率未知')

    # 构造/身份不一致时，即使分母/公式相同也不能直接横比
    if verdict != 'NOT_COMPARABLE' and identity_mismatch:
        verdict = 'NOT_COMPARABLE'
        reasons.append('功能身份版本不一致（featureKey 口径不同）：分母身份不可对齐')
    elif verdict != 'NOT_COMPARABLE' and gating_mismatch:
        verdict = 'NOT_COMPARABLE'
        reasons.append('判定构造不一致（gatingPolicy 不同）：两个数字不同源')
    elif verdict != 'NOT_COMPARABLE' and auto_gap is not None and auto_gap > AUTO_DERIVED_BLOCK:
        verdict = 'NOT_COMPARABLE'
        reasons.append(f'autoDerived 占比差 {auto_gap:.2f} > {AUTO_DERIVED_BLOCK}：'
                       '行为等价由不同构造生成，不可直接比较')
    elif verdict == 'COMPARABLE_DIRECT' and auto_gap is not None \
            and auto_gap > AUTO_DERIVED_DISCLOSE:
        verdict = 'COMPARABLE_WITH_DISCLOSURE'
        reasons.append(f'autoDerived 占比差 {auto_gap:.2f} > {AUTO_DERIVED_DISCLOSE}：'
                       '只能并列披露，不得声称同构造')
    # 代码图谱契约不一致：分析逻辑/快照/过期图解都会让两个数字不同源
    if verdict != 'NOT_COMPARABLE' and (
            gc['analyzerProfileMismatch'] or gc['schemaMismatch']
            or gc['stale'] or gc['snapshotMismatchOnSameTree']):
        verdict = 'NOT_COMPARABLE'
        if gc['analyzerProfileMismatch']:
            reasons.append('代码分析逻辑不同（analyzerProfile 不一致）：符号集合不可比')
        elif gc['schemaMismatch']:
            reasons.append('图谱 schema 版本不同：符号集合不可比')
        elif gc['stale']:
            reasons.append('图谱与源码树不一致（图谱过期）：指标不可信')
        else:
            reasons.append('同源码树 + 同逻辑但图谱快照不同（重建非确定性）')
    elif verdict == 'COMPARABLE_DIRECT' and gc['treeChanged']:
        verdict = 'COMPARABLE_WITH_DISCLOSURE'
        reasons.append('源码树不同：不是独立重复，只能按 as-measured 并列披露')
    # 统计列表不同：即使百分比相同，也不能声称「同一指标重复」
    if verdict == 'COMPARABLE_DIRECT' and ledger_same is False:
        verdict = 'COMPARABLE_WITH_DISCLOSURE'
        reasons.append('统计列表不同（metric ledger LIST_DRIFT）：'
                       '分子/分母成员已变，不得声称指标持平')

    # 模块映射不一致：common-core 依赖模块归属，HIGH 覆盖不可直接当同口径
    if verdict in ('COMPARABLE_COMMON_CORE', 'COMPARABLE_WITH_DISCLOSURE') \
            and module_map_mismatch:
        if verdict == 'COMPARABLE_COMMON_CORE':
            verdict = 'COMPARABLE_WITH_DISCLOSURE'
            reasons.append('两侧模块映射不同（moduleMapSha256 不一致）：'
                           'common-core 的模块聚合口径不同，只作并列披露')
        else:
            reasons.append('两侧模块映射不同：模块级对比需注明映射版本')
    # 弱映射敏感性：含弱/仅强两套 Δ 异向时，common-core 结论不稳，降级披露
    sens = (cw.get('sensitivity') or {})
    if verdict == 'COMPARABLE_COMMON_CORE' and sens.get('signStable') is False:
        verdict = 'COMPARABLE_WITH_DISCLOSURE'
        reasons.append('common-core 在含弱映射与仅强映射两套口径下 Δ 异向：'
                       '结论不稳健，只作并列披露')

    disclosures = {
        'COMPARABLE_DIRECT': '可直接比较；报告仍须紧邻披露分母与公式版本。',
        'COMPARABLE_COMMON_CORE': '共同核心为次口径，as-measured 为主口径，两者必须并列。',
        'COMPARABLE_WITH_DISCLOSURE': '只允许并列披露；不得把 common-core 当唯一结论。',
        'NOT_COMPARABLE': '不得比较；先对齐公式版本/分母，或补齐共同核心映射并重跑。',
    }
    result = {
        'contractVersion': ML.CONTRACT_VERSION,
        'tool': 'compare_gate.py',
        'a': _side_summary(a_side),
        'b': _side_summary(b_side),
        'checks': checks,
        'denominator': dc,
        'crosswalk': cw,
        'construct': {'a': con_a, 'b': con_b, 'autoDerivedGap': auto_gap,
                      'gatingMismatch': gating_mismatch},
        'identity': {'a': ida, 'b': idb, 'versionMismatch': identity_mismatch},
        'moduleMap': {'a': mm_a_sha, 'b': mm_b_sha,
                      'mismatch': module_map_mismatch},
        'codeGraph': {**gc, 'a': _side_summary(a_side).get('codeGraph'),
                      'b': _side_summary(b_side).get('codeGraph')},
        'metricLists': {'a': la is not None, 'b': lb is not None,
                        'equal': ledger_same},
        'verdict': verdict,
        'comparable': verdict != 'NOT_COMPARABLE',
        'reasons': reasons,
        'disclosure': disclosures[verdict],
    }
    core = {k: v for k, v in result.items() if k != 'selfCheck'}
    result['selfCheck'] = {
        'ok': True,
        'digest': ML.sha256_obj(core),
        'reproducible': '排序比较 + 无时间戳；同输入重跑同 digest',
    }
    return result


def _self_test():
    def lock(fv, count, ids, contract='mc-1'):
        return {'contractVersion': contract, 'formulaVersion': fv,
                'denominator': {'fp': {'count': count, 'idsSha256': ids}}}

    def side(lock_obj=None, report=None, crosswalk_obj=None):
        return {'path': '<synthetic>', 'lock': lock_obj, 'report': report,
                'crosswalk': crosswalk_obj}

    def report(fv, count, ids, lock_ok=True, label=None):
        r = {'formulaVersion': fv, 'featureCoverage': {},
             'measurement': {'contractVersion': 'mc-1',
                             'lock': {'ok': lock_ok,
                                      'denominator': {'fp': {'count': count,
                                                             'idsSha256': ids}}}}}
        if label:
            r['measurement']['crosswalk'] = {
                'comparability': {'coverageLabel': label,
                                  'asMeasuredDelta': -0.1, 'commonCoreDelta': 0.05},
                'selfCheckOk': True}
        return r

    def cw(label, ok=True):
        return {'comparability': {'coverageLabel': label},
                'selfCheck': {'ok': ok}}

    # 同公式/同分母 → DIRECT
    a = side(lock('mv-1', 3, 'x'))
    b = side(lock('mv-1', 3, 'x'))
    r = compare(a, b)
    assert r['verdict'] == 'COMPARABLE_DIRECT' and r['comparable'], r['reasons']
    # 同公式/不同分母 + HIGH 映射 → COMMON_CORE
    b2 = side(report=report('mv-1', 4, 'y', label='HIGH'))
    r2 = compare(a, b2)
    assert r2['verdict'] == 'COMPARABLE_COMMON_CORE', r2['reasons']
    # 不同分母 + 显式 LOW 映射 → NOT_COMPARABLE
    r3 = compare(a, side(lock('mv-1', 4, 'y')), crosswalk=cw('LOW'))
    assert r3['verdict'] == 'NOT_COMPARABLE' and not r3['comparable']
    # 分母不同但无映射 → NOT_COMPARABLE
    r4 = compare(a, side(lock('mv-1', 4, 'y')))
    assert r4['verdict'] == 'NOT_COMPARABLE'
    # 公式不一致 → NOT_COMPARABLE（即使分母一致）
    r5 = compare(a, side(lock('mv-2', 3, 'x')))
    assert r5['verdict'] == 'NOT_COMPARABLE'
    # 锁漂移 → NOT_COMPARABLE
    r6 = compare(a, side(report=report('mv-1', 3, 'x', lock_ok=False)))
    assert r6['verdict'] == 'NOT_COMPARABLE'
    # 分母未知 → WITH_DISCLOSURE（有公式/契约，但无分母摘要）
    bare = {'contractVersion': 'mc-1', 'formulaVersion': 'mv-1',
            'featureCoverage': {},
            'measurement': {'contractVersion': 'mc-1', 'lock': {'ok': True}}}
    r7 = compare(side(report=bare), side(report=dict(bare)))
    assert r7['verdict'] == 'COMPARABLE_WITH_DISCLOSURE', r7
    # 映射自检失败 → NOT_COMPARABLE
    r8 = compare(a, side(lock('mv-1', 4, 'y')), crosswalk=cw('HIGH', ok=False))
    assert r8['verdict'] == 'NOT_COMPARABLE'
    # 构造可比性：gating 不同 → NOT_COMPARABLE
    def lockc(fv, count, ids, share, gating='g1', ident='fk-1'):
        l = lock(fv, count, ids)
        l['construct'] = {'gatingPolicySha256': gating, 'autoDerivedShare': share}
        l['identity'] = {'version': ident}
        return l
    c1 = side(lockc('mv-1', 3, 'x', 0.10))
    c2 = side(lockc('mv-1', 3, 'x', 0.12, gating='g1'))
    r9 = compare(c1, c2)
    assert r9['verdict'] == 'COMPARABLE_DIRECT', r9['reasons']
    c3 = side(lockc('mv-1', 3, 'x', 0.10, gating='g2'))
    assert compare(c1, c3)['verdict'] == 'NOT_COMPARABLE'
    c4 = side(lockc('mv-1', 3, 'x', 0.40, gating='g1'))
    assert compare(c1, c4)['verdict'] == 'NOT_COMPARABLE'
    # 身份版本不同 → NOT_COMPARABLE
    c5 = side(lockc('mv-1', 3, 'x', 0.10, ident='fk-2'))
    assert compare(c1, c5)['verdict'] == 'NOT_COMPARABLE'

    # 代码图谱契约 / 指标台账
    def cg(profile='p1', schema='hg-1', tree='t1', snap='s1', ok=True):
        return {'source': {'available': True, 'analyzerProfileSha256': profile,
                           'graphSchemaVersion': schema, 'contractDigest': 'c',
                           'snapshotDigest': snap, 'treeHash': tree,
                           'consistent': ok},
                'target': {'available': True, 'analyzerProfileSha256': profile,
                           'graphSchemaVersion': schema, 'contractDigest': 'c',
                           'snapshotDigest': snap, 'treeHash': tree,
                           'consistent': ok}}

    def man(base, graph, ledger=None):
        o = dict(base)
        o['manifest'] = {'codeGraph': graph}
        if ledger:
            o['manifest']['metricLedger'] = {'metrics': ledger}
        return o

    led = {'coverageStrict': {'denominatorIdsSha256': 'd1',
                              'numeratorIdsSha256': 'n1',
                              'weightedNumeratorSha256': 'w1'}}
    gs = man(a, cg(), led)
    assert compare(gs, man(b, cg(), led))['verdict'] == 'COMPARABLE_DIRECT'
    assert compare(gs, man(b, cg(profile='p2'), led))['verdict'] == 'NOT_COMPARABLE'
    assert compare(gs, man(b, cg(snap='s2'), led))['verdict'] == 'NOT_COMPARABLE'
    assert compare(gs, man(b, cg(ok=False), led))['verdict'] == 'NOT_COMPARABLE'
    # 统计列表不同 → 只能披露（即使百分比可能相同）
    led2 = {'coverageStrict': {'denominatorIdsSha256': 'd1',
                               'numeratorIdsSha256': 'n2',
                               'weightedNumeratorSha256': 'w1'}}
    assert compare(gs, man(b, cg(), led2))['verdict'] == \
        'COMPARABLE_WITH_DISCLOSURE'
    assert compare(man(a, cg(), led), man(b, cg(), led))['verdict'] == \
        'COMPARABLE_DIRECT'

    # 确定性
    assert compare(a, b2)['selfCheck']['digest'] == r2['selfCheck']['digest']
    print('[compare-gate] SELF-TEST PASS（同分母 DIRECT / 分母不同需共同核心 / HIGH-MEDIUM-LOW '
          '分级 / 公式与契约不一致拦截 / 锁漂移拦截 / 分母未知降级披露 / '
          'gating 与 autoDerived 构造拦截 / 身份版本拦截 / 图谱与台账拦截 / 确定性摘要）')


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument('--a', help='记录 A：report/lock/crosswalk 或目录')
    ap.add_argument('--b', help='记录 B：report/lock/crosswalk 或目录')
    ap.add_argument('--crosswalk', help='显式共同核心映射 JSON（分母不同时）')
    ap.add_argument('--out', default='compare-gate.json')
    ap.add_argument('--allow-incomparable', action='store_true',
                    help='不可比时仍以 0 退出（裁决仍写入报告）')
    ap.add_argument('--self-test', action='store_true')
    a = ap.parse_args()
    if a.self_test:
        _self_test()
        return
    if not (a.a and a.b):
        die('需要 --a 与 --b（或 --self-test）')
    cw = _read_json(a.crosswalk, '共同核心映射') if a.crosswalk else None
    result = compare(resolve(a.a), resolve(a.b), crosswalk=cw)
    json.dump(result, open(a.out, 'w', encoding='utf-8'), ensure_ascii=False, indent=1)
    print(f"[compare-gate] {result['verdict']} · comparable={result['comparable']}")
    for reason in result['reasons']:
        print(f"[compare-gate]   - {reason}")
    print(f"[compare-gate] 输出 {a.out} · 自检 digest={result['selfCheck']['digest'][:16]}…")
    if not result['comparable'] and not a.allow_incomparable:
        sys.exit(2)


if __name__ == '__main__':
    main()
