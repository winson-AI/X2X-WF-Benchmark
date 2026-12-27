#!/usr/bin/env python3
"""白名单豁免引擎：设计确认的"平台允许差异"（methodology §3.9）。

用法：whitelist.py --config eval-config.json --whitelist <rules.jsonl>

规则（JSONL，每行一条）：
  {"scope": "text|region|state", "match": {...}, "reason": "...", "confirmed_by": "..."}
    - text:   {"pattern": "<正则>"}        命中该文本的元素从匹配分母剔除
    - region: {"y": [lo, hi], "page": ".."} 命中纵向带的元素剔除
    - state:  {"state": "<stateId>"}        整状态豁免（结构类指标），须强理由

行为：基于 metrics/ocr-cache.json 的元素缓存，过滤两端元素后重测
DOM/文本/布局/样式 → metrics-adjusted.json。像素层不豁免（像素差异应由
其他层差异解释）。豁免必须带 reason 与 confirmed_by，报告单列豁免清单。
"""
import argparse
import json
import re

import aggregation_policy as AP
import eval_lib as L
from compute_metrics import BLANK_MIN_ELEMENTS, ocr_metrics


def compile_rules(path):
    rules = []
    with open(path, encoding='utf-8') as stream:
        for line in stream:
            line = line.strip()
            if not line or line.startswith('#'):
                continue
            r = L.load_evidence(line)
            if not (r.get('reason') and r.get('confirmed_by')):
                raise SystemExit(f'白名单规则缺 reason/confirmed_by：{r}')
            rules.append(r)
    return rules


def apply_rules(elements, rules, state):
    keep = []
    for e in elements:
        text, cx, cy, w, h = e
        hit = False
        for r in rules:
            m = r['match']
            if r['scope'] == 'text' and re.search(m['pattern'], text):
                hit = True
            elif r['scope'] == 'region' and m.get('y') and m['y'][0] <= cy <= m['y'][1]:
                if not m.get('page') or m['page'] == state:
                    hit = True
            elif r['scope'] == 'state' and m.get('state') == state:
                hit = True
        if not hit:
            keep.append(e)
    return keep


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument('--config', required=True)
    ap.add_argument('--whitelist', required=True)
    args = ap.parse_args()
    cfg = L.load_config(args.config)
    dirs = L.out_dirs(cfg)
    rules = compile_rules(args.whitelist)
    with open(f'{dirs["metrics"]}/metrics.json', encoding='utf-8') as stream:
        metrics = L.load_evidence(stream.read())
    with open(f'{dirs["metrics"]}/ocr-cache.json', encoding='utf-8') as stream:
        cache = L.load_evidence(stream.read())
    policy = AP.verify(cfg, metrics)

    n_exempt = 0
    per_state = []
    for row in metrics['perState']:
        st = row['state']
        if st not in cache or 'na' in row:
            per_state.append(row)
            continue
        ea = apply_rules([tuple(e) for e in cache[st]['a']], rules, st)
        eb = apply_rules([tuple(e) for e in cache[st]['b']], rules, st)
        removed = (len(cache[st]['a']) - len(ea)) + (len(cache[st]['b']) - len(eb))
        if not removed:
            per_state.append(row)
            continue
        n_exempt += removed
        adj = {k: v for k, v in row.items() if k not in (
            'textCharF1', 'textElemF1', 'dom', 'domElements', 'layout', 'layoutAligned',
            'offsetMedian', 'vScaleSlope', 'vScaleResidual', 'offsetProfile', 'centerDistMean',
            'style', 'glyphDeltaMean')}
        if len(ea) >= BLANK_MIN_ELEMENTS and len(eb) >= BLANK_MIN_ELEMENTS:
            imga, imgb = (L.load_rgb(L.shot_path(dirs[side], st)) for side in ('source', 'target'))
            adj.update(ocr_metrics(ea, eb, imga, imgb))
        else:
            adj['ocrNA'] = 'INSUFFICIENT_ELEMENTS_AFTER_EXEMPTION'
        adj['composite'] = AP.composite(adj, policy['weightsComposite'])
        per_state.append(adj)

    keys = ['ssim', 'mse', 'psnr', 'lpips', 'textCharF1', 'textElemF1', 'dom',
            'layout', 'layoutAligned', 'style', 'interaction', 'composite']
    summary = {k: L.mean_agg(per_state, k, nd=None) for k in keys}
    with open(f'{dirs["metrics"]}/metrics-adjusted.json', 'w', encoding='utf-8') as stream:
        json.dump({**policy, 'perState': per_state, 'summary': summary,
                   'exemptedElements': n_exempt, 'rules': rules,
                   'thresholdsUsed': policy['thresholds']},
                  stream, ensure_ascii=False, indent=1, allow_nan=False)
    print(f'豁免元素 {n_exempt} 个；原始 vs 调整 综合分：'
          f'{metrics["summary"]["composite"]["mean"]} → {summary["composite"]["mean"]}')


if __name__ == '__main__':
    main()
