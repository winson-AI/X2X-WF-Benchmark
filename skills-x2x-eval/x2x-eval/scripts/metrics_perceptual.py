#!/usr/bin/env python3
"""[x2x-eval] 感知/像素类指标脚本（metrics_perceptual）。

聚合本类既有指标 + 候选指标，单一分类出口：
  既有（消费 pixel_metrics.py 产物，只读不改算）：SSIM / LPIPS / MSE / PSNR /
  PixelMatch / S_pixel 摘要（metrics/pixel-metrics.json summary）。
  候选（本脚本计算，同级原子指标，逐状态落 candidates.perState）：
    - diffClass  差异像素语义分类（text/image/layout/scroll/background 占比）
    - sharpness  Laplacian 方差比（图片 CDN 缩放/压缩检测）
    - phash      DCT 指纹 Hamming（回归追踪/冒烟预筛）
    - msssim     多尺度 SSIM（整图缩放差的多尺度表现）
    - flipApprox 简化 FLIP 近似（帧闪烁/时序退化敏感，边缘加权 HyAB）
    - textCER/WER 词·字符级文本错误率（换行/标点/漏字）
    - dists      深度特征距离（0 越低越像；需 torch + 缓存权重，缺失 N/A）
    - cwssim     平移容忍的结构相似度（复 Gabor 近似 CW-SSIM，0-1）
    - clipSim    CLIP 图像相似度（Design2Code 高层视觉口径，余弦 0-1；需 open_clip + 缓存权重，缺失 N/A）
    - colorDiff  逐像素感知色差画像（ΔE00 / ΔE_OK，参考项）
    - blockMatch Design2Code 式块匹配（文本×位置相似度 Hungarian 配对）
    - contrastParity 文本块 WCAG 对比度 AA 判定一致性

输出：metrics/perceptual.json（schema category-metrics-v2：
  {category, pixelMetrics, existing: {...}, candidates: {perState, summary, method, naReasons}, note}）。
  summary.statesWith 给出各均值有数值的状态数；naReasons 披露逐状态 N/A 的原因构成。
准备态：不进报告 KPI 面板（组合待确认）。

用法：python3 metrics_perceptual.py --config <eval-config.json> [--states a,b] [--self-test]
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

CATEGORY = 'perceptual'

# 汇总键：(汇总键, 行内键[, 子键])。均值只计该键有数值的状态，N/A 不计入、也不按 0 计。
SUMMARY_KEYS = [
    ('diffRatioMean', 'diffClass', 'diffRatio'), ('msssimMean', 'msssim'),
    ('flipApproxMean', 'flipApprox'), ('cerMean', 'textCERWER', 'cer'), ('werMean', 'textCERWER', 'wer'),
] + X.PERCEPTUAL_KEYS


def run(cfg_path, args):
    cfg = CL.load_json(cfg_path) or {}
    pt = CL.RoundPaths(cfg, cfg_path)
    states_filter = set(x.strip() for x in (args.states or '').split(',') if x.strip())

    def _png(end, st):
        return os.path.join(pt.end_dir(end), st + '.png')

    rows = []
    for p in sorted(glob.glob(os.path.join(pt.end_dir('source'), '*.png'))):
        st = os.path.basename(p)[:-4]
        if st.endswith('#after'):
            continue
        if states_filter and st not in states_filter:
            continue
        if not os.path.exists(_png('target', st)):
            continue
        pa, pb = _png('source', st), _png('target', st)
        dom_a = CL.load_json(os.path.join(pt.end_dir('source'), st + '.dom.json'), {}) or {}
        dom_b = CL.load_json(os.path.join(pt.end_dir('target'), st + '.dom.json'), {}) or {}
        ga, gb = X.load_gray(pa), X.load_gray(pb)
        dc, na1 = X.diff_class(pa, pb, dom_a)
        ms, na2 = X.msssim(ga, gb)
        fl, na3 = X.flip_approx(np.stack([ga] * 3, axis=2), np.stack([gb] * 3, axis=2))
        cer, na4 = X.text_cer_wer(dom_a, dom_b)
        row = {
            'state': st,
            'evidence': {'source': pa, 'target': pb,
                         'sourceSha': X.sha16(pa), 'targetSha': X.sha16(pb)},
            'diffClass': dc, 'diffClassNA': na1,
            'sharpness': {'lapVarSource': round(X.laplacian_variance(ga), 1),
                          'lapVarTarget': round(X.laplacian_variance(gb), 1),
                          'ratio': round(min(X.laplacian_variance(ga), X.laplacian_variance(gb))
                                         / max(X.laplacian_variance(ga), X.laplacian_variance(gb), 1e-9), 4)},
            'phash': {'hamming': int((X.phash(ga) != X.phash(gb)).sum()), 'bits': 64},
            'msssim': ms, 'msssimNA': na2,
            'flipApprox': fl, 'flipApproxNA': na3,
            'textCERWER': cer, 'textCERWERNA': na4,
        }
        row.update(X.perceptual_metrics(pa, pb, dom_a, dom_b))
        rows.append(row)

    comparability = X.apply_comparability(rows, os.path.join(pt.receipts, 'comparability-gate.json'), cfg=cfg)

    def _agg(rs, key):
        vals = [r[key] for r in rs if isinstance(r, dict) and isinstance(r.get(key), (int, float))]
        return round(float(np.mean(vals)), 4) if vals else None

    summary = {
        'states': len(rows),
        'diffClassShareMean': {
            cls: _agg([(r.get('diffClass') or {}).get('shares') or {} for r in rows], cls)
            for cls in ('text', 'image', 'layout', 'scroll', 'background')},
        'sharpnessRatioMean': _agg([r['sharpness'] for r in rows], 'ratio'),
        'phashHammingMean': _agg([r['phash'] for r in rows], 'hamming'),
    }
    # 按键均值：平铺进 summary；statesWith 给出各键有数值的状态数（N/A 不计入均值）
    keyed = X.summarize_keys(rows, SUMMARY_KEYS)
    summary.update(keyed['mean'])
    summary['statesWith'] = dict(keyed['statesWith'],
                                 sharpnessRatioMeasured=sum(bool(r.get('sharpness')) for r in rows),
                                 phashHammingMean=sum(bool(r.get('phash')) for r in rows))

    # Build both views from this measurement so a legacy file cannot replay stale votes.
    import pixel_metrics as _PX
    px_full = _PX.compute(cfg_path)
    existing = {
        'source': 'pixelMetrics',
        'summary': {k: (px_full.get('summary') or {}).get(k)
                    for k in ('n', 'na', 'ssimMean', 'lpipsMean', 'mseMean', 'psnrMean',
                              'pixelmatchRatioMean', 'verdictCounts', 'comparableOnly', 'thresholds')},
    }
    out = {
        'schema': 'category-metrics-v2',
        'category': CATEGORY,
        'generatedAt': time.strftime('%Y-%m-%dT%H:%M:%S'),
        'note': '准备态候选指标（不进报告 KPI 面板，组合待确认）；'
                'pixelMetrics=既有像素层产物全文（分类优先读取契约，报告层消费入口）',
        'pixelMetrics': px_full,
        'existing': existing,
        'candidates': {
            'perState': rows, 'summary': summary,
            'method': ('diffClass=灰度差>12 掩码×DOM 类栅格；sharpness=Laplacian 方差比；'
                       'phash=8×8 DCT；msssim=5 尺度标准权重（复用 pixel_metrics.ssim 原语）；'
                       'flipApprox=OKLab HyAB×边缘加权（简化 FLIP，非 NVIDIA 全实现）；'
                       'textCER/WER=DOM 有序文本拼接的 Levenshtein（词级按空白切分，'
                        '中文无分词时 WER 退化为整句）；'
                        'dists=VGG16 特征 alpha/beta 加权距离（短边 256，0=一致，越低越像）；'
                        'cwssim=复 Gabor 子带 5×5 邻域幅度一致×相位一致，2/4/8 倍降采样均值；'
                        'colorDiff=步长 4 采样像素的 CIEDE2000 / OKLab 色差画像；'
                        'blockMatch=叶块文本相似度×位置相似度的 Hungarian 一对一配对，'
                        'blockMatchRatio=匹配叶块面积/双端叶块面积并集（非叶包装节点只计数量）；'
                        'contrastParity=截图估计前景/背景色的 WCAG 对比度，AA(4.5:1) 判定一致性'),
            'naReasons': X.na_reason_counts(rows),
            'comparability': comparability,
        },
    }
    os.makedirs(pt.metrics, exist_ok=True)
    out_path = os.path.join(pt.metrics, 'perceptual.json')
    with open(out_path, 'w', encoding='utf-8') as stream:
        json.dump(out, stream, ensure_ascii=False, indent=1)
    print(json.dumps({'out': out_path, 'category': CATEGORY,
                      'summary': summary}, ensure_ascii=False))
    return out


def _self_test():
    import tempfile
    from PIL import Image
    tmp = tempfile.mkdtemp(prefix='metrics-perceptual-selftest-')
    rng = np.random.default_rng(7)

    def mk_img(path, base=128, block=None):
        a = np.full((240, 108, 3), float(base), dtype=np.float32)
        if block:
            y0, y1, x0, x1, v = block
            a[y0:y1, x0:x1] = v
        Image.fromarray(a.astype(np.uint8)).save(path)

    pa, pb = os.path.join(tmp, 'a.png'), os.path.join(tmp, 'b.png')
    mk_img(pa, 128)
    mk_img(pb, 128, block=(15, 35, 15, 45, 220))
    dom = {'nodes': [{'role': 'text', 'leaf': True, 'bounds': [0.05, 0.05, 0.4, 0.15]},
                     {'role': 'image', 'leaf': True, 'bounds': [0.5, 0.5, 0.4, 0.3]},
                     {'role': 'container', 'leaf': False, 'bounds': [0, 0, 1, 1]}],
           'capabilities': {'text': True}}
    dc, na = X.diff_class(pa, pb, dom)
    assert na is None and dc['shares'].get('text', 0) > 0.9, dc
    ga, gb = X.load_gray(pa), X.load_gray(pb)
    # 同图 msssim=1 / flip=0
    ms, _ = X.msssim(ga, ga)
    assert ms is not None and ms > 0.99, ms
    fl, _ = X.flip_approx(np.stack([ga] * 3, 2), np.stack([ga] * 3, 2))
    assert fl == 0.0, fl
    # 差异图 msssim < 1 / flip > 0
    ms2, _ = X.msssim(ga, gb)
    fl2, _ = X.flip_approx(np.stack([ga] * 3, 2), np.stack([gb] * 3, 2))
    assert ms2 < ms and fl2 > fl, (ms, ms2, fl, fl2)
    # CER/WER：同文本 0；差一词 > 0
    da = {'nodes': [{'role': 'text', 'text': 'hello world foo'}], 'capabilities': {'text': True}}
    db = {'nodes': [{'role': 'text', 'text': 'hello world bar'}], 'capabilities': {'text': True}}
    r, _ = X.text_cer_wer(da, db)
    assert r['cer'] > 0 and r['wer'] > 0, r
    r2, _ = X.text_cer_wer(da, da)
    assert r2['cer'] == 0 and r2['wer'] == 0, r2
    # 同图：CW-SSIM≈1、色差=0、叶块全部配对；汇总只计有值状态（N/A 不按 0 计）
    row = X.perceptual_metrics(pa, pa, dom, dom)
    assert row['cwssimNA'] is None and row['cwssim'] > 0.999, row
    assert row['colorDiffNA'] is None and row['colorDiff']['deltaE00Mean'] == 0, row
    assert row['blockMatchNA'] is None and row['blockMatch']['blockMatchRatio'] == 1.0, row
    # CLIP：同图 → 相似度 1；依赖缺失时如实 N/A（不算失败）
    assert (row['clipSimNA'] is None and row['clipSim'] > 0.999) or row['clipSimNA'], row
    sm = X.summarize_keys([{'cwssim': 0.5, 'dists': None}, {'cwssim': None, 'dists': 0.2}],
                          [('cwssimMean', 'cwssim'), ('distsMean', 'dists')])
    assert sm['mean'] == {'cwssimMean': 0.5, 'distsMean': 0.2}, sm
    assert sm['statesWith'] == {'cwssimMean': 1, 'distsMean': 1} and sm['states'] == 2, sm
    # HDR-VDP-2 / 多模态评审：未配置外部实现时如实记空；配置后读取外部实现的输出
    assert row['hdrvdp2'] is None and row['hdrvdp2NA'].startswith('HDRVDP2_IMPLEMENTATION_MISSING'), row
    assert row['mllmReview'] is None and row['mllmReviewNA'].startswith('MLLM_JUDGE_UNAVAILABLE'), row
    for key, tpl, want, na_key in (
            ('hdrvdp2', 'echo 37.5', {'Q': 37.5}, 'hdrvdp2NA'),
            ('mllmReview', "echo '{\"score\":4,\"verdict\":\"consistent\"}'",
             {'score': 4.0, 'verdict': 'consistent', 'consistent': True}, 'mllmReviewNA')):
        os.environ['X2X_EVAL_HDRVDP2_CMD' if key == 'hdrvdp2' else 'X2X_EVAL_MLLM_JUDGE_CMD'] = tpl
        try:
            v, na = X.guard_pair(X.hdrvdp2_score if key == 'hdrvdp2' else X.mllm_review,
                                 'ref.png', 'test.png')
        finally:
            os.environ.pop('X2X_EVAL_HDRVDP2_CMD' if key == 'hdrvdp2' else 'X2X_EVAL_MLLM_JUDGE_CMD', None)
        assert v == want and na is None, (key, v, na)
    os.environ['X2X_EVAL_HDRVDP2_CMD'] = 'exit 3'
    try:
        assert X.hdrvdp2_score('a', 'b')[1].startswith('EXTERNAL_METRIC_FAILED')
    finally:
        os.environ.pop('X2X_EVAL_HDRVDP2_CMD', None)
    print('METRICS-PERCEPTUAL SELF-TEST PASS')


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
