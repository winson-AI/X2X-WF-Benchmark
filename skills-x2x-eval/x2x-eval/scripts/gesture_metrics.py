"""Action-relative visual diagnostics for timed ADB gesture recordings."""
import subprocess
import numpy as np
import eval_lib as L
from pixel_metrics import ssim

FPS = 12
# Fraction of interior pixels with a >= 24/255 luminance change.
MIN_CHANGE = .01
PIXEL_DELTA = 24


def _filter(content, tail):
    chain = [f'fps={FPS}']
    if content is not None:
        x, y, w, h = L.geometry.xywh(content, pixels=True)
        # exact=1 prevents chroma subsampling from moving odd offsets.
        chain.append(f'crop={w}:{h}:{x}:{y}:exact=1')
    return ','.join([*chain, tail])


def samples(path, content=None):
    ffmpeg = L.find_bin('ffmpeg') or 'ffmpeg'
    cmd = [ffmpeg, '-nostdin', '-v', 'error', '-xerror', '-i', str(path),
           '-vf', _filter(content, 'scale=216:480'), '-pix_fmt', 'gray', '-f', 'rawvideo', '-']
    data = subprocess.run(cmd, capture_output=True, check=True, timeout=240).stdout
    frames = np.frombuffer(data, dtype=np.uint8).reshape(-1, 480, 216)
    # Preserve the legacy fallback only when no app geometry was supplied.
    return frames[:, 20:-20, :] if content is None else frames


def windows(frames, events):
    out = []
    for i, ev in enumerate(events):
        start = max(0, round(ev['startMs'] * FPS / 1000) - 2)
        stop = (round(events[i+1]['startMs'] * FPS / 1000) - 2
                if i + 1 < len(events) else len(frames))
        if stop > len(frames) or stop - start < 4 or (stop-1) * 1000 / FPS < ev['endMs']:
            raise ValueError('VIDEO_WINDOW_INCOMPLETE')
        clip = frames[start:stop].astype(np.int16)
        changes = (np.abs(np.diff(clip, axis=0)) >= PIXEL_DELTA).mean(axis=(1, 2))
        moving = np.flatnonzero(changes >= MIN_CHANGE)
        # Compare each endpoint with its own pre-gesture state. A round trip
        # over multiple commands is not a static clip.
        delta = float((np.abs(clip[-1] - clip[0]) >= PIXEL_DELTA).mean())
        out.append(dict(startMs=ev['startMs'], endMs=ev['endMs'],
                        startFrame=start, lastFrame=stop-1,
                        changeRatio=round(delta, 5), changed=delta >= MIN_CHANGE,
                        movingFrames=len(moving), motionMs=len(moving)*1000/FPS,
                        peakRatio=round(float(changes.max()), 5)))
    return out


def validate_timeline(events):
    previous = 0
    for i, event in enumerate(events):
        if not isinstance(event, dict):
            raise ValueError('INVALID_GESTURE_TIMELINE')
        start, end, index = event.get('startMs'), event.get('endMs'), event.get('index', i)
        if (type(index) is not int or index != i or event.get('timeUnit', 'ms') != 'ms'
                or event.get('clockOrigin', 'video-start') != 'video-start'
                or type(start) is not int or type(end) is not int or not previous <= start < end):
            raise ValueError('INVALID_GESTURE_TIMELINE')
        previous = end


def _effect(source, target):
    return ('BOTH_CHANGED' if source and target else 'SOURCE_ONLY' if source
            else 'TARGET_ONLY' if target else 'NEITHER_CHANGED')


def validate_motion(gesture):
    """Reconcile stored motion with frame counts. Legacy receipts lack this basis."""
    steps = gesture['steps']
    if not any(k in gesture for k in ('motionBasis', 'motionUnit')) and not any(
            'movingFrames' in s[e] for s in steps for e in ('source', 'target')):
        return
    if (gesture.get('motionBasis') != 'moving-frame-count' or gesture.get('motionUnit') != 'ms'
            or gesture.get('sampleFps') != FPS or gesture.get('motionPixelDelta') != PIXEL_DELTA
            or gesture.get('motionRatioMin') != MIN_CHANGE or not steps):
        raise ValueError('INVALID_GESTURE_MOTION_BASIS')
    for end in ('source', 'target'):
        validate_timeline([s[end] for s in steps])
    for step in steps:
        a, b = step['source'], step['target']
        for side in (a, b):
            count = side.get('movingFrames')
            first, last = side.get('startFrame'), side.get('lastFrame')
            if (type(count) is not int or type(first) is not int or type(last) is not int
                    or not 0 <= first < last or not 0 <= count <= last - first
                    or type(side.get('motionMs')) not in (int, float)
                    or side['motionMs'] != count*1000/FPS):
                raise ValueError('INVALID_GESTURE_MOTION')
        if (step.get('effect') != _effect(a['changed'], b['changed'])
                or type(step.get('motionDeltaMs')) not in (int, float)
                or step['motionDeltaMs'] != abs(a['movingFrames'] - b['movingFrames'])*1000/FPS):
            raise ValueError('INVALID_GESTURE_MOTION')
    if (type(gesture.get('motionDeltaMeanMs')) not in (int, float)
            or gesture['motionDeltaMeanMs'] != float(np.mean([s['motionDeltaMs'] for s in steps]))):
        raise ValueError('INVALID_GESTURE_MOTION')


def compare(a, b, ta, tb):
    if not ta or not tb or len(ta) != len(tb):
        raise ValueError('GESTURE_TIMELINE_MISSING')
    validate_timeline(ta)
    validate_timeline(tb)
    ids = set()
    for i, (left, right) in enumerate(zip(ta, tb)):
        key = left.get('stepId', str(i))
        if (not isinstance(left.get('action'), str) or not left['action'].strip()
                or left['action'] != right.get('action')
                or left.get('stepId') != right.get('stepId')
                or not isinstance(key, str) or not key.strip() or key in ids):
            raise ValueError('GESTURE_STEP_MISMATCH')
        ids.add(key)
    wa, wb = windows(a, ta), windows(b, tb)
    rows = []
    for i, (left, right) in enumerate(zip(wa, wb)):
        ca, cb = left['changed'], right['changed']
        status = _effect(ca, cb)
        # Compare the same settled step even if the native scroll speeds differ.
        fa = a[left['lastFrame']]
        fb = b[right['lastFrame']]
        score = ssim(np.repeat(fa[..., None], 3, axis=2).astype(float),
                     np.repeat(fb[..., None], 3, axis=2).astype(float))
        rows.append(dict(step=i+1, stepId=ta[i].get('stepId', str(i)),
                         action=ta[i]['action'], source=left, target=right,
                         effect=status, settledSsim=round(float(score), 5),
                         motionDeltaMs=abs(left['movingFrames'] - right['movingFrames'])*1000/FPS))
    return dict(sampleFps=FPS, planned=len(rows), steps=rows, motionUnit='ms',
                motionBasis='moving-frame-count', motionPixelDelta=PIXEL_DELTA, motionRatioMin=MIN_CHANGE,
                bothChanged=sum(r['effect'] == 'BOTH_CHANGED' for r in rows),
                sourceChanged=sum(r['changed'] for r in wa),
                targetChanged=sum(r['changed'] for r in wb),
                motionDeltaMeanMs=float(np.mean([r['motionDeltaMs'] for r in rows])),
                settledSsimMean=round(float(np.mean([r['settledSsim'] for r in rows])), 5))


def title_box(region):
    """Canonical normalized XYWH. Bare arrays are the legacy LTRB input."""
    if isinstance(region, list):
        rect = L.geometry.xywh(region, 'ltrb')
    elif isinstance(region, dict) and region.get('unit') == 'ratio':
        rect = L.geometry.xywh(region.get('bounds'), region.get('rectFormat', 'xywh'))
    else:
        raise ValueError('gestureTitleRegions requires normalized bounds')
    if not all(0 <= v <= 1 for v in L.geometry.ltrb(rect)):
        raise ValueError('gestureTitleRegions outside viewport')
    return rect


def title_sequence(gesture, videos, folder, region, contents=None):
    """Optional Vision OCR on original-resolution endpoints, never on a reference title list."""
    from pathlib import Path
    import json
    import hashlib
    box = title_box(region)
    left, top, right, bottom = L.geometry.ltrb(box)
    labels = {}
    for end, video in videos.items():
        path = Path(folder) / end
        path.mkdir(exist_ok=True, parents=True)
        indices = [gesture['steps'][0][end]['startFrame']] + [
            step[end]['lastFrame'] for step in gesture['steps']]
        for old in path.glob('step-[0-9][0-9][0-9].png'):
            old.unlink()
            old.with_suffix('.ocr.json').unlink(missing_ok=True)
        selection = '+'.join(f'eq(n,{i})' for i in indices)
        ffmpeg = L.find_bin('ffmpeg') or 'ffmpeg'
        subprocess.run([ffmpeg, '-nostdin', '-v', 'error', '-xerror', '-i', str(video),
                        '-vf', _filter((contents or {}).get(end), f"select='{selection}'"), '-fps_mode', 'vfr',
                        '-start_number', '0', '-y', str(path/'step-%03d.png')],
                       timeout=240, check=True)
        images = [path/f'step-{i:03d}.png' for i in range(len(indices))]
        proc = subprocess.run(['swift', str(Path(__file__).with_name('page_ocr.swift')), end,
                               *map(str, images)], capture_output=True, text=True, timeout=240)
        if proc.returncode != 0:
            detail = (proc.stderr or proc.stdout or '').strip()[:200]
            raise RuntimeError(f'page_ocr.swift failed (exit {proc.returncode}): {detail}')
        titles = []
        for image in images:
            doc = json.loads(image.with_suffix('.ocr.json').read_text())
            if doc['sha256'] != hashlib.sha256(image.read_bytes()).hexdigest():
                raise ValueError('OCR_FRAME_MISMATCH')
            lines = []
            for line in doc['lines']:
                x, y, w, h = line['bounds']
                if left <= x+w/2 < right and top <= y+h/2 < bottom:
                    lines.append(' '.join(line['text'].split()))
            titles.append(lines[0] if len(lines) == 1 and lines[0] else None)
        labels[end] = titles
    return summarize_titles(labels, {'rectFormat': 'xywh', 'unit': 'ratio', 'bounds': box})


def summarize_titles(labels, region):
    pairs = [a.casefold() == b.casefold() if a and b else None
             for a, b in zip(labels['source'], labels['target'])]
    return dict(region=region, labels=labels, initialMatch=pairs[0],
                matched=pairs[1:].count(True), measured=sum(p is not None for p in pairs[1:]),
                steps=pairs[1:])
