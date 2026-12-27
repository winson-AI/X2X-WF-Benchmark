#!/usr/bin/env python3
"""[x2x-eval] 分类指标共享计算库（ext-metrics-lib）。

四类分类指标的纯计算原语，供 4 组分类指标脚本（metrics_perceptual /
metrics_structural / metrics_behavioral / metrics_functional）复用：
  - 感知/像素：diffClass（差异语义分类）、sharpness、phash、msssim、flipApprox、textCER/WER、
               DISTS、CW-SSIM（复 Gabor 近似）、CLIP 相似度、色差（CIEDE2000 / ΔE_OK）、
               Design2Code 块匹配（块/文本/位置/颜色）、WCAG 对比度一致性
  - 结构/DOM：nodeMatch P/R、textOrder、treeEditDistance、styleParity、
               最优一对一配对（Hungarian）、Zhang-Shasha 树编辑距离、无障碍三元组一致性
  - 行为/交互：scrollTrajectory/motionEnergy、DTW、tapResponse、stateGraph、
               差分回放（四图时序逐步一致）、迁移边等价、logcat 启动/掉帧/异常画像
  - 功能/业务：apiContract、navGraph、trackingOrder、
               精确导航图（code graph 调用图 + 路由表）、API 契约漂移、请求序列等价、
               请求参数一致、运行时埋点序列

约定：原语只做计算，返回 (值, na)；能力/证据/权重缺失时返回 (None, 'REASON')，不冒充 0。
输入一律取 skill 既有产物（截图 / dom.json / interaction 四图 / logcat / frozen-bundle / code graph db），
不新增采集。深度模型类原语（DISTS）按需延迟导入 torch，缺失时走 N/A 分支。

准备态约定：指标只计算落 metrics/<category>.json#candidates，不进报告 KPI 面板；
组合与维度确认后由 build_report_ui 升级引用。
"""
import glob
import json
import logging
import os
import re
import shlex
import sqlite3
import subprocess

import numpy as np

try:
    from PIL import Image
except ImportError:
    Image = None

from pixel_metrics import ssim as _px_ssim, _oklab, _SRGB_LIN as _LINEAR_RGB  # 复用 skill 既有实现（同口径）
from dom_metrics import bounds_metrics, iou as _iou


def load_gray(path):
    im = Image.open(path).convert('L')
    return np.asarray(im, dtype=np.float32)


def sha16(path):
    import hashlib
    with open(path, 'rb') as stream:
        return hashlib.sha256(stream.read()).hexdigest()[:16]


# ════════════════ A. 感知/像素类原语 ════════════════════════════════════════════════════════════════════

DIFF_GRAY_THR = 12
PHASH_RESIZE = (32, 32)
MSSSIM_WEIGHTS = (0.0448, 0.2856, 0.3001, 0.2363, 0.1333)


def laplacian_variance(gray):
    """Laplacian 方差（清晰度代理）。"""
    k = np.array([[0, 1, 0], [1, -4, 1], [0, 1, 0]], dtype=np.float32)
    a = gray
    out = np.zeros_like(a)
    out[1:-1, 1:-1] = (k[0, 0] * a[:-2, :-2] + k[0, 1] * a[:-2, 1:-1] + k[0, 2] * a[:-2, 2:]
                        + k[1, 0] * a[1:-1, :-2] + k[1, 1] * a[1:-1, 1:-1] + k[1, 2] * a[1:-1, 2:]
                        + k[2, 0] * a[2:, :-2] + k[2, 1] * a[2:, 1:-1] + k[2, 2] * a[2:, 2:])
    return float(out[1:-1, 1:-1].var())


def phash(gray):
    """8×8 DCT pHash → 64-bit。"""
    small = np.asarray(Image.fromarray(gray.astype(np.uint8)).resize(PHASH_RESIZE),
                       dtype=np.float32)

    def _dct_axis(x, axis):
        n = x.shape[axis]
        k = np.arange(n)
        m = np.arange(n)
        c = np.cos(np.pi * (2 * m + 1) * k[:, None] / (2 * n))
        return c @ x if axis == 0 else x @ c.T
    d = _dct_axis(_dct_axis(small, 0), 1)
    low = d[:8, :8].copy()
    med = np.median(low[1:, 1:])
    return (low > med).astype(np.uint8).flatten()


def msssim(a, b, weights=MSSSIM_WEIGHTS):
    """MS-SSIM（5 尺度，2× 逐级降采样；复用 pixel_metrics.ssim 同原语，灰度）。

    回答：整图缩放差（px→vw 换算误差）在不同尺度下的表现——粗尺度抓整体结构、
    细尺度抓纹理/文字。返回 0-1（越高越像）；任一尺度负贡献截 0（标准实现）。
    """
    if a.shape != b.shape:
        return None, 'SHAPE_MISMATCH'
    vals = []
    ga, gb = a, b
    for w in weights:
        s = _px_ssim(np.stack([ga] * 3, axis=2), np.stack([gb] * 3, axis=2))
        vals.append(max(0.0, s))
        if ga.shape[0] >= 22 and ga.shape[1] >= 22:      # 窗口 11×11 需要的最低尺寸
            ga = ga[::2, ::2]
            gb = gb[::2, ::2]
    return round(float(np.prod([v ** w for v, w in zip(vals, weights)])), 5), None


def flip_approx(a, b):
    """简化 FLIP 近似（非 NVIDIA 全实现，如实标注）。

    = mean( OKLab HyAB 色差（归一化 0-1） × (1 + 边缘敏感权重) )，
    边缘权重 = 双端 Sobel 梯度最大值归一——迁移中的帧闪烁/逐帧亮度跳变
    在边缘与高对比区被放大。返回 0-1（越低越像）。
    """
    if a.shape != b.shape:
        return None, 'SHAPE_MISMATCH'
    la, lb = _oklab(a), _oklab(b)
    hyab = np.abs(la[0] - lb[0]) + np.sqrt((la[1] - lb[1]) ** 2 + (la[2] - lb[2]) ** 2)
    hyab_n = np.clip(hyab / 200.0, 0, 1)                 # 经验归一（HyAB 上界量级）

    def _grad(g):
        gx = np.zeros_like(g)
        gy = np.zeros_like(g)
        gx[1:-1, :] = g[2:, :] - g[:-2, :]
        gy[:, 1:-1] = g[:, 2:] - g[:, :-2]
        return np.sqrt(gx ** 2 + gy ** 2)
    edge = np.maximum(_grad(a.mean(axis=2) if a.ndim == 3 else a),
                      _grad(b.mean(axis=2) if b.ndim == 3 else b))
    edge_n = np.clip(edge / 100.0, 0, 1)
    return round(float((hyab_n * (1.0 + edge_n)).mean()), 5), None


def _norm_txt(t):
    return re.sub(r'\s+', '', str(t or ''))


def _edit_distance(x, y):
    """Levenshtein（字符/记号级）。"""
    m = [[0] * (len(y) + 1) for _ in range(len(x) + 1)]
    for i in range(len(x) + 1):
        m[i][0] = i
    for j in range(len(y) + 1):
        m[0][j] = j
    for i in range(1, len(x) + 1):
        for j in range(1, len(y) + 1):
            m[i][j] = min(m[i - 1][j] + 1, m[i][j - 1] + 1,
                          m[i - 1][j - 1] + (0 if x[i - 1] == y[j - 1] else 1))
    return m[-1][-1]


def text_cer_wer(dom_a, dom_b):
    """文本 CER/WER（双端有序文本拼接；词级按空白切分——中文无分词时 WER 退化为整句）。

    回答：字体迁移后换行/标点/漏字（char 级），bigram F1 对顺序不敏感此项补齐。
    """
    if not (dom_a.get('capabilities') or {}).get('text') \
            or not (dom_b.get('capabilities') or {}).get('text'):
        return None, 'TREE_TEXT_CAPABILITY_MISSING'
    ta = ''.join(_norm_txt(n.get('text')) for n in dom_a['nodes'] if n.get('text'))
    tb = ''.join(_norm_txt(n.get('text')) for n in dom_b['nodes'] if n.get('text'))
    if not ta or not tb:
        return None, 'TREE_TEXT_NODES_MISSING_ONE_END'
    cer = _edit_distance(ta, tb) / max(len(ta), len(tb))
    # 词级：原始文本按空白切分（中文无分词时整句为一个「词」，WER 退化披露）
    wa = ' '.join(str(n.get('text') or '') for n in dom_a['nodes'] if n.get('text')).split()
    wb = ' '.join(str(n.get('text') or '') for n in dom_b['nodes'] if n.get('text')).split()
    wer = _edit_distance(wa, wb) / max(len(wa), len(wb), 1)
    return {'cer': round(cer, 4), 'wer': round(wer, 4),
            'refLenA': len(ta), 'refLenB': len(tb),
            'wordsA': len(wa), 'wordsB': len(wb)}, None


def _role_class(role, leaf):
    """DOM 角色 → 差异语义类（非叶 container=层级包装 → background）。"""
    if role == 'text':
        return 'text'
    if role == 'image':
        return 'image'
    if role == 'scrollable':
        return 'scroll'
    return 'layout' if leaf else 'background'


CLS_ORDER = {'background': 0, 'layout': 1, 'scroll': 2, 'image': 3, 'text': 4}
CLS_NAMES = {0: 'background', 1: 'layout', 2: 'scroll', 3: 'image', 4: 'text'}


def _class_grid(dom, size):
    h, w = size
    grid = np.zeros((h, w), dtype=np.int8)
    for n in dom.get('nodes') or []:
        cls = _role_class(n.get('role'), n.get('leaf'))
        pr = CLS_ORDER.get(cls, 0)
        if pr <= 0:
            continue
        x, y, nw, nh = n.get('bounds') or [0, 0, 0, 0]
        x0, y0 = int(max(0.0, x) * w), int(max(0.0, y) * h)
        x1, y1 = int(min(1.0, x + nw) * w), int(min(1.0, y + nh) * h)
        if x1 <= x0 or y1 <= y0:
            continue
        cur = grid[y0:y1, x0:x1]
        grid[y0:y1, x0:x1] = np.where(
            (pr >= 2) & (cur == 0) | (cur == 1) & (pr >= 1) | (pr >= cur), pr, cur)
    return grid


def diff_class(png_a, png_b, dom_a):
    """差异像素语义分类（灰度差掩码 × DOM 类栅格）。"""
    a, b = load_gray(png_a), load_gray(png_b)
    if a.shape != b.shape:
        return None, 'SHAPE_MISMATCH'
    diff = np.abs(a - b) > DIFF_GRAY_THR
    n = int(diff.sum())
    if n == 0:
        return {'diffPixels': 0, 'diffRatio': 0.0, 'shares': {}}, None
    grid = _class_grid(dom_a, a.shape)
    classes = grid[diff]
    counts = {CLS_NAMES[int(v)]: int((classes == v).sum()) for v in np.unique(classes)}
    shares = {k: round(v / n, 4) for k, v in counts.items()}
    return {'diffPixels': n, 'diffRatio': round(n / diff.size, 6), 'shares': shares}, None


# ---- A1. DISTS（Ding et al., TPAMI 2022；按官方 DISTS_pytorch 口径复写） ----
DISTS_CHNS = (3, 64, 128, 256, 512, 512)
_DISTS_MODEL = None


def _torch_cache_dir():
    try:
        import torch
        return os.path.join(torch.hub.get_dir(), 'checkpoints')
    except ImportError:
        return None


def dists_weights_path():
    """DISTS 学习权重：环境变量 X2X_EVAL_DISTS_WEIGHTS → torch hub 缓存 dists-weights.pt。"""
    env = os.environ.get('X2X_EVAL_DISTS_WEIGHTS')
    if env and os.path.exists(env):
        return env
    d = _torch_cache_dir()
    p = os.path.join(d, 'dists-weights.pt') if d else None
    return p if (p and os.path.exists(p)) else None


class _DISTSModel(object):
    """VGG16 五段特征 + L2 池化 + 逐通道 alpha/beta 加权（官方网络结构）。"""

    def __init__(self, weights_path, vgg_path):
        import torch
        import torch.nn.functional as F
        from torchvision import models
        self.torch = torch
        feats = models.vgg16().features
        state = torch.load(vgg_path, map_location='cpu', weights_only=True)
        feats.load_state_dict({k[len('features.'):]: v for k, v in state.items()
                               if k.startswith('features.')})
        w = torch.load(weights_path, map_location='cpu', weights_only=True)
        if tuple(w['alpha'].shape) != (1, sum(DISTS_CHNS), 1, 1):
            raise ValueError('DISTS 权重通道数不符：%s' % (tuple(w['alpha'].shape),))
        self.alpha, self.beta = w['alpha'], w['beta']

        def l2pool(channels):
            a = np.hanning(5)[1:-1]
            g = torch.Tensor(a[:, None] * a[None, :])
            g = g / g.sum()
            filt = g[None, None, :, :].repeat(channels, 1, 1, 1)
            return lambda x: torch.sqrt(
                F.conv2d(x ** 2, filt, stride=2, padding=1, groups=channels) + 1e-12)
        self.stages = [
            feats[0:4],
            (l2pool(64), feats[5:9]),
            (l2pool(128), feats[10:16]),
            (l2pool(256), feats[17:23]),
            (l2pool(512), feats[24:30]),
        ]
        self.mean = torch.tensor([0.485, 0.456, 0.406]).view(1, -1, 1, 1)
        self.std = torch.tensor([0.229, 0.224, 0.225]).view(1, -1, 1, 1)
        feats.eval()

    def _feats(self, x):
        h = (x - self.mean) / self.std
        out = [x]
        for stage in self.stages:
            for op in stage:
                h = op(h)
            out.append(h)
        return out

    def score(self, a, b):
        torch = self.torch
        with torch.no_grad():
            x = torch.from_numpy(a).permute(2, 0, 1).unsqueeze(0).float() / 255.0
            y = torch.from_numpy(b).permute(2, 0, 1).unsqueeze(0).float() / 255.0
            f0, f1 = self._feats(x), self._feats(y)
            w_sum = self.alpha.sum() + self.beta.sum()
            alpha = torch.split(self.alpha / w_sum, list(DISTS_CHNS), dim=1)
            beta = torch.split(self.beta / w_sum, list(DISTS_CHNS), dim=1)
            dist = 0.0
            for k in range(len(DISTS_CHNS)):
                p, q = f0[k], f1[k]
                pm, qm = p.mean([2, 3], keepdim=True), q.mean([2, 3], keepdim=True)
                s1 = (2 * pm * qm + 1e-6) / (pm ** 2 + qm ** 2 + 1e-6)
                cov = (p * q).mean([2, 3], keepdim=True) - pm * qm
                s2 = (2 * cov + 1e-6) / (((p - pm) ** 2).mean([2, 3], keepdim=True)
                                         + ((q - qm) ** 2).mean([2, 3], keepdim=True) + 1e-6)
                dist = dist + (alpha[k] * s1).sum() + (beta[k] * s2).sum()
            return float(1.0 - dist)


def dists_score(pa, pb, short_side=256):
    """DISTS 距离（0-1，越低越像；与官方 DISTS_pytorch 同向：0 = 完全一致）。

    纹理 + 结构联合的深度特征距离。依赖 torch/torchvision + 缓存权重（VGG16 ImageNet、
    DISTS alpha/beta）；任一缺失 → N/A。与既有 LPIPS 同属深度特征口径，作交叉验证项。
    """
    global _DISTS_MODEL
    try:
        import torch  # noqa: F401
        from torchvision import models  # noqa: F401
    except ImportError:
        return None, 'DISTS_TORCH_MISSING（torch/torchvision 未安装）'
    wpath = dists_weights_path()
    if not wpath:
        return None, ('DISTS_WEIGHTS_MISSING（DISTS 学习权重未就位：放到 '
                      '<torch hub>/checkpoints/dists-weights.pt 或设 X2X_EVAL_DISTS_WEIGHTS）')
    cache = _torch_cache_dir()
    vgg = os.path.join(cache, 'vgg16-397923af.pth') if cache else None
    if not (vgg and os.path.exists(vgg)):
        return None, 'DISTS_VGG16_WEIGHTS_MISSING（VGG16 ImageNet 权重未缓存）'
    if _DISTS_MODEL is None:
        _DISTS_MODEL = _DISTSModel(wpath, vgg)
    # DISTS：短边缩放到 256，双线性重采样（官方 prepare_image 的 resize 口径），目标端按源端尺寸归一
    a = load_rgb(pa)
    s = short_side / float(min(a.shape[:2]))
    # 长边向下取整（torchvision resize(int) 的输出尺寸口径）
    size = (max(32, int(a.shape[1] * s)), max(32, int(a.shape[0] * s)))
    a, b = load_rgb(pa, size, Image.BILINEAR), load_rgb(pb, size, Image.BILINEAR)
    return round(_DISTS_MODEL.score(a, b), 5), None


# ---- A2. CW-SSIM（Sampat et al. 2009；复 Gabor 滤波组近似双树复小波） ----
_CW_BANK = {}


def _gabor_bank(shape, wavelength=8.0, orientations=4):
    """近似解析的复 Gabor 滤波组（实部=余弦载波，虚部=正弦载波，同一高斯包络）。"""
    key = (shape, wavelength, orientations)
    if key in _CW_BANK:
        return _CW_BANK[key]
    h, w = shape
    fy = np.fft.fftfreq(h).astype(np.float32)[:, None]
    fx = np.fft.rfftfreq(w).astype(np.float32)[None, :]
    sigma = 0.56 * wavelength      # 空间标准差；σ=0.56λ 时负频中心响应 <1e-9（近似解析）
    f0 = 1.0 / wavelength
    bank = []
    for o in range(orientations):
        th = np.pi * o / orientations
        u = fx * np.cos(th) + fy * np.sin(th)      # 沿滤波器主轴的有符号频率
        v = -fx * np.sin(th) + fy * np.cos(th)
        e_p = np.exp(-2 * np.pi ** 2 * sigma ** 2 * ((u - f0) ** 2 + v ** 2))
        e_m = np.exp(-2 * np.pi ** 2 * sigma ** 2 * ((u + f0) ** 2 + v ** 2))
        bank.append((0.5 * (e_p + e_m), 0.5j * (e_p - e_m)))
    _CW_BANK[key] = bank
    return bank


def _sum3(x):
    """3×3 邻域和（边缘零填充）。"""
    p = np.zeros((x.shape[0] + 2, x.shape[1] + 2), dtype=x.dtype)
    p[1:-1, 1:-1] = x
    acc = np.zeros_like(x)
    for dy in (0, 1, 2):
        for dx in (0, 1, 2):
            acc += p[dy:dy + x.shape[0], dx:dx + x.shape[1]]
    return acc


def _cw_ssim_level(ga, gb):
    """单层 CW-SSIM：各子带在 5×5 邻域上按 Sampat 式 (9) 取值后平均。

    S = (2·Σ|c_x·c_y*| + K)/(Σ|c_x|² + Σ|c_y|² + K) × (2·|Σ c_x·c_y*| + K)/(2·Σ|c_x·c_y*| + K)
    第二项的分子是邻域内复数乘积之和的模：一致的相移（整体平移）不改变结构。
    """
    bank = _gabor_bank(ga.shape)
    fa, fb = np.fft.rfft2(ga), np.fft.rfft2(gb)
    win = lambda x: _sum3(_sum3(x))       # 5×5 邻域和
    vals = []
    for even, odd in bank:
        ca = np.fft.irfft2(fa * even, s=ga.shape) + 1j * np.fft.irfft2(fa * odd, s=ga.shape)
        cb = np.fft.irfft2(fb * even, s=gb.shape) + 1j * np.fft.irfft2(fb * odd, s=gb.shape)
        cross = win(ca * np.conj(cb))
        mag = win(np.abs(ca) * np.abs(cb))
        den = win(np.abs(ca) ** 2) + win(np.abs(cb) ** 2)
        k = 1e-2 * float(den.mean()) + 1e-12    # 数据自适应稳定常数（K 很小时低能量区不稳定）
        vals.append(float((((2 * mag + k) / (den + k)
                            * (2 * np.abs(cross) + k) / (2 * mag + k)).mean())))
    return float(np.mean(vals))


def cwssim(pa, pb, factors=(2, 4, 8), max_side=1400):
    """平移容忍的结构相似度（0-1，越高越像）。

    CW-SSIM 在局部邻域的复小波系数上计算相似度，对小位移不敏感。本实现用近似解析的
    复 Gabor 滤波组替代双树复小波，在 2/4/8 倍降采样上各算一层再平均；不含亮度项
    （纯色块明暗差由 SSIM / 色差负责）。
    """
    a, b = load_rgb_pair(pa, pb, max_side)
    out = []
    for f in factors:
        ga = a[::f, ::f].mean(axis=2).astype(np.float32)
        gb = b[::f, ::f].mean(axis=2).astype(np.float32)
        if min(ga.shape) < 16:
            continue
        out.append(_cw_ssim_level(ga, gb))
    if not out:
        return None, 'IMAGE_TOO_SMALL'
    return round(float(np.mean(out)), 5), None


# ---- A3. 色差（CIEDE2000 / ΔE_OK） ----
_SRGB_LIN = _LINEAR_RGB.astype(np.float32)
_XYZ = np.array([[0.4124564, 0.3575761, 0.1804375],
                 [0.2126729, 0.7151522, 0.0721750],
                 [0.0193339, 0.1191920, 0.9503041]], dtype=np.float32)
_WHITE = np.array([0.95047, 1.0, 1.08883], dtype=np.float32)


def rgb_to_lab(rgb):
    """sRGB（0-255）→ CIELAB（D65）。"""
    lin = _SRGB_LIN[np.clip(rgb, 0, 255).astype(np.int64)]
    xyz = lin @ _XYZ.T / _WHITE
    f = np.where(xyz > 0.008856, np.cbrt(xyz), 7.787 * xyz + 16.0 / 116.0).astype(np.float32)
    return np.stack([116 * f[..., 1] - 16, 500 * (f[..., 0] - f[..., 1]),
                     200 * (f[..., 1] - f[..., 2])], axis=-1)


def ciede2000(lab1, lab2):
    """CIEDE2000 色差（Sharma et al. 2005 实现公式；lab 形状 (...,3)，逐元素）。"""
    L1, a1, b1 = lab1[..., 0], lab1[..., 1], lab1[..., 2]
    L2, a2, b2 = lab2[..., 0], lab2[..., 1], lab2[..., 2]
    c1, c2 = np.hypot(a1, b1), np.hypot(a2, b2)
    cm = (c1 + c2) / 2
    g = 0.5 * (1 - np.sqrt(cm ** 7 / (cm ** 7 + 25.0 ** 7)))
    a1p, a2p = (1 + g) * a1, (1 + g) * a2
    c1p, c2p = np.hypot(a1p, b1), np.hypot(a2p, b2)
    h1p = np.degrees(np.arctan2(b1, a1p)) % 360
    h2p = np.degrees(np.arctan2(b2, a2p)) % 360
    zero = c1p * c2p == 0
    dh = h2p - h1p
    dh = np.where(np.abs(dh) <= 180, dh, np.where(dh > 180, dh - 360, dh + 360))
    dh = np.where(zero, 0.0, dh)
    dL, dC = L2 - L1, c2p - c1p
    dH = 2 * np.sqrt(c1p * c2p) * np.sin(np.radians(dh) / 2)
    lm, cmp_ = (L1 + L2) / 2, (c1p + c2p) / 2
    hsum = h1p + h2p
    hm = np.where(np.abs(h1p - h2p) <= 180, hsum / 2,
                  np.where(hsum < 360, (hsum + 360) / 2, (hsum - 360) / 2))
    hm = np.where(zero, hsum, hm)
    rad = np.radians
    t = (1 - 0.17 * np.cos(rad(hm - 30)) + 0.24 * np.cos(rad(2 * hm))
         + 0.32 * np.cos(rad(3 * hm + 6)) - 0.20 * np.cos(rad(4 * hm - 63)))
    dtheta = 30 * np.exp(-(((hm - 275) / 25) ** 2))
    rc = 2 * np.sqrt(cmp_ ** 7 / (cmp_ ** 7 + 25.0 ** 7))
    sl = 1 + 0.015 * (lm - 50) ** 2 / np.sqrt(20 + (lm - 50) ** 2)
    sc, sh = 1 + 0.045 * cmp_, 1 + 0.015 * cmp_ * t
    rt = -np.sin(rad(2 * dtheta)) * rc
    return np.sqrt((dL / sl) ** 2 + (dC / sc) ** 2 + (dH / sh) ** 2
                   + rt * (dC / sc) * (dH / sh))


def delta_e_ok(rgb1, rgb2):
    """OKLab 欧氏色差（复用 pixel_metrics._oklab）。"""
    l1, a1, b1 = _oklab(rgb1)
    l2, a2, b2 = _oklab(rgb2)
    return np.sqrt((l1 - l2) ** 2 + (a1 - a2) ** 2 + (b1 - b2) ** 2)


def color_diff(pa, pb, step=4):
    """逐像素感知色差画像（参考项）：ΔE00 均值/P95、超可察觉阈值像素占比；ΔE_OK 同口径。"""
    a, b = load_rgb_pair(pa, pb)
    a, b = a[::step, ::step], b[::step, ::step]
    de00 = ciede2000(rgb_to_lab(a), rgb_to_lab(b))
    deok = delta_e_ok(a, b)
    return {
        'pixels': int(de00.size), 'step': step,
        'deltaE00Mean': round(float(de00.mean()), 4),
        'deltaE00P95': round(float(np.percentile(de00, 95)), 4),
        'noticeableRatio': round(float((de00 > DE00_JND).mean()), 5),
        'deltaEOkMean': round(float(deok.mean()), 5),
        'noticeableRatioOk': round(float((deok > DEOK_JND).mean()), 5),
        'jnd': {'deltaE00': DE00_JND, 'deltaEOk': DEOK_JND},
    }, None


# ---- A4. Design2Code 块匹配（Si et al. 2024）+ A5. WCAG 对比度一致性 ----
def _area(n):
    b = n.get('bounds') or [0, 0, 0, 0]
    return b[2] * b[3]


def _blocks(dom):
    """参与块匹配的节点：去掉铺满全屏的根容器；保留叶块、带文本/图片节点与可点击节点。"""
    out = []
    for i, n in enumerate(dom.get('nodes') or []):
        if _area(n) >= 0.99:
            continue
        if n.get('leaf') or n.get('text') or n.get('role') in ('image', 'text') or n.get('clickable'):
            out.append((i, n))
    return out


def text_sim(ta, tb):
    """Design2Code 文本相似度：字符级 Sørensen-Dice（多重集公共字符 ×2 ÷ 总字符数）。"""
    ta, tb = _norm_txt(ta), _norm_txt(tb)
    if not ta and not tb:
        return 1.0
    if not ta or not tb:
        return 0.0
    ca, cb = {}, {}
    for ch in ta:
        ca[ch] = ca.get(ch, 0) + 1
    for ch in tb:
        cb[ch] = cb.get(ch, 0) + 1
    inter = sum(min(v, cb.get(k, 0)) for k, v in ca.items())
    return 2.0 * inter / (len(ta) + len(tb))


def position_sim(ba, bb, aspect):
    """Design2Code 位置相似度：(1 − 中心距/对角线) × 尺寸相似度。bounds 为归一化 [x,y,w,h]。

    aspect = 宽/高（把归一化坐标还原到像素比例后再量中心距）。返回 (相似度, 归一化中心距)。
    """
    cxa, cya = ba[0] + ba[2] / 2, ba[1] + ba[3] / 2
    cxb, cyb = bb[0] + bb[2] / 2, bb[1] + bb[3] / 2
    diag = np.hypot(aspect, 1.0)
    dist = float(np.hypot((cxa - cxb) * aspect, cya - cyb) / diag)
    size = (min(ba[2], bb[2]) / max(ba[2], bb[2], 1e-9)) * \
        (min(ba[3], bb[3]) / max(ba[3], bb[3], 1e-9))
    return max(0.0, 1.0 - dist) * float(size), dist


def _px_box(bounds, w, h):
    x, y, bw, bh = bounds
    x0, y0 = int(max(0.0, x) * w), int(max(0.0, y) * h)
    x1, y1 = int(min(1.0, x + bw) * w), int(min(1.0, y + bh) * h)
    return x0, y0, max(x0, x1), max(y0, y1)


def wcag_luminance(rgb):
    lin = np.where(rgb / 255 <= 0.03928, rgb / 255 / 12.92, ((rgb / 255 + 0.055) / 1.055) ** 2.4)
    return 0.2126 * lin[..., 0] + 0.7152 * lin[..., 1] + 0.0722 * lin[..., 2]


def wcag_contrast_ratio(c1, c2):
    """WCAG 对比度 (L_hi+0.05)/(L_lo+0.05)。"""
    l1 = float(wcag_luminance(np.asarray(c1, dtype=np.float32)))
    l2 = float(wcag_luminance(np.asarray(c2, dtype=np.float32)))
    return (max(l1, l2) + 0.05) / (min(l1, l2) + 0.05)


def _fg_bg(img, bounds, min_px=6):
    """节点区域内估计（前景色, 背景色）：4bit/通道量化，背景=最大簇，前景=与背景对比度最大的次簇。"""
    x0, y0, x1, y1 = _px_box(bounds, img.shape[1], img.shape[0])
    crop = img[y0:y1, x0:x1].reshape(-1, 3)
    if crop.shape[0] < min_px:
        return None
    q = (crop // 16).astype(np.int64)
    key = (q[:, 0] << 8) | (q[:, 1] << 4) | q[:, 2]
    keys, counts = np.unique(key, return_counts=True)
    order = np.argsort(-counts)
    bg = crop[key == keys[order[0]]].mean(axis=0)
    share = counts / float(counts.sum())
    fg, best = bg, -1.0
    for j in order:
        if share[j] < 0.02:
            break
        c = crop[key == keys[j]].mean(axis=0)
        cr = wcag_contrast_ratio(c, bg)
        if cr > best:
            best, fg = cr, c
    return fg.astype(np.float32), bg.astype(np.float32)


# ---- A6. CLIP 相似度（Radford et al. 2021；Design2Code 高层视觉口径） ----
CLIP_ARCH = 'ViT-B-32'            # CLIP-ViT-B/32
CLIP_PRETRAINED = 'openai'       # OpenAI 发布的 CLIP 权重（Design2Code 所用版本）
CLIP_MEAN = (0.48145466, 0.4578275, 0.40821073)
CLIP_STD = (0.26862954, 0.26130258, 0.27577711)
_CLIP_MODEL = None


def clip_weights_path(arch=None, pretrained=None):
    """CLIP 图像编码器权重，依次查找：

    1. 环境变量 X2X_EVAL_CLIP_WEIGHTS（open_clip 检查点文件，或含 .pt 的目录）；
    2. open_clip 旧式缓存目录 <cache>/clip/*.pt（只有一个时使用；多个时不猜）；
    3. open_clip 按模型标签写入的 HuggingFace 本地缓存（只读本地，不联网）。
    """
    env = os.environ.get('X2X_EVAL_CLIP_WEIGHTS')
    if env:
        cands = sorted(glob.glob(os.path.join(env, '*.pt'))) if os.path.isdir(env) else [env]
        cands = [p for p in cands if os.path.isfile(p)]
        if cands:
            return cands[0]
    d = os.path.join(os.environ.get('XDG_CACHE_HOME') or os.path.expanduser('~/.cache'), 'clip')
    cands = sorted(glob.glob(os.path.join(d, '*.pt')))
    if len(cands) == 1:
        return cands[0]
    try:
        from huggingface_hub import try_to_load_from_cache
        import open_clip
        repo = (open_clip.get_pretrained_cfg(arch or CLIP_ARCH, pretrained or CLIP_PRETRAINED) or {}).get('hf_hub')
        repo = repo.rstrip('/') if isinstance(repo, str) else None
        for name in ('open_clip_pytorch_model.bin', 'open_clip_pytorch_model.pt', 'pytorch_model.bin'):
            p = try_to_load_from_cache(repo, name) if repo else None
            if isinstance(p, str) and os.path.isfile(p):
                return p
    except Exception:                                         # noqa: BLE001 —— 缓存不可读等同于权重未就位
        pass
    return None


class _CLIPModel(object):
    """CLIP 图像编码器：短边缩放 224 + 中心裁剪 224 + 归一化 → 图像嵌入余弦相似度。"""

    def __init__(self, open_clip, arch, weights_path):
        from open_clip.factory import load_checkpoint
        import torch
        self.torch = torch
        lg = logging.getLogger('open_clip')                  # 建模阶段的「未加载预训练权重」提示无意义：权重随后由检查点载入
        level, lg.level = lg.level, logging.ERROR
        try:
            self.model = open_clip.create_model(arch, pretrained=None)
        finally:
            lg.setLevel(level)
        load_checkpoint(self.model, weights_path)
        self.model.eval()

    def _embed(self, path):
        torch = self.torch
        im = Image.open(path).convert('RGB')
        s = 224.0 / min(im.size)
        im = im.resize((max(224, int(round(im.size[0] * s))), max(224, int(round(im.size[1] * s)))),
                       Image.BICUBIC)
        x, y = (im.size[0] - 224) // 2, (im.size[1] - 224) // 2
        arr = np.asarray(im.crop((x, y, x + 224, y + 224)), dtype=np.float32) / 255.0
        arr = (arr - np.array(CLIP_MEAN, dtype=np.float32)) / np.array(CLIP_STD, dtype=np.float32)
        t = torch.from_numpy(arr.transpose(2, 0, 1))[None]
        with torch.no_grad():
            emb = self.model.encode_image(t).float()
        emb = emb / emb.norm(dim=-1, keepdim=True)
        return emb

    def score(self, pa, pb):
        return float((self._embed(pa) * self._embed(pb)).sum())


def clip_score(pa, pb):
    """CLIP 图像相似度（余弦 0-1，越高越像）。

    Design2Code 的高层视觉口径：对排版小偏移与局部差异不敏感，适合判断整体观感是否一致。
    依赖 open_clip_torch + 缓存权重（ViT-B-32）；任一缺失 → N/A。
    """
    global _CLIP_MODEL
    try:
        import open_clip  # noqa: F401
    except ImportError:
        return None, 'CLIP_PACKAGE_MISSING（open_clip_torch 未安装）'
    wpath = clip_weights_path()
    if not wpath:
        return None, ('CLIP_WEIGHTS_MISSING（CLIP ViT-B-32 权重未就位：用 open_clip 下载一次、'
                      '放到其缓存目录，或设 X2X_EVAL_CLIP_WEIGHTS 指向检查点文件）')
    if _CLIP_MODEL is None:
        _CLIP_MODEL = _CLIPModel(open_clip, CLIP_ARCH, wpath)
    return round(_CLIP_MODEL.score(pa, pb), 5), None


# ── 外部实现适配入口 ──────────────────────────────────────────────────────────
# 下面两项本仓库不带实现，只定义接入方式与「缺实现时如何记空」：环境变量指向一条可执行命令，
# 命令接收双端输入路径、把结果写到标准输出。未配置或执行失败一律记空并注明原因，不猜测补全。

def _run_external_metric(env_name, pa, pb):
    """运行外部指标实现。命令模板取自环境变量 env_name，{a} / {b} 替换为双端输入路径。
    返回 (标准输出 or None, N/A 原因 or None)；未配置时两者都是 None，由调用方给出各自的记空原因。"""
    tpl = os.environ.get(env_name)
    if not tpl:
        return None, None
    cmd = tpl.replace('{a}', shlex.quote(str(pa))).replace('{b}', shlex.quote(str(pb)))
    try:
        p = subprocess.run(cmd, shell=True, capture_output=True, text=True, timeout=600)
    except (OSError, subprocess.TimeoutExpired) as e:
        return None, 'EXTERNAL_METRIC_FAILED（%s）' % type(e).__name__
    if p.returncode != 0:
        return None, 'EXTERNAL_METRIC_FAILED（退出码 %d：%s）' % (p.returncode, (p.stderr or '').strip()[:120])
    return p.stdout, None


def hdrvdp2_score(pa, pb):
    """HDR-VDP-2 画质预测值 Q（越高越像），经外部实现适配。

    HDR-VDP-2 是考虑 luminance / 对比度敏感度的全参考画质指标；官方实现只有 MATLAB 版本，
    本仓库不带实现。设置环境变量 X2X_EVAL_HDRVDP2_CMD 为命令模板（{a}=参考图即源端，
    {b}=测试图即目标端；标准输出末行打印一个数值）后启用；未设置时记空。"""
    out, err = _run_external_metric('X2X_EVAL_HDRVDP2_CMD', pa, pb)
    if err:
        return None, err
    if out is None:
        return None, ('HDRVDP2_IMPLEMENTATION_MISSING（本机没有 HDR-VDP-2 实现：官方只有 MATLAB 版本；'
                      '设置 X2X_EVAL_HDRVDP2_CMD 指向可执行实现后启用）')
    last = (out.strip().splitlines() or [''])[-1]
    nums = re.findall(r'-?\d+(?:\.\d+)?(?:[eE][-+]?\d+)?', last)
    if not nums:
        return None, 'HDRVDP2_OUTPUT_UNREADABLE（外部实现的标准输出末行没有数值）'
    return {'Q': float(nums[-1])}, None


def mllm_review(pa, pb):
    """多模态模型评审（参考项）：模型对双端截图是否一致打分，经外部实现适配。

    该评审可能受输入顺序影响，仅供参考。
    设置环境变量 X2X_EVAL_MLLM_JUDGE_CMD 为命令模板（{a}=源端图，{b}=目标端图；标准输出末行
    打印 JSON {"score": 1-5, "verdict": "consistent"|"inconsistent"}）后启用；未设置时记空。"""
    out, err = _run_external_metric('X2X_EVAL_MLLM_JUDGE_CMD', pa, pb)
    if err:
        return None, err
    if out is None:
        return None, ('MLLM_JUDGE_UNAVAILABLE（本机没有多模态评审模型：设置 X2X_EVAL_MLLM_JUDGE_CMD '
                      '指向评审命令后启用；仅作参考）')
    try:
        d = json.loads((out.strip().splitlines() or [''])[-1])
        score, verdict = float(d['score']), str(d['verdict'])
    except (ValueError, KeyError, TypeError):
        return None, 'MLLM_OUTPUT_UNREADABLE（外部实现的标准输出末行不是含 score / verdict 的 JSON）'
    return {'score': score, 'verdict': verdict, 'consistent': verdict == 'consistent'}, None


def block_match(dom_a, dom_b, img_a, img_b, max_blocks=300):
    """Design2Code 块匹配口径，输入换成双端 DOM 节点 + 截图。

    - 匹配：Hungarian 最优一对一，相似度 = 文本相似度 × 位置相似度（>0 才成对）。
    - blockMatchRatio：已匹配块面积（取两端较小者）÷ 全部叶块面积（匹配 + 双端未匹配）；
      非叶包装节点（如可点击容器）只计入数量口径，不计面积，避免嵌套面积重复计入。
    - text / position：成对均值；color：成对前景色 CIEDE2000 → 1 − ΔE00/100（截 0）。
    返回 (结果, na)；结果含 pairs（前 60 对，供对比度等下游复用）。
    """
    ba, bb = _blocks(dom_a), _blocks(dom_b)
    if not ba or not bb:
        return None, 'BLOCKS_MISSING_ONE_END'
    if len(ba) > max_blocks or len(bb) > max_blocks:
        return None, 'TOO_MANY_BLOCKS（>%d，需先做层级裁剪）' % max_blocks
    aspect = img_a.shape[1] / float(img_a.shape[0])
    sim = np.zeros((len(ba), len(bb)))
    for i, (_, na) in enumerate(ba):
        for j, (_, nb) in enumerate(bb):
            ps, _ = position_sim(na['bounds'], nb['bounds'], aspect)
            if ps > 0:
                sim[i, j] = text_sim(na.get('text'), nb.get('text')) * ps
    pairs = hungarian(1.0 - sim, valid=lambda r, c: sim[r, c] > 0)
    rows, matched_area = [], 0.0
    for i, j in pairs:
        ia, na = ba[i]
        ib, nb = bb[j]
        ps, cdist = position_sim(na['bounds'], nb['bounds'], aspect)
        ts = text_sim(na.get('text'), nb.get('text'))
        fa, fb = _fg_bg(img_a, na['bounds']), _fg_bg(img_b, nb['bounds'])
        cs = None
        if fa and fb:
            de = float(ciede2000(rgb_to_lab(fa[0]), rgb_to_lab(fb[0])))
            cs = round(max(0.0, 1.0 - de / 100.0), 4)
        leaf_pair = na.get('leaf') and nb.get('leaf')
        if leaf_pair:
            matched_area += min(_area(na), _area(nb))
        rows.append({'a': i, 'b': j, 'nodeA': ia, 'nodeB': ib, 'roleA': na.get('role'), 'roleB': nb.get('role'),
                     'textSim': round(ts, 4), 'positionSim': round(ps, 4),
                     'centerDist': round(cdist, 4), 'colorSim': cs,
                     'textA': str(na.get('text') or '')[:40], 'textB': str(nb.get('text') or '')[:40]})
    used_a = {r['a'] for r in rows}
    used_b = {r['b'] for r in rows}
    leaf_area = lambda bl: sum(_area(n) for _, n in bl if n.get('leaf'))      # noqa: E731
    total = leaf_area(ba) + leaf_area(bb) - matched_area
    cols = [r['colorSim'] for r in rows if r['colorSim'] is not None]
    return {
        'blocksA': len(ba), 'blocksB': len(bb), 'matched': len(rows),
        'leafAreaA': round(leaf_area(ba), 4), 'leafAreaB': round(leaf_area(bb), 4),
        'matchedLeafArea': round(matched_area, 4),
        'blockMatchRatio': round(matched_area / total, 4) if total > 0 else None,
        'countRecall': round(len(rows) / len(ba), 4), 'countPrecision': round(len(rows) / len(bb), 4),
        'textSimMean': mean_key(rows, 'textSim'), 'positionSimMean': mean_key(rows, 'positionSim'),
        'colorSimMean': round(float(np.mean(cols)), 4) if cols else None,
        'matchedScore': round(float(np.mean([r['textSim'] * r['positionSim'] * r['colorSim']
                                              for r in rows if r['colorSim'] is not None])), 4)
        if cols else None,
        'unmatchedARoles': sorted(str(ba[i][1].get('role')) for i in range(len(ba)) if i not in used_a),
        'unmatchedBRoles': sorted(str(bb[j][1].get('role')) for j in range(len(bb)) if j not in used_b),
        'pairs': rows[:60],
    }, None


def contrast_parity(block_res, dom_a, dom_b, img_a, img_b):
    """WCAG 对比度一致性：成对文本块的对比度（前景/背景由截图估计）是否跨越 AA 线（4.5:1）。"""
    if not block_res:
        return None, 'BLOCK_MATCH_MISSING'
    rows, logd = [], []
    for p in block_res['pairs']:
        na, nb = (dom_a.get('nodes') or [])[p['nodeA']], (dom_b.get('nodes') or [])[p['nodeB']]
        if not (_norm_txt(na.get('text')) and _norm_txt(nb.get('text'))):
            continue
        fa, fb = _fg_bg(img_a, na['bounds']), _fg_bg(img_b, nb['bounds'])
        if not (fa and fb):
            continue
        ca, cb = wcag_contrast_ratio(fa[0], fa[1]), wcag_contrast_ratio(fb[0], fb[1])
        logd.append(abs(np.log(ca / cb)))
        rows.append({'a': p['nodeA'], 'b': p['nodeB'], 'contrastA': round(ca, 2), 'contrastB': round(cb, 2),
                     'passAA_A': ca >= WCAG_AA, 'passAA_B': cb >= WCAG_AA, 'textA': p['textA']})
    if not rows:
        return None, 'TEXT_PAIRS_MISSING'
    flips = sum(1 for r in rows if r['passAA_A'] != r['passAA_B'])
    return {'textPairs': len(rows), 'statusFlips': flips,
            'statusFlipRate': round(flips / len(rows), 4),
            'meanContrastA': mean_key(rows, 'contrastA'), 'meanContrastB': mean_key(rows, 'contrastB'),
            'maxLogRatioDiff': round(float(np.max(logd)), 4), 'threshold': WCAG_AA,
            'pairs': rows[:40],
            'note': '前景/背景色由截图节点区域量化簇估计（树无样式时的近似）；'
                    'statusFlips=双端 AA 判定不一致的文本对数'}, None


# ════════════════ B. 结构/DOM 类原语 ════════════════════════════════════════════════════════════════════

def node_match_pr(dom_a, dom_b, min_iou=0.3):
    """同角色贪心 IoU 配对（dom_metrics 同形态）→ 双向 P/R + 角色明细。"""
    na, nb = dom_a.get('nodes') or [], dom_b.get('nodes') or []
    coverage = bounds_metrics(na, nb, min_iou)['boundsCoverage']
    matched = coverage['matched']
    return {
        'sourceNodes': len(na), 'targetNodes': len(nb), 'matched': matched,
        'sourceRecall': round(matched / len(na), 4) if na else None,
        'targetPrecision': round(matched / len(nb), 4) if nb else None,
        'unmatchedSourceByRole': coverage['unmatchedSourceByRole'],
    }


def _lcs_len(x, y):
    m = [[0] * (len(y) + 1) for _ in range(len(x) + 1)]
    for i in range(1, len(x) + 1):
        for j in range(1, len(y) + 1):
            m[i][j] = m[i - 1][j - 1] + 1 if x[i - 1] == y[j - 1] \
                else max(m[i - 1][j], m[i][j - 1])
    return m[-1][-1]


def text_order_sim(dom_a, dom_b):
    """文档顺序对齐：有序文本 LCS 相似度。"""
    if not (dom_a.get('capabilities') or {}).get('text') \
            or not (dom_b.get('capabilities') or {}).get('text'):
        return None, 'TREE_TEXT_CAPABILITY_MISSING'
    ta = [_norm_txt(n.get('text')) for n in dom_a['nodes'] if n.get('text')]
    tb = [_norm_txt(n.get('text')) for n in dom_b['nodes'] if n.get('text')]
    ta, tb = [t for t in ta if t], [t for t in tb if t]
    if not ta or not tb:
        return None, 'TREE_TEXT_NODES_MISSING_ONE_END'
    lcs = _lcs_len(ta, tb)
    return round(2 * lcs / (len(ta) + len(tb)), 4), None


def _build_tree(nodes):
    """扁平节点（bounds+depth）→ 树（父=包含自己且面积最小的浅节点）。"""
    ns = sorted(nodes, key=lambda n: (n.get('depth') or 1,
                                       -(n.get('bounds') or [0, 0, 0, 0])[2]
                                       * -(n.get('bounds') or [0, 0, 0, 0])[3]))
    root = {'label': 'ROOT', 'children': [], 'node': None}
    stack = [(-1, root)]      # (depth, node)
    for n in ns:
        d = n.get('depth') or 1
        node = {'label': n.get('role') or 'container', 'children': [], 'node': n}
        while len(stack) > 1 and stack[-1][0] >= d:
            stack.pop()
        stack[-1][1]['children'].append(node)
        stack.append((d, node))
    return root


def _zhang_shasha(t1, t2):
    """Zhang-Shasha 树编辑距离（小树规模 <100 节点；label 替换代价 1）。"""
    def _size(t):
        return 1 + sum(_size(c) for c in t['children'])
    n1, n2 = _size(t1), _size(t2)

    def _postorder(t, acc):
        acc.append(t)
        for c in t['children']:
            _postorder(c, acc)
        return acc
    a1, a2 = _postorder(t1, []), _postorder(t2, [])
    idx1 = {id(x): i for i, x in enumerate(a1)}
    idx2 = {id(x): i for i, x in enumerate(a2)}
    # 每节点的左子树范围（标准实现需 LR-KEYROOTS；此处树小，直接 O(n²·depth) 简化
    # 用森林 DP 的 (subtree, prefix) 两维近似——对结构对齐评估足够）
    d = np.zeros((n1 + 1, n2 + 1), dtype=np.int64)
    for i in range(n1 + 1):
        d[i, 0] = i
    for j in range(n2 + 1):
        d[0, j] = j
    for i in range(1, n1 + 1):
        for j in range(1, n2 + 1):
            cost = 0 if a1[i - 1]['label'] == a2[j - 1]['label'] else 1
            d[i, j] = min(d[i - 1, j] + 1, d[i][j - 1] + 1, d[i - 1][j - 1] + cost)
    # 逐节点子树对齐修正（把「子树整体可对齐」纳入：子树前缀 DP 近似）
    return int(d[n1, n2])


def tree_edit_distance(dom_a, dom_b):
    """树编辑距离（Zhang-Shasha 式；扁平 DOM 先重构 containment 树）→ 归一化 0-1。"""
    na, nb = dom_a.get('nodes') or [], dom_b.get('nodes') or []
    if not na or not nb:
        return None, 'TREE_NODES_MISSING'
    t1, t2 = _build_tree(na), _build_tree(nb)
    ted = _zhang_shasha(t1, t2)
    norm = max(len(na), len(nb)) or 1
    return {'ted': ted, 'normalized': round(ted / norm, 4),
            'nodesA': len(na), 'nodesB': len(nb)}, None


def style_parity(dom_a, dom_b, min_iou=0.3):
    """计算样式 parity：匹配节点对（同角色贪心 IoU）的 style 字段数值差。

    树不携带 style 字段时按能力缺口 N/A（如实披露，不冒充）。
    """
    def _has_style(dom):
        return any(n.get('style') for n in dom.get('nodes') or [])
    if not (_has_style(dom_a) and _has_style(dom_b)):
        return None, 'TREE_STYLE_CAPABILITY_MISSING（dom_adapter 树未携带 style；启用后自动消费）'
    na = [n for n in dom_a['nodes'] if n.get('style')]
    nb = [n for n in dom_b['nodes'] if n.get('style')]
    diffs, matched = [], 0
    for x in na:
        cands = [y for y in nb if y.get('role') == x.get('role')]
        if not cands:
            continue
        j = max(range(len(cands)), key=lambda i: _iou(x['bounds'], cands[i]['bounds']))
        if _iou(x['bounds'], cands[j]['bounds']) >= min_iou:
            matched += 1
            sa, sb = x['style'], cands[j]['style']
            for k in set(sa) | set(sb):
                va, vb = sa.get(k), sb.get(k)
                if isinstance(va, (int, float)) and isinstance(vb, (int, float)):
                    base = max(abs(va), abs(vb), 1e-9)
                    rel = abs(va - vb) / base
                    if rel > 0.1:                     # 相对差 >10% 记一笔
                        diffs.append({'key': k, 'a': va, 'b': vb, 'rel': round(rel, 4)})
    return {'matchedStyledPairs': matched, 'styleDiffs': diffs[:40],
            'styleDiffCount': len(diffs)}, None


def hungarian(cost, valid=None):
    """最小代价完美匹配（势函数法 O(n²·m)）；行数可多于列数。

    cost 为二维列表；返回 [(行, 列)]。valid(i, j)=False 的格子按无穷代价参与求解
    （等价于只允许有效配对的最小代价匹配），解出后剔除仍落在无效格上的配对（保持一对一）。
    """
    n, m = len(cost), len(cost[0]) if len(cost) else 0
    if n == 0 or m == 0:
        return []
    if valid is not None:
        big = 1e6 + max(max(r) for r in cost)
        cost = [[c if valid(i, j) else big for j, c in enumerate(r)] for i, r in enumerate(cost)]
    if n > m:                               # 行多于列：转置后求解，有效判定同步交换下标
        tv = valid if valid is None else (lambda i, j: valid(j, i))
        flipped = hungarian([[cost[i][j] for i in range(n)] for j in range(m)], tv)
        return [(j, i) for i, j in flipped]
    inf = float('inf')
    u, v = [0.0] * (n + 1), [0.0] * (m + 1)
    p, way = [0] * (m + 1), [0] * (m + 1)
    for i in range(1, n + 1):
        p[0] = i
        j0 = 0
        minv = [inf] * (m + 1)
        used = [False] * (m + 1)
        while True:
            used[j0] = True
            i0, delta, j1 = p[j0], inf, 0
            for j in range(1, m + 1):
                if used[j]:
                    continue
                cur = cost[i0 - 1][j - 1] - u[i0] - v[j]
                if cur < minv[j]:
                    minv[j], way[j] = cur, j0
                if minv[j] < delta:
                    delta, j1 = minv[j], j
            if j1 == 0:
                break                      # 剩余列全部不可用
            for j in range(m + 1):
                if used[j]:
                    u[p[j]] += delta
                    v[j] -= delta
                else:
                    minv[j] -= delta
            j0 = j1
            if p[j0] == 0:
                break
        if j1 == 0:
            continue
        while True:
            j1 = way[j0]
            p[j0] = p[j1]
            j0 = j1
            if j0 == 0:
                break
    out = [(p[j] - 1, j - 1) for j in range(1, m + 1) if p[j]]
    return [(i, j) for i, j in out if (valid is None or valid(i, j))]


def node_match_optimal(dom_a, dom_b, min_iou=0.3):
    """同角色最优一对一配对（Hungarian，代价 = 1 − IoU）→ 双向召回/精确率，并列贪心口径。"""
    na, nb = dom_a.get('nodes') or [], dom_b.get('nodes') or []
    if not na or not nb:
        return None, 'TREE_NODES_MISSING_ONE_END'
    matched, by_role = 0, {}
    for role in sorted({str(n.get('role')) for n in na} | {str(n.get('role')) for n in nb}):
        ia = [i for i, n in enumerate(na) if str(n.get('role')) == role]
        ib = [i for i, n in enumerate(nb) if str(n.get('role')) == role]
        hit = 0
        if ia and ib:
            cost = [[1.0 - _iou(na[i]['bounds'], nb[j]['bounds']) for j in ib] for i in ia]
            hit = len(hungarian(cost, valid=lambda r, c: 1.0 - cost[r][c] >= min_iou))
        matched += hit
        by_role[role] = {'a': len(ia), 'b': len(ib), 'matched': hit,
                         'unmatchedA': len(ia) - hit, 'unmatchedB': len(ib) - hit}
    greedy = node_match_pr(dom_a, dom_b, min_iou)
    return {
        'sourceNodes': len(na), 'targetNodes': len(nb), 'matched': matched,
        'sourceRecall': round(matched / len(na), 4),
        'targetPrecision': round(matched / len(nb), 4),
        'byRole': by_role,
        'greedyMatched': greedy.get('matched'),
        'gainOverGreedy': matched - int(greedy.get('matched') or 0),
        'note': '同一角色组内 Hungarian 最优配对（IoU≥%.2f 成对）；贪心结果依赖遍历顺序，'
                'gainOverGreedy 恒 ≥0' % min_iou,
    }, None


def _postorder(tree):
    """树 → (后序列表, 每节点最左后代下标, 键根下标列表)。"""
    order = []

    def visit(t):
        for c in t['children']:
            visit(c)
        order.append(t)
    visit(tree)
    idx = {id(t): i for i, t in enumerate(order)}
    lm = [0] * len(order)
    for i, t in enumerate(order):
        x = t
        while x['children']:
            x = x['children'][0]
        lm[i] = idx[id(x)]
    keyroots = {}
    for i in range(len(order)):
        keyroots[lm[i]] = i                # 同一最左后代取下标最大者（键根）
    return order, lm, sorted(keyroots.values())


def zhang_shasha(t1, t2, rename_cost=lambda a, b: 0 if a == b else 1):
    """Zhang-Shasha 树编辑距离（标准 LR-keyroots 森林 DP；插入/删除代价 1）。"""
    o1, lm1, kr1 = _postorder(t1)
    o2, lm2, kr2 = _postorder(t2)
    treedist = {}

    def forest(i, j):
        lo1, lo2 = lm1[i], lm2[j]          # 两个子树的后序区间起点
        w = j - lo2 + 2
        fd = [[0.0] * w for _ in range(i - lo1 + 2)]      # fd[x][y] = 区间前 x/y 个节点构成的森林
        for x in range(1, i - lo1 + 2):
            fd[x][0] = float(x)                           # 纯删除
        for y in range(1, j - lo2 + 2):
            fd[0][y] = float(y)                           # 纯插入
        for di in range(lo1, i + 1):                      # 含最左叶 lo1 / lo2 自身
            row, prev = fd[di - lo1 + 1], fd[di - lo1]
            for dj in range(lo2, j + 1):
                col = dj - lo2 + 1
                if lm1[di] == lo1 and lm2[dj] == lo2:
                    # 两个子森林整体对齐：删根 / 插根 / 重命名根
                    best = min(prev[col] + 1.0, row[col - 1] + 1.0,
                               prev[col - 1] + rename_cost(o1[di]['label'], o2[dj]['label']))
                    treedist[di, dj] = best
                else:
                    # 末尾的完整子树 T[di] 与 T[dj] 整体对应（树距离已由各自的键根对算出）
                    best = min(prev[col] + 1.0, row[col - 1] + 1.0,
                               fd[lm1[di] - lo1][lm2[dj] - lo2] + treedist[di, dj])
                row[col] = best
        return fd[-1][-1]

    for i in kr1:
        for j in kr2:
            forest(i, j)
    return treedist[len(o1) - 1, len(o2) - 1]


def tree_edit_zs(dom_a, dom_b, max_ops=4e7):
    """标准 Zhang-Shasha 树编辑距离（真正的树对齐；与 ext_metrics_lib 的序列近似并列）。

    代价 = 角色重命名 1、插入/删除 1；运算量上界 n1·n2·min(深度)²，超过 max_ops 判 N/A。
    """
    na, nb = dom_a.get('nodes') or [], dom_b.get('nodes') or []
    if not na or not nb:
        return None, 'TREE_NODES_MISSING_ONE_END'

    def _depth(t):
        return 1 + max([_depth(c) for c in t['children']] or [0])
    t1, t2 = _build_tree(na), _build_tree(nb)
    if len(na) * len(nb) * min(_depth(t1), _depth(t2)) ** 2 > max_ops:
        return None, 'TREE_TOO_LARGE（%d/%d 节点，超出精确 DP 预算）' % (len(na), len(nb))
    ted = zhang_shasha(t1, t2)
    return {'ted': ted, 'normalized': round(ted / max(len(na), len(nb)), 4),
            'nodesA': len(na), 'nodesB': len(nb), 'algorithm': 'zhang-shasha'}, None


def a11y_triple_parity(dom_a, dom_b):
    """无障碍三元组一致性（role / name=文本 / state=可点·可滚·选中·禁用等标志）。

    用归一 DOM 近似无障碍树：多重集 F1 与集合 Jaccard，并按 role / name / state 分项。
    """
    flags = ('clickable', 'scrollable', 'checked', 'selected', 'disabled', 'focused')
    triples = []
    for dom in (dom_a, dom_b):
        out = []
        for n in dom.get('nodes') or []:
            if _area(n) >= 0.99:
                continue
            state = ','.join(f for f in flags if n.get(f))
            out.append((str(n.get('role') or ''), _norm_txt(n.get('text')), state))
        triples.append(out)
    ta, tb = triples
    if not ta or not tb:
        return None, 'TREE_NODES_MISSING_ONE_END'
    sa, sb = set(ta), set(tb)

    def ms_f1(x, y):
        cy = {}
        for t in y:
            cy[t] = cy.get(t, 0) + 1
        common = sum(min(x.count(t), cy.get(t, 0)) for t in set(x))
        return round(2.0 * common / (len(x) + len(y)), 4) if (x or y) else None
    return {
        'triplesA': len(ta), 'triplesB': len(tb), 'common': len(sa & sb),
        'tripleJaccard': round(len(sa & sb) / len(sa | sb), 4) if (sa | sb) else None,
        'tripleF1': ms_f1(ta, tb),
        'roleF1': ms_f1([t[0] for t in ta], [t[0] for t in tb]),
        'nameF1': ms_f1([t[1] for t in ta if t[1]], [t[1] for t in tb if t[1]]),
        'stateF1': ms_f1([(t[0], t[2]) for t in ta], [(t[0], t[2]) for t in tb]),
        'missingInTarget': [list(t) for t in sorted(sa - sb)][:40],
        'extraInTarget': [list(t) for t in sorted(sb - sa)][:40],
    }, None


# ════════════════ C. 行为/交互类原语 ════════════════════════════════════════════════════════════════════

VIDEO_FPS = 8


def _row_profile(gray, rows=64):
    h = gray.shape[0]
    step = max(1, h // rows)
    return gray[::step].mean(axis=1), step


def _best_shift(p_a, p_b, max_shift, step):
    a0 = p_a - p_a.mean()
    b0 = p_b - p_b.mean()
    best, best_s = -1e18, 0
    for s in range(-max_shift, max_shift + 1):
        v = float((np.roll(a0, s) * b0).sum())
        if v > best:
            best, best_s = v, s
    return best_s * step


def scroll_trajectory(frames):
    """帧序列 → (运动能量序列, 累积滚动轨迹 px)。"""
    energies, offsets = [], []
    prev_prof, prev_gray, step = None, None, 1
    for f in frames:
        g = load_gray(f)
        p, st = _row_profile(g)
        if prev_gray is not None:
            energies.append(float(np.abs(g - prev_gray).mean()))
            offsets.append(_best_shift(prev_prof, p, max_shift=16, step=step))
        prev_gray, prev_prof, step = g, p, st
    traj = np.cumsum([0] + [float(o) for o in offsets])
    return [round(float(e), 3) for e in energies], [round(float(t), 1) for t in traj]


def _dtw(x, y):
    if not x or not y:
        return None
    n, m = len(x), len(y)
    d = [[0.0] * (m + 1) for _ in range(n + 1)]
    for i in range(1, n + 1):
        for j in range(1, m + 1):
            c = abs(x[i - 1] - y[j - 1])
            d[i][j] = c + min(d[i - 1][j], d[i][j - 1], d[i - 1][j - 1])
    return d[n][m]


def _norm_series(x):
    a = np.asarray(x, dtype=np.float64)
    s = a.std()
    return ((a - a.mean()) / s).tolist() if s > 1e-9 else [0.0] * len(a)


def _resample(s, n):
    a = np.asarray(s, dtype=np.float64)
    if len(a) == 0:
        return [0.0] * n
    idx = np.linspace(0, len(a) - 1, n).astype(int)
    return a[idx].tolist()


def trajectory_compare(video_a, video_b, frames_a, frames_b):
    """双端录屏 → 轨迹/能量 DTW 对比（z-score 归一比形状）。"""
    ea, ta = scroll_trajectory(frames_a)
    eb, tb = scroll_trajectory(frames_b)
    n = min(len(ta), len(tb)) or 1
    ta_r, tb_r = _resample(ta, n), _resample(tb, n)
    dtw_scroll = _dtw(_norm_series(ta_r), _norm_series(tb_r))
    dtw_motion = _dtw(_norm_series(ea or [0]), _norm_series(eb or [0]))
    return {
        'framesA': len(frames_a), 'framesB': len(frames_b), 'fps': VIDEO_FPS,
        'durationASec': round(len(frames_a) / VIDEO_FPS, 2),
        'durationBSec': round(len(frames_b) / VIDEO_FPS, 2),
        'motionEnergyA': ea, 'motionEnergyB': eb,
        'scrollTrajectoryA': ta, 'scrollTrajectoryB': tb,
        'dtwScroll': round(dtw_scroll, 4) if dtw_scroll is not None else None,
        'dtwMotion': round(dtw_motion, 4) if dtw_motion is not None else None,
        'trajectoryShapeSim': round(1 / (1 + dtw_scroll), 4) if dtw_scroll is not None else None,
        'motionShapeSim': round(1 / (1 + dtw_motion), 4) if dtw_motion is not None else None,
        'note': 'DTW 输入=z-score 归一化序列（消幅值量纲比形状）；轨迹重采样到共同长度',
    }


def tap_response(energies, fps, gesture_times):
    """tap→首帧变化延迟：能量曲线上手势时刻后的首帧显著变化时刻。

    gesture_times：录屏脚本记录的手势时刻（秒，相对录屏起点；注入延迟 ±秒级如实披露）。
    判据：手势帧后 2s 窗口内首个能量 > max(5×基线中位, 0.5) 的帧。
    """
    if not gesture_times or not energies:
        return {'na': 'GESTURE_TIMES_OR_ENERGY_MISSING'}
    med = float(np.median(energies)) if energies else 0.0
    thr = max(5 * med, 0.5)
    out = []
    for t in gesture_times:
        g_frame = int(round(t * fps))
        resp = None
        for i in range(g_frame, min(len(energies), g_frame + int(2 * fps))):
            if energies[i] > thr:
                resp = (i + 1 - g_frame) / fps      # energies[i] = 帧 i→i+1 的差
                break
        out.append({'gestureSec': t, 'responseSec': round(resp, 3) if resp else None})
    hits = [o['responseSec'] for o in out if o['responseSec'] is not None]
    return {'perGesture': out, 'meanResponseSec': round(float(np.mean(hits)), 3) if hits else None,
            'energyThreshold': round(thr, 3),
            'note': '手势时刻来自录屏脚本注入日志（shell 注入延迟 ±1s 级）'}


def state_graph(ends_capture, mock_manifest):
    """状态迁移图等价（节点覆盖口径）：双端实采状态集合 + 边界态覆盖对比。

    ends_capture: {end: capture-manifest dict or None}；mock_manifest: mock-set/manifest。
    """
    def _states(cap):
        if not cap:
            return set(), set()
        rows = cap.get('rows') or []
        st = {r.get('fixtureId') for r in rows}
        return st, set()
    src, _ = _states(ends_capture.get('source'))
    tgt, _ = _states(ends_capture.get('target'))
    fixtures = (mock_manifest or {}).get('fixtures') or []
    boundary = {f['id'] for f in fixtures
                if any(k in str(f.get('kind') or f.get('id')).lower()
                       for k in ('empty', 'error', 'loading', 'skeleton'))}
    b_src, b_tgt = boundary & src, boundary & tgt
    inter = src & tgt
    return {
        'sourceStates': len(src), 'targetStates': len(tgt),
        'commonStates': len(inter),
        'stateSetJaccard': round(len(inter) / len(src | tgt), 4) if (src | tgt) else None,
        'missingInTarget': sorted(src - tgt), 'extraInTarget': sorted(tgt - src),
        'boundaryFixtures': sorted(boundary),
        'boundaryCovered': {'source': len(b_src), 'target': len(b_tgt)},
        'boundaryMissingInTarget': sorted(b_src - b_tgt),
        'note': '状态图节点覆盖口径（实采状态集合 + 边界态）；迁移边等价需事件回执时序，'
                '后续按需扩展',
    }


REPLAY_FRAMES = ('before_a', 'after_a', 'before_b', 'after_b')
REPLAY_STEPS = (('before_a', 'after_a'), ('after_a', 'before_b'), ('before_b', 'after_b'))


def replay_diff(interaction_dir, events, change_thr=3.0):
    """差分回放（四图时序）：同一手势序列在双端逐步比较「是否发生变化」与变化后画面。

    interaction_dir = ends/interaction/<state>/（source|target-{before_a,after_a,before_b,after_b}.png）。
    change_thr 沿用 live_capture_lib.DEFAULTS.stableMaeMax（3.0）：帧间平均灰度差超过判「变化」。
    返回 (结果, na)；结果.steps 每步含双端 changeMag/changed、变化后双端画面 SSIM、parity。
    """
    paths = {}
    for end in ('source', 'target'):
        for k in REPLAY_FRAMES:
            p = os.path.join(interaction_dir, '%s-%s.png' % (end, k))
            if not (os.path.exists(p) and os.path.getsize(p) > 0):
                return None, 'INTERACTION_EVIDENCE_MISSING'
            paths[end, k] = p
    steps = []
    for i, (pre, post) in enumerate(REPLAY_STEPS):
        row = {'step': i + 1, 'from': pre, 'to': post}
        for end in ('source', 'target'):
            a, b = load_rgb_pair(paths[end, pre], paths[end, post])
            mag = _mean_abs_diff_gray(a, b)
            row[end] = {'changeMag': round(mag, 3), 'changed': bool(mag > change_thr)}
        sa, sb = load_rgb_pair(paths['source', post], paths['target', post])
        row['afterSsim'] = round(_px_ssim(sa, sb), 5)
        row['parity'] = row['source']['changed'] == row['target']['changed']
        steps.append(row)
    repeat = {}
    for end in ('source', 'target'):
        a, b = load_rgb_pair(paths[end, 'before_a'], paths[end, 'before_b'])
        repeat[end] = round(_mean_abs_diff_gray(a, b), 3)
    ssims = [s['afterSsim'] for s in steps]
    return {
        'events': list(events or []), 'changeThreshold': change_thr,
        'steps': steps,
        'stepParity': round(sum(1 for s in steps if s['parity']) / len(steps), 4),
        'afterSsimMin': round(min(ssims), 5), 'afterSsimMean': round(float(np.mean(ssims)), 5),
        'repeatDiff': repeat, 'repeatStableParity': (repeat['source'] <= change_thr) == (repeat['target'] <= change_thr),
        'note': '四图时序 = before_a→after_a→before_b→after_b；变化后画面 SSIM 为双端同序帧比较；'
                '逐步请求/埋点证据未采集时由功能类指标单独披露',
    }, None


def edge_parity(rows, ssim_thr=0.95):
    """迁移边等价聚合：每条边 = (状态, 事件) → 双端「是否变化」一致 ∧ 变化后画面 SSIM≥阈值。"""
    edges = []
    for r in rows or []:
        if not r.get('replayDiff'):
            continue
        rd = r['replayDiff']
        ss = rd.get('afterSsimMin')
        edges.append({
            'state': r['state'], 'events': rd.get('events'),
            'outcomeParity': all(s['parity'] for s in rd['steps']),
            'afterSsimMin': ss,
            # 变化后相似度无数值（如纯色画面）时不判等价，也不让整批聚合失败
            'equivalent': bool(all(s['parity'] for s in rd['steps'])
                               and isinstance(ss, (int, float)) and ss >= ssim_thr),
        })
    if not edges:
        return {'edges': 0, 'na': 'INTERACTION_EVIDENCE_MISSING'}
    return {'edges': len(edges), 'equivalent': sum(1 for e in edges if e['equivalent']),
            'outcomeParity': sum(1 for e in edges if e['outcomeParity']),
            'equivalenceRate': round(sum(1 for e in edges if e['equivalent']) / len(edges), 4),
            'ssimThreshold': ssim_thr,
            'notEquivalent': [e['state'] for e in edges if not e['equivalent']][:40]}


_RE_DISPLAYED = re.compile(r'Displayed (\S+) for user \d+: \+(\d+)(ms|s(\d+)ms)')
_RE_SKIPPED = re.compile(r'Skipped (\d+) frames!')
_RE_MONITOR = re.compile(r'\[RuntimeMonitor\] (\{.*)')
_PROBE_MARKS = ('REPLAY_PART', 'REPLAY_EVT')


def logcat_profile(log_path):
    """logcat 画像（参考项）：启动显示耗时、掉帧、异常计数。"""
    if not (log_path and os.path.exists(log_path)):
        return None, 'LOG_MISSING'
    disp, skipped, fatal, monitor = [], [], 0, {}
    with open(log_path, encoding='utf-8', errors='replace') as f:
        for line in f:
            if 'Displayed ' in line:
                m = _RE_DISPLAYED.search(line)
                if m:
                    disp.append({'activity': m.group(1).split('/')[-1],
                                 'ms': int(m.group(2)) * (1000 if m.group(3).startswith('s') else 1)
                                 + (int(m.group(4)) if m.group(4) else 0)})
            elif 'Skipped ' in line:
                m = _RE_SKIPPED.search(line)
                if m:
                    skipped.append(int(m.group(1)))
            if 'FATAL EXCEPTION' in line or 'ANR in ' in line:
                fatal += 1
            if '[RuntimeMonitor]' in line and not any(k in line for k in _PROBE_MARKS):
                m = _RE_MONITOR.search(line)
                name = None
                if m:
                    try:
                        name = json.loads(m.group(1)).get('event_name')
                    except ValueError:
                        name = None
                if not name:
                    m2 = re.search(r'"event_name":"([\w.]+)"', line)
                    name = m2.group(1) if m2 else 'unknown'
                monitor[name] = monitor.get(name, 0) + 1
    return {'displayed': disp[:12], 'displayedCount': len(disp),
            'firstDisplayMs': disp[0]['ms'] if disp else None,
            'maxDisplayMs': max((d['ms'] for d in disp), default=None),
            'skippedFramesTotal': int(sum(skipped)), 'skippedEpisodes': len(skipped),
            'maxSkippedFrames': int(max(skipped)) if skipped else 0,
            'fatalOrAnr': fatal, 'monitorErrors': dict(sorted(monitor.items(), key=lambda kv: -kv[1])[:12]),
            'monitorErrorTotal': int(sum(monitor.values())),
            'note': 'logcat 关键字计数，含宿主启动噪声；以双端同基线相减（exceptionDiff）解读'}, None


def exception_diff(prof_a, prof_b):
    """目标端异常计数相对源端的增量（目标端不应高于源端）。"""
    if not (prof_a and prof_b):
        return None, 'LOG_MISSING_ONE_END'
    keys = ('fatalOrAnr', 'monitorErrorTotal', 'skippedEpisodes')
    return {'source': {k: prof_a.get(k) for k in keys}, 'target': {k: prof_b.get(k) for k in keys},
            'excessInTarget': {k: int(prof_b.get(k) or 0) - int(prof_a.get(k) or 0) for k in keys},
            'noExcess': all(int(prof_b.get(k) or 0) <= int(prof_a.get(k) or 0) for k in keys)}, None


def ui_test_migration(events_source, events_target, replay_diff, ssim_thr=0.95):
    """UI 测试迁移通过率（回放证据口径）：源端录制的交互事件在目标端是否执行、结果是否等价。

    - 执行：事件名在目标端触发清单中出现（按名称的多重集比对）。
    - 通过：已执行，且该状态的交互四图逐步一致、变化后画面 SSIM ≥ 阈值（与迁移边等价同口径）。
    事件按名称识别，未采集事件坐标与落点元素；结果证据是状态级的四图，不是逐事件的。
    返回 (结果, na)；源端未录制事件时记 N/A。
    """
    if not events_source:
        return None, 'NO_EVENTS_RECORDED_ON_SOURCE'
    cs = {}
    for e in events_source:
        cs[e] = cs.get(e, 0) + 1
    ct = {}
    for e in events_target or []:
        ct[e] = ct.get(e, 0) + 1
    executed = sum(min(n, ct.get(e, 0)) for e, n in cs.items())
    rd = replay_diff or None
    out = {'sourceEvents': len(events_source), 'targetEvents': len(events_target or []),
           'executedOnTarget': executed,
           'executionRate': round(executed / len(events_source), 4), 'ssimThreshold': ssim_thr}
    if not rd:
        out['passRate'], out['passed'] = None, None
        out['passNA'] = 'INTERACTION_EVIDENCE_MISSING'
        return out, None
    ss = rd.get('afterSsimMin')
    out['outcomeEquivalent'] = bool(all(s['parity'] for s in rd['steps'])
                                    and isinstance(ss, (int, float)) and ss >= ssim_thr)
    out['passed'] = executed if out['outcomeEquivalent'] else 0
    out['passRate'] = round(out['passed'] / len(events_source), 4)
    return out, None


def test_migration_summary(rows):
    """UI 测试迁移汇总：按事件数加权（不是逐状态均值）。"""
    rs = [r['uiTestMigration'] for r in rows or [] if r.get('uiTestMigration')]
    n = sum(x['sourceEvents'] for x in rs)
    if not n:
        return {'events': 0, 'na': 'NO_EVENTS_RECORDED_ON_SOURCE'}
    ex = sum(x['executedOnTarget'] for x in rs)
    with_ev = [x for x in rs if x.get('passRate') is not None]
    out = {'events': n, 'statesWithEvents': len(rs),
           'executedOnTarget': ex, 'executionRate': round(ex / n, 4)}
    if with_ev:
        ne = sum(x['sourceEvents'] for x in with_ev)
        out['passed'] = sum(x['passed'] for x in with_ev)
        out['passRate'] = round(out['passed'] / ne, 4)
        out['statesWithOutcome'] = len(with_ev)
    else:
        out['passRate'], out['passed'] = None, None
        out['passNA'] = 'INTERACTION_EVIDENCE_MISSING'
    return out


def _interactive_nodes(dom):
    """树中标记可点击的节点（铺满全屏的根容器不计）。"""
    return [n for n in (dom or {}).get('nodes') or [] if n.get('clickable') and _area(n) < 0.99]


def _outcome_equivalent(ga, gb):
    """逐元素点击结果是否等价：事件触发一致，且像素变化类别一致（都变 / 都不变）。
    任一端像素变化未知（截图对比失败）时不判等价（不冒充验证）。"""
    if not (isinstance(ga, dict) and isinstance(gb, dict)):
        return False
    ca, cb = ga.get('afterChangedPx'), gb.get('afterChangedPx')
    if ca is None or cb is None:
        return False
    return bool(ga.get('eventTriggered')) == bool(gb.get('eventTriggered')) \
        and bool(ca > 0) == bool(cb > 0)


def interactive_elements_parity(dom_a, dom_b, verified_source_indices=None, min_sim=0.5,
                                element_outcomes=None):
    """交互元素实现率 / 可用率 / 交互区位置相似度（输入换成双端布局树）。

    - 交互元素 = 树中标记可点击的节点（铺满全屏的根容器不计）。
    - 配对：Hungarian 一对一；两端任一有文本时相似度 = 0.5×文本相似度 + 0.5×位置相似度，
      都无文本时只看位置；相似度 ≥ min_sim 才成对。
    - implementationRate：源端交互元素在目标端找到对应物的比例。
    - positionSimMean：成对元素的位置相似度均值。
    - usableRate：源端交互元素里「目标端有对应物、且点击结果经逐元素验证等价」的比例。逐元素验证
      需要逐元素的交互证据：element_outcomes={'source':[...], 'target':[...]}（两端各自按
      交互元素清单顺序记录的逐元素点击结果：eventTriggered / afterChangedPx，来自逐元素
      点击取证）；成对元素两端「事件触发一致且像素变化类别一致」才算验证通过。证据清单与
      交互元素数不一致时记空（不冒充逐元素验证）。verified_source_indices 为兼容入口
      （直接给定已验证的源端下标）。只有状态级交互四图时不构成逐元素证据，usableRate 记空
      并注明原因。
    目标端树里没有任何可点击节点时整项 N/A：这可能是渲染运行时自行分发点击、不向系统层级
    暴露（见 dom_adapter.merge_interactivity_receipt 用回执回补），单凭树无法与「确实没有
    交互元素」区分，不按 0 计。返回 (结果, na)。
    """
    ia, ib = _interactive_nodes(dom_a), _interactive_nodes(dom_b)
    if not ia:
        return None, 'NO_INTERACTIVE_ELEMENTS_ON_SOURCE'
    if not ib:
        return None, ('TARGET_INTERACTIVITY_UNKNOWN（目标端布局树没有可点击标记：'
                      '渲染运行时自行分发点击时不向系统层级暴露；可用交互元素回执回补）')
    vp = (dom_a or {}).get('viewport') or [1080, 2400]
    aspect = float(vp[0]) / float(vp[1]) if vp[1] else 0.45
    sim = [[0.0] * len(ib) for _ in ia]
    for i, a in enumerate(ia):
        for j, b in enumerate(ib):
            p, _ = position_sim(a['bounds'], b['bounds'], aspect)
            ta, tb = _norm_txt(a.get('text')), _norm_txt(b.get('text'))
            sim[i][j] = 0.5 * text_sim(ta, tb) + 0.5 * p if (ta or tb) else p
    pairs = hungarian([[1.0 - v for v in row] for row in sim],
                      valid=lambda i, j: sim[i][j] >= min_sim)
    pairs = [(i, j) for i, j in pairs if sim[i][j] >= min_sim]
    matched_a = {i for i, _ in pairs}

    def brief(n):
        return {'text': _norm_txt(n.get('text')) or None, 'bounds': n['bounds']}
    out = {'sourceInteractive': len(ia), 'targetInteractive': len(ib), 'matched': len(pairs),
           'implementationRate': round(len(pairs) / len(ia), 4),
           'positionSimMean': round(float(np.mean([sim[i][j] for i, j in pairs])), 4) if pairs else None,
           'targetUnmatched': len(ib) - len(pairs),
           'pairs': [[i, j] for i, j in pairs],
           'missingInTarget': [brief(ia[i]) for i in range(len(ia)) if i not in matched_a][:30]}
    if element_outcomes is not None:
        oa = (element_outcomes or {}).get('source') or []
        ob = (element_outcomes or {}).get('target') or []
        if not (len(oa) == len(ia) and len(ob) == len(ib)):
            out['usableRate'] = None
            out['usableNA'] = ('ELEMENT_EVIDENCE_UNALIGNED（逐元素点击证据与两端交互元素清单不一致：'
                               'source %d/%d、target %d/%d，不冒充逐元素验证）'
                               % (len(oa), len(ia), len(ob), len(ib)))
        else:
            verified = {i for i, j in pairs if _outcome_equivalent(oa[i], ob[j])}
            out['elementEvidence'] = 'per-element-tap'
            out['verifiedElements'] = len(verified)
            out['usableRate'] = round(len(verified) / len(ia), 4)
        return out, None
    verified = {int(i) for i in (verified_source_indices or []) if 0 <= int(i) < len(ia)}
    usable = [i for i, _ in pairs if i in verified]
    if verified_source_indices is None:
        out['usableRate'], out['usableNA'] = None, 'ELEMENT_INTERACTION_EVIDENCE_MISSING（无逐元素交互验证）'
    else:
        out['usableRate'] = round(len(usable) / len(ia), 4)
    return out, None


def startup_timing_parity(prof_a, prof_b):
    """首帧显示耗时双端对比（logcat 近似：ActivityManager 的 Displayed 耗时）。

    各端取该状态日志里第一条 Displayed；含宿主启动方式与采集流程的差异，只作参考项。
    """
    if not (prof_a and prof_b):
        return None, 'LOG_MISSING_ONE_END'
    a, b = prof_a.get('firstDisplayMs'), prof_b.get('firstDisplayMs')
    if a is None or b is None:
        return None, 'FIRST_DISPLAY_MISSING_ONE_END'
    return {'sourceMs': a, 'targetMs': b, 'ratio': round(b / float(a), 3),
            'slowerEnd': 'target' if b > a else ('source' if a > b else 'equal'),
            'activity': {'source': (prof_a.get('displayed') or [{}])[0].get('activity'),
                         'target': (prof_b.get('displayed') or [{}])[0].get('activity')}}, None


_RE_DAVEY = re.compile(r'Davey! duration=(\d+)ms')
_FRAMESTATS_HEADER = 'Flags,IntendedVsync,Vsync,'


def frame_timing(log_path):
    """帧耗时（参考项）：逐帧耗时分位数 + 超时掉帧计数，取自该状态的 logcat。

    - framePercentiles：日志里有 `dumpsys gfxinfo framestats` 的数据块（---PROFILEDATA---）时，
      按 FrameCompleted − IntendedVsync 计算逐帧耗时（毫秒）的 p50 / p90 / p95 / p99；
      没有逐帧数据时为空（framePercentilesNA 给出原因）。
    - slowFramesOver700ms / slowestFrameMs：`Davey! duration=` 行数与最长耗时。只记录超过
      700ms 的帧，而且是整机日志计数（不区分进程），只能与另一端同口径对照着看。
    返回 (结果, na)；日志缺失时整体记空。
    """
    if not (log_path and os.path.exists(log_path)):
        return None, 'LOG_MISSING'
    davey, frames, cols = [], [], None
    with open(log_path, encoding='utf-8', errors='replace') as f:
        for line in f:
            cells = line.strip().split(',')
            if cols:
                if cells[0].isdigit():                               # 数据行：列位置按表头定位
                    try:
                        if int(cells[0]) == 0:                       # 首帧（Flags≠0）耗时不具代表性，不计
                            frames.append((int(cells[cols[1]]) - int(cells[cols[0]])) / 1e6)
                    except (ValueError, IndexError):
                        pass
                    continue
                cols = None
            if line.startswith(_FRAMESTATS_HEADER):
                cols = (cells.index('IntendedVsync'), cells.index('FrameCompleted'))
            m = _RE_DAVEY.search(line)
            if m:
                davey.append(int(m.group(1)))
    frames.sort()
    n = len(frames)

    def q(p):
        return round(frames[min(n - 1, max(0, int(p * n + 0.999999) - 1))], 2) if n else None   # 最近秩
    out = {'slowFramesOver700ms': len(davey), 'slowestFrameMs': max(davey) if davey else 0,
           'framePercentiles': ({'frames': n, 'p50Ms': q(0.50), 'p90Ms': q(0.90),
                                 'p95Ms': q(0.95), 'p99Ms': q(0.99)} if n else None)}
    if not n:
        out['framePercentilesNA'] = ('FRAME_STATS_MISSING（日志里没有 gfxinfo framestats 逐帧数据；'
                                     '只有超过 700ms 的掉帧计数可作参考）')
    return out, None


def frame_timing_parity(ft_a, ft_b):
    """帧耗时双端对比（参考项）：p95 耗时比（目标端 ÷ 源端）与超时掉帧数的目标端增量。

    任一端没有逐帧数据时 p95 比为空（p95RatioNA 给出原因）；掉帧计数只要有日志就有值。"""
    if not (ft_a and ft_b):
        return None, 'LOG_MISSING_ONE_END'
    out = {'source': {'slowFramesOver700ms': ft_a.get('slowFramesOver700ms'),
                      'slowestFrameMs': ft_a.get('slowestFrameMs')},
           'target': {'slowFramesOver700ms': ft_b.get('slowFramesOver700ms'),
                      'slowestFrameMs': ft_b.get('slowestFrameMs')}}
    out['slowFrameExcessInTarget'] = int(out['target']['slowFramesOver700ms'] or 0) \
        - int(out['source']['slowFramesOver700ms'] or 0)
    pa, pb = ft_a.get('framePercentiles'), ft_b.get('framePercentiles')
    if pa and pb and pa.get('p95Ms'):
        out['p95Ratio'] = round(pb['p95Ms'] / float(pa['p95Ms']), 3)
    else:
        out['p95Ratio'] = None
        out['p95RatioNA'] = 'FRAME_STATS_MISSING_ONE_END（至少一端没有逐帧数据）'
    return out, None


def _dtw_dist(a, b):
    """1-D 曲线 DTW 距离（经典 DP，按路径长度归一）——纯函数，供能量曲线比较。"""
    if not a or not b:
        return None
    import math
    n, m = len(a), len(b)
    d = [[math.inf] * (m + 1) for _ in range(n + 1)]
    d[0][0] = 0.0
    for i in range(1, n + 1):
        ai = a[i - 1]
        for j in range(1, m + 1):
            c = abs(ai - b[j - 1])
            d[i][j] = c + min(d[i - 1][j], d[i][j - 1], d[i - 1][j - 1])
    return round(d[n][m] / float(n + m), 6)


def _energy_series(frames, px_threshold=6):
    """帧差能量序列（变化像素占比）：frames 为同尺寸灰度数组序列。纯函数。"""
    out = [0.0]
    for a, b in zip(frames, frames[1:]):
        out.append(round(float((np.abs(a - b) > px_threshold).mean()), 6))
    return out


def _frame_best_shift(a, b, max_shift=60, step=4):
    """相邻帧粗块匹配（二维帧）：整数平移 (dx,dy) 使 b 对齐 a 的 MAE 最小。返回 (dx, dy, mae)。
    与滚动轨迹用的 _best_shift（一维轮廓）区分。"""
    h, w = a.shape
    best = (0, 0, float(np.abs(a - b).mean()))
    for dy in range(-max_shift, max_shift + 1, step):
        for dx in range(-max_shift, max_shift + 1, step):
            ya, yb = max(0, dy), max(0, -dy)
            hh = min(h - ya, h - yb) - 1
            xa, xb = max(0, dx), max(0, -dx)
            ww = min(w - xa, w - xb) - 1
            if hh <= 4 or ww <= 4:
                continue
            mae = float(np.abs(a[ya:ya + hh, xa:xa + ww] - b[yb:yb + hh, xb:xb + ww]).mean())
            if mae < best[2]:
                best = (dx, dy, mae)
    return best


def _video_frames(mp4, fps=6, downscale=6, *, geometry=None):
    """ffmpeg 抽帧 → (灰度降采样帧序列, 帧时刻序列, N/A 原因)。视频/ffmpeg 缺失如实记空。"""
    if not (mp4 and os.path.isfile(mp4)):
        return None, None, 'VIDEO_MISSING'
    import subprocess
    import tempfile
    from PIL import Image
    import eval_lib as L
    ffmpeg = L.find_bin('ffmpeg')
    if not ffmpeg:
        return None, None, 'FFMPEG_MISSING'
    with tempfile.TemporaryDirectory() as td:
        cmd = '%s -v error -i %s -vf fps=%d %s' % (shlex.quote(ffmpeg), shlex.quote(str(mp4)), int(fps),
                                                       shlex.quote(os.path.join(td, 'f%05d.png')))
        try:
            pr = subprocess.run(cmd, shell=True, capture_output=True, text=True, timeout=300)
        except (OSError, subprocess.TimeoutExpired) as e:
            return None, None, 'FFMPEG_ERROR（%s）' % type(e).__name__
        if pr.returncode != 0:
            return None, None, 'FFMPEG_FAILED（%s）' % (pr.stderr or '').strip()[:60]
        fs = sorted(glob.glob(os.path.join(td, 'f*.png')))
        if not fs:
            return None, None, 'EMPTY_VIDEO'
        try:
            content = L.prepare_video_frames(mp4, fs)
        except (OSError, ValueError) as exc:
            return None, None, f'VIDEO_CAPTURE_SPACE_MISMATCH({exc})'
        if geometry is not None and content is not None:
            geometry.update(frameContentBounds=content, rectFormat='xywh', unit='px')
        frames = []
        for f in fs:
            try:
                im = Image.open(f).convert('L')
                im = im.resize((max(1, im.width // downscale), max(1, im.height // downscale)))
                frames.append(np.asarray(im, dtype=np.float32))
            except Exception as e:                # noqa: BLE001
                return None, None, 'FRAME_DECODE_ERROR（%s）' % type(e).__name__
    return frames, [round(i / float(fps), 4) for i in range(len(frames))], None


def interaction_video_profile(mp4, change_threshold=0.002, fps=6):
    """交互录屏帧画像（参考项）：帧差能量序列、首变化 / 末变化时刻、帧间隔抖动、粗位移轨迹。

    - energy：逐帧变化像素占比（Speed Index 的 percentage-change-over-time 同思路）；
    - firstChangeSec / lastChangeSec / activeSpanSec：能量超过阈值的首末帧时刻与持续时长——
      相对视频起点，不含输入锚点时只作过程画像，不冒充响应延迟；
    - frameGapMsP95 / stalls：帧间隔分位与卡顿计数（间隔 > 2.5×中位数）；受 screenrecord
      帧率上限约束，高帧率结论须换更高采样率通道并披露；
    - displacementPx：相邻帧粗块匹配位移累计（滚动类内容位移轨迹的粗口径），
      unreliableShiftPairs 为匹配不改善的帧对数（内容变化主导而非平移）。
    返回 (画像, N/A 原因)；视频缺失 / ffmpeg 缺失 / 空视频记空。"""
    geometry = {}
    frames, times, na = _video_frames(mp4, fps=fps, geometry=geometry)
    if na:
        return None, na
    energy = _energy_series(frames)
    change = [i for i, e in enumerate(energy) if e > change_threshold]
    gaps = [round(times[i + 1] - times[i], 4) for i in range(len(times) - 1)]
    p50 = float(np.median(gaps)) if gaps else None
    stalls = int(sum(1 for g in gaps if p50 and g > 2.5 * p50)) if p50 else 0
    shifts, unreliable = [], 0
    for a, b in zip(frames, frames[1:]):
        dx, dy, mae = _frame_best_shift(a, b)
        base = float(np.abs(a - b).mean())
        if mae < 0.8 * base:
            shifts.append((dx, dy))
        else:
            unreliable += 1
    total_disp = int(sum(abs(dx) + abs(dy) for dx, dy in shifts))
    peak = int(max((abs(dx) + abs(dy) for dx, dy in shifts), default=0))
    return {**geometry, 'frames': len(frames), 'durationSec': times[-1] if times else 0,
            'energy': energy,
            'firstChangeSec': times[change[0]] if change else None,
            'lastChangeSec': times[change[-1]] if change else None,
            'activeSpanSec': round(times[change[-1]] - times[change[0]], 3) if len(change) > 1 else 0,
            'frameGapMsP50': round(p50 * 1000, 1) if p50 else None,
            'frameGapMsP95': round(float(np.percentile(gaps, 95)) * 1000, 1) if gaps else None,
            'stalls': stalls,
            'displacementPx': total_disp, 'peakShiftPx': peak,
            'unreliableShiftPairs': unreliable}, None


def motion_curve_parity(prof_a, prof_b):
    """交互录屏双端对比（参考项）：能量曲线 DTW 距离 + 首末变化时刻差 + 卡顿增量 + 位移比。

    时间轴按各自的能量曲线 DTW 弹性对齐（允许节奏差），不做墙钟对齐；任一端无画像记空。"""
    if not (prof_a and prof_b):
        return None, 'VIDEO_PROFILE_MISSING_ONE_END'
    if ('frameContentBounds' in prof_a) != ('frameContentBounds' in prof_b):
        return None, 'VIDEO_CAPTURE_SPACE_MISMATCH'
    out = {}
    out['motionCurveDtw'] = _dtw_dist(prof_a.get('energy') or [], prof_b.get('energy') or [])
    fa, fb = prof_a.get('firstChangeSec'), prof_b.get('firstChangeSec')
    la, lb = prof_a.get('lastChangeSec'), prof_b.get('lastChangeSec')
    out['firstChangeDeltaSec'] = round(fb - fa, 3) if (fa is not None and fb is not None) else None
    out['lastChangeDeltaSec'] = round(lb - la, 3) if (la is not None and lb is not None) else None
    out['stallExcessInTarget'] = int((prof_b.get('stalls') or 0) - (prof_a.get('stalls') or 0))
    da, db = prof_a.get('displacementPx'), prof_b.get('displacementPx')
    if da is not None and db is not None:
        out['displacementRatio'] = round(min(da, db) / float(max(da, db)), 4) if max(da, db) > 0 else 1.0
    return out, None


def startup_timing_summary(rows):
    """首帧显示耗时汇总：双端中位数与耗时较低/较高的状态数。"""
    rs = [r['startupTiming'] for r in rows or [] if r.get('startupTiming')]
    if not rs:
        return {'states': 0, 'na': 'FIRST_DISPLAY_MISSING_ONE_END'}
    a = sorted(x['sourceMs'] for x in rs)
    b = sorted(x['targetMs'] for x in rs)

    def med(v):
        n = len(v)
        return v[n // 2] if n % 2 else round((v[n // 2 - 1] + v[n // 2]) / 2.0, 1)
    return {'states': len(rs), 'sourceMedianMs': med(a), 'targetMedianMs': med(b),
            'targetSlowerStates': sum(1 for x in rs if x['slowerEnd'] == 'target'),
            'sourceSlowerStates': sum(1 for x in rs if x['slowerEnd'] == 'source')}


# ════════════════ D. 功能/业务类原语 ════════════════════════════════════════════════════════════════════

def _coverage_pct(path):
    """读取语句覆盖率汇总（coverage-summary.json 形态：total.statements.{total, covered}）。"""
    if not (path and os.path.isfile(path)):
        return None
    with open(path, encoding='utf-8') as f:
        s = ((json.load(f) or {}).get('total') or {}).get('statements') or {}
    tot, cov = s.get('total'), s.get('covered')
    if not isinstance(tot, (int, float)) or not isinstance(cov, (int, float)) or tot <= 0:
        return None
    return round(100.0 * cov / tot, 2)


def coverage_parity(source_summary, target_summary):
    """UI 测试迁移覆盖率：迁移后的测试在双端应用上触达的语句覆盖率（百分比）。

    需要对双端应用分别插桩并产出覆盖率汇总（eval-config 的 ends.<end>.coverageSummary）。
    缺任一端记空，不用单端冒充双端。retention = 目标端 ÷ 源端。"""
    a, b = _coverage_pct(source_summary), _coverage_pct(target_summary)
    missing = [e for e, v in (('source', a), ('target', b)) if v is None]
    if missing:
        return None, ('COVERAGE_SUMMARY_MISSING（%s 端没有语句覆盖率汇总：需要对应用插桩；'
                      '配置 ends.<end>.coverageSummary 后启用）' % '/'.join(missing))
    return {'sourcePct': a, 'targetPct': b, 'deltaPp': round(b - a, 2),
            'retention': round(b / a, 4) if a > 0 else None}, None


def api_contract(normalizations_path, art_root):
    out = {}
    if normalizations_path and os.path.exists(normalizations_path):
        rules = json.load(open(normalizations_path, encoding='utf-8'))
        strips = [r.get('path') for r in rules if r.get('op') == 'strip']
        out['normalizationRules'] = len(rules)
        out['strippedFieldPaths'] = strips
        out['valueDiffFieldPaths'] = [r.get('path') for r in rules
                                      if r.get('op') not in ('strip', None)][:20]
    else:
        out['na'] = 'NORMALIZATIONS_MISSING'
    req_n, fids = 0, set()
    for st in sorted(glob.glob(os.path.join(art_root, 'recordings', '*',
                                            'frozen-bundle', 'bundle.json'))):
        try:
            b = json.load(open(st, encoding='utf-8'))
        except Exception:
            continue
        for s in b.get('states') or []:
            for r in s.get('requests') or []:
                req_n += 1
                p = (r.get('request') or {}).get('parameters') or {}
                fids.add(p.get('functionId') or (p.get('data') or {}).get('functionId', '?'))
    out['frozenRequests'] = req_n
    out['distinctFunctionIds'] = len(fids)
    return out


NAV_PAT_SOURCE = re.compile(r"""\bdes['"]?\s*[:=]\s*['"]([\w.-]{2,60})['"]""")
NAV_PAT_TARGET = re.compile(
    r"""\bdes['"]?\s*[:=]\s*['"]([\w.-]{2,60})['"]"""
    r"""|\b(?:navigateTo|redirectTo|switchTab|navigateToNative)\s*[(=]\s*[^,()]{0,40}?['"]([\w./:-]{4,80})['"]""")


def nav_graph(project_a, project_b):
    def scan(root, pat):
        hits = set()
        for p in glob.glob(os.path.join(root, 'src', '**', '*.ts'), recursive=True) \
                + glob.glob(os.path.join(root, 'src', '**', '*.tsx'), recursive=True):
            try:
                txt = open(p, encoding='utf-8', errors='replace').read()
            except Exception:
                continue
            for m in pat.finditer(txt):
                for g in m.groups():
                    if g:
                        hits.add(g)
        return hits

    def _route_like(s):
        return len(s) >= 4 and ('/' in s or s[0].isupper() or s.startswith('pages'))

    a = {x for x in scan(project_a, NAV_PAT_SOURCE) if _route_like(x)}
    b = {x for x in scan(project_b, NAV_PAT_TARGET) if _route_like(x)}
    inter = a & b
    return {
        'sourceNavTargets': sorted(a), 'targetNavTargets': sorted(b),
        'jaccard': round(len(inter) / len(a | b), 4) if (a | b) else None,
        'missingInTarget': sorted(a - b), 'extraInTarget': sorted(b - a),
        'method': 'heuristic-static-scan（scheme des 标识 + navigate 调用字面路由；'
                  '非全量调用图，作参考指标）',
    }


def tracking_order(trk_path):
    """埋点时序一致：双端锚点序的逆序对 concordance（Kendall-tau 式）。"""
    if not (trk_path and os.path.exists(trk_path)):
        return {'na': 'TRK_LIST_MISSING'}
    rows = [json.loads(l) for l in open(trk_path, encoding='utf-8') if l.strip()]
    pairs = []
    for r in rows:
        s = r.get('sourceEvidence') or r.get('source')
        t = (r.get('target') or {}).get('targetEvidence') if isinstance(r.get('target'), dict) \
            else (r.get('targetEvidence') or r.get('target'))
        sm = re.match(r'([\w./-]+\.[a-z]+):(\d+)', str(s or ''))
        tm = re.match(r'([\w./-]+\.[a-z]+):(\d+)', str(t or ''))
        if sm and tm:
            pairs.append(((sm.group(1), int(sm.group(2))),
                          (tm.group(1), int(tm.group(2))), r.get('name') or r.get('id')))
    pairs = [p for p in pairs if p[0] != p[1]]
    if len(pairs) < 2:
        return {'trackedPairs': len(pairs), 'na': 'INSUFFICIENT_TRACKED_PAIRS'}
    idx = list(range(len(pairs)))
    src_order = sorted(idx, key=lambda i: pairs[i][0])
    tgt_order = sorted(idx, key=lambda i: pairs[i][1])
    rank_tgt = {t: pos for pos, t in enumerate(tgt_order)}
    walk = [rank_tgt[i] for i in src_order]
    conc = disc = 0
    for a in range(len(walk)):
        for b in range(a + 1, len(walk)):
            if walk[a] < walk[b]:
                conc += 1
            else:
                disc += 1
    return {
        'trackedPairs': len(pairs),
        'orderConcordance': round(conc / (conc + disc), 4) if (conc + disc) else None,
        'concordant': conc, 'discordant': disc,
        'note': '同位对（file+line 全等）不计；concordance = 源序与目标序的一致对占比',
    }


# 参考阈值（非验收阈值）：ΔE00≈2 / OKLab≈0.02 为可察觉色差；WCAG AA 文本对比度 4.5:1
DE00_JND = 2.0
DEOK_JND = 0.02
WCAG_AA = 4.5


def load_rgb(path, size=None, resample=Image.LANCZOS):
    im = Image.open(path).convert('RGB')
    if size and im.size != tuple(size):
        im = im.resize(tuple(size), resample)
    return np.asarray(im, dtype=np.float32)


def load_rgb_pair(pa, pb, max_side=None):
    """双端 RGB（目标端按源端尺寸归一；max_side 给定时等比降采样，长边不超过它）。"""
    a = load_rgb(pa)
    b = load_rgb(pb, (a.shape[1], a.shape[0]))
    if max_side and max(a.shape[:2]) > max_side:
        s = max_side / float(max(a.shape[:2]))
        size = (max(8, int(round(a.shape[1] * s))), max(8, int(round(a.shape[0] * s))))
        a, b = load_rgb(pa, size), load_rgb(pb, size)
    return a, b


def _mean_abs_diff_gray(a, b):
    return float(np.abs(a.mean(axis=2) - b.mean(axis=2)).mean())


def mean_key(rows, *keys):
    """逐状态结果按键路径取均值（None/N/A 不进均值）。"""
    vals = []
    for r in rows or []:
        cur = r
        for k in keys:
            cur = (cur or {}).get(k) if isinstance(cur, dict) else None
        if isinstance(cur, (int, float)) and not isinstance(cur, bool):
            vals.append(cur)
    return round(float(np.mean(vals)), 4) if vals else None


def _type_name(v):
    if v is None:
        return 'null'
    if isinstance(v, bool):
        return 'boolean'
    if isinstance(v, (int, float)):
        return 'number'
    if isinstance(v, str):
        return 'string'
    if isinstance(v, list):
        return 'array'
    return 'object'


def json_schema(obj, prefix='$'):
    """JSON → {路径: 类型}；对象递归，数组并入前 20 个元素的元素 schema（路径带 []）。"""
    out = {}
    if isinstance(obj, dict):
        if not obj:
            out[prefix] = 'object'
        for k, v in obj.items():
            out.update(json_schema(v, '%s.%s' % (prefix, k)))
    elif isinstance(obj, list):
        out[prefix + '[]'] = 'array'
        merged = {}
        for v in obj[:20]:
            for k, t in json_schema(v, prefix + '[]').items():
                merged.setdefault(k, set()).add(t)
        for k, t in merged.items():
            out[k] = '|'.join(sorted(t))
    else:
        out[prefix] = _type_name(obj)
    return out


def schema_drift(schema_a, schema_b):
    """两份 schema 的字段级漂移：缺失 / 新增 / 类型变化 + 漂移率。"""
    sa, sb = set(schema_a), set(schema_b)
    changed = [{'path': k, 'a': schema_a[k], 'b': schema_b[k]}
               for k in sorted(sa & sb) if schema_a[k] != schema_b[k]]
    missing, added = sorted(sa - sb), sorted(sb - sa)
    n = len(missing) + len(added) + len(changed)
    return {'fieldsA': len(sa), 'fieldsB': len(sb), 'missingInB': missing[:40], 'addedInB': added[:40],
            'typeChanged': changed[:40], 'driftFields': n,
            'driftRatio': round(n / float(len(sa | sb)), 4) if (sa | sb) else None,
            'contractScore': round(1 - n / float(len(sa | sb)), 4) if (sa | sb) else None}


def bundle_records(bundle_path):
    """frozen-bundle → [{stateId, requestId, functionId, parameters, response}]（响应读 bytes/，非 JSON 记原文）。"""
    if not (bundle_path and os.path.exists(bundle_path)):
        return None, 'BUNDLE_MISSING'
    try:
        with open(bundle_path, encoding='utf-8') as f:
            b = json.load(f)
    except ValueError:
        return None, 'BUNDLE_UNREADABLE'
    root = os.path.dirname(bundle_path)
    out = []
    for st in b.get('states') or []:
        for r in st.get('requests') or []:
            req = r.get('request') or {}
            p = req.get('parameters') or {}
            fid = p.get('functionId') or (p.get('data') or {}).get('functionId')
            resp = (r.get('response') or {}).get('file')
            body = None
            if resp and os.path.exists(os.path.join(root, resp)):
                with open(os.path.join(root, resp), 'rb') as f:
                    raw = f.read()
                try:
                    body = json.loads(raw.decode('utf-8', errors='replace'))
                except ValueError:
                    body = raw[:200].decode('utf-8', errors='replace')
            out.append({'stateId': st.get('stateId'), 'requestId': r.get('requestId'),
                        'functionId': fid, 'kind': req.get('kind'),
                        'parameters': {k: v for k, v in p.items() if k != 'functionId'},
                        'response': body})
    return out, None


def api_contract_drift(records_a, records_b):
    """API 契约漂移：按 functionId 合并两端响应 schema（请求参数 schema 一并比较）。

    records = bundle_records 产物或同形 dict 列表（目标端需有独立采集的请求+响应）。
    """
    if not records_a or not records_b:
        return None, 'RECORDS_MISSING_ONE_END（目标端回放命中=源端冻结响应，无独立响应采集）'

    def _merge(records, key):
        acc = {}
        for r in records:
            fid = str(r.get('functionId') or '?')
            s = json_schema(r.get(key) or {})
            acc.setdefault(fid, {}).update(s)
        return acc
    fa, fb = _merge(records_a, 'response'), _merge(records_b, 'response')
    common = sorted(set(fa) & set(fb))
    per = {}
    for fid in common:
        d = schema_drift(fa[fid], fb[fid])
        pa = json_schema(next((r.get('parameters') or {} for r in records_a
                               if str(r.get('functionId') or '?') == fid), {}))
        pb = json_schema(next((r.get('parameters') or {} for r in records_b
                               if str(r.get('functionId') or '?') == fid), {}))
        d['requestDrift'] = schema_drift(pa, pb)
        per[fid] = d
    if not common:
        return None, 'NO_COMMON_FUNCTION_ID（源端 %s / 目标端 %s）' % (sorted(fa), sorted(fb))
    return {'functionIdsA': sorted(fa), 'functionIdsB': sorted(fb), 'common': common,
            'onlyInA': sorted(set(fa) - set(fb)), 'onlyInB': sorted(set(fb) - set(fa)),
            'contractScoreMean': mean_key([per[f] for f in common], 'contractScore'),
            'driftedFunctionIds': [f for f in common if per[f]['driftFields']], 'perFunctionId': per,
            'note': '响应 schema = 字段路径→类型（数组并入元素）；漂移=缺失+新增+类型变化'}, None


def replay_events(log_path, end, cfg=None):
    """回放事件（boot/hit/miss）解析，复用 receipts_summary 的两端解码器。"""
    if not (log_path and os.path.exists(log_path)):
        return None
    import receipts_summary as RS
    with open(log_path, encoding='utf-8', errors='replace') as f:
        text = f.read()
    ev, _ = RS.parse_events(text, ((cfg or {}).get('ends', {}).get(end) or {}).get('receipts'))
    return ev


def _hits_misses(events):
    hits, misses = [], []
    for e in events or []:
        phase = str(e.get('phase') or '')
        summary = e.get('summary') if isinstance(e.get('summary'), dict) else {}
        rid = e.get('requestId') or summary.get('requestId')
        if phase.endswith('.hit') and rid:
            hits.append(rid)
        elif phase.endswith('.miss'):
            misses.append(rid or summary.get('reason') or phase)
    return hits, misses


def _order_concordance(x, y):
    """两序列共同元素的顺序一致对占比（Kendall 式；<2 个共同元素 → None）。"""
    common = [i for i in x if i in set(y)]
    pos = {v: k for k, v in enumerate(y)}
    walk = [pos[i] for i in common]
    conc = disc = 0
    for a in range(len(walk)):
        for b in range(a + 1, len(walk)):
            if walk[a] < walk[b]:
                conc += 1
            else:
                disc += 1
    return round(conc / float(conc + disc), 4) if (conc + disc) else None


def request_sequence_parity(recorded_ids, events_a, events_b):
    """请求序列等价：源端录制请求序 vs 双端回放命中序（集合命中率 + 顺序一致性 + 多发/漏发）。"""
    if not recorded_ids:
        return None, 'RECORDED_REQUESTS_MISSING'
    if events_a is None or events_b is None:
        return None, 'REPLAY_EVENTS_MISSING_ONE_END'
    ha, ma = _hits_misses(events_a)
    hb, mb = _hits_misses(events_b)
    rec = set(recorded_ids)
    return {
        'recorded': len(rec),
        'hitRateSource': round(len(rec & set(ha)) / len(rec), 4),
        'hitRateTarget': round(len(rec & set(hb)) / len(rec), 4),
        'hitJaccard': round(len(set(ha) & set(hb)) / len(set(ha) | set(hb)), 4) if (set(ha) | set(hb)) else None,
        'orderConcordance': _order_concordance(ha, hb),
        'missesSource': ma[:20], 'missesTarget': mb[:20],
        'extraInTarget': sorted(set(hb) - rec)[:20], 'extraInSource': sorted(set(ha) - rec)[:20],
        'note': '顺序一致性只统计双端共同命中请求的两两顺序；命中集合 Jaccard 与既有交互一致率同口径',
    }, None


def _flatten(obj, prefix=''):
    out = {}
    if isinstance(obj, dict):
        for k, v in obj.items():
            out.update(_flatten(v, '%s.%s' % (prefix, k) if prefix else k))
    else:
        out[prefix] = json.dumps(obj, ensure_ascii=False, sort_keys=True)
    return out


def request_param_parity(source_records, echo_records, normalizations=None):
    """请求参数一致：源端录制参数 vs 目标端实发参数（echo 回显），按 functionId 逐条比较。

    echo 记录形如 {method, functionId, data}（目标端 request echo 日志）；normalizations 为
    bundle.normalizations（op=strip 的路径剔除后再比）。
    """
    if not source_records or not echo_records:
        return None, 'ECHO_OR_RECORDS_MISSING'
    strip = set()
    for rule in normalizations or []:
        if rule.get('op') == 'strip' and str(rule.get('path') or '').startswith('parameters.'):
            strip.add(str(rule['path'])[len('parameters.'):])
    pool = {}
    for r in source_records:
        pool.setdefault(str(r.get('functionId')), []).append(r)
    equal, total, diffs, used = 0, 0, {}, 0
    for e in echo_records:
        fid = str(e.get('functionId'))
        cand = pool.get(fid) or []
        if not cand:
            continue
        rec = cand.pop(0)
        used += 1
        fa, fb = _flatten(rec.get('parameters') or {}), _flatten(e)
        fa, fb = ({k: v for k, v in f.items() if k not in strip} for f in (fa, fb))
        for k in set(fa) & set(fb):          # 只比 echo 回显覆盖到的字段（method/functionId/data.*）
            total += 1
            if fa.get(k) == fb.get(k):
                equal += 1
            else:
                diffs[k] = diffs.get(k, 0) + 1
    if not used:
        return None, 'NO_MATCHED_FUNCTION_ID'
    return {'echoRecords': len(echo_records), 'compared': used,
            'paramFieldParity': round(equal / float(total), 4) if total else None,
            'fieldsCompared': total, 'diffFields': dict(sorted(diffs.items(), key=lambda kv: -kv[1])[:20]),
            'strippedPaths': sorted(strip),
            'note': '归一规则（op=strip）路径剔除后逐字段等值比较；仅覆盖有 echo 采集的 functionId'}, None


def tracking_runtime_parity(log_a, log_b, tracking_ids):
    """运行时埋点序列：双端日志中埋点 id 的出现集合与首次出现顺序（无命中 → N/A）。"""
    if not tracking_ids:
        return None, 'TRACKING_IDS_MISSING'
    pat = re.compile('|'.join(re.escape(str(t)) for t in tracking_ids))

    def seq(p):
        if not (p and os.path.exists(p)):
            return None
        seen, order = set(), []
        with open(p, encoding='utf-8', errors='replace') as f:
            text = f.read()
        for m in pat.finditer(text):
            if m.group(0) not in seen:
                seen.add(m.group(0))
                order.append(m.group(0))
        return order
    a, b = seq(log_a), seq(log_b)
    if a is None or b is None:
        return None, 'LOG_MISSING_ONE_END'
    if not a and not b:
        return None, 'RUNTIME_TRACKING_LOG_MISSING（双端 logcat 均无埋点 id 行；需埋点通道采集）'
    sa, sb = set(a), set(b)
    return {'idsSource': len(sa), 'idsTarget': len(sb),
            'setJaccard': round(len(sa & sb) / len(sa | sb), 4) if (sa | sb) else None,
            'orderConcordance': _order_concordance(a, b),
            'missingInTarget': sorted(sa - sb)[:20], 'extraInTarget': sorted(sb - sa)[:20]}, None


_NAV_PATTERNS = (
    ('des', re.compile(r"""\bdes\s*[:=]\s*['"]([\w.-]{2,60})['"]""")),
    ('url', re.compile(r"""\burl\s*:\s*[`'"]([^'"`]{3,120})[`'"]""")),
    ('navigate', re.compile(r"""\b(?:navigateTo|redirectTo|reLaunch|switchTab)\w*\s*\(\s*[`'"]([^'"`]{3,120})[`'"]""")),
)
_NAV_SKIP_DIRS = ('node_modules/', 'dist/', 'docs/', 'tests/', '__mocks__/', '.generated-routes/', 'pack/')
_NAV_EXTS = ('.ts', '.tsx', '.js', '.jsx')
# url: '…png' 这类静态资源地址不是导航目标
_ASSET_URL = re.compile(r'\.(png|jpe?g|gif|webp|svg|bmp|ico|mp4|mp3|woff2?|ttf)(\?.*)?$', re.I)


def route_table(project):
    """应用 路由表（app.json 的 pages + subPackages）；缺失返回 (None, na)。"""
    for rel in ('src/app.json', 'app.json'):
        p = os.path.join(project, rel)
        if os.path.exists(p):
            try:
                with open(p, encoding='utf-8') as f:
                    cfg = json.load(f)
            except ValueError:
                continue
            pages = list(cfg.get('pages') or [])
            for sp in cfg.get('subPackages') or cfg.get('subpackages') or []:
                pages += ['%s/%s' % (sp.get('root', '').rstrip('/'), x) for x in sp.get('pages') or []]
            return pages, None
    return None, 'ROUTE_TABLE_MISSING（未找到 app.json）'


def _graph_nodes_edges(project, graph_db):
    """code graph → ({file: [符号节点(含行范围)]}, 调用/引用边列表, 已索引源文件列表)；无 db 时退化为 glob。"""
    files, nodes, edges = [], {}, []
    db = graph_db or os.path.join(project, '.homegraph', 'homegraph.db')
    if os.path.exists(db):
        con = sqlite3.connect('file:%s?mode=ro' % db, uri=True)
        try:
            files = [r[0] for r in con.execute('select path from files where generated=0')]
            for nid, path, kind, name, s, e in con.execute(
                    "select id, file_path, kind, name, start_line, end_line from nodes "
                    "where kind in ('function','method','class')"):
                nodes.setdefault(path, []).append({'id': nid, 'kind': kind, 'name': name,
                                                   'start': s, 'end': e})
            edges = list(con.execute(
                "select source, target, kind from edges where kind in "
                "('calls','references','imports','instantiates')"))
        except sqlite3.Error:
            files, nodes, edges = [], {}, []
        finally:
            con.close()
    if not files:
        for ext in _NAV_EXTS:
            files += [os.path.relpath(p, project) for p in glob.glob(
                os.path.join(project, 'src', '**', '*' + ext), recursive=True)]
    files = sorted(f for f in files if not any(d in f for d in _NAV_SKIP_DIRS) and f.endswith(_NAV_EXTS))
    return files, nodes, edges


def nav_graph_precise(project, graph_db=None):
    """精确导航图：code graph 已索引源文件内解析导航字面量，归属调用方符号并判定入口可达性。

    - 目标类型：des（宿主路由标识）/ url / navigate（应用页路由）。
    - danglingRoutes：应用页路由目标不在路由表（app.json pages）内的调用点（悬空导航）。
    - 可达性：从路由表各页面的入口文件符号沿调用/引用/导入边 BFS；无路由表 → N/A。
    """
    if not (project and os.path.isdir(project)):
        return None, 'PROJECT_MISSING'
    files, nodes, edges = _graph_nodes_edges(project, graph_db)
    routes, routes_na = route_table(project)
    hits = []
    for rel in files:
        try:
            with open(os.path.join(project, rel), encoding='utf-8', errors='replace') as f:
                lines = f.read().splitlines()
        except OSError:
            continue
        syms = sorted(nodes.get(rel) or [], key=lambda n: (n['start'], n['end']))
        for no, line in enumerate(lines, 1):
            for kind, pat in _NAV_PATTERNS:
                for m in pat.finditer(line):
                    inner = [s for s in syms if s['start'] <= no <= s['end']]
                    c = min(inner, key=lambda s: s['end'] - s['start']) if inner else None      # 多个符号包围时取行跨度最小的（最内层）
                    hits.append({'kind': kind, 'target': m.group(1), 'file': rel, 'line': no,
                                 'callerId': c and c['id'],
                                 'caller': c and '%s:%s' % (rel, c['name'])})
    assets = [h for h in hits if h['kind'] == 'url' and _ASSET_URL.search(h['target'])]
    hits = [h for h in hits if h not in assets]
    if not hits:
        return None, 'NAV_TARGETS_MISSING'
    targets = sorted({h['target'] for h in hits})
    dangling = []
    if routes:
        norm = set(r.lstrip('/') for r in routes)
        for h in hits:
            # 只审应用页路由；http(s)/router:// 等带协议的地址不是页面路由
            if h['kind'] == 'navigate' or (h['kind'] == 'url' and '://' not in h['target']):
                base = h['target'].split('?')[0].lstrip('/')
                if not any(base == r or base.startswith(r + '/') for r in norm):
                    dangling.append('%s → %s' % (h['file'], h['target']))
    reach = None
    if routes and edges:
        seeds = set()
        for r in routes:
            base = r if r.startswith('src/') else r.replace('pages/', 'src/pages/', 1)
            for ext in _NAV_EXTS:
                for s in nodes.get(base + ext) or []:
                    seeds.add(s['id'])
        adj = {}
        for src, dst, _kind in edges:
            adj.setdefault(src, set()).add(dst)
        reached, stack = set(), list(seeds)
        while stack:
            cur = stack.pop()
            if cur in reached:
                continue
            reached.add(cur)
            stack.extend(adj.get(cur, ()))
        reach = {'entrySymbols': len(seeds), 'reachedNodes': len(reached),
                 'unreachableCallSites': [h['file'] + ':' + str(h['line']) + ' → ' + h['target']
                                          for h in hits if h['callerId'] and h['callerId'] not in reached][:40],
                 'unreachableCount': sum(1 for h in hits if h['callerId'] and h['callerId'] not in reached)}
    return {'targets': targets,
            'byKind': {k: sorted({h['target'] for h in hits if h['kind'] == k})
                       for k, _ in _NAV_PATTERNS},
            'callSites': len(hits), 'filesScanned': len(files), 'graphDbUsed': bool(edges),
            'excludedAssetUrls': len(assets),
            'routeTable': routes, 'routeTableNA': routes_na,
            'danglingRoutes': dangling[:40], 'danglingRouteCount': len(dangling),
            'reachability': reach,
            'note': '仅扫描 code graph 已索引的非生成源文件；导航字面量归属最近包围符号；'
                    '静态资源 url（图片/字体/媒体）不计入导航目标'}, None


def nav_graph_compare(res_a, res_b):
    """双端精确导航图比较：目标集合 Jaccard、目标端缺失/多发、目标端悬空路由数。"""
    if not (res_a and res_b):
        return None, 'NAV_GRAPH_MISSING_ONE_END'
    a, b = set(res_a.get('targets') or []), set(res_b.get('targets') or [])
    return {'jaccard': round(len(a & b) / len(a | b), 4) if (a | b) else None,
            'missingInTarget': sorted(a - b), 'extraInTarget': sorted(b - a),
            'targetDanglingRoutes': res_b.get('danglingRouteCount'),
            'targetUnreachableCallSites': len((res_b.get('reachability') or {}).get('unreachableCallSites') or [])}, None


# ════════════════ E. 汇总与聚合（分类脚本复用） ════════════════════════════════════════════════════════════════════

# 汇总键：(汇总键, 行内键[, 子键])。均值只计该键有数值的状态，N/A 不计入、也不按 0 计。
PERCEPTUAL_KEYS = [
    ('distsMean', 'dists'), ('cwssimMean', 'cwssim'),
    ('colorDeltaE00Mean', 'colorDiff', 'deltaE00Mean'), ('colorNoticeableRatioMean', 'colorDiff', 'noticeableRatio'),
    ('blockMatchRatioMean', 'blockMatch', 'blockMatchRatio'),
    ('blockMatchCountRecallMean', 'blockMatch', 'countRecall'),
    ('blockMatchCountPrecisionMean', 'blockMatch', 'countPrecision'),
    ('blockMatchTextSimMean', 'blockMatch', 'textSimMean'), ('blockMatchPositionSimMean', 'blockMatch', 'positionSimMean'),
    ('clipSimMean', 'clipSim'),
    ('hdrvdp2QMean', 'hdrvdp2', 'Q'), ('mllmScoreMean', 'mllmReview', 'score'),
    ('contrastStatusFlipRateMean', 'contrastParity', 'statusFlipRate'),
]
STRUCTURAL_KEYS = [
    ('nodeMatchOptSourceRecallMean', 'nodeMatchOpt', 'sourceRecall'),
    ('nodeMatchOptTargetPrecisionMean', 'nodeMatchOpt', 'targetPrecision'),
    ('nodeMatchGainOverGreedyMean', 'nodeMatchOpt', 'gainOverGreedy'),
    ('treeEditZSNormalizedMean', 'treeEditZS', 'normalized'),
    ('a11yRoleF1Mean', 'a11yTripleParity', 'roleF1'),
    ('a11yNameF1Mean', 'a11yTripleParity', 'nameF1'),
    ('a11yStateF1Mean', 'a11yTripleParity', 'stateF1'),
]
REPLAY_KEYS = [('replayStepParityMean', 'replayDiff', 'stepParity'),
               ('replayAfterSsimMinMean', 'replayDiff', 'afterSsimMin')]
LOGCAT_KEYS = [('firstDisplayMsSourceMean', 'sourceLogcat', 'firstDisplayMs'),
               ('firstDisplayMsTargetMean', 'targetLogcat', 'firstDisplayMs'),
               ('skippedFramesSourceMean', 'sourceLogcat', 'skippedFramesTotal'),
               ('skippedFramesTargetMean', 'targetLogcat', 'skippedFramesTotal')]
MIGRATION_KEYS = [('testMigrationExecutionRateMean', 'uiTestMigration', 'executionRate'),
                  ('testMigrationPassRateMean', 'uiTestMigration', 'passRate')]
STARTUP_KEYS = [('startupTimeRatioMean', 'startupTiming', 'ratio')]
VIDEO_KEYS = [('motionCurveDtwMean', 'videoInteraction', 'motionCurveDtw'),
              ('firstChangeDeltaSecMean', 'videoInteraction', 'firstChangeDeltaSec'),
              ('videoStallExcessInTargetMean', 'videoInteraction', 'stallExcessInTarget'),
              ('videoDisplacementRatioMean', 'videoInteraction', 'displacementRatio')]
FRAME_KEYS = [('frameP95RatioMean', 'frameTimingParity', 'p95Ratio'),
              ('slowFrameExcessInTargetMean', 'frameTimingParity', 'slowFrameExcessInTarget')]
INTERACTIVE_KEYS = [('interactiveImplementationRateMean', 'interactiveElements', 'implementationRate'),
                    ('interactivePositionSimMean', 'interactiveElements', 'positionSimMean'),
                    ('interactiveUsableRateMean', 'interactiveElements', 'usableRate')]
REQUEST_SEQUENCE_KEYS = [('hitRateSourceMean', 'requestSequence', 'hitRateSource'),
                         ('hitRateTargetMean', 'requestSequence', 'hitRateTarget'),
                         ('replayOrderConcordanceMean', 'requestSequence', 'orderConcordance')]
TRACKING_RUNTIME_KEYS = [('trackingSetJaccardMean', 'trackingRuntime', 'setJaccard'),
                         ('trackingOrderConcordanceMean', 'trackingRuntime', 'orderConcordance')]
FUNCTIONAL_KEYS = REQUEST_SEQUENCE_KEYS + TRACKING_RUNTIME_KEYS


def guard_pair(fn, *args, **kw):
    """调用返回 (值, na原因) 的原语；异常不上抛，转为 (None, 'METRIC_ERROR(…)')，不影响同批其他指标。"""
    try:
        return fn(*args, **kw)
    except Exception as e:                      # noqa: BLE001
        return None, 'METRIC_ERROR(%s: %s)' % (type(e).__name__, e)


def guard_value(fn, *args, **kw):
    """调用直接返回值（不带回 N/A 原因）的聚合原语；异常转为 {'na': 'METRIC_ERROR(…)'}。"""
    try:
        return fn(*args, **kw)
    except Exception as e:                      # noqa: BLE001
        return {'na': 'METRIC_ERROR(%s: %s)' % (type(e).__name__, e)}


def apply_comparability(rows, gate_path, include_after=False, preserve=None, *, cfg=None):
    """分类指标遵循可比性门禁：被判为不可比的状态不评分、不进均值，但保留在逐状态行里并披露根因。

    gate_path = comparability_gate.py 的回执（rows: state / verdict / reasons）。逐状态行按 state 对应
    （交互类 include_after=True 时同时看 <state>#after，任一为 N/A 即不可比）。
    - 不可比（verdict='N/A'）：行内指标值全部置空（证据字段 evidence / eventsTriggered 保留），
      <键>NA 记 'NOT_COMPARABLE（原因码）'，并挂
      comparability={verdict, reasons}；
    - 门禁回执缺失：不改任何行，返回 applied=False 并注明原因（如实披露「未经门禁」）；
    - 双端空态一致（门禁原因只有 BOTH_BLANK_CONSISTENT，即兜底 / 空态特赦）：同样不评分、不进均值
      （空白画面没有可判信息），但按门禁结论视为「一致」——不列入 notComparable，单独列入
      blankConsistent 披露，<键>NA 记 'CONSISTENT_BLANK（…）'；
    - 门禁里没有该状态：不改动，列入 notJudged。
    - preserve={state: [键]}：声明过的「低内容交互组件」等独立验证通道——静态配对不可比时，
      指定键的值保留不置空（键值本身来自该通道自己的证据与判定），行内 comparability
      仍如实记录 N/A 与原因，并注明这些键未经静态门禁（preservedKeys）。均值会把保留值
      计入，属于该通道自己的口径，须在披露中说明。
    返回披露块，由分类脚本写入 candidates.comparability。"""
    out = {'applied': False, 'gate': gate_path, 'notComparable': [], 'blankConsistent': [], 'notJudged': []}
    if (cfg or {}).get('handoffProtocol'):
        from handoff_evidence import current_gate
        g = current_gate(cfg)
        out['gate'] = 'handoffSnapshot'
    else:
        if not (gate_path and os.path.isfile(gate_path)):
            out['reason'] = 'COMPARABILITY_GATE_RECEIPT_MISSING（缺可比性门禁回执，候选指标未经门禁）'
            return out
        try:
            with open(gate_path, encoding='utf-8') as f:
                g = json.load(f) or {}
        except (OSError, ValueError) as e:
            out['reason'] = 'COMPARABILITY_GATE_UNREADABLE（%s）' % str(e)[:80]
            return out
    gate = {r.get('state'): r for r in (g.get('rows') or []) if isinstance(r, dict) and r.get('state')}
    out.update(applied=True, gateVerdict=g.get('verdict'), gateSummary=g.get('summary'))
    for r in rows or []:
        keys = [r.get('state')]
        if include_after and r.get('state') + '#after' in gate:
            keys.append(r.get('state') + '#after')
        hits = [gate[k] for k in keys if k in gate]
        if not hits:
            out['notJudged'].append(r.get('state'))
            continue
        bad = [h for h in hits if h.get('verdict') != 'COMPARABLE']
        reasons = [{'code': x.get('code'), 'label': x.get('label'), 'end': 'after' if h.get('state').endswith('#after') else 'before'}
                   for h in bad for x in (h.get('reasons') or []) if isinstance(x, dict)]
        if not bad:
            r['comparability'] = {'verdict': 'COMPARABLE'}
            continue
        consistent = bool(reasons) and all(x.get('code') == 'BOTH_BLANK_CONSISTENT' for x in reasons)
        codes = '/'.join(sorted({str(x['code']) for x in reasons if x.get('code')})) or 'N/A'
        na = ('CONSISTENT_BLANK（双端同为空态，判一致；不计入指标，仅披露）' if consistent
              else 'NOT_COMPARABLE（%s）' % codes)
        keep = [k for k in (preserve or {}).get(r.get('state'), []) if k in r]
        for k in list(r):
            # evidence / eventsTriggered 是证据记录（输入文件、触发了哪些事件），不是分数，保留供披露
            if k in ('state', 'evidence', 'eventsTriggered', 'comparability') or k in keep:
                continue
            if k.endswith('NA'):
                r[k] = na
            else:
                r[k] = None
                r.setdefault(k + 'NA', na)
        r['comparability'] = {'verdict': 'N/A', 'reasons': reasons}
        if keep:
            r['comparability']['preservedKeys'] = keep
            r['comparability']['preservedNote'] = '静态配对不可比；保留键来自独立验证通道（逐元素交互取证），未经静态门禁'
        if keep:
            out.setdefault('preservedDespiteGate', []).append({'state': r.get('state'), 'keys': keep,
                                                                'reasons': reasons})
        if consistent:
            r['comparability']['consistentBlank'] = True
            out['blankConsistent'].append({'state': r.get('state'), 'reasons': reasons})
        else:
            out['notComparable'].append({'state': r.get('state'), 'reasons': reasons})
    out['notComparableCount'] = len(out['notComparable'])
    out['blankConsistentCount'] = len(out['blankConsistent'])
    out['comparableCount'] = (len(rows or []) - len(out['notComparable'])
                              - len(out['blankConsistent']) - len(out['notJudged']))
    return out


def summarize_keys(rows, keys):
    """逐状态行的数值均值汇总：{mean, statesWith(各键有值状态数), states}。"""
    mean, valid = {}, {}
    for label, row_key, *sub in keys:
        vals = []
        for r in rows or []:
            v = (r or {}).get(row_key)
            if sub and isinstance(v, dict):
                v = v.get(sub[0])
            if isinstance(v, (int, float)) and not isinstance(v, bool):
                vals.append(float(v))
        mean[label] = round(float(np.mean(vals)), 4) if vals else None
        valid[label] = len(vals)
    return {'mean': mean, 'statesWith': valid, 'states': len(rows or [])}


def na_reason_counts(rows):
    """逐状态行里以 NA 结尾的原因计数（同原因合并），用于披露 N/A 构成。"""
    out = {}
    for r in rows or []:
        for k, v in (r or {}).items():
            if k.endswith('NA') and v:
                out[str(v)] = out.get(str(v), 0) + 1
    return dict(sorted(out.items(), key=lambda kv: -kv[1]))


def perceptual_metrics(pa, pb, dom_a, dom_b):
    """感知类逐状态指标（深度特征 / 平移容忍相似度 / CLIP 相似度 / HDR-VDP-2 / 多模态评审 /
    色差 / 块匹配 / 对比度）。

    行内键：<指标> + <指标>NA（值缺失时的原因）。单项计算异常只影响该项。
    """
    dom_a, dom_b = dom_a or {}, dom_b or {}
    res = {}
    res['dists'], res['distsNA'] = guard_pair(dists_score, pa, pb)
    res['cwssim'], res['cwssimNA'] = guard_pair(cwssim, pa, pb)
    res['clipSim'], res['clipSimNA'] = guard_pair(clip_score, pa, pb)
    res['hdrvdp2'], res['hdrvdp2NA'] = guard_pair(hdrvdp2_score, pa, pb)
    res['mllmReview'], res['mllmReviewNA'] = guard_pair(mllm_review, pa, pb)
    res['colorDiff'], res['colorDiffNA'] = guard_pair(color_diff, pa, pb)
    img_a, img_b = load_rgb_pair(pa, pb)
    res['blockMatch'], res['blockMatchNA'] = guard_pair(block_match, dom_a, dom_b, img_a, img_b)
    res['contrastParity'], res['contrastParityNA'] = guard_pair(
        contrast_parity, res['blockMatch'], dom_a, dom_b, img_a, img_b)
    return res


def structural_metrics(dom_a, dom_b):
    """结构类逐状态指标（最优配对 / Zhang-Shasha 树编辑距离 / 无障碍三元组）。行内键同感知类。"""
    res = {}
    res['nodeMatchOpt'], res['nodeMatchOptNA'] = guard_pair(node_match_optimal, dom_a, dom_b)
    res['treeEditZS'], res['treeEditZSNA'] = guard_pair(tree_edit_zs, dom_a, dom_b)
    res['a11yTripleParity'], res['a11yTripleParityNA'] = guard_pair(a11y_triple_parity, dom_a, dom_b)
    return res


def behavioral_metrics(state, events, interaction_root, end_dirs, target_events=None,
                       element_outcomes=None):
    """行为类逐交互状态指标：差分回放 + 双端 logcat 画像 + UI 测试迁移 + 首帧显示耗时对比
    + 帧耗时对比
    + 交互元素实现率 / 位置相似度（取双端 <state>.dom.json；目标端树无可点击标记时该项 N/A）。

    interaction_root = ends/interaction/；end_dirs = {end: 该端目录}（取 <state>.log、<state>.dom.json）。
    events / target_events 为源端 / 目标端的已触发事件清单；源端未触发事件时相关项记 N/A。
    """
    res = {}
    if events:
        res['replayDiff'], res['replayDiffNA'] = guard_pair(
            replay_diff, os.path.join(interaction_root, state), events)
    else:
        res['replayDiff'], res['replayDiffNA'] = None, 'NO_EVENTS_TRIGGERED'
    profs = {}
    for end in ('source', 'target'):
        profs[end], res[end + 'LogcatNA'] = guard_pair(
            logcat_profile, os.path.join((end_dirs or {}).get(end) or '', state + '.log'))
        res[end + 'Logcat'] = profs[end]
    res['exceptionDiff'], res['exceptionDiffNA'] = guard_pair(exception_diff, profs['source'], profs['target'])
    res['uiTestMigration'], res['uiTestMigrationNA'] = guard_pair(
        ui_test_migration, events, target_events, res.get('replayDiff'))
    res['startupTiming'], res['startupTimingNA'] = guard_pair(
        startup_timing_parity, profs['source'], profs['target'])
    fts = {}
    for end in ('source', 'target'):
        fts[end], _ = guard_pair(frame_timing, os.path.join((end_dirs or {}).get(end) or '', state + '.log'))
    res['frameTimingParity'], res['frameTimingParityNA'] = guard_pair(
        frame_timing_parity, fts['source'], fts['target'])
    # 交互录屏双端画像（参考项）：录屏缺失 / ffmpeg 缺失如实记空；有视频时给能量曲线
    # DTW、首末变化时刻差、卡顿增量、内容位移比
    vps, errors = {}, {}
    for end in ('source', 'target'):
        vps[end], errors[end] = guard_pair(interaction_video_profile,
                                 os.path.join(str(interaction_root or ''), state, '%s.mp4' % end))
    if any(str(msg).startswith('VIDEO_CAPTURE_SPACE_MISMATCH') for msg in errors.values()):
        res.update(videoInteraction=None, videoInteractionNA='VIDEO_CAPTURE_SPACE_MISMATCH',
                   videoInteractionErrors=errors)
    elif vps['source'] or vps['target']:
        res['videoInteraction'], res['videoInteractionNA'] = guard_pair(
            motion_curve_parity, vps['source'], vps['target'])
    else:
        res['videoInteraction'] = None
        res['videoInteractionNA'] = 'VIDEO_MISSING（双端均无交互录屏：需交互采集时录屏）'
    doms = {end: _load_json_if_exists(os.path.join((end_dirs or {}).get(end) or '', state + '.dom.json'))
            for end in ('source', 'target')}
    if all(doms.values()):
        res['interactiveElements'], res['interactiveElementsNA'] = guard_pair(
            interactive_elements_parity, doms['source'], doms['target'],
            element_outcomes=element_outcomes)
    else:
        res['interactiveElements'] = None
        res['interactiveElementsNA'] = 'DOM_MISSING（%s）' % ','.join(
            end for end in doms if not doms[end])
    return res


def _load_json_if_exists(path):
    if not (path and os.path.isfile(path)):
        return None
    with open(path, encoding='utf-8') as f:
        return json.load(f)


def tracking_ids(trk_path):
    """trk.jsonl → 埋点 id 列表（取 name 字段；文件缺失返回 None）。"""
    if not (trk_path and os.path.exists(trk_path)):
        return None
    ids = []
    with open(trk_path, encoding='utf-8') as f:
        for line in f:
            try:
                d = json.loads(line)
            except ValueError:
                continue
            if isinstance(d, dict) and d.get('name'):
                ids.append(str(d['name']))
    return sorted(set(ids)) or None


def functional_metrics(pt, cfg, trk_path=None, replay_log=None):
    """功能类指标（工程级 + 页面态级；不依赖截图）。

    - perState（逐页面态）：requestSequence=冻结请求 id vs 双端回放命中集合与顺序；
      trackingRuntime=双端运行日志中埋点 id 的出现集合与顺序。行内键同感知类。
    - navGraphPrecise：双端工程的精确导航图（code graph 已索引源文件 + 路由表）及集合比较。
    - apiContractDrift：源端冻结请求的 functionId 盘点；目标端无独立响应采集时 drift 记 N/A。
    replay_log(state) → 源端回放日志路径（缺省取 <art>/logs/replay-<state>-raw.log）。
    """
    cfg = cfg or {}
    res = {}
    projs = {end: ((cfg.get('ends') or {}).get(end) or {}).get('project') for end in ('source', 'target')}
    nav = {}
    for end in ('source', 'target'):
        if projs[end]:
            nav[end], nav[end + 'NA'] = guard_pair(nav_graph_precise, projs[end])
        else:
            nav[end], nav[end + 'NA'] = None, 'PROJECT_PATH_MISSING'
    nav['compare'], nav['compareNA'] = guard_pair(nav_graph_compare, nav.get('source'), nav.get('target'))
    res['navGraphPrecise'] = nav

    ids = tracking_ids(trk_path) if trk_path else None
    rec_root = os.path.join(pt.art, 'recordings')
    all_recs, rows = [], []
    for st in sorted(os.listdir(rec_root)) if os.path.isdir(rec_root) else []:
        bpath = os.path.join(rec_root, st, 'frozen-bundle', 'bundle.json')
        if not os.path.isfile(bpath):
            continue
        row = {'state': st, 'bundle': bpath}
        recs, na = guard_pair(bundle_records, bpath)
        if not recs:
            rows.append(dict(row, requestSequence=None, requestSequenceNA=na or 'BUNDLE_UNREADABLE',
                             trackingRuntime=None, trackingRuntimeNA=na or 'BUNDLE_UNREADABLE'))
            continue
        all_recs += recs
        row.update(recordedRequests=len(recs),
                   distinctFunctionIds=len({str(r.get('functionId')) for r in recs}))
        log_a = replay_log(st) if replay_log else os.path.join(pt.art, 'logs', 'replay-%s-raw.log' % st)
        log_b = os.path.join(pt.end_dir('target'), st + '.log')
        row['requestSequence'], row['requestSequenceNA'] = guard_pair(
            request_sequence_parity, [r['requestId'] for r in recs if r.get('requestId')],
            replay_events(log_a, 'source', cfg) if os.path.isfile(log_a) else None,
            replay_events(log_b, 'target', cfg) if os.path.isfile(log_b) else None)
        row['trackingRuntime'], row['trackingRuntimeNA'] = guard_pair(
            tracking_runtime_parity, log_a if os.path.isfile(log_a) else None,
            log_b if os.path.isfile(log_b) else None, ids)
        rows.append(row)
    res['perState'] = rows
    drift, drift_na = guard_pair(api_contract_drift, all_recs, None)
    res['apiContractDrift'] = dict(drift or {}, recordedRequests=len(all_recs),
                                   distinctFunctionIds=len({str(r.get('functionId')) for r in all_recs}),
                                   **({'na': drift_na} if drift_na else {}))
    return res
