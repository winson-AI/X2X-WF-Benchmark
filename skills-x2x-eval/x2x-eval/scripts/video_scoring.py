"""Versioned visual scoring. Recording quality and UI fidelity are separate."""
import math

V1 = 'video-v1'
V2 = 'video-v2'
PAGERS = ('carousel', 'pager', 'onboarding')
TRANSITIONS = (*PAGERS, 'navigation')
LEGACY = {'durationRatio': .15, 'frameCountRatio': .15, 'keyframeSsimMean': .50, 'sceneChangeParity': .20}
STEP = {'keyframeSsimMean': .40, 'settledSsimMean': .30, 'stepAgreement': .30}
CLIP = {'keyframeSsimMean': .70, 'sceneChangeParity': .30}
FORMULAS = {
    V1: 'video-v1 · 时长比 15% + 编码帧数比 15% + 关键帧 SSIM 50% + 场景变化一致度 20%',
    V2: ('video-v2 · 分页和导航按关键帧 SSIM 40% + 步骤末帧 SSIM 30% + 步骤一致率 30% 计分。'
         '其他视频按关键帧 SSIM 70% + 场景变化一致度 30% 计分。时长和编码帧数仅用于检查采集质量。')
}


def version(cfg):
    spec = cfg.get('videoScoring', {})
    name = spec.get('version', V2) if isinstance(spec, dict) else None
    if not isinstance(name, str) or name not in FORMULAS:
        raise ValueError('videoScoring.version 必须为 video-v1 或 video-v2')
    return name


def weights(name, behavior):
    if name == V1:
        return LEGACY
    return STEP if behavior in TRANSITIONS else CLIP


def validate_steps(gesture):
    # The score and coverage must use the exact same boolean observations.
    if (not isinstance(gesture, dict) or type(gesture.get('planned')) is not int
            or gesture['planned'] < 0 or not isinstance(gesture.get('steps'), list)):
        raise ValueError('INVALID_GESTURE_PLAN')
    for i, step in enumerate(gesture['steps'], 1):
        if (not isinstance(step, dict) or type(step.get('step', i)) is not int
                or step.get('step', i) != i):
            raise ValueError('GESTURE_STEP_MISMATCH')
        for end in ('source', 'target'):
            if not isinstance(step.get(end), dict) or type(step[end].get('changed')) is not bool:
                raise ValueError('INVALID_GESTURE_EFFECT')


def assess_steps(gesture, require_titles, pager):
    """Check validity of the reference before attributing differences to the migration."""
    steps = gesture['steps']
    n = gesture['planned']
    if not n or len(steps) != n:
        return {'na': 'INCOMPLETE_STEPS'}
    source = {i for i, s in enumerate(steps, 1) if not s['source']['changed']}
    target = {i for i, s in enumerate(steps, 1) if not s['target']['changed']}
    titles = gesture.get('titles') or {}
    result = dict(basis='title-and-change' if require_titles else 'change-only',
                  planned=n, sourceMisses=sorted(source), targetMisses=sorted(target),
                  mismatches=[], unreadable=[])
    wrong = set()
    if require_titles:
        labels = titles.get('labels') or {}
        def sequence(side, misses):
            values = labels.get(side)
            if not isinstance(values, list) or len(values) != n+1:
                misses.update(range(1, n+1))
                return None
            seq = [' '.join(x.split()).casefold() if isinstance(x, str) else '' for x in values]
            # Count each side independently even if the other OCR sequence is unusable.
            misses.update(i for i in range(1, n+1) if not seq[i] or not seq[i-1]
                          or (pager and seq[i] == seq[i-1]))
            return seq

        a, b = sequence('source', source), sequence('target', target)
        result.update(sourceMisses=sorted(source), targetMisses=sorted(target))
        if a is None or b is None:
            return dict(result, na='TITLE_EVIDENCE_MISSING')
        result['unreadable'] = [i for i in range(n+1) if not a[i] or not b[i]]
        wrong = {i for i in range(1, n+1) if a[i] and b[i] and a[i] != b[i]}
        result['mismatches'] = sorted(wrong)
        if result['unreadable']:
            return dict(result, na='TITLE_EVIDENCE_INCOMPLETE')
        if a[0] != b[0]:
            return dict(result, na='INITIAL_TITLE_MISMATCH')
    if source and pager:
        return dict(result, na='SOURCE_PAGE_MISSED')
    if source and len(source) == n:
        return dict(result, na='NO_SOURCE_TRANSITION')
    failed = sorted(source | target | wrong)
    return dict(result, failed=failed, matched=n-len(failed), ratio=(n-len(failed))/n)


def step_coverage(gesture, plan, check, blocked=None):
    """Report reference coverage separately from clip scores and scene-change parity."""
    observed = (gesture or {}).get('steps') or []
    n = len(plan) if plan else (gesture or {}).get('planned', 0)
    if not n:
        return None
    if observed and (len(observed) != n or gesture.get('planned') != n):
        blocked = 'INCOMPLETE_STEPS'
    source_misses = set(check.get('sourceMisses', []))
    target_misses = set(check.get('targetMisses', []))
    mismatches = set(check.get('mismatches', []))
    coverage = []
    seen = set()
    for i in range(n):
        step = observed[i] if i < len(observed) else {}
        expected = plan[i] if plan else {}
        key = expected.get('stepId', step.get('stepId', str(i)))
        if not isinstance(key, str) or not key.strip() or key in seen:
            raise ValueError('GESTURE_STEP_MISMATCH')
        seen.add(key)
        reason = blocked
        if not step:
            reason = blocked or 'GESTURE_TIMELINE_MISSING'
        elif (step.get('stepId', str(i)) != key
              or ('action' in expected and step.get('action') != expected['action'])):
            raise ValueError('GESTURE_STEP_MISMATCH')
        source = (step.get('source') or {}).get('changed')
        target = (step.get('target') or {}).get('changed')
        valid = source is True and i+1 not in source_misses
        comparable = valid and type(target) is bool and not reason
        matched = comparable and target and i+1 not in target_misses and i+1 not in mismatches
        if not reason:
            if not valid:
                reason = 'SOURCE_EFFECT_UNVERIFIED'
            elif not comparable:
                reason = 'TARGET_EVIDENCE_MISSING'
            elif not target or i+1 in target_misses:
                reason = 'TARGET_EFFECT_MISSING'
            elif i+1 in mismatches:
                reason = 'TARGET_TITLE_MISMATCH'
        coverage.append(dict(step=i+1, stepId=key, sourceValid=valid,
                             comparable=comparable, matched=matched, reason=reason))
    return dict(planned=n, steps=coverage, **{
        name: sum(s[name] for s in coverage) for name in ('sourceValid', 'comparable', 'matched')})


def evaluate(row, name, behavior, plan=None):
    """Return derived fields without mutating captured measurements."""
    w = weights(name, behavior)
    out = dict(scoringVersion=name, behaviorClass=behavior, scoreWeights=w)
    g = row.get('gestures')
    if g is not None:
        validate_steps(g)
    values = dict(row)
    check = {}
    blocked = row.get('na')
    if name == V2 and behavior in TRANSITIONS:
        if not g:
            blocked = blocked or 'GESTURE_TIMELINE_MISSING'
        else:
            use_titles = (row.get('evidence') or {}).get('titleRegion') is not None
            check = assess_steps(g, use_titles, behavior in PAGERS)
            out['stepCheck'] = check
            if check.get('na'):
                blocked = check['na']
            elif behavior in PAGERS and g['planned'] > 1 and not use_titles:
                blocked = 'PAGE_SEQUENCE_UNVERIFIED'
    if g and plan and g['planned'] != len(plan):
        blocked = 'INCOMPLETE_STEPS'
    if check and not blocked:
        values.update(settledSsimMean=g['settledSsimMean'], stepAgreement=check['ratio'])
        out.update(settledSsimMean=g['settledSsimMean'], stepAgreement=round(check['ratio'], 6))
    if not blocked and not all(type(values.get(k)) in (int, float) and math.isfinite(values[k]) for k in w):
        blocked = 'VIDEO_METRIC_MISSING'
    coverage = step_coverage(g, plan, check, blocked)
    if coverage:
        out['stepCoverage'] = coverage
    if blocked:
        return dict(out, na=blocked)
    if name == V2:
        values = {k: max(0, min(1, values[k])) for k in w}
    out['videoComposite'] = round(sum(values[k]*weight for k, weight in w.items()), 5)
    return out
