#!/usr/bin/env python3
"""DOM 一致性指标（结构层的树通道；methodology §3.2 同法测量的树可比形态）。

用法：dom_metrics.py --config eval-config.json

输入：outputRoot/{source,target}/<state>.dom.json（统一冻结 schema，
      由 dom_adapter.py 从 uiautomator XML / 运行时树归一产出——
      适配对齐层保证组件类型/数量/参数可比公平性）
输出：outputRoot/metrics/dom-metrics.json

指标口径（两端同为统一 schema 后比较；能力不对齐的指标 N/A + 披露）：
  nodeCountRatio  = min/max 节点数比（规模等价）
  roleParity      = 逐语义角色（text/image/scrollable/container）计数相似度均值；比较前两端
                    先经 dom_adapter 语义归一（透明包装折叠、叶子像素推断、OCR 文本回填），
                    引擎节点粒度/标注差异不计入结构差异
  depthProfileF1  = 深度分布直方图 F1（层级结构等价）
  textDomF1       = 文本节点多重集 F1（双端树文本齐备）；一端文本来自截图 OCR 回填
                    （capabilities.text='ocr'）时改用字符 bigram 多重集 F1（OCR 的断句/合并
                    粒度与树不同，逐串精确匹配会把 OCR 粒度算成差异），行内 textDomMode 披露；
                    双端都无文本 → N/A
  boundsMatchRatio = 同角色节点贪心 IoU 达标配对数 / 源节点数（boundsIoUMean 为兼容字段）
  matchedIoUMean  = 成功配对节点的真实 IoU 均值，无配对时 N/A
  domComposite    = nodeCountRatio/roleParity/depthProfileF1/布局匹配率加权，文本单列

树仅覆盖窗口内可见节点；滚动内容一致性仍由状态矩阵（滚动检查点状态）承担。
"""
import argparse
import json
import os
import sys
from collections import Counter
from decimal import Decimal

import eval_lib as L

WEIGHTS = {'nodeCountRatio': 0.2, 'roleParity': 0.3, 'depthProfileF1': 0.2,
           'boundsIoUMean': 0.3}
DA_SEMANTIC = ('text', 'image', 'scrollable', 'container')


def node_count_ratio(a, b):
    if not a or not b:
        return 0.0
    return round(min(len(a), len(b)) / max(len(a), len(b)), 5)


def role_parity(a, b):
    ca, cb = Counter(n['role'] for n in a), Counter(n['role'] for n in b)
    roles = sorted(set(ca) | set(cb))
    if not roles:
        return 0.0
    sims = []
    for r in roles:
        x, y = ca.get(r, 0), cb.get(r, 0)
        sims.append(1.0 if x == y == 0 else 1 - abs(x - y) / (x + y))
    return round(sum(sims) / len(roles), 5)


def depth_profile_f1(a, b):
    da = [n['depth'] for n in a]
    db = [n['depth'] for n in b]
    return round(L.multiset_f1(da, db), 5) if da and db else 0.0


def _box(bounds):
    # Normalized coordinates are decimal values. Binary endpoints can inflate
    # identical-box IoU above 1 or move an exact match below the criterion.
    return tuple(Decimal(str(x)) for x in bounds)


def _overlap(box_a, box_b):
    ax, ay, aw, ah = box_a
    bx, by, bw, bh = box_b
    x1, y1 = max(ax, bx), max(ay, by)
    x2, y2 = min(ax + aw, bx + bw), min(ay + ah, by + bh)
    inter = max(0, x2 - x1) * max(0, y2 - y1)
    union = aw * ah + bw * bh - inter
    return inter / union if union > 0 else Decimal(0)


def iou(box_a, box_b):
    return float(_overlap(_box(box_a), _box(box_b)))


def bounds_metrics(a, b, min_iou=0.3):
    """Keep the reference denominator even when the target lacks an entire role."""
    by_role_a, by_role_b = {}, {}
    for n in a:
        by_role_a.setdefault(n['role'], []).append(_box(n['bounds']))
    for n in b:
        by_role_b.setdefault(n['role'], []).append(_box(n['bounds']))
    threshold = Decimal(str(min_iou))
    matched, total_iou = 0, Decimal(0)
    misses = {}
    for role, boxes_a in by_role_a.items():
        count = 0
        boxes_b = list(by_role_b.get(role, []))
        for ba in boxes_a:
            if not boxes_b:
                break
            j, overlap = max(enumerate(_overlap(ba, bb) for bb in boxes_b), key=lambda p: p[1])
            if overlap >= threshold:
                count += 1
                total_iou += overlap
                boxes_b.pop(j)
        matched += count
        if count < len(boxes_a):
            misses[role] = len(boxes_a)-count
    ratio = matched / len(a) if a else None
    return dict(boundsMatchRatio=ratio, matchedIoUMean=float(total_iou / matched) if matched else None,
                boundsIoUMean=round(ratio, 5) if a else 0.0,
                boundsCoverage=dict(source=len(a), target=len(b), matched=matched,
                                    unmatchedSource=len(a)-matched, unmatchedTarget=len(b)-matched,
                                    minIoU=min_iou, unmatchedSourceByRole=misses))


def bounds_iou_mean(a, b, min_iou=0.3):
    """Compatibility accessor for the original rounded source match ratio."""
    return bounds_metrics(a, b, min_iou)['boundsIoUMean']


def _text_source(tree):
    capability = tree['capabilities'].get('text')
    if capability == 'ocr':
        return 'ocr'
    return tree.get('textSource') or ('tree' if capability else None)


def text_dom_f1(dom_a, dom_b):
    if not (dom_a['capabilities'].get('text') and dom_b['capabilities'].get('text')):
        return None, 'TREE_TEXT_CAPABILITY_MISSING（文本一致性由 OCR 通道承担）'
    ta = [n['text'] for n in dom_a['nodes'] if n.get('text')]
    tb = [n['text'] for n in dom_b['nodes'] if n.get('text')]
    if not ta and not tb:
        return None, 'TREE_NO_TEXT_NODES'
    # 单端零文本节点 = 该端树通道不暴露文本且 OCR 回填未启用/失败（通道能力缺口），
    # 不是「文本全不一致」；记 0 分会把通道缺口冒充为实测差异，按 N/A 留痕
    if not ta or not tb:
        return None, 'TREE_TEXT_NODES_MISSING_ONE_END（%s 端树无文本节点；文本一致性由像素/OCR 通道承担）' % (
            'source' if not ta else 'target')
    if 'ocr' in (_text_source(dom_a), _text_source(dom_b)):
        f1 = L.multiset_f1([g for t in ta for g in L.bigrams(L.norm_text(t))],
                           [g for t in tb for g in L.bigrams(L.norm_text(t))])
        return f1, None
    f1 = L.multiset_f1(ta, tb)
    return f1, None


def compare(dom_a, dom_b):
    a, b = dom_a['nodes'], dom_b['nodes']
    row = {
        'sourceTextAvailable': bool(dom_a['capabilities'].get('text') and any(n.get('text') for n in a)),
        'nodeCountRatio': node_count_ratio(a, b),
        'nodeCount': {'a': len(a), 'b': len(b)},
        'roleParity': role_parity(a, b),
        'roleCounts': {'a': dict(Counter(n['role'] for n in a)),
                       'b': dict(Counter(n['role'] for n in b))},
        'semanticRoles': all(n['role'] in DA_SEMANTIC for n in a + b),
        'textSource': {'a': _text_source(dom_a), 'b': _text_source(dom_b)},
        'normalization': {'a': dom_a.get('normalization'), 'b': dom_b.get('normalization')},
        'depthProfileF1': depth_profile_f1(a, b),
        **bounds_metrics(a, b),
    }
    tf1, na_reason = text_dom_f1(dom_a, dom_b)
    if tf1 is not None:
        row['textDomF1'] = tf1
        row['textDomMode'] = ('char-bigram(ocr)' if 'ocr' in row['textSource'].values() else 'element-multiset')
    else:
        row['textDomNA'] = na_reason
    vals = [row[k] for k in WEIGHTS]
    row['domComposite'] = round(sum(w * v for w, v in zip(WEIGHTS.values(), vals)), 5)
    return row


def compute(cfg_path):
    """Produce the same per-state document for both category and standalone consumers."""
    cfg = L.load_config(cfg_path)
    return _compute(cfg_path, cfg, L.out_dirs(cfg))


def _compute(args_config, cfg, dirs):
    rows, notes = [], []
    # [用户确认口径·不可比不计算] 可计分门（comparability-gate）判 N/A 的状态不参与 DOM 指标计算：
    # 只留 na 行披露（含 gate 原因码），不产出任何计算值，不进 summary 均值（与 pixel_metrics 同口径）。
    gate_rows = {}
    _gate_path = os.path.join(dirs['metrics'], '..', 'receipts', 'comparability-gate.json')
    if not os.path.exists(_gate_path):
        _gate_path = os.path.join(os.path.dirname(os.path.abspath(args_config or '')),
                                  'receipts', 'comparability-gate.json')
    if cfg.get('handoffProtocol'):
        from handoff_evidence import current_gate
        gate_rows = {r['state']: r for r in current_gate(cfg)['rows']}
    elif os.path.exists(_gate_path):
        try:
            with open(_gate_path, encoding='utf-8') as _gf:
                for _gr in (json.load(_gf).get('rows') or []):
                    gate_rows[_gr.get('state')] = _gr
        except Exception:
            gate_rows = {}
    states = L.states_of(cfg, args_config)
    # Only separately gated after-states with trees can add diagnostics.
    # An explicitly planned state already belongs to the original denominator.
    extra = [key for key in gate_rows if key and key.endswith('#after') and key not in states
             and key[:-6] in states and any(os.path.isfile(f'{dirs[e]}/{key}.dom.json')
                                          for e in ('source', 'target'))]
    after_rows = []
    for st in states + extra:
        output = after_rows if st in extra else rows
        pa = f'{dirs["source"]}/{st}.dom.json'
        pb = f'{dirs["target"]}/{st}.dom.json'
        row = {'state': st}
        _gate_v = (gate_rows.get(st) or {}).get('verdict')
        if _gate_v == 'N/A':
            _codes = [x.get('code') for x in ((gate_rows.get(st) or {}).get('reasons') or [])]
            row['na'] = '；'.join(c for c in _codes if c) or 'GATE_NA'
            output.append(row)
            print(f'{st}: NA 不可比（{row["na"]}）——只披露不计算')
            continue
        if not (os.path.exists(pa) and os.path.exists(pb)):
            missing = [e for e, p in (('source', pa), ('target', pb)) if not os.path.exists(p)]
            row['na'] = f'DOM_FREEZE_MISSING:{",".join(missing)}'
            notes.append(f'{st}: DOM 冻结缺失（{",".join(missing)} 端）——'
                         '需采集 runtime 树并经 dom_adapter 归一')
            output.append(row)
            continue
        try:
            spaces = L.screenshot_spaces(cfg, st, dirs)
            left = L.scoring_dom(pa, st, 'source', spaces['source'])
            right = L.scoring_dom(pb, st, 'target', spaces['target'])
            row.update(compare(left, right))
        except (OSError, ValueError, KeyError, TypeError) as exc:
            row.update(na='DOM_CAPTURE_MISMATCH', detail=str(exc))
            output.append(row)
            continue
        output.append(row)
        print(f'{st}: ' + json.dumps(
            {k: v for k, v in row.items() if k not in ('roleCounts', 'nodeCount')},
            ensure_ascii=False)[:200])

    keys = ['nodeCountRatio', 'roleParity', 'depthProfileF1', 'boundsIoUMean',
            'boundsMatchRatio', 'matchedIoUMean', 'textDomF1', 'domComposite']
    summary = {k: L.mean_agg(rows, k, nd=None) for k in keys}
    summary['naNotes'] = notes
    summary['boundsNote'] = ('boundsMatchRatio 为同角色 IoU ≥ 0.3 的源节点匹配率，'
                             'boundsIoUMean 保留该匹配率的兼容值。matchedIoUMean 只对成功配对取均值。')
    summary['channelNote'] = ('树通道与 OCR 通道互补：树给组件类型/数量/参数结构，'
                              'OCR 给文本/样式；树文本能力缺失端由 OCR 回填承担文本口径')
    summary['roleNote'] = ('roleParity 基于 dom_adapter 语义角色（text/image/scrollable/container，'
                           '比较前两端同规则归一）；旧版 dom.json（引擎角色）行内 semanticRoles=false')
    report = {'perState': rows, 'summary': summary}
    if after_rows:
        report['afterStates'] = after_rows
    return report


def run(cfg_path, write=True):
    """Keep the standalone exit-code interface."""
    cfg = L.load_config(cfg_path)
    dirs = L.out_dirs(cfg)
    report = _compute(cfg_path, cfg, dirs)
    rows, summary = report['perState'], report['summary']
    out = f'{dirs["metrics"]}/dom-metrics.json'
    if write:
        with open(out, 'w', encoding='utf-8') as stream:
            json.dump(report, stream, ensure_ascii=False, indent=1, allow_nan=False)
    print(json.dumps({k: v for k, v in summary.items() if k != 'naNotes'},
                     ensure_ascii=False))
    L.warn_stray_metrics(cfg)
    if not any('nodeCountRatio' in r for r in rows):
        have = sum(1 for e in ('source', 'target') for st in L.states_of(cfg, cfg_path)
                   if os.path.exists(f'{dirs[e]}/{st}.dom.json'))
        print('FAIL dom-metrics n=0：%d 个状态无一可比（dom.json 存在 %d 份）；'
              '空均值不是结果，先查 DOM 冻结/归一环节' % (len(rows), have), file=sys.stderr)
        return 2
    return 0




def main():
    ap = argparse.ArgumentParser()
    ap.add_argument('--config', required=True)
    return run(ap.parse_args().config)


if __name__ == '__main__':
    sys.exit(main())
