"""Pixel score projection shared by measurement and same-evidence report rendering."""
import math

import metric_contract as MC


DEFAULT_WEIGHTS = {'ssim': .40, 'lpips': .30, 'psnr': .15, 'mse': .15}
DEFAULT_REFS = {'thr_lpips': .1, 'psnrRef': 40., 'mseRef': 6500.}


def weights(cfg):
    """Explicit weights are relative. Missing names in an override have zero weight."""
    group = cfg.get('weights', {})
    if not isinstance(group, dict):
        raise ValueError('invalid weights')
    raw = group.get('pixelOnly', DEFAULT_WEIGHTS)
    if (not isinstance(raw, dict) or raw.keys() - DEFAULT_WEIGHTS.keys()
            or any(type(v) not in (int, float) or not 0 <= v < math.inf for v in raw.values())
            or not 0 < sum(raw.values()) < math.inf):
        raise ValueError('invalid weights.pixelOnly')
    return {key: raw.get(key, 0) for key in DEFAULT_WEIGHTS}


def references(norm):
    if not isinstance(norm, dict):
        raise ValueError('invalid normalization')
    refs = {k: norm.get(k, default) for k, default in DEFAULT_REFS.items()}
    if any(type(v) not in (int, float) or not 0 < v < math.inf for v in refs.values()):
        raise ValueError('invalid pixel normalization reference')
    return refs


def formula(w):
    names = {'ssim': 'ssim', 'lpips': 'nLPIPS', 'psnr': 'nPSNR', 'mse': 'nMSE'}
    total = math.fsum(w.values())
    return ' + '.join(f'{w[k] / total:.8g}·{name}' for k, name in names.items() if w[k])


def score(row, norm, w):
    """Compute from raw measurements. Keep availability and actual weights auditable."""
    refs = references(norm)
    parts = {'ssim': MC.checked_value('ssim', row['ssim']) if row.get('ssim') is not None else None}
    for name, ref in (('lpips', 'thr_lpips'), ('psnr', 'psnrRef'), ('mse', 'mseRef')):
        value = row.get(name)
        if value is None:
            continue
        ratio = MC.checked_value(name, value) / refs[ref]
        parts[name] = max(0., min(1., ratio if name == 'psnr' else 1 - ratio))
    total = math.fsum(w[k] for k in parts)
    if parts['ssim'] is None or not total:
        return {'S_pixel': None, 'na': 'NO_WEIGHTED_PIXEL_EVIDENCE', 'effectiveWeights': {}}
    effective = {k: w[k] / total for k in parts}
    return dict(S_pixel=math.fsum(parts[k] * effective[k] for k in parts),
                effectiveWeights=effective, renormalized=total != math.fsum(w.values()),
                nLPIPS=parts.get('lpips'), nPSNR=parts.get('psnr'), nMSE=parts.get('mse'),
                lpipsNA='lpips' not in parts)


def report_policy(cfg, pixels, scores):
    """Do not attach a changed policy to scores obtained before the change."""
    limits = MC.thresholds(cfg)
    w, refs = weights(cfg), references(cfg.get('normalization', {}))
    measured = (pixels.get('summary') or {}).get('thresholds')
    if measured is not None:
        previous = MC.thresholds({'thresholds': measured})
        if any(previous[k] != limits[k] for k in
               ('ssim', 'lpips', 'pixelmatch', 'pixelmatchWarnRatio', 'pixelmatchFailRatio')):
            raise ValueError('pixel threshold mismatch: recompute pixel metrics')
    scored = scores.get('summary') or {}
    if scored.get('weightsPixelOnly') is not None and (
            weights({'weights': {'pixelOnly': scored['weightsPixelOnly']}}) != w
            or references(scored.get('normalization', {})) != refs):
        raise ValueError('pixel policy mismatch: recompute UI scores')
    return limits, refs, formula(w)
