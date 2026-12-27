#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""跨运行一致性报告（deterministic-extraction.md R8 的可执行侧）。

把「数字为什么变了」分解为枚举层（新增/消失）与判定层（状态翻转）两层输出，随报告发布。
无稳定 ID 时按 模块+归一化标题 对齐（下界估计；接入 symbol_census 稳定 ID 后为精确对齐）。

用法：
  cross_run_diff.py <runA>/baseline/fp.jsonl <runB>/baseline/fp.jsonl
  cross_run_diff.py --self-test
"""
import argparse
import difflib
import json
import re
import sys
from collections import Counter


def norm_title(t):
    t = re.sub(r'[\s/|()（）：:，,、·—\-—]+', '', (t or '').lower())
    return re.sub(r'[a-z0-9_.]', '', t) or (t or '')


def load(p):
    rows = [json.loads(l) for l in open(p, encoding='utf-8') if l.strip()]
    for r in rows:
        r['_nt'] = norm_title(r.get('title', ''))
    return rows


def diff(A, B):
    b_by_t = {r['_nt']: r for r in B}
    matched, removed = [], []
    for ra in A:
        b = b_by_t.get(ra['_nt'])
        if not b:
            best, score = None, 0.0
            for rb in B:
                if rb.get('module') != ra.get('module'):
                    continue
                s = difflib.SequenceMatcher(None, ra['_nt'], rb['_nt']).ratio()
                if s > score:
                    best, score = rb, s
            b = best if best and score >= 0.80 else None
        if b:
            matched.append((ra, b))
        else:
            removed.append(ra)
    matched_b = {b['id'] for _, b in matched}
    added = [r for r in B if r['id'] not in matched_b]
    flips = [(a['id'], a.get('status'), b.get('status'))
             for a, b in matched if a.get('status') != b.get('status')]
    return matched, added, removed, flips


def self_test():
    import os
    import tempfile
    mk = lambda i, st, t, m: {'id': f'FP-{i:03d}', 'title': t, 'module': m, 'status': st}
    A = [mk(1, 'full', '卡片渲染', 'CARD'), mk(2, 'part', '图片加载失败回收', 'CARD'),
         mk(3, 'none', '话题还原', 'H5'), mk(4, 'full', '返回按钮', 'NAV'),
         mk(5, 'part', '下拉刷新', 'FEED')]
    B = [mk(1, 'part', '卡片渲染', 'CARD'), mk(2, 'part', '图片加载失败回收（边界）', 'CARD'),
         mk(4, 'full', '返回按钮', 'NAV'), mk(6, 'full', '悬浮球拖拽', 'FLOAT')]
    with tempfile.TemporaryDirectory() as td:
        pa, pb = os.path.join(td, 'a.jsonl'), os.path.join(td, 'b.jsonl')
        for p, rows in ((pa, A), (pb, B)):
            with open(p, 'w', encoding='utf-8') as f:
                for r in rows:
                    f.write(json.dumps(r, ensure_ascii=False) + '\n')
        matched, added, removed, flips = diff(load(pa), load(pb))
        assert len(matched) == 3 and len(added) == 1 and len(removed) == 2, \
            (len(matched), len(added), len(removed))
        assert flips == [('FP-001', 'full', 'part')], flips
        assert added[0]['title'] == '悬浮球拖拽' and {r['title'] for r in removed} == {'话题还原', '下拉刷新'}
        print('[cross_run_diff] self-test PASS（模糊对齐/翻转/枚举层分解）')


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument('a', nargs='?')
    ap.add_argument('b', nargs='?')
    ap.add_argument('--out', default=None, help='JSON 报告路径（漂移分解 + 版本/计数摘要）')
    ap.add_argument('--formula-version', default='mv-1',
                    help='指标公式版本（与 measurement.lock.json 对齐）')
    ap.add_argument('--self-test', action='store_true', help='合成数据全链路自验证')
    a = ap.parse_args()
    if a.self_test:
        self_test()
        return
    if not (a.a and a.b):
        print('需要两个 fp.jsonl 路径（或 --self-test）', file=sys.stderr)
        sys.exit(2)
    A, B = load(a.a), load(a.b)
    matched, added, removed, flips = diff(A, B)
    print(f'A={len(A)} B={len(B)} 匹配={len(matched)} 新增={len(added)} 消失={len(removed)} '
          f'状态翻转={len(flips)}')
    print('\n== 模块分母差（B-A）:')
    ma, mb = Counter(r['module'] for r in A), Counter(r['module'] for r in B)
    for m in sorted(set(ma) | set(mb)):
        d = mb.get(m, 0) - ma.get(m, 0)
        if d:
            print(f'  {m:8s} {ma.get(m, 0):3d} → {mb.get(m, 0):3d}  ({d:+d})')
    print('\n== 状态翻转（判定层漂移）:')
    cc = Counter((x, y) for _, x, y in flips)
    for (x, y), n in cc.most_common(12):
        print(f'  {x:15s}→{y:15s} ×{n}')
    print('\n== 消失 Top:', [f"{r['id']} {r['title'][:24]}" for r in removed[:12]])
    print('== 新增 Top:', [f"{r['id']} {r['title'][:24]}" for r in added[:12]])
    print(f'\n漂移归因：枚举层（新增+消失）={len(added) + len(removed)} 条；'
          f'判定层（翻转）={len(flips)} / {len(matched)} 匹配条 = '
          f'{len(flips) / max(1, len(matched)) * 100:.0f}%')
    if a.out:
        report = {
            'contractVersion': 'mc-1',
            'formulaVersion': a.formula_version,
            'a': a.a, 'b': a.b,
            'counts': {'a': len(A), 'b': len(B), 'matched': len(matched),
                       'added': len(added), 'removed': len(removed),
                       'statusFlips': len(flips)},
            'enumerationDrift': len(added) + len(removed),
            'judgmentDrift': {'flips': len(flips), 'matched': len(matched),
                              'rate': round(len(flips) / max(1, len(matched)), 5)},
            'moduleDelta': {m: mb.get(m, 0) - ma.get(m, 0)
                            for m in sorted(set(ma) | set(mb))
                            if mb.get(m, 0) - ma.get(m, 0)},
            'flips': [{'id': i, 'a': x, 'b': y} for i, x, y in flips],
            'added': [r['id'] for r in added],
            'removed': [r['id'] for r in removed],
            'note': '枚举层/判定层分解；无稳定 ID 时标题模糊对齐为下界',
        }
        json.dump(report, open(a.out, 'w', encoding='utf-8'), ensure_ascii=False, indent=1)
        print(f'[cross_run_diff] 报告写出 {a.out}')


if __name__ == '__main__':
    main()
