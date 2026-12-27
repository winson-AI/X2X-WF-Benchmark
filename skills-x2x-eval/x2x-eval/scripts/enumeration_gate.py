#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""枚举收敛门（enumeration convergence gate · K 次独立枚举是否指向同一分母）。

本脚本消费 K 份
`feature-contract.jsonl`（或带 featureKey 的 FP 清单），在进入 P2 判定前机械裁决：

  - featureKeyJaccard      身份集合两两 Jaccard 的均值（内容寻址，不受 ID 复用影响）
  - moduleCountCV          各模块条目数的跨枚举变异系数（机器锚模块应更低）
  - unmatchedMass          只在单份枚举出现的条目占并集比例
  - mergeSplitRate         同一 softKey 在任一份枚举中出现多条的比例（拆分/合并）
  - moduleDisagreement     同一 softKey 跨枚举落在不同模块的比例

裁决：PASS / WARN / BLOCK。默认只告警；`--strict` 时 BLOCK 非零退出。建议前 2–3 轮只告警，
校准阈值后再转为 release 硬门禁。

用法：
  enumeration_gate.py --contracts p1.jsonl p2.jsonl p3.jsonl --labels p1,p2,p3 \\
      --out enumeration-gate.json [--strict]
  enumeration_gate.py --self-test

设计纪律见 references/feature-identity.md。
"""
import argparse
import json
import os
import re
import statistics
import sys
from collections import Counter, defaultdict

try:
    import feature_identity as FI
except ImportError:                                     # 允许脱离技能目录独立拷贝运行
    FI = None

try:
    import measurement_lock as ML
except ImportError:
    ML = None

DEFAULTS = {
    'minJaccard': 0.85,
    'maxModuleCv': 0.15,
    'maxUnmatchedMass': 0.10,
    'maxMergeSplitRate': 0.05,
    'maxModuleDisagreement': 0.05,
    'warnMargin': 0.05,
}


def die(msg):
    print(f'[enumeration-gate] FAIL {msg}', file=sys.stderr)
    sys.exit(2)


def log(msg):
    print(f'[enumeration-gate] {msg}', file=sys.stderr)


def _sha(obj):
    if ML is not None:
        return ML.sha256_obj(obj)
    import hashlib
    return hashlib.sha256(json.dumps(obj, ensure_ascii=False, sort_keys=True,
                                     separators=(',', ':')).encode('utf-8')).hexdigest()


def _norm(t):
    if FI is not None:
        return FI.norm_text(t)
    return re.sub(r'[^\w\u4e00-\u9fff]+', '', str(t or '').lower())


def _fallback_soft_key(row):
    return 'mt:' + (row.get('module') or row.get('group') or '') + '|' + _norm(
        row.get('acceptance') or row.get('title') or row.get('name'))


def _feature_key(row):
    if row.get('featureKey'):
        return row['featureKey']
    if FI is None:
        die('输入缺少 featureKey，且 feature_identity.py 不可用（先 build 契约）')
    return FI.feature_key(row, row.get('kind') or 'fp')


def _module(row):
    return row.get('module') or row.get('group') or ''


def load_contract(path):
    """读取契约：允许首行 meta（无 id），其余行需有 id。"""
    if not os.path.exists(path):
        die(f'契约不存在: {path}')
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
        if 'id' not in obj:
            continue
        rows.append(obj)
    if not rows:
        die(f'契约为空: {path}')
    return rows


def _cv(values):
    vals = [v for v in values if v is not None]
    if len(vals) < 2 or statistics.mean(vals) == 0:
        return 0.0
    return statistics.pstdev(vals) / statistics.mean(vals)


def evaluate(contract_lists, labels=None, thresholds=None):
    """K 份契约 → 收敛指标与 PASS/WARN/BLOCK 裁决。"""
    if len(contract_lists) < 2:
        die('枚举收敛至少需要 2 份独立契约（建议 ≥3）')
    labels = labels or [f'p{i + 1}' for i in range(len(contract_lists))]
    if len(labels) != len(contract_lists):
        die(f'--labels 数量 {len(labels)} ≠ 契约数 {len(contract_lists)}')
    th = {**DEFAULTS, **(thresholds or {})}

    key_sets = []
    for rows in contract_lists:
        key_sets.append({_feature_key(r) for r in rows})
    union = set().union(*key_sets)
    appearances = Counter(k for s in key_sets for k in s)
    unmatched = sum(1 for n in appearances.values() if n == 1)
    unmatched_mass = unmatched / len(union) if union else 0.0

    pair_rows = []
    jaccards = []
    for i in range(len(key_sets)):
        for j in range(i + 1, len(key_sets)):
            inter = len(key_sets[i] & key_sets[j])
            uni = len(key_sets[i] | key_sets[j])
            jc = round(inter / uni, 5) if uni else 1.0
            jaccards.append(jc)
            pair_rows.append({'a': labels[i], 'b': labels[j],
                              'jaccard': jc, 'overlap': inter, 'union': uni})
    mean_jaccard = round(sum(jaccards) / len(jaccards), 5) if jaccards else None

    # 模块条目数 CV：同一模块在 K 次枚举中的数量波动
    modules = sorted({_module(r) for rows in contract_lists for r in rows})
    module_counts = {}
    for m in modules:
        module_counts[m] = [Counter(_module(r) for r in rows).get(m, 0)
                            for rows in contract_lists]
    module_cv = {m: round(_cv(v), 5) for m, v in sorted(module_counts.items())}
    overall_module_cv = round(statistics.mean(module_cv.values()), 5) if module_cv else 0.0

    # softKey 分组：拆分/合并与模块归属分歧
    groups = defaultdict(list)
    for idx, rows in enumerate(contract_lists):
        for r in rows:
            sk = r.get('softKey') or _fallback_soft_key(r)
            groups[sk].append((idx, r))
    merge_split = 0
    module_disagree = 0
    for sk, items in groups.items():
        per_list = Counter()
        mods = set()
        for idx, r in items:
            per_list[idx] += 1
            mods.add(_module(r))
        if any(n > 1 for n in per_list.values()):
            merge_split += 1
        if len(mods) > 1:
            module_disagree += 1
    merge_rate = merge_split / len(groups) if groups else 0.0
    module_dis_rate = module_disagree / len(groups) if groups else 0.0

    metrics = {
        'lists': labels,
        'counts': [len(x) for x in contract_lists],
        'unionKeys': len(union),
        'unmatchedItems': unmatched,
        'unmatchedMass': round(unmatched_mass, 5),
        'meanJaccard': mean_jaccard,
        'minPairJaccard': min(jaccards) if jaccards else None,
        'moduleCountCv': overall_module_cv,
        'moduleCvByModule': module_cv,
        'mergeSplitRate': round(merge_rate, 5),
        'mergeSplitGroups': merge_split,
        'moduleDisagreement': round(module_dis_rate, 5),
        'moduleDisagreementGroups': module_disagree,
        'softKeyGroups': len(groups),
    }

    blockers, warnings = [], []
    if mean_jaccard is not None and mean_jaccard < th['minJaccard']:
        blockers.append(f'featureKeyJaccard {mean_jaccard} < {th["minJaccard"]}')
    elif mean_jaccard is not None and mean_jaccard < th['minJaccard'] + th['warnMargin']:
        warnings.append(f'featureKeyJaccard {mean_jaccard} 接近门槛 {th["minJaccard"]}')
    if overall_module_cv > th['maxModuleCv']:
        blockers.append(f'moduleCountCV {overall_module_cv} > {th["maxModuleCv"]}')
    if unmatched_mass > th['maxUnmatchedMass']:
        blockers.append(f'unmatchedMass {round(unmatched_mass, 5)} > {th["maxUnmatchedMass"]}')
    if merge_rate > th['maxMergeSplitRate']:
        blockers.append(f'mergeSplitRate {round(merge_rate, 5)} > {th["maxMergeSplitRate"]}')
    if module_dis_rate > th['maxModuleDisagreement']:
        blockers.append(f'moduleDisagreement {round(module_dis_rate, 5)} '
                        f'> {th["maxModuleDisagreement"]}')

    verdict = 'BLOCK' if blockers else ('WARN' if warnings else 'PASS')
    report = {
        'tool': 'enumeration_gate.py',
        'identityVersion': FI.FEATURE_KEY_VERSION if FI else None,
        'thresholds': th,
        'metrics': metrics,
        'pairs': pair_rows,
        'blockers': blockers,
        'warnings': warnings,
        'verdict': verdict,
        'disclosure': ('枚举未收敛时不得先算指标再解释分母；BLOCK 表示应先裁决差异、'
                       '追加独立枚举或补采，而不是把并集/估计值当分母。'),
    }
    core = {k: v for k, v in report.items() if k != 'selfCheck'}
    report['selfCheck'] = {
        'ok': True,
        'digest': _sha(core),
        'reproducible': '排序迭代 + 固定阈值；同输入重跑同 digest',
    }
    return report


def _self_test():
    def rows(specs):
        return [{'id': i, 'kind': 'fp', 'module': m, 'title': t, 'symbolId': s,
                 'sourceEvidence': f'src/{s}.ts:1'} for i, m, t, s in specs]

    base = rows([('FP-1', 'M', '打开设置', 's1'), ('FP-2', 'M', '返回首页', 's2'),
                 ('FP-3', 'N', '切换主题', 's3'), ('FP-4', 'N', '保存草稿', 's4')])
    same = rows([('FP-9', 'M', '打开设置', 's1'), ('FP-8', 'M', '返回首页', 's2'),
                 ('FP-7', 'N', '切换主题', 's3'), ('FP-6', 'N', '保存草稿', 's4')])
    divergent = rows([('FP-1', 'M', '打开设置', 's1'), ('FP-2', 'M', '完全不同', 's9'),
                      ('FP-3', 'N', '另一条', 's8')])
    A = FI.build_contract(base, 'fp')
    B = FI.build_contract(same, 'fp')
    C = FI.build_contract(divergent, 'fp')
    r = evaluate([A, B, A], ['p1', 'p2', 'p3'])
    assert r['verdict'] == 'PASS', r
    assert r['metrics']['meanJaccard'] == 1.0, r['metrics']
    r2 = evaluate([A, B, C], ['p1', 'p2', 'p3'])
    assert r2['verdict'] == 'BLOCK', r2
    assert r2['blockers'], r2
    # 拆分：同一内容在一份枚举中出现两条 → mergeSplitRate > 0
    split = FI.build_contract(base + [{'id': 'FP-5', 'module': 'M', 'title': '打开设置',
                                      'symbolId': 's1', 'sourceEvidence': 'src/s1.ts:1'}], 'fp')
    r3 = evaluate([A, split], ['p1', 'p2'])
    assert r3['metrics']['mergeSplitGroups'] >= 1, r3['metrics']
    # 模块归属分歧：同 softKey 落到不同 module
    moved = [dict(r, module='X') if r['id'] == 'FP-1' else r for r in A]
    r4 = evaluate([A, moved], ['p1', 'p2'])
    assert r4['metrics']['moduleDisagreementGroups'] >= 1, r4['metrics']
    # 确定性
    assert evaluate([A, B, A], ['p1', 'p2', 'p3'])['selfCheck']['digest'] == r['selfCheck']['digest']
    print('[enumeration-gate] SELF-TEST PASS（featureKey Jaccard / 模块 CV / 未匹配质量 / '
          '拆分合并 / 模块归属分歧 / PASS-BLOCK 裁决 / 确定性摘要）')


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument('--contracts', nargs='+', help='K 份 feature-contract.jsonl')
    ap.add_argument('--labels')
    ap.add_argument('--min-jaccard', type=float, default=DEFAULTS['minJaccard'])
    ap.add_argument('--max-module-cv', type=float, default=DEFAULTS['maxModuleCv'])
    ap.add_argument('--max-unmatched-mass', type=float, default=DEFAULTS['maxUnmatchedMass'])
    ap.add_argument('--max-merge-split-rate', type=float, default=DEFAULTS['maxMergeSplitRate'])
    ap.add_argument('--max-module-disagreement', type=float,
                    default=DEFAULTS['maxModuleDisagreement'])
    ap.add_argument('--strict', action='store_true', help='BLOCK 时非零退出（release 用）')
    ap.add_argument('--out', default='enumeration-gate.json')
    ap.add_argument('--self-test', action='store_true')
    a = ap.parse_args()
    if a.self_test:
        _self_test()
        return
    if not a.contracts:
        die('需要 --contracts（或 --self-test）')
    labels = a.labels.split(',') if a.labels else None
    report = evaluate([load_contract(p) for p in a.contracts], labels, {
        'minJaccard': a.min_jaccard,
        'maxModuleCv': a.max_module_cv,
        'maxUnmatchedMass': a.max_unmatched_mass,
        'maxMergeSplitRate': a.max_merge_split_rate,
        'maxModuleDisagreement': a.max_module_disagreement,
    })
    json.dump(report, open(a.out, 'w', encoding='utf-8'), ensure_ascii=False, indent=1)
    m = report['metrics']
    print(f"[enumeration-gate] {report['verdict']} · K={len(m['lists'])} · "
          f"counts={m['counts']} · jaccard={m['meanJaccard']} · "
          f"moduleCV={m['moduleCountCv']} · unmatched={m['unmatchedMass']} · "
          f"mergeSplit={m['mergeSplitRate']} · moduleDisagree={m['moduleDisagreement']}")
    for b in report['blockers']:
        print(f'[enumeration-gate]   BLOCK {b}', file=sys.stderr)
    for w in report['warnings']:
        print(f'[enumeration-gate]   WARN {w}', file=sys.stderr)
    print(f"[enumeration-gate] 输出 {a.out} · digest={report['selfCheck']['digest'][:16]}…")
    if a.strict and report['verdict'] == 'BLOCK':
        sys.exit(2)


if __name__ == '__main__':
    main()
