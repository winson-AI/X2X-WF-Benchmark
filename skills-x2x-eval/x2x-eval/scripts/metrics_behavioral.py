#!/usr/bin/env python3
"""[x2x-eval] 行为/交互类指标脚本（metrics_behavioral）。

聚合本类既有指标 + 候选指标：
  既有（按本轮证据复算）：
    - ui_scores.py 产物：eventUi / S_state / S_pixel_state 摘要（metrics/ui-scores.json）
    - video_metrics.py 产物：videoComposite 摘要（metrics/video-metrics.json）
  候选（本脚本计算，输入=双端录屏 + 交互实采清单）：
    - scrollTrajectory / motionEnergy  行剖面互相关轨迹 + 帧间能量曲线
    - dtwScroll / dtwMotion            双端归一化 DTW 距离 + 形状相似度
    - tapResponse                      tap→首帧变化延迟（手势时刻由录屏脚本注入日志提供）
    - stateGraph                       状态迁移图节点覆盖等价（实采状态集合 + 边界态覆盖）
    - replayDiff                       交互四图的差分回放（after_a/after_b/before_b 三步逐帧等价）
    - edgeParity                       状态迁移边等价率（由 replayDiff 汇总）
    - logcat / exceptionDiff           双端 logcat 画像（首帧、掉帧、异常计数）及目标端增量
    - uiTestMigration                  UI 测试迁移通过率（源端录制事件在目标端是否执行、结果是否等价）
    - startupTiming                    首帧显示耗时双端对比
    - frameTimingParity               帧耗时双端对比（逐帧分位数比 + 超时掉帧数增量；参考项）
    - videoInteraction                 交互录屏双端画像（能量曲线 DTW / 首末变化时刻差 /
                                       卡顿增量 / 内容位移比；录屏缺失记空，参考项）
    - interactiveElements              交互元素实现率 / 交互区位置相似度 / 可用率（双端布局树的可点击节点；
                                      目标端树无可点击标记时 N/A，可用交互元素回执回补后再评）
  逐交互状态指标落 candidates.perState
  （replayDiff / sourceLogcat / targetLogcat / exceptionDiff / uiTestMigration / startupTiming
  / frameTimingParity / videoInteraction / interactiveElements）。

输出：metrics/behavioral.json（schema category-metrics-v2：
  {category, uiScores, videoMetrics, existing: {...},
   candidates: {perState, summary, method, naReasons, stateGraph, recording}}）。
  summary.statesWith 给出各均值有数值的状态数；naReasons 披露逐状态 N/A 的原因构成。

用法：
  python3 metrics_behavioral.py --config <cfg>                                    # 仅聚合既有+stateGraph
  python3 metrics_behavioral.py --config <cfg> --video-a <mp4> --video-b <mp4> \
      [--video-label <fixture>] [--gesture-times "3.0,5.0"]                      # + 录屏轨迹/延迟
  python3 metrics_behavioral.py --self-test
"""
import argparse
import glob
import json
import os
import sys
import time

SCRIPT_DIR = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, SCRIPT_DIR)
import ext_metrics_lib as X        # noqa: E402
import live_capture_lib as CL      # noqa: E402

CATEGORY = 'behavioral'

# 汇总键：(汇总键, 行内键[, 子键])。均值只计该键有数值的状态，N/A 不计入、也不按 0 计。
SUMMARY_KEYS = (X.REPLAY_KEYS + X.LOGCAT_KEYS + X.MIGRATION_KEYS + X.STARTUP_KEYS
                + X.FRAME_KEYS + X.VIDEO_KEYS + X.INTERACTIVE_KEYS)


def _interaction_row(state, events_by_state, gestures_by_state, root, ends):
    """Only ordered event names establish event coverage. Keep tap evidence separately."""
    events, outcomes = {}, {}
    for end in ('source', 'target'):
        seq = events_by_state[end].get(state)
        # An older tap receipt reports only whether anything fired. It carries
        # no event names and must never become a false zero or a synthetic tap.
        events[end] = seq if isinstance(seq, list) and all(
            isinstance(name, str) and name.strip() for name in seq) else None
        outcomes[end] = gestures_by_state[end].get(state) or None
    row = X.behavioral_metrics(state, events['source'], root, ends,
                               target_events=events['target'],
                               element_outcomes=outcomes if any(outcomes.values()) else None)
    unknown = [end for end, names in events.items() if names is None]
    if unknown:
        row.update(uiTestMigration=None, uiTestMigrationNA='EVENT_NAMES_UNAVAILABLE(' + ','.join(unknown) + ')')
    return dict(row, state=state, eventsTriggered=events)


def _recording(args):
    import tempfile
    import eval_lib as L
    import video_metrics as VM

    # Isolate each extraction, including replays of a shorter recording.
    with tempfile.TemporaryDirectory(prefix='ext-video-') as work:
        frames, boxes = {}, {}
        for end, movie in (('source', args.video_a), ('target', args.video_b)):
            seq = VM.extract_frames(movie, os.path.join(work, end), fps=X.VIDEO_FPS)
            try:
                boxes[end] = L.prepare_video_frames(movie, seq)
            except (OSError, ValueError) as exc:
                return dict(na='VIDEO_CAPTURE_SPACE_MISMATCH', end=end, detail=str(exc))
            frames[end] = seq
        if (boxes['source'] is None) != (boxes['target'] is None):
            return dict(na='VIDEO_CAPTURE_SPACE_MISMATCH')
        comp = X.trajectory_compare(args.video_a, args.video_b, frames['source'], frames['target'])
    gesture_times = [float(t) for t in (args.gesture_times or '').split(',') if t.strip()]
    comp['tapResponse'] = X.tap_response(comp['motionEnergyA'], X.VIDEO_FPS, gesture_times)
    comp['tapResponseTarget'] = X.tap_response(comp['motionEnergyB'], X.VIDEO_FPS, gesture_times)
    evidence = dict(videoA=args.video_a, videoB=args.video_b, videoASha=X.sha16(args.video_a),
                    videoBSha=X.sha16(args.video_b), gestureTimes=gesture_times)
    if boxes['source']:
        evidence.update(frameContentBounds=boxes, rectFormat='xywh', unit='px')
    return dict(comp, label=args.video_label or 'unlabeled', evidence=evidence)


def run(cfg_path, args):
    cfg = CL.load_json(cfg_path) or {}
    pt = CL.RoundPaths(cfg, cfg_path)
    states_filter = set(x.strip() for x in (getattr(args, 'states', '') or '').split(',') if x.strip())

    import ui_scores
    ui, vm, _ = ui_scores.compute(cfg_path)
    # Independently recorded clips have no handoff or hook. Recheck their current files.
    if not vm and not cfg.get('handoffProtocol') and os.path.isfile(os.path.join(pt.metrics, 'video-metrics.json')):
        import video_metrics
        vm = video_metrics.run(cfg_path, write=False)

    def _sm(d, *keys):
        s = d.get('summary') or {}
        return {k: s.get(k) for k in keys}

    existing = {
        'sources': ['ui_scores.py 本轮计分', 'video_metrics.py 本轮录屏指标，未采集时 N/A'],
        'eventInteraction': dict(_sm(ui, 'S_state_mean', 'S_pixel_state', 'scored', 'na'),
                                 dynamicScenarios=ui['summary']['denominator']['dynamicScenarios']),
        'video': _sm(vm, 'videoComposite', 'stepCoverage') if vm
        else {'na': 'VIDEO_METRICS_MISSING（本轮视频通道未采集）'},
    }

    candidates = {}

    # 逐交互状态：交互四图差分回放 + 双端 logcat 画像（事件清单取源端实采清单）
    interaction_root = os.path.join(pt.root, 'interaction')
    # Handoff snapshots have verified per-state evidence and no live capture manifests.
    optional = {} if cfg.get('handoffProtocol') else None
    events_by_state, gestures_by_state = {}, {}
    for end in ('source', 'target'):
        m = CL.load_json(os.path.join(interaction_root, 'capture-manifest-%s.json' % end), optional) or {}
        events_by_state[end] = {str(r.get('fixtureId')): r.get('eventsTriggered')
                                for r in m.get('rows') or [] if r.get('fixtureId')}
        # 逐元素点击取证（tap 模式）：每元素自己的事件回执 / after 截图像素变化
        gestures_by_state[end] = {str(r.get('fixtureId')): [
            g for g in (r.get('gestures') or []) if isinstance(g, dict) and g.get('index') is not None]
            for r in m.get('rows') or [] if r.get('fixtureId')}
    rows = []
    for d in sorted(glob.glob(os.path.join(interaction_root, '*'))):
        st = os.path.basename(d)
        if not os.path.isdir(d) or (states_filter and st not in states_filter):
            continue
        rows.append(_interaction_row(st, events_by_state, gestures_by_state, interaction_root,
                                     {end: pt.end_dir(end) for end in ('source', 'target')}))
    # 可比性门禁：不可比的状态（含 #after 不可比）不评分、不进均值，保留在逐状态行里并披露根因
    # 低内容交互组件（声明于 liveCapture.interaction.lowContentFixtures 且有逐元素取证）：
    # 静态配对不可比时保留交互元素指标——它来自独立验证通道（逐元素点击取证），不冒充静态可比
    _low = ((cfg.get('liveCapture') or {}).get('interaction') or {}).get('lowContentFixtures') or []
    _preserve = {st: ['interactiveElements', 'interactiveElementsNA']
                 for st in _low if any(g.get('index') is not None
                                       for g in (gestures_by_state['source'].get(st) or [])
                                       + (gestures_by_state['target'].get(st) or []))}
    comparability = X.apply_comparability(rows, os.path.join(pt.receipts, 'comparability-gate.json'), cfg=cfg,
                                          include_after=True, preserve=_preserve)
    candidates['comparability'] = comparability
    # 按键均值：平铺进 summary；statesWith 给出各键有数值的状态数（N/A 不计入均值）
    keyed = X.summarize_keys(rows, SUMMARY_KEYS)
    candidates['perState'] = rows
    candidates['summary'] = dict(keyed['mean'], statesWith=keyed['statesWith'],
                                 edgeParity=X.guard_value(X.edge_parity, rows),
                                 testMigration=X.guard_value(X.test_migration_summary, rows),
                                 startupTiming=X.guard_value(X.startup_timing_summary, rows))
    candidates['naReasons'] = X.na_reason_counts(rows)
    candidates['method'] = (
        'replayDiff=交互四图逐步比较：after_a 对 after_b 的 MAE/SSIM，'
        '以及相对各自 before 的变化是否一致；'
        'edgeParity=三步全部等价的状态占比（SSIM≥0.95）；'
        'logcat=首帧 Displayed 耗时、Skipped frames、FATAL/ANR、监控异常计数；'
        'exceptionDiff=目标端各异常计数相对源端的增量；'
        'uiTestMigration=源端录制的交互事件在目标端触发清单中出现的比例（执行率），'
        '及其结果等价的比例（通过率，与迁移边等价同口径）；事件按名称识别，未采集落点元素；'
        'startupTiming=各状态日志首条 Displayed 的耗时双端对比，含宿主启动方式差异，仅作参考；'
        'interactiveElements=树中标记可点击的节点一对一配对：源端交互元素在目标端有对应物的比例（实现率）、'
        '成对元素的位置相似度；目标端树无可点击标记时 N/A（可由交互元素回执回补），'
        '可用率需逐元素交互验证，缺证据时为空')

    # stateGraph：状态迁移图节点覆盖（双端实采清单 + mock-set 边界态）
    caps = {}
    for end in ('source', 'target'):
        caps[end] = CL.load_json(os.path.join(pt.end_dir(end), 'capture-manifest.json'), optional)
    mock_manifest = CL.load_json(os.path.join(pt.mock_set, 'manifest.json'), optional) or {}
    candidates['stateGraph'] = X.state_graph(caps, mock_manifest)

    # 录屏轨迹 / tap 延迟
    if args.video_a and args.video_b and os.path.exists(args.video_a) \
            and os.path.exists(args.video_b):
        candidates['recording'] = _recording(args)
    else:
        candidates['recording'] = {'na': 'VIDEO_INPUT_MISSING（--video-a/--video-b；'
                                         '录屏采集后回填）'}

    out = {
        'schema': 'category-metrics-v2',
        'category': CATEGORY,
        'generatedAt': time.strftime('%Y-%m-%dT%H:%M:%S'),
        'note': '准备态候选指标（不进报告 KPI 面板，组合待确认）；'
                'uiScores/videoMetrics=既有产物全文（分类优先读取契约；视频未采集时 videoMetrics 为空对象走兜底）',
        'uiScores': ui,
        'videoMetrics': vm,
        'existing': existing,
        'candidates': candidates,
    }
    os.makedirs(pt.metrics, exist_ok=True)
    out_path = os.path.join(pt.metrics, 'behavioral.json')
    with open(out_path, 'w', encoding='utf-8') as stream:
        json.dump(out, stream, ensure_ascii=False, indent=1)
    print(json.dumps({'out': out_path, 'category': CATEGORY,
                      'stateGraphJaccard': candidates['stateGraph'].get('stateSetJaccard'),
                      'recording': 'computed' if args.video_a else 'N/A(video-missing)'},
                     ensure_ascii=False))
    return out


def _self_test():
    import glob as _glob
    import tempfile
    import numpy as np
    from PIL import Image
    tmp = tempfile.mkdtemp(prefix='metrics-behavioral-selftest-')
    rng = np.random.default_rng(11)

    # DTW：同形状 ≈0 < 反向
    
    t1 = [0, 1, 2, 3, 4, 5]
    assert X._dtw(X._norm_series(t1), X._norm_series(t1)) < 1e-6
    assert X._dtw(X._norm_series(t1), X._norm_series(list(reversed(t1)))) > 1.0
    # 轨迹：带垂直结构内容的滚动可恢复
    fd = os.path.join(tmp, 'frames')
    os.makedirs(fd)
    base = (np.sin(np.linspace(0, 8 * np.pi, 240))[:, None] * 60 + 128
            + rng.random((240, 108)) * 8).astype(np.float32)
    for i in range(4):
        Image.fromarray(np.roll(base, i * 10, axis=0).astype(np.uint8)).save(
            os.path.join(fd, 'f%04d.png' % i))
    e, t = X.scroll_trajectory(sorted(_glob.glob(os.path.join(fd, 'f*.png'))))
    assert abs(t[-1] - 30) <= 12, t
    # tapResponse：已知能量曲线（手势帧后下一帧起峰）→ 延迟 2/8=0.25s
    energies = [0.0] * 9 + [8.0, 9.0, 0.0]
    r = X.tap_response(energies, fps=8, gesture_times=[1.0])
    assert r['perGesture'][0]['responseSec'] == 0.25, r
    # stateGraph：源 3 态 / 目标 2 态（缺 1 个边界态）→ jaccard 2/3、边界缺失在列
    cap_s = {'rows': [{'fixtureId': 'a'}, {'fixtureId': 'b'}, {'fixtureId': 'x-empty'}]}
    cap_t = {'rows': [{'fixtureId': 'a'}, {'fixtureId': 'b'}]}
    mm = {'fixtures': [{'id': 'x-empty', 'kind': 'empty'}]}
    g = X.state_graph({'source': cap_s, 'target': cap_t}, mm)
    assert g['stateSetJaccard'] == round(2 / 3, 4) and g['boundaryMissingInTarget'] == ['x-empty'], g
    # 双端同帧的交互四图 → 三步全等价；缺事件 → N/A；汇总只计有值状态
    d = os.path.join(tmp, 'card-demo')
    os.makedirs(d)
    for end in ('source', 'target'):
        for name in ('before_a', 'after_a', 'before_b', 'after_b'):
            Image.fromarray(np.full((60, 40), 200, dtype=np.uint8)).convert('RGB').save(
                os.path.join(d, '%s-%s.png' % (end, name)))
    row = X.behavioral_metrics('card-demo', ['tap'], tmp, {'source': tmp, 'target': tmp})
    assert row['replayDiffNA'] is None and row['replayDiff']['stepParity'] == 1.0, row
    na_row = X.behavioral_metrics('card-demo', None, tmp, None)
    assert na_row['replayDiffNA'] == 'NO_EVENTS_TRIGGERED', na_row
    sm = X.summarize_keys([row, na_row], SUMMARY_KEYS)
    assert sm['mean']['replayStepParityMean'] == 1.0 and sm['statesWith']['replayStepParityMean'] == 1, sm
    # 迁移边聚合：每状态一条边（行需含 state）；同帧 → 等价；异常聚合原语记 N/A 而不上抛
    ep = X.guard_value(X.edge_parity, [dict(row, state='card-demo')])
    assert ep['edges'] == 1 and ep['equivalent'] == 1, ep
    assert X.guard_value(X.edge_parity, [{'state': 's', 'replayDiff': {'steps': None}}])['na'].startswith('METRIC_ERROR')
    # UI 测试迁移：源端 2 个事件、目标端触发同名 2 个且四图等价 → 执行率/通过率 1；缺一个 → 执行率 0.5
    tm = X.ui_test_migration(['tap', 'tap'], ['tap', 'tap'], row['replayDiff'])[0]
    assert tm['executionRate'] == 1.0 and tm['passRate'] == 1.0, tm
    tm2 = X.ui_test_migration(['tap', 'tap'], ['tap'], row['replayDiff'])[0]
    assert tm2['executionRate'] == 0.5 and tm2['passRate'] == 0.5, tm2
    assert X.ui_test_migration(None, ['tap'], None)[1] == 'NO_EVENTS_RECORDED_ON_SOURCE'
    assert X.ui_test_migration(['tap'], ['tap'], None)[0]['passNA'] == 'INTERACTION_EVIDENCE_MISSING'
    ts = X.test_migration_summary([{'uiTestMigration': tm}, {'uiTestMigration': tm2}])
    assert ts['events'] == 4 and ts['executionRate'] == 0.75 and ts['passRate'] == 0.75, ts
    # 首帧显示耗时：仅一端有 Displayed → N/A；双端都有 → 比值与较慢端
    pa, pb = {'firstDisplayMs': 1000, 'displayed': [{'activity': 'A'}]}, {'firstDisplayMs': 2000}
    st = X.startup_timing_parity(pa, pb)[0]
    assert st['ratio'] == 2.0 and st['slowerEnd'] == 'target', st
    assert X.startup_timing_parity(pa, {'firstDisplayMs': None})[1] == 'FIRST_DISPLAY_MISSING_ONE_END'
    assert X.startup_timing_summary([{'startupTiming': st}])['targetMedianMs'] == 2000
    # 帧耗时：没有逐帧数据时分位数为空、掉帧计数有值；有 framestats 数据块时算出分位数并做双端对比
    log = os.path.join(tmp, 'fx.log')     # 状态名 fx：下面的聚合入口也读这个文件
    open(log, 'w').write('12-12 20:00:00.000  100  200 I OpenGLRenderer: Davey! duration=1284ms; Flags=1\n'
                         '12-12 20:00:01.000  100  200 I OpenGLRenderer: Davey! duration=760ms; Flags=1\n')
    ft, na = X.frame_timing(log)
    assert na is None and ft['slowFramesOver700ms'] == 2 and ft['slowestFrameMs'] == 1284, ft
    assert ft['framePercentiles'] is None and ft['framePercentilesNA'].startswith('FRAME_STATS_MISSING'), ft
    # 表头后面多两列（不同系统版本列数不同），列位置按表头定位
    hdr = ','.join(['Flags', 'IntendedVsync', 'Vsync', 'OldestInputEvent', 'NewestInputEvent', 'HandleInputStart',
                    'AnimationStart', 'PerformTraversalsStart', 'DrawStart', 'SyncQueued', 'SyncStart',
                    'IssueDrawCommandsStart', 'SwapBuffers', 'FrameCompleted', 'DequeueBufferDuration', 'GpuCompleted'])
    rows = ''.join(','.join(['0', str(t), str(t)] + ['0'] * 10 + [str(t + d * 1000000), '0', '0']) + '\n'
                   for t, d in ((1000000, 16), (2000000, 17), (3000000, 33), (4000000, 50)))
    open(log, 'w').write('---PROFILEDATA---\n' + hdr + '\n' + rows + '---PROFILEDATA---\n')
    ft2, na = X.frame_timing(log)
    assert ft2['framePercentiles'] == {'frames': 4, 'p50Ms': 17.0, 'p90Ms': 50.0, 'p95Ms': 50.0, 'p99Ms': 50.0}, ft2
    fp, na = X.frame_timing_parity(ft, ft2)
    assert na is None and fp['p95Ratio'] is None and fp['p95RatioNA'].startswith('FRAME_STATS_MISSING'), fp
    assert X.frame_timing_parity(ft2, ft2)[0]['p95Ratio'] == 1.0 and fp['slowFrameExcessInTarget'] == -2, fp
    full = X.behavioral_metrics('fx', None, tmp, {'source': tmp, 'target': tmp})
    assert full['frameTimingParity']['slowFrameExcessInTarget'] == 0 and full['frameTimingParityNA'] is None, full
    # 交互元素：目标端树无可点击标记 → N/A（不按 0 计）；目标端只回补出 1 个 → 实现率 0.5
    src = _ie_dom([(0.1, 0.2, 'A'), (0.5, 0.2, 'B')], [True, True])
    ie, na = X.interactive_elements_parity(src, _ie_dom([(0.1, 0.2, 'A'), (0.5, 0.2, 'B')], [False, False]))
    assert ie is None and na.startswith('TARGET_INTERACTIVITY_UNKNOWN'), (ie, na)
    ie, na = X.interactive_elements_parity(src, _ie_dom([(0.1, 0.2, 'A'), (0.5, 0.2, 'B')], [True, False]))
    assert na is None and ie['implementationRate'] == 0.5 and ie['positionSimMean'] == 1.0, ie
    assert ie['usableRate'] is None and ie['usableNA'], ie
    for end in ('source', 'target'):
        with open(os.path.join(tmp, 'card-demo.dom.json'), 'w') as f:
            json.dump(_ie_dom([(0.1, 0.2, 'A')], [True]), f)
    full = X.behavioral_metrics('card-demo', ['tap'], tmp, {'source': tmp, 'target': tmp})
    assert full['interactiveElements']['implementationRate'] == 1.0, full
    print('METRICS-BEHAVIORAL SELF-TEST PASS')



def _ie_dom(items, clickable):
    """自测用最小布局树：items=[(x, y, text)]，clickable 逐节点给出。"""
    return {'viewport': [1080, 2400], 'nodes': [
        {'id': 'n%d' % i, 'role': 'text', 'text': t, 'bounds': [x, y, 0.2, 0.05], 'depth': 1,
         'clickable': c, 'leaf': True} for i, ((x, y, t), c) in enumerate(zip(items, clickable))]}


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument('--config')
    ap.add_argument('--video-a', default=None)
    ap.add_argument('--video-b', default=None)
    ap.add_argument('--video-label', default=None)
    ap.add_argument('--states', default='', help='仅计算这些交互状态（逗号分隔）')
    ap.add_argument('--gesture-times', default=None,
                    help='逗号分隔手势时刻（秒，相对录屏起点；来自录屏脚本注入日志）')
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
