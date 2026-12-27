#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""跨轮共同核心映射（common-core crosswalk · as-measured 与 common-denominator 双口径）。

问题：两轮评估的分母构成可能不同（新增/消失条目、一个条目拆成多条、多条合并成一条）。
直接比较 as-measured 指标，会把「分母构成变化」误读成「功能迁移进退」。本脚本把两轮
功能点/埋点映射到共同核心（component），同时发布：

  - as-measured：各轮按自身分母计算的指标（原始口径，保留）；
  - common-core：只保留两轮都存在的语义单元，按 component 等权；拆分/合并用 1/m、1/n
    权重，避免「拆成两条就把权重翻倍」；
  - 映射覆盖率：old/new 条目覆盖 + component 覆盖 + 弱映射质量；
  - 未映射质量：old-only/new-only 的状态分布、加权质量与偏差方向（不静默丢弃）；
  - 逐边映射证据与弱映射清单（ID 不再单独成边）；
  - 自检：权重守恒、桶守恒、确定性摘要。

映射优先级（v2，内容寻址）：
  ① featureKey 精确  ＞ ② 稳定 ID + 内容证据 ＞ ③ census 符号指纹 + 内容证据
  ＞ ④ 同文件行区间 IoU ≥ 0.25 ＞ ⑤ 模块 + 归一化标题（精确或模糊，下界）
  - ID 只是位置标签：仅当标题/符号/锚至少一项内容证据成立时才可成边，否则进 weakMappings；
  - 符号也只是代码锚：同符号但内容证据不足时同样降级为弱映射；
  - 本脚本不生成新证据，只重排既有定位锚。

用法：
  common_core_crosswalk.py --old old/fp.final.jsonl --new new/fp.final.jsonl \\
      --kind fp --out crosswalk.json [--symbols symbols.stable.jsonl] \\
      [--weight-mode loose|strict] [--exclude-platform] [--min-title 0.9]
  common_core_crosswalk.py --self-test
"""
import argparse
import difflib
import json
import os
import re
import sys
from collections import Counter, defaultdict

import measurement_lock as ML

ANCHOR_RE = re.compile(r'([A-Za-z0-9_./@\-]+\.(?:[A-Za-z0-9]{1,8})):L?(\d+)(?:\s*-\s*L?(\d+))?')
FIELD = {'fp': 'status', 'trk': 'status'}
EVIDENCE_FIELD = {'fp': 'sourceEvidence', 'trk': 'source'}
WEIGHTS = {
    'fp': {
        'loose': {'full': 1.0, 'part': 0.5, 'none': 0.0,
                  'none-platform': 0.0, 'none-dissolved': 0.0},
        'strict': {'full': 1.0, 'part': 0.0, 'none': 0.0,
                   'none-platform': 0.0, 'none-dissolved': 0.0},
    },
    'trk': {
        'loose': {'ok': 1.0, 'part': 0.5, 'miss': 0.0},
        'strict': {'ok': 1.0, 'part': 0.0, 'miss': 0.0},
    },
}
PLATFORM = ('none-platform', 'none-dissolved')
METHOD_ORDER = ('featureKey', 'id', 'symbol', 'anchor', 'title')


def die(msg):
    print(f'[crosswalk] FAIL {msg}', file=sys.stderr)
    sys.exit(2)


def log(msg):
    print(f'[crosswalk] {msg}', file=sys.stderr)


def norm_title(t):
    t = (t or '').lower()
    t = re.sub(r'[\s/|()（）\[\]{}<>「」『』：:，,、·—\-_=+*#]+', '', t)
    return re.sub(r'[^\w\u4e00-\u9fff]+', '', t)


def title_sim(a, b):
    ta = norm_title(a.get('title') or a.get('name'))
    tb = norm_title(b.get('title') or b.get('name'))
    if not ta or not tb:
        return 0.0
    return difflib.SequenceMatcher(None, ta, tb).ratio()


def anchors(row, kind):
    text = row.get(EVIDENCE_FIELD[kind]) or row.get('sourceEvidence') or row.get('source') or ''
    out = []
    for m in ANCHOR_RE.finditer(str(text)):
        lo = int(m.group(2))
        hi = int(m.group(3) or lo)
        if hi < lo:
            lo, hi = hi, lo
        out.append((m.group(1), lo, hi))
    return out


def load_symbols(path):
    """symbols.stable.jsonl → {path: [(line, symbolId), …]}（升序）。

    census 产物首行是 meta 头（fingerprint/outputDigest/symbolCount），没有 id；
    这里必须跳过 meta，而不是套用要求 id 的通用 loader。
    """
    if not path:
        return None
    if not os.path.exists(path):
        die(f'符号表不存在: {path}')
    by_path = defaultdict(list)
    n_meta = 0
    n_rows = 0
    for ln, line in enumerate(open(path, encoding='utf-8'), 1):
        line = line.strip()
        if not line or line.startswith('#'):
            continue
        try:
            r = json.loads(line)
        except json.JSONDecodeError as e:
            die(f'符号表第 {ln} 行解析失败: {e}')
        if not isinstance(r, dict):
            die(f'符号表第 {ln} 行不是对象')
        if 'id' not in r and ('path' not in r or 'symbol' not in r):
            n_meta += 1
            continue
        n_rows += 1
        if r.get('path') and isinstance(r.get('line'), int):
            by_path[r['path']].append((r['line'], r.get('id') or r.get('symbol')))
    if not by_path:
        die(f'符号表没有可用符号行: {path}（meta 头 {n_meta} 行，数据行 {n_rows} 行）')
    for p in by_path:
        by_path[p].sort()
    log(f'符号表 {path}: 数据行 {n_rows}，meta 头 {n_meta}，文件 {len(by_path)}')
    return dict(by_path)


def symbol_of(row, kind, symbols):
    if row.get('symbolId'):
        return row['symbolId']
    if not symbols:
        return None
    for path, lo, _ in anchors(row, kind):
        candidates = [s for s in symbols.get(path, []) if s[0] <= lo]
        if candidates:
            return candidates[-1][1]
    return None


def anchor_iou(a, b, kind):
    best = 0.0
    for pa, lo1, hi1 in anchors(a, kind):
        for pb, lo2, hi2 in anchors(b, kind):
            if pa != pb:
                continue
            inter = max(0, min(hi1, hi2) - max(lo1, lo2) + 1)
            union = max(hi1, hi2) - min(lo1, lo2) + 1
            if union > 0:
                best = max(best, inter / union)
    return best


def content_evidence(a, b, kind, symbols=None):
    """映射的内容证据：标题相似度 / 符号一致 / 锚重叠 / 同模块。"""
    sa, sb = symbol_of(a, kind, symbols), symbol_of(b, kind, symbols)
    return {
        'titleSim': round(title_sim(a, b), 4),
        'symbolMatch': bool(sa and sb and sa == sb),
        'anchorIoU': round(anchor_iou(a, b, kind), 4),
        'sameModule': ((a.get('module') or a.get('group') or '') ==
                       (b.get('module') or b.get('group') or '')),
    }


def _edge_allowed(method, ev):
    """不同映射方法要求的最低内容证据；ID/符号不能单独成边。"""
    if method == 'featureKey':
        return True
    if method == 'anchor':
        return ev['anchorIoU'] >= 0.25
    if method == 'id':
        return ev['symbolMatch'] or ev['anchorIoU'] >= 0.25 or ev['titleSim'] >= 0.85
    if method == 'symbol':
        return ev['titleSim'] >= 0.5 or ev['anchorIoU'] >= 0.2
    if method == 'title':
        return True
    return False


def _edge_score(method, ev, ratio=1.0):
    if method == 'featureKey':
        return 1.0
    if method == 'id':
        return 0.95
    if method == 'symbol':
        return 0.9
    if method == 'anchor':
        return 0.85 + 0.1 * ev['anchorIoU']
    return max(0.0, min(1.0, ratio))


class DSU:
    def __init__(self):
        self.p = {}

    def add(self, x):
        self.p.setdefault(x, x)

    def find(self, x):
        while self.p[x] != x:
            self.p[x] = self.p[self.p[x]]
            x = self.p[x]
        return x

    def union(self, a, b):
        ra, rb = self.find(a), self.find(b)
        if ra != rb:
            self.p[rb] = ra


def _indexes(rows, kind, symbols):
    by_id = {}
    by_symbol = defaultdict(list)
    by_title = defaultdict(list)
    by_path = defaultdict(list)
    by_feature = defaultdict(list)
    for r in rows:
        by_id[r['id']] = r
        s = symbol_of(r, kind, symbols)
        if s:
            by_symbol[s].append(r)
        key = (r.get('module') or '', norm_title(r.get('title') or r.get('name')))
        by_title[key].append(r)
        fk = r.get('featureKey')
        if fk:
            by_feature[fk].append(r)
        for p, lo, hi in anchors(r, kind):
            by_path[p].append((lo, hi, r))
    return by_id, by_symbol, by_title, by_path, by_feature


def crosswalk(old_rows, new_rows, kind='fp', symbols=None, weight_mode='loose',
              exclude_platform=False, min_title=0.9, threshold=0.8):
    if kind not in FIELD:
        die(f'kind 仅支持 fp|trk（当前 {kind!r}）')
    if weight_mode not in ('loose', 'strict'):
        die(f'weight-mode 仅支持 loose|strict（当前 {weight_mode!r}）')
    wmap = WEIGHTS[kind][weight_mode]
    for label, rows in (('old', old_rows), ('new', new_rows)):
        for r in rows:
            v = r.get(FIELD[kind])
            if v not in wmap:
                die(f'{label} {r["id"]} 未知状态 {v!r} ∈ {list(wmap)}')

    def keep(r):
        return not (exclude_platform and r.get(FIELD[kind]) in PLATFORM)
    old_all, new_all = list(old_rows), list(new_rows)
    old = [r for r in old_all if keep(r)]
    new = [r for r in new_all if keep(r)]
    excluded = {'old': len(old_all) - len(old), 'new': len(new_all) - len(new)}

    oi = _indexes(old, kind, symbols)
    ni = _indexes(new, kind, symbols)
    dsu = DSU()
    for r in old:
        dsu.add(('old', r['id']))
    for r in new:
        dsu.add(('new', r['id']))
    methods = Counter()
    edges = []
    weak = {}

    for r in old:
        picked = {}

        def note_weak(n, method, ev, reason):
            key = (r['id'], n['id'], method)
            weak[key] = {
                'old': r['id'], 'new': n['id'], 'method': method, 'reason': reason,
                'oldTitle': r.get('title') or r.get('name'),
                'newTitle': n.get('title') or n.get('name'),
                'titleSim': ev['titleSim'], 'symbolMatch': ev['symbolMatch'],
                'anchorIoU': ev['anchorIoU'], 'sameModule': ev['sameModule'],
                'score': round(_edge_score(method, ev), 4),
                'contentVerified': False,
            }

        def add_edge(n, method, score, ev):
            if score < threshold and method == 'title':
                return
            if n['id'] not in picked or score > picked[n['id']][0]:
                picked[n['id']] = (score, method, ev)

        def consider(n, method, ratio=1.0):
            ev = content_evidence(r, n, kind, symbols)
            if not _edge_allowed(method, ev):
                note_weak(n, method, ev, f'{method}-without-content-evidence')
                return
            add_edge(n, method, _edge_score(method, ev, ratio), ev)

        # ① featureKey 精确（内容寻址身份）
        fk = r.get('featureKey')
        if fk:
            for n in ni[4].get(fk, []):
                consider(n, 'featureKey')
        # ② 稳定 id（必须有内容证据，ID 本身不成边）
        if r['id'] in ni[0]:
            consider(ni[0][r['id']], 'id')
        # ③ census 符号指纹（必须有内容相似度）
        s = symbol_of(r, kind, symbols)
        if s:
            for n in ni[1].get(s, []):
                consider(n, 'symbol')
        # ④ 同文件行区间重叠
        for pa, lo, hi in anchors(r, kind):
            for lo2, hi2, n in ni[3].get(pa, []):
                inter = max(0, min(hi, hi2) - max(lo, lo2) + 1)
                union = max(hi, hi2) - min(lo, lo2) + 1
                if union and inter / union >= 0.25:
                    consider(n, 'anchor')
        # ⑤ 同模块 + 归一化标题（精确优先，模糊兜底）
        nt = norm_title(r.get('title') or r.get('name'))
        for n in ni[2].get((r.get('module') or '', nt), []):
            consider(n, 'title', 1.0)
        if not picked:
            for n in new:
                if (n.get('module') or '') != (r.get('module') or ''):
                    continue
                ratio = difflib.SequenceMatcher(
                    None, nt, norm_title(n.get('title') or n.get('name'))).ratio()
                if ratio >= min_title:
                    consider(n, 'title', ratio)

        for nid, (score, method, ev) in picked.items():
            dsu.union(('old', r['id']), ('new', nid))
            methods[method] += 1
            edges.append({
                'old': r['id'], 'new': nid, 'method': method,
                'score': round(score, 4), 'contentVerified': True, **ev,
                'oldTitle': r.get('title') or r.get('name'),
                'newTitle': ni[0][nid].get('title') or ni[0][nid].get('name'),
            })

    comps = defaultdict(lambda: {'old': [], 'new': []})
    for r in old:
        comps[dsu.find(('old', r['id']))]['old'].append(r)
    for r in new:
        comps[dsu.find(('new', r['id']))]['new'].append(r)
    ordered = sorted(comps.values(),
                     key=lambda c: (min([r['id'] for r in c['old']] or ['~']),
                                    min([r['id'] for r in c['new']] or ['~'])))
    for idx, c in enumerate(ordered, 1):
        c['componentId'] = f'C{idx:04d}'
        c['kind'] = ('1:1' if len(c['old']) == 1 and len(c['new']) == 1 else
                     '1:n' if len(c['old']) == 1 else
                     'n:1' if len(c['new']) == 1 else 'n:m' if c['old'] and c['new'] else
                     'old-only' if c['old'] else 'new-only')
        c['oldWeight'] = 1.0 / len(c['old']) if c['old'] else 0.0
        c['newWeight'] = 1.0 / len(c['new']) if c['new'] else 0.0
        c['mapped'] = bool(c['old'] and c['new'])

    def metric(rows):
        w = [wmap[r[FIELD[kind]]] for r in rows]
        return {'denominator': len(rows), 'numerator': round(sum(w), 5),
                'rate': round(sum(w) / len(w), 5) if w else None}

    old_as, new_as = metric(old), metric(new)
    mapped = [c for c in ordered if c['mapped']]
    old_only = [c for c in ordered if c['old'] and not c['new']]
    new_only = [c for c in ordered if c['new'] and not c['old']]

    comp_rows = []
    old_contrib, new_contrib = [], []
    improved = regressed = unchanged = 0
    for c in mapped:
        old_mean = sum(wmap[r[FIELD[kind]]] for r in c['old']) / len(c['old'])
        new_mean = sum(wmap[r[FIELD[kind]]] for r in c['new']) / len(c['new'])
        old_contrib.append(old_mean)
        new_contrib.append(new_mean)
        delta = new_mean - old_mean
        if delta > 1e-9:
            improved += 1
        elif delta < -1e-9:
            regressed += 1
        else:
            unchanged += 1
        comp_rows.append({
            'componentId': c['componentId'], 'mapping': c['kind'],
            'old': [r['id'] for r in c['old']], 'new': [r['id'] for r in c['new']],
            'oldMean': round(old_mean, 5), 'newMean': round(new_mean, 5),
            'delta': round(delta, 5),
            'oldWeight': round(c['oldWeight'], 5), 'newWeight': round(c['newWeight'], 5),
        })
    n_comp = len(mapped)
    common_old = sum(old_contrib) / n_comp if n_comp else None
    common_new = sum(new_contrib) / n_comp if n_comp else None

    # 弱映射敏感性：剔除任一 old 项落在弱映射上的 component，重算 common-core Δ。
    # 结论方向（符号）在含弱/仅强映射两套口径下是否一致，是 common-core 可信度的一部分。
    weak_old_all = {w['old'] for w in weak.values()}
    strong_comps = [c for c in mapped
                    if not any(r['id'] in weak_old_all for r in c['old'])]
    if strong_comps:
        s_old = sum(sum(wmap[r[FIELD[kind]]] for r in c['old']) / len(c['old'])
                    for c in strong_comps) / len(strong_comps)
        s_new = sum(sum(wmap[r[FIELD[kind]]] for r in c['new']) / len(c['new'])
                    for c in strong_comps) / len(strong_comps)
        strong_delta = round(s_new - s_old, 5)
    else:
        strong_delta = None

    mapped_old_items = sum(len(c['old']) for c in mapped)
    mapped_new_items = sum(len(c['new']) for c in mapped)
    strong_old = {e['old'] for e in edges}
    weak_old = {w['old'] for w in weak.values()} - strong_old
    weak_mass = len(weak_old) / len(old) if old else None
    coverage = {
        'oldItemsMapped': mapped_old_items, 'oldItems': len(old),
        'newItemsMapped': mapped_new_items, 'newItems': len(new),
        'oldItemCoverage': round(mapped_old_items / len(old), 5) if old else None,
        'newItemCoverage': round(mapped_new_items / len(new), 5) if new else None,
        'componentCoverage': round(n_comp / len(ordered), 5) if ordered else None,
        'mappedComponents': n_comp, 'oldOnlyComponents': len(old_only),
        'newOnlyComponents': len(new_only), 'totalComponents': len(ordered),
        'weakOldItems': len(weak_old),
        'weakMappingMass': round(weak_mass, 5) if weak_mass is not None else None,
        'methodCounts': {m: methods.get(m, 0) for m in METHOD_ORDER},
    }

    def unmapped_quality(comps, side):
        rows = [r for c in comps for r in c[side]]
        w = [wmap[r[FIELD[kind]]] for r in rows]
        total_num = old_as['numerator'] if side == 'old' else new_as['numerator']
        return {
            'count': len(rows),
            'statusDistribution': dict(Counter(r[FIELD[kind]] for r in rows)),
            'weightedMass': round(sum(w) / total_num, 5) if total_num else None,
            'meanWeight': round(sum(w) / len(w), 5) if w else None,
            'items': [{'id': r['id'], 'title': r.get('title') or r.get('name'),
                       'module': r.get('module') or r.get('group'),
                       'status': r[FIELD[kind]]} for r in rows[:20]],
        }

    old_uq = unmapped_quality(old_only, 'old')
    new_uq = unmapped_quality(new_only, 'new')
    min_cov = min([x for x in (coverage['oldItemCoverage'], coverage['newItemCoverage'],
                               coverage['componentCoverage'])
                   if x is not None] or [0.0])
    max_mass = max([x for x in (old_uq['weightedMass'], new_uq['weightedMass'])
                    if x is not None] or [0.0])
    weak_mass_v = weak_mass or 0.0
    quality = ('LOW' if min_cov < 0.8 or max_mass > 0.2 or weak_mass_v > 0.2 else
               'MEDIUM' if min_cov < 0.95 or max_mass > 0.05 or weak_mass_v > 0.05 else 'HIGH')
    as_delta = (round(new_as['rate'] - old_as['rate'], 5)
                if old_as['rate'] is not None and new_as['rate'] is not None else None)
    cc_delta = round(common_new - common_old, 5) if n_comp else None

    split_weights = [{'componentId': c['componentId'], 'mapping': c['kind'],
                      'old': [r['id'] for r in c['old']],
                      'new': [r['id'] for r in c['new']],
                      'oldWeight': round(c['oldWeight'], 5),
                      'newWeight': round(c['newWeight'], 5)}
                     for c in mapped if len(c['old']) != 1 or len(c['new']) != 1]

    report = {
        'contractVersion': ML.CONTRACT_VERSION,
        'formulaVersion': ML.FORMULA_VERSION,
        'kind': kind,
        'options': {'weightMode': weight_mode, 'excludePlatform': exclude_platform,
                    'minTitle': min_title, 'threshold': threshold,
                    'symbols': bool(symbols), 'mappingVersion': 'cw-2',
                    'idRequiresContent': True},
        'old': {'count': len(old), 'asMeasured': old_as, 'excluded': excluded['old']},
        'new': {'count': len(new), 'asMeasured': new_as, 'excluded': excluded['new']},
        'mapping': {'coverage': coverage, 'splitWeights': split_weights,
                    'edges': sorted(edges, key=lambda e: (e['old'], e['new'], e['method'])),
                    'weakMappings': sorted(weak.values(),
                                           key=lambda e: (e['old'], e['new'], e['method'])),
                    'unmapped': {'old': old_uq, 'new': new_uq}},
        'commonCore': {
            'denominator': n_comp,
            'old': {'rate': round(common_old, 5) if common_old is not None else None},
            'new': {'rate': round(common_new, 5) if common_new is not None else None},
            'delta': cc_delta,
            'improved': improved, 'regressed': regressed, 'unchanged': unchanged,
            'components': comp_rows,
            'rule': 'component 等权；拆分用 oldWeight=1/m / newWeight=1/n，合并同理；'
                    '只保留两轮都存在的 component',
        },
        'comparability': {
            'asMeasuredDelta': as_delta,
            'commonCoreDelta': cc_delta,
            'deltaGap': round(as_delta - cc_delta, 5)
            if as_delta is not None and cc_delta is not None else None,
            'coverageLabel': quality,
            'commonCoreShare': round(min([x for x in (coverage['oldItemCoverage'],
                                                     coverage['newItemCoverage'])
                                         if x is not None] or [0.0]), 5),
            'sensitivity': {
                'withWeak': {'delta': cc_delta, 'components': n_comp},
                'strongOnly': {'delta': strong_delta, 'components': len(strong_comps)},
                'signStable': (None if cc_delta is None or strong_delta is None
                               else (cc_delta == 0 and strong_delta == 0)
                               or (cc_delta * strong_delta > 0)),
                'rule': '含弱映射与仅强映射两套 common-core Δ 必须同向才可称稳健；'
                        '异向时只披露、不据此下结论',
            },
            'minItemCoverage': round(min([x for x in (coverage['oldItemCoverage'],
                                                      coverage['newItemCoverage'])
                                          if x is not None] or [0.0]), 5),
            'componentCoverage': coverage['componentCoverage'],
            'maxUnmappedMass': round(max_mass, 5),
            'weakMappingMass': coverage['weakMappingMass'],
            'disclosure': ('as-measured 与 common-core 必须并列发布；coverage 低、'
                           'component 覆盖不足或未映射/弱映射质量高时，common-core 只作参考，'
                           '不得用其替代 as-measured 主口径'),
        },
    }

    old_weight_sum = sum(c['oldWeight'] * len(c['old']) for c in mapped)
    new_weight_sum = sum(c['newWeight'] * len(c['new']) for c in mapped)
    checks = [
        {'name': 'old-weight-conservation', 'ok': abs(old_weight_sum - n_comp) < 1e-6,
         'detail': f'{old_weight_sum} vs {n_comp}'},
        {'name': 'new-weight-conservation', 'ok': abs(new_weight_sum - n_comp) < 1e-6,
         'detail': f'{new_weight_sum} vs {n_comp}'},
        {'name': 'old-bucket-conservation', 'ok': mapped_old_items + len(
            [r for c in old_only for r in c['old']]) == len(old),
         'detail': f'{mapped_old_items}+{sum(len(c["old"]) for c in old_only)} vs {len(old)}'},
        {'name': 'new-bucket-conservation', 'ok': mapped_new_items + len(
            [r for c in new_only for r in c['new']]) == len(new),
         'detail': f'{mapped_new_items}+{sum(len(c["new"]) for c in new_only)} vs {len(new)}'},
        {'name': 'common-core-nonempty', 'ok': n_comp > 0, 'detail': f'{n_comp}'},
        {'name': 'weak-mapping-disclosed', 'ok': True,
         'detail': f'{len(weak)} 条弱映射候选，{len(weak_old)} 个旧条目无强边（不静默当成映射）'},
    ]
    core = {k: v for k, v in report.items() if k != 'selfCheck'}
    report['selfCheck'] = {'ok': all(c['ok'] for c in checks), 'checks': checks,
                           'digest': ML.sha256_obj(core),
                           'reproducible': '排序迭代 + 固定阈值；同输入重跑应同 digest'}
    return report


def _self_test():
    old = [
        {'id': 'FP-O-01', 'module': 'M', 'title': '返回', 'status': 'full', 'symbolId': 'S1'},
        {'id': 'FP-O-02', 'module': 'M', 'title': '搜索', 'status': 'full', 'symbolId': 'S2'},
        {'id': 'FP-O-03', 'module': 'M', 'title': '分享', 'status': 'part', 'symbolId': 'S3'},
        {'id': 'FP-O-04', 'module': 'M', 'title': '旧入口', 'status': 'none', 'symbolId': 'S4'},
        {'id': 'FP-O-05', 'module': 'N', 'title': '设置', 'status': 'full', 'symbolId': 'S5'},
    ]
    new = [
        {'id': 'FP-N-01', 'module': 'M', 'title': '返回', 'status': 'full', 'symbolId': 'S1'},
        {'id': 'FP-N-02', 'module': 'M', 'title': '搜索', 'status': 'full', 'symbolId': 'S2'},
        {'id': 'FP-N-02b', 'module': 'M', 'title': '搜索（子能力）', 'status': 'part',
         'symbolId': 'S2'},
        {'id': 'FP-N-03', 'module': 'M', 'title': '分享', 'status': 'part', 'symbolId': 'S3'},
        {'id': 'FP-N-05', 'module': 'N', 'title': '设置', 'status': 'full', 'symbolId': 'S5'},
        {'id': 'FP-N-06', 'module': 'N', 'title': '新入口', 'status': 'full', 'symbolId': 'S6'},
    ]
    r = crosswalk(old, new, kind='fp', weight_mode='loose')
    assert r['mapping']['coverage']['mappedComponents'] == 4, r['mapping']['coverage']
    assert r['mapping']['coverage']['oldItemsMapped'] == 4
    assert r['mapping']['coverage']['newItemsMapped'] == 5
    assert r['mapping']['coverage']['oldOnlyComponents'] == 1
    assert r['mapping']['coverage']['newOnlyComponents'] == 1
    assert len(r['mapping']['splitWeights']) == 1
    sw = r['mapping']['splitWeights'][0]
    assert sw['mapping'] == '1:n' and sw['oldWeight'] == 1.0 and sw['newWeight'] == 0.5
    assert r['commonCore']['denominator'] == 4
    assert abs(r['commonCore']['old']['rate'] - 0.875) < 1e-9, r['commonCore']['old']
    assert abs(r['commonCore']['new']['rate'] - 0.8125) < 1e-9, r['commonCore']['new']
    assert r['comparability']['asMeasuredDelta'] > 0 > r['comparability']['commonCoreDelta']
    assert r['comparability']['deltaGap'] > 0
    assert r['selfCheck']['ok']
    assert any(e['method'] == 'symbol' and e['contentVerified'] for e in r['mapping']['edges'])
    # 严格口径：part 不计分
    rs = crosswalk(old, new, kind='fp', weight_mode='strict')
    assert rs['commonCore']['old']['rate'] == round(3 / 4, 5)
    # 排除平台口径不缩未映射披露
    rp = crosswalk(old, new, kind='fp', exclude_platform=True)
    assert rp['old']['excluded'] == 0
    # 确定性
    r2 = crosswalk(old, new, kind='fp', weight_mode='loose')
    assert r2['selfCheck']['digest'] == r['selfCheck']['digest']
    # TRK 同机制
    trk_old = [{'id': 'T1', 'name': 'a', 'group': 'g', 'status': 'ok', 'symbolId': 'X1'},
               {'id': 'T2', 'name': 'b', 'group': 'g', 'status': 'part', 'symbolId': 'X2'}]
    trk_new = [{'id': 'T1', 'name': 'a', 'group': 'g', 'status': 'ok', 'symbolId': 'X1'},
               {'id': 'T2', 'name': 'b', 'group': 'g', 'status': 'miss', 'symbolId': 'X2'}]
    rt = crosswalk(trk_old, trk_new, kind='trk')
    assert rt['commonCore']['delta'] < 0 and rt['selfCheck']['ok']
    # 低覆盖 → LOW 披露
    rl = crosswalk(old[:1], new[-1:], kind='fp')
    assert rl['comparability']['coverageLabel'] == 'LOW'

    # ID 复用但内容不同：不得成边，必须进 weakMappings
    oid = [{'id': 'FP-X-01', 'module': 'M', 'title': '甲功能', 'status': 'full',
            'symbolId': 'SA', 'sourceEvidence': 'src/a.ts:1'}]
    nid = [{'id': 'FP-X-01', 'module': 'M', 'title': '乙功能', 'status': 'none',
            'symbolId': 'SB', 'sourceEvidence': 'src/b.ts:1'}]
    rx = crosswalk(oid, nid, kind='fp')
    assert rx['mapping']['coverage']['mappedComponents'] == 0, rx['mapping']['coverage']
    assert rx['mapping']['coverage']['weakMappingMass'] == 1.0, rx['mapping']['coverage']
    assert rx['mapping']['weakMappings'], rx['mapping']['weakMappings']
    assert not rx['selfCheck']['ok'], '零共同核心必须判自检失败'

    # 同内容换 ID：featureKey 优先成边，ID 不参与
    ok_old = [{'id': 'FP-Y-01', 'module': 'M', 'title': '设置页', 'status': 'full',
               'symbolId': 'S1', 'featureKey': 'K1'}]
    ok_new = [{'id': 'FP-Z-99', 'module': 'M', 'title': '设置页', 'status': 'full',
               'symbolId': 'S1', 'featureKey': 'K1'}]
    ry = crosswalk(ok_old, ok_new, kind='fp')
    assert ry['mapping']['coverage']['mappedComponents'] == 1
    assert ry['mapping']['coverage']['methodCounts'].get('featureKey') == 1
    # methodCounts 键集稳定（含 0 值），便于下游消费者与文档契约对齐
    assert set(ry['mapping']['coverage']['methodCounts']) == set(METHOD_ORDER)

    # component 覆盖不足不能因为 item 覆盖高就标 MEDIUM/HIGH
    old_many = [{'id': f'FP-C-{i}', 'module': 'M', 'title': f'功能{i}', 'status': 'full',
                 'symbolId': f'SC{i}'} for i in range(5)]
    new_many = [{'id': f'FP-D-{i}', 'module': 'M', 'title': f'功能{i}', 'status': 'full',
                 'symbolId': f'SC{i}'} for i in range(5)] + [
        {'id': 'FP-D-9', 'module': 'N', 'title': '全新', 'status': 'full', 'symbolId': 'SC9'}]
    rc = crosswalk(old_many, new_many, kind='fp')
    assert rc['comparability']['coverageLabel'] in ('MEDIUM', 'LOW'), rc['comparability']
    assert rc['comparability']['componentCoverage'] == round(5 / 6, 5)

    # 符号表首行 meta（census 头）应被跳过
    import tempfile
    with tempfile.TemporaryDirectory() as td:
        sp = os.path.join(td, 'symbols.stable.jsonl')
        with open(sp, 'w', encoding='utf-8') as f:
            f.write(json.dumps({'fingerprint': {'files': 1}, 'symbolCount': 1}) + '\n')
            f.write(json.dumps({'id': 'SYM-1', 'symbol': 'foo', 'path': 'src/a.ts',
                                'line': 10}) + '\n')
        syms = load_symbols(sp)
        assert syms == {'src/a.ts': [(10, 'SYM-1')]}, syms
    print('[crosswalk] SELF-TEST PASS（featureKey/符号/锚/标题映射 + ID 必须有内容证据 + '
          '弱映射披露 + 1:n 拆分权重 + 双口径 + component 覆盖纳入分级 + symbols meta 兼容 + '
          '权重与桶守恒 + 确定性）')


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument('--old', help='旧轮 fp/trk JSONL')
    ap.add_argument('--new', help='新轮 fp/trk JSONL')
    ap.add_argument('--kind', default='fp', choices=('fp', 'trk'))
    ap.add_argument('--symbols', help='symbol_census 产物 symbols.stable.jsonl')
    ap.add_argument('--weight-mode', default='loose', choices=('loose', 'strict'))
    ap.add_argument('--exclude-platform', action='store_true')
    ap.add_argument('--min-title', type=float, default=0.9)
    ap.add_argument('--threshold', type=float, default=0.8)
    ap.add_argument('--out', default='crosswalk.json')
    ap.add_argument('--strict', action='store_true', help='自检失败时非零退出')
    ap.add_argument('--self-test', action='store_true')
    a = ap.parse_args()
    if a.self_test:
        _self_test()
        return
    if not (a.old and a.new):
        die('需要 --old 与 --new（或 --self-test）')
    old = ML.load_jsonl(a.old, '旧轮')
    new = ML.load_jsonl(a.new, '新轮')
    r = crosswalk(old, new, kind=a.kind, symbols=load_symbols(a.symbols),
                  weight_mode=a.weight_mode, exclude_platform=a.exclude_platform,
                  min_title=a.min_title, threshold=a.threshold)
    r['old']['path'] = a.old
    r['new']['path'] = a.new
    json.dump(r, open(a.out, 'w', encoding='utf-8'), ensure_ascii=False, indent=1)
    c = r['mapping']['coverage']
    print(f"[crosswalk] {a.kind}: old {r['old']['asMeasured']['rate']} → "
          f"new {r['new']['asMeasured']['rate']}（as-measured）· "
          f"common-core {r['commonCore']['old']['rate']} → {r['commonCore']['new']['rate']} "
          f"(n={r['commonCore']['denominator']}) · coverage "
          f"old {c['oldItemCoverage']} / new {c['newItemCoverage']} / comp {c['componentCoverage']} "
          f"/ weak {c['weakMappingMass']} → {r['comparability']['coverageLabel']}")
    print(f"[crosswalk] 输出 {a.out} · 自检 {'PASS' if r['selfCheck']['ok'] else 'FAIL'}")
    if a.strict and not r['selfCheck']['ok']:
        sys.exit(2)


if __name__ == '__main__':
    main()
