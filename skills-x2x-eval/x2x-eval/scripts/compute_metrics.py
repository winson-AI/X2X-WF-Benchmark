#!/usr/bin/env python3
"""结构层指标：DOM/文本/布局(+偏移画像)/样式/交互/关键路径/综合分（config 驱动）。

用法：compute_metrics.py --config eval-config.json [--ocr-venv <python>]

公平性（同法测量，methodology §3.2）：跨引擎的结构类指标全部用同一 OCR 通道
测两端截图；树仅作宿主身份补充，不进入 DOM/文本/布局/样式度量。

输入：outputRoot/{source,target}/<state>.png + 双端 summary.json + pixel-metrics.json
输出：outputRoot/metrics/metrics.json + ocr-cache.json（供白名单豁免复用）
"""
import argparse
import json
import os
import sys

import aggregation_policy as AP
from aggregation_policy import composite
import metric_contract as MC
import pixel_scoring as PS
import eval_lib as L

BLANK_MIN_ELEMENTS = 3   # 空白态判定：OCR 元素数下限（methodology §7）
KEY_PATH_MIN_HITS = 4    # 关键路径：基础记录命中下限


def ocr_metrics(ea, eb, imga, imgb):
    """Recompute the same structural measurements before and after approved exclusions."""
    row = L.text_metrics(ea, eb)
    pairs = L.match_elements(ea, eb)
    row.update(L.dom_metrics(ea, eb, pairs))
    lm = L.layout_metrics(pairs)
    if lm:
        row.update({k: lm[k] for k in (
            'layout', 'layoutAligned', 'offsetMedian', 'vScaleSlope',
            'vScaleResidual', 'offsetProfile', 'centerDistMean')})
    sm = L.style_metrics(pairs, imga, imgb)
    if sm:
        row.update({'style': sm['style'], 'glyphDeltaMean': sm['glyphDeltaMean']})
    return row


def run(cfg_path, ocr_venv=None, write=True):
    """lib 入口：等价 CLI（main 的参数化形式）；写盘与 CLI 完全一致。
    四组分类指标脚本（metrics_*.py）经此入口调用实现计算复用与双写。
    """
    _DEFAULTS = {}
    args_config = cfg_path
    args_ocr_venv = ocr_venv if ocr_venv is not None else _DEFAULTS.get('ocr_venv')
    cfg = L.load_config(args_config)
    dirs = L.out_dirs(cfg)
    states = L.states_of(cfg, args_config)
    AP.by_state(cfg.get('stateMatrix', []))
    policy = AP.policy(cfg)
    weights = policy['weightsComposite']

    pix_path = f'{dirs["metrics"]}/pixel-metrics.json'
    pix, gate = {}, {}
    if cfg.get('handoffProtocol'):
        import handoff_evidence
        import pixel_metrics
        gate = AP.by_state(handoff_evidence.current_gate(cfg)['rows'])
        pix = AP.by_state(pixel_metrics.compute(cfg_path)['perState'])
    elif os.path.exists(pix_path):
        with open(pix_path, encoding='utf-8') as stream:
            measured = L.load_evidence(stream.read())
        PS.report_policy(cfg, measured, {})
        pix = AP.by_state(measured['perState'])
    sa = L.load_summary(f'{dirs["source"]}/summary.json')
    sb = L.load_summary(f'{dirs["target"]}/summary.json')
    # summary 缺失时 interaction/keyPath 会整段静默 N/A（composite 随之缺失）——
    if not sa:
        print('WARN: source/summary.json 缺失——interaction/keyPath 将 N/A；'
              '请用 receipts_summary.py --source-log 从回放回执生成', file=sys.stderr)
    if not sb:
        print('WARN: target/summary.json 缺失——interaction/keyPath 将 N/A；'
              '请用 receipts_summary.py --target-log 从回放回执生成', file=sys.stderr)
    barriers = set(cfg['dataContract'].get('knownBarrierMisses', []))

    per_state, na_notes, ocr_cache = [], [], {}
    for st in states:
        pa, pb = L.shot_path(dirs['source'], st), L.shot_path(dirs['target'], st)
        row = {'state': st}
        if cfg.get('handoffProtocol') and gate.get(st, {}).get('verdict') != 'COMPARABLE':
            per_state.append(dict(row, na='HANDOFF_NOT_COMPARABLE'))
            continue
        if st in sa and st in sb:
            score, nha, nhb, common = L.interaction_metrics(sa[st], sb[st])
            row['interaction'] = score
            row['hits'] = {'a': nha, 'b': nhb, 'common': common}
            row['missesA'] = sa[st].get('misses')
            row['missesB'] = len(sb[st].get('missIds', []))
            path_result = L.key_path_result(sa[st], sb[st], KEY_PATH_MIN_HITS)
            if path_result is not None:
                row['keyPath'] = path_result
        if 'keyPath' not in row:
            na_notes.append(f'{st}: 关键路径缺少可核对的双端启动或命中回执')
        if not (os.path.exists(pa) and os.path.exists(pb)):
            row['na'] = 'MISSING_SCREENSHOT'
            na_notes.append(f'{st}: 截图缺失')
            per_state.append(row)
            continue
        imga, imgb = L.load_rgb(pa), L.load_rgb(pb)
        ea = L.ocr_elements(pa, venv_py=args_ocr_venv)
        eb = L.ocr_elements(pb, venv_py=args_ocr_venv)
        ocr_cache[st] = {'a': ea, 'b': eb}
        if len(ea) < BLANK_MIN_ELEMENTS or len(eb) < BLANK_MIN_ELEMENTS:
            blank = 'A' if len(ea) < BLANK_MIN_ELEMENTS else 'B'
            row['na'] = f'BLANK_{blank}_SIDE'
            na_notes.append(f'{st}: {blank} 端空白态（OCR 元素<{BLANK_MIN_ELEMENTS}），'
                            '像素/DOM/布局/文本 N/A')
        else:
            row.update(ocr_metrics(ea, eb, imga, imgb))
        if 'na' not in row and st in pix and 'ssim' in pix[st]:
            row.update({k: MC.checked_value(k, pix[st][k]) for k in ('ssim', 'mse', 'psnr', 'lpips')
                        if pix[st].get(k) is not None})
        row['composite'] = composite(row, weights)
        per_state.append(row)
        print(f'{st}: ' + json.dumps(
            {k: v for k, v in row.items() if k != 'domElements'},
            ensure_ascii=False)[:220])

    keys = ['ssim', 'mse', 'psnr', 'lpips', 'textCharF1', 'textElemF1', 'dom',
            'layout', 'layoutAligned', 'style', 'interaction', 'composite']
    summary = {k: L.mean_agg(per_state, k, nd=None) for k in keys}
    kp = [r for r in per_state if 'keyPath' in r]
    summary['keyPathPass'] = bool(kp) and len(kp) == len(per_state) and all(r['keyPath'] for r in kp)
    summary['keyPathCoverage'] = dict(planned=len(per_state), comparable=len(kp),
                                      passed=sum(r['keyPath'] for r in kp))
    summary['knownBarrierMisses'] = sorted(barriers)
    summary['naNotes'] = na_notes

    if write:
        result = dict(policy, perState=per_state, summary=summary)
        with open(f'{dirs["metrics"]}/metrics.json', 'w', encoding='utf-8') as output:
            json.dump(result, output, ensure_ascii=False, indent=1, allow_nan=False)
        with open(f'{dirs["metrics"]}/ocr-cache.json', 'w', encoding='utf-8') as output:
            json.dump(ocr_cache, output, ensure_ascii=False)
    print('\nSUMMARY ' + json.dumps(summary, ensure_ascii=False, indent=1)[:1600])


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument('--config', required=True)
    ap.add_argument('--ocr-venv', default=None, help='OCR 依赖所在解释器（同法测量通道）')
    args = ap.parse_args()
    run(args.config, ocr_venv=args.ocr_venv)


if __name__ == '__main__':
    main()
