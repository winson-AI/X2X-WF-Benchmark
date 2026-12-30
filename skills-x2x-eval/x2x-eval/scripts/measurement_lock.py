#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""测量契约执行器（measurement contract · 冻结口径 / 分母锁 / 台账 / 完整性审计 / 运行清单）。

定位：把「同一批输入换一轮就得到另一组数字」从不可见的口径漂移，收敛为可校验的契约对象。
本脚本只做机械校验，不参与 P1/P2 语义判定：

  build    P3 前冻结输入：逐类计数、文件摘要、ID 集摘要、状态摘要、枚举、公式版本、
           判定协议与证据快照摘要 → measurement.lock.json（lockDigest 自校验）
  verify   用当前输入复算并比对锁：分母漂移（ID/计数）与内容漂移（判定/证据）分开报告；
           lockDigest 不符 = 锁本体被改写（fail-closed）
  ledger   追加型台账：seq + prev + hash 形成哈希链，修正只能追加事件、不能改既有行
  audit    完整性审计：独立抽取清单的捕获-再捕获（Chapman）与样本覆盖（Good-Turing），
           只作为分母完整性风险披露，不把估计值写进分母
  --self-test 合成数据全链路自验证

设计纪律见 references/measurement-contract.md。
"""
import argparse
import hashlib
import json
import os
import sys
from collections import Counter
from datetime import datetime, timezone

CONTRACT_VERSION = 'mc-1'
FORMULA_VERSION = 'mv-1'
PROTOCOL_VERSION = 'mp-1'
IDENTITY_VERSION = 'fk-1'

FP_STATUSES = ('full', 'part', 'none', 'none-platform', 'none-dissolved')
TC_RESULTS = ('pass', 'fail', 'blocked', 'pending')
TRK_STATUSES = ('ok', 'part', 'miss')

ENUMS = {
    'fp.status': list(FP_STATUSES),
    'tc.result': list(TC_RESULTS) + [None],
    'trk.status': list(TRK_STATUSES),
}

DEFAULT_JUDGE = {
    'passes': 3,
    'minRuns': 3,
    'minAgreement': 0.8,
    'minKappa': 0.6,
    'auditRate': 0.1,
    'maxAuditError': 0.1,
    'maxPasses': 5,
    'stopping': 'K 次后若 κ 低于门槛则追加 1 轮（最多 maxPasses），仍不达标则发布 low-quality 标记',
    'blind': True,
    'seed': 42,
    # 轮内保留策略（先投票后置信，见 scripts/sample_retention.py）
    'retentionPolicy': 'vote-then-confidence',
    'confidenceThreshold': 0.85,
    'maxDropRate': 0.10,
    # 可靠性验收的补充口径（默认只披露；acceptance 显式打开才作为硬门禁）
    'boundaryDefinition': 'any-pass',
    'boundaryEmptyPolicy': 'not-applicable',
    'boundaryMinItems': 20,
    'requireKappaCI': False,
    'kappaCILower': 0.50,
    'overallKappaCILower': 0.60,
    'requirePrevalenceRobust': False,
    'boundaryPrevalenceCap': 0.85,
    'prevalenceRobustMetric': 'ac1',
    'prevalenceRobustMin': 0.60,
}

WEIGHTS = {
    'fp': {'strict': {'full': 1.0}, 'loose': {'full': 1.0, 'part': 0.5}},
    'trk': {'strict': {'ok': 1.0}, 'loose': {'ok': 1.0, 'part': 0.5}},
}

KIND_FIELD = {'fp': 'status', 'tc': 'result', 'trk': 'status'}
KIND_ENUM = {'fp': FP_STATUSES, 'tc': TC_RESULTS, 'trk': TRK_STATUSES}


def die(msg):
    print(f'[measurement-lock] FAIL {msg}', file=sys.stderr)
    sys.exit(2)


def log(msg):
    print(f'[measurement-lock] {msg}', file=sys.stderr)


def canonical(obj):
    return json.dumps(obj, ensure_ascii=False, sort_keys=True, separators=(',', ':'))


def sha256_obj(obj):
    return hashlib.sha256(canonical(obj).encode('utf-8')).hexdigest()


def sha256_file(path):
    h = hashlib.sha256()
    with open(path, 'rb') as f:
        for chunk in iter(lambda: f.read(1 << 20), b''):
            h.update(chunk)
    return h.hexdigest()


def load_jsonl(path, what='JSONL'):
    if not path or not os.path.exists(path):
        die(f'{what} 输入不存在: {path}（不静默 N/A）')
    rows = []
    for ln, line in enumerate(open(path, encoding='utf-8'), 1):
        line = line.strip()
        if not line or line.startswith('#'):
            continue
        try:
            obj = json.loads(line)
        except json.JSONDecodeError as e:
            die(f'{what} 第 {ln} 行 JSON 解析失败: {e}')
        if not isinstance(obj, dict) or not obj.get('id'):
            die(f'{what} 第 {ln} 行缺少 id')
        rows.append(obj)
    if not rows:
        die(f'{what} 为空（分母为 0 时测量无意义）')
    return rows


def _field(kind):
    return KIND_FIELD[kind]


def _value(row, kind):
    return row.get(_field(kind))


def _feature_key_stats(rows):
    """分母身份摘要：featureKey 覆盖、集合摘要、ID→key 映射与重复键。"""
    fks = [r['featureKey'] for r in rows
           if isinstance(r.get('featureKey'), str) and r['featureKey']]
    dup = sorted(k for k, n in Counter(fks).items() if n > 1)
    return {
        'withFeatureKey': len(fks),
        'featureKeyCoverage': round(len(fks) / len(rows), 5) if rows else None,
        'featureKeySetSha256': sha256_obj(sorted(set(fks))) if fks else None,
        'idToFeatureKeySha256': sha256_obj(
            {r['id']: r.get('featureKey') for r in sorted(rows, key=lambda x: x['id'])}),
        'duplicateFeatureKeys': dup[:20],
    }


def summarize_contract(path):
    """feature-contract.jsonl → 按类别汇总身份摘要（跳过 meta 头）。"""
    if not os.path.exists(path):
        die(f'功能身份契约不存在: {path}')
    rows = []
    for ln, line in enumerate(open(path, encoding='utf-8'), 1):
        line = line.strip()
        if not line or line.startswith('#'):
            continue
        try:
            obj = json.loads(line)
        except json.JSONDecodeError as e:
            die(f'功能身份契约第 {ln} 行解析失败: {e}')
        if not isinstance(obj, dict):
            die(f'功能身份契约第 {ln} 行不是对象')
        if 'id' not in obj:
            continue
        if not obj.get('featureKey'):
            die(f'功能身份契约 {obj.get("id")} 缺少 featureKey')
        rows.append(obj)
    if not rows:
        die(f'功能身份契约为空: {path}')
    by_kind = {}
    for r in rows:
        by_kind.setdefault(r.get('kind') or 'fp', []).append(r)
    kinds = {}
    for kind, rs in sorted(by_kind.items()):
        kinds[kind] = {'count': len(rs), **_feature_key_stats(rs)}
    return {'path': path, 'sha256': sha256_file(path), 'kinds': kinds}


def summarize_identity(inputs, contract=None):
    """输入身份摘要（featureKey 覆盖/集合）与可选契约摘要。"""
    kinds = {}
    for kind, info in inputs.items():
        kinds[kind] = {'count': info['count'], **(info.get('identity') or {})}
    return {
        'version': IDENTITY_VERSION,
        'kinds': kinds,
        'contract': summarize_contract(contract) if contract else None,
    }


def default_construct(gating=None):
    """指标构造的机械指纹：gating/权重/枚举/平台排除。"""
    g = gating or 'explicit-first（TC.result 显式优先；null → 关联 FP 状态 gating）'
    body = {
        'gating': g,
        'weights': WEIGHTS,
        'enums': ENUMS,
        'partWeight': 0.5,
        'platformExcluded': ['none-platform', 'none-dissolved'],
    }
    body['gatingPolicySha256'] = sha256_obj({
        'gating': body['gating'], 'weights': WEIGHTS, 'enums': ENUMS})
    return body


def summarize_input(path, kind, *, empty_tracking=False):
    """单类输入的机械摘要（只记录可比对字段，不把语义判断写入锁）。"""
    if kind not in KIND_FIELD:
        die(f'未知输入类型: {kind}')
    if empty_tracking:
        if kind != 'trk' or not os.path.isfile(path) or os.path.getsize(path) != 0:
            die('零埋点诊断输入已改变')
        rows = []
    else:
        rows = load_jsonl(path, kind.upper())
    ids = sorted(r['id'] for r in rows)
    if len(ids) != len(set(ids)):
        dup = [x for x, n in Counter(ids).items() if n > 1]
        die(f'{kind.upper()} 重复 id: {dup[:5]}（分母不可重复计数）')
    enum = KIND_ENUM[kind]
    bad = [r['id'] for r in rows if _value(r, kind) not in tuple(enum) + (None,)]
    if bad:
        die(f'{kind.upper()} 未知状态枚举: {bad[:5]} ∈ {list(enum) + [None]}')
    status_digest = sha256_obj([
        {'id': r['id'], 'value': _value(r, kind),
         'votes': r.get('votes') if isinstance(r.get('votes'), dict) else None}
        for r in sorted(rows, key=lambda x: x['id'])
    ])
    dist = Counter(str(_value(r, kind)) for r in rows)
    return {
        'path': path,
        'count': len(rows),
        'idsSha256': sha256_obj(ids),
        'statusSha256': status_digest,
        'fileSha256': sha256_file(path),
        'statusDistribution': {k: v for k, v in sorted(dist.items())},
        'enum': list(enum),
        'identity': _feature_key_stats(rows),
    }


def _without_digest(lock):
    return {k: v for k, v in lock.items() if k != 'lockDigest'}


def _strip(obj, key):
    return {k: v for k, v in obj.items() if k != key}


def build(fp, tc=None, trk=None, config=None, evidence_snapshot=None,
          formula_version=FORMULA_VERSION, judge=None, baseline_label=None,
          rejudge_report=None, feature_contract=None, construct=None,
          module_map=None, empty_tracking_reason=None):
    """冻结输入并返回 measurement.lock.json 对象（不落盘）。"""
    if formula_version != FORMULA_VERSION:
        log(f'WARN 自定义公式版本 {formula_version}（当前执行器实现 {FORMULA_VERSION}）——'
            '版本号必须与公式条文同步，不能只改字符串')
    inputs = {}
    if empty_tracking_reason is not None and (not trk or not isinstance(empty_tracking_reason, str)
                                               or not empty_tracking_reason.strip()):
        die('零埋点诊断需要 TRK 空文件与非空检索说明')
    for kind, path in (('fp', fp), ('tc', tc), ('trk', trk)):
        if path:
            empty = kind == 'trk' and empty_tracking_reason is not None
            inputs[kind] = summarize_input(path, kind, empty_tracking=empty)
            if empty:
                inputs[kind]['emptyTrackingReason'] = empty_tracking_reason
    if 'fp' not in inputs:
        die('build 至少需要 --fp（功能点分母是测量的前提）')

    j = dict(DEFAULT_JUDGE)
    if judge:
        j.update(judge)
    if j.get('passes', 0) < 3:
        die(f"judge.passes 必须 ≥3（当前 {j.get('passes')}）")
    if j.get('minRuns', 0) < 3:
        die(f"judge.minRuns 必须 ≥3（当前 {j.get('minRuns')}）")
    if not (0.0 < float(j.get('minAgreement', 0)) <= 1.0):
        die(f"judge.minAgreement 非法（0-1）: {j.get('minAgreement')!r}")
    if not (-1.0 <= float(j.get('minKappa', 0)) <= 1.0):
        die(f"judge.minKappa 非法（-1..1）: {j.get('minKappa')!r}")

    lock = {
        'contractVersion': CONTRACT_VERSION,
        'formulaVersion': formula_version,
        'baselineLabel': baseline_label or None,
        'inputs': inputs,
        'denominator': {k: {'count': v['count'], 'idsSha256': v['idsSha256']}
                        for k, v in inputs.items()},
        'enums': ENUMS,
        'gating': 'explicit-first（TC.result 显式优先；null → 关联 FP 状态 gating）',
        'weights': WEIGHTS,
        'identity': summarize_identity(inputs, feature_contract),
        'moduleMap': None,
        'construct': {**default_construct(), **(construct or {})},
        'judge': j,
        'evidenceSnapshot': None,
        'config': None,
        'rejudge': None,
    }

    if evidence_snapshot:
        if not os.path.exists(evidence_snapshot):
            die(f'证据快照不存在: {evidence_snapshot}')
        lock['evidenceSnapshot'] = {
            'path': evidence_snapshot,
            'sha256': sha256_file(evidence_snapshot),
        }
    if config:
        if not os.path.exists(config):
            die(f'配置文件不存在: {config}')
        lock['config'] = {'path': config, 'sha256': sha256_file(config)}
    if module_map:
        if not os.path.exists(module_map):
            die(f'模块映射不存在: {module_map}')
        lock['moduleMap'] = {'path': module_map, 'sha256': sha256_file(module_map)}

    if rejudge_report:
        if not os.path.exists(rejudge_report):
            die(f'轮内复判报告不存在: {rejudge_report}')
        rep = json.load(open(rejudge_report, encoding='utf-8'))
        buckets = rep.get('buckets') or {}
        base = {}
        unresolved = {}
        final = {}
        dropped = {}
        retention = {}
        ret_verdict = {}
        for kind in inputs:
            b = buckets.get(kind) or {}
            base[kind] = b.get('expected')
            final[kind] = b.get('final')
            unresolved[kind] = b.get('unresolved')
            dropped[kind] = b.get('dropped') or 0
            retention[kind] = (rep.get('summary') or {}).get('retentionPolicy')
            ret_verdict[kind] = (((rep.get('kinds') or {}).get(kind) or {})
                                 .get('retention') or {}).get('verdict')
            if retention[kind] != 'legacy' and ret_verdict[kind] not in (None, 'PASS'):
                die(f'{kind.upper()} 保留裁决 {ret_verdict[kind]} ≠ PASS'
                    f'（retentionPolicy={retention[kind]}；舍弃/缺判断不得进入 P3）')
            if base[kind] is not None and final[kind] is not None \
                    and unresolved[kind] is not None:
                if final[kind] + unresolved[kind] + dropped[kind] != base[kind]:
                    die(f'{kind.upper()} 复判守恒失败: final {final[kind]} + unresolved '
                        f'{unresolved[kind]} + dropped {dropped[kind]} ≠ baseline {base[kind]}')
            # 保留策略允许分母收缩，但必须：P3 输入 = final，且 dropRate 受预注册上限约束
            if final[kind] is not None and final[kind] != inputs[kind]['count']:
                if dropped[kind] and inputs[kind]['count'] == final[kind] + dropped[kind]:
                    rate = dropped[kind] / max(1, base[kind] or inputs[kind]['count'])
                    cap = float((lock.get('judge') or {}).get('maxDropRate',
                                                               DEFAULT_JUDGE['maxDropRate']))
                    if rate > cap:
                        die(f'{kind.upper()} dropRate {rate:.4f} > {cap}'
                            '（轮内舍弃不得绕过预注册上限）')
                else:
                    die(f'{kind.upper()} 锁计数 {inputs[kind]["count"]} ≠ 复判 final {final[kind]}'
                        '（final 应与 P3 输入一致；dropped 单列，且必须与 final 合并守恒）')
        lock['rejudge'] = {
            'path': rejudge_report,
            'sha256': sha256_file(rejudge_report),
            'protocol': rep.get('protocol'),
            'baseline': base,
            'final': final,
            'unresolved': unresolved,
            'dropped': dropped,
            'retentionPolicy': retention,
            'retentionVerdict': ret_verdict,
            'retention': {kk: ((rep.get('kinds') or {}).get(kk) or {}).get('retention')
                          for kk in inputs},
            'quality': (rep.get('summary') or {}).get('quality'),
            'selfCheckOk': (rep.get('selfCheck') or {}).get('ok'),
            'independence': (rep.get('independence') or {}),
            'effectiveK': (rep.get('summary') or {}).get('effectiveK'),
            'judgeMeta': (rep.get('judgeMeta') or {}),
        }

    lock['lockDigest'] = sha256_obj(_without_digest(lock))
    return lock


def verify_lock(lock, fp=None, tc=None, trk=None, config=None, evidence_snapshot=None,
                feature_contract=None, module_map=None):
    """复算并比对锁；返回 {ok, drifts, ...}。不抛出（由调用方决定是否 fail-closed）。"""
    drifts = []
    if lock.get('contractVersion') != CONTRACT_VERSION:
        drifts.append({'check': 'CONTRACT_VERSION', 'expected': CONTRACT_VERSION,
                       'actual': lock.get('contractVersion')})
    recomputed = sha256_obj(_without_digest(lock))
    if lock.get('lockDigest') != recomputed:
        drifts.append({'check': 'LOCK_DIGEST', 'expected': lock.get('lockDigest'),
                       'actual': recomputed, 'detail': '锁本体被改写（应重新 freeze 并留台账）'})
    for kind, path in (('fp', fp), ('tc', tc), ('trk', trk)):
        if not path:
            continue
        exp = (lock.get('inputs') or {}).get(kind)
        if not exp:
            drifts.append({'check': 'INPUT_MISSING_IN_LOCK', 'kind': kind, 'actual': path})
            continue
        empty = (kind == 'trk' and bool(exp.get('emptyTrackingReason'))
                 and os.path.isfile(path) and os.path.getsize(path) == 0)
        cur = summarize_input(path, kind, empty_tracking=empty)
        # 分母锁：ID 集/计数不符 = 分母漂移（fail-closed）
        for f in ('count', 'idsSha256'):
            if cur[f] != exp.get(f):
                drifts.append({'check': 'DENOMINATOR_DRIFT', 'kind': kind, 'field': f,
                               'expected': exp.get(f), 'actual': cur[f]})
        # 内容锁：文件/判定/证据摘要不符 = 内容漂移（是否致命由调用方 policy 决定）
        for f in ('fileSha256', 'statusSha256'):
            if cur[f] != exp.get(f):
                drifts.append({'check': 'CONTENT_DRIFT', 'kind': kind, 'field': f,
                               'expected': exp.get(f), 'actual': cur[f]})
        # 身份锁：featureKey 覆盖/集合/重复键（ID 不是身份）
        idi = (lock.get('identity') or {}).get('kinds', {}).get(kind) or {}
        ci = cur.get('identity') or {}
        if idi:
            if idi.get('featureKeyCoverage') == 1.0 and ci.get('featureKeyCoverage') != 1.0:
                drifts.append({'check': 'IDENTITY_DRIFT', 'kind': kind,
                               'field': 'featureKeyCoverage',
                               'expected': idi.get('featureKeyCoverage'),
                               'actual': ci.get('featureKeyCoverage')})
            if idi.get('featureKeySetSha256') and \
                    ci.get('featureKeySetSha256') != idi.get('featureKeySetSha256'):
                drifts.append({'check': 'IDENTITY_DRIFT', 'kind': kind,
                               'field': 'featureKeySetSha256',
                               'expected': idi.get('featureKeySetSha256'),
                               'actual': ci.get('featureKeySetSha256')})
            if ci.get('duplicateFeatureKeys'):
                drifts.append({'check': 'DUPLICATE_FEATUREKEY', 'kind': kind,
                               'actual': ci['duplicateFeatureKeys'][:5]})
    if feature_contract:
        exp = (lock.get('identity') or {}).get('contract') or {}
        if not exp:
            drifts.append({'check': 'IDENTITY_NOT_LOCKED', 'actual': feature_contract})
        else:
            cur_c = summarize_contract(feature_contract)
            if cur_c['sha256'] != exp.get('sha256'):
                drifts.append({'check': 'IDENTITY_CONTRACT_DRIFT',
                               'expected': exp.get('sha256'), 'actual': cur_c['sha256']})
            for kind, e in (exp.get('kinds') or {}).items():
                c = (cur_c.get('kinds') or {}).get(kind) or {}
                if c.get('featureKeySetSha256') != e.get('featureKeySetSha256'):
                    drifts.append({'check': 'IDENTITY_DRIFT', 'kind': kind,
                                   'field': 'contract.featureKeySetSha256',
                                   'expected': e.get('featureKeySetSha256'),
                                   'actual': c.get('featureKeySetSha256')})
    if config:
        exp = lock.get('config') or {}
        if not exp:
            drifts.append({'check': 'CONFIG_NOT_LOCKED', 'actual': config})
        elif sha256_file(config) != exp.get('sha256'):
            drifts.append({'check': 'CONFIG_DRIFT', 'expected': exp.get('sha256'),
                           'actual': sha256_file(config)})
    if module_map:
        exp = lock.get('moduleMap') or {}
        if not exp:
            drifts.append({'check': 'MODULE_MAP_NOT_LOCKED', 'actual': module_map})
        elif sha256_file(module_map) != exp.get('sha256'):
            drifts.append({'check': 'MODULE_MAP_DRIFT', 'expected': exp.get('sha256'),
                           'actual': sha256_file(module_map)})
    if evidence_snapshot:
        exp = lock.get('evidenceSnapshot') or {}
        if not exp:
            drifts.append({'check': 'EVIDENCE_NOT_LOCKED', 'actual': evidence_snapshot})
        elif sha256_file(evidence_snapshot) != exp.get('sha256'):
            drifts.append({'check': 'EVIDENCE_DRIFT', 'expected': exp.get('sha256'),
                           'actual': sha256_file(evidence_snapshot)})
    return {
        'ok': not drifts,
        'drifts': drifts,
        'lockDigest': lock.get('lockDigest'),
        'recomputedLockDigest': recomputed,
        'formulaVersion': lock.get('formulaVersion'),
        'denominator': lock.get('denominator'),
    }


# ---------------------------------------------------------------- 预注册协议

def build_protocol(judge=None, formula_version=FORMULA_VERSION, baseline_label=None,
                   notes=None):
    """生成预注册协议对象（不落盘、不含墙钟时间，保证同输入同 digest）。"""
    j = dict(DEFAULT_JUDGE)
    if judge:
        j.update(judge)
    if j.get('passes', 0) < 3:
        die(f"judge.passes 必须 ≥3（当前 {j.get('passes')}）")
    if j.get('minRuns', 0) < 3:
        die(f"judge.minRuns 必须 ≥3（当前 {j.get('minRuns')}）")
    if not (0.0 < float(j.get('minAgreement', 0)) <= 1.0):
        die(f"judge.minAgreement 非法（0-1）: {j.get('minAgreement')!r}")
    if not (-1.0 <= float(j.get('minKappa', 0)) <= 1.0):
        die(f"judge.minKappa 非法（-1..1）: {j.get('minKappa')!r}")
    if str(j.get('retentionPolicy', 'vote-then-confidence')) not in \
            ('legacy', 'vote-then-confidence', 'auto'):
        die(f"judge.retentionPolicy 非法: {j.get('retentionPolicy')!r}")
    if str(j.get('boundaryDefinition', 'any-pass')) not in ('any-pass', 'consensus'):
        die(f"judge.boundaryDefinition 非法: {j.get('boundaryDefinition')!r}"
            '（any-pass=任一 pass 判成边界值即计入；consensus=共识值）')
    if str(j.get('boundaryEmptyPolicy', 'not-applicable')) not in \
            ('not-applicable', 'fail'):
        die(f"judge.boundaryEmptyPolicy 非法: {j.get('boundaryEmptyPolicy')!r}"
            '（not-applicable=空边界层记 N/A 并由总体 κ 裁决；fail=空边界层阻断）')
    if not (0.0 <= float(j.get('confidenceThreshold', 0.85)) <= 1.0):
        die(f"judge.confidenceThreshold 非法（0-1）: {j.get('confidenceThreshold')!r}")
    if not (0.0 <= float(j.get('maxDropRate', 0.10)) < 1.0):
        die(f"judge.maxDropRate 非法（0–1）: {j.get('maxDropRate')!r}")
    protocol = {
        'contractVersion': CONTRACT_VERSION,
        'protocolVersion': PROTOCOL_VERSION,
        'formulaVersion': formula_version,
        'baselineLabel': baseline_label or None,
        'judge': j,
        'rules': {
            'denominator': '冻结后不重枚举；轮内复判按 id 精确对齐',
            'blind': bool(j.get('blind', True)),
            'stopping': j.get('stopping'),
            'retention': ('过半命中（support*2 > K）直接保留；未过半按逐条全局置信度 '
                          f"≥{j.get('confidenceThreshold', 0.85)} 保留，否则舍弃并披露 "
                          f"dropRate ≤ {j.get('maxDropRate', 0.10)}"),
            'boundary': ('边界态由任一 pass 判成边界值即计入（any-pass，默认）；'
                         'consensus 口径仅作并列披露，因为用共识值分层会把争议条目归入 stable'),
            'unresolved': '未删除、不缩基线；final + unresolved + dropped = baseline',
            'audit': '一致条目按 auditRate 随机抽审，错误率超上限标 COMMON_MODE_RISK',
        },
        'notes': notes or None,
    }
    protocol['protocolDigest'] = sha256_obj(protocol)
    return protocol


def verify_protocol(protocol, ledger=None):
    """校验协议本体摘要；可选校验其已在台账登记（先注册、后执行）。"""
    checks = []
    d = protocol.get('protocolDigest')
    recomputed = sha256_obj(_strip(protocol, 'protocolDigest'))
    checks.append({'name': 'PROTOCOL_DIGEST', 'ok': d == recomputed,
                   'detail': '协议本体未被改写' if d == recomputed else '协议被改写但 digest 未更新'})
    checks.append({'name': 'CONTRACT_VERSION',
                   'ok': protocol.get('contractVersion') == CONTRACT_VERSION,
                   'detail': protocol.get('contractVersion')})
    registered = None
    if ledger:
        registered = False
        if os.path.exists(ledger):
            for r in _ledger_rows(ledger):
                if r.get('event') == 'protocol-registered' and \
                        (r.get('payload') or {}).get('protocolDigest') == d:
                    registered = True
                    break
        checks.append({'name': 'REGISTERED', 'ok': registered,
                       'detail': '台账存在匹配的 protocol-registered 事件'
                                 if registered else '台账无匹配登记（不满足先注册后执行）'})
    return {'ok': all(c['ok'] for c in checks), 'checks': checks,
            'protocolDigest': d, 'recomputedProtocolDigest': recomputed,
            'registered': registered}


def _load_protocol(path):
    if not path or not os.path.exists(path):
        die(f'协议文件不存在: {path}')
    return json.load(open(path, encoding='utf-8'))


# ---------------------------------------------------------------- append-only 台账

def _ledger_rows(path):
    if not os.path.exists(path):
        return []
    rows = []
    for ln, line in enumerate(open(path, encoding='utf-8'), 1):
        line = line.strip()
        if not line:
            continue
        try:
            rows.append(json.loads(line))
        except json.JSONDecodeError as e:
            die(f'台账第 {ln} 行解析失败: {e}')
    return rows


def ledger_append(path, event, actor='', payload=None, at=None):
    rows = _ledger_rows(path)
    prev = rows[-1]['hash'] if rows else 'GENESIS'
    rec = {
        'seq': (rows[-1]['seq'] + 1) if rows else 1,
        'at': at or datetime.now(timezone.utc).isoformat(),
        'event': event,
        'actor': actor or '',
        'payload': payload or {},
        'prev': prev,
    }
    rec['hash'] = sha256_obj(rec)
    os.makedirs(os.path.dirname(os.path.abspath(path)) or '.', exist_ok=True)
    with open(path, 'a', encoding='utf-8') as f:
        f.write(json.dumps(rec, ensure_ascii=False) + '\n')
    return rec


def ledger_verify(path):
    rows = _ledger_rows(path)
    problems = []
    prev = 'GENESIS'
    for i, r in enumerate(rows, 1):
        if r.get('seq') != i:
            problems.append({'seq': i, 'check': 'SEQ', 'expected': i, 'actual': r.get('seq')})
        if r.get('prev') != prev:
            problems.append({'seq': i, 'check': 'PREV', 'expected': prev, 'actual': r.get('prev')})
        body = {k: v for k, v in r.items() if k != 'hash'}
        if sha256_obj(body) != r.get('hash'):
            problems.append({'seq': i, 'check': 'HASH', 'expected': sha256_obj(body),
                             'actual': r.get('hash')})
        prev = r.get('hash')
    return {'ok': not problems, 'events': len(rows), 'problems': problems,
            'lastHash': rows[-1]['hash'] if rows else None}


# ---------------------------------------------------------------- 完整性审计（捕获-再捕获）

def completeness(id_lists, labels=None):
    """独立抽取清单的完整性审计（只做披露，不把估计值写入分母）。"""
    sets = [set(x) for x in id_lists]
    labels = labels or [f'list{i + 1}' for i in range(len(sets))]
    union = set().union(*sets) if sets else set()
    appearances = Counter(x for s in sets for x in s)
    observed = len(union)
    f1 = sum(1 for v in appearances.values() if v == 1)
    f2 = sum(1 for v in appearances.values() if v == 2)
    sample_coverage = (1.0 - f1 / observed) if observed else None
    pair_rows = []
    estimates = []
    for i in range(len(sets)):
        for j in range(i + 1, len(sets)):
            n1, n2 = len(sets[i]), len(sets[j])
            m = len(sets[i] & sets[j])
            nhat = ((n1 + 1) * (n2 + 1) / (m + 1) - 1) if (n1 or n2) else 0.0
            estimates.append(nhat)
            pair_rows.append({
                'a': labels[i], 'b': labels[j], 'nA': n1, 'nB': n2, 'overlap': m,
                'jaccard': round(m / max(1, len(sets[i] | sets[j])), 4),
                'chapmanNhat': round(nhat, 2),
            })
    mean_nhat = (sum(estimates) / len(estimates)) if estimates else observed
    estimated_total = max(observed, int(round(mean_nhat)))
    estimated_missing = estimated_total - observed
    coverage = (observed / estimated_total) if estimated_total else None
    return {
        'method': '捕获-再捕获（Chapman 成对估计取均值）+ 样本覆盖（Good-Turing 1-f1/n）',
        'labels': labels,
        'inputCounts': [len(s) for s in sets],
        'observedUnion': observed,
        'seenExactlyOnce': f1,
        'seenExactlyTwice': f2,
        'sampleCoverage': round(sample_coverage, 4) if sample_coverage is not None else None,
        'estimatedTotal': estimated_total,
        'estimatedMissing': estimated_missing,
        'coverage': round(coverage, 4) if coverage is not None else None,
        'pairs': pair_rows,
        'disclosure': ('估计值只用于分母完整性风险披露，不写入冻结分母；'
                       'coverage 低时应扩充独立抽取或补采，而不是把估计值当分母'),
    }


# ---------------------------------------------------------------- CLI

def cmd_build(a):
    protocol = None
    formula_version, judge, baseline = a.formula_version, _judge_from_args(a), a.baseline
    if getattr(a, 'protocol', None):
        protocol = _load_protocol(a.protocol)
        pv = verify_protocol(protocol)
        if not pv['ok']:
            die(f'预注册协议校验失败: {pv["checks"]}')
        formula_version = protocol.get('formulaVersion') or formula_version
        judge = protocol.get('judge') or judge
        baseline = protocol.get('baselineLabel', baseline)
        log(f'使用预注册协议 {a.protocol}（digest={pv["protocolDigest"][:16]}…，'
            'judge/formulaVersion 以协议为准）')
    lock = build(a.fp, a.tc, a.trk, config=a.config,
                 empty_tracking_reason=a.empty_tracking_reason,
                 evidence_snapshot=a.evidence_snapshot,
                 formula_version=formula_version, judge=judge,
                 baseline_label=baseline, rejudge_report=a.rejudge_report,
                 feature_contract=getattr(a, 'feature_contract', None),
                 module_map=getattr(a, 'module_map', None))
    out = a.out or 'measurement.lock.json'
    os.makedirs(os.path.dirname(os.path.abspath(out)) or '.', exist_ok=True)
    json.dump(lock, open(out, 'w', encoding='utf-8'), ensure_ascii=False, indent=1)
    print(f"[measurement-lock] build OK: {out} · formula={lock['formulaVersion']} · "
          f"denominator={ {k: v['count'] for k, v in lock['denominator'].items()} } · "
          f"digest={lock['lockDigest'][:16]}…")
    if protocol:
        print(f"[measurement-lock] protocol={a.protocol} "
              f"digest={protocol.get('protocolDigest', '')[:16]}…")
    return 0


def cmd_protocol(a):
    if a.action == 'init':
        p = build_protocol(judge=_judge_from_args(a), formula_version=a.formula_version,
                           baseline_label=a.baseline, notes=a.notes)
        os.makedirs(os.path.dirname(os.path.abspath(a.protocol)) or '.', exist_ok=True)
        json.dump(p, open(a.protocol, 'w', encoding='utf-8'), ensure_ascii=False, indent=1)
        if a.ledger:
            ledger_append(a.ledger, 'protocol-registered', a.actor, {
                'protocolDigest': p['protocolDigest'],
                'formulaVersion': p['formulaVersion'],
                'judge': p['judge'],
            }, at=getattr(a, 'at', None))
        print(f"[measurement-lock] protocol init OK: {a.protocol} · "
              f"K={p['judge']['passes']} minKappa={p['judge']['minKappa']} · "
              f"digest={p['protocolDigest'][:16]}…"
              + (f' · ledger={a.ledger}' if a.ledger else ''))
        return 0
    if a.action == 'verify':
        p = _load_protocol(a.protocol)
        r = verify_protocol(p, ledger=a.ledger)
        if a.out:
            json.dump(r, open(a.out, 'w', encoding='utf-8'), ensure_ascii=False, indent=1)
        for c in r['checks']:
            if not c['ok']:
                print(f"[measurement-lock] PROTOCOL FAIL {c['name']}: {c['detail']}",
                      file=sys.stderr)
        if r['ok']:
            print(f"[measurement-lock] protocol verify PASS: {a.protocol} "
                  f"(digest={r['protocolDigest'][:16]}…"
                  + (', registered' if r['registered'] else '') + ')')
            return 0
        return 2
    die(f'未知 protocol action: {a.action}')


def cmd_verify(a):
    if not os.path.exists(a.lock):
        die(f'锁文件不存在: {a.lock}')
    lock = json.load(open(a.lock, encoding='utf-8'))
    r = verify_lock(lock, a.fp, a.tc, a.trk, config=a.config,
                    evidence_snapshot=a.evidence_snapshot,
                    feature_contract=getattr(a, 'feature_contract', None),
                    module_map=getattr(a, 'module_map', None))
    out = a.out or 'measurement-verify.json'
    json.dump(r, open(out, 'w', encoding='utf-8'), ensure_ascii=False, indent=1)
    if r['ok']:
        print(f"[measurement-lock] verify PASS: {a.lock}（digest={r['lockDigest'][:16]}…）")
        return 0
    for d in r['drifts']:
        print(f"[measurement-lock] DRIFT {d['check']} {d.get('kind', '')} {d.get('field', '')}: "
              f"{d.get('expected')} → {d.get('actual')}", file=sys.stderr)
    if a.allow_drift:
        print(f'[measurement-lock] verify 有漂移但 --allow-drift 放行：{len(r["drifts"])} 项（报告已留存）',
              file=sys.stderr)
        return 0
    return 2


def cmd_ledger(a):
    if a.action == 'append':
        payload = json.loads(a.payload_json) if a.payload_json else {}
        rec = ledger_append(a.ledger, a.event, a.actor, payload)
        print(f"[measurement-lock] ledger append seq={rec['seq']} event={rec['event']} "
              f"hash={rec['hash'][:16]}…")
        return 0
    if a.action == 'verify':
        r = ledger_verify(a.ledger)
        if r['ok']:
            print(f"[measurement-lock] ledger verify PASS（{r['events']} 事件，last={str(r['lastHash'])[:16]}…）")
            return 0
        for p in r['problems']:
            print(f"[measurement-lock] LEDGER {p}", file=sys.stderr)
        return 2
    die(f'未知 ledger action: {a.action}')


def cmd_audit(a):
    lists = [load_jsonl(p, f'抽取清单 {i + 1}') for i, p in enumerate(a.lists)]
    labels = a.labels.split(',') if a.labels else None
    if labels and len(labels) != len(lists):
        die(f'--labels 数量 {len(labels)} ≠ 清单数 {len(lists)}')
    r = completeness([[x['id'] for x in rows] for rows in lists], labels)
    r['ok'] = (r['coverage'] is None or r['coverage'] >= a.min_coverage)
    r['minCoverage'] = a.min_coverage
    out = a.out or 'completeness-audit.json'
    json.dump(r, open(out, 'w', encoding='utf-8'), ensure_ascii=False, indent=1)
    print(f"[measurement-lock] audit observed={r['observedUnion']} estimatedTotal={r['estimatedTotal']} "
          f"missing≈{r['estimatedMissing']} coverage={r['coverage']} sampleCoverage={r['sampleCoverage']}")
    if not r['ok']:
        print(f"[measurement-lock] WARN 完整性覆盖 {r['coverage']} < {a.min_coverage}："
              '应扩充独立抽取或补采（估计值不入分母）', file=sys.stderr)
    return 0 if r['ok'] or not a.strict else 2


def _judge_from_args(a):
    j = {
        'passes': a.passes, 'minRuns': a.min_runs, 'minAgreement': a.min_agreement,
        'minKappa': a.min_kappa, 'auditRate': a.audit_rate,
        'maxAuditError': a.max_audit_error, 'maxPasses': a.max_passes,
        'seed': a.seed, 'blind': True,
    }
    extra = getattr(a, 'judge_json', None)
    if extra:
        try:
            obj = json.loads(extra) if isinstance(extra, str) else dict(extra)
        except json.JSONDecodeError as e:
            die(f'--judge-json 非法 JSON: {e}')
        if not isinstance(obj, dict):
            die('--judge-json 必须是 JSON 对象')
        j.update(obj)
    return j


def _self_test():
    import tempfile
    with tempfile.TemporaryDirectory() as td:
        fp = os.path.join(td, 'fp.jsonl')
        tc = os.path.join(td, 'tc.jsonl')
        trk = os.path.join(td, 'trk.jsonl')
        with open(fp, 'w', encoding='utf-8') as f:
            for i, st in enumerate(('full', 'part', 'none', 'full'), 1):
                f.write(json.dumps({'id': f'FP-T-{i:02d}', 'module': 'M', 'title': f'功能{i}',
                                    'status': st}) + '\n')
        with open(tc, 'w', encoding='utf-8') as f:
            f.write(json.dumps({'id': 'TC-T-01', 'module': 'M', 'title': '用例',
                                'fps': ['FP-T-01'], 'type': '正常', 'result': 'pass'}) + '\n')
        with open(trk, 'w', encoding='utf-8') as f:
            f.write(json.dumps({'id': 'TRK-T-01', 'name': '点位', 'group': 'g',
                                'status': 'ok'}) + '\n')
        lock = build(fp, tc, trk, judge={'passes': 3, 'minRuns': 3})
        assert lock['formulaVersion'] == FORMULA_VERSION
        assert lock['denominator']['fp']['count'] == 4
        assert lock['lockDigest'] == sha256_obj(_without_digest(lock))
        r = verify_lock(lock, fp, tc, trk)
        assert r['ok'], r
        # 分母漂移：新增一条 → DENOMINATOR_DRIFT
        fp2 = os.path.join(td, 'fp2.jsonl')
        open(fp2, 'w', encoding='utf-8').write(
            open(fp, encoding='utf-8').read() +
            json.dumps({'id': 'FP-T-99', 'module': 'M', 'title': '新增',
                        'status': 'none'}) + '\n')
        r2 = verify_lock(lock, fp2)
        assert not r2['ok'] and any(d['check'] == 'DENOMINATOR_DRIFT' for d in r2['drifts']), r2
        # 内容漂移：状态改变 → CONTENT_DRIFT（分母不变）
        fp3 = os.path.join(td, 'fp3.jsonl')
        with open(fp3, 'w', encoding='utf-8') as f:
            for i, st in enumerate(('full', 'part', 'none', 'part'), 1):
                f.write(json.dumps({'id': f'FP-T-{i:02d}', 'module': 'M', 'title': f'功能{i}',
                                    'status': st}) + '\n')
        r3 = verify_lock(lock, fp3)
        assert not r3['ok'] and any(d['check'] == 'CONTENT_DRIFT' for d in r3['drifts']), r3
        # 台账哈希链
        led = os.path.join(td, 'ledger.jsonl')
        e1 = ledger_append(led, 'protocol-registered', 'test', {'passes': 3})
        e2 = ledger_append(led, 'denominator-frozen', 'test', {'lockDigest': lock['lockDigest']})
        assert e2['prev'] == e1['hash'] and e2['seq'] == 2
        assert ledger_verify(led)['ok']
        rows = open(led, encoding='utf-8').read().splitlines()
        bad = json.loads(rows[0]); bad['payload']['passes'] = 5
        open(led, 'w', encoding='utf-8').write('\n'.join(
            [json.dumps(bad, ensure_ascii=False), rows[1]]) + '\n')
        assert not ledger_verify(led)['ok']
        # 完整性审计：估计值 ≥ 观测值、样本覆盖在 [0,1]
        audit = completeness([['a', 'b', 'c'], ['a', 'b', 'd'], ['a', 'c', 'd']],
                             ['A', 'B', 'C'])
        assert audit['observedUnion'] == 4
        assert audit['estimatedTotal'] >= audit['observedUnion']
        assert 0.0 <= audit['sampleCoverage'] <= 1.0
        # 确定性：同输入两次 build → 同 digest（无时间戳进摘要）
        lock2 = build(fp, tc, trk, judge={'passes': 3, 'minRuns': 3})
        assert lock2['lockDigest'] == lock['lockDigest']
        # 身份锁：feature-contract + ID→featureKey 漂移
        fc = os.path.join(td, 'feature-contract.jsonl')
        with open(fc, 'w', encoding='utf-8') as f:
            for i in range(1, 5):
                f.write(json.dumps({'id': f'FP-T-{i:02d}', 'kind': 'fp',
                                    'featureKey': f'k{i}', 'featureKeyVersion': 'fk-1'}) + '\n')
        lock3 = build(fp, tc, trk, feature_contract=fc,
                      judge={'passes': 3, 'minRuns': 3},
                      construct={'autoDerivedShare': 0.25})
        assert lock3['identity']['contract']['kinds']['fp']['count'] == 4
        assert lock3['construct']['gatingPolicySha256']
        assert lock3['construct']['autoDerivedShare'] == 0.25
        assert verify_lock(lock3, fp, tc, trk, feature_contract=fc)['ok'], \
            verify_lock(lock3, fp, tc, trk, feature_contract=fc)
        # 契约被改写 → IDENTITY_CONTRACT_DRIFT
        fc2 = os.path.join(td, 'feature-contract-2.jsonl')
        with open(fc2, 'w', encoding='utf-8') as f:
            for i in range(1, 5):
                f.write(json.dumps({'id': f'FP-T-{i:02d}', 'kind': 'fp',
                                    'featureKey': f'k{i}' if i != 2 else 'kX',
                                    'featureKeyVersion': 'fk-1'}) + '\n')
        r5 = verify_lock(lock3, fp, tc, trk, feature_contract=fc2)
        assert not r5['ok'] and any(d['check'] == 'IDENTITY_CONTRACT_DRIFT'
                                    for d in r5['drifts']), r5
        # 预注册协议：同输入同 digest；改写即失败；登记后可验证
        p1 = build_protocol(judge={'passes': 3, 'minRuns': 3}, baseline_label='b')
        p2 = build_protocol(judge={'passes': 3, 'minRuns': 3}, baseline_label='b')
        assert p1['protocolDigest'] == p2['protocolDigest']
        assert verify_protocol(p1)['ok']
        bad_p = {**p1, 'judge': {**p1['judge'], 'passes': 5}}
        assert not verify_protocol(bad_p)['ok']
        led2 = os.path.join(td, 'protocol-ledger.jsonl')
        assert not verify_protocol(p1, ledger=led2)['ok']       # 未登记
        ledger_append(led2, 'protocol-registered', 'test',
                      {'protocolDigest': p1['protocolDigest']})
        assert verify_protocol(p1, ledger=led2)['ok']           # 已登记
    print('[measurement-lock] SELF-TEST PASS（build/verify 分母与内容漂移分流 / lockDigest 自校验 / '
          '台账哈希链防篡改 / 捕获-再捕获完整性审计 / 预注册协议 digest+登记 / 同输入同摘要）')


def main():
    ap = argparse.ArgumentParser()
    sub = ap.add_subparsers(dest='cmd')

    b = sub.add_parser('build', help='冻结输入并产出 measurement.lock.json')
    b.add_argument('--fp', required=True)
    b.add_argument('--tc')
    b.add_argument('--trk')
    b.add_argument('--empty-tracking-reason', help='仅诊断，锁定实际零字节 TRK 与检索范围说明')
    b.add_argument('--config')
    b.add_argument('--evidence-snapshot')
    b.add_argument('--rejudge-report', help='轮内复判报告（校验 final+unresolved=baseline 守恒）')
    b.add_argument('--feature-contract', help='feature_identity.py 产出的身份契约（featureKey）')
    b.add_argument('--module-map', help='模块映射 JSON（moduleMapSha256 进入锁）')
    b.add_argument('--protocol', help='预注册协议（judge/formulaVersion 以协议为准）')
    b.add_argument('--baseline', help='基线标签（仅抬头，不进公式）')
    b.add_argument('--formula-version', default=FORMULA_VERSION)
    b.add_argument('--passes', type=int, default=DEFAULT_JUDGE['passes'])
    b.add_argument('--min-runs', type=int, default=DEFAULT_JUDGE['minRuns'])
    b.add_argument('--min-agreement', type=float, default=DEFAULT_JUDGE['minAgreement'])
    b.add_argument('--min-kappa', type=float, default=DEFAULT_JUDGE['minKappa'])
    b.add_argument('--audit-rate', type=float, default=DEFAULT_JUDGE['auditRate'])
    b.add_argument('--max-audit-error', type=float, default=DEFAULT_JUDGE['maxAuditError'])
    b.add_argument('--max-passes', type=int, default=DEFAULT_JUDGE['maxPasses'])
    b.add_argument('--seed', type=int, default=DEFAULT_JUDGE['seed'])
    b.add_argument('--judge-json', default=None,
                   help='合并进 judge 的额外字段（JSON 对象）')
    b.add_argument('--out', default='measurement.lock.json')
    b.set_defaults(func=cmd_build)

    v = sub.add_parser('verify', help='复算并比对锁')
    v.add_argument('--lock', required=True)
    v.add_argument('--fp')
    v.add_argument('--tc')
    v.add_argument('--trk')
    v.add_argument('--config')
    v.add_argument('--evidence-snapshot')
    v.add_argument('--feature-contract', help='身份契约（校验 featureKey 集合/ID 映射未变）')
    v.add_argument('--module-map', help='模块映射（校验未漂移）')
    v.add_argument('--allow-drift', action='store_true', help='有漂移仍放行（报告留存）')
    v.add_argument('--out', default='measurement-verify.json')
    v.set_defaults(func=cmd_verify)

    l = sub.add_parser('ledger', help='追加型台账')
    l.add_argument('action', choices=('append', 'verify'))
    l.add_argument('--ledger', default='measurement-ledger.jsonl')
    l.add_argument('--event', default='note')
    l.add_argument('--actor', default='')
    l.add_argument('--payload-json', default='')
    l.set_defaults(func=cmd_ledger)

    pr = sub.add_parser('protocol', help='预注册协议（先注册、后执行）')
    pr.add_argument('action', choices=('init', 'verify'))
    pr.add_argument('--protocol', default='protocol.json')
    pr.add_argument('--ledger', default=None,
                    help='init 追加 protocol-registered；verify 校验已登记')
    pr.add_argument('--actor', default='')
    pr.add_argument('--baseline')
    pr.add_argument('--formula-version', default=FORMULA_VERSION)
    pr.add_argument('--passes', type=int, default=DEFAULT_JUDGE['passes'])
    pr.add_argument('--min-runs', type=int, default=DEFAULT_JUDGE['minRuns'])
    pr.add_argument('--min-agreement', type=float, default=DEFAULT_JUDGE['minAgreement'])
    pr.add_argument('--min-kappa', type=float, default=DEFAULT_JUDGE['minKappa'])
    pr.add_argument('--audit-rate', type=float, default=DEFAULT_JUDGE['auditRate'])
    pr.add_argument('--max-audit-error', type=float, default=DEFAULT_JUDGE['maxAuditError'])
    pr.add_argument('--max-passes', type=int, default=DEFAULT_JUDGE['maxPasses'])
    pr.add_argument('--seed', type=int, default=DEFAULT_JUDGE['seed'])
    pr.add_argument('--judge-json', default=None,
                    help='合并进 judge 的额外预注册字段（JSON 对象，如 retentionPolicy/boundaryDefinition）')
    pr.add_argument('--notes')
    pr.add_argument('--at', help='固定事件时钟（ISO8601；重放/双跑复现用；默认当前时间）')
    pr.add_argument('--out', help='verify 报告输出（可选）')
    pr.set_defaults(func=cmd_protocol)

    au = sub.add_parser('audit', help='独立抽取清单完整性审计（捕获-再捕获）')
    au.add_argument('--lists', nargs='+', required=True, help='≥2 份独立抽取 JSONL')
    au.add_argument('--labels')
    au.add_argument('--min-coverage', type=float, default=0.9)
    au.add_argument('--strict', action='store_true', help='覆盖不足时非零退出')
    au.add_argument('--out', default='completeness-audit.json')
    au.set_defaults(func=cmd_audit)

    ap.add_argument('--self-test', action='store_true', help='合成数据全链路自验证')
    a = ap.parse_args()
    if a.self_test:
        _self_test()
        return
    if not getattr(a, 'cmd', None):
        ap.print_help()
        sys.exit(2)
    sys.exit(a.func(a))


if __name__ == '__main__':
    main()
