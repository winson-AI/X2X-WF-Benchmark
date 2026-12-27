#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""轮内多轮复判（intra-round rejudge · 单轮内部的 K 次盲判定 → 共识 + 置信 + 自检）。

与 multi_run_align.py 的分工：
  - multi_run_align：**跨轮**独立采样（P1+P2 全流程各一轮），需要模糊/符号/锚对齐；
  - 本脚本：**同一轮内**对冻结分母的 K 次独立复判。分母 ID 由 measurement.lock.json 锁定，
    因此按 id 精确对齐，不做模糊匹配——复判只回答「同一条目判成什么」，不重掷分母。

协议（P0–P5，见 references/rejudge-and-crosswalk.md）：
  P0 预注册   K≥3、minRuns、minAgreement、minKappa、auditRate、seed、blind 写入锁与台账后再看结果
  P1 全量判定 K 个 pass 按冻结 ID 全量判定（pass 间不交换判断）
  P2 盲复判   pass 标签匿名/顺序独立；同一 pass 内不得引用其他 pass 结论
  P3 争议审计 不一致条目全量进争议桶；一致条目按 auditRate 随机抽样复核（共同错误探测）
  P4 共识置信 多数共识；K/K 全一致=0.95 / ≥minRuns 且一致率≥minAgreement=0.85 / 其余=0.50
  P5 unresolved 未收敛条目不删除，进 unresolved 并随报告披露

输出（--out-dir）：
  report.json                 协议/锁校验/分类型 κ/一致率/状态率/审计/自检/守恒桶
  fp|tc|trk.final.jsonl       置信度达标列表（可作为 P3 输入）
  fp|tc|trk.unresolved.jsonl  仲裁桶（不缩分母、不静默删除）
  audit-sample.jsonl          随机审计抽样（待人工/agent 回填）
  manifest.json               输入/输出摘要与协议摘要（可复现）
"""
import argparse
import json
import math
import os
import random
import sys
from collections import Counter

import confidence as CONF
import feature_identity as FI
import measurement_lock as ML

try:
    import sample_retention as RET
except ImportError:                                     # 允许裁剪拷贝时降级
    RET = None

FIELD = {'fp': 'status', 'tc': 'result', 'trk': 'status'}
UNRESOLVED_CONF = 0.50
RETENTION_POLICIES = ('auto', 'legacy', 'vote-then-confidence')


def die(msg):
    print(f'[intra-rejudge] FAIL {msg}', file=sys.stderr)
    sys.exit(2)


def log(msg):
    print(f'[intra-rejudge] {msg}', file=sys.stderr)


def _norm_value(kind, row):
    """TC 的 null（走 gating）在投票中记为 'auto'，最终输出仍还原为 null。"""
    if kind == 'tc':
        r = row.get('result')
        return 'auto' if r is None else r
    return row.get(FIELD[kind])


def _with_identity(kind, rows):
    """终态行补齐内容身份：下游 crosswalk/lock 优先用 featureKey，不靠位置 ID。"""
    out = []
    for r in rows:
        r = {k: v for k, v in r.items() if not k.startswith('_')}
        r.setdefault('kind', kind)
        if not r.get('featureKey'):
            r['featureKey'] = FI.feature_key(r, kind)
            r['featureKeyVersion'] = FI.FEATURE_KEY_VERSION
        out.append(r)
    return out


def load_pass(path, kind):
    rows = ML.load_jsonl(path, kind.upper())
    out = {}
    for r in rows:
        if r['id'] in out:
            die(f'{kind.upper()} {path} 重复 id: {r["id"]}')
        v = _norm_value(kind, r)
        if v != 'auto' and v not in ML.KIND_ENUM[kind]:
            die(f'{kind.upper()} {r["id"]} 未知状态枚举: {v!r} ∈ {list(ML.KIND_ENUM[kind])}')
        out[r['id']] = r
    return out


def _dump(path, rows):
    os.makedirs(os.path.dirname(os.path.abspath(path)) or '.', exist_ok=True)
    with open(path, 'w', encoding='utf-8') as f:
        for r in rows:
            f.write(json.dumps(r, ensure_ascii=False) + '\n')


def _decide(votes, runs, k, min_runs, min_agreement, confidence_cap=None):
    """返回 (consensus|None, confidence, agreement, reason)。"""
    if runs == 0:
        return None, UNRESOLVED_CONF, 0.0, 'missing'
    top = votes.most_common()
    if len(top) == 1:
        winner, topn = top[0][0], top[0][1]
    elif top[0][1] > top[1][1]:
        winner, topn = top[0][0], top[0][1]
    else:
        winner, topn = None, top[0][1]
    agreement = topn / runs
    if winner is None:
        return None, UNRESOLVED_CONF, agreement, 'tie（无唯一多数）'
    if runs < min_runs:
        return winner, UNRESOLVED_CONF, agreement, f'runs<{min_runs}（在场 {runs}）'
    if agreement < min_agreement:
        return winner, UNRESOLVED_CONF, agreement, f'agreement<{min_agreement}（{agreement:.2f}）'
    if runs == k and agreement == 1.0:
        conf = 0.95
        if confidence_cap is not None:
            conf = min(conf, confidence_cap)
        return winner, conf, agreement, None
    return winner, 0.85, agreement, None


def _rate_ci(values, cat, boot, seed):
    if not values:
        return None
    point = sum(1 for v in values if v == cat) / len(values)
    rng = random.Random(seed)
    vals = []
    n = len(values)
    for _ in range(boot):
        c = sum(1 for _ in range(n) if values[rng.randrange(n)] == cat)
        vals.append(c / n)
    vals.sort()
    lo = vals[min(len(vals) - 1, int(0.025 * len(vals)))]
    hi = vals[min(len(vals) - 1, int(0.975 * (len(vals) - 1)))]
    return {'point': round(point, 5), 'ci95': [round(lo, 5), round(hi, 5)]}


def _pass_meta(paths, meta_arg, labels):
    """读取每个 pass 的判定元数据（model/promptHash/contextHash/temperature/role）。

    优先级：--pass-meta 显式文件 > 与 pass 同名的 .meta.json > 默认值。
    没有元数据时不能声称「独立复判」：只能按单一声明组处理。
    """
    explicit = []
    if meta_arg:
        for m in meta_arg:
            if os.path.exists(m):
                obj = json.load(open(m, encoding='utf-8'))
                explicit.append(obj)
            else:
                die(f'pass 元数据不存在: {m}')
    metas = []
    for i, p in enumerate(paths):
        if i < len(explicit):
            obj = explicit[i]
            if isinstance(obj, list):
                obj = obj[0] if obj else {}
            if isinstance(obj, dict) and 'passes' in obj and isinstance(obj['passes'], list):
                obj = obj['passes'][i] if i < len(obj['passes']) else {}
            meta = dict(obj or {})
        else:
            side = os.path.splitext(p)[0] + '.meta.json'
            meta = json.load(open(side, encoding='utf-8')) if os.path.exists(side) else {}
        metas.append({
            'pass': labels[i],
            'model': meta.get('model'),
            'promptHash': meta.get('promptHash'),
            'contextHash': meta.get('contextHash'),
            'temperature': meta.get('temperature'),
            'passOrder': meta.get('passOrder', i + 1),
            'role': meta.get('role') or 'judge',
            'attestation': meta.get('attestation'),
        })
    return metas


def _independence(metas):
    """独立性裁决：不同模型/提示词/上下文，或存在反方审计角色。"""
    models = {m.get('model') for m in metas if m.get('model')}
    prompts = {m.get('promptHash') for m in metas if m.get('promptHash')}
    contexts = {m.get('contextHash') for m in metas if m.get('contextHash')}
    roles = {m.get('role') for m in metas if m.get('role')}
    groups = {(m.get('model'), m.get('promptHash'), m.get('contextHash')) for m in metas}
    distinct_groups = len(groups)
    adversarial = any(r in ('adversarial', 'auditor', '反方', 'audit') for r in roles)
    ok = (distinct_groups >= 2 or adversarial or len(models) >= 2 or len(prompts) >= 2)
    reasons = []
    if distinct_groups < 2:
        reasons.append('K 个 pass 的 (model,prompt,context) 完全相同：K/K 一致不构成独立证据')
    if not any(m.get('promptHash') or m.get('model') for m in metas):
        reasons.append('缺少 promptHash/model 元数据：无法证明独立性')
    return {
        'ok': bool(ok),
        'effectiveK': min(len(metas), distinct_groups) if distinct_groups else 1,
        'distinctModels': len(models),
        'distinctPrompts': len(prompts),
        'distinctContexts': len(contexts),
        'roles': sorted(r for r in roles if r),
        'adversarialRole': adversarial,
        'reasons': reasons,
        'confidenceCap': None if ok else 0.85,
        'rule': '至少一个 pass 使用不同模型/提示词/上下文或反方审计角色；'
                '否则 0.95 档降级为 0.85 并标注 effectiveK',
    }


BOUNDARY_VALS = {
    'fp': ('part', 'none', 'none-platform', 'none-dissolved'),
    # fail 是可判定的负例，不是“不确定态”。把 fail 计入边界会让边界层≈全体
    # 未通过项；在 95% fail 时 Pe≈Po，κ 因悖论变为负值（见 boundary_diagnostics.py）。
    # 边界态只保留真正未收敛/未执行的 blocked/pending/auto。
    'tc': ('blocked', 'pending', 'auto'),
    'trk': ('part', 'miss'),
}
# 旧口径仅用于诊断对照：解释既有上 tc 边界 κ 为何为负。不得再用于门禁。
LEGACY_BOUNDARY_VALS = {
    'tc': ('fail', 'blocked', 'pending', 'auto'),
}


def _stratum_of(kind, row_id, maps, definition='any-pass'):
    """条目分层：any-pass（任一 pass 落在边界态，默认，非循环）/ consensus（共识值）。"""
    vals = [_norm_value(kind, m[row_id]) for m in maps if row_id in m]
    if not vals:
        return 'stable'
    if definition == 'consensus':
        return 'boundary' if vals[0] in BOUNDARY_VALS[kind] else 'stable'
    return 'boundary' if any(v in BOUNDARY_VALS[kind] for v in vals) else 'stable'


def _strata(kind, rows, maps, labels, definition='any-pass'):
    """分层复判覆盖：边界态必须全 K；稳定态允许抽样（如实披露）。

    默认 any-pass：只要有任一 pass 判成边界态就算边界条目。用共识值分层会把
    2:1 的争议条目归到 stable，导致 κ 只测"已经稳定"的条目（循环论证）。
    """
    out = {'boundary': {'items': 0, 'complete': 0, 'missingRuns': []},
           'stable': {'items': 0, 'complete': 0, 'missingRuns': []},
           'definition': definition}
    for r in rows:
        stratum = _stratum_of(kind, r['id'], maps, definition)
        out[stratum]['items'] += 1
        runs = sum(1 for m in maps if r['id'] in m)
        if runs == len(maps):
            out[stratum]['complete'] += 1
        else:
            out[stratum]['missingRuns'].append(r['id'])
    for s in ('boundary', 'stable'):
        k = out[s]
        k['completeRate'] = (round(k['complete'] / k['items'], 4) if k['items'] else None)
        k['missingRuns'] = k['missingRuns'][:20]
    return out


def _strata_kappa(kind, rows, maps, prevalence_cap=0.85, definition='any-pass'):
    """边界态 / 稳定态的一致性；κ 为主，AC1/PABAK/边际为偏斜诊断（并行披露）。"""
    groups = {'boundary': [], 'stable': []}
    for r in rows:
        if not all(r['id'] in m for m in maps):
            continue
        stratum = _stratum_of(kind, r['id'], maps, definition)
        groups[stratum].append([_norm_value(kind, m[r['id']]) for m in maps])
    out = {}
    for s, matrix in groups.items():
        kap = CONF.fleiss_kappa(matrix) if matrix else None
        if kap is None and matrix and len({tuple(x) for x in matrix}) == 1:
            kap = 1.0
        skew = CONF.marginal_skew(matrix) if matrix else None
        kci = CONF.bootstrap_kappa_ci(matrix, boot=500, seed=42) if matrix else None
        aci = CONF.bootstrap_stat_ci(CONF.gwet_ac1, matrix, boot=500,
                                     seed=42) if matrix else None
        out[s] = {'items': len(matrix),
                  'kappa': round(kap, 4) if kap is not None else None,
                  'kappaCI95': [round(x, 4) for x in kci] if kci else None,
                  'ac1CI95': [round(x, 4) for x in aci] if aci else None,
                  'ac1': (skew or {}).get('ac1'),
                  'pabak': (skew or {}).get('pabak'),
                  'po': (skew or {}).get('po'),
                  'pe': (skew or {}).get('pe'),
                  'majorityShare': (skew or {}).get('majorityShare'),
                  'prevalence': (skew or {}).get('prevalence'),
                  'admissible': (None if not skew else
                                 bool(skew['majorityShare'] < float(prevalence_cap))),
                  'note': ('κ 在多数类占比 ≥0.85 时会因 pe 抬高而失真（κ 悖论）；'
                           '此时并列发布 AC1/PABAK，并在 reliability 中按预注册口径裁决')}
    return out


def _lock_check(lock, kind, union_ids):
    if not lock:
        return {'ok': None, 'reason': 'no-lock（分母未冻结，仅作诊断）'}
    inp = (lock.get('inputs') or {}).get(kind)
    if not inp:
        return {'ok': False, 'reason': 'lock 未包含该类型输入'}
    got_digest = ML.sha256_obj(sorted(union_ids))
    ok = len(union_ids) == inp.get('count') and got_digest == inp.get('idsSha256')
    return {'ok': ok, 'expectedCount': inp.get('count'), 'actualCount': len(union_ids),
            'expectedIdsSha256': inp.get('idsSha256'), 'actualIdsSha256': got_digest,
            'reason': None if ok else '分母 ID 集/计数与锁不一致（复判不得重掷分母）'}


def _protocol(lock, args, k):
    p = dict(ML.DEFAULT_JUDGE)
    if lock and isinstance(lock.get('judge'), dict):
        p.update(lock['judge'])
    for name in ('min_runs', 'min_agreement', 'min_kappa', 'audit_rate',
                 'max_audit_error', 'max_passes', 'seed'):
        v = getattr(args, name, None)
        if v is not None:
            p[{'min_runs': 'minRuns', 'min_agreement': 'minAgreement',
               'min_kappa': 'minKappa', 'audit_rate': 'auditRate',
               'max_audit_error': 'maxAuditError', 'max_passes': 'maxPasses',
               'seed': 'seed'}[name]] = v
    p['passes'] = k
    p['blind'] = True
    if p.get('minRuns', 0) < 3:
        die(f"minRuns 必须 ≥3（当前 {p.get('minRuns')}）")
    if not (0.0 < float(p.get('minAgreement', 0)) <= 1.0):
        die(f"minAgreement 非法: {p.get('minAgreement')!r}")
    if not (-1.0 <= float(p.get('minKappa', 0)) <= 1.0):
        die(f"minKappa 非法: {p.get('minKappa')!r}")
    return p


def _audit(kind_rows, protocol, audit_results):
    cand = []
    for kind, rows in kind_rows.items():
        for r in rows:
            if r.get('_consensus') is not None:
                cand.append({'kind': kind, 'id': r['id'], 'consensus': r['_consensus'],
                             'runs': r['runs'], 'agreement': r['agreement']})
    cand.sort(key=lambda x: (x['kind'], x['id']))
    n = len(cand)
    size = min(n, max(1, int(math.ceil(protocol.get('auditRate', 0.1) * n)))) if n else 0
    sample = random.Random(protocol.get('seed', 42)).sample(cand, size) if size else []
    out = {'sampleSize': len(sample), 'candidateSize': n,
           'auditRate': protocol.get('auditRate'), 'status': 'PENDING', 'rows': sample,
           'maxAuditError': protocol.get('maxAuditError', 0.1),
           'errorRate': None, 'disagreements': 0, 'qualityFlag': None}
    if not audit_results:
        return out
    if not os.path.exists(audit_results):
        die(f'审计结果不存在: {audit_results}')
    got = {}
    for r in ML.load_jsonl(audit_results, '审计结果'):
        key = (r.get('kind'), r['id'])
        if r.get('kind') is None:
            key = (None, r['id'])
        got[key] = r
    audited = 0
    disagree = []
    for s in sample:
        r = got.get((s['kind'], s['id'])) or got.get((None, s['id']))
        if not r:
            continue
        if 'agreesWithConsensus' in r:
            same = bool(r['agreesWithConsensus'])
        else:
            v = r.get('auditStatus', r.get('auditValue', r.get('status')))
            same = (v == s['consensus'])
        audited += 1
        if not same:
            disagree.append({**s, 'auditValue': r.get('auditStatus', r.get('auditValue',
                                                                    r.get('status')))})
    out.update({'status': 'DONE', 'audited': audited, 'disagreements': len(disagree),
                'disagreementRows': disagree,
                'errorRate': round(len(disagree) / audited, 4) if audited else None})
    if audited and out['errorRate'] > out['maxAuditError']:
        out['qualityFlag'] = 'COMMON_MODE_RISK'
    return out


def _load_global_judgment(paths, kind):
    """全局判断（逐条置信度）：{id|featureKey: {value, confidence, reason}}。

    该文件是「未过半命中」条目的第二层裁决来源；只给置信度、不改票数。
    """
    index, rows = {}, 0
    for p in (paths or []):
        if not os.path.exists(p):
            die(f'全局判断文件不存在: {p}')
        for r in ML.load_jsonl(p, 'global-judgment'):
            if r.get('kind') and r['kind'] != kind:
                continue
            conf = r.get('confidence')
            if conf is None or not isinstance(conf, (int, float)) or not (0 <= float(conf) <= 1):
                die(f'全局判断 confidence 非法（需 0–1）: {json.dumps(r, ensure_ascii=False)[:160]}')
            rec = {'value': r.get(FIELD[kind], r.get('value')),
                   'confidence': float(conf), 'reason': r.get('reason')}
            if r.get('id') is not None:
                index['id:' + str(r['id'])] = rec
            if r.get('featureKey'):
                index['fk:' + str(r['featureKey'])] = rec
            rows += 1
    return index, {'provided': bool(paths), 'paths': list(paths or []), 'rows': rows}


def run(fp_paths, tc_paths, trk_paths, labels=None, lock_path=None, out_dir='rejudge',
        min_runs=None, min_agreement=None, min_kappa=None, audit_rate=None,
        max_audit_error=None, max_passes=None, seed=None, min_confidence=0.85,
        audit_results=None, strict=False, pass_meta=None,
        retention='auto', global_judgment=None, retention_threshold=None,
        max_drop_rate=None):
    """执行轮内复判；返回 (report, rows_by_kind)。不写盘（由 main 落盘）。

    retention:
      auto                 有 --global-judgment 时用 vote-then-confidence，否则 legacy
      vote-then-confidence 过半命中直接保留；其余按全局置信度保留/舍弃（缺仲裁 → BLOCK）
      legacy               旧口径：一致率共识 + unresolved 桶
    """
    files = {'fp': list(fp_paths or []), 'tc': list(tc_paths or []), 'trk': list(trk_paths or [])}
    if not files['fp']:
        die('至少需要 3 个 --fp pass（冻结分母是复判前提）')
    k = len(files['fp'])
    if k < 3:
        die(f'轮内复判至少需要 3 个 pass（当前 {k}）')
    for kind, paths in files.items():
        if paths and len(paths) != k:
            die(f'{kind.upper()} pass 数 {len(paths)} ≠ FP pass 数 {k}'
                '（同一轮内各类型必须同 K；缺类型可整体省略）')
    labels = (labels.split(',') if labels else [f'p{i + 1}' for i in range(k)])
    if len(labels) != k:
        die(f'--labels 数量 {len(labels)} ≠ pass 数 {k}')
    metas = _pass_meta(files['fp'], pass_meta, labels)
    independence = _independence(metas)

    lock = None
    if lock_path:
        if not os.path.exists(lock_path):
            die(f'锁文件不存在: {lock_path}')
        lock = json.load(open(lock_path, encoding='utf-8'))
    protocol = _protocol(lock, argparse.Namespace(
        min_runs=min_runs, min_agreement=min_agreement, min_kappa=min_kappa,
        audit_rate=audit_rate, max_audit_error=max_audit_error, max_passes=max_passes,
        seed=seed), k)
    min_conf = float(min_confidence)
    min_runs_v = int(protocol.get('minRuns', 3))
    min_agree = float(protocol.get('minAgreement', 0.8))
    min_kappa_v = float(protocol.get('minKappa', 0.6))

    judge_cfg = (lock or {}).get('judge') or {}
    locked_pol = str(judge_cfg.get('retentionPolicy') or '')
    pol = str(retention or 'auto').lower()
    if pol not in RETENTION_POLICIES:
        die(f'--retention 非法: {pol}（可选 {RETENTION_POLICIES}）')
    if pol == 'auto':
        # 预注册的锁优先：锁里已写 vote-then-confidence 时，auto 必须跟随，
        # 不能静默回落到 legacy（那会与预注册口径冲突）。无锁/锁为 auto 时按输入推断。
        if locked_pol and locked_pol != 'auto':
            pol = locked_pol
        else:
            pol = 'vote-then-confidence' if global_judgment else 'legacy'
    if pol == 'vote-then-confidence' and RET is None:
        die('轮内保留策略需要 sample_retention.py（同目录），当前不可导入')
    if locked_pol and locked_pol != 'auto' and pol != locked_pol:
        die(f'保留策略与锁不一致：锁={locked_pol} 本次={pol}')
    ret_thr = float(retention_threshold if retention_threshold is not None
                    else judge_cfg.get('confidenceThreshold', min_conf))
    ret_max_drop = float(max_drop_rate if max_drop_rate is not None
                         else judge_cfg.get('maxDropRate', 0.10))
    if not lock:
        protocol['retentionPolicy'] = pol
        protocol['confidenceThreshold'] = ret_thr
        protocol['maxDropRate'] = ret_max_drop

    pass_maps = {kind: [load_pass(p, kind) for p in paths] for kind, paths in files.items() if paths}
    kinds = {}
    buckets = {}
    all_rows = {}
    structural, quality = [], []
    retained_ids_by_kind = {}
    retention_reports = {}

    for kind, maps in pass_maps.items():
        union = sorted(set().union(*[set(m) for m in maps]))
        lock_chk = _lock_check(lock, kind, union)
        expected = lock_chk.get('expectedCount', len(union)) if lock_chk.get('ok') is not None \
            else len(union)
        votes_by_id = {i: Counter() for i in union}
        runs_by_id = Counter()
        mapping_disputed = set()
        for pi, m in enumerate(maps):
            for i, row in m.items():
                votes_by_id[i][_norm_value(kind, row)] += 1
                runs_by_id[i] += 1
        # TC fps 映射分歧（同一 id 在不同 pass 指向不同 FP 集）
        if kind == 'tc':
            for i in union:
                sets = {tuple(sorted(m[i].get('fps') or [])) for m in maps if i in m}
                if len(sets) > 1:
                    mapping_disputed.add(i)

        final, unresolved, dropped, allr = [], [], [], []
        ret = None
        if pol == 'vote-then-confidence':
            arb, arb_info = _load_global_judgment((global_judgment or {}).get(kind), kind)
            ret_report, kept_r, dropped_r, prov_r = RET.decide_maps(
                kind, maps, arb, threshold=ret_thr, max_drop_rate=ret_max_drop,
                retained_fp_ids=retained_ids_by_kind.get('fp'))
            ret = {
                'kept': {str(r['id']): r for r in kept_r},
                'dropped': {str(d['id']): d for d in dropped_r},
                'prov': {str(p['id']): p for p in prov_r if p.get('id') is not None},
                'report': ret_report, 'arbitration': arb_info,
            }
            retained_ids_by_kind[kind] = set(ret['kept'])
            retention_reports[kind] = ret_report
        for i in union:
            votes, runs = votes_by_id[i], runs_by_id[i]
            winner, conf, agreement, reason = _decide(
                votes, runs, k, min_runs_v, min_agree,
                confidence_cap=independence.get('confidenceCap'))
            # 代表行：优先取与共识同值的第一个 pass
            rep_idx = 0
            for pi, m in enumerate(maps):
                if i in m and (winner is None or _norm_value(kind, m[i]) == winner):
                    rep_idx = pi
                    break
            rep = dict(maps[rep_idx][i])
            rec = dict(rep)
            rec['confidence'] = conf
            rec['votes'] = dict(votes)
            rec['runs'] = runs
            rec['agreement'] = round(agreement, 4)
            rec['passIds'] = [labels[pi] for pi, m in enumerate(maps) if i in m]
            rec['disputed'] = len(votes) > 1
            if mapping_disputed and i in mapping_disputed:
                rec['mappingDisputed'] = True
            if kind == 'tc':
                rec['result'] = None if winner == 'auto' else winner
                rec['confidenceBasis'] = (
                    f'轮内 {runs}/{k} 次复判一致（{winner}→gating）'
                    if winner == 'auto' and reason is None else
                    f'轮内 {runs}/{k} 次复判，多数 {winner}，一致率 {agreement:.2f}'
                    if reason is None else f'轮内复判未收敛：{reason}')
            else:
                rec[FIELD[kind]] = winner if winner is not None else rep.get(FIELD[kind])
                rec['confidenceBasis'] = (
                    f'轮内 {runs}/{k} 次复判一致（{winner}）' if reason is None else
                    f'轮内复判未收敛：{reason}')
            rec['_consensus'] = winner
            rec['unresolvedReason'] = reason
            if ret is not None:
                prov = ret['prov'].get(i) or {}
                kept_row = ret['kept'].get(i)
                drop_row = ret['dropped'].get(i)
                rec['retention'] = prov.get('retention')
                rec['retentionValue'] = prov.get('value')
                rec['retentionBasis'] = prov.get('valueResolution') or prov.get('reason')
                rec['retentionConfidence'] = prov.get('confidence')
                if kept_row is not None:
                    val = prov.get('value', _norm_value(kind, kept_row))
                    if val is not None:
                        winner = val
                        rec['_consensus'] = winner
                        if kind == 'tc':
                            rec['result'] = None if winner == 'auto' else winner
                        else:
                            rec[FIELD[kind]] = winner
                    rec['unresolvedReason'] = None
                    rec['confidenceBasis'] = (
                        '过半数命中，按投票保留（取值：' + str(prov.get('valueResolution') or 'vote') + '）'
                        if prov.get('retention') == 'vote-majority' else
                        '未过半命中，按全局置信度保留（%.2f）' % (prov.get('confidence') or 0.0))
                    rec['_bucket'] = 'final'
                    final.append({k2: v for k2, v in rec.items() if not k2.startswith('_')})
                elif drop_row is not None and drop_row.get('dropReason') == 'unjudged':
                    rec['unresolvedReason'] = '未过半命中且缺全局置信仲裁'
                    rec['_bucket'] = 'unresolved'
                    unresolved.append({k2: v for k2, v in rec.items() if not k2.startswith('_')})
                else:
                    rec['droppedReason'] = (drop_row or {}).get('dropReason', 'dropped')
                    rec['_bucket'] = 'dropped'
                    dropped.append({**{k2: v for k2, v in rec.items() if not k2.startswith('_')},
                                    'dropReason': rec['droppedReason']})
            else:
                rec['_bucket'] = ('final' if (reason is None and conf >= min_conf)
                                  else 'unresolved')
                target = final if rec['_bucket'] == 'final' else unresolved
                target.append({k2: v for k2, v in rec.items() if k2 != '_consensus'})
            allr.append(rec)

        # 多评估者一致性：完整评分条目（K 个 pass 都在场）
        complete_ids = [i for i in union if runs_by_id[i] == k]
        matrix = [[_norm_value(kind, m[i]) for m in maps] for i in complete_ids]
        kappa = CONF.fleiss_kappa(matrix) if matrix else None
        kappa_effective = kappa
        kappa_note = None
        if kappa is None and matrix and len({tuple(r) for r in matrix}) == 1:
            kappa_effective = 1.0
            kappa_note = '完整评分条目全部一致，κ 无离散度分母；门槛校验按 1.0 处理'
        kci = CONF.bootstrap_kappa_ci(matrix, boot=1000, seed=int(protocol.get('seed', 42))) \
            if matrix else None
        pairwise = CONF.pairwise_agreement(matrix) if matrix else {}
        pair_labels = {kk: f'{labels[int(kk.split("-")[0])]}×{labels[int(kk.split("-")[1])]}'
                       for kk in pairwise}
        resolved = [r['_consensus'] for r in allr if r['_consensus'] is not None]
        cats = [c for c in (list(ML.ENUMS.get(f'{kind}.status' if kind != 'tc' else 'tc.result'))
                            or []) if c is not None]
        if kind == 'tc':
            cats = [c for c in cats if c != 'auto'] + (['auto'] if 'auto' in resolved else [])
        status_rates = {c: _rate_ci(resolved, c, 500, int(protocol.get('seed', 42)))
                        for c in cats if c in resolved}

        unresolved_rate = len(unresolved) / max(1, len(union))
        drop_rate = len(dropped) / max(1, len(union))
        strata = _strata(kind, allr, maps, labels,
                         str(protocol.get('boundaryDefinition', 'any-pass')))
        ret_ok = (ret is None) or (ret['report'].get('verdict') == 'PASS')
        kind_quality_ok = ((kappa_effective is None or kappa_effective >= min_kappa_v)
                           and unresolved_rate <= 0.2 and not mapping_disputed
                           and ret_ok
                           and (strata['boundary'].get('completeRate') in (None, 1.0)))
        kinds[kind] = {
            'passes': k, 'labels': labels,
            'expected': expected, 'judgedUnion': len(union),
            'final': len(final), 'unresolved': len(unresolved), 'dropped': len(dropped),
            'dropRate': round(drop_rate, 4),
            'retention': (None if ret is None else {
                'verdict': ret['report'].get('verdict'),
                'threshold': ret['report'].get('threshold'),
                'maxDropRate': ret['report'].get('maxDropRate'),
                'counts': ret['report'].get('counts'),
                'keptByRetention': ret['report'].get('keptByRetention'),
                'valueResolution': ret['report'].get('valueResolution'),
                'droppedByReason': ret['report'].get('droppedByReason'),
                'arbitration': ret['arbitration'],
                'detail': ret['report'],
            }),
            'completeItems': len(complete_ids),
            'resolvedRate': round(len(final) / max(1, len(union)), 4),
            'unresolvedRate': round(unresolved_rate, 4),
            'kappa': round(kappa, 4) if kappa is not None else None,
            'kappaEffective': round(kappa_effective, 4) if kappa_effective is not None else None,
            'kappaNote': kappa_note,
            'kappaCI95': [round(kci[0], 4), round(kci[1], 4)] if kci else None,
            'kappaByStrata': _strata_kappa(kind, allr, maps,
                                           float(protocol.get('boundaryPrevalenceCap', 0.85)),
                                           str(protocol.get('boundaryDefinition', 'any-pass'))),
            'pairwiseAgreement': {pair_labels.get(kk, kk): round(v, 4)
                                  for kk, v in pairwise.items()},
            'statusRates': status_rates,
            'mappingDisputed': len(mapping_disputed),
            'strata': strata,
            'lockCheck': lock_chk,
            'quality': 'ok' if kind_quality_ok else 'low',
        }
        bstat = (kinds[kind].get('kappaByStrata') or {}).get('boundary') or {}
        kmin = float(protocol.get('boundaryKappa', 0.50))
        amin = float(protocol.get('prevalenceRobustMin', 0.60))
        twin = {
            'kappaVerdict': (None if bstat.get('kappa') is None
                             else bool(bstat['kappa'] >= kmin)),
            'ac1Verdict': (None if bstat.get('ac1') is None
                           else bool(bstat['ac1'] >= amin)),
            'agree': (None if bstat.get('kappa') is None or bstat.get('ac1') is None
                      else bool((bstat['kappa'] >= kmin) == (bstat['ac1'] >= amin))),
            'thresholds': {'kappa': kmin, 'ac1': amin},
        }
        kinds[kind]['boundaryTwinVerdicts'] = twin
        buckets[kind] = {'expected': expected, 'final': len(final),
                         'unresolved': len(unresolved), 'dropped': len(dropped),
                         'judgedUnion': len(union),
                         'extra': max(0, len(union) - expected) if lock_chk.get('ok') is False else 0,
                         'missing': max(0, expected - len(union)) if lock_chk.get('ok') is False else 0}
        all_rows[kind] = allr

        structural.append({'name': f'{kind}.passes-match', 'ok': k == protocol.get('passes'),
                           'detail': f'K={k} protocol={protocol.get("passes")}'})
        structural.append({'name': f'{kind}.lock-denominator',
                           'ok': lock_chk.get('ok') is not False, 'detail': lock_chk})
        structural.append({'name': f'{kind}.conservation',
                           'ok': len(final) + len(unresolved) + len(dropped) == len(union),
                           'detail': f'final {len(final)} + unresolved {len(unresolved)} '
                                     f'+ dropped {len(dropped)} = union {len(union)}'})
        if ret is None:
            structural.append({'name': f'{kind}.confidence-tiers',
                               'ok': all(r['confidence'] >= min_conf for r in final)
                                     and all(r['confidence'] < min_conf for r in unresolved),
                               'detail': f'minConfidence={min_conf}'})
        else:
            structural.append({'name': f'{kind}.retention-policy',
                               'ok': ret_ok,
                               'detail': f"verdict={ret['report'].get('verdict')} "
                                         f"kept={len(final)} dropped={len(dropped)} "
                                         f"unjudged={len(unresolved)} "
                                         f"dropRate={drop_rate:.2f}/{ret_max_drop}"})
        quality.append({'name': f'{kind}.kappa', 'ok': kind_quality_ok,
                        'detail': f'κ={kinds[kind]["kappa"]} effective={kinds[kind]["kappaEffective"]} '
                                  f'threshold={min_kappa_v} unresolvedRate={unresolved_rate:.2f}'})

    audit = _audit(all_rows, protocol, audit_results)
    if audit.get('qualityFlag') == 'COMMON_MODE_RISK':
        quality.append({'name': 'audit.common-mode', 'ok': False,
                        'detail': f'审计错误率 {audit["errorRate"]} > {audit["maxAuditError"]}'})
    else:
        quality.append({'name': 'audit.common-mode', 'ok': True,
                        'detail': audit.get('status')})
    structural.append({'name': 'passes.metadata', 'ok': True,
                       'detail': f'{len(metas)} 个 pass 元数据已记录'
                                 + ('（含独立性声明）' if independence['ok'] else '（缺少独立性）')})
    quality.append({'name': 'passes.independence', 'ok': independence['ok'],
                    'detail': independence['reasons'] or '独立来源已声明'})

    structural_ok = all(c['ok'] for c in structural)
    quality_ok = all(c['ok'] for c in quality)
    report = {
        'contractVersion': ML.CONTRACT_VERSION,
        'formulaVersion': (lock or {}).get('formulaVersion') or ML.FORMULA_VERSION,
        'protocol': protocol,
        'lock': ({'path': lock_path, 'ok': (all(v.get('lockCheck', {}).get('ok') is not False
                                             for v in kinds.values())),
                  'drifts': [{'kind': kk, **v['lockCheck']} for kk, v in kinds.items()
                             if v['lockCheck'].get('ok') is False]}
                 if lock else {'path': None, 'ok': None,
                               'drifts': [], 'note': '未提供锁：分母未冻结，仅作诊断'}),
        'kinds': kinds,
        'buckets': buckets,
        'audit': audit,
        'judgeMeta': {'passes': metas},
        'independence': independence,
        'summary': {
            'passes': k,
            'effectiveK': independence['effectiveK'],
            'independent': independence['ok'],
            'quality': 'ok' if structural_ok and quality_ok else 'low',
            'structuralOk': structural_ok,
            'retentionPolicy': pol,
            'retentionThreshold': ret_thr,
            'maxDropRate': ret_max_drop,
            'boundaryDefinition': str(protocol.get('boundaryDefinition', 'any-pass')),
            'retentionByKind': {kk: (v.get('retention') or {}).get('verdict')
                                for kk, v in kinds.items()},
            'droppedByKind': {kk: v['dropped'] for kk, v in kinds.items()},
            'dropRateByKind': {kk: v['dropRate'] for kk, v in kinds.items()},
            'kappaByKind': {kk: v['kappaEffective'] for kk, v in kinds.items()},
            'kappaByStrata': {
                s: {kk: ((v.get('kappaByStrata') or {}).get(s) or {}).get('kappa')
                    for kk, v in kinds.items()}
                for s in ('boundary', 'stable')},
            'ac1ByStrata': {
                s: {kk: ((v.get('kappaByStrata') or {}).get(s) or {}).get('ac1')
                    for kk, v in kinds.items()}
                for s in ('boundary', 'stable')},
            'strataAdmissible': {
                s: {kk: ((v.get('kappaByStrata') or {}).get(s) or {}).get('admissible')
                    for kk, v in kinds.items()}
                for s in ('boundary', 'stable')},
            'kappaByStrataDetail': {kk: v['kappaByStrata'] for kk, v in kinds.items()},
            'boundaryTwinVerdicts': {kk: v.get('boundaryTwinVerdicts')
                                     for kk, v in kinds.items()},
            'unresolvedByKind': {kk: v['unresolved'] for kk, v in kinds.items()},
            'unresolvedRateByKind': {kk: v['unresolvedRate'] for kk, v in kinds.items()},
            'finalByKind': {kk: v['final'] for kk, v in kinds.items()},
            'sequential': {
                'maxPasses': protocol.get('maxPasses'),
                'needsAdditionalPass': bool(
                    not independence['ok'] or any(
                        (v.get('kappaEffective') is not None
                         and v['kappaEffective'] < min_kappa_v) for v in kinds.values())),
                'rule': 'κ 低于门槛或独立性不足时追加 pass，最多 maxPasses；仍不达标发布 low-quality',
            },
            'rules': ('轮内保留：过半数命中直接保留（投票）；未过半命中按全局置信度'
                      f'（≥{ret_thr}）保留、不足舍弃并留痕；legacy 口径为 K/K 全一致=0.95 / '
                      '≥minRuns 且一致率≥minAgreement / 其余=0.50。'
                      'final=保留集合；unresolved 不缩分母；dropped 单列并受 maxDropRate 约束'),
        },
        'selfCheck': {
            'ok': structural_ok,
            'quality': 'ok' if quality_ok else 'low',
            'checks': structural + quality,
            'structuralChecks': structural,
            'qualityChecks': quality,
        },
    }
    core = {k2: v for k2, v in report.items() if k2 != 'selfCheck'}
    report['selfCheck']['digest'] = ML.sha256_obj(core)
    report['selfCheck']['reproducible'] = ('固定 seed + 排序迭代；同输入重跑应得到同一 digest '
                                           '（--self-test 双跑断言）')
    if strict and not (structural_ok and quality_ok):
        log('严格模式：结构自检或判定质量未通过（报告仍已生成，供仲裁/追加 pass）')
        report['selfCheck']['strictFailed'] = True
    return report, all_rows


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument('--fp', nargs='+', help='K 个 pass 的 fp.jsonl（≥3）')
    ap.add_argument('--tc', nargs='+', help='K 个 pass 的 tc.jsonl（可选，须同 K）')
    ap.add_argument('--trk', nargs='+', help='K 个 pass 的 trk.jsonl（可选，须同 K）')
    ap.add_argument('--labels', help='pass 标签，逗号分隔（默认 p1,p2,…）')
    ap.add_argument('--lock', help='measurement.lock.json（冻结分母与预注册协议）')
    ap.add_argument('--out-dir', default='rejudge')
    ap.add_argument('--min-confidence', type=float, default=0.85)
    ap.add_argument('--min-runs', type=int, default=None)
    ap.add_argument('--min-agreement', type=float, default=None)
    ap.add_argument('--min-kappa', type=float, default=None)
    ap.add_argument('--audit-rate', type=float, default=None)
    ap.add_argument('--max-audit-error', type=float, default=None)
    ap.add_argument('--max-passes', type=int, default=None)
    ap.add_argument('--seed', type=int, default=None)
    ap.add_argument('--audit-results', help='随机审计抽样回填结果 JSONL')
    ap.add_argument('--pass-meta', nargs='+',
                    help='每个 pass 的判定元数据 JSON（model/promptHash/contextHash/role）；'
                         '缺省读同名 .meta.json')
    ap.add_argument('--strict', action='store_true', help='结构自检或质量门槛未过时非零退出')
    ap.add_argument('--retention', choices=list(RETENTION_POLICIES), default='auto',
                    help='轮内保留策略：auto（有 --global-judgment 则 vote-then-confidence）/ '
                         'vote-then-confidence（过半命中保留，其余按置信度）/ legacy')
    ap.add_argument('--global-judgment', nargs='+',
                    help='全局判断 JSONL（逐条 id/featureKey + value + confidence 0–1）；'
                         'vote-then-confidence 下为「未过半命中」条目的第二层裁决')
    ap.add_argument('--retention-threshold', type=float, default=None,
                    help='置信度阈值（默认 0.85，可由锁 judge.confidenceThreshold 预注册）')
    ap.add_argument('--max-drop-rate', type=float, default=None,
                    help='舍弃占比上限（默认 0.10，可由锁 judge.maxDropRate 预注册）')
    ap.add_argument('--self-test', action='store_true')
    a = ap.parse_args()
    if a.self_test:
        _self_test()
        return

    gj = None
    if a.global_judgment:
        gj = {}
        for p in a.global_judgment:
            for kind in ('fp', 'tc', 'trk'):
                gj.setdefault(kind, []).append(p)
    report, rows = run(a.fp, a.tc, a.trk, labels=a.labels, lock_path=a.lock,
                       out_dir=a.out_dir, min_runs=a.min_runs, min_agreement=a.min_agreement,
                       min_kappa=a.min_kappa, audit_rate=a.audit_rate,
                       max_audit_error=a.max_audit_error, max_passes=a.max_passes,
                       seed=a.seed, min_confidence=a.min_confidence,
                       audit_results=a.audit_results, strict=a.strict,
                       pass_meta=a.pass_meta, retention=a.retention,
                       global_judgment=gj, retention_threshold=a.retention_threshold,
                       max_drop_rate=a.max_drop_rate)
    os.makedirs(a.out_dir, exist_ok=True)
    outputs = {}
    # 按 run() 内裁决分桶（legacy 无 _bucket 时回退到置信度规则）
    for kind, rs in rows.items():
        bucket = lambda r: r.get('_bucket') or (
            'final' if r['unresolvedReason'] is None and r['confidence'] >= a.min_confidence
            else 'unresolved')
        final = _with_identity(kind, [r for r in rs if bucket(r) == 'final'])
        unres = _with_identity(kind, [r for r in rs if bucket(r) == 'unresolved'])
        drop = _with_identity(kind, [r for r in rs if bucket(r) == 'dropped'])
        p_final = os.path.join(a.out_dir, f'{kind}.final.jsonl')
        p_unres = os.path.join(a.out_dir, f'{kind}.unresolved.jsonl')
        p_drop = os.path.join(a.out_dir, f'{kind}.dropped.jsonl')
        _dump(p_final, final)
        _dump(p_unres, unres)
        _dump(p_drop, drop)
        outputs[kind] = {'final': p_final, 'unresolved': p_unres, 'dropped': p_drop,
                         'finalSha256': ML.sha256_file(p_final),
                         'unresolvedSha256': ML.sha256_file(p_unres),
                         'droppedSha256': ML.sha256_file(p_drop)}
    audit_p = os.path.join(a.out_dir, 'audit-sample.jsonl')
    _dump(audit_p, report['audit'].get('rows') or [])
    outputs['auditSample'] = {'path': audit_p, 'sha256': ML.sha256_file(audit_p)}
    report['outputs'] = outputs
    report_path = os.path.join(a.out_dir, 'report.json')
    json.dump(report, open(report_path, 'w', encoding='utf-8'), ensure_ascii=False, indent=1)
    manifest = {
        'contractVersion': report['contractVersion'],
        'formulaVersion': report['formulaVersion'],
        'protocol': report['protocol'],
        'lock': report['lock'],
        'independence': report['independence'],
        'judgeMeta': report['judgeMeta'],
        'inputs': {kind: {'paths': paths,
                          'sha256': [ML.sha256_file(p) for p in paths]}
                   for kind, paths in (('fp', a.fp or []), ('tc', a.tc or []), ('trk', a.trk or []))
                   if paths},
        'outputs': outputs,
        'reportSha256': ML.sha256_file(report_path),
        'selfCheckDigest': report['selfCheck']['digest'],
    }
    manifest['manifestDigest'] = ML.sha256_obj(manifest)
    json.dump(manifest, open(os.path.join(a.out_dir, 'manifest.json'), 'w', encoding='utf-8'),
              ensure_ascii=False, indent=1)
    print(f"[intra-rejudge] K={report['protocol']['passes']} "
          f"quality={report['summary']['quality']} "
          f"κ={report['summary']['kappaByKind']} "
          f"final={report['summary']['finalByKind']} "
          f"unresolved={report['summary']['unresolvedByKind']}")
    print(f'[intra-rejudge] 输出 {a.out_dir}（report/final/unresolved/audit-sample/manifest）')
    if a.strict and not (report['selfCheck']['ok'] and report['selfCheck']['quality'] == 'ok'):
        sys.exit(2)


def _self_test():
    import tempfile
    with tempfile.TemporaryDirectory() as td:
        def w(name, rows):
            p = os.path.join(td, name)
            _dump(p, rows)
            return p

        def fp(i, st, title):
            return {'id': f'FP-R-{i:02d}', 'module': 'M', 'title': title, 'status': st,
                    'sourceEvidence': f'src/r.ts:{i * 10}', 'targetEvidence': 't:1'}
        p1 = w('p1.jsonl', [fp(1, 'full', '甲'), fp(2, 'full', '乙'), fp(3, 'part', '丙'),
                            fp(4, 'none', '丁')])
        p2 = w('p2.jsonl', [fp(1, 'full', '甲'), fp(2, 'full', '乙'), fp(3, 'full', '丙'),
                            fp(4, 'none', '丁')])
        p3 = w('p3.jsonl', [fp(1, 'full', '甲'), fp(2, 'part', '乙'), fp(3, 'none', '丙')])
        tc1 = w('t1.jsonl', [{'id': 'TC-R-01', 'module': 'M', 'title': '用例', 'fps': ['FP-R-01'],
                              'type': '正常', 'result': None}])
        tc2 = w('t2.jsonl', [{'id': 'TC-R-01', 'module': 'M', 'title': '用例', 'fps': ['FP-R-01'],
                              'type': '正常', 'result': None}])
        tc3 = w('t3.jsonl', [{'id': 'TC-R-01', 'module': 'M', 'title': '用例', 'fps': ['FP-R-01'],
                              'type': '正常', 'result': 'pass'}])
        lock = ML.build(p1, tc1, None, judge={'passes': 3, 'minRuns': 3,
                                             'minAgreement': 0.6, 'minKappa': -1.0,
                                             'retentionPolicy': 'legacy', 'seed': 7})
        lock_p = os.path.join(td, 'lock.json')
        json.dump(lock, open(lock_p, 'w', encoding='utf-8'))
        metas = []
        for i in (1, 2, 3):
            mp = os.path.join(td, f'meta{i}.json')
            json.dump({'model': f'model-{i}', 'promptHash': f'prompt-{i}',
                       'contextHash': f'ctx-{i}', 'temperature': 0,
                       'passOrder': i, 'role': 'judge' if i < 3 else 'adversarial'},
                      open(mp, 'w', encoding='utf-8'))
            metas.append(mp)
        rep, rows = run([p1, p2, p3], [tc1, tc2, tc3], None, labels='p1,p2,p3',
                        lock_path=lock_p, min_agreement=0.6, min_kappa=-1.0, seed=7,
                        pass_meta=metas)
        assert rep['summary']['effectiveK'] == 3 and rep['independence']['ok']
        by = {r['id']: r for r in rows['fp']}
        assert by['FP-R-01']['confidence'] == 0.95 and by['FP-R-01']['unresolvedReason'] is None
        # 无独立性元数据：0.95 档降级为 0.85（K/K 一致不构成独立证据）
        rep_ni, rows_ni = run([p1, p2, p3], [tc1, tc2, tc3], None, labels='p1,p2,p3',
                              lock_path=lock_p, min_agreement=0.6, min_kappa=-1.0, seed=7)
        assert not rep_ni['independence']['ok']
        ni_by = {r['id']: r for r in rows_ni['fp']}
        assert ni_by['FP-R-01']['confidence'] == 0.85
        assert by['FP-R-02']['confidence'] == 0.85 and by['FP-R-02']['status'] == 'full'
        assert by['FP-R-03']['confidence'] == 0.50 and by['FP-R-03']['unresolvedReason']
        assert by['FP-R-04']['confidence'] == 0.50          # runs=2 < minRuns=3
        assert rep['buckets']['fp'] == {'expected': 4, 'final': 2, 'unresolved': 2,
                                        'dropped': 0, 'judgedUnion': 4,
                                        'extra': 0, 'missing': 0}
        assert rep['selfCheck']['ok']
        assert rep['kinds']['fp']['kappa'] is not None
        # TC auto 共识 → final result 还原为 null（P3 走 gating）
        tc_final = [r for r in rows['tc'] if r['unresolvedReason'] is None]
        assert len(tc_final) == 1 and tc_final[0]['result'] is None
        # 确定性：同输入双跑同 digest
        rep2, _ = run([p1, p2, p3], [tc1, tc2, tc3], None, labels='p1,p2,p3',
                      lock_path=lock_p, min_agreement=0.6, min_kappa=-1.0, seed=7,
                      pass_meta=metas)
        assert rep2['selfCheck']['digest'] == rep['selfCheck']['digest']
        # 分母漂移：额外 ID → lockCheck false + 结构自检失败
        p4 = w('p4.jsonl', [fp(1, 'full', '甲'), fp(2, 'full', '乙'), fp(3, 'part', '丙'),
                            fp(4, 'none', '丁'), fp(9, 'none', '新增')])
        rep3, _ = run([p1, p2, p4], None, None, labels='p1,p2,p3', lock_path=lock_p,
                      min_agreement=0.6, min_kappa=-1.0, seed=7)
        assert not rep3['selfCheck']['ok'] and rep3['kinds']['fp']['lockCheck']['ok'] is False
        # 审计抽样 + 回填：构造 1 条分歧 → errorRate > 0
        sample = rep['audit']['rows']
        assert sample
        ar = [{'kind': s['kind'], 'id': s['id'],
               'auditStatus': ('none' if s['consensus'] != 'none' else 'full')} for s in sample]
        ar_p = w('audit.jsonl', ar)
        rep4, _ = run([p1, p2, p3], [tc1, tc2, tc3], None, labels='p1,p2,p3',
                      lock_path=lock_p, min_agreement=0.6, min_kappa=-1.0, seed=7,
                      audit_results=ar_p)
        assert rep4['audit']['status'] == 'DONE' and rep4['audit']['audited'] == len(sample)
        assert rep4['audit']['errorRate'] == 1.0
        # 轮内保留：过半命中投票保留；尾巴按全局置信度保留/舍弃；缺仲裁 BLOCK
        a1 = w('a1.jsonl', [fp(1, 'full', '甲'), fp(2, 'full', '乙'), fp(5, 'part', '戊'),
                            fp(6, 'part', '己'), fp(7, 'none', '庚')])
        a2 = w('a2.jsonl', [fp(1, 'full', '甲'), fp(2, 'full', '乙')])
        a3 = w('a3.jsonl', [fp(1, 'full', '甲'), fp(2, 'part', '乙')])
        gj = w('gj.jsonl', [
            {'kind': 'fp', 'id': 'FP-R-05', 'status': 'full', 'confidence': 0.90, 'reason': 'r'},
            {'kind': 'fp', 'id': 'FP-R-06', 'status': 'part', 'confidence': 0.40, 'reason': 'r'},
        ])
        repR, rowsR = run([a1, a2, a3], None, None, labels='p1,p2,p3', min_kappa=-1.0,
                          seed=7, retention='vote-then-confidence',
                          global_judgment={'fp': [gj]}, max_drop_rate=0.5)
        bR = repR['buckets']['fp']
        assert repR['summary']['retentionPolicy'] == 'vote-then-confidence'
        assert (bR['final'], bR['unresolved'], bR['dropped']) == (3, 1, 1), bR
        rmap = {r['id']: r for r in rowsR['fp']}
        assert rmap['FP-R-02']['status'] == 'full'          # 2/3 同值 + 1 票异值 → 过半命中保留
        assert rmap['FP-R-05']['retention'] == 'confidence'  # 1/3 → 置信度 0.90 保留
        assert rmap['FP-R-06']['_bucket'] == 'dropped'       # 0.40 → 舍弃
        assert rmap['FP-R-07']['_bucket'] == 'unresolved'    # 缺全局判断 → 不静默删
        assert repR['kinds']['fp']['retention']['verdict'] == 'BLOCK'
        gj2 = w('gj2.jsonl', [
            {'kind': 'fp', 'id': 'FP-R-05', 'status': 'full', 'confidence': 0.90, 'reason': 'r'},
            {'kind': 'fp', 'id': 'FP-R-06', 'status': 'part', 'confidence': 0.40, 'reason': 'r'},
            {'kind': 'fp', 'id': 'FP-R-07', 'status': 'none', 'confidence': 0.95, 'reason': 'r'},
        ])
        repR2, _ = run([a1, a2, a3], None, None, labels='p1,p2,p3', min_kappa=-1.0,
                       seed=7, retention='vote-then-confidence',
                       global_judgment={'fp': [gj2]}, max_drop_rate=0.5)
        bR2 = repR2['buckets']['fp']
        assert (bR2['final'], bR2['unresolved'], bR2['dropped']) == (4, 0, 1), bR2
        assert repR2['kinds']['fp']['retention']['verdict'] == 'PASS'
        assert repR2['selfCheck']['ok']
    print('[intra-rejudge] SELF-TEST PASS（K=3 共识 0.95/0.85/0.50 / runs<minRuns 进仲裁 / '
          'TC auto→null / 锁分母漂移拦截 / Fleiss κ / 审计抽样回填 / 双跑同 digest）')


if __name__ == '__main__':
    main()
