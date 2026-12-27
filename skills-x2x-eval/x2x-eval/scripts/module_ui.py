"""Opt-in, equal-page aggregation for independently measured static and motion evidence."""
import math

import video_scoring


def score(rows, cfg):
    version = video_scoring.version(cfg)
    policy = cfg['moduleUi']
    weights = policy['weights']
    if (set(weights) != {'static', 'dynamic'} or any(
            type(w) not in (float, int) or not 0 < w < 1 for w in weights.values())
            or not math.isclose(sum(weights.values()), 1, abs_tol=1e-9)):
        raise ValueError('moduleUi.weights needs positive static and dynamic weights summing to 1')
    pages = [s['state'] for s in cfg['stateMatrix'] if s.get('unit') == 'page']
    dynamic = policy['interactivePages']
    if (not pages or len(pages) != len(set(pages)) or not isinstance(dynamic, list)
            or not dynamic or len(set(dynamic)) != len(dynamic) or not set(dynamic) <= set(pages)):
        raise ValueError('moduleUi needs unique pages and a nonempty subset of interactive pages')
    expected = {s['state'] for s in cfg['stateMatrix'] if s.get('unit') == 'page' and s.get('interactions')}
    if not expected <= set(dynamic):
        raise ValueError('interactivePages omits requested actions')
    by_state = {r['state']: r for r in rows}
    if len(rows) != len(by_state) or set(by_state) != set(pages):
        raise ValueError('page denominator mismatch')
    static, motion = {}, {}
    seen = set()
    for name, row in by_state.items():
        if row.get('status') == 'SCORED' and row.get('S_pixel') is not None:
            static[name] = row['S_pixel']
        video = row.get('video') or {}
        if not video:
            continue
        if name not in dynamic or video['state'] in seen:
            raise ValueError('duplicate or undeclared recording')
        if video.get('scoringVersion', video_scoring.V1) != version:
            raise ValueError('moduleUi cannot combine different video scoring versions')
        seen.add(video['state'])
        if (not video.get('na') and video.get('videoComposite') is not None
                and video.get('evidence') and (video.get('gestures') or {}).get('planned')):
            motion[name] = video['videoComposite']
    for v in (*static.values(), *motion.values()):
        if type(v) not in (int, float) or not math.isfinite(v):
            raise ValueError('non-finite page score')
    def part(names, data):
        return dict(total=len(names), scored=len(data), missing=[n for n in names if n not in data],
                    mean=sum(data.values())/len(data) if data else None, byPage=data)
    a,b = part(pages, static), part(dynamic, motion)
    b['missingReasons'] = {name: (by_state[name].get('video') or {}).get('na') or
                           'MISSING_INTERACTION_EVIDENCE' for name in b['missing']}
    value = None
    if static and not b['missing']:
        value = weights['static']*a['mean'] + weights['dynamic']*b['mean']
    return dict(version='module-ui-v1', videoScoringVersion=version, weights=weights, static=a, dynamic=b,
                status='N/A' if value is None else 'PARTIAL' if a['missing'] else 'COMPLETE',
                score=round(value,8) if value is not None else None, diagnostic=True)
