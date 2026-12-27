#!/usr/bin/env python3
"""视频帧一致性指标（按动作序列配置时长的录屏；methodology §3 像素层的时序扩展）。

用法：video_metrics.py --config eval-config.json

输入：outputRoot/{source,target}/<state>.mp4（双端同状态录屏，
      采集侧 adb screenrecord；起录时点允许 ±1s 偏斜——由时序对齐吸收）
      可选：outputRoot/{source,target}/<state>.video-anchors.json
        {"videoStartMs": <设备墙钟 ms>, "anchors": [{"label": "...", "tsMs": <设备墙钟 ms>}]}
        （事件锚：来自 logcat 回执时间戳；在位时启用锚对齐与 Δt 指标）
输出：outputRoot/metrics/video-metrics.json

指标口径：
  规模组
    durationRatio / frameCountRatio = min/max（时序规模等价）
  视觉组
    keyframeSsim{Mean,Min}   = 关键帧对（锚对齐优先：锚差平移后最近邻配对；
                               无锚回退帧序号最近邻 ±maxShift）逐对 216×480 灰度 SSIM
                               （与 pixel_metrics 同实现）
    sceneChangeParity        = 分页与导航按变化步骤交并比，其余按场景切换次数比
  时序组（transient 窗口，energy-curve 驱动；无瞬态时行内 null）
    transientDurationSec     = 出现→消失的持续时长（帧能量曲线：升穿阈值→回落基线）
    transientDeltaSec        = 双端持续时长差（|dur_a - dur_b|）
    anchorDeltaSec           = 出现时刻相对事件锚的时差（双端各自 appear-anchor 再作差；
                               无锚 = null）
    TRANSIENT_* 判定         = 时序容差带（thresholds.video.*，默认 Δt≤0.2s / Δduration≤0.5s）
                               TRANSIENT_PARITY / TRANSIENT_DURATION_MISMATCH /
                               TRANSIENT_ONE_SIDED（单端无生灭——目标端缺瞬态生命周期的验证形态）
  videoComposite             = 按版本与行为类型计分，见 video_scoring.py

关键帧抽取（三层并集，去重保序）：
  1. 均匀采样 N 帧（默认 8）；
  2. 场景切换帧（帧差 top-K）；
  3. 变迁帧 = 帧差峰值组之后的首个回落帧（状态生灭边界——toast/弹窗类短窗口的关键证据，
     均匀采样会错过；无瞬态时该层为空）。
依赖：ffmpeg（帧抽取）；缺失时整层 N/A + 披露（preflight.py 检测项）。
契约：references/video-channel-transient-protocol.md
"""
import argparse
import glob
import json
import os
import shutil
import subprocess
import tempfile
from pathlib import Path

import capture_hook

import numpy as np
from PIL import Image

import eval_lib as L
from pixel_metrics import load as load_frame, ssim

import video_scoring as scoring

SAMPLE_FRAMES = 8
SCENE_TOP_K = 4
MAX_SHIFT = 3  # 起录偏斜容忍（帧）
EXTRACT_FPS = 4  # 抽帧口径（时序指标的时间分辨率 = 1/EXTRACT_FPS 秒）
ENERGY_THRESHOLD = 12.0  # 帧间差升穿阈值（灰度均值差；瞬态窗口检测）
ENERGY_BASELINE = 6.0  # 回落基线（出现→消失窗口闭合）
TEMPORAL_DEFAULTS = {'anchorToleranceSec': 0.2, 'durationToleranceSec': 0.5}

SCRIPT_DIR = os.path.dirname(os.path.abspath(__file__))

# 主体框来源：comparability-gate 回执（run() 内以本轮 root 解析具体路径）
GATE_PATHS = []


def _find_bin(name):
    return L.find_bin(name)


def probe(path):
    """ffprobe → (duration_s, frame_count)；缺 ffprobe 返回 (None, None)。"""
    ffprobe = _find_bin('ffprobe')
    if not ffprobe:
        return None, None
    try:
        r = subprocess.run([ffprobe, '-v', 'quiet', '-print_format', 'json',
                            '-show_format', '-show_streams', '-select_streams', 'v:0',
                            path], capture_output=True, text=True, timeout=60)
        d = json.loads(r.stdout)
        dur = float(d['format'].get('duration') or 0)
        stream = d['streams'][0]
        nb = int(stream.get('nb_frames') or 0)
        if not nb and dur:
            rate = str(stream.get('avg_frame_rate') or '0/1')
            if '/' in rate:
                num, den = (int(x) if x else 0 for x in rate.split('/'))
            else:
                num, den = float(rate), 1
            nb = int(dur * num / den) if den else 0
        return dur, nb
    except Exception:
        return None, None


def extract_frames(video, out_dir, fps=EXTRACT_FPS):
    """抽帧 → [png 路径]（已排序）。ffmpeg 优先；缺失时走 macOS AVFoundation
    回退（extract_frames.swift，与 ffmpeg 输出命名一致）。"""
    os.makedirs(out_dir, exist_ok=True)
    ffmpeg = _find_bin('ffmpeg')
    if ffmpeg:
        r = subprocess.run([ffmpeg, '-v', 'error', '-i', video, '-vf', f'fps={fps}',
                            f'{out_dir}/f%04d.png'], capture_output=True, text=True,
                           timeout=300, check=False)
        if r.returncode != 0:
            raise RuntimeError(f'ffmpeg frame extraction failed: {r.stderr[:200]}')
    else:
        r = subprocess.run(['swift', f'{SCRIPT_DIR}/../assets/extract_frames.swift',
                            video, out_dir, str(fps)], capture_output=True, text=True,
                           timeout=300)
        if r.returncode != 0:
            raise RuntimeError(f'frame extraction failed: {r.stderr[:200]}')
    return sorted(glob.glob(f'{out_dir}/f*.png'))


def frame_diff_series(frames):
    """帧间差序列（灰度均值差的绝对值）→ 场景切换检测。"""
    grays = [np.asarray(Image.open(f).convert('L').resize((216, 480)), dtype=np.float64)
             for f in frames]
    if len(grays) < 2:
        return []
    return [float(np.abs(grays[i] - grays[i - 1]).mean()) for i in range(1, len(grays))]


def peak_groups(diffs):
    """帧差峰值组（连续超阈值段）→ [(start_i, end_i)]（i 为 diffs 下标，帧 i+1）。"""
    groups, cur = [], None
    for i, d in enumerate(diffs):
        if d > ENERGY_THRESHOLD:
            cur = (i, i) if cur is None else (cur[0], i)
        elif cur is not None:
            groups.append(cur)
            cur = None
    if cur is not None:
        groups.append(cur)
    return groups


def transition_frames(diffs, n_frames):
    """变迁帧索引：每个峰值组之后的首个回落帧（状态生灭边界）。

    均匀采样与 top-K 都可能错过 2s 级瞬态的边界帧——峰值组后首个回落帧是
    「变迁后的稳定态」语义（与静态四图协议的 after 帧同构）。"""
    out = []
    for s, e in peak_groups(diffs):
        j = e + 1
        while j < len(diffs) and diffs[j] > ENERGY_BASELINE:
            j += 1
        idx = j + 1  # diffs[i] 描述帧 i+1 → 回落帧 = j+1
        if idx < n_frames:
            out.append(idx)
    return out


def transient_window(diffs, ready_idx=None):
    """瞬态窗口（出现→消失）→ (appear_idx, disappear_idx, durationSec) 或 None。

    峰值组配对口径：升穿组 = 出现（组首帧 +1），其后的落回组 = 消失（组首帧 +1）。
    平台期帧差为 0（可见且稳定）不构成消失——消失必须是再次升穿后的回落。
    ready_idx（READY 回执帧）在位时：appear 组 = READY 前最后一个组（页面渲染即瞬态
    出现——冷启动过渡组在 READY 之前更早处，跳过）；disappear = 其后首组。
    duration 以抽帧口径换算秒。窗口不闭合（无落回组：消失晚于录屏窗口/静态无生灭）
    → disappear=None（ONE_SIDED / UNCLOSED 形态由判定矩阵标注）。"""
    groups = peak_groups(diffs)
    if not groups:
        return None
    gi = 0
    if ready_idx is not None:
        pre = [i for i, g in enumerate(groups) if g[0] + 1 <= ready_idx + 2]
        if pre:
            gi = pre[-1]
    if gi + 1 >= len(groups):
        return (groups[gi][0] + 1, None, None)
    appear, disappear = groups[gi][0] + 1, groups[gi + 1][0] + 1
    return (appear, disappear, (disappear - appear) / float(EXTRACT_FPS))


def keyframes(frames, diffs=None, anchors=None, anchor_frames=None):
    """关键帧三层并集：均匀采样 ∪ 场景切换 top-K ∪ 变迁帧（去重、保序）。

    anchors 在位时另加锚帧（-1/+1 邻域）——锚时刻的双端画面是首要对照位。"""
    if not frames:
        return []
    n = len(frames)
    chosen = set()
    step = max(1, n // SAMPLE_FRAMES)
    chosen.update(range(0, n, step))
    if diffs:
        order = sorted(range(len(diffs)), key=lambda i: -diffs[i])
        chosen.update(i + 1 for i in order[:SCENE_TOP_K])
        chosen.update(transition_frames(diffs, n))
    if anchor_frames:
        for af in anchor_frames.values():
            for k in (af - 1, af, af + 1):
                if 0 <= k < n:
                    chosen.add(k)
    return [frames[i] for i in sorted(chosen)]


def load_subject_boxes(state):
    """该状态双端主体框（comparability-gate 回执 row.source/target.ownBox）。

    瞬态能量曲线与关键帧对比在主体框内计算（与静态通道同裁剪口径——
    组件级生灭在全帧均值下被稀释：小气泡生灭的帧差均值 ≈0.3，远低于阈值）。
    page 态无 ownBox（full-screen 口径）→ None。回执缺失 → None（全帧，行内披露）。"""
    for p in GATE_PATHS:
        try:
            with open(p, encoding='utf-8') as stream:
                rows = json.load(stream).get('rows') or []
        except (OSError, ValueError):
            continue
        r = L.index_gate_rows(rows).get(state)
        if r:
            out = {}
            for e in ('source', 'target'):
                b = ((r.get(e) or {}).get('ownBox'))
                out[e] = [b[k] for k in ('x', 'y', 'w', 'h')] if b else None
            return out
    return {}


def _video_content(video, frames, screenshot_space=None, receipt_path=None):
    if not frames:
        return None
    with Image.open(frames[0]) as image:
        return L.video_content_box(video, image.size, screenshot_space, receipt_path)


def crop_frames(frames, box):
    """Legacy PIL/LTRB consumer. New integrations use XYWH crop_video_frames."""
    subject = L.geometry.xywh(box, 'ltrb', pixels=True) if box is not None else None
    return L.crop_video_frames(frames, subject=subject)


def transient_metrics_for(video, box=None, ready_sec=None):
    """单视频 → 瞬态窗口（主体框裁剪 + READY 锚定口径；供采集脚本收敛判据复用）。"""
    import tempfile
    with tempfile.TemporaryDirectory() as td:
        # live_capture_transient supplies a PIL (LTRB) rectangle.
        subject = L.geometry.xywh(box, 'ltrb', pixels=True) if box is not None else None
        frames = extract_frames(video, td)
        base = Path(video).stem.split('#r', 1)[0]
        receipt = Path(video).with_name(base + '.capture.json')
        content = _video_content(video, frames, receipt_path=receipt)
        L.crop_video_frames(frames, content, subject)
        if len(frames) < 4:
            return None
        ready_idx = int(round(ready_sec * EXTRACT_FPS)) if ready_sec is not None else None
        return transient_window(frame_diff_series(frames), ready_idx)


def load_anchors(end_dir, st):
    """事件锚文件（可选）：{videoStartMs, anchors: [{label, tsMs}]}。"""
    p = os.path.join(end_dir, st + '.video-anchors.json')
    if not os.path.exists(p):
        return None
    try:
        return json.load(open(p, encoding='utf-8'))
    except Exception:
        return {'_parseError': True}


def anchor_frame_indices(anchor_doc):
    """锚 → 抽帧索引（EXTRACT_FPS 口径）。锚须早于视频结束才有效。"""
    if not anchor_doc or anchor_doc.get('_parseError') or not anchor_doc.get('anchors'):
        return {}
    t0 = float(anchor_doc.get('videoStartMs') or 0)
    out = {}
    for a in anchor_doc['anchors']:
        ts = a.get('tsMs')
        if ts is None:
            continue
        idx = int(round((float(ts) - t0) / 1000.0 * EXTRACT_FPS))
        if idx >= 0:
            out[a.get('label') or 'anchor'] = idx
    return out


def pair_ssim(ka, kb, max_shift=MAX_SHIFT, shift=0):
    """时序最近邻配对（帧序号差最小）→ 逐对 SSIM 列表。

    shift ≠ 0 时先把 b 序轴平移（锚对齐：两锚的帧索引差）再配对——
    吸收双端起录偏斜后残余的时间轴差；无锚回退 max_shift 帧序号口径。"""
    used = set()
    scores = []
    for fa in ka:
        cands = [(abs((kb[j][0] - shift) - fa[0]), j) for j in range(len(kb)) if j not in used]
        if not cands:
            continue
        distance, j = min(cands)
        if distance > max_shift:
            continue
        used.add(j)
        a = load_frame(fa[1], 216, 480)
        b = load_frame(kb[j][1], 216, 480)
        scores.append(ssim(a, b))
    return scores


def _transient_verdict(ta, tb, tol):
    """双端瞬态窗口 → 时序判定（transient 通道专用，不进综合分）。

    ONE_SIDED 的语义：一端窗口闭合、另一端在同录屏窗内无消失——窗已覆盖对端的
    完整周期（时长 ≥ 闭合端 duration 的 2 倍），无消失即真缺瞬态生命周期（不是窗短）。
    UNCLOSED 保留给双端均未闭合（窗不足以裁决）的情形。"""
    if ta is None and tb is None:
        return 'NO_TRANSIENT'
    if (ta is None) != (tb is None):
        return 'TRANSIENT_ONE_SIDED'
    ca = bool(ta and ta[1] is not None)
    cb = bool(tb and tb[1] is not None)
    if ca != cb:
        return 'TRANSIENT_ONE_SIDED'
    if not ca:
        return 'TRANSIENT_UNCLOSED'
    da, db = ta[2], tb[2]
    if da is None or db is None:
        return 'TRANSIENT_UNCLOSED'
    if abs(da - db) > tol['durationToleranceSec']:
        return 'TRANSIENT_DURATION_MISMATCH'
    return 'TRANSIENT_PARITY'


def hook_videos(cfg, config_path):
    """Only requested states count. Derived #after screenshots are not extra videos."""
    if cfg.get('offlineVideo'):
        spec = cfg['offlineVideo']
        if capture_hook.active(cfg):
            raise ValueError('离线录屏与实时采集必须分开运行')
        requests = {}
        pages = {s['state'] for s in cfg['stateMatrix'] if s.get('unit') == 'page'}
        mapping = spec['pageToVideo']
        for ref in spec.get('configs') or [spec.get('config')]:
            path = Path(config_path).resolve().parent / ref
            source = L.load_config(str(path))
            if (not capture_hook.active(source) or source.get('offlineVideo')
                    or source['run']['outputRoot'] != cfg['run']['outputRoot']
                    or any(source['ends'][e]['project'] != cfg['ends'][e]['project']
                           for e in ('source', 'target'))):
                raise ValueError('离线录屏来源与本轮项目或取证目录不符')
            jobs = hook_videos(source, path)
            original = source.get('normalization', {}).get('gestureTitleRegions') or {}
            active = cfg.get('normalization', {}).get('gestureTitleRegions') or {}
            if any(original[k] != active.get(k) for k in jobs.keys() & original.keys()):
                raise ValueError('离线复核须沿用采集配置中的标题区域')
            if requests.keys() & jobs.keys():
                raise ValueError('录屏状态重复')
            requests.update(jobs)
        if (not mapping or not set(mapping) <= pages or set(mapping.values()) != set(requests)
                or len(mapping) != len(requests)):
            raise ValueError('每个录屏必须唯一映射到一个基础页面')
        return requests
    if not capture_hook.active(cfg):
        return {}
    jobs = capture_hook.plan(cfg, config_path, resolve_tools=False)
    requests = {req['state']: req for req in jobs[0]['requests'] if 'video' in req['channels']}
    if requests:
        capture_hook.verify(jobs, cfg['run']['outputRoot'])
    return requests


def evidence(cfg, state):
    root = Path(cfg['run']['outputRoot'])
    inputs = {end: {suffix: capture_hook.sha256(root / end / (state + suffix))
                  for suffix in ('.mp4', '.capture.json')} for end in ('source', 'target')}
    inputs['titleRegion'] = (cfg.get('normalization', {}).get('gestureTitleRegions') or {}).get(state)
    return inputs


def planned_steps(spec):
    return (spec.get('actionTimeline') or {}).get('steps') or spec.get('interactions') or []


def _step_totals(rows):
    return {key: sum(r['stepCoverage'][key] for r in rows if 'stepCoverage' in r)
            for key in ('planned', 'sourceValid', 'comparable', 'matched')}


def _same_coverage(observed, expected):
    # JSON booleans must not stand in for integer counts or vice versa.
    return json.dumps(observed, sort_keys=True, allow_nan=False) == json.dumps(
        expected, sort_keys=True, allow_nan=False)


def checked_rows(cfg, requests, doc):
    """Do not combine scores with a different recording or gesture timeline."""
    rows = {row['state']: row for row in doc.get('perState', [])}
    if (set(rows) != set(requests) or len(rows) != len(doc.get('perState', []))
            or any(rows[st].get('evidence') != evidence(cfg, st) for st in requests)):
        raise ValueError('录屏与指标回执缺失或不一致，请重跑 video_metrics.py')
    version = scoring.version(cfg)
    if doc.get('summary', {}).get('scoringVersion', scoring.V1) != version:
        raise ValueError('视频评分版本已变化，请重跑 video_metrics.py')
    if version == scoring.V2:
        reported = doc['summary'].get('videoComposite')
        if reported != L.mean_agg(list(rows.values()), 'videoComposite'):
            raise ValueError('视频汇总分与逐项结果不一致，请重跑 video_metrics.py')
    summary = doc.get('summary', {})
    for st, row in rows.items():
        spec = requests[st]['stateSpec']
        expected = scoring.evaluate(row, version, spec.get('behaviorClass'), planned_steps(spec))
        if row.get('gestures'):
            import gesture_metrics
            gesture_metrics.validate_motion(row['gestures'])
        if (('stepCoverage' in row or 'stepCoverage' in summary)
                and not _same_coverage(row.get('stepCoverage'), expected.get('stepCoverage'))):
            raise ValueError('视频步骤覆盖与步骤证据不一致，请重跑 video_metrics.py')
        # Legacy rows can be read, but an absent coverage claim cannot count as success.
        if 'stepCoverage' not in row:
            expected.pop('stepCoverage', None)
        if (row.get('videoComposite') != expected.get('videoComposite') or
                (version == scoring.V2 and any(row.get(k) != v for k, v in expected.items()))):
            raise ValueError('视频评分与步骤证据不一致，请重跑 video_metrics.py')
    if 'stepCoverage' in summary and not _same_coverage(summary['stepCoverage'], _step_totals(rows.values())):
        raise ValueError('视频汇总覆盖与逐项步骤证据不一致，请重跑 video_metrics.py')
    return rows


def recorded_document(cfg, config_path, compute=False, write=True):
    requests = hook_videos(cfg, config_path)
    if not requests:
        return {}, {}
    path = Path(cfg['run']['outputRoot']) / 'metrics/video-metrics.json'
    doc = run(config_path, write=write) if compute and not path.exists() else json.loads(path.read_text())
    return checked_rows(cfg, requests, doc), doc


def recorded_rows(cfg, config_path, compute=False, write=True):
    return recorded_document(cfg, config_path, compute, write)[0]


def offline_rows(cfg, config_path):
    rows = recorded_rows(cfg, config_path)
    return {page: rows[movie] for page, movie in cfg['offlineVideo']['pageToVideo'].items()}


def gesture_pair(req, dirs, va, vb, contents):
    import gesture_metrics
    events = []
    for end in ('source', 'target'):
        path = Path(dirs[end]) / (req['state'] + '.capture.json')
        captured = L.load_evidence(path.read_text(encoding='utf-8')).get('evidence') or {}
        if (not isinstance(captured, dict) or captured.get('timeUnit', 'ms') != 'ms'
                or captured.get('clockOrigin', 'video-start') != 'video-start'):
            raise ValueError('INVALID_GESTURE_TIMELINE')
        events.append(captured.get('videoTimeline'))
    spec = req['stateSpec']
    steps = planned_steps(spec)
    if not steps or not any(events):
        return None
    if any(not side or len(side) != len(steps) for side in events):
        raise ValueError('GESTURE_TIMELINE_MISSING')
    return gesture_metrics.compare(gesture_metrics.samples(va, contents['source']),
                                   gesture_metrics.samples(vb, contents['target']), *events)


def run(cfg_path, write=True):
    """lib 入口：等价 CLI（main 的参数化形式）；写盘与 CLI 完全一致。
    四组分类指标脚本（metrics_*.py）经此入口调用实现计算复用与双写。
    """
    args_config = cfg_path
    cfg = L.load_config(args_config)
    version = scoring.version(cfg)
    # 与采集使用相同的目录解析规则。
    import live_capture_lib as CL
    paths = CL.RoundPaths(cfg, args_config)
    dirs = {'root': paths.out_root, 'metrics': paths.metrics,
            'source': paths.end_dir('source'), 'target': paths.end_dir('target')}
    os.makedirs(dirs['metrics'], exist_ok=True)
    tol = dict(TEMPORAL_DEFAULTS)
    tol.update(((cfg.get('thresholds') or {}).get('video') or {}))
    # 主体框回执路径（本轮 root 下两处既有位置都认）
    global GATE_PATHS
    GATE_PATHS = [os.path.join(paths.receipts, 'comparability-gate.json'),
                  os.path.join(dirs['root'], 'ends', 'receipts', 'comparability-gate.json')]
    boxes_cache = {}
    imported = None
    if cfg.get('handoffProtocol'):
        from handoff_evidence import current_gate
        imported = {r['state']: r for r in current_gate(cfg)['rows']}
    has_ffmpeg = bool(_find_bin('ffmpeg'))
    has_swift = bool(shutil.which('swift'))
    rows, notes = [], []
    requests = hook_videos(cfg, args_config)
    tmp = tempfile.mkdtemp(prefix='x2x-video-')
    states = {item['state']: item for item in cfg.get('stateMatrix') or []}
    for st in requests or L.states_of(cfg, args_config):
        va, vb = f'{dirs["source"]}/{st}.mp4', f'{dirs["target"]}/{st}.mp4'
        spec = requests[st]['stateSpec'] if requests else states.get(st, {})
        behavior = spec.get('behaviorClass')
        plan = planned_steps(spec)
        row = {'state': st}
        if imported is not None:
            entry = imported.get(st, {})
            if entry.get('verdict') != 'COMPARABLE':
                row['na'] = 'HANDOFF_NOT_COMPARABLE'
                row.update(scoring.evaluate(row, version, behavior, plan))
                rows.append(row)
                continue
            boxes_cache[st] = {end: [box[k] for k in ('x','y','w','h')]
                               for end in ('source', 'target')
                               if (box := (entry.get(end) or {}).get('ownBox'))}
        if requests:
            row['evidence'] = evidence(cfg, st)
        if not (os.path.exists(va) and os.path.exists(vb)):
            miss = [e for e, p in (('source', va), ('target', vb)) if not os.path.exists(p)]
            row['na'] = f'VIDEO_FREEZE_MISSING:{",".join(miss)}'
            notes.append(f'{st}: 视频冻结缺失（{",".join(miss)} 端）——'
                         '需 screenrecord 采集（瞬态类见 video-channel-transient-protocol）')
        elif not (has_ffmpeg or has_swift):
            row['na'] = 'FRAME_EXTRACTOR_UNAVAILABLE'
            notes.append('ffmpeg 与 swift 均不可用：视频帧抽取无法执行（preflight 检测项）')
        else:
            da, na_ = probe(va)
            db, nb_ = probe(vb)
            try:
                fa = extract_frames(va, f'{tmp}/{st}-a')
                fb = extract_frames(vb, f'{tmp}/{st}-b')
            except RuntimeError as exc:
                row['na'] = 'VIDEO_DECODE_FAILED'
                notes.append(f'{st}: 视频解码失败（{str(exc)[:160]}）——'
                             '沙箱硬件解码受限时请确认 ffmpeg 软解通道可用')
                row.update(scoring.evaluate(row, version, behavior, plan))
                rows.append(row)
                continue
            # Map the screenshot ROI into the recording's content rectangle.
            # Page states use the complete App Content, including app chrome.
            try:
                spaces = L.screenshot_spaces(cfg, st, dirs)
                contents = {'source': _video_content(va, fa, spaces['source']),
                            'target': _video_content(vb, fb, spaces['target'])}
                if (contents['source'] is None) != (contents['target'] is None):
                    raise ValueError('mixed video spaces')
                boxes = boxes_cache[st] if imported is not None else load_subject_boxes(st)
                box_a, box_b = boxes.get('source'), boxes.get('target')
                L.crop_video_frames(fa, contents['source'], box_a)
                L.crop_video_frames(fb, contents['target'], box_b)
            except (ValueError, OSError) as exc:
                row.update(na='VIDEO_CAPTURE_SPACE_MISMATCH', detail=str(exc))
                row.update(scoring.evaluate(row, version, behavior, plan))
                rows.append(row)
                continue
            # ffprobe 缺失时用抽帧数推时序规模（EXTRACT_FPS 抽帧口径）
            da = da if da else len(fa) / float(EXTRACT_FPS)
            db = db if db else len(fb) / float(EXTRACT_FPS)
            na_ = na_ if na_ else len(fa)
            nb_ = nb_ if nb_ else len(fb)
            # 事件锚（可选；在位即启用锚对齐与 Δt 指标）
            anc_a = load_anchors(dirs['source'], st)
            anc_b = load_anchors(dirs['target'], st)
            af_a, af_b = anchor_frame_indices(anc_a), anchor_frame_indices(anc_b)
            diffs_a_raw, diffs_b_raw = frame_diff_series(fa), frame_diff_series(fb)
            if min(len(fa), len(fb), na_, nb_) < 4:
                row['na'] = 'INSUFFICIENT_VIDEO_FRAMES'
                row.update(scoring.evaluate(row, version, behavior, plan))
                rows.append(row)
                continue
            # Pair original timeline indices, not positions in the filtered keyframe list.
            def indexed(frames, diffs, anchors, af):
                selected = set(keyframes(frames, diffs, anchors, af))
                return [(i, f) for i, f in enumerate(frames) if f in selected]
            ka = indexed(fa, diffs_a_raw, anc_a, af_a)
            kb = indexed(fb, diffs_b_raw, anc_b, af_b)
            # 锚对齐平移量：同 label 锚的帧索引差 af_b - af_a（b 轴平移到 a 轴；
            # 无同 label 锚 = 0 回退最近邻 ±maxShift）
            shared = set(af_a) & set(af_b)
            shift = int(round(np.mean([af_b[k] - af_a[k] for k in shared]))) if shared else 0
            scores = pair_ssim(ka, kb, shift=shift)
            diffs_a = [d for d in diffs_a_raw if d > 25]
            diffs_b = [d for d in diffs_b_raw if d > 25]
            # 瞬态窗口（energy curve，主体框口径 + READY 锚定）与时序组
            def _ready_idx(af):
                if not af:
                    return None
                return af.get('READY') if af.get('READY') is not None else max(af.values())
            ta = transient_window(diffs_a_raw, _ready_idx(af_a))
            tb = transient_window(diffs_b_raw, _ready_idx(af_b))
            row.update({
                'durationSec': {'source': da, 'target': db},
                'frameCount': {'source': na_, 'target': nb_},
                'durationRatio': round(min(da, db) / max(da, db), 5) if da and db else None,
                'frameCountRatio': round(min(na_, nb_) / max(na_, nb_), 5) if na_ and nb_ else None,
                'keyframeCount': {'a': len(ka), 'b': len(kb)},
                'keyframeSsimMean': round(float(np.mean(scores)), 5) if scores else None,
                'keyframeSsimMin': round(float(np.min(scores)), 5) if scores else None,
                'keyframePairs': len(scores),
                'sceneChangeParity': round(min(len(diffs_a), len(diffs_b))
                                           / max(len(diffs_a), len(diffs_b), 1), 5),
                'anchorAligned': bool(shared),
                'anchorShared': sorted(shared),
                'anchorShiftFrames': shift if shared else None,
                'transientCrop': {'source': box_a, 'target': box_b,
                                  'rectFormat': 'xywh', 'unit': 'px', 'frameContentBounds': contents,
                                  'coordinateSpace': 'app-content' if contents['source'] else 'raw-screen',
                                  'basis': 'comparability-gate ownBox（None=完整比较区域）'},
            })
            fps_a = round(na_ / da, 2) if da and na_ else None
            fps_b = round(nb_ / db, 2) if db and nb_ else None
            if (fps_a is not None and fps_a < 10.0) or (fps_b is not None and fps_b < 10.0):
                row['vfrLowFpsWarning'] = {
                    'sourceFps': fps_a, 'targetFps': fps_b, 'thresholdFps': 10.0,
                    'note': '检测到低等效帧率（VFR 静止降帧常见于 screenrecord 静止段），'
                            'frameCountRatio 与相邻帧运动时长可能受 VFR 采样密度影响，'
                            '不直接等同于应用掉帧或交互无响应',
                }
            if requests or imported is not None:
                if imported is not None:
                    row['evidence'] = evidence(cfg, st)
                try:
                    request = requests[st] if requests else dict(state=st, stateSpec=spec)
                    gesture = gesture_pair(request, dirs, va, vb, contents)
                except (ValueError, subprocess.SubprocessError, OSError) as exc:
                    row['na'] = 'GESTURE_VIDEO_INVALID: ' + str(exc)[:150]
                    gesture = None
                if gesture:
                    row['gestures'] = gesture
                    region = row['evidence']['titleRegion']
                    if region is not None:
                        import gesture_metrics
                        try:
                            gesture['titles'] = gesture_metrics.title_sequence(
                                gesture, dict(source=va, target=vb),
                                Path(dirs['metrics']) / 'gesture-frames' / st if write else Path(tmp) / 'ocr',
                                region, contents)
                        except (OSError, ValueError, RuntimeError, subprocess.SubprocessError) as exc:
                            gesture['titleNa'] = 'TITLE_OCR_UNAVAILABLE: ' + str(exc)[:150]
                    if not any(s[e]['motionMs'] or s[e]['changed'] for s in gesture['steps']
                               for e in ('source', 'target')):
                        row['na'] = 'NO_OBSERVABLE_GESTURE_EFFECT'
                    if behavior in scoring.TRANSITIONS:
                        # A persistent page change may touch only a small part of a mostly white screen.
                        union = sum(s['effect'] != 'NEITHER_CHANGED' for s in gesture['steps'])
                        if not union:
                            row['na'] = 'NO_OBSERVABLE_PAGE_CHANGE'
                        row['sceneChangeBasis'] = 'per-gesture-page-change-v1'
                        row['sceneChangeParity'] = round(gesture['bothChanged'] / max(1, union), 5)
                elif max(diffs_a_raw + diffs_b_raw, default=0) < .1 and not row.get('na'):
                    row['na'] = 'STATIC_VIDEO'
            if (requests or imported is not None) and behavior in scoring.TRANSITIONS:
                ta = tb = None
            if ta or tb:
                row['transient'] = {
                    'source': {'appearFrame': ta[0], 'disappearFrame': ta[1],
                               'durationSec': round(ta[2], 3) if ta and ta[2] is not None else None}
                    if ta else None,
                    'target': {'appearFrame': tb[0], 'disappearFrame': tb[1],
                               'durationSec': round(tb[2], 3) if tb and tb[2] is not None else None}
                    if tb else None,
                }
                if ta and tb and ta[2] is not None and tb[2] is not None:
                    row['transient']['deltaDurationSec'] = round(abs(ta[2] - tb[2]), 3)
                # Δt_appear：双端各自 appear 相对同 label 锚的秒差，再作差
                if shared and ta and tb:
                    aa = [af_a[k] for k in sorted(shared)]
                    ab = [af_b[k] for k in sorted(shared)]
                    rel = [(ta[0] - x) / float(EXTRACT_FPS) for x in aa]
                    rel_b = [(tb[0] - x) / float(EXTRACT_FPS) for x in ab]
                    row['transient']['anchorDeltaSec'] = round(
                        abs(float(np.mean(rel)) - float(np.mean(rel_b))), 3)
                row['transient']['verdict'] = _transient_verdict(ta, tb, tol)
            if not scores:
                row.setdefault('na', 'NO_ALIGNED_KEYFRAMES')
        row.update(scoring.evaluate(row, version, behavior, plan))
        rows.append(row)
        print(f'{st}: ' + json.dumps({k: v for k, v in row.items()
                                      if k != 'keyframeCount'}, ensure_ascii=False)[:220])
    shutil.rmtree(tmp, ignore_errors=True)
    keys = ['durationRatio', 'frameCountRatio', 'keyframeSsimMean', 'keyframeSsimMin',
            'sceneChangeParity', 'settledSsimMean', 'stepAgreement', 'videoComposite']
    summary = {k: L.mean_agg(rows, k) for k in keys}
    summary['stepCoverage'] = _step_totals(rows)
    trows = [r for r in rows if r.get('transient')]
    if trows:
        summary['transientVerdicts'] = {
            v: sum(1 for r in trows if r['transient'].get('verdict') == v)
            for v in ('TRANSIENT_PARITY', 'TRANSIENT_DURATION_MISMATCH',
                      'TRANSIENT_ONE_SIDED', 'TRANSIENT_UNCLOSED', 'NO_TRANSIENT')}
    summary['naNotes'] = notes
    summary['notScored'] = {r['state']: r['na'] for r in rows if r.get('na')}
    summary['channelNote'] = ('短视频通道与静态截图互补：时序行为（加载进度/滚动'
                              '动画/骨架过渡/瞬态生灭）只有视频可证；帧级像素口径与静态态一致。'
                              '时序组（transient/anchor）单独披露不进 videoComposite。'
                              '瞬态协议见 references/video-channel-transient-protocol.md')
    out = f'{dirs["metrics"]}/video-metrics.json'
    summary['scoringVersion'] = version
    summary['formula'] = scoring.FORMULAS[version]
    summary['weights'] = (scoring.LEGACY if version == scoring.V1 else
                          {'transition': scoring.STEP, 'clip': scoring.CLIP})
    doc = {'perState': rows, 'summary': summary, 'temporalTolerance': tol}
    if write:
        with open(out, 'w') as f:
            json.dump(doc, f, ensure_ascii=False, indent=1)
    print(json.dumps({k: v for k, v in summary.items() if k != 'naNotes'},
                     ensure_ascii=False))
    return doc


def _self_test():
    """纯函数自测：峰值组/变迁帧/瞬态窗口/锚对齐/时序判定（无设备依赖）。"""
    import tempfile as _tf
    # 构造合成帧序列（灰度图）：平稳 → 出现（变亮）→ 保持 → 消失（回基线）→ 平稳
    with _tf.TemporaryDirectory() as td:
        seq = [40] * 10 + [200] * 12 + [40] * 10
        paths = []
        for i, v in enumerate(seq):
            p = os.path.join(td, f'f{i:04d}.png')
            Image.new('L', (216, 480), v).save(p)
            paths.append(p)
        diffs = frame_diff_series(paths)
        # 峰值组：升穿处与回落处各一组
        groups = peak_groups(diffs)
        assert len(groups) == 2, groups
        # 瞬态窗口：出现在升穿后，消失在回落处；duration = 12 帧 / 4fps = 3.0s
        tw = transient_window(diffs)
        assert tw and tw[2] is not None, tw
        assert abs(tw[2] - 3.0) < 0.01, tw
        # READY 锚定：冷启动噪声组在 READY 前更早处 → appear 取 READY 前最后一组
        # （构造：帧 0-3 冷启动过渡 [40→80→40]，READY=8，渲染组 10，落回组 22）
        seq2 = [40, 80, 40, 40, 40, 40, 40, 40, 40, 40, 200, 200, 200, 200, 200, 200, 200, 200,
                200, 200, 200, 200, 40, 40, 40, 40, 40, 40, 40, 40]
        with _tf.TemporaryDirectory() as td2:
            p2 = []
            for i, v in enumerate(seq2):
                q = os.path.join(td2, f'f{i:04d}.png')
                Image.new('L', (216, 480), v).save(q)
                p2.append(q)
            d2 = frame_diff_series(p2)
            tw2 = transient_window(d2, ready_idx=8)
            assert tw2 and tw2[0] == 10 and tw2[1] == 22 and abs(tw2[2] - 3.0) < 0.01, tw2
        # 变迁帧：峰值组后的首个回落帧
        tf_idx = transition_frames(diffs, len(paths))
        assert len(tf_idx) == 2 and all(0 <= i < len(paths) for i in tf_idx), tf_idx
        # 锚对齐：源锚在帧 10、目标锚在帧 13（同 label）→ shift=-3
        anc = {'videoStartMs': 0, 'anchors': [{'label': 'INPUT', 'tsMs': 2500}]}
        af = anchor_frame_indices(anc)
        assert af == {'INPUT': 10}, af
        # 判定矩阵
        tol = dict(TEMPORAL_DEFAULTS)
        assert _transient_verdict(None, None, tol) == 'NO_TRANSIENT'
        assert _transient_verdict((1, 13, 3.0), None, tol) == 'TRANSIENT_ONE_SIDED'
        assert _transient_verdict((1, 13, 3.0), (2, 14, 3.1), tol) == 'TRANSIENT_PARITY'
        assert _transient_verdict((1, 13, 3.0), (2, 14, 4.5), tol) == 'TRANSIENT_DURATION_MISMATCH'
        assert _transient_verdict((1, None, None), (2, 14, 3.0), tol) == 'TRANSIENT_ONE_SIDED'
        assert _transient_verdict((1, None, None), (2, None, None), tol) == 'TRANSIENT_UNCLOSED'
        # keyframes：锚邻域并入
        kf = keyframes(paths, diffs, anc, af)
        assert any(9 <= paths.index(f) <= 11 for f in kf[:6]), '锚帧邻域未并入'
        # pair_ssim 平移配准：b 起录更早（af_b=10 > af_a=7）→ shift = af_b-af_a = +3，
        # 平移后 a[i] ↔ b[i+3] 逐对同名内容（首尾钳位帧同灰度不破配）
        ka_ = list(enumerate(paths[3:]))
        kb_ = list(enumerate(paths[:-3]))
        sc = pair_ssim(ka_, kb_, shift=3)
        assert sc and abs(min(sc) - 1.0) < 1e-6, sc[:3]
    print('SELF-TEST PASS（峰值组/瞬态窗口/变迁帧/锚对齐/时序判定/shift 配准）')


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument('--config', default=None)
    ap.add_argument('--self-test', action='store_true')
    args = ap.parse_args()
    if args.self_test:
        return _self_test()
    if not args.config:
        ap.error('--config is required (or use --self-test)')
    run(args.config)


if __name__ == '__main__':
    main()
