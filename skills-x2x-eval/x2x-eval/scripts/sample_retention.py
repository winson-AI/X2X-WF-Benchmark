#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""轮内多次重复采样的保留策略（vote-first, confidence-second）。

问题：轮内做 K 次独立重复采样（K 份枚举清单或 K 份判定清单）后，如何得到**一份**
可冻结的分母/判定，而不是把「并集」当分母、也不是把「没把握的条目」静默删掉。

策略（预注册，先投票后置信）：

  1. 投票保留
     - 同一条目在 K 份采样中出现 > K/2 次（严格过半）→ 直接保留；
     - 同一条目每次都出现 → 先去重（同一样本内的重复只算一次），再按上一条保留；
     - 判定模式下按**取值**计票（status/result），某取值 > K/2 票 → 保留该取值。
  2. 置信兜底
     - 未过半数（含 K 次各不相同、含缺场）的条目，逐条给出**全局置信度**
       （由仲裁产物 `--arbitration` 提供：{id|featureKey, value, confidence, reason}）；
     - `confidence >= threshold`（默认 0.85）→ 保留，标记 `retention=confidence`；
     - 否则 → **舍弃**，写入 dropped 桶并披露置信度与原因。
  3. 引用闭合
     - TC 引用的 FP 若被舍弃，TC 一并舍弃（`reason=dependency-dropped`），
       避免下游 C4 悬空引用；也可 `--keep-orphans` 保留坏引用交给门禁暴露。

纪律（防止“靠删条目把指标做高”）：

  - 舍弃必须**逐条可追溯**：dropped.jsonl 保留原行 + 置信度 + 原因 + 来源样本数；
  - `dropRate > --max-drop-rate`（默认 0.10）→ 裁决 BLOCK；
  - 未过半数的条目**缺少仲裁** → BLOCK（不允许“没判就丢”），除非显式
    `--allow-missing-arbitration`（此时按 `no-arbitration` 记录并计入 dropRate）；
  - 保留行**原样输出**（不注入额外字段），provenance 单独落盘，避免改变 featureKey/内容身份；
  - 固定排序 + 固定阈值，同输入重跑同 digest。

用法：
  sample_retention.py --kind fp --samples p1.jsonl p2.jsonl p3.jsonl \\
      --arbitration arbitration.jsonl --out-dir retention
  sample_retention.py --kind tc --samples a.jsonl b.jsonl c.jsonl \\
      --retained-fp retention/fp.merged.jsonl --out-dir retention
  sample_retention.py --self-test

仲裁文件（每行一个对象，kind 可省略）：
  {"kind":"fp","id":"FP-TAB2-04","status":"part","confidence":0.88,"reason":"目标端页面级 slot 记忆"}
  {"kind":"tc","id":"TC-X-01","result":"fail","confidence":0.91,"reason":"…"}
  {"featureKey":"501aef…","status":"full","confidence":0.86}
"""
import argparse
import hashlib
import json
import os
import sys
from collections import Counter

try:
    import measurement_lock as ML
except ImportError:                                     # 允许脱离技能目录独立拷贝运行
    ML = None

FIELD = {'fp': 'status', 'tc': 'result', 'trk': 'status'}
DEFAULT_THRESHOLD = 0.85
DEFAULT_MAX_DROP_RATE = 0.10

# 取值打平时保守优先（预注册，方向固定为「不抬高指标」）：
# fp 不把 part/none 升成 full；tc 不把 fail/blocked 升成 pass；trk 不把 miss/part 升成 ok。
CONSERVATIVE_ORDER = {
    'fp': ['none-platform', 'none-dissolved', 'none', 'part', 'full'],
    'tc': ['blocked', 'pending', 'auto', 'fail', 'pass'],
    'trk': ['miss', 'part', 'ok'],
}


def die(msg):
    print(f'[sample-retention] FAIL {msg}', file=sys.stderr)
    sys.exit(2)


def log(msg):
    print(f'[sample-retention] {msg}', file=sys.stderr)


def _sha(obj):
    if ML is not None:
        return ML.sha256_obj(obj)
    return hashlib.sha256(json.dumps(obj, ensure_ascii=False, sort_keys=True,
                                     separators=(',', ':')).encode('utf-8')).hexdigest()


def _load_jsonl(path):
    if not os.path.exists(path):
        die(f'输入不存在: {path}')
    rows = []
    for ln, line in enumerate(open(path, encoding='utf-8'), 1):
        line = line.strip()
        if not line or line.startswith('#'):
            continue
        try:
            obj = json.loads(line)
        except json.JSONDecodeError as e:
            die(f'{path} 第 {ln} 行解析失败: {e}')
        if not isinstance(obj, dict):
            die(f'{path} 第 {ln} 行不是对象')
        rows.append(obj)
    return rows


def _key(row, by):
    if by == 'featureKey' and row.get('featureKey'):
        return 'fk:' + str(row['featureKey'])
    if 'id' not in row:
        die(f'条目缺少 id 且无法用 featureKey 定位: {json.dumps(row, ensure_ascii=False)[:120]}')
    return 'id:' + str(row['id'])


def _value(kind, row):
    v = row.get(FIELD.get(kind, 'status'))
    if kind == 'tc' and v is None:
        return 'auto'
    return v


def _load_sample(path, kind, by):
    """读取一份采样；同一样本内重复条目去重（保留 id 最小者，保证确定性）。"""
    rows = _load_jsonl(path)
    out, dup = {}, 0
    for r in rows:
        k = _key(r, by)
        if k in out:
            dup += 1
            if str(r.get('id')) < str(out[k].get('id')):
                out[k] = r
        else:
            out[k] = r
    return out, len(rows), dup


def _load_arbitration(path, kind):
    """读取逐条全局置信度；按 id 与 featureKey 双索引。"""
    if not path:
        return {}, {'provided': False, 'rows': 0, 'kinds': {}}
    rows = _load_jsonl(path)
    index = {}
    kinds = Counter()
    for r in rows:
        rk = r.get('kind')
        if rk and rk != kind:
            continue
        kinds[rk or kind] += 1
        conf = r.get('confidence')
        if conf is None or not isinstance(conf, (int, float)) or not (0.0 <= float(conf) <= 1.0):
            die(f'仲裁 confidence 非法（需 0–1）: {json.dumps(r, ensure_ascii=False)[:160]}')
        rec = {'value': r.get(FIELD.get(kind, 'status'), r.get('value')),
               'confidence': float(conf), 'reason': r.get('reason')}
        if r.get('id') is not None:
            index['id:' + str(r['id'])] = rec
        if r.get('featureKey'):
            index['fk:' + str(r['featureKey'])] = rec
    return index, {'provided': True, 'rows': len(rows), 'kinds': dict(kinds)}


def decide(kind, samples, arbitration=None, threshold=DEFAULT_THRESHOLD,
           by='id', mode='auto', retained_fp=None, keep_orphans=False,
           allow_missing_arbitration=False, max_drop_rate=DEFAULT_MAX_DROP_RATE,
           labels=None):
    """K 份采样文件 → 保留/舍弃裁决。返回 (report, kept, dropped, provenance)。

    mode: auto（有判定字段时按取值投票）/ presence（只看是否出现）/ label（强制按取值）
    """
    if len(samples) < 2:
        die('保留裁决至少需要 2 份采样（严格验收建议 ≥3）')
    maps, raw_counts, dup_counts = [], [], []
    for p in samples:
        m, n, d = _load_sample(p, kind, by)
        maps.append(m)
        raw_counts.append(n)
        dup_counts.append(d)
    retained_ids = None
    if retained_fp:
        retained_ids = {str(r['id']) for r in _load_jsonl(retained_fp) if r.get('id') is not None}
        if not keep_orphans:
            pass
    meta = [{'path': p, 'rows': raw_counts[i], 'deduped': dup_counts[i]}
            for i, p in enumerate(samples)]
    return decide_maps(kind, maps, arbitration=arbitration, threshold=threshold,
                       mode=mode, retained_fp_ids=retained_ids, keep_orphans=keep_orphans,
                       allow_missing_arbitration=allow_missing_arbitration,
                       max_drop_rate=max_drop_rate, labels=labels, sample_meta=meta)


def decide_maps(kind, maps, arbitration=None, threshold=DEFAULT_THRESHOLD, mode='auto',
                retained_fp_ids=None, keep_orphans=False, allow_missing_arbitration=False,
                max_drop_rate=DEFAULT_MAX_DROP_RATE, labels=None, sample_meta=None):
    """逐条裁决（内存版）：maps = K 份 {id|featureKey: row}。"""
    if len(maps) < 2:
        die('保留裁决至少需要 2 份采样（严格验收建议 ≥3）')
    K = len(maps)
    sample_meta = sample_meta or [{'path': None, 'rows': sum(len(m) for m in maps),
                                   'deduped': 0}]
    raw_counts = [m.get('rows', 0) for m in sample_meta]
    dup_counts = [m.get('deduped', 0) for m in sample_meta]
    arbitration = arbitration or {}
    field = FIELD.get(kind, 'status')
    if mode == 'auto':
        mode = 'label' if any(field in r for m in maps for r in m.values()) else 'presence'

    labels = labels or [f'p{i + 1}' for i in range(K)]
    keys = sorted(set().union(*[set(m) for m in maps]))
    kept, dropped, provenance = [], [], []
    missing_arb = []

    for key in keys:
        present = [m[key] for m in maps if key in m]
        support = len(present)                      # 命中次数（样本身份去重后）
        rep = present[0]
        presence_majority = support * 2 > K         # 第一层：是否过半命中
        prov = {'key': key, 'id': rep.get('id'), 'featureKey': rep.get('featureKey'),
                'support': support, 'K': K, 'presenceMajority': presence_majority,
                'samples': [labels[i] for i, m in enumerate(maps) if key in m]}

        if mode == 'label':
            votes = Counter(_value(kind, r) for r in present)
            top_val, top_n = votes.most_common(1)[0]
            tied = [v for v, n in votes.items() if n == top_n]
            prov['votes'] = {str(k): v for k, v in votes.items()}
        else:
            votes, top_val, top_n, tied = Counter(), True, support, []

        if presence_majority:
            row = dict(rep)
            if mode == 'label':
                if top_n * 2 > K:
                    value_how = 'majority-of-K'
                elif top_n * 2 > support:
                    value_how = 'majority-of-present'
                elif len(tied) > 1:
                    value_how = 'tie-break-conservative'
                    order = CONSERVATIVE_ORDER.get(kind) or []
                    ranked = sorted(tied, key=lambda v: (order.index(v) if v in order else len(order),
                                                         str(v)))
                    top_val = ranked[0]
                else:
                    value_how = 'plurality-of-present'
                if field in row:
                    row[field] = top_val
                prov['valueResolution'] = value_how
            kept.append(row)
            prov.update({'retention': 'vote-majority', 'value': top_val,
                         'supportRate': round(support / K, 4)})
            provenance.append(prov)
            continue

        # 第二层：未过半命中 → 逐条全局置信度（含缺场/平票）
        arb = arbitration.get(key) or arbitration.get('id:' + str(key))
        if arb is None and rep.get('featureKey'):
            arb = arbitration.get('fk:' + str(rep['featureKey']))
        if arb is None and not allow_missing_arbitration:
            missing_arb.append(rep.get('id'))
        if arb is not None and arb['confidence'] >= threshold:
            val = arb.get('value')
            row = dict(rep)
            if val is not None and mode == 'label' and field in row:
                row[field] = val
            kept.append(row)
            prov.update({'retention': 'confidence',
                         'value': val if val is not None else top_val,
                         'valueResolution': 'arbitration',
                         'confidence': arb['confidence'], 'reason': arb.get('reason')})
            provenance.append(prov)
            continue

        reason = 'unjudged' if arb is None else 'low-confidence'
        conf = None if arb is None else arb['confidence']
        dropped.append({**rep, 'dropReason': reason, 'dropConfidence': conf,
                        'support': support, 'K': K})
        prov.update({'retention': 'dropped', 'reason': reason, 'confidence': conf})
        provenance.append(prov)

    # 引用闭合：TC → FP
    if kind == 'tc':
        retained_ids = retained_fp_ids
        if retained_ids is not None and not keep_orphans:
            still = []
            for row in kept:
                refs = [str(x) for x in (row.get('fps') or [])]
                missing = [x for x in refs if x not in retained_ids]
                if missing:
                    dropped.append({**row, 'dropReason': 'dependency-dropped',
                                    'dropConfidence': None,
                                    'missingFp': missing})
                else:
                    still.append(row)
            kept = still
        elif keep_orphans:
            log('保留悬空引用（--keep-orphans）：交下游 C4 暴露')

    union = len(keys)
    dep_dropped = [d for d in dropped if d.get('dropReason') == 'dependency-dropped']
    own_dropped = [d for d in dropped if d.get('dropReason') != 'dependency-dropped']
    drop_rate = len(own_dropped) / union if union else 0.0
    blockers = []
    if missing_arb and not allow_missing_arbitration:
        blockers.append(f'未过半数条目缺少全局置信仲裁 {len(missing_arb)} 条'
                        f'（示例 {missing_arb[:5]}）')
    if drop_rate > max_drop_rate:
        blockers.append(f'dropRate {drop_rate:.4f} > {max_drop_rate}（舍弃过多会偏置指标）')
    if not kept:
        blockers.append('保留集合为空')

    report = {
        'tool': 'sample_retention.py',
        'policy': 'vote-first, confidence-second',
        'policyDetail': {
            'voteRule': 'support*2 > K（严格过半命中；同一样本内重复先去重）',
            'valueRule': '过半命中后取多数值；无多数取相对多数；平票按保守序（不抬高指标）',
            'confidenceRule': f'未过半命中 → 逐条全局置信度 ≥{threshold} 保留，否则舍弃',
            'conservativeOrder': CONSERVATIVE_ORDER.get(kind),
        },
        'kind': kind,
        'mode': mode,
        'threshold': threshold,
        'K': K,
        'labels': labels,
        'samples': sample_meta,
        'counts': {'union': union, 'kept': len(kept), 'dropped': len(own_dropped),
                   'dependencyDropped': len(dep_dropped), 'deduped': sum(dup_counts)},
        'dropRate': round(drop_rate, 4),
        'maxDropRate': max_drop_rate,
        'supportHistogram': {str(n): c for n, c in sorted(
            Counter(p['support'] for p in provenance).items())},
        'keptByRetention': dict(Counter(p['retention'] for p in provenance
                                        if p['retention'] != 'dropped')),
        'valueResolution': dict(Counter(p.get('valueResolution') for p in provenance
                                        if p.get('valueResolution'))),
        'droppedByReason': dict(Counter(d['dropReason'] for d in dropped)),
        'arbitration': {'provided': bool(arbitration), 'missing': missing_arb[:20],
                        'missingCount': len(missing_arb),
                        'coverageOfTail': (None if not provenance else round(
                            1 - len(missing_arb) / max(1, sum(
                                1 for p in provenance if p['retention'] != 'vote-majority')), 4))},
        'blockers': blockers,
        'verdict': 'BLOCK' if blockers else 'PASS',
        'disclosure': ('按票数过半保留、其余按全局置信度保留/舍弃；被舍弃条目逐条留痕。'
                       '该策略会改变分母，必须同时发布 dropRate 与 dropped 清单，'
                       '不得把舍弃后的比率当作全量比率的无偏估计。'),
    }
    core = {k: v for k, v in report.items() if k != 'selfCheck'}
    report['selfCheck'] = {'ok': not blockers, 'digest': _sha(core),
                           'reproducible': '排序迭代 + 固定阈值；同输入重跑同 digest'}
    return report, kept, dropped, provenance


def _write(path, rows):
    os.makedirs(os.path.dirname(os.path.abspath(path)) or '.', exist_ok=True)
    with open(path, 'w', encoding='utf-8') as f:
        for r in rows:
            f.write(json.dumps(r, ensure_ascii=False) + '\n')


def _self_test():
    import tempfile
    with tempfile.TemporaryDirectory() as td:
        def w(name, rows):
            p = os.path.join(td, name)
            _write(p, rows)
            return p

        def fp(i, st):
            return {'id': f'FP-{i}', 'kind': 'fp', 'module': 'M', 'title': f'功能{i}',
                    'status': st, 'sourceEvidence': f'src/a.ts:{i}', 'targetEvidence': 'b.ts:1'}

        # A 三次都在；B 两次（取值 1:1 平票）；G 两次同值；C 一次但有高置信；
        # D 一次低置信；E 一次无仲裁
        p1 = w('p1.jsonl', [fp('A', 'full'), fp('B', 'full'), fp('G', 'full'), fp('C', 'part'),
                            fp('D', 'part'), fp('E', 'none'), fp('A', 'full')])
        p2 = w('p2.jsonl', [fp('A', 'full'), fp('B', 'part'), fp('G', 'full')])
        p3 = w('p3.jsonl', [fp('A', 'full'), fp('G', 'part')])
        arb = w('arb.jsonl', [
            {'kind': 'fp', 'id': 'FP-C', 'status': 'part', 'confidence': 0.90, 'reason': 'r'},
            {'kind': 'fp', 'id': 'FP-D', 'status': 'part', 'confidence': 0.50, 'reason': 'r'},
        ])
        loaded, info = _load_arbitration(arb, 'fp')
        rep, kept, dropped, prov = decide('fp', [p1, p2, p3], loaded, by='id')
        kmap = {r['id']: r for r in kept}
        assert set(kmap) == {'FP-A', 'FP-B', 'FP-G', 'FP-C'}, [r['id'] for r in kept]
        assert rep['counts']['deduped'] == 1
        pmap = {p['id']: p for p in prov}
        assert pmap['FP-A']['retention'] == 'vote-majority'
        assert pmap['FP-B']['retention'] == 'vote-majority'
        assert pmap['FP-G']['retention'] == 'vote-majority'
        assert pmap['FP-C']['retention'] == 'confidence'
        # 过半命中即保留；取值无多数时按保守序落到 part，不抬成 full
        assert kmap['FP-B']['status'] == 'part'
        assert pmap['FP-B']['valueResolution'] == 'tie-break-conservative'
        assert kmap['FP-G']['status'] == 'full'
        assert pmap['FP-G']['valueResolution'] == 'majority-of-K'
        assert {d['id']: d['dropReason'] for d in dropped}['FP-D'] == 'low-confidence'
        assert 'FP-E' in [d['id'] for d in dropped]
        # 缺仲裁 → BLOCK
        assert rep['verdict'] == 'BLOCK' and any('缺少全局置信仲裁' in b for b in rep['blockers'])
        # 显式允许 → 记 unjudged，仍受 dropRate 约束
        rep2, _, _, _ = decide('fp', [p1, p2, p3], loaded, by='id',
                               allow_missing_arbitration=True, max_drop_rate=0.9)
        assert rep2['verdict'] == 'PASS'
        # 命中过半仍保留：K=4 全命中，取值 2:2 平票 → 保守序
        q1 = w('q1.jsonl', [fp('X', 'full')])
        q2 = w('q2.jsonl', [fp('X', 'part')])
        q3 = w('q3.jsonl', [fp('X', 'full')])
        q4 = w('q4.jsonl', [fp('X', 'part')])
        rep3, kept3, dropped3, prov3 = decide('fp', [q1, q2, q3, q4], by='id')
        assert kept3 and kept3[0]['status'] == 'part' and not dropped3
        assert prov3[0]['valueResolution'] == 'tie-break-conservative'
        # 命中不过半：K=4 只有 2/4 → 走置信（无仲裁则 BLOCK）
        r1 = w('r1.jsonl', [fp('Y', 'full'), fp('Z', 'full')])
        r2 = w('r2.jsonl', [fp('Y', 'full')])
        r3 = w('r3.jsonl', [fp('Y', 'full')])
        r4 = w('r4.jsonl', [])
        rep6, kept6, dropped6, _ = decide('fp', [r1, r2, r3, r4], by='id')
        assert {r['id'] for r in kept6} == {'FP-Y'}
        assert {d['id'] for d in dropped6} == {'FP-Z'}
        # TC 引用闭合
        t1 = w('t1.jsonl', [{'id': 'TC-1', 'kind': 'tc', 'title': 'x', 'fps': ['FP-A'],
                             'type': '正常', 'result': 'pass'},
                            {'id': 'TC-2', 'kind': 'tc', 'title': 'y', 'fps': ['FP-D'],
                             'type': '正常', 'result': 'pass'}])
        t2 = w('t2.jsonl', [{'id': 'TC-1', 'kind': 'tc', 'title': 'x', 'fps': ['FP-A'],
                             'type': '正常', 'result': 'pass'},
                            {'id': 'TC-2', 'kind': 'tc', 'title': 'y', 'fps': ['FP-D'],
                             'type': '正常', 'result': 'pass'}])
        t3 = w('t3.jsonl', [{'id': 'TC-1', 'kind': 'tc', 'title': 'x', 'fps': ['FP-A'],
                             'type': '正常', 'result': 'pass'},
                            {'id': 'TC-2', 'kind': 'tc', 'title': 'y', 'fps': ['FP-D'],
                             'type': '正常', 'result': 'pass'}])
        merged_fp = w('fp.merged.jsonl', kept)
        rep4, kept4, dropped4, _ = decide('tc', [t1, t2, t3], by='id',
                                          retained_fp=merged_fp)
        assert {r['id'] for r in kept4} == {'TC-1'}
        assert {d['id']: d['dropReason'] for d in dropped4}['TC-2'] == 'dependency-dropped'
        # 确定性
        rep5, _, _, _ = decide('fp', [p1, p2, p3], loaded, by='id')
        assert rep5['selfCheck']['digest'] == rep['selfCheck']['digest']
    print('[sample-retention] SELF-TEST PASS（去重 / 过半保留 / 置信兜底 / 舍弃留痕 / '
          '缺仲裁 BLOCK / K=4 平票走仲裁 / TC 引用闭合 / 确定性摘要）')


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument('--kind', choices=['fp', 'tc', 'trk'])
    ap.add_argument('--samples', nargs='+', help='K 份同类型采样 JSONL（≥2，验收建议 ≥3）')
    ap.add_argument('--arbitration', help='逐条全局置信度 JSONL（未过半数条目必需）')
    ap.add_argument('--threshold', type=float, default=DEFAULT_THRESHOLD)
    ap.add_argument('--max-drop-rate', type=float, default=DEFAULT_MAX_DROP_RATE)
    ap.add_argument('--mode', choices=['auto', 'presence', 'label'], default='auto')
    ap.add_argument('--by', choices=['id', 'featureKey'], default='id',
                    help='身份键：判定用 id（冻结分母），枚举去重用 featureKey')
    ap.add_argument('--retained-fp', help='TC 引用闭合用：已保留的 FP 合并清单')
    ap.add_argument('--keep-orphans', action='store_true',
                    help='不因 FP 被舍弃而丢弃 TC（悬空引用交下游 C4 暴露）')
    ap.add_argument('--allow-missing-arbitration', action='store_true')
    ap.add_argument('--labels', help='采样标签，逗号分隔')
    ap.add_argument('--strict', action='store_true', help='BLOCK 时非零退出')
    ap.add_argument('--out-dir', default='retention')
    ap.add_argument('--self-test', action='store_true')
    a = ap.parse_args()
    if a.self_test:
        _self_test()
        return
    if not a.kind or not a.samples:
        die('需要 --kind 与 --samples（或 --self-test）')
    arb, arb_info = _load_arbitration(a.arbitration, a.kind)
    labels = a.labels.split(',') if a.labels else None
    report, kept, dropped, prov = decide(
        a.kind, a.samples, arb, threshold=a.threshold, by=a.by, mode=a.mode,
        retained_fp=a.retained_fp, keep_orphans=a.keep_orphans,
        allow_missing_arbitration=a.allow_missing_arbitration,
        max_drop_rate=a.max_drop_rate, labels=labels)
    report['arbitration'].update(arb_info)
    os.makedirs(a.out_dir, exist_ok=True)
    kept_p = os.path.join(a.out_dir, f'{a.kind}.merged.jsonl')
    drop_p = os.path.join(a.out_dir, f'{a.kind}.dropped.jsonl')
    prov_p = os.path.join(a.out_dir, f'{a.kind}.provenance.jsonl')
    rep_p = os.path.join(a.out_dir, f'{a.kind}.retention.json')
    _write(kept_p, kept)
    _write(drop_p, dropped)
    _write(prov_p, prov)
    report['outputs'] = {'merged': kept_p, 'dropped': drop_p,
                         'provenance': prov_p, 'report': rep_p}
    json.dump(report, open(rep_p, 'w', encoding='utf-8'), ensure_ascii=False, indent=1)
    print(f"[sample-retention] {report['verdict']} · kind={a.kind} · K={report['K']} · "
          f"union={report['counts']['union']} kept={report['counts']['kept']} "
          f"dropped={report['counts']['dropped']} dropRate={report['dropRate']}")
    for b in report['blockers']:
        print(f'[sample-retention]   BLOCK {b}', file=sys.stderr)
    print(f"[sample-retention] 输出 {a.out_dir} · digest="
          f"{report['selfCheck']['digest'][:16]}…")
    if a.strict and report['verdict'] == 'BLOCK':
        sys.exit(2)


if __name__ == '__main__':
    main()
