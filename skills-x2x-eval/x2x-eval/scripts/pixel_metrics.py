#!/usr/bin/env python3
"""像素层指标：SSIM / MSE / PSNR / LPIPS（config 驱动）+ PixelMatch + 参考指标（Edge SSIM / MAE / 色差 / 高度差）。

用法：pixel_metrics.py --config eval-config.json [--no-lpips]

  SSIM  = 局部亮度/对比度/结构相似性（gaussian 13×13 σ1.5，手写实现）
  MSE   = 逐像素灰度差平方均值
  PSNR  = 10·log10(255²/MSE)
  LPIPS = 深度特征感知距离（alex）；依赖不可用时记 N/A 并披露（methodology §7）
  PixelMatch = 差异像素比（mapbox/pixelmatch main 分支口径移植：OKLab HyAB 色差
          + Vysniauskas 2009 抗锯齿邻域探测）；逐状态输出 diffPixels / ratio /
          aaIgnored 与 PASS/WARN/FAIL 判定（methodology §3.11 判定规则，config
          thresholds.pixelmatch{,WarnRatio,FailRatio} 可调，默认 warn=0.005 / fail=0.008）

  参考指标（visual_scorer 指标定义，按本 skill 全分辨率
  numpy 口径实现；只计算与披露，不计入 S_pixel 预注册公式，不影响任何分数）：
  edgeSsim = Sobel 边缘图上的 SSIM（[-1,1]，越高越相似；定位结构/轮廓差异）
  mae      = RGB 平均绝对误差（[0,255]，越低越好）
  colorDist= 双端平均 RGB 的欧氏距离（越低越好；整体色调偏移画像）
  heightDeltaRatio = 双端原始截图高度差比（resize 前口径；|Δh|/max(h源,1)，
                     暴露视口/安全区/滚动裁剪差异；分辨率归一后恒为 0，故取原始尺寸）
  bands    = 纵向五带分带指标（每带 SSIM/Edge SSIM/MAE/均色差；copy 自
             单表面对比 BAND_DEFS，把整页差异定位到纵向区域）

  注意：单表面对比 的同名指标为 ≤512px 降采样口径，与本脚本全分辨率
  数值不可直接互比；报告与账本以本脚本口径为准并分别披露。

截图路径：outputRoot/source/<state>.png 与 outputRoot/target/<state>.png
输出：    outputRoot/metrics/pixel-metrics.json（指标文件只允许在此目录，别处出现即 WARN）

主体裁剪（A1，normalization.cropTo=subject-bbox 默认）：隔离单元渲染在大面积留白画布上，
整图相似度被留白稀释；本脚本先裁到主体区域再算全部指标（eval_lib.score_candidates），
比较区域逐状态写入 row.crop。cropTo=none 为整图旧口径。

比较区域（normalization.crop.scoreAlign）：
  own（默认）= 各端按自身主体框裁剪、左上角对齐、比较交集。两端部件在宿主里差 1–2px 时，
      同一坐标的并集框会把整体平移算成巨大差异；位置/尺寸差改为 row.crop.subjectDelta
      单独披露，不计入分数。
  union = 并集框两端同一坐标（旧口径，留作比对）。
阈值提示：验收阈值与噪声底按整图标定；裁剪口径下 summary.ssimGeThr / lpipsLtThr 的过线
计数只作参考（summary.thresholdBasis 标明），须在裁剪口径下重跑 noise_floor.py 标定。

退出码：0=正常 / 2=有截图但 n=0（没有任何状态被计分：不再静默产出空均值）/ 1=运行错误。
"""
import argparse
import json
import os
import sys
from fractions import Fraction

import numpy as np
from PIL import Image
from scipy.ndimage import gaussian_filter, sobel

import aggregation_policy as AP
import eval_lib as L
import metric_contract as MC


def load(path, w, h):
    im = Image.open(path).convert('RGB')
    if im.size != (w, h):
        im = im.resize((w, h), Image.LANCZOS)
    return np.asarray(im, dtype=np.float64)


# Limit temporary arrays, not the measured area. Keep the final reduction in
# row-major order so a score on an open threshold cannot move by rounding.
_STRIP_PIXELS = 128 * 1024


def _ssim_map(ga, gb):
    C1, C2 = (0.01 * 255) ** 2, (0.03 * 255) ** 2
    mu1, mu2 = gaussian_filter(ga, 1.5), gaussian_filter(gb, 1.5)
    mu1_sq, mu2_sq, mu12 = mu1 * mu1, mu2 * mu2, mu1 * mu2
    s11 = gaussian_filter(ga * ga, 1.5) - mu1_sq
    s22 = gaussian_filter(gb * gb, 1.5) - mu2_sq
    s12 = gaussian_filter(ga * gb, 1.5) - mu12
    num = (2 * mu12 + C1) * (2 * s12 + C2)
    den = (mu1_sq + mu2_sq + C1) * (s11 + s22 + C2)
    return num[6:-6, 6:-6] / den[6:-6, 6:-6]


def ssim(a, b):
    """标准 SSIM（gaussian 13x13, sigma=1.5, K1=0.01, K2=0.03, L=255），灰度。"""
    ga, gb = a.mean(axis=2), b.mean(axis=2)
    h, w = ga.shape
    if ga.size <= _STRIP_PIXELS or ga.shape != gb.shape or min(h, w) <= 12 or ga.dtype != gb.dtype:
        scores = _ssim_map(ga, gb)
    else:
        # A 13x13 window without any differing input contributes exactly one.
        # Include six pixels on each side of the output strip in the filters.
        scores = np.ones((h - 12, w - 12), dtype=ga.dtype)
        step = max(1, _STRIP_PIXELS // w)
        for y in range(0, h - 12, step):
            rows = slice(y, y + step + 12)
            cols = np.flatnonzero((ga[rows] != gb[rows]).any(axis=0))
            if cols.size:
                left, right = max(0, cols[0] - 12), min(w, cols[-1] + 13)
                scores[y:y + step, left:right - 12] = _ssim_map(
                    ga[rows, left:right], gb[rows, left:right])
    value = float(scores.mean())
    # Clamp only numerical noise in the estimator, never imported measurements.
    return max(-1., min(1., value)) if 1 < abs(value) <= 1 + 1e-12 else value


_loss = None
_lpips_broken = False


def lpips_score(a, b):
    """LPIPS(alex)；依赖不可用返回 None（→ N/A + 披露）。"""
    global _loss, _lpips_broken
    if _lpips_broken:
        return None
    try:
        import torch
        import lpips
        if _loss is None:
            _loss = lpips.LPIPS(net='alex')
        ta = torch.from_numpy(a).permute(2, 0, 1).unsqueeze(0).float() / 127.5 - 1
        tb = torch.from_numpy(b).permute(2, 0, 1).unsqueeze(0).float() / 127.5 - 1
        with torch.no_grad():
            return float(_loss(ta, tb).item())
    except Exception:
        _lpips_broken = True
        return None


def edge_ssim(a, b):
    """参考指标：Sobel 边缘图上的 SSIM（灰度，全分辨率）。

    指标定义 copy 自 单表面对比 visual_scorer.edge_image + global_ssim_gray
    （边缘图 SSIM）；实现按本 skill 全分辨率 numpy/scipy 口径。
    """
    ga, gb = a.mean(axis=2), b.mean(axis=2)
    ea = np.hypot(sobel(ga, axis=0), sobel(ga, axis=1))
    eb = np.hypot(sobel(gb, axis=0), sobel(gb, axis=1))
    return ssim(np.stack([ea] * 3, axis=2), np.stack([eb] * 3, axis=2))


def mean_abs_error(a, b):
    """参考指标：RGB 平均绝对误差 MAE，[0, 255]。"""
    return float(np.abs(a - b).mean())


def mean_color_distance(a, b):
    """参考指标：双端平均 RGB 的欧氏距离（整体色调偏移画像）。"""
    ca, cb = a.mean(axis=(0, 1)), b.mean(axis=(0, 1))
    return float(np.sqrt(((ca - cb) ** 2).sum()))


def height_delta_ratio(path_a, path_b):
    """参考指标：双端原始截图高度差比（resize 前口径）。"""
    with Image.open(path_a) as a, Image.open(path_b) as b:
        ha, hb = a.height, b.height
    return abs(ha - hb) / max(ha, 1)


# ---------------- PixelMatch（mapbox/pixelmatch main 分支口径的 numpy 移植） ----------------
# 色差 = OKLab HyAB 距离（|ΔLr| + √(Δa²+Δb²)，Lr 为 toe-corrected OKLab 亮度，黑白=0..1）；
# threshold（默认 0.1）即最大可接受 HyAB 距离——与 pixelmatch main 的语义一致
# （v5.0.2 及更早版本为 YIQ 平方差口径，数值不可与本口径互比）。
# 抗锯齿探测 = Vysniauskas 2009 邻域亮度分析：3×3 邻域内 gamma 空间 Rec.601 luma 的
# ramp 判定（等值兄弟 ≤2 且同时存在更暗/更亮邻居）+ 双端 hasManySiblings 校验；
# 被判 AA 的超阈值像素不计数（aaIgnored 披露）。截图为不透明 RGB，透明混合通道不适用。
# Decode both sRGB branches in the same dimensionless [0, 1] range.
_SRGB = np.arange(256, dtype=np.float64) / 255.0
_SRGB_LIN = np.where(_SRGB <= 0.04045, _SRGB / 12.92, ((_SRGB + 0.055) / 1.055) ** 2.4)
_LMS_MAT = np.array([[0.4122214708, 0.5363325363, 0.0514459929],
                     [0.2119034982, 0.6806995451, 0.1073969566],
                     [0.0883024619, 0.2817188376, 0.6299787005]])
_OKLAB_L = np.array([0.2104542553, 0.7936177850, -0.0040720468])
_OKLAB_AB = np.array([[1.9779984951, -2.4285922050, 0.4505937099],
                      [0.0259040371, 0.7827717662, -0.8086757660]])
_TOE_K1, _TOE_K2 = 0.206, 0.03
_TOE_K3 = (1.0 + _TOE_K1) / (1.0 + _TOE_K2)
_LUMA601 = np.array([0.29889531, 0.58662247, 0.11448223])
_AA_OFFSETS = ((-1, -1), (0, -1), (1, -1), (-1, 0), (1, 0), (-1, 1), (0, 1), (1, 1))
_AA_CHUNK = 200_000


def _oklab(a):
    """sRGB [0..255] → (Lr, A, B)；Lr 为 toe-corrected OKLab 亮度（黑=0，白=1）。"""
    lin = _SRGB_LIN[np.clip(a, 0, 255).astype(np.int64)]
    lms = np.cbrt(np.einsum('...c,kc->...k', lin, _LMS_MAT))
    L = np.einsum('...c,c->...', lms, _OKLAB_L)
    x = _TOE_K3 * L - _TOE_K1
    Lr = 0.5 * (x + np.sqrt(x * x + 4.0 * _TOE_K2 * _TOE_K3 * L))
    ab = np.einsum('...c,kc->...k', lms, _OKLAB_AB)
    return Lr, ab[..., 0], ab[..., 1]


def _rgb_key(a):
    """不透明 RGB 的精确相等键（等价 JS 的整像素相等比较，供 AA sibling 判定）。"""
    q = np.clip(a, 0, 255).astype(np.int64)
    return (q[..., 0] << 16) | (q[..., 1] << 8) | q[..., 2]


def _has_many_siblings_vec(key, rows, cols, h, w):
    """3×3 邻域内与中心整像素相等的兄弟数 > 2（含图像边缘补偿；JS hasManySiblings）。"""
    if len(rows) == 0:
        return np.zeros(0, bool)
    val = key[rows, cols]
    zeroes = ((rows == 0) | (rows == h - 1) | (cols == 0) | (cols == w - 1)).astype(np.int64)
    for dx, dy in _AA_OFFSETS:
        nx, ny = cols + dx, rows + dy
        valid = (nx >= 0) & (nx < w) & (ny >= 0) & (ny < h)
        zeroes += (valid & (key[np.clip(ny, 0, h - 1), np.clip(nx, 0, w - 1)] == val)).astype(np.int64)
    return zeroes > 2


def _antialiased_vec(key1, lum1, key2, lum2, rows, cols, h, w):
    """Vysniauskas 2009 AA 探测（JS antialiased 的向量化移植；img1=中心图，img2=对照图）。"""
    n = len(rows)
    if n == 0:
        return np.zeros(0, bool)
    out = np.zeros(n, bool)
    c_lum = lum1[rows, cols]
    edge = (rows == 0) | (rows == h - 1) | (cols == 0) | (cols == w - 1)
    zeroes = edge.astype(np.int64)
    deltas, nxs, nys, valids = [], [], [], []
    for dx, dy in _AA_OFFSETS:
        nx, ny = cols + dx, rows + dy
        valid = (nx >= 0) & (nx < w) & (ny >= 0) & (ny < h)
        nxc, nyc = np.clip(nx, 0, w - 1), np.clip(ny, 0, h - 1)
        d = np.where(valid, c_lum - lum1[nyc, nxc], 0.0)
        deltas.append(d)
        nxs.append(nxc)
        nys.append(nyc)
        valids.append(valid)
        zeroes += (valid & (d == 0)).astype(np.int64)
    D, V = np.stack(deltas), np.stack(valids)
    idx = np.arange(n)
    # ramp 判据：等值兄弟 ≤2，且同时存在更亮（delta<0）与更暗（delta>0）的邻居
    neg, pos = V & (D < 0), V & (D > 0)
    cand = (zeroes <= 2) & neg.any(axis=0) & pos.any(axis=0)
    if not cand.any():
        return out
    ci = idx[cand]
    Dn = np.where(neg, D, 0.0)
    Dp = np.where(pos, D, 0.0)
    k_min = np.argmin(Dn[:, cand], axis=0)
    k_max = np.argmax(Dp[:, cand], axis=0)
    NX, NY = np.stack(nxs), np.stack(nys)
    min_x, min_y = NX[k_min, ci], NY[k_min, ci]
    max_x, max_y = NX[k_max, ci], NY[k_max, ci]
    res = (_has_many_siblings_vec(key1, min_y, min_x, h, w)
           & _has_many_siblings_vec(key2, min_y, min_x, h, w)) \
        | (_has_many_siblings_vec(key1, max_y, max_x, h, w)
           & _has_many_siblings_vec(key2, max_y, max_x, h, w))
    out[cand] = res
    return out


def _above_threshold(a, b, threshold):
    Lr1, A1, B1 = _oklab(a)
    Lr2, A2, B2 = _oklab(b)
    dL, dA, dB = Lr1 - Lr2, A1 - A2, B1 - B2
    return np.abs(dL) + np.sqrt(dA * dA + dB * dB) > threshold


def _aa_count(a, b, rows, cols):
    h, w = a.shape[:2]
    key1, key2 = _rgb_key(a), _rgb_key(b)
    lum1 = np.einsum('...c,c->...', a, _LUMA601)
    lum2 = np.einsum('...c,c->...', b, _LUMA601)
    count = 0
    for s in range(0, len(rows), _AA_CHUNK):
        r, c = rows[s:s + _AA_CHUNK], cols[s:s + _AA_CHUNK]
        aa = (_antialiased_vec(key1, lum1, key2, lum2, r, c, h, w)
              | _antialiased_vec(key2, lum2, key1, lum1, r, c, h, w))
        count += int(aa.sum())
    return count


def pixelmatch_metrics(a, b, threshold=0.1):
    """PixelMatch 差异像素统计（OKLab HyAB 口径；a/b 为同尺寸不透明 RGB float 0-255）。

    输出：diffPixels（超阈值且未被 AA 探测豁免）/ checkedPixels / ratio（核心判定项，
    越小越一致）/ aaIgnored（被抗锯齿探测豁免的像素数）/ threshold。
    与 MSE/PSNR 的差异：HyAB 感知色差 + 阈值 + AA 探测天然吸收边缘 1~2 灰阶抖动，
    而 MSE 会把这类噪声等权放大。"""
    if a.shape != b.shape:
        raise ValueError('pixelmatch: 两图尺寸不一致（%s vs %s）' % (a.shape, b.shape))
    h, w = a.shape[:2]
    checked = int(h * w)
    if checked == 0:
        return {'diffPixels': 0, 'checkedPixels': 0, 'ratio': None, 'aaIgnored': 0,
                'threshold': threshold}
    if np.array_equal(a, b):
        return {'diffPixels': 0, 'checkedPixels': checked, 'ratio': 0.0, 'aaIgnored': 0,
                'threshold': threshold}
    # Only changed RGB triples can exceed a nonnegative distance threshold.
    # Anti-alias checks still see both ORIGINAL images, including the two
    # neighboring rows needed by the ramp and sibling tests across a strip.
    step = max(1, _STRIP_PIXELS // w)
    candidates = aa_n = 0
    for y in range(0, h, step):
        end = min(h, y + step)
        x1, x2 = a[y:end], b[y:end]
        changed = (x1[..., 0] != x2[..., 0])
        for channel in (1, 2):
            changed |= x1[..., channel] != x2[..., channel]
        if threshold < 0:
            changed.fill(True)
        if not changed.any():
            continue
        if changed.sum() < changed.size // 2:
            rows, cols = np.nonzero(changed)
            above = _above_threshold(x1[rows, cols], x2[rows, cols], threshold)
            rows, cols = rows[above], cols[above]
        else:
            rows, cols = np.nonzero(_above_threshold(x1, x2, threshold))
        if not len(rows):
            continue
        candidates += len(rows)
        top, bottom = max(0, y - 2), min(h, end + 2)
        left, right = max(0, cols.min() - 2), min(w, cols.max() + 3)
        aa_n += _aa_count(a[top:bottom, left:right], b[top:bottom, left:right],
                          rows + (y - top), cols - left)
    diff_n = candidates - aa_n
    return {'diffPixels': diff_n, 'checkedPixels': checked,
            'ratio': diff_n / checked,
            'aaIgnored': int(aa_n), 'threshold': threshold}


def pixelmatch_verdict(ratio, ssim, ssim_thr=0.95, warn_ratio=0.005, fail_ratio=0.008):
    """逐状态判定（methodology §3.11）：ratio 为主判项，SSIM 为结构伴随判据。

    P1 ratio==0 → PASS（感知层面无差异，SSIM 不再一票否决）
    P2 ratio ≥ fail_ratio(0.8%) → FAIL
    P3 warn_ratio(0.5%) ≤ ratio < fail_ratio 且 SSIM < ssim_thr → FAIL（伴随结构异常）
    P4 warn_ratio ≤ ratio < fail_ratio 且 SSIM ≥ ssim_thr → WARN
    P5 0 < ratio < warn_ratio → PASS（阈值内噪声）
    """
    return MC.pixel_verdict(ratio, ssim, ssim_thr, warn_ratio, fail_ratio)


def _pixel_ratio(pm):
    return Fraction(pm['diffPixels'], pm['checkedPixels']) if pm and pm['checkedPixels'] else None


# 分带定义（比例区间 → 带名）；copy 自 单表面对比 visual_scorer.BAND_DEFS
BAND_DEFS = [
    ('顶部应用区', 0.00, 0.18),
    ('上部内容区', 0.18, 0.38),
    ('中部内容区', 0.38, 0.66),
    ('下部内容区', 0.66, 0.86),
    ('底部区域', 0.86, 1.00),
]


def band_reference_metrics(a, b):
    """参考指标：纵向五带分带指标（copy 自 单表面对比 分带口径，全分辨率实现）。

    每带计算 SSIM / Edge SSIM / MAE / 均色差，把整页像素差异定位到纵向区域；
    不计入 S_pixel，只随证据披露。"""
    h = min(a.shape[0], b.shape[0])
    out = []
    for name, r0, r1 in BAND_DEFS:
        y0, y1 = int(h * r0), min(h, max(int(h * r0) + 1, int(h * r1)))
        if y1 <= y0:
            continue
        ba, bb = a[y0:y1], b[y0:y1]
        out.append({'name': name, 'yRangePx': [y0, y1],
                    'ssim': round(ssim(ba, bb), 5),
                    'edgeSsim': round(edge_ssim(ba, bb), 5),
                    'mae': round(mean_abs_error(ba, bb), 2),
                    'colorDist': round(mean_color_distance(ba, bb), 2)})
    return out


def run(cfg_path, no_lpips=None, viewport=None):
    """lib 入口：等价 CLI（main 的参数化形式）；写盘与 CLI 完全一致。
    四组分类指标脚本（metrics_*.py）经此入口调用实现计算复用与双写。
    """
    _DEFAULTS = {'no_lpips': False, 'viewport': '1080x2400'}
    args_config = cfg_path
    args_no_lpips = no_lpips if no_lpips is not None else _DEFAULTS.get('no_lpips')
    args_viewport = viewport if viewport is not None else _DEFAULTS.get('viewport')
    cfg = L.load_config(args_config)
    dirs = L.out_dirs(cfg)
    canvas = L.geometry.viewport([int(x) for x in args_viewport.split('x')])
    thr = MC.thresholds(cfg)
    pm_thr, ssim_thr = thr['pixelmatch'], thr['ssim']
    pm_warn, pm_fail = thr['pixelmatchWarnRatio'], thr['pixelmatchFailRatio']

    rows = []
    # [用户确认口径·不可比不计算] 可计分门（comparability-gate）判 N/A 的状态不参与指标计算：
    # 只留 na 行披露（含 gate 原因码），不产出 ssim/verdict 等任何计算值，不进任何 summary 均值。
    # 门回执缺失（未跑门）时按裁剪前置自检兜底：非 page 态主体空白/缺图（crop 兜底 full-frame
    # 的 blank/missing 类 reason）同样只披露不计算——空白对整图比较会产出 SSIM=1/ratio=0 的
    AP.by_state(cfg.get('stateMatrix', []))
    page_checks = (cfg.get('comparabilityGate') or {}).get('pageChecks')
    _gate = {}
    if cfg.get('handoffProtocol'):
        from handoff_evidence import current_gate
        _gate = current_gate(cfg)
    else:
        parent = os.path.dirname(os.path.normpath(dirs['root']))
        locations = [parent] if page_checks else [
            dirs['root'], os.path.dirname(os.path.abspath(args_config or '')), parent]
        for location in locations:
            path = os.path.join(location, 'receipts', 'comparability-gate.json')
            if os.path.exists(path):
                with open(path, encoding='utf-8') as stream:
                    _gate = L.load_evidence(stream.read())
                break
    gate_rows = AP.by_state(_gate.get('rows') or [])
    for item in _gate.get('na') or []:
        name = item if isinstance(item, str) else item.get('state')
        gate_rows.setdefault(name, {})['verdict'] = 'N/A'
    import page_evidence
    page_evidence.verify_inputs(cfg, gate_rows, dirs)
    _nonpage_ff_reasons = ('subject-blank-one-end', 'source-png-or-tree-missing',
                           'target-png-or-tree-missing')
    states = L.states_of(cfg, args_config)
    # A separate gate is required for each requested final frame. Keep these rows
    # out of the original page summary, just as for the DOM diagnostics.
    extra = []
    if cfg.get('handoffProtocol'):
        planned = {r['state'] for r in cfg.get('metricPlan', {}).get('rules', [])
                   if r['dimension'] == 'UI' and r['scope'] == 'state'
                   and r['selector'].get('frame') == 'after'}
        extra = [s+'#after' for s in states if s in planned and s+'#after' in gate_rows]
    for st in states + extra:
        pa, pb = L.shot_path(dirs['source'], st), L.shot_path(dirs['target'], st)
        if not (os.path.exists(pa) and os.path.exists(pb)):
            rows.append({'state': st, 'na': 'MISSING_SCREENSHOT'})
            print(f'{st}: MISSING')
            continue
        if (page_checks or cfg.get('handoffProtocol')) and st not in gate_rows:
            rows.append({'state': st, 'na': 'MISSING_COMPARABILITY_GATE'})
            continue
        try:
            crop = L.subject_crop_box(cfg, st, dirs)
        except (ValueError, OSError) as err:
            rows.append({'state': st, 'na': 'CAPTURE_SPACE_MISMATCH', 'detail': str(err)})
            continue
        _st_unit = crop.get('unit') or L.state_unit(cfg, st, dirs)
        _gate_v = (gate_rows.get(st) or {}).get('verdict')
        _crop_reason = crop.get('reason') or ''
        _unresolved = (_st_unit != 'page'
                       and (crop.get('mode') == 'full-frame')
                       and _crop_reason in _nonpage_ff_reasons)
        if _gate_v == 'N/A' or _unresolved:
            _codes = [x.get('code') for x in ((gate_rows.get(st) or {}).get('reasons') or [])]
            _why = ('；'.join(c for c in _codes if c)) or (
                'NOT_COMPARABLE_SUBJECT_BLANK（门回执缺失，裁剪自检兜底：%s）' % _crop_reason)
            rows.append({'state': st, 'na': _why,
                         'crop': {'mode': crop.get('mode'), 'box': None, 'boxes': crop.get('boxes'),
                                  'compare': None, 'subjectDelta': crop.get('subjectDelta'),
                                  'areaRatio': crop.get('areaRatio'), 'reason': crop.get('reason'),
                                  'contentBand': crop.get('contentBand'),
                                  'contentBands': crop.get('bands'),
                                  'bandMismatch': crop.get('bandMismatch')}})
            print(f'{st}: NA 不可比（{_why}）——只披露不计算')
            continue
        with Image.open(pa) as ia, Image.open(pb) as ib:
            sizes = {'source': list(ia.size), 'target': list(ib.size)}
        # Keep synchronized app pixels native unless the caller requests a
        # comparison canvas. In every other case, scale image and ROI together.
        use_native = viewport is None and crop.get('preCropped') and sizes['source'] == sizes['target']
        w, h = sizes['source'] if use_native else canvas
        crop = L.comparison_crop(crop, sizes, [w, h])
        full_a, full_b = load(pa, w, h), load(pb, w, h)
        cand = []
        for rg in L.score_candidates(full_a, full_b, crop, cfg):
            a, b, meta = rg['a'], rg['b'], rg['meta']
            if a is None or not L.has_ssim_window(a):
                reason = 'SUBJECT_OVERLAP_TOO_SMALL' if a is None else 'NO_VALID_SSIM_WINDOW'
                cand.append({'na': reason, 'ssim': -1.0, 'meta': meta,
                             'lpips': None, 'pixelmatch': None, 'bands': None, 'box': None})
                continue
            mse = float(((a - b) ** 2).mean())
            psnr = float(10 * np.log10(255 ** 2 / mse)) if mse > 0 else 999.0
            s_ = MC.checked_value('ssim', ssim(a, b))
            lp = None if args_no_lpips or min(a.shape[0], a.shape[1]) < 64 else lpips_score(a, b)
            if lp is not None:
                MC.checked_value('lpips', lp)
            pm = pixelmatch_metrics(a, b, pm_thr)
            verdict, rule = pixelmatch_verdict(_pixel_ratio(pm), s_, ssim_thr, pm_warn, pm_fail)
            cand.append({'verdict': verdict, 'verdictRule': rule, 'ssim': s_, 'mse': mse, 'psnr': psnr, 'lpips': lp,
                         'pixelmatch': pm,
                         'edgeSsim': edge_ssim(a, b), 'mae': mean_abs_error(a, b),
                         'colorDist': mean_color_distance(a, b),
                         'bands': band_reference_metrics(a, b), 'box': meta.get('box'), 'meta': meta})
        # 最差框：ssim 最低者（其余指标随同一框取值，保持同一行内自洽）
        worst = min(cand, key=lambda c: (not c.get('na'), c['ssim']))
        sd = crop.get('subjectDelta')
        sd_s = ''
        if sd:
            sd_s = ' SubjectΔ(dx,dy,dw,dh)=(%+d,%+d,%+d,%+d)' % (sd['dx'], sd['dy'], sd['dw'], sd['dh'])
        if worst.get('na'):
            # own 口径下两端主体框交集过小：尺寸相差悬殊，像素指标无意义 → NA 留分母
            print(f'{st}: NA {worst["na"]}（两端主体框交集过小）{sd_s}')
            rows.append({'state': st, 'na': worst['na'],
                         'crop': {'mode': crop.get('mode'), 'box': None, 'boxes': crop.get('boxes'),
                                  'compare': worst['meta'].get('compare'),
                                  'subjectDelta': sd, 'areaRatio': crop.get('areaRatio'),
                                  'reason': crop.get('reason'),
                                  'contentBand': crop.get('contentBand'),
                                  'contentBands': crop.get('bands'),
                                  'bandMismatch': crop.get('bandMismatch')}})
            continue
        s, mse, psnr, lp, es, mae_v, cd_v = (worst['ssim'], worst['mse'], worst['psnr'], worst['lpips'],
                                             worst['edgeSsim'], worst['mae'], worst['colorDist'])
        hdr = height_delta_ratio(pa, pb)          # 参考指标取双端原始尺寸（裁剪前）
        lp_s = f' LPIPS={lp:.4f}' if lp is not None else ' LPIPS=NA'
        pm = worst.get('pixelmatch')
        vd, vrule = worst['verdict'], worst['verdictRule']
        pm_s = (' PM ratio=%s(%d/%d) aa=%d' % (pm['ratio'], pm['diffPixels'],
                                                pm['checkedPixels'], pm['aaIgnored'])
                ) if pm else ' PM=NA'
        print(f'{st}: SSIM={s:.4f} MSE={mse:.1f} PSNR={psnr:.2f}{lp_s}{pm_s} 判定={vd} '
              f'Edge={es:.4f} MAE={mae_v:.2f} ColorDist={cd_v:.2f} HΔ={hdr:.4f}{sd_s}')
        rows.append({'state': st, 'ssim': s, 'mse': mse, 'psnr': psnr,
                     'pixelmatch': pm,
                     **({'verdict': vd, 'verdictRule': vrule} if vd else {}),
                     'edgeSsim': round(es, 5), 'mae': round(mae_v, 2),
                     'colorDist': round(cd_v, 2),
                     'heightDeltaRatio': round(hdr, 4),
                     'bands': worst['bands'],
                     'crop': {'selection': 'min-ssim', 'mode': worst['meta'].get('mode'), 'box': worst['meta'].get('box'),
                               'coordinateSpace': 'comparison', 'rectFormat': 'xywh', 'unit': 'px',
                               'artifactViewports': sizes, 'comparisonViewport': [w, h],
                               'boxes': worst['meta'].get('boxes'),
                               'diffAreaRatio': worst['meta'].get('diffAreaRatio'),
                               'compare': worst['meta'].get('compare'),
                               'subjectDelta': sd, 'areaRatio': crop.get('areaRatio'),
                               'reason': crop.get('reason'),
                               'contentBand': crop.get('contentBand'),
                               'contentBands': crop.get('bands'),
                               'bandMismatch': crop.get('bandMismatch'),
                               'perBox': [{k: c[k] for k in ('box', 'ssim', 'mse', 'psnr', 'lpips',
                                                              'pixelmatch', 'verdict', 'verdictRule')}
                                          for c in cand]},
                     **({'lpips': lp} if lp is not None else {'lpipsNA': True})})
    after_rows = rows[len(states):]
    rows = rows[:len(states)]
    valid = [r for r in rows if 'ssim' in r]
    ref_keys = {'edgeSsim': 'edgeSsimMean', 'mae': 'maeMean',
                'colorDist': 'colorDistMean', 'heightDeltaRatio': 'heightDeltaMean'}
    summary = {
        'n': len(valid), 'na': len(rows) - len(valid),
        'ssimMean': L.raw_mean([r['ssim'] for r in valid]) if valid else None,
        'mseMean': L.raw_mean([r['mse'] for r in valid]) if valid else None,
        'psnrMean': L.raw_mean([r['psnr'] for r in valid]) if valid else None,
        'ssimGtThr': sum(MC.passes(r['ssim'], MC.operator_for('ssim'), ssim_thr) for r in valid),
        'lpipsNa': sum('lpips' not in r for r in valid),
        'thresholds': thr,
    }
    summary['ssimGeThr'] = summary['ssimGtThr']  # historical key always counted strict passes
    # 参考指标均值（参考口径，不计入 S_pixel；与 单表面对比 降采样口径不可互比）
    for rk, sk in ref_keys.items():
        vals = [r[rk] for r in valid if r.get(rk) is not None]
        if vals:
            summary[sk] = round(float(np.mean(vals)), 5 if rk == 'edgeSsim' else 4)
    cc = L.crop_cfg(cfg)
    if cc['cropTo'] == 'none':
        summary['cropNote'] = ('指标在整图上计算（normalization.cropTo=none，整图旧口径）；'
                               'heightDeltaRatio 取双端原始尺寸')
    elif cc['scoreAlign'] == 'own':
        summary['cropNote'] = ('指标在各端自身主体框的左上角对齐交集上计算（normalization.cropTo=%s，'
                               'crop.scoreAlign=own；逐状态见 row.crop）；两端主体框的位置/尺寸差见 '
                               'row.crop.subjectDelta 与 summary.subjectDelta，不计入分数' % cc['cropTo'])
    elif cc['scoreAlign'] == 'diff-bbox':
        summary['cropNote'] = ('指标在双端像素差非全 0 的包围盒（diff-bbox，首/末非零行/列；'
                               '先剔状态栏内容带）上计算，双端同一坐标同一框（'
                               'crop.scoreAlign=diff-bbox；逐状态见 row.crop）；'
                               '差异区外完全一致的边缘不参与指标；双端逐像素一致回退整图、'
                               '差异区过小回退主体并集框（row.crop.reason）；'
                               'heightDeltaRatio 仍取双端原始尺寸')
    else:
        summary['cropNote'] = ('指标在双端主体外接框并集上计算（normalization.cropTo=%s，'
                               'crop.scoreAlign=union；逐状态见 row.crop）；'
                               'heightDeltaRatio 仍取双端原始尺寸' % cc['cropTo'])
    if cc['cropTo'] != 'none':
        summary['subjectDelta'] = L.subject_delta_summary(
            {r['state']: (r.get('crop') or {}).get('subjectDelta') for r in valid}, cfg)
        summary['fallbackToFullScreen'] = sorted(r['state'] for r in valid
                                                 if (r.get('crop') or {}).get('mode') == 'full-frame')
        summary['thresholdBasis'] = L.threshold_basis(cfg, dirs['metrics'])
    summary['refNote'] = ('edgeSsim/mae/colorDist/heightDeltaRatio/bands 为参考指标：只计算与披露，'
                          '不计入 S_pixel 预注册公式；全分辨率口径，与 单表面对比 '
                          '≤512px 降采样同名指标不可直接互比；分带定义 copy 自其 BAND_DEFS')
    lps = [r['lpips'] for r in valid if 'lpips' in r]
    if lps:
        summary['lpipsMean'] = L.raw_mean(lps)
        summary['lpipsLtThr'] = sum(MC.passes(v, MC.operator_for('lpips'), thr['lpips']) for v in lps)
    pms = [r['pixelmatch']['ratio'] for r in valid if r.get('pixelmatch')]
    if pms:
        summary['pixelmatchRatioMean'] = L.raw_mean(pms)
        summary['aaIgnoredMean'] = round(float(np.mean(
            [r['pixelmatch']['aaIgnored'] for r in valid if r.get('pixelmatch')])), 1)
        summary['pixelmatchLtWarn'] = sum(MC.passes(_pixel_ratio(r['pixelmatch']), '<', pm_warn)
                                          for r in valid if r.get('pixelmatch'))
    # Reuse the same gate that controlled measurement, including the verified handoff.
    if _gate:
        _cmp = [r for r in valid if gate_rows.get(r['state'], {}).get('verdict') != 'N/A']
        if _cmp:
            _lp = [r['lpips'] for r in _cmp if r.get('lpips') is not None]
            _pmr = [r['pixelmatch']['ratio'] for r in _cmp if r.get('pixelmatch')]
            summary['comparableOnly'] = {
                'n': len(_cmp),
                'ssimMean': L.raw_mean([r['ssim'] for r in _cmp]),
                'lpipsMean': L.raw_mean(_lp) if _lp else None,
                'lpipsNa': len(_cmp) - len(_lp),
                'pixelmatchRatioMean': L.raw_mean(_pmr) if _pmr else None,
                'verdictCounts': {v: sum(1 for r in _cmp if r.get('verdict') == v)
                                  for v in ('PASS', 'WARN', 'FAIL')},
                'source': 'handoffSnapshot' if cfg.get('handoffProtocol') else 'receipts/comparability-gate.json',
            }
    summary['verdictCounts'] = {v: sum(1 for r in valid if r.get('verdict') == v)
                                for v in ('PASS', 'WARN', 'FAIL')}
    summary['pmNote'] = ('pixelmatch = 差异像素比（mapbox/pixelmatch main 分支 OKLab HyAB 口径的'
                         'numpy 移植：|ΔLr|+√(Δa²+Δb²) > threshold(默认0.1) 判差异像素，'
                         'Vysniauskas 2009 邻域亮度分析豁免抗锯齿像素并计 aaIgnored）；'
                         '逐状态判定规则 P1–P5 见 methodology §3.11（warn=%.3g / fail=%.3g / '
                         'ssim=%.2g，均可经 thresholds.pixelmatch{,WarnRatio,FailRatio,ssim} 配置）；'
                         '与 v5.0.2 及更早的 YIQ 平方差口径数值不可互比；不进 S_pixel 预注册公式'
                         % (pm_warn, pm_fail, ssim_thr))
    payload = {'perState': rows, 'summary': summary}
    if after_rows:
        payload['afterStates'] = after_rows
    return payload

def _write(cfg_path, payload, run_ctx=None):
    """写盘（CLI 兼容双写）：payload=compute() 产物；run_ctx=run 的上下文
    （rows/valid/states 等，用于空结果 fail-closed 诊断）。分类脚本第 4 步起不再
    调用本函数——分类 JSON 为唯一产物；本函数保留给 CLI（pixel_metrics.py 直跑=
    调试/老轮次重出报告场景）。"""
    cfg = L.load_config(cfg_path)
    dirs = L.out_dirs(cfg)
    out = f'{dirs["metrics"]}/pixel-metrics.json'
    json.dump(payload, open(out, 'w'), ensure_ascii=False, indent=1)
    print(json.dumps(payload.get('summary') or {}, ensure_ascii=False))
    L.warn_stray_metrics(cfg)
    ctx = run_ctx or {}
    if ctx.get('valid') is False:
        have = ctx.get('haveShots', 0)
        print('FAIL pixel-metrics n=0：%d 个状态无一计分（截图存在 %d 张）；'
              '空均值不是结果，先查可计分门禁与截图'
              % (ctx.get('nRows', 0), have), file=sys.stderr)
        return 2
    return 0


def compute(cfg_path, no_lpips=None, viewport=None):
    """纯计算入口（不写盘）：返回 {'perState', 'summary'}。
    四组分类指标脚本（metrics_perceptual.py）调用本入口——计算复用、零旧文件写入。"""
    return run(cfg_path, no_lpips=no_lpips, viewport=viewport)




def main():
    ap = argparse.ArgumentParser()
    ap.add_argument('--config', required=True)
    ap.add_argument('--no-lpips', action='store_true')
    ap.add_argument('--viewport', help='Comparison canvas WxH (native for synced App Content, otherwise 1080x2400)')
    args = ap.parse_args()
    payload = run(args.config, no_lpips=args.no_lpips, viewport=args.viewport)
    sys.exit(_write(args.config, payload))


if __name__ == '__main__':
    sys.exit(main())
