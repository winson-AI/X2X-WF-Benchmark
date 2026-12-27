#!/usr/bin/env python3
"""UI 评估评分器（P4，确定性）：像素层 × 状态变化层 × 动态视频层。

严格按评估契约 / eval-config.json：
  S_pixel       = 0.40·ssim + 0.30·nLPIPS + 0.15·nPSNR + 0.15·nMSE   (纯像素分)
  nLPIPS        = clamp(1 - lpips/thr_lpips, 0, 1)   thr_lpips=0.1
  nPSNR         = clamp(psnr/psnrRef, 0, 1)          psnrRef=40.0
  nMSE          = clamp(1 - mse/mseRef, 0, 1)        mseRef=6500.0
  eventUi       = 0.5·afterSsim + 0.25·deltaMagParity + 0.25·deltaMapSsim
                 （双端 before↔after 均无可观测变化 → eventUi N/A：NO_OBSERVABLE_CHANGE，
                   不冒充高分；interaction-effect-v1）
  S_state       = 该单元所有有效事件的 eventUi 均值（事件视觉等价）
  S_pixel_state = S_pixel × S_state                  (像素×状态 综合分，乘积；无有效事件则 N/A)
  S_static      = 静态单元 S_pixel 参考均值（另一路「纯静态」口径，并列披露）
  video_metrics = 动态源码判据命中单元补 2-5s 视频一致性（帧差序列 / 关键帧 / 配对 SSIM）

证据纪律（与功能板块对称）：
  - 只消费 captures/ 下**真实存在**的双端独立渲染截图/四图/视频，逐文件校验尺寸/非空；
    缺文件或缺注入/事件回执 → 该单元留分母 N/A，绝不编造、绝不用页面截图裁剪冒充。
  - 功能命中类指标不掺入 UI 公式（用户「涉及交互的不用」仅指 UI 公式不掺功能分），
    但 UI 自身含状态变化视觉等价层（像素*状态），二者独立成章、互不加权。
  - 每个分数带证据文件路径 + sha256；未解决问题随分数披露。

用法：ui_scores.py --config <C>/eval-config.json [--no-lpips]
输出：<outputRoot>/metrics/ui-scores.json
"""
import argparse
import base64
import hashlib
import json
import os
import re
import sys

import numpy as np
from PIL import Image

import eval_lib as L
import pixel_scoring as PS
HERE = os.path.dirname(os.path.abspath(__file__))
if HERE not in sys.path:
    sys.path.insert(0, HERE)
try:
    from pixel_metrics import (ssim as _ssim, lpips_score as _lpips,  # 复用 skill 既有实现
                               edge_ssim as _edge_ssim, mean_abs_error as _mae,
                               mean_color_distance as _color_dist)
    _HAVE_PIXEL = True
except Exception:
    _HAVE_PIXEL = False
    _ssim = _lpips = _edge_ssim = _mae = _color_dist = None


def log(m):
    print(f'[ui_scores] {m}', file=sys.stderr, flush=True)


def lj(p):
    with open(p) as f:
        return json.load(f)


def dump(p, o, write=True):
    os.makedirs(os.path.dirname(p), exist_ok=True)
    if write:
        with open(p, 'w') as f:
            json.dump(o, f, ensure_ascii=False, indent=1)


def sha_file(p):
    h = hashlib.sha256()
    with open(p, 'rb') as f:
        for c in iter(lambda: f.read(1 << 16), b''):
            h.update(c)
    return h.hexdigest()


def load_img(path, w=None, h=None):
    im = Image.open(path).convert('RGB')
    if w and h and im.size != (w, h):
        im = im.resize((w, h), Image.LANCZOS)
    return np.asarray(im, dtype=np.float64)


def ssim(a, b):
    """灰度 SSIM（gaussian 13x13 σ1.5），与 pixel_metrics.ssim 一致。"""
    if _HAVE_PIXEL:
        return _ssim(a, b)
    from scipy.ndimage import gaussian_filter
    ga, gb = a.mean(axis=2), b.mean(axis=2)
    C1, C2 = (0.01 * 255) ** 2, (0.03 * 255) ** 2
    mu1, mu2 = gaussian_filter(ga, 1.5), gaussian_filter(gb, 1.5)
    mu1_sq, mu2_sq, mu12 = mu1 * mu1, mu2 * mu2, mu1 * mu2
    s11 = gaussian_filter(ga * ga, 1.5) - mu1_sq
    s22 = gaussian_filter(gb * gb, 1.5) - mu2_sq
    s12 = gaussian_filter(ga * gb, 1.5) - mu12
    c = (slice(6, -6), slice(6, -6))
    num = (2 * mu12 + C1) * (2 * s12 + C2)
    den = (mu1_sq + mu2_sq + C1) * (s11 + s22 + C2)
    return float((num[c] / den[c]).mean())


def clamp(v, lo=0.0, hi=1.0):
    return max(lo, min(hi, v))


def valid_png(p):
    """真实存在 + 非空 + 可解码 + 尺寸合理 + 非空白（排除占位/坏图/空渲染宿主壳）。

    诚实交付：只校验 PNG 头 + 尺寸会把「组件未渲染、只剩 #f5f5f5 宿主壳」的空白图
    误判为有效独立组件渲染效果。非空白判据统一收敛到 honest_delivery.nonblank_metrics()
    （口径权威，见 references/honest-delivery.md §6）；空白壳一律返回 False →
    该单元留分母 N/A，绝不拿空渲染冒充组件通过。禁止在此另写第二份判据。
    """
    if not p or not os.path.exists(p):
        return False
    try:
        if os.path.getsize(p) < 2048:
            return False
        im = Image.open(p)
        im.verify()
        if im.size[0] < 64 or im.size[1] < 64:
            return False
        from honest_delivery import nonblank_metrics
        return bool(nonblank_metrics(p).get('nonBlank'))
    except Exception:
        return False


def basic_png(p):
    """存在 + 非空文件 + 可解码 + 尺寸合理（不含空白判据；空白由 pair_valid 按主体裁剪区判）。"""
    if not p or not os.path.exists(p):
        return False
    try:
        if os.path.getsize(p) < 2048:
            return False
        im = Image.open(p)
        im.verify()
        return im.size[0] >= 64 and im.size[1] >= 64
    except Exception:
        return False


def pair_valid(pa, pb, crop):
    """双端截图可计分（A2）：文件有效 ∧（主体裁剪框存在 → 两端主体均非空白；否则沿用整图判据）。"""
    if not (basic_png(pa) and basic_png(pb)):
        return False
    ends = (crop or {}).get('ends') or {}
    if crop and (crop.get('box') or all((ends.get(e) or {}).get('box') for e in ('source', 'target'))):
        return True
    return valid_png(pa) and valid_png(pb)


def pixel_score(pa, pb, norm, use_lpips, crop=None, weights=None):
    """双端独立渲染截图 → S_pixel 及四个归一化分量。

    crop（A1 主体裁剪，eval_lib.subject_crop_box 结果）经 eval_lib.score_candidates 给出待比
    区域：own（默认）= 各端自身主体框、左上角对齐的交集，位置/尺寸差（subjectDelta）只披露
    不计分；union = 并集框同一坐标（两端位置不同时逐位置取最差 S_pixel）；None = 整图。
    交集过小（tooSmall）→ {'S_pixel': None, 'na': 'SUBJECT_OVERLAP_TOO_SMALL'}。"""
    best = None
    fa, fb = load_img(pa), load_img(pb)
    cfg = {'normalization': norm} if isinstance(norm, dict) else {}
    if fa.shape != fb.shape and (not crop or not (crop.get('box') or crop.get('boxes'))
                                 or L.crop_cfg(cfg)['scoreAlign'] == 'diff-bbox'):
        return dict(S_pixel=None, na='SIZE_MISMATCH')
    weights = PS.DEFAULT_WEIGHTS if weights is None else weights
    for rg in L.score_candidates(fa, fb, crop, cfg):
        if rg['a'] is None:
            return {'S_pixel': None, 'na': 'SUBJECT_OVERLAP_TOO_SMALL',
                    'evidence': {'source': pa, 'target': pb, 'crop': rg['meta']}}
        if not L.has_ssim_window(rg['a']):
            return dict(S_pixel=None, na='NO_VALID_SSIM_WINDOW')
        res = _pixel_score_region(pa, pb, rg['a'], rg['b'], norm, use_lpips, rg['meta'], weights)
        if res['S_pixel'] is None:
            return res
        if best is None or res['S_pixel'] < best['S_pixel']:
            best = res
    return best


def _pixel_score_region(pa, pb, a, b, norm, use_lpips, meta, weights):
    mse = float(((a - b) ** 2).mean())
    psnr = float(10 * np.log10(255 ** 2 / mse)) if mse > 0 else 999.0
    s = ssim(a, b)
    lp = None
    if use_lpips and _HAVE_PIXEL and min(a.shape[0], a.shape[1]) >= 64:   # LPIPS 最小输入边长
        try:
            lp = _lpips(a, b)
        except Exception:
            lp = None
    # 参考指标（copy 自 单表面对比 visual_scorer 指标定义；不计入 S_pixel，
    # 只随 pixel 证据披露）。heightDeltaRatio 用双端原始尺寸（resize 前口径）。
    try:
        with Image.open(pa) as left, Image.open(pb) as right:
            hdr = abs(left.height - right.height) / max(left.height, 1)
    except Exception:
        hdr = None
    ref = {'edgeSsim': round(_edge_ssim(a, b), 5) if _HAVE_PIXEL else None,
           'mae': round(_mae(a, b), 2) if _HAVE_PIXEL else None,
           'colorDist': round(_color_dist(a, b), 2) if _HAVE_PIXEL else None,
           'heightDeltaRatio': round(hdr, 4) if hdr is not None else None,
           'refNote': '参考指标，不计入 S_pixel；全分辨率口径'}
    raw = dict(ssim=s, mse=mse, psnr=psnr, lpips=lp)
    return {
        **raw,
        **PS.score(raw, norm, weights),
        **ref,
        'evidence': {'source': pa, 'target': pb,
                     'sourceSha256': sha_file(pa), 'targetSha256': sha_file(pb),
                     'crop': dict(meta, selection='min-S_pixel')},
    }


def event_ui(before_a, after_a, before_b, after_b, cfg=None, noise_floor=None):
    """事件前后四图 → eventUi（afterSsim / deltaMagParity / deltaMapSsim）。

    源端可观测像素变化沿用 G13 的灰度阈值和噪声底。视觉评分保留 RGB 变化强度。
    DOM、数据变化及声明的无需视觉变化行为由 G13 独立核验。"""
    ba, aa = load_img(before_a), load_img(after_a)
    bb, ab = load_img(before_b), load_img(after_b)
    if len({x.shape for x in (ba, aa, bb, ab)}) != 1:
        return dict(eventUi=None, na='EVENT_VIEWPORT_MISMATCH')
    if not L.has_ssim_window(aa):
        return dict(eventUi=None, na='NO_VALID_SSIM_WINDOW')
    afterSsim = ssim(aa, ab)
    dm_a = float(np.abs(aa - ba).mean())
    dm_b = float(np.abs(ab - bb).mean())
    rule = L.interaction_pixel_rule(cfg, noise_floor)

    def gray(rgb):
        return np.asarray(Image.fromarray(rgb.astype(np.uint8)).convert('L'))

    source = L.interaction_pixel_measure(gray(ba), gray(aa), rule)
    target = L.interaction_pixel_measure(gray(bb), gray(ab), rule)
    effect = dict(source=source, target=target)
    if not source['changed']:
        reason = ('EXTRA_INTERACTION_EFFECT' if target['changed'] else
                  'NO_OBSERVABLE_CHANGE（双端无可观测像素变化，样本有效性由 G13 裁决）')
        return {
            'afterSsim': round(float(afterSsim), 5),
            'deltaMagParity': None, 'deltaMapSsim': None,
            'deltaMagSource': round(dm_a, 3), 'deltaMagTarget': round(dm_b, 3),
            'eventUi': None, 'na': reason, 'pixelEffect': effect,
            'evidence': {
                'before_a': before_a, 'after_a': after_a,
                'before_b': before_b, 'after_b': after_b,
                'shas': [sha_file(x) for x in (before_a, after_a, before_b, after_b)],
            },
        }
    denom = max(dm_a, dm_b, 1e-6)
    deltaMagParity = clamp(1 - abs(dm_a - dm_b) / denom)
    # 变化图（绝对差），转 3 通道灰度便于 SSIM
    dmap_a = np.abs(aa - ba); dmap_b = np.abs(ab - bb)
    dmap_a = np.stack([dmap_a.mean(axis=2)] * 3, axis=2)
    dmap_b = np.stack([dmap_b.mean(axis=2)] * 3, axis=2)
    deltaMapSsim = clamp(ssim(dmap_a, dmap_b))
    eui = 0.5 * afterSsim + 0.25 * deltaMagParity + 0.25 * deltaMapSsim
    return {
        'afterSsim': round(float(afterSsim), 5),
        'deltaMagParity': round(float(deltaMagParity), 5),
        'deltaMapSsim': round(float(deltaMapSsim), 5),
        'deltaMagSource': round(dm_a, 3), 'deltaMagTarget': round(dm_b, 3),
        'eventUi': float(eui), 'pixelEffect': effect,
        'pixelVerdict': 'EFFECT_PARITY' if target['changed'] else 'MISSING_INTERACTION_EFFECT',
        'evidence': {
            'before_a': before_a, 'after_a': after_a,
            'before_b': before_b, 'after_b': after_b,
            'shas': [sha_file(x) for x in (before_a, after_a, before_b, after_b)],
        },
    }


def video_score(src_mp4, tgt_mp4, norm, art, spaces=None):
    """动态单元 2-5s 视频一致性：帧差序列 + 关键帧配对 SSIM（ffmpeg 抽帧）。"""
    import subprocess
    import tempfile
    def frames(mp4, d):
        os.makedirs(d, exist_ok=True)
        ffmpeg = L.find_bin('ffmpeg') or 'ffmpeg'
        subprocess.run([ffmpeg, '-y', '-loglevel', 'error', '-i', mp4,
                        '-vf', 'fps=4', os.path.join(d, 'f%03d.png')],
                       check=False, timeout=60)
        return sorted([os.path.join(d, f) for f in os.listdir(d) if f.endswith('.png')])
    with tempfile.TemporaryDirectory() as td:
        fa = frames(src_mp4, os.path.join(td, 'a'))
        fb = frames(tgt_mp4, os.path.join(td, 'b'))
        if not fa or not fb:
            return {'na': 'NO_DECODABLE_FRAMES', 'srcFrames': len(fa), 'tgtFrames': len(fb)}
        contents = []
        for end, path, extracted in (('source', src_mp4, fa), ('target', tgt_mp4, fb)):
            content = L.prepare_video_frames(path, extracted, (spaces or {}).get(end))
            contents.append(content)
        if (contents[0] is None) != (contents[1] is None):
            return {'na': 'VIDEO_CAPTURE_SPACE_MISMATCH'}
        n = min(len(fa), len(fb))
        ss, mags = [], []
        for i in range(n):
            a, b = load_img(fa[i]), load_img(fb[i])
            if contents[0] and a.shape != b.shape:
                return {'na': 'VIDEO_CAPTURE_SPACE_MISMATCH'}
            h, w = min(a.shape[0], b.shape[0]), min(a.shape[1], b.shape[1])
            if not L.has_ssim_window(a[:h, :w]):
                return {'na': 'NO_VALID_SSIM_WINDOW'}
            ss.append(ssim(a[:h, :w], b[:h, :w]))
            if i:
                pa, pb = load_img(fa[i - 1])[:h, :w], load_img(fb[i - 1])[:h, :w]
                mags.append((float(np.abs(a[:h, :w] - pa).mean()),
                             float(np.abs(b[:h, :w] - pb).mean())))
        frameSsim = float(np.mean(ss))
        if mags:
            ma, mb = np.mean([m[0] for m in mags]), np.mean([m[1] for m in mags])
            motionParity = clamp(1 - abs(ma - mb) / max(ma, mb, 1e-6))
        else:
            motionParity = None  # 静止退化（screenrecord 静止仅 ~2 帧）
        vc = {'frameSsim': round(frameSsim, 5),
              'motionParity': round(float(motionParity), 5) if motionParity is not None else None,
              'srcFrames': len(fa), 'tgtFrames': len(fb), 'pairedFrames': n}
        if motionParity is not None:
            vc['videoComposite'] = round(0.7 * frameSsim + 0.3 * motionParity, 5)
        else:
            vc['na'] = 'STATIC_DEGENERATE_FRAMES'
        vc['evidence'] = {'source': src_mp4, 'target': tgt_mp4,
                          'sourceSha256': sha_file(src_mp4), 'targetSha256': sha_file(tgt_mp4)}
        if contents[0]:
            vc['evidence'].update(frameContentBounds=dict(zip(('source', 'target'), contents)),
                                  rectFormat='xywh', unit='px')
        return vc


def compute(cfg_path, no_lpips=None, write=False):
    """Return the current UI document, its video evidence and the standalone exit status."""
    _DEFAULTS = {}
    args_config = cfg_path
    args_no_lpips = no_lpips if no_lpips is not None else _DEFAULTS.get('no_lpips')
    cfg = lj(args_config)
    if cfg.get('handoffProtocol') or 'handoffSnapshot' in (cfg.get('comparabilityGate') or {}):
        from handoff_evidence import verify_config
        verify_config(cfg)
    import external_inputs as inputs
    inputs.require_target(cfg, args_config)
    art = os.path.dirname(cfg['run']['outputRoot'])
    out_root = cfg['run']['outputRoot']
    import capture_hook
    hook_enabled = capture_hook.active(cfg)
    recorded = {}
    report = {}
    if cfg.get('offlineVideo') and not hook_enabled:
        import video_metrics
        movies, report = video_metrics.recorded_document(cfg, cfg_path)
        recorded = {page: movies[movie] for page, movie in cfg['offlineVideo']['pageToVideo'].items()}
    if hook_enabled:
        try:
            jobs = capture_hook.plan(cfg, cfg_path, resolve_tools=False)
            if any('video' in req['channels'] for req in jobs[0]['requests']):
                import video_metrics
                recorded, report = video_metrics.recorded_document(cfg, cfg_path, compute=True, write=write)
            else:
                capture_hook.verify(jobs, out_root)
        except (OSError, ValueError, TypeError, KeyError) as exc:
            raise SystemExit(f'采集证据未通过校验: {exc}')
    handed_over = bool(cfg.get('handoffProtocol'))
    require_gate = hook_enabled or handed_over
    norm = cfg['normalization']
    _missing_norm = [k for k in ('thr_lpips', 'psnrRef', 'mseRef') if k not in norm]
    if _missing_norm:
        raise SystemExit('[fail-closed] normalization 缺像素归一常数 %s（预注册默认 thr_lpips=0.1 '
                         'psnrRef=40.0 mseRef=6500.0，见 ui_scores docstring / honest-delivery.md）；'
                         '请在 eval-config.normalization 显式声明后重跑' % _missing_norm)
    PS.references(norm)
    w = PS.weights(cfg)
    caps = os.path.join(art, 'captures')
    _mock_path = (cfg.get('dataContract') or {}).get('mockSet')
    mock = lj(os.path.join(_mock_path, 'manifest.json')) if _mock_path else {}
    _dyn_path = os.path.join(out_root, 'functional', 'dynamic.json')
    dyn = lj(_dyn_path) if os.path.exists(_dyn_path) else {}
    use_lpips = not args_no_lpips

    # ---- 可计分性回执（comparability-gate）：有回执则以其 verdict 为准 ----
    _cmp_path = os.path.join(art, 'receipts', 'comparability-gate.json')
    if handed_over:
        from handoff_evidence import current_gate
        cmp_doc = current_gate(cfg)
        video_ids = {i['state'] for i in cfg['stateMatrix']
                     if (i.get('capture') or {}).get('video') or any(
                         os.path.isfile(os.path.join(out_root, e, i['state'] + '.mp4'))
                         for e in ('source', 'target'))}
        if video_ids:
            import video_metrics
            # Recompute from the verified snapshot; never reuse another run's scores.
            report = video_metrics.run(cfg_path, write=write)
            recorded = {r['state']: r for r in report['perState'] if r['state'] in video_ids}
        after = {r['state'][:-6] for r in cmp_doc['rows'] if r['state'].endswith('#after')}
        mock = dict(fixtures=[dict(id=i['state'], unit=i['unit'], kind=i['kind'], provenance='handoff',
                                   interactive=i['state'] in after or i['state'] in video_ids) for i in cfg['stateMatrix']
                              if i['unit'] != 'page' and not i['state'].endswith('#after')],
                    after=[dict(id=key) for key in sorted(after)])
    else:
        cmp_doc = lj(_cmp_path) if os.path.exists(_cmp_path) else {}
    cmp_rows = L.index_gate_rows(cmp_doc.get('rows') or [], allow_aliases=not handed_over)

    import page_evidence
    page_evidence.verify_inputs(cfg, cmp_rows, {e: os.path.join(out_root, e) for e in ('source', 'target')})
    checked_pages = (cfg.get('comparabilityGate') or {}).get('pageChecks') or {}

    def gate_of(*keys):
        for key in keys:
            if key is not None and str(key) in cmp_rows:
                return cmp_rows[str(key)]
        return None

    def gate_na_reason(r):
        labels = [x.get('label') or x.get('code') for x in (r.get('reasons') or [])]
        return 'comparability-gate 判不可比（N/A，留分母）：' + ('、'.join(labels) or '原因见回执')

    def sid_safe(s):
        return re.sub(r'[^A-Za-z0-9_.-]', '_', s)

    # 事件分母（源码处理器全集合；刷新/下拉/scroll 必含）
    ev_by_comp = {}
    try:
        evs = lj(os.path.join(out_root, 'functional', 'events.json'))
        for cid, e in evs['byComponent'].items():
            ev_by_comp[cid] = [h['name'] for h in e['handlers']]
    except Exception:
        pass

    # ---- scenario 归一化：兼容两种 manifest 形态（截图/事件四图一律取真实采集文件）----
    # A) units/variants：隔离宿主组件渲染（caps/components/<comp>/<variant>/{source,target}.png，
    #    事件四图 caps/events/<comp>/<event>/before_a|after_a|before_b|after_b.png）
    # B) fixtures + after + stateMatrix：状态级双端截图（outputRoot/{source,target}/<state>.png），
    #    base 态承担组件截图、<id>#after 承担事件四图（before=base 双端图、after=#after 双端图）。
    # 两形态都只认真实文件：缺失/坏图/空白壳按口径留分母 N/A，不编造、不拿页面裁剪冒充。
    def _scenarios():
        if isinstance(mock.get('units'), list) and mock['units']:
            # 形态守卫：顶层 units 是「units/variants 组件形态」的保留键（每项须有 componentId/variants）。
            # 轮次清单若把它用作别的索引（如 sourceUnit→fixtureIds），这里会以 KeyError 崩溃；
            _bad = [k for k, u in enumerate(mock['units'])
                    if not (isinstance(u, dict) and 'componentId' in u and u.get('variants'))]
            if _bad:
                print('[fail-closed] mock-set/manifest.json 顶层 units 形态不符（第 %s 项缺 '
                      'componentId/variants）。该键是 units/variants 组件形态的保留名；'
                      'unitId/fixtureIds 之类的索引请改用其他键名' % (_bad[:5],), file=sys.stderr)
                sys.exit(2)
            for u in mock['units']:
                cid = u['componentId']
                safe = sid_safe(cid)
                dclass = u.get('dynamicClass', 'static')
                for v in u['variants']:
                    variant = v['variant']
                    comp_dir = os.path.join(caps, 'components', safe, variant)
                    events = []
                    for e in u.get('eventResults', []):
                        ev = e['event']; se = sid_safe(ev)
                        ed = os.path.join(caps, 'events', safe, se)
                        events.append((ev, tuple(os.path.join(ed, f'{x}.png') for x in
                                                 ('before_a', 'after_a', 'before_b', 'after_b'))))
                    yield {
                        'scenarioId': v['scenarioId'], 'componentId': cid, 'variant': variant,
                        'granularity': 'component', 'dynamicClass': dclass,
                        'provenance': v['provenance'], 'fromFrozen': v['fromFrozen'],
                        'mockHash': v['mockHash'], 'fixtureId': u.get('fixtureId'),
                        'pa': os.path.join(comp_dir, 'source.png'),
                        'pb': os.path.join(comp_dir, 'target.png'),
                        'events': events,
                        'naWhenMissing': ('captures/ 下无真实双端隔离宿主独立渲染截图 '
                                          '(source.png/target.png 缺失或坏图)；P2 隔离渲染未执行，'
                                          '留分母待验证，禁止用页面截图裁剪冒充'),
                    }
            return
        if isinstance(mock.get('fixtures'), list) and mock['fixtures']:
            afters = {a.get('id'): a for a in (mock.get('after') or [])
                      if isinstance(a, dict) and a.get('id')}
            # 兜底：从 mock-set/after/ 目录扫描派生（规范路径，fixtures_sync 同款）；stderr 告警。
            if not afters and not handed_over:
                _after_dir = os.path.join(str((cfg.get('dataContract') or {}).get('mockSet') or ''),
                                          'after')
                if os.path.isdir(_after_dir):
                    _scan = sorted(f[:-5] for f in os.listdir(_after_dir) if f.endswith('.json'))
                    if _scan:
                        afters = {fid: {'id': fid, 'afterSource': 'mock-set/after 目录扫描兜底'}
                                  for fid in _scan}
                        print('[ui-scores][WARN] manifest.after 缺失，事件分母从 mock-set/after/ '
                              '目录扫描派生 %d 个 after id；manifest 应声明 after 列表' % len(_scan),
                              file=sys.stderr)
            for f in mock['fixtures']:
                fid = f.get('id')
                if not fid:
                    continue
                pa = os.path.join(out_root, 'source', f'{fid}.png')
                pb = os.path.join(out_root, 'target', f'{fid}.png')
                events = []
                if fid in afters:
                    events.append(('after', (
                        pa, os.path.join(out_root, 'source', f'{fid}#after.png'),
                        pb, os.path.join(out_root, 'target', f'{fid}#after.png'))))
                yield {
                    'scenarioId': fid, 'componentId': fid,
                    'variant': f.get('kind') or 'default',
                    'granularity': f.get('unit') or 'component',
                    'dynamicClass': 'dynamic' if f.get('interactive') else 'static',
                    'provenance': f.get('provenance'),
                    'fromFrozen': (f.get('standard') == 'frozen'
                                   or str(f.get('provenance') or '').startswith('frozen')),
                    'mockHash': f.get('fileSha256') or '', 'fixtureId': fid,
                    'pa': pa, 'pb': pb, 'events': events,
                    'naWhenMissing': ('状态级双端截图缺失或坏图 '
                                      f'(outputRoot/source|target/{fid}.png)；'
                                      '该 fixture 留分母待验证，禁止用页面截图裁剪冒充'),
                }

    rows = []
    s_pixels, s_states, s_pixel_states = [], [], []
    video_scored = video_na = 0
    na_breakdown = {}
    for sc in _scenarios():
        cid = sc['componentId']
        safe = sid_safe(cid)
        dclass = sc['dynamicClass']
        pa, pb = sc['pa'], sc['pb']
        row = {
            'scenarioId': sc['scenarioId'], 'componentId': cid, 'variant': sc['variant'],
            'granularity': sc['granularity'], 'dynamicClass': dclass,
            'provenance': sc['provenance'], 'fromFrozen': sc['fromFrozen'],
            'mockHash': sc['mockHash'],
            'captureSpec': {'source': pa, 'target': pb,
                            'mode': 'direct-injection isolated host',
                            # target = alignment.targetSourceGate.target.probePage（或 ends.target.probePage）；
                            # source = ends.source.probeRoot（可选标签，缺省用通用描述）
                            'isolationEntry': {
                                'source': ((cfg.get('ends') or {}).get('source') or {}).get('probeRoot')
                                          or 'isolated-probe-host',
                                'target': ((((cfg.get('alignment') or {}).get('targetSourceGate') or {})
                                            .get('target') or {}).get('probePage')
                                           or ((cfg.get('ends') or {}).get('target') or {}).get('probePage')
                                           or 'pages/probe/index')}},
            'S_pixel': None, 'S_state': None, 'S_pixel_state': None,
            'S_static': None, 'video': None,
            'status': 'N/A', 'naReason': None,
        }
        if handed_over:
            row['captureSpec'] = dict(source=pa, target=pb, mode='handoff')
        if recorded:
            row['video'] = recorded.get(sc['scenarioId'])
        dirs = {'source': os.path.dirname(pa), 'target': os.path.dirname(pb)}
        try:
            crop = L.subject_crop_box(cfg, cid, dirs, images={'source': pa, 'target': pb})
        except (OSError, ValueError) as exc:
            row['naReason'] = 'CAPTURE_SPACE_MISMATCH: ' + str(exc)
            rows.append(row)
            continue
        gr = gate_of(sc['scenarioId'], sc.get('fixtureId'), cid)
        if sc['granularity'] == 'page':
            row['captureSpec'] = dict(source=pa, target=pb, mode='full-page')
            if sc['scenarioId'] in checked_pages:
                row['pageStatus'] = gr.get('disclosures', {}).get('pageStatus')
        if (sc['granularity'] == 'page' and sc['scenarioId'] in checked_pages) or pair_valid(pa, pb, crop):
            if require_gate and gr is None:
                gr = {'reasons': [{'code': 'MISSING_CAPTURE_GATE'}]}
            if gr is not None and gr.get('verdict') != 'COMPARABLE':
                row['naReason'] = gate_na_reason(gr)
                row['gateReasons'] = [x.get('code') for x in (gr.get('reasons') or [])]
                na_breakdown['GATE_NA'] = na_breakdown.get('GATE_NA', 0) + 1
                rows.append(row)
                continue
            ps = pixel_score(pa, pb, norm, use_lpips, crop, w)
            if ps.get('S_pixel') is None:
                # own 口径下两端主体框交集过小：尺寸相差悬殊，像素指标无意义 → N/A 留分母
                reason = ps['na']
                row['naReason'] = '像素层不可计分（%s）' % reason
                row['pixel'] = ps
                na_breakdown[reason] = na_breakdown.get(reason, 0) + 1
                rows.append(row)
                continue
            row['pixel'] = ps
            row['S_pixel'] = ps['S_pixel']
            row['S_static'] = ps['S_pixel']
            s_pixels.append(ps['S_pixel'])
            # 状态变化层（事件四图四树；形态 A 取 caps/events，形态 B 取 <id>#after 四图）
            euis = []
            for ev, p4 in sc['events']:
                if (require_gate or checked_pages) and (gate_of(sc['scenarioId'] + '#after') or {}).get('verdict') != 'COMPARABLE':
                    euis.append({'event': ev, 'eventUi': None, 'na': 'AFTER_NOT_COMPARABLE'})
                    continue
                if all(valid_png(p) for p in p4):
                    if ev == 'after' and sc.get('fixtureId'):
                        try:
                            L.screenshot_spaces(cfg, cid + '#after', dirs)
                        except (OSError, ValueError) as exc:
                            euis.append({'event': ev, 'eventUi': None, 'na': 'CAPTURE_SPACE_MISMATCH',
                                         'detail': str(exc)})
                            continue
                    er = event_ui(*p4, cfg=cfg)
                    er['event'] = ev
                    euis.append(er)
            _valid_euis = [e['eventUi'] for e in euis if isinstance(e.get('eventUi'), (int, float))]
            if _valid_euis:
                row['eventUi'] = euis
                st = float(np.mean(_valid_euis))
                row['S_state'] = round(st, 5)
                row['S_pixel_state'] = round(ps['S_pixel'] * st, 5)
                s_states.append(st); s_pixel_states.append(ps['S_pixel'] * st)
                if len(_valid_euis) < len(euis):
                    row['naEvents'] = len(euis) - len(_valid_euis)
                    reasons = sorted({e['na'] for e in euis if e.get('na')})
                    row['naReason'] = '%s 个事件不入均值（%s）' % (row['naEvents'], '、'.join(reasons))
            elif euis:
                row['eventUi'] = euis
                row['naReason'] = ('事件四图在场但双端交互前后无可观测变化（NO_OBSERVABLE_CHANGE）'
                                   '→ S_state/S_pixel_state N/A；样本有效性由 G13 裁决'
                                   '（纯埋点交互须声明 tracking-only）')
                if any(e.get('na') == 'AFTER_NOT_COMPARABLE' for e in euis):
                    row['naReason'] = '交互后状态缺少可比证据，S_state 与 S_pixel_state 记为 N/A'
                elif any(e.get('na') == 'EXTRA_INTERACTION_EFFECT' for e in euis):
                    row['naReason'] = 'EXTRA_INTERACTION_EFFECT（仅目标端有变化，需核查源端证据及额外行为）'
                elif any(e.get('na') in ('EVENT_VIEWPORT_MISMATCH', 'CAPTURE_SPACE_MISMATCH') for e in euis):
                    row['naReason'] = '交互前后截图空间或尺寸不一致，事件指标记为 N/A'
            row['status'] = 'SCORED' if _valid_euis else 'SCORED_STATIC_ONLY'
            if not euis:
                row['naReason'] = ('存在真实双端独立截图，但事件四图(before_a/after_a/'
                                   'before_b/after_b)未采集 → S_state/S_pixel_state N/A')
        else:
            # 区分「截图缺失」与「截图在场但空白壳/低信息量」：后者不是采集失败，
            # 统一写成「缺失」会把真实的低信息量单元误报为待补采
            _missing = [p for p in (sc.get('pa'), sc.get('pb')) if not os.path.exists(p)]
            if _missing:
                row['naReason'] = sc['naWhenMissing']
                key = 'MISSING_ISOLATED_RENDER'
            else:
                row['naReason'] = ('双端隔离截图在场，但至少一端为空白壳/低信息量'
                                   '（默认整图判据 max(std)>8 且去重色数>1000，honest_delivery.nonblank_metrics）'
                                   '→ 不计像素分，留分母；非采集缺失')
                key = 'BLANK_SHELL_RENDER'
            na_breakdown[key] = na_breakdown.get(key, 0) + 1
        # 动态视频层
        if not require_gate and not cfg.get('offlineVideo') and dclass == 'dynamic' and sc['scenarioId'] not in recorded:
            vm_a = os.path.join(caps, 'video', safe, 'source.mp4')
            vm_b = os.path.join(caps, 'video', safe, 'target.mp4')
            if os.path.exists(vm_a) and os.path.exists(vm_b) and os.path.getsize(vm_a) > 2048:
                try:
                    row['video'] = video_score(vm_a, vm_b, norm, art, crop.get('captureSpace'))
                    if row['video'].get('videoComposite') is None:
                        video_na += 1
                    else:
                        video_scored += 1
                except Exception as ex:
                    row['video'] = {'na': 'VIDEO_DECODE_ERROR', 'detail': str(ex)[:80]}
                    video_na += 1
            else:
                row['video'] = {'na': 'NO_2_5S_VIDEO',
                                'note': '源码判定动态，但双端 2-5s 视频未采集，留分母待验证'}
                video_na += 1
        rows.append(row)

    # 页面层（全屏，真实存在时计分；需明确标注为全页而非独立组件渲染）
    if recorded:
        video_scored = sum(r.get('videoComposite') is not None for r in recorded.values())
        video_na += len(recorded) - video_scored

    def score_page(psrc, ptgt, state):
        gr = gate_of(state) if require_gate or checked_pages else gate_of('page', 'page:screenshot', state)
        checked = state in checked_pages and (gr or {}).get('verdict') == 'COMPARABLE'
        result = {'granularity': 'page', 'status': 'N/A', 'naReason': None,
                  'sourceFullPage': psrc if checked or valid_png(psrc) else None,
                  'targetFullPage': ptgt if checked or valid_png(ptgt) else None}
        if not result['sourceFullPage'] or not result['targetFullPage']:
            result['naReason'] = '双端全页截图缺失、损坏或空白'
            return result
        if (require_gate or checked_pages) and gr is None:
            result['naReason'] = '缺少该状态的可比性回执'
        elif gr is not None and gr.get('verdict') != 'COMPARABLE':
            result.update(naReason=gate_na_reason(gr),
                          gateReasons=[x.get('code') for x in (gr.get('reasons') or [])])
        else:
            crop = None
            if state is not None:
                try:
                    crop = L.subject_crop_box(cfg, state, {'source': os.path.dirname(psrc),
                                                           'target': os.path.dirname(ptgt)}, unit='page',
                                              images={'source': psrc, 'target': ptgt})
                except (OSError, ValueError) as exc:
                    result['naReason'] = 'CAPTURE_SPACE_MISMATCH: ' + str(exc)
                    return result
            ps = pixel_score(psrc, ptgt, norm, use_lpips, crop, w)
            if ps.get('S_pixel') is None:
                result.update(naReason=ps.get('na'), pixel=ps)
                return result
            result.update(status='SCORED', pixel=ps, S_pixel=ps['S_pixel'],
                          note='全页截图的视觉对比，独立组件渲染和输入身份需另行核验。')
        return result

    page_states = []
    psrc = os.path.join(art, 'source-capture', 'screenshot.png')
    ptgt = os.path.join(caps, 'target-page', 'screenshot.png')
    if require_gate or checked_pages or not (valid_png(psrc) and valid_png(ptgt)):
        for item in cfg.get('stateMatrix') or []:
            if not isinstance(item, dict) or item.get('unit') != 'page':
                continue
            state = item['state']
            a, b = [os.path.join(out_root, end, state + '.png') for end in ('source', 'target')]
            if not require_gate and not checked_pages and not (valid_png(a) and valid_png(b)):
                continue
            page = score_page(a, b, state)
            if state in recorded:
                page['video'] = recorded[state]
            page_states.append(dict(page, state=state))
            if not require_gate and not checked_pages:
                break
    if page_states:
        page_row = page_states[0]
    elif require_gate:
        page_row = {'granularity': 'page', 'status': 'N/A', 'naReason': '本次未请求页面态'}
    else:
        page_row = score_page(psrc, ptgt, None)

    def mean(xs):
        return float(np.mean(xs)) if xs else None

    summary = {
        'denominator': {
            'componentScenarios': len(rows),
            'fromFrozen': sum(1 for r in rows if r['fromFrozen']),
            'synthetic': sum(1 for r in rows if not r['fromFrozen']),
            'dynamicScenarios': sum(1 for r in rows if r['dynamicClass'] == 'dynamic'),
            'staticScenarios': sum(1 for r in rows if r['dynamicClass'] == 'static'),
        },
        'scored': sum(1 for r in rows if r['S_pixel'] is not None),
        'na': sum(1 for r in rows if r['S_pixel'] is None),
        'naBreakdown': na_breakdown,
        'S_pixel_mean': mean(s_pixels),
        'S_static': mean(s_pixels),
        'S_state_mean': mean(s_states),
        'S_pixel_state': mean(s_pixel_states),
        'eventUiScored': len(s_states),
        'videoScored': video_scored, 'videoNa': video_na,
        'weightsPixelOnly': w, 'normalization': norm,
        'formulas': {
            'S_pixel': PS.formula(w),
            'nLPIPS': 'clamp(1 - lpips/thr_lpips,0,1)',
            'nPSNR': 'clamp(psnr/psnrRef,0,1)',
            'nMSE': 'clamp(1 - mse/mseRef,0,1)',
            'eventUi': ('0.5·afterSsim + 0.25·deltaMagParity + 0.25·deltaMapSsim。源端灰度 MAE 和差异像素占比均未达有效阈值时 eventUi N/A，不入均值。样本有效性由 G13 裁决'),
            'S_state': 'mean(eventUi over valid events)',
            'S_pixel_state': 'S_pixel × S_state (乘积；无有效事件 N/A)',
            'S_static': '静态单元 S_pixel 参考均值（另一路纯静态口径，并列披露）',
            'videoComposite': '0.7·frameSsim + 0.3·motionParity（动态层）',
        },
        'disclosure': ('用户「涉及交互的不用」仅指 UI 公式不掺功能命中分；UI 自身含状态变化'
                       '视觉等价层（像素*状态）。UI 板块与功能板块独立成章、互不加权。'
                       '诊断评分不冒充正式验收；缺隔离渲染/事件四图/视频的有效单元留分母 N/A。'),
    }
    if isinstance(cmp_doc, dict) and (cmp_doc.get('summary') or {}).get('total'):
        cs = cmp_doc['summary']
        summary['comparabilityGate'] = {
            'present': True, 'verdict': cmp_doc.get('verdict'),
            'total': cs.get('total'), 'comparable': cs.get('comparable'),
            'na': cs.get('na'), 'byReason': cs.get('byReason') or {},
            'note': '计分集合以 COMPARABLE 为准；N/A 保留分母、不进均值（见 references/comparability-gate.md）。',
        }
    else:
        summary['comparabilityGate'] = {
            'present': False,
            'note': '未运行可计分门禁；仅按 valid_png（非空白/尺寸）判定，可能包含低信息量或未绑定态。',
        }
    out = {
        'version': 1, 'round': cfg['run'].get('id'), 'paradigm': 'handoff' if handed_over else 'isolated-component-mock-injection',
        'denominatorLabel': cfg['run']['denominatorLabel'],
        'noManualInput': True, 'diagnostic': True,
        'perScenario': rows, 'page': page_row, 'summary': summary,
    }
    if checked_pages:
        summary['pageDiagnostics'] = page_evidence.diagnostics(cmp_doc.get('rows') or [])
        if all(item.get('unit') == 'page' for item in cfg.get('stateMatrix') or []):
            out['paradigm'] = 'full-page-diagnostic'
    if require_gate or checked_pages or recorded:
        if recorded:
            out['videoStates'] = list(recorded.values())
            import video_scoring
            summary['videoScoringVersion'] = video_scoring.version(cfg)
            summary['formulas']['videoComposite'] = video_scoring.FORMULAS[summary['videoScoringVersion']]
        out['pageStates'] = page_states
        summary['pageStatesScored'] = sum(p['status'] == 'SCORED' for p in page_states)
    cc = L.crop_cfg(cfg)
    if cc['cropTo'] == 'none':
        summary['cropNote'] = 'S_pixel 在整图上计算（normalization.cropTo=none，整图旧口径）'
    elif cc['scoreAlign'] == 'own':
        summary['cropNote'] = ('S_pixel 在各端自身主体框的左上角对齐交集上计算（normalization.cropTo=%s，'
                               'crop.scoreAlign=own；逐单元见 row.pixel.evidence.crop）；两端主体框的位置/'
                               '尺寸差见 summary.subjectDelta，不计入分数' % cc['cropTo'])
    else:
        summary['cropNote'] = ('S_pixel 在双端主体外接框并集上计算（normalization.cropTo=%s，'
                               'crop.scoreAlign=union；逐单元见 row.pixel.evidence.crop）' % cc['cropTo'])
    if cc['cropTo'] != 'none':
        summary['subjectDelta'] = L.subject_delta_summary(
            {r['scenarioId']: (((r.get('pixel') or {}).get('evidence') or {}).get('crop') or {}).get('subjectDelta')
             for r in rows if (r.get('pixel') or {}).get('S_pixel') is not None}, cfg)
        summary['thresholdBasis'] = L.threshold_basis(cfg, os.path.join(out_root, 'metrics'))
    if cfg.get('moduleUi'):
        import module_ui
        summary['moduleUi'] = module_ui.score(page_states, cfg)
        dump(os.path.join(out_root, 'metrics', 'module-ui.json'), summary['moduleUi'], write=write)
    outp = os.path.join(out_root, 'metrics', 'ui-scores.json')
    dump(outp, out, write=write)
    L.warn_stray_metrics(cfg)
    print(json.dumps({
        'denominator': summary['denominator'], 'scored': summary['scored'],
        'na': summary['na'], 'S_pixel_mean': summary['S_pixel_mean'],
        'S_state_mean': summary['S_state_mean'],
        'S_pixel_state': summary['S_pixel_state'],
        'videoScored': video_scored, 'videoNa': video_na,
        'page': page_row['status'],
    }, ensure_ascii=False))
    page_only = ((require_gate or checked_pages) and not rows and all(s.get('unit') == 'page' for s in cfg['stateMatrix'])
                 and summary.get('pageStatesScored', 0) > 0)
    if summary['scored'] == 0 and not page_only and not video_scored:
        have = sum(1 for r in rows if basic_png(r['captureSpec']['source'])
                   and basic_png(r['captureSpec']['target']))
        print('FAIL ui-scores n=0：%d 个单元无一计分（双端截图齐全 %d 个）；空均值不是结果，'
              '先查可计分门禁 N/A 原因' % (len(rows), have), file=sys.stderr)
        return out, report, 2
    return out, report, 0


def run(cfg_path, no_lpips=None, write=True):
    """Standalone callers retain the nonzero exit code for empty results."""
    output, _, status = compute(cfg_path, no_lpips=no_lpips, write=write)
    return status or output




def main():
    ap = argparse.ArgumentParser()
    ap.add_argument('--config', required=True)
    ap.add_argument('--no-lpips', action='store_true')
    args = ap.parse_args()
    rc = run(args.config, no_lpips=args.no_lpips, write=True)
    sys.exit(0 if isinstance(rc, dict) or rc is None else rc)


if __name__ == '__main__':
    sys.exit(main())
