#!/usr/bin/env python3
"""[x2x-eval] 结构/DOM 类指标脚本（metrics_structural）。

聚合本类既有指标 + 候选指标：
  既有（只读消费 dom_metrics.py 产物）：nodeCountRatio / roleParity /
  depthProfileF1 / boundsMatchRatio / matchedIoUMean / textDomF1 / domComposite 摘要
  （metrics/dom-metrics.json summary）。
  候选（本脚本计算，同级原子指标，逐状态落 candidates.perState）：
    - nodeMatch P/R  同角色贪心 IoU 配对 → sourceRecall（缺节点）/
                      targetPrecision（多渲染）双向 + 角色明细
    - nodeMatchOpt   同角色 IoU 配对的 Hungarian 最优解（与贪心并列，gain≥0）
    - textOrder      有序文本 LCS 相似度（顺序维度，补 bigram F1 盲区）
    - treeEdit       树编辑距离（containment 重构树，Zhang-Shasha 式，归一化）
    - treeEditZS     标准 Zhang-Shasha 树编辑距离（LR-keyroots 森林 DP，归一化）
    - styleParity    匹配节点对 style 字段差（树不携带 style 时按能力缺口 N/A）
    - a11yTripleParity 无障碍三元组（role/name/state）一致性

输出：metrics/structural.json（schema category-metrics-v2：
  {category, domMetrics, ocrMetrics, existing: {...}, candidates: {perState, summary, method, naReasons}}）。
  summary.statesWith 给出各均值有数值的状态数；naReasons 披露逐状态 N/A 的原因构成。

用法：python3 metrics_structural.py --config <eval-config.json> [--states a,b] [--self-test]
"""
import argparse
import glob
import json
import os
import sys
import time

import numpy as np

SCRIPT_DIR = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, SCRIPT_DIR)
import ext_metrics_lib as X        # noqa: E402
import live_capture_lib as CL      # noqa: E402

CATEGORY = 'structural'

# 汇总键：(汇总键, 行内键[, 子键])。均值只计该键有数值的状态，N/A 不计入、也不按 0 计。
SUMMARY_KEYS = [
    ('sourceRecallMean', 'nodeMatch', 'sourceRecall'),
    ('targetPrecisionMean', 'nodeMatch', 'targetPrecision'),
    ('textOrderSimMean', 'textOrder', 'similarity'),
    ('treeEditNormalizedMean', 'treeEdit', 'normalized'),
] + X.STRUCTURAL_KEYS


def run(cfg_path, args):
    cfg = CL.load_json(cfg_path) or {}
    pt = CL.RoundPaths(cfg, cfg_path)
    states_filter = set(x.strip() for x in (args.states or '').split(',') if x.strip())

    def _dom(end, st):
        return os.path.join(pt.end_dir(end), st + '.dom.json')

    rows = []
    for p in sorted(glob.glob(os.path.join(pt.end_dir('source'), '*.dom.json'))):
        st = os.path.basename(p)[:-9]
        if st.endswith('#after'):
            continue
        if states_filter and st not in states_filter:
            continue
        if not os.path.exists(_dom('target', st)):
            rows.append(dict(state=st, evidence=dict(source=p), nodeMatch=None, nodeMatchNA='TARGET_DOM_MISSING'))
            continue
        dom_a = CL.load_json(_dom('source', st)) or {}
        dom_b = CL.load_json(_dom('target', st)) or {}
        to, na2 = X.text_order_sim(dom_a, dom_b)
        ted, na3 = X.tree_edit_distance(dom_a, dom_b)
        sp, na4 = X.style_parity(dom_a, dom_b)
        row = {
            'state': st,
            'evidence': {'source': _dom('source', st), 'target': _dom('target', st)},
            'nodeMatch': X.node_match_pr(dom_a, dom_b),
            'textOrder': {'similarity': to, 'na': na2},
            'treeEdit': ted, 'treeEditNA': na3,
            'styleParity': sp, 'styleParityNA': na4,
        }
        row.update(X.structural_metrics(dom_a, dom_b))
        rows.append(row)

    # 可比性门禁：不可比的状态不评分、不进均值，保留在逐状态行里并披露根因
    comparability = X.apply_comparability(rows, os.path.join(pt.receipts, 'comparability-gate.json'), cfg=cfg)
    # 按键均值：平铺进 summary；statesWith 给出各键有数值的状态数（N/A 不计入均值）
    keyed = X.summarize_keys(rows, SUMMARY_KEYS)
    summary = dict(keyed['mean'], states=len(rows), statesWith=keyed['statesWith'])

    import dom_metrics as _DM
    dom_full = _DM.compute(cfg_path)
    existing = {
        'source': 'metrics/dom-metrics.json（dom_metrics.py 产物，本脚本只读聚合）',
        'summary': {k: dom_full['summary'].get(k)
                    for k in ('nodeCountRatio', 'roleParity', 'depthProfileF1',
                              'boundsIoUMean', 'boundsMatchRatio', 'matchedIoUMean',
                              'textDomF1', 'domComposite')},
    }

    ocr_path = os.path.join(pt.metrics, 'metrics.json')
    ocr_full = CL.load_json(ocr_path) if os.path.exists(ocr_path) else {}
    if cfg.get('handoffProtocol'):
        from handoff_evidence import binding_digest
        if ocr_full.get('handoffSha256') != binding_digest(cfg['comparabilityGate']['handoffSnapshot']):
            ocr_full = {}
    out = {
        'schema': 'category-metrics-v2',
        'category': CATEGORY,
        'generatedAt': time.strftime('%Y-%m-%dT%H:%M:%S'),
        'note': '准备态候选指标（不进报告 KPI 面板，组合待确认）；'
                'domMetrics/ocrMetrics=既有产物全文（分类优先读取契约）',
        'domMetrics': dom_full,
        'ocrMetrics': ocr_full,
        'existing': existing,
        'candidates': {
            'perState': rows, 'summary': summary,
            'method': ('nodeMatch=同角色贪心 IoU≥0.3 双向 P/R（dom_metrics 同形态）；'
                       'textOrder=有序文本 LCS；treeEdit=containment 重构树的'
                       ' Zhang-Shasha 式编辑距离（归一化 ted/max(nA,nB)）；'
                       'styleParity=匹配对 style 字段相对差>10% 计数（无 style 能力时 N/A）；'
                       'nodeMatchOpt=同角色组内 IoU Hungarian 最优配对（IoU≥0.3 成对）；'
                       'treeEditZS=LR-keyroots 森林 DP 的 Zhang-Shasha 树编辑距离，'
                       '重命名/插入/删除代价均为 1，normalized=ted/max(nA,nB)；'
                       'a11yTripleParity=role/name/state 三元组的多重集 F1'),
            'naReasons': X.na_reason_counts(rows),
            'comparability': comparability,
        },
    }
    os.makedirs(pt.metrics, exist_ok=True)
    out_path = os.path.join(pt.metrics, 'structural.json')
    with open(out_path, 'w', encoding='utf-8') as stream:
        json.dump(out, stream, ensure_ascii=False, indent=1, allow_nan=False)
    print(json.dumps({'out': out_path, 'category': CATEGORY,
                      'summary': summary}, ensure_ascii=False))
    return out


def _self_test():
    da = {'nodes': [{'role': 'text', 'bounds': [0, 0, 0.5, 0.1]},
                    {'role': 'image', 'bounds': [0, 0.2, 0.5, 0.1]}], 'capabilities': {'text': True}}
    db = {'nodes': list(da['nodes']), 'capabilities': {'text': True}}
    assert X.node_match_pr(da, db)['sourceRecall'] == 1.0
    db2 = {'nodes': da['nodes'] + [{'role': 'text', 'bounds': [0.6, 0.6, 0.2, 0.05]}],
           'capabilities': {'text': True}}
    m2 = X.node_match_pr(da, db2)
    assert m2['sourceRecall'] == 1.0 and m2['targetPrecision'] < 1.0, m2
    domA = {'nodes': [{'role': 'text', 'text': '甲' + str(i)} for i in range(3)],
            'capabilities': {'text': True}}
    domB = {'nodes': [{'role': 'text', 'text': '甲' + str(i)} for i in range(3)],
            'capabilities': {'text': True}}
    assert X.text_order_sim(domA, domB)[0] == 1.0
    domC = {'nodes': [{'role': 'text', 'text': t} for t in ('甲2', '甲0', '甲1')],
            'capabilities': {'text': True}}
    assert X.text_order_sim(domA, domC)[0] < 1.0
    # 树编辑距离：同树 0；换角色 > 0；多节点 >
    t = {'nodes': [{'role': 'text', 'bounds': [0, 0, 1, 0.5], 'depth': 2},
                   {'role': 'text', 'bounds': [0, 0.5, 1, 0.5], 'depth': 2},
                   {'role': 'container', 'bounds': [0, 0, 1, 1], 'depth': 1}]}
    r0, _ = X.tree_edit_distance(t, {'nodes': list(t['nodes'])})
    assert r0['normalized'] == 0.0, r0
    r1, _ = X.tree_edit_distance(t, {'nodes': [
        {'role': 'image', 'bounds': [0, 0, 1, 0.5], 'depth': 2},
        {'role': 'container', 'bounds': [0, 0, 1, 1], 'depth': 1}]})
    assert r1['normalized'] > 0, r1
    # styleParity：无 style 字段 → 能力 N/A；有则消费
    r, na = X.style_parity(t, {'nodes': list(t['nodes'])})
    assert r is None and 'STYLE_CAPABILITY' in na, (r, na)
    sa = {'nodes': [{'role': 'text', 'bounds': [0, 0, 0.5, 0.1], 'depth': 2,
                     'style': {'fontSize': 28, 'color': '#111'}}],
          'capabilities': {}}
    sb = {'nodes': [{'role': 'text', 'bounds': [0, 0, 0.5, 0.1], 'depth': 2,
                     'style': {'fontSize': 42, 'color': '#222'}}],
          'capabilities': {}}
    r2, na2 = X.style_parity(sa, sb)
    assert na2 is None and r2['matchedStyledPairs'] == 1 and r2['styleDiffCount'] == 1, (r2, na2)
    # 同树：ZS 距离 0、最优配对=贪心；三元组完全一致
    ext = X.structural_metrics(t, {'nodes': list(t['nodes'])})
    assert ext['treeEditZSNA'] is None and ext['treeEditZS']['normalized'] == 0.0, ext
    assert ext['nodeMatchOptNA'] is None and ext['nodeMatchOpt']['gainOverGreedy'] == 0, ext
    assert ext['a11yTripleParityNA'] is None and ext['a11yTripleParity']['roleF1'] == 1.0, ext
    assert X.summarize_keys([ext], SUMMARY_KEYS)['mean']['treeEditZSNormalizedMean'] == 0.0
    print('METRICS-STRUCTURAL SELF-TEST PASS')


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument('--config')
    ap.add_argument('--states', default='')
    ap.add_argument('--self-test', action='store_true')
    args = ap.parse_args()
    if args.self_test:
        return _self_test()
    if not args.config:
        ap.error('--config 必填（或 --self-test）')
    run(args.config, args)
    return 0


if __name__ == '__main__':
    sys.exit(main())
