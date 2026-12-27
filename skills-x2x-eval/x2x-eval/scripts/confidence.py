#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""判定置信度引擎（deterministic-extraction.md L1-L3 的可执行侧）。

规则（见 references/deterministic-extraction.md）：
  L1 条目置信度：双盲一致=0.95（留同源共同错误余量）；分歧仲裁后=0.85；未仲裁=0.50；
     单 run 无对照= P_o（观察一致率，两次独立测量）
  L2 指标置信区间：bootstrap（B 次固定种子）——matched 条目两 run 判定 50/50 重抽；
     unmatched 以 P_o 保留、否则按本 run 边际分布对称重抽（防系统性降级偏置）
  L3 评估员一致性：κ=(P_o−P_e)/(1−P_e) + 状态翻转矩阵 + 分状态保持率
     （保持率最低的状态=仲裁优先域）

用法：
  confidence.py --a <runA>/fp.jsonl --b <runB>/fp.jsonl [--status full] [--boot 2000]
      [--out confidence-report.json]
  confidence.py --self-test
（A/B 亦可为同一判定的两次独立双盲 run——双盲采集后直接套用；无稳定 ID 时按
 模块+归一化标题对齐，故为下界估计）
"""
import argparse
import difflib
import json
import random
import re
import sys
from collections import Counter

STATUSES = ['full', 'part', 'none', 'none-platform', 'none-dissolved']


def norm_title(t):
    t = re.sub(r'[\s/|()（）：:，,、·—\-—]+', '', (t or '').lower())
    return re.sub(r'[a-z0-9_.]', '', t) or (t or '')


def load(p):
    rows = [json.loads(l) for l in open(p, encoding='utf-8') if l.strip()]
    for r in rows:
        r['_nt'] = norm_title(r.get('title', ''))
    return rows


def match(A, B):
    b_by_t = {r['_nt']: r for r in B}
    pairs = []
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
            pairs.append((ra, b))
    return pairs


def kappa(pairs):
    n = len(pairs)
    if not n:
        return 0.0, 0.0, 0.0, Counter()
    agree = sum(1 for a, b in pairs if a.get('status') == b.get('status'))
    po = agree / n
    ma = Counter(a.get('status') for a, _ in pairs)
    mb = Counter(b.get('status') for _, b in pairs)
    pe = sum(ma.get(s, 0) * mb.get(s, 0) for s in STATUSES) / (n * n)
    k = (po - pe) / (1 - pe) if pe < 1 else 0.0
    return po, pe, k, Counter((a.get('status'), b.get('status')) for a, b in pairs)


def fleiss_kappa(matrix):
    """多评估者（K 个 pass）对 N 个条目的 Fleiss' κ。

    matrix: [[pass1_value, pass2_value, …], …]；只接受完整评分行（每行长度一致）。
    返回 None 表示无有效离散度（如全部同值或空矩阵），不虚构一致性。
    """
    rows = [list(r) for r in matrix if r]
    if not rows:
        return None
    k = len(rows[0])
    if k < 2 or any(len(r) != k for r in rows):
        return None
    cats = sorted({x for r in rows for x in r}, key=lambda x: str(x))
    counts = [[r.count(c) for c in cats] for r in rows]
    p_items = [(sum(n * n for n in row) - k) / (k * (k - 1)) for row in counts]
    p_bar = sum(p_items) / len(rows)
    p_j = [sum(row[j] for row in counts) / (len(rows) * k) for j in range(len(cats))]
    p_e = sum(p * p for p in p_j)
    if p_e >= 1.0:
        return None
    return (p_bar - p_e) / (1.0 - p_e)


def gwet_ac1(matrix):
    """Gwet's AC1（对边际偏斜稳健的一致性系数）。

    与 κ 的差别：机会一致率用「平均类别占比」的 ∑π_j(1-π_j)/(q-1) 形式，
    而不是 ∑π_j²。边界态几乎全判同一类（如 90% fail）时 κ 会被压低甚至为负，
    AC1 仍能给出可用的一致性读数。它不替代 κ，而是作为偏斜分层的并行披露口径。
    """
    rows = [list(r) for r in matrix if r]
    if not rows:
        return None
    k = len(rows[0])
    if k < 2 or any(len(r) != k for r in rows):
        return None
    cats = sorted({x for r in rows for x in r}, key=lambda x: str(x))
    q = len(cats)
    counts = [[r.count(c) for c in cats] for r in rows]
    p_i = [(sum(n * n for n in row) - k) / (k * (k - 1)) for row in counts]
    p_bar = sum(p_i) / len(rows)
    p_j = [sum(row[j] for row in counts) / (len(rows) * k) for j in range(q)]
    p_e = sum(p * (1 - p) for p in p_j) / (q - 1) if q > 1 else 1.0
    if p_e >= 1.0:
        return None
    return (p_bar - p_e) / (1.0 - p_e)


def pabak(matrix):
    """PABAK = 2*P_o - 1（只看观测一致率，完全不校正机会一致）。"""
    rows = [list(r) for r in matrix if r]
    if not rows:
        return None
    k = len(rows[0])
    po = sum((sum(n * n for n in [r.count(c) for c in set(r)]) - k) / (k * (k - 1))
             for r in rows) / len(rows)
    return 2 * po - 1


def _canonical_rows(rows):
    """把评分行按值排序后再重抽，保证 CI 不随条目 ID/编排顺序变化。"""
    return sorted((list(r) for r in rows), key=lambda r: tuple(str(x) for x in r))


def bootstrap_stat_ci(fn, matrix, boot=1000, seed=42):
    """通用 bootstrap（按条目重抽）；同 seed 可复现，且与 ID 顺序无关。"""
    rows = _canonical_rows([list(r) for r in matrix if r])
    if not rows:
        return None
    rng = random.Random(seed)
    vals, n = [], len(rows)
    for _ in range(boot):
        v = fn([rows[rng.randrange(n)] for _ in range(n)])
        if v is not None:
            vals.append(v)
    if not vals:
        return None
    vals.sort()
    return (vals[int(0.025 * len(vals))], vals[min(len(vals) - 1, int(0.975 * (len(vals) - 1)))])


def marginal_skew(matrix):
    """返回 {categories, prevalence, majority, majorityShare, po, pe, kappa}，用于诊断 κ 悖论。"""
    rows = [list(r) for r in matrix if r]
    if not rows:
        return None
    k = len(rows[0])
    cats = sorted({x for r in rows for x in r}, key=lambda x: str(x))
    counts = [[r.count(c) for c in cats] for r in rows]
    p_j = [sum(row[j] for row in counts) / (len(rows) * k) for j in range(len(cats))]
    po = sum((sum(n * n for n in row) - k) / (k * (k - 1)) for row in counts) / len(rows)
    pe = sum(p * p for p in p_j)
    share = {str(c): round(p, 4) for c, p in zip(cats, p_j)}
    top = max(zip(cats, p_j), key=lambda t: t[1])
    return {'categories': [str(c) for c in cats], 'prevalence': share,
            'majority': str(top[0]), 'majorityShare': round(top[1], 4),
            'po': round(po, 4), 'pe': round(pe, 4),
            'kappa': (round((po - pe) / (1 - pe), 4) if pe < 1 else None),
            'ac1': (round(gwet_ac1(rows), 4) if gwet_ac1(rows) is not None else None),
            'pabak': (round(pabak(rows), 4) if pabak(rows) is not None else None)}


def bootstrap_kappa_ci(matrix, boot=1000, seed=42):
    """Fleiss' κ 的 bootstrap 置信区间（按条目重抽，固定种子可复现）。

    先按评分值做规范化排序：同样一组条目无论以何种 ID/模块顺序传入，
    CI 必须相同（跨 ID 编排复算时只允许分值本身差异，不允许顺序差异）。
    """
    rows = _canonical_rows([list(r) for r in matrix if r])
    if not rows:
        return None
    rng = random.Random(seed)
    vals = []
    n = len(rows)
    for _ in range(boot):
        sample = [rows[rng.randrange(n)] for _ in range(n)]
        k = fleiss_kappa(sample)
        if k is not None:
            vals.append(k)
    if not vals:
        return None
    vals.sort()
    return (vals[int(0.025 * len(vals))], vals[min(len(vals) - 1, int(0.975 * (len(vals) - 1)))])


def pairwise_agreement(matrix):
    """K 个 pass 的两两一致率（仅完整评分行；键为 'i-j' 的 0-based pass 下标）。"""
    rows = [list(r) for r in matrix if r]
    if not rows:
        return {}
    k = len(rows[0])
    out = {}
    for i in range(k):
        for j in range(i + 1, k):
            out[f'{i}-{j}'] = sum(1 for r in rows if r[i] == r[j]) / len(rows)
    return out


def bootstrap_ci(B_rows, pairs, po, status, boot, seed=42):
    rng = random.Random(seed)
    pair_status = {b['id']: a.get('status') for a, b in pairs}
    marg = Counter(r.get('status') for r in B_rows)
    statuses, weights = list(marg), [marg[s] for s in marg]
    n = len(B_rows)
    stats = []
    for _ in range(boot):
        cnt = 0
        for r in B_rows:
            if r['id'] in pair_status:
                j = rng.choice([pair_status[r['id']], r.get('status')])
            elif rng.random() < po:
                j = r.get('status')
            else:
                j = rng.choices(statuses, weights)[0]
            cnt += (j == status)
        stats.append(cnt / n)
    stats.sort()
    return stats[int(0.025 * boot)], stats[int(0.975 * boot)]


def report(A, B, status, boot):
    pairs = match(A, B)
    po, pe, k, flips = kappa(pairs)
    p_hat = sum(1 for r in B if r.get('status') == status) / max(1, len(B))
    lo, hi = bootstrap_ci(B, pairs, po, status, boot)
    keep = {}
    for s in STATUSES:
        tot = sum(c for (x, y), c in flips.items() if x == s)
        if tot:
            keep[s] = (flips.get((s, s), 0), tot)
    return {'matched': len(pairs), 'po': po, 'pe': pe, 'kappa': k, 'flips': flips,
            'keep': keep, 'point': p_hat, 'ci': (lo, hi)}


def self_test():
    import os
    import tempfile
    mk = lambda i, st, t, m: {'id': f'FP-{i:03d}', 'title': t, 'module': m, 'status': st}
    A = [mk(1, 'full', '功能甲', 'M'), mk(2, 'full', '功能乙', 'M'), mk(3, 'part', '功能丙', 'M'),
         mk(4, 'none', '功能丁', 'M'), mk(5, 'part', '功能戊', 'M'),
         mk(6, 'full', '功能己', 'M'), mk(7, 'full', '功能庚', 'M'), mk(8, 'part', '功能辛', 'M')]
    B = [mk(1, 'full', '功能甲', 'M'), mk(2, 'part', '功能乙', 'M'), mk(3, 'part', '功能丙', 'M'),
         mk(4, 'none', '功能丁', 'M'), mk(5, 'full', '功能戊', 'M'),
         mk(6, 'full', '功能己', 'M'), mk(7, 'full', '功能庚', 'M'), mk(9, 'full', '新增条目', 'M')]
    with tempfile.TemporaryDirectory() as td:
        pa, pb = os.path.join(td, 'a.jsonl'), os.path.join(td, 'b.jsonl')
        for p, rows in ((pa, A), (pb, B)):
            with open(p, 'w', encoding='utf-8') as f:
                for r in rows:
                    f.write(json.dumps(r, ensure_ascii=False) + '\n')
        A2, B2 = load(pa), load(pb)
        r = report(A2, B2, 'full', 400)
        assert r['matched'] == 7, r['matched']  # 新增条目不入匹配
        assert abs(r['po'] - 5 / 7) < 1e-9 and r['flips'][('full', 'part')] == 1
        assert 0.0 < r['kappa'] < 1.0
        assert r['point'] == 5 / 8
        assert r['ci'][0] <= r['point'] <= r['ci'][1], '点估计必须落在自身 CI 内'
        assert r['keep']['full'][0] == 3 and r['keep']['full'][1] == 4
        # 多评估者（K pass）Fleiss κ + bootstrap CI + 两两一致率
        mat = [['full', 'full', 'full'], ['full', 'full', 'part'],
               ['part', 'part', 'part'], ['none', 'none', 'none']]
        fk = fleiss_kappa(mat)
        assert fk is not None and -1.0 <= fk <= 1.0, fk
        fci = bootstrap_kappa_ci(mat, boot=200)
        assert fci and fci[0] <= fk <= fci[1], (fk, fci)
        pa = pairwise_agreement(mat)
        assert len(pa) == 3 and all(0.0 <= v <= 1.0 for v in pa.values()), pa
        assert fleiss_kappa([]) is None and fleiss_kappa([['full']]) is None
        # 边际偏斜：κ 被压低（<0.5），但 AC1/PABAK 仍高——κ 悖论的机器证据
        skew = [['fail', 'fail', 'fail']] * 18 + [['fail', 'fail', 'pass'],
                                                  ['fail', 'pass', 'pass']]
        ms = marginal_skew(skew)
        assert ms['majority'] == 'fail' and ms['majorityShare'] == 0.95, ms
        assert ms['kappa'] is not None and ms['kappa'] < 0.5, ms
        assert ms['ac1'] is not None and ms['ac1'] > 0.9, ms
        assert 0.0 <= ms['pabak'] <= 1.0, ms
        assert abs(gwet_ac1(mat) - 0.7526) < 0.01, gwet_ac1(mat)
        print(f"[confidence] self-test PASS（P_o={r['po']:.3f} κ={r['kappa']:.3f} "
              f"point={r['point']:.1%} CI=[{r['ci'][0]:.1%},{r['ci'][1]:.1%}] "
              f"· Fleiss κ={fk:.3f}）")


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument('--a', help='run A fp.jsonl')
    ap.add_argument('--b', help='run B fp.jsonl')
    ap.add_argument('--status', default='full')
    ap.add_argument('--boot', type=int, default=2000)
    ap.add_argument('--out', default='confidence-report.json')
    ap.add_argument('--self-test', action='store_true', help='合成数据全链路自验证')
    a = ap.parse_args()
    if a.self_test:
        self_test()
        return
    if not (a.a and a.b):
        print('需要 --a 与 --b（或 --self-test）', file=sys.stderr)
        sys.exit(2)
    A, B = load(a.a), load(a.b)
    r = report(A, B, a.status, a.boot)
    print(f"[confidence] A={len(A)} B={len(B)} 匹配={r['matched']} "
          f"P_o={r['po']:.3f} P_e={r['pe']:.3f} κ={r['kappa']:.3f}")
    print('[confidence] 翻转矩阵（A→B）:')
    for (x, y), c in r['flips'].most_common(12):
        print(f"  {x:15s}→{y:15s} ×{c}{'' if x == y else '  ←漂移'}")
    print('[confidence] 分状态保持率:',
          {s: f'{c}/{t}={c / t:.0%}' for s, (c, t) in r['keep'].items()})
    print(f"[confidence] B 的 {a.status} 率点估计={r['point']:.1%}，"
          f"95% CI=[{r['ci'][0]:.1%}, {r['ci'][1]:.1%}]")
    json.dump({'A': a.a, 'B': a.b, 'matched': r['matched'], 'po': r['po'], 'pe': r['pe'],
               'kappa': r['kappa'],
               'flips': {f'{x}->{y}': c for (x, y), c in r['flips'].items()},
               'statusRate': {a.status: {'point': r['point'], 'ci95': list(r['ci'])}},
               'itemConfidenceRule': 'agree=0.95 / disagree=0.50(仲裁后 0.85) / single=P_o'},
              open(a.out, 'w', encoding='utf-8'), ensure_ascii=False, indent=1)
    print(f'[confidence] 报告写出 {a.out}')


if __name__ == '__main__':
    main()
