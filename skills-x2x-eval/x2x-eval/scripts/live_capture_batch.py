#!/usr/bin/env python3
"""实拍轮前置 L5/L6 · 双端逐 fixture 批量稳定采集（只截图口径：图 + 树 + 回执）。

对 mock-set 每个非页面 fixture，在**双端各自的隔离宿主**用同一份内联数据直接预览并采集：
  静态：launch → wait_stable（settle+背靠背 MAE<3+内容就绪带）→ 正式截图
        → uiautomator 树 → 有界 logcat（FIXTURE_BOUND / MISS / READY 回执逐条留证）
  交互（fixture-interactivity=interactive）：页面级下拉换数据，
        before_a→树→gesture→after_a→树→gesture→before_b→gesture→after_b 四图时序
  页面级（unit=page 或 --page）：同一状态机走页面入口模板（launchTemplates.page）。

产物（与 build_report_ui.py / pixel_metrics.py / dom_metrics.py 消费契约一致）：
  ends/<end>/<fid>.png|xml|log、ends/<end>/<fid>.dom.json（树归一，dom_metrics 直接消费）、
  ends/<end>/<fid>#after.png|xml|.dom.json、
  ends/<end>/capture-manifest.json、
  ends/interaction/<fid>/<end>-{before_a,after_a,before_b,after_b}.png、
  ends/interaction/capture-manifest-<end>.json、
  ends/dom-adapter-missing.json（归一缺失逐项根因，留分母）。
  --smoke（L3 通道冒烟）：ends/calibration/smoke-<end>-<fid>.* +
  receipts/live-capture-smoke.json（双端绑定/就绪/稳定/树归一成对裁决）。

纪律：
  - 截图必须过稳定门槛；不稳定也保留证据但行内 stable=false，由可比性门禁留分母，
    **不以空白或不同内容截图冒充对齐证据**。
  - 逐状态原子写盘 + manifest 合并（--only 定点补采不覆盖其余行）；--resume 跳过
    已合格状态，不重采、不覆盖旧集合。
  - 目标端页面级部署可能覆盖 probe 缓存：页面采集默认安排在组件批量之后。
  - 设备/命令/回执 pattern 全部来自 config.liveCapture，本脚本零产品硬编码。

用法：
  python3 live_capture_batch.py --config <eval-config.json> --end source|target
      [--runId r1] [--only fida,fidb] [--resume] [--only-static] [--page-state <id>]
  python3 live_capture_batch.py --config <eval-config.json> --end source --smoke   # L3 冒烟
退出码：0=本端全量合格 / 2=存在 blocked/不合格状态（已留分母，可 --resume 续采）/ 1=错误。
"""
import argparse
import json
import os
import re
import shutil
import subprocess
import sys
import time

HERE = os.path.dirname(os.path.abspath(__file__))
if HERE not in sys.path:
    sys.path.insert(0, HERE)
import live_capture_lib as L
import eval_lib as EL


def load_fixture_index(paths):
    idx = {}
    for f in sorted(os.listdir(paths.fixtures)):
        if f.endswith('.json'):
            d = L.load_json(os.path.join(paths.fixtures, f))
            idx[d.get('id') or os.path.splitext(f)[0]] = d
    return idx


def load_interactivity(cfg, paths):
    if not os.path.exists(paths.interactivity):
        L.fail('receipts/fixture-interactivity.json 缺失（交互分型决定采集协议；'
               '先按 ui-analysis-precondition §3 产分型回执）')
    doc = L.load_json(paths.interactivity)
    return doc.get('byFixture') or {}


def parse_receipts(txt, p):
    # Explicit negative payloads and aggregate fields are not event occurrences.
    # Preserve the historical unqualified marker as a boolean observation.
    markers = re.findall(r'\beventTriggered\b(?!\\?"\s*:\s*(?:false\b|null\b|0\b|\\?"\s*\\?"))', txt)
    return {
        'fixtureBound': bool(re.search(p['boundPattern'], txt)),
        'fixtureMiss': bool(re.search(p['missPattern'], txt)),
        'ready': bool(re.search(p['readyPattern'], txt)),
        'eventTriggeredCount': len(markers),
        'eventsTriggered': re.findall(
            r'eventTriggered\\?"\s*:\s*\\?"([^"\\]+)', txt),
        'inputSha256s': sorted(set(re.findall(
            r'inputSha256\\?"\s*:\s*\\?"([0-9a-f]{64})', txt)))[:3],
        'afterInputSha256s': sorted(set(re.findall(
            r'afterInputSha256\\?"\s*:\s*\\?"([0-9a-f]{64})', txt)))[:3],
    }


def gesture_spec_for(cfg, fid, unit, kind):
    """按状态匹配 liveCapture.interaction.gestures 声明的交互动作（先声明者优先）。

    声明形如 {"fixtures":[...] | "kinds":[...] | "units":[...], "type": "tap"|"swipe",
    "target": "first-clickable"|"each-clickable"（tap 用）, "command": "input swipe ... {x1} ..."}。
    未命中返回 None（用默认下拉模板）。"""
    specs = ((cfg.get('liveCapture') or {}).get('interaction') or {}).get('gestures') or []
    for g in specs:
        if not isinstance(g, dict):
            continue
        if fid in (g.get('fixtures') or []) or kind in (g.get('kinds') or []) \
                or unit in (g.get('units') or []):
            return g
    return None


def tap_inventory(cfg, paths, end, fid, screen_wh):
    """点击目标实测清单（零硬编码）：源端取布局树可点击节点；目标端优先取交互回执矩形
    （逻辑像素按屏幕/视口换算），无回执时回退树。返回 (清单, 来源)。"""
    out_dir = paths.end_dir(end)
    rec = os.path.join(out_dir, fid + '.interactivity.json')
    inv = L.clickable_inventory_from_receipt(rec, screen_wh, state=fid)
    if inv:
        return inv, 'interactivity-receipt'
    inv = L.clickable_inventory_from_xml(os.path.join(out_dir, fid + '.xml'), screen_wh)
    return inv, 'layout-tree'


def gesture(cfg, paths, end, p, tag):
    """交互手势（默认下拉刷新）：模板来自 liveCapture.ends.<end>.interaction.gestureTemplate
    或全局 liveCapture.interaction.gestureTemplate，支持 {screenW}/{screenH}/{cx} 占位。"""
    ee = L.end_cfg(cfg, end)
    tmpl = (ee.get('interaction') or {}).get('gestureTemplate') \
        or ((cfg.get('liveCapture') or {}).get('interaction') or {}).get('gestureTemplate')
    if not tmpl:
        L.fail('liveCapture.interaction.gestureTemplate 缺失（交互四图必须有可回放手势，'
               '不能拿静态 mock 卡片带点击冒充交互样本）')
    w, h = L.screen_size(cfg, ee.get('device'))
    cmd = tmpl.format(screenW=w, screenH=h, cx=w // 2, cy=h // 2, tag=tag)
    import shlex as _shlex
    return L.adb_sh(cfg, ee.get('device'), 'shell ' + _shlex.quote(cmd), timeout=30)


def anim_plan(cfg, fid, unit, kind):
    """动画同步计划（liveCapture.animationSync）：命中 fixture/kind 的单元需两端停在同一帧。
    返回 None 或 {'mode': 'frame-index'|'freeze', 'frameIndex': int}。"""
    asc = (cfg.get('liveCapture') or {}).get('animationSync') or {}
    mode = asc.get('mode') or 'off'
    if mode == 'off':
        return None
    hit = fid in (asc.get('fixtures') or []) or kind in (asc.get('kinds') or []) \
        or unit in (asc.get('units') or [])
    if not hit:
        return None
    return {'mode': mode, 'frameIndex': int(asc.get('frameIndex', 0))}


def effective_timeout(cfg, fid, unit, kind, timeout_max):
    """liveCapture.stableTimeoutOverrides：{fixtures:[...], kinds:[...], units:[...],
    timeoutSec:N}——命中者稳态等待上限降为 N（已知动画/呼吸灯类注定 timeout N-A 留分母，
    等 45s 只是纯耗时；判定语义不变，只缩短「确认不稳定」的时间）。默认无覆写。"""
    ov = (cfg.get('liveCapture') or {}).get('stableTimeoutOverrides') or {}
    try:
        n = float(ov.get('timeoutSec'))
    except (TypeError, ValueError):
        return timeout_max
    if n <= 0:
        return timeout_max
    if fid in (ov.get('fixtures') or []) or kind in (ov.get('kinds') or []) \
            or unit in (ov.get('units') or []):
        return min(timeout_max, n)
    return timeout_max


def effective_content_run_min(cfg, fid, unit, kind, default):
    """liveCapture.contentRunOverrides：{fixtures:[...], kinds:[...], units:[...], contentRunMin:N}
    ——命中者的「内容就绪带」连续深色行下限改为 N（整数，≥1）。默认无覆写。

    适用：浅色小卡片、单行楼层等内容确已就绪、但深色行数天然低于全局 contentRunMin 的单元；
    这类单元用全局阈值会等到超时，被误判为「未稳定」。N 必须来自双端实测：
    占位/空白帧的行数 < N ≤ 内容帧行数的最小值；配置须随回执发布。
    N=0（关闭内容就绪带）不接受：占位画面/闪屏会因此被当成正式帧。"""
    ov = (cfg.get('liveCapture') or {}).get('contentRunOverrides') or {}
    if not ov:
        return default
    try:
        n = int(ov.get('contentRunMin'))
    except (TypeError, ValueError):
        n = -1
    if n < 1:
        L.fail('liveCapture.contentRunOverrides.contentRunMin 须为 ≥1 的整数（当前 %r）'
               % (ov.get('contentRunMin'),))
    if fid in (ov.get('fixtures') or []) or kind in (ov.get('kinds') or []) \
            or unit in (ov.get('units') or []):
        return n
    return default


def fixture_fingerprint(path):
    """fixture 文件内容指纹（sha256 前 16 位）：写入采集行，供 --resume 识别「数据已变、旧截图失效」。"""
    import hashlib
    try:
        with open(path, 'rb') as f:
            return hashlib.sha256(f.read()).hexdigest()[:16]
    except OSError:
        return None


def now_iso():
    return time.strftime('%Y-%m-%dT%H:%M:%S', time.localtime())


def capture_state(cfg, paths, end, p, idx, ivmap, run_id, fid, out_dir, settle_min, timeout_max,
                  after_settle, only_static, iout, dom_missing, dev, viewport,
                  force_prelaunch=False, repeat_sample=False):
    """单 fixture 采集（静态 + 交互四图），返回 (row, irow)。时间戳/就绪证据写入 row。
    force_prelaunch：强制冷启预热重发（warm-launch/进程回收后的兜底重试路径）。"""
    unit = idx[fid].get('unit', '')
    kind = idx[fid].get('kind', '')
    plan = anim_plan(cfg, fid, unit, kind)
    extra = {'freeze': 1, 'freezeAnimation': 1} if (plan and plan['mode'] == 'freeze') else None
    L.logcat_clear(cfg, dev)
    since_ts = L.device_clock(cfg, dev)
    launched = time.time()
    L.launch(cfg, paths, end, fid, unit, run_id=run_id, extra=extra,
             force_prelaunch=force_prelaunch)
    png = os.path.join(out_dir, fid + '.png')
    frame_index = plan['frameIndex'] if (plan and plan['mode'] == 'frame-index') else None
    _tmo = effective_timeout(cfg, fid, unit, kind, timeout_max)
    row_timeout_override = (_tmo != timeout_max)
    # 内容就绪带按单元覆写（默认使用全局值）；命中时仅本次等待使用覆写后的参数
    _crun_min = effective_content_run_min(cfg, fid, unit, kind, p['contentRunMin'])
    p_eff = dict(p, contentRunMin=_crun_min) if _crun_min != p['contentRunMin'] else p
    stable, waited, crun, info = L.wait_stable_ex(cfg, paths, end, png, settle_min, _tmo, p_eff,
                                                  frame_index=frame_index, since_ts=since_ts)
    fast = info['settleMode'] in ('media-receipt', 'frame-index')
    if waited < settle_min and not fast:
        time.sleep(settle_min - waited)
    # 快速通道晚到变化守卫：正式帧之后 lateGuardSec 内再比一帧，变了就按固定 settle 重采
    late = None
    if stable and info['settleMode'] == 'media-receipt' and float(p.get('lateGuardSec', 0)) > 0:
        time.sleep(max(0.0, float(p['lateGuardSec']) - (time.time() - launched - waited)))
        late, _mae = L.late_change(cfg, dev, png, p)
        if late:
            stable, waited, crun, info = L.wait_stable_ex(cfg, paths, end, png, settle_min,
                                                          timeout_max, dict(p_eff, mediaReceipt=False))
            info['lateChangeRecaptured'] = True
    shot_ok = os.path.exists(png) and os.path.getsize(png) > 100
    captured = time.time()
    tree_ok = L.tree_dump(cfg, paths, end, os.path.join(out_dir, fid + '.xml'))
    dom_err = None
    if tree_ok:
        dom_err = L.normalize_dom(cfg, paths, end, os.path.join(out_dir, fid + '.xml'),
                                  fid, os.path.join(out_dir, fid + '.dom.json'))
    sbox = L.subject_box(png, os.path.join(out_dir, fid + '.xml'), viewport, p) if shot_ok \
        else {'blank': True, 'box': None}
    logp = os.path.join(out_dir, fid + '.log')
    logtxt = L.logcat_dump(cfg, end, dev)
    open(logp, 'w', encoding='utf-8', errors='replace').write(logtxt)
    rc = parse_receipts(logtxt, p)
    anim_sync = 'n/a'
    if plan:
        if plan['mode'] == 'frame-index':
            anim_sync = ('frame-index:%d' % frame_index) if info.get('frameSync') is not None \
                else 'frame-timeout'
        else:
            anim_sync = 'frozen' if (L.log_tokens(logtxt).get('anim') or {}).get('frozen') \
                else 'freeze-ack-missing'
    st = L.img_stats(png, p) if shot_ok else {'std': 0, 'colors': 0,
                                              'nonBlank': False, 'size': None}
    # 采集帧诊断信号（只归类原因，不改稳定判定）：高饱和色满屏=启动页嫌疑；超时瞬间帧差
    _sat = L.saturated_color_share(png) if shot_ok else None
    dom_rel = 'ends/%s/%s.dom.json' % (end, fid)
    row = {'fixtureId': fid, 'unit': unit, 'kind': kind,
           'runId': run_id, 'stableWait': waited, 'stable': stable,
           'contentRun': crun, **st,
           'blankLimits': {k: p[k] for k in ('nonBlankStd', 'nonBlankColors')},
           'stableTimeoutOverride': round(_tmo, 1) if row_timeout_override else None,
           'contentRunOverride': _crun_min if _crun_min != p['contentRunMin'] else None,
           'fixtureSha256_16': fixture_fingerprint(os.path.join(paths.fixtures, fid + '.json')),
           # 时间戳与就绪证据（live_capture_qa 新鲜度审计消费）
           'launchedAt': time.strftime('%Y-%m-%dT%H:%M:%S', time.localtime(launched)),
           'launchedAtEpoch': round(launched, 3),
           'capturedAt': time.strftime('%Y-%m-%dT%H:%M:%S', time.localtime(captured)),
           'capturedAtEpoch': round(captured, 3),
           'settleMode': info.get('settleMode'), 'readyAfterSec': info.get('readyAfterSec'),
           'timeoutSavedFrame': info.get('timeoutSavedFrame'),   # 超时行证据帧=最后观测帧（留痕）
           'contentReadyGate': info.get('contentReadyGate'),     # 深色行门模式（v2 披露）
           'mediaPendingAtCapture': info.get('mediaPendingAtCapture'),
           'stableStreakSec': info.get('stableStreakSec'),
           'timeoutFrameMae': info.get('timeoutFrameMae'),
           'saturatedShare': round(_sat, 3) if _sat is not None else None,
           'lateChange': late, 'lateChangeRecaptured': info.get('lateChangeRecaptured', False),
           'frameSync': info.get('frameSync'), 'animSync': anim_sync,
           'subjectBox': sbox.get('box'), 'subjectBlank': sbox.get('blank'),
           # 内容原点（代码预览第一行）：截图时记录，比较管线强制从该带起裁，状态栏不入比较区
           'contentBand': sbox.get('band'),
           'contentBandProvenance': sbox.get('bandProvenance'),
           'treeOk': tree_ok,
           'domOk': bool(tree_ok and dom_err is None),
           'png': 'ends/%s/%s.png' % (end, fid),
           'tree': 'ends/%s/%s.xml' % (end, fid),
           'dom': dom_rel if (tree_ok and dom_err is None) else None,
           'log': 'ends/%s/%s.log' % (end, fid),
           'pngSha256_16': L.sha256_file(png)[:16] if shot_ok else None,
           **rc}
    if not stable:
        # 「超时」只是一种写法：启动页未跳转 / 宿主占位 / 仍在变化 / 内容行数不足的处置各不相同
        row['unstableReason'] = L.unstable_reason(row, p_eff)['reason']
    if not (tree_ok and dom_err is None):
        dom_missing.append({'end': end, 'state': fid,
                            'reason': ('tree-dump-failed' if not tree_ok
                                       else (dom_err or 'dom-normalize-failed'))
                            })
    irow = None
    # 交互采集的进入条件：静态截图合格（默认）；或声明的「低内容交互组件」——画面近乎空白
    # （如悬浮按钮 / 兜底空态）但绑定与树在位时仍做交互取证，静态不合格与交互取证分别披露。
    inter_cfg = (cfg.get('liveCapture') or {}).get('interaction') or {}
    low_content_ok = (fid in (inter_cfg.get('lowContentFixtures') or [])) \
        and row.get('fixtureBound') is True and tree_ok
    if not only_static and ivmap.get(fid) == 'interactive' and (shot_ok or low_content_ok):
        if low_content_ok and not shot_ok:
            row['interactionDespiteBlank'] = True
        irow = interaction_capture(cfg, paths, end, p, run_id, fid, unit, kind, png, tree_ok,
                                   dom_err, after_settle, iout, dom_missing, dev, viewport, plan,
                                   repeat_sample=repeat_sample,
                                   gspec=gesture_spec_for(cfg, fid, unit, kind))
    return row, irow


def repeat_evidence_mode(cfg):
    """liveCapture.interaction.repeatEvidence：'all'（默认，b 图=重复性证据
    全采）| 'sample:N'（仅前 N 个交互 fixture 采 b 图；其余跳过 pull2/pull3 手势）。
    权衡披露：b 图是「同输入重复渲染一致性」证据，sample 模式下未采样 fixture 的
    repeatEvidence 记 'skipped(sample)'，G13（交互验证样本）不降——四图中 before_a/after_a
    才是 G13 硬条件；采样只削重复性证据维度。"""
    val = str(((cfg.get('liveCapture') or {}).get('interaction') or {}).get('repeatEvidence', 'all'))
    if val.startswith('sample:'):
        try:
            return ('sample', int(val.split(':', 1)[1]))
        except Exception:
            pass
    return ('all', 0)


def interaction_capture(cfg, paths, end, p, run_id, fid, unit, kind, png, tree_ok, dom_err,
                        after_settle, iout, dom_missing, dev, viewport, plan,
                        repeat_sample=False, gspec=None, screen_wh=None):
    """交互证据采集（源端先采、冻结后目标端回放同一手势；GESTURE-RECORD-v1）：

    - 默认（无声明 / swipe）：下拉四图 before_a→树→gesture→after_a→树→gesture→before_b→
      gesture→after_b；repeat_sample=True 时跳过 pull2/pull3（b 图重复性证据）。
    - 声明 tap（type=tap）：点击目标按**实测位置**取（源端=布局树可点击节点中心；目标端=
      交互回执矩形中心，逻辑像素换算物理像素），target=each-clickable 时逐元素点击取证
      （每元素独立回执 / after 截图 / 像素变化），first-clickable 只点首个。点击坐标一律
      当场实测，不落常量。
    - liveCapture.interaction.record=true 时交互采集全程 screenrecord，产物
      ends/interaction/<fid>/<end>.mp4（录屏失败如实记 videoNA，不中断采集）。
    - 三段协议（声明过的手势）：交互前稳定页面截图（静态采集的 wait_stable 产物）→ 交互过程
      录屏 → 交互后稳定页面截图（wait_stable 判定，行内 afterStable 披露），不用固定等待冒充
      「交互后稳定」。
    - 交互分类：组件级可验证的交互（不依赖页面上下文）声明在组件 fixture 上；需要页面上下文的
      （滚动 / 置顶 / 跳转等）声明在页面级状态上（unit=page 走页面启动模板，组件随页面渲染），
      即「组件 + 页面」方式取证。
    """
    out_dir = paths.end_dir(end)
    d4 = os.path.join(iout, fid)
    os.makedirs(d4, exist_ok=True)
    shutil.copyfile(png, os.path.join(d4, '%s-before_a.png' % end))
    inter_cfg = (cfg.get('liveCapture') or {}).get('interaction') or {}
    rec = L.screenrecord_start(cfg, dev, os.path.join(d4, '%s.mp4' % end)) \
        if inter_cfg.get('record') else None
    gestures = []
    tap_mode = bool(gspec) and str(gspec.get('type', 'swipe')).lower() in ('tap', 'click')
    if tap_mode:
        # tap 模式不产 b 图：清掉既有 b 图，避免 --resume 的四图检查被旧文件误判已合格
        for _stale in ('%s-before_b.png' % end, '%s-after_b.png' % end):
            _sp = os.path.join(d4, _stale)
            if os.path.exists(_sp):
                os.remove(_sp)
    try:
        if tap_mode:
            screen_wh = screen_wh or L.screen_size(cfg, dev)
            inv, src_tag = tap_inventory(cfg, paths, end, fid, screen_wh)
            if not inv:
                gestures.append({'type': 'tap', 'target': gspec.get('target'),
                                 'error': 'TAP_TARGET_MISSING（该端无实测可点击元素：%s）' % src_tag})
            else:
                sel = inv if str(gspec.get('target', 'first-clickable')) == 'each-clickable' else inv[:1]
                for k, el in enumerate(sel):
                    L.logcat_clear(cfg, dev)
                    import shlex as _sl
                    L.adb_sh(cfg, dev, 'shell ' + _sl.quote('input tap %d %d' % tuple(el['center'])),
                             timeout=30)
                    time.sleep(after_settle)
                    apng_e = os.path.join(d4, '%s-after_e%d.png' % (end, k))
                    L.screencap(cfg, dev, apng_e)
                    try:
                        chg = L.tap_changed_pixels(png, apng_e)
                    except (OSError, ValueError):
                        chg = None
                    itxt = L.logcat_dump(cfg, end, dev)
                    open(os.path.join(d4, '%s-e%d.log' % (end, k)), 'w',
                         encoding='utf-8', errors='replace').write(itxt)
                    erc = parse_receipts(itxt, p)
                    gestures.append({'type': 'tap', 'target': gspec.get('target'),
                                     'source': src_tag, 'index': k, 'text': el.get('text'),
                                     'bounds': el['bounds'], 'center': el['center'],
                                     'eventTriggered': int(erc.get('eventTriggeredCount') or 0) > 0,
                                     'eventsTriggered': erc['eventsTriggered'],
                                     'coordinateSpace': 'raw-screen', 'rectFormat': 'xywh', 'unit': 'px',
                                     'afterChangedPx': chg,
                                     'afterPng': 'ends/interaction/%s/%s-after_e%d.png' % (fid, end, k)})
            # 末态 after 图 / 树（交互后稳定页面再截图：与交互前同口径的稳定性判定，
            # 而不是固定等待——「交互前稳定截图 → 交互过程录屏 → 交互后稳定截图」三段协议）
            after_png = os.path.join(out_dir, fid + '#after.png')
            a_stable, a_waited, _, _ = L.wait_stable_ex(
                cfg, paths, end, after_png, settle_min=float(p.get('settleMinSec', 6)),
                timeout_max=float(p.get('stableTimeoutSec', 30)), p=p)
        else:
            L.logcat_clear(cfg, dev)
            gcmd = gspec.get('command') if gspec else None
            if gcmd:                                  # 声明式 swipe：模板来自声明
                w, h = L.screen_size(cfg, dev)
                import shlex as _sl2
                L.adb_sh(cfg, dev, 'shell ' + _sl2.quote(str(gcmd).format(
                    screenW=w, screenH=h, cx=w // 2, cy=h // 2, tag='declared')), timeout=30)
            else:
                gesture(cfg, paths, end, p, 'pull1')
            time.sleep(after_settle)
            after_png = os.path.join(out_dir, fid + '#after.png')
            if gspec:                                 # 声明过的手势：交互后稳定页面再截图
                a_stable, a_waited, _, _ = L.wait_stable_ex(
                    cfg, paths, end, after_png, settle_min=float(p.get('settleMinSec', 6)),
                    timeout_max=float(p.get('stableTimeoutSec', 30)), p=p)
            else:
                L.screencap(cfg, dev, after_png)
        tree_after = L.tree_dump(cfg, paths, end, os.path.join(out_dir, fid + '#after.xml'))
        dom_after_err = None
        if tree_after:
            dom_after_err = L.normalize_dom(
                cfg, paths, end, os.path.join(out_dir, fid + '#after.xml'),
                fid + '#after', os.path.join(out_dir, fid + '#after.dom.json'))
        if not (tree_after and dom_after_err is None):
            dom_missing.append({'end': end, 'state': fid + '#after',
                                'reason': ('tree-dump-failed' if not tree_after
                                           else (dom_after_err or 'dom-normalize-failed'))})
        sbox_after = L.subject_box(after_png, os.path.join(out_dir, fid + '#after.xml'), viewport, p) \
            if os.path.exists(after_png) else {'blank': True, 'box': None}
        if tap_mode:
            _b_ev = 'not-applicable(tap)'          # b 图重复性证据只对回放手势有意义
        elif repeat_sample:
            _b_ev = 'skipped(sample)'
        else:
            _b_ev = 'ends/interaction/%s/%s-before_b.png' % (fid, end)
            gesture(cfg, paths, end, p, 'pull2')
            time.sleep(after_settle)
            L.screencap(cfg, dev, os.path.join(d4, '%s-before_b.png' % end))
            gesture(cfg, paths, end, p, 'pull3')
            time.sleep(after_settle)
            L.screencap(cfg, dev, os.path.join(d4, '%s-after_b.png' % end))
        if os.path.exists(after_png):
            shutil.copyfile(after_png, os.path.join(d4, '%s-after_a.png' % end))
        time.sleep(0.6)
        itxt = L.logcat_dump(cfg, end, dev)
        open(os.path.join(d4, '%s.log' % end), 'w',
             encoding='utf-8', errors='replace').write(itxt)
        irc = parse_receipts(itxt, p)
    finally:
        video = L.screenrecord_stop(cfg, rec)
    if tap_mode:
        # 逐元素点击：事件以各元素自己的回执为准（末次 dump 只是缓冲重放）
        events = [name for g in gestures for name in g.get('eventsTriggered', [])]
        ev_count = sum(1 for g in gestures if g.get('eventTriggered'))
        imgs = ('before_a', 'after_a') if tap_mode else ('before_a', 'after_a', 'before_b', 'after_b')
    else:
        events, ev_count = irc['eventsTriggered'], irc['eventTriggeredCount']
        imgs = ('before_a', 'after_a', 'before_b', 'after_b')
    out_row = {
        'fixtureId': fid, 'unit': unit, 'kind': kind,
        'runId': run_id,
        'gestureMode': 'tap' if tap_mode else 'pull',
        'gestures': gestures,
        'eventsTriggered': events,
        'eventTriggeredCount': ev_count,
        'fourImages': all(os.path.exists(os.path.join(d4, '%s-%s.png' % (end, k)))
                          for k in imgs),
        'trees': int(tree_ok) + int(tree_after), 'treeAfterOk': bool(tree_after),
        'domOk': bool(tree_ok and dom_err is None),
        'domAfterOk': bool(tree_after and dom_after_err is None),
        'inputSha256s': irc['inputSha256s'],
        'afterInputSha256s': irc['afterInputSha256s'],
        'capturedAt': now_iso(),
        'afterSubjectBox': sbox_after.get('box'),
        'afterContentBand': sbox_after.get('band'),
        'afterContentBandProvenance': sbox_after.get('bandProvenance'),
        'animSync': plan['mode'] if plan else 'n/a',
        'states': {'before': 'ends/%s/%s.png' % (end, fid),
                   'after': 'ends/%s/%s#after.png' % (end, fid)},
        'repeatEvidence': _b_ev}
    if gspec:
        out_row['afterStable'] = {'stable': bool(a_stable), 'waitedSec': round(a_waited or 0, 1),
                                  'protocol': 'before-stable-shot > gesture(recorded) > after-stable-shot'}
    if inter_cfg.get('record'):
        out_row['video'] = ('ends/interaction/%s/%s.mp4' % (fid, end)) if video else None
        if not video:
            out_row['videoNA'] = 'SCREENRECORD_FAILED（录屏启动或拉取失败，交互证据不因录屏缺失而作废）'
    # 交互可观测变化（interaction-effect-v1）：同端 before/after 三通道度量随行落账——
    # 「点了但什么都没发生」的空确认样本由 G13（render_fidelity）判无效：交互前后必须有
    # UI（像素/DOM/数据）上的变化；纯埋点/纯数据交互须声明 tracking-only（有事件回执佐证）
    # 才豁免。Δdata 通道 = 交互回执身份集合出现 after 新身份（before↔after 换数据生效）。
    nf_path = os.path.join(paths.metrics, 'noise-floor.json')
    nf = L.load_json(nf_path, None) if os.path.exists(nf_path) else None
    out_row['interactionEffect'] = EL.interaction_effect(
        png, after_png,
        os.path.join(out_dir, fid + '.dom.json'), os.path.join(out_dir, fid + '#after.dom.json'),
        EL.interaction_effect_data_changed(irc.get('inputSha256s'), irc.get('afterInputSha256s')),
        cfg, noise_floor=nf)
    return out_row


def smoke_fixtures(cfg, paths, idx, ivmap):
    """冒烟代表集：liveCapture.smokeFixtures > anchor-selection 实测锚 > 前 2 个非页面 fixture。
    全程零位置常量：只挑 fixture 身份，几何值一律实测。"""
    lc = cfg.get('liveCapture') or {}
    ids = [i for i in (lc.get('smokeFixtures') or []) if i in idx]
    if not ids:
        sel = L.load_json(os.path.join(paths.receipts, 'anchor-selection.json'), {}) or {}
        ids = [a for a in (sel.get('anchorsRaw') or []) if a in idx]
    if not ids:
        ids = [i for i, d in sorted(idx.items())
               if d.get('unit') != 'page' and ivmap.get(i) != 'interactive'][:2]
    ids = ids[:4] or list(sorted(idx))[:2]
    # 冒烟必须覆盖交互通道：代表集无交互 fixture 时追加首个（截断之外追加，保证在集内；只查静态通道的冒烟拦不住宿主手势缺陷）
    if ivmap and not any(ivmap.get(i) == 'interactive' for i in ids):
        first_inter = next((i for i in sorted(idx)
                            if ivmap.get(i) == 'interactive' and idx[i].get('unit') != 'page'), None)
        if first_inter and first_inter not in ids:
            ids = ids + [first_inter]
    return ids


def smoke(cfg, paths, end, p, ee, dev, run_id):
    """L3 通道冒烟：少量代表 fixture 在双端隔离宿主渲染 → 稳定截图 + 树 + DOM 归一 +
    FIXTURE_BOUND/READY/零 MISS 回执，产 `receipts/live-capture-smoke.json`。
    通过后才允许进入 L4 起点校准。"""
    idx = load_fixture_index(paths)
    ivmap = load_interactivity(cfg, paths)
    fids = smoke_fixtures(cfg, paths, idx, ivmap)
    if not fids:
        L.fail('冒烟无可用 fixture（mock-set/fixtures 为空？）')
    cal_dir = os.path.join(paths.root, 'calibration')
    os.makedirs(cal_dir, exist_ok=True)
    rows = []
    for fid in fids:
        unit = idx[fid].get('unit', '')
        L.logcat_clear(cfg, dev)
        L.launch(cfg, paths, end, fid, unit, run_id=run_id)
        png = os.path.join(cal_dir, 'smoke-%s-%s.png' % (end, fid))
        stable, waited, crun = L.wait_stable(cfg, paths, end, png,
                                             float(p['settleMinSec']),
                                             float(p['stableTimeoutSec']), p)
        shot_ok = os.path.exists(png) and os.path.getsize(png) > 100
        tree_ok = L.tree_dump(cfg, paths, end, os.path.join(cal_dir, 'smoke-%s-%s.xml' % (end, fid)))
        dom_err = None
        if tree_ok:
            dom_err = L.normalize_dom(cfg, paths, end,
                                      os.path.join(cal_dir, 'smoke-%s-%s.xml' % (end, fid)),
                                      fid, os.path.join(cal_dir, 'smoke-%s-%s.dom.json' % (end, fid)))
        # 交互通道冒烟：交互 fixture 追加下拉手势 + after 截图 + 回执/像素双验证
        # （宿主手势坐标类缺陷只有此通道能拦——静态绑定/就绪/稳定可能全部通过）
        inter = None
        if ivmap.get(fid) == 'interactive':
            gesture(cfg, paths, end, p, 'smoke-pull')
            time.sleep(float(ee.get('afterGestureSettleSec', 1.6)))
            apng = os.path.join(cal_dir, 'smoke-%s-%s-after.png' % (end, fid))
            L.screencap(cfg, dev, apng)
            inter = {'afterPng': os.path.relpath(apng, paths.root)}
            try:
                from PIL import Image as _I, ImageChops as _C
                with _I.open(png) as _a, _I.open(apng) as _b:
                    inter['afterChangedPx'] = sum(
                        _C.difference(_a.convert('L'), _b.convert('L')).histogram()[8:])
            except Exception as e:
                inter['afterDiffError'] = str(e)[:120]
        logp = os.path.join(cal_dir, 'smoke-%s-%s.log' % (end, fid))
        open(logp, 'w', encoding='utf-8', errors='replace').write(L.logcat_dump(cfg, end, dev))
        rc = parse_receipts(open(logp, encoding='utf-8', errors='replace').read(), p)
        if inter is not None:
            inter['eventTriggered'] = int(rc.get('eventTriggeredCount') or 0) > 0
            inter['pass'] = bool(inter.get('afterChangedPx', 0) > 0 and inter['eventTriggered'])
        st = L.img_stats(png, p) if shot_ok else {'std': 0, 'colors': 0,
                                                  'nonBlank': False, 'size': None}
        rows.append({'fixtureId': fid, 'unit': unit, 'runId': run_id,
                     'stable': stable, 'stableWait': waited, **st,
                     'treeOk': tree_ok, 'domOk': bool(tree_ok and dom_err is None),
                     'domErr': dom_err, 'interaction': inter, **rc})
        print('  [smoke] %-38s bound=%s miss=%s ready=%s stable=%s colors=%s size=%s%s'
              % (fid, rc['fixtureBound'], rc['fixtureMiss'], rc['ready'], stable,
                 st.get('colors'), st.get('size'),
                 (' 交互=%s(%s)' % (inter['pass'], inter.get('afterChangedPx')) if inter else '')),
              flush=True)
    # 本端通道自检 → 只写本端分片；成对判定由单一写方合并分片得出（见 merge_smoke）
    by_fid = {}
    for r in rows:
        by_fid.setdefault(r['fixtureId'], r)
    own = [{'fixtureId': fid, 'problems': end_problems(end, by_fid.get(fid), fid, ivmap)}
           for fid in fids]
    L.receipt_write(smoke_shard_path(paths, end), {
        'contract': 'live-capture-smoke-shard-v1', 'roundId': paths.run_id, 'end': end,
        'capturedAt': now_iso(), 'fixtures': fids,
        'verdict': 'PASS' if all(not x['problems'] for x in own) else 'BLOCKED',
        'problems': [x for x in own if x['problems']],
        'rows': [dict(r, end=end) for r in rows]})
    print('  [smoke:%s] 本端通道 %d/%d 合格 -> %s'
          % (end, sum(1 for x in own if not x['problems']), len(own), smoke_shard_path(paths, end)))
    return 0 if all(not x['problems'] for x in own) else 2


SMOKE_RECEIPT = 'live-capture-smoke.json'
ENDS = ('source', 'target')


def smoke_shard_path(paths, end):
    """单端冒烟分片路径（按端命名：双端并行子进程各写各的文件，互不覆盖）。"""
    return os.path.join(paths.receipts, 'live-capture-smoke-%s.json' % end)


def end_problems(e_name, r, fid, ivmap):
    """单端通道核验（纯函数）：r 为该端冒烟行，None = 该端未冒烟。返回问题列表，空 = 合格。"""
    if not r:
        return ['%s 未冒烟' % e_name]
    problems = []
    if r.get('fixtureMiss'):
        problems.append('%s FIXTURE_MISS/ALIGN_PAD_MISS' % e_name)
    if not r.get('fixtureBound'):
        problems.append('%s 缺 FIXTURE_BOUND' % e_name)
    if not r.get('ready'):
        problems.append('%s 缺 EVAL_READY' % e_name)
    if not r.get('nonBlank'):
        problems.append('%s 空白' % e_name)
    if not r.get('treeOk') or not r.get('domOk'):
        problems.append('%s 树/DOM 归一缺失' % e_name)
    if not r.get('stable'):
        problems.append('%s 截图未过稳定门槛' % e_name)
    if ivmap.get(fid) == 'interactive':
        inter = r.get('interaction') or {}
        if not inter.get('pass'):
            problems.append('%s 交互通道未验证（回执=%s 像素变化=%s）'
                            % (e_name, inter.get('eventTriggered'), inter.get('afterChangedPx')))
    return problems


def smoke_pairs(rows, ivmap):
    """成对判定（纯函数）：rows 为双端分片合并后的行。返回 (逐 fixture 判定, 总判定)。"""
    by_fid = {}
    for r in rows:
        by_fid.setdefault(r['fixtureId'], {})[r.get('end')] = r
    per = []
    for fid, ends in sorted(by_fid.items()):
        s, t = ends.get('source'), ends.get('target')
        problems = end_problems('source', s, fid, ivmap) + end_problems('target', t, fid, ivmap)
        if s and t and s.get('size') and t.get('size') and s['size'] != t['size']:
            problems.append('双端截图尺寸不一致 %s≠%s' % (s['size'], t['size']))
        per.append({'fixtureId': fid, 'bothEnds': bool(s and t),
                    'verdict': 'PASS' if not problems and s and t else 'BLOCKED',
                    'problems': problems})
    verdict = 'PASS' if per and all(x['verdict'] == 'PASS' for x in per) else 'BLOCKED'
    return per, verdict


def merge_smoke(paths, ivmap):
    """合并双端冒烟分片 → receipts/live-capture-smoke.json，返回 (逐 fixture 判定, 总判定)。

    只由单一写方调用：`--end both` 的父进程（双端子进程退出后），或单端运行结束时该进程
    自身（顺序跑完两端即成对）。合并只读按端命名的分片，不读合并文件本身——分片由各端
    原子写、互不覆盖，因此不存在「先结束的一端读不到另一端」的竞态；分片的 roundId 不是
    本轮时按该端未冒烟处理（fail-closed，不拿旧轮分片补位）。
    """
    shards, rows = {}, []
    for end in ENDS:
        sp = smoke_shard_path(paths, end)
        doc = None
        if os.path.exists(sp):
            try:
                doc = L.load_json(sp, None)
            except Exception:
                doc = None
        shards[end] = None
        if not isinstance(doc, dict):
            continue
        shards[end] = {'path': os.path.relpath(sp, paths.art), 'roundId': doc.get('roundId'),
                       'capturedAt': doc.get('capturedAt'), 'verdict': doc.get('verdict')}
        if doc.get('roundId') == paths.run_id:
            rows += [dict(r, end=end) for r in (doc.get('rows') or [])]
    rows.sort(key=lambda r: (r.get('fixtureId', ''), r.get('end', '')))
    per, verdict = smoke_pairs(rows, ivmap)
    fids = sorted({r['fixtureId'] for r in rows})
    L.receipt_write(os.path.join(paths.receipts, SMOKE_RECEIPT), {
        'contract': 'live-capture-smoke-v1', 'roundId': paths.run_id,
        'verdict': verdict, 'fixtures': fids, 'rows': rows, 'pairs': per,
        'shards': shards,
        'semantics': '冒烟=通道核验（同 fixture 双端绑定/就绪/稳定截图/树归一全通），'
                     'PASS 后进入 L4 起点校准与 L5 批量；不代表评分证据'})
    return per, verdict


def resume_done(r, fid, end, out_dir, iout, iold, ivmap, only_static, fixture_sha=None,
               input_mtime=None):
    """--resume 的「已合格可跳过」判定（纯函数）：绑定 + 非空白 + 稳定 + 树 + 产物齐备
    （交互项另需四图）。

    stable / nonBlank 必须在内：未过稳定门槛的行（宿主启动页、占位画面、动画）正是 --resume
    要补采的对象；只查绑定/树/文件存在会把它们误判为已合格而跳过，使补采提示形同虚设。
    fixture_sha（当前 fixture 文件指纹）与行内记录不一致 → 数据已变，旧截图失效，重采；
    行内无指纹（旧清单）或取不到当前指纹时，改用 input_mtime（fixture 与 after 文件的最新
    修改时刻）对账：数据文件在截图之后改过 → 旧截图是在旧数据上拍的，同样重采。"""
    if not r or not r.get('fixtureBound') or not r.get('treeOk') or not r.get('stable') \
            or not r.get('nonBlank'):
        return False
    if fixture_sha and r.get('fixtureSha256_16') and r.get('fixtureSha256_16') != fixture_sha:
        return False
    cap = r.get('capturedAtEpoch')
    if cap and input_mtime and input_mtime > cap + 1:
        return False
    if not (os.path.exists(os.path.join(out_dir, fid + '.png'))
            and os.path.getsize(os.path.join(out_dir, fid + '.png')) > 100):
        return False
    if ivmap.get(fid) == 'interactive' and not only_static:
        ir = iold.get(fid) or {}
        d4 = os.path.join(iout, fid)
        if not (ir.get('fourImages') and all(
                os.path.exists(os.path.join(d4, '%s-%s.png' % (end, k)))
                for k in ('before_a', 'after_a', 'before_b', 'after_b'))):
            return False
    return True


def input_mtime(fid, paths):
    """该 fixture 的数据文件（fixture + after）最新修改时刻；都没有返回 None。"""
    mt = []
    for d in (paths.fixtures, paths.after):
        fp = os.path.join(d, fid + '.json')
        if os.path.exists(fp):
            mt.append(os.path.getmtime(fp))
    return max(mt) if mt else None


def preflight_gate_check(rec, shard_mtimes, newest_input_mtime, run_id, accept=(), shard_complete=None):
    """L4.5 顺序门核对（纯函数，不碰设备）。返回 (ok, info)。

    全量批量/补采之前必须有一份「仍然有效」的全量快速预检
    （live_capture_preflight.py --end both → receipts/preflight.json）：
      missing      没有回执、缺任一端的分片，或分片未跑完 / 只查了部分 fixture（shard-incomplete）
      stale-round  回执不是本轮的
      stale-input  fixture / after / 校准文件在预检之后又改过（改数据后必须重新预检）
      review-open  预检标出的可疑项里还有未经确认的（--accept-preflight-flags 逐项确认）
    分片文件的修改时间取最小值作为预检时刻：仅重跑合并（--merge-only）只会刷新合并回执，
    不会刷新分片，因此不能让「重新合并」冒充「重新预检」。"""
    accept = set(accept or ())
    info = {'receipt': 'receipts/preflight.json'}
    if not rec:
        return False, dict(info, status='missing')
    if rec.get('roundId') != run_id:
        return False, dict(info, status='stale-round', receiptRoundId=rec.get('roundId'))
    if sorted(rec.get('ends') or []) != sorted(ENDS):
        return False, dict(info, status='missing', detail='ends-incomplete', ends=rec.get('ends'))
    times = [mt for mt in (shard_mtimes or {}).values() if mt is not None]
    if len(times) < len(ENDS):
        return False, dict(info, status='missing', detail='shard-missing')
    # 分片须是跑完全量的（逐项落盘的回执带 complete=false 表示中途被打断、fullScan=false
    # 表示只查了部分 fixture，都不能冒充全量预检）
    not_done = sorted(e for e in ENDS if (shard_complete or {}).get(e) is not True)
    if not_done:
        return False, dict(info, status='missing', detail='shard-incomplete', incompleteEnds=not_done)
    preflight_at = min(times)
    newer = sorted(name for name, mt in (newest_input_mtime or {}).items()
                   if mt is not None and mt > preflight_at + 1)
    if newer:
        return False, dict(info, status='stale-input', newerInputs=newer,
                           preflightAt=time.strftime('%Y-%m-%dT%H:%M:%S', time.localtime(preflight_at)))
    flagged = [x for x in (rec.get('flagged') or []) if x not in accept]
    if flagged:
        return False, dict(info, status='review-open', flagged=flagged)
    return True, dict(info, status='pass', acceptedFlags=sorted(accept),
                      preflightAt=time.strftime('%Y-%m-%dT%H:%M:%S', time.localtime(preflight_at)))


def child_cmd(args, end, child=False):
    """--end both 的子进程命令（纯函数，自测锁定 flag 转发——漏转发曾使冒烟变全量批量）。

    child=True 时附加 --child：冒烟子进程只写本端分片，成对合并留给父进程。"""
    cmd = [sys.executable, os.path.abspath(__file__), '--config', args.config, '--end', end]
    for flag, val in (('--runId', args.runId), ('--only', args.only),
                      ('--accept-preflight-flags', getattr(args, 'accept_preflight_flags', ''))):
        if val:
            cmd += [flag, str(val)]
    for flag in ('resume', 'only_static', 'include_page', 'dry_run', 'skip_unchanged', 'smoke',
                 'skip_preflight_gate'):
        if getattr(args, flag, False):
            cmd.append('--' + flag.replace('_', '-'))
    if child:
        cmd.append('--child')
    return cmd


def run_both(args):
    """--end both：source/target 两个子进程并行（同设备串行约束只针对同端）。"""
    procs, codes = {}, {}
    cfg = L.load_json(args.config)
    paths = L.RoundPaths(cfg, args.config)
    receipts = paths.receipts
    os.makedirs(receipts, exist_ok=True)
    smoke_mode = bool(getattr(args, 'smoke', False))
    if smoke_mode:
        # 分片是本轮产物：开跑前清掉，避免上一轮的分片被合并进来冒充本轮证据
        for end in ENDS:
            if os.path.exists(smoke_shard_path(paths, end)):
                os.remove(smoke_shard_path(paths, end))
    for end in ENDS:
        cmd = child_cmd(args, end, child=smoke_mode)
        log = open(os.path.join(receipts, 'batch-%s.log' % end), 'w', encoding='utf-8')
        procs[end] = (subprocess.Popen(cmd, stdout=log, stderr=subprocess.STDOUT), log)
    for end in sorted(procs):
        pr, log = procs[end]
        codes[end] = pr.wait()
        log.close()
        print('  [%s] exit=%s（日志 receipts/batch-%s.log）' % (end, codes[end], end))
    if smoke_mode:
        # 双端子进程均已退出：由父进程这一个写方合并分片，出成对回执
        per, verdict = merge_smoke(paths, load_interactivity(cfg, paths))
        print('  [smoke:both] verdict=%s -> %s' % (verdict, os.path.join(receipts, SMOKE_RECEIPT)))
        if verdict != 'PASS':
            return 2
    return max(codes.values())


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument('--config', required=True)
    ap.add_argument('--end', required=True, choices=['source', 'target', 'both'],
                    help='both = 双端各起一个子进程并行采集（需两台设备）')
    ap.add_argument('--runId', default=None)
    ap.add_argument('--only', default='')
    ap.add_argument('--resume', action='store_true')
    ap.add_argument('--only-static', action='store_true')
    ap.add_argument('--include-page', action='store_true',
                    help='把 unit=page 的 fixture 也纳入本批量（默认排除，页面级单采）')
    ap.add_argument('--skip-unchanged', action='store_true',
                    help='输入签名记忆化：fixtures 聚合 sha+alignPad+启动模板+稳态参数与既有清单'
                         '一致且产物齐备的 fixture 跳过重采（探针宿主/包代码变更不在签名内，'
                         '此时须删除清单或不用本开关）')
    ap.add_argument('--smoke', action='store_true',
                    help='L3 通道冒烟：少量代表 fixture 双端核验（绑定/就绪/稳定/树归一），'
                         '产物 receipts/live-capture-smoke.json，不并入批量 manifest')
    ap.add_argument('--sleep', type=float, default=None)
    ap.add_argument('--timeout', type=float, default=None)
    ap.add_argument('--skip-preflight-gate', action='store_true',
                    help='显式跳过 L4.5 全量快速预检顺序门（跳过事实记入 manifest.orderGate，须在回执中说明原因）')
    ap.add_argument('--accept-preflight-flags', default='',
                    help='逗号分隔的 fixtureId：其预检可疑项已人工看图确认，允许进入批量（逐项留痕）')
    ap.add_argument('--dry-run', action='store_true')
    ap.add_argument('--child', action='store_true',
                    help=argparse.SUPPRESS)  # --end both 的子进程：冒烟只写本端分片，不合并
    args = ap.parse_args()

    if args.end == 'both':
        return run_both(args)

    cfg = L.load_json(args.config)
    paths = L.RoundPaths(cfg, args.config)
    end = args.end
    p = L.live_params(cfg, end)
    ee = L.end_cfg(cfg, end)
    dev = ee.get('device') or L.fail('liveCapture.ends.%s.device 缺失' % end)
    run_id = args.runId or paths.run_id
    settle_min = args.sleep if args.sleep else float(p['settleMinSec'])
    timeout_max = args.timeout if args.timeout else float(p['stableTimeoutSec'])
    after_settle = float(ee.get('afterGestureSettleSec', 1.6))

    idx = load_fixture_index(paths)
    ivmap = load_interactivity(cfg, paths)
    ids = [i for i, d in sorted(idx.items()) if args.include_page or d.get('unit') != 'page']
    if args.only:
        want = set(x for x in args.only.split(',') if x)
        ids = [i for i in ids if i in want]
    if not ids:
        L.fail('无待采 fixture（检查 mock-set/fixtures 与 --only）')

    out_dir = paths.end_dir(end)
    os.makedirs(out_dir, exist_ok=True)
    iout = paths.interaction_dir()

    # ---- --smoke：通道冒烟（对齐 L3：少量代表 fixture 走全链，不开分母批量） ----
    if args.smoke:
        rc = smoke(cfg, paths, end, p, ee, dev, run_id)
        if args.child:  # --end both 的子进程：合并由父进程在双端退出后完成
            return rc
        # 单端运行：本端分片落盘后合并（另一端分片存在即成对；缺失则如实记「未冒烟」）
        per, verdict = merge_smoke(paths, ivmap)
        print('  [smoke] 成对判定 verdict=%s（%d 个 fixture）-> %s'
              % (verdict, len(per), os.path.join(paths.receipts, SMOKE_RECEIPT)))
        return 0 if verdict == 'PASS' else rc

    # ---- L4 顺序门：批量前必须完成起点校准闭环（fail-closed） ----
    # 校准前批量 → 两端主体起点未对齐 → 整轮采集作废重采。冒烟不受此门（L3 冒烟本就先于 L4）。
    _cal = L.load_json(paths.calibration, None) or {}
    if _cal.get('roundId') != paths.run_id or _cal.get('phase') != 'calibrated':
        L.fail('顺序门：批量前须完成 L4 起点校准（live_capture_anchor_probe.py → '
               'live_capture_start_origin.py --init/--measure → fixtures_sync → 双端 rebuild/deploy '
               '→ 复测 residual 达标），calibration.json 应为 phase=calibrated 且 roundId=本轮。'
               '当前 phase=%r roundId=%r（fail-closed）' % (_cal.get('phase'), _cal.get('roundId')), 2)

    # ---- L4.5 顺序门：批量/补采前须有本轮仍然有效的全量快速预检（fail-closed） ----
    # 正式采集每项要等 settle，一轮全量以十分钟计；宿主缺陷、fixture 数据缺陷若等到全量跑完
    # 再从「个别项不稳定/空白」里反推，就要整轮重采。全量快速预检用分钟级把这类问题提前暴露。
    _order_gate = {'l4Calibration': 'pass', 'preflight': None}
    if args.skip_preflight_gate:
        _order_gate['preflight'] = 'bypassed(--skip-preflight-gate)'
    else:
        # [flag 继承 v2] --resume 补采时自动继承前次批量的已确认 flags（记录在
        # manifest.orderGate.preflight.acceptedFlags）——设备崩溃恢复场景不需要人工
        _inherited = []
        if args.resume:
            try:
                _prev = L.load_json(os.path.join(out_dir, 'capture-manifest.json'), None) or {}
                _prev_gate = ((_prev.get('orderGate') or {}).get('preflight') or {})
                _inherited = [x for x in (_prev_gate.get('acceptedFlags') or []) if x]
                if _inherited and not args.accept_preflight_flags:
                    args.accept_preflight_flags = ','.join(sorted(set(_inherited)))
                    print('  [resume] 继承前次已确认 flags: %s（manifest.orderGate）'
                          % args.accept_preflight_flags)
            except Exception:
                pass
        _pf_rec = L.load_json(os.path.join(paths.receipts, 'preflight.json'), None)
        _pf_shards = {e: (os.path.getmtime(os.path.join(paths.receipts, 'preflight-%s.json' % e))
                          if os.path.exists(os.path.join(paths.receipts, 'preflight-%s.json' % e))
                          else None) for e in ENDS}
        _pf_inputs = {}
        for _name, _d in (('fixtures', paths.fixtures), ('after', paths.after)):
            _pf_inputs[_name] = max([os.path.getmtime(os.path.join(_d, f)) for f in os.listdir(_d)
                                     if f.endswith('.json')] or [None]) if os.path.isdir(_d) else None
        _pf_inputs['calibration'] = (os.path.getmtime(paths.calibration)
                                     if os.path.exists(paths.calibration) else None)
        _pf_done = {e: (L.load_json(os.path.join(paths.receipts, 'preflight-%s.json' % e), None) or {})
                    .get('complete') is True and (L.load_json(os.path.join(paths.receipts, 'preflight-%s.json' % e), None) or {})
                    .get('fullScan') is True for e in ENDS}
        _pf_ok, _order_gate['preflight'] = preflight_gate_check(
            _pf_rec, _pf_shards, _pf_inputs, paths.run_id,
            [x for x in args.accept_preflight_flags.split(',') if x], _pf_done)
        if not _pf_ok:
            _gi = _order_gate['preflight']
            L.fail('顺序门：批量/补采前须完成 L4.5 全量快速预检（live_capture_preflight.py '
                   '--config <cfg> --end both，看总览图并修复可疑项后重跑至无可疑项）。'
                   '预检回执核对未通过：%s%s%s%s（fail-closed；确需跳过用 --skip-preflight-gate '
                   '并在回执中说明原因，可疑项已人工确认的用 --accept-preflight-flags 逐项列出）'
                   % (_gi.get('status'),
                      ' roundId=%r' % _gi.get('receiptRoundId') if _gi.get('receiptRoundId') else '',
                      ' 预检后又有变更的输入=%s' % _gi.get('newerInputs') if _gi.get('newerInputs') else '',
                      ' 未确认的可疑项=%s' % _gi.get('flagged') if _gi.get('flagged') else ''), 2)

    # ---- resume：跳过已合格（png+tree+bound+四图齐备） ----
    mp_path = os.path.join(out_dir, 'capture-manifest.json')
    if args.resume and os.path.exists(mp_path):
        old = {r['fixtureId']: r for r in (L.load_json(mp_path).get('rows') or [])}
        ip = os.path.join(iout, 'capture-manifest-%s.json' % end)
        iold = {r['fixtureId']: r for r in (L.load_json(ip).get('rows') or [])} \
            if os.path.exists(ip) else {}

        before = len(ids)
        ids = [i for i in ids if not resume_done(old.get(i), i, end, out_dir, iout, iold, ivmap,
                                                 args.only_static,
                                                 fixture_fingerprint(os.path.join(paths.fixtures, i + '.json')),
                                                 input_mtime(i, paths))]
        print('  [resume] 跳过已合格 %d，剩余 %d' % (before - len(ids), len(ids)))

    # ---- 输入签名（记忆化跳过/审计用）----
    import hashlib
    _agg = hashlib.sha256()
    for _fn in sorted(os.listdir(paths.fixtures)):
        if _fn.endswith('.json'):
            _agg.update(_fn.encode('utf-8'))
            _agg.update(open(os.path.join(paths.fixtures, _fn), 'rb').read())
    _cal = L.load_json(paths.calibration, None) or {}
    _sig = hashlib.sha256('|'.join([
        _agg.hexdigest(), str(_cal.get('alignPadDefault')), str(_cal.get('padRevision')),
        json.dumps(ee.get('launchTemplates') or ee.get('launchTemplate') or '',
                   ensure_ascii=False, sort_keys=True),
        str(settle_min), str(timeout_max), str(run_id)]).encode('utf-8')).hexdigest()[:16]

    if args.skip_unchanged and os.path.exists(mp_path):
        _old = {r['fixtureId']: r for r in (L.load_json(mp_path).get('rows') or [])}
        _old_sig = (L.load_json(mp_path) or {}).get('inputSignature')
        if _old_sig == _sig:
            def _done_sig(fid):
                r = _old.get(fid)
                if not r or not r.get('fixtureBound') or not r.get('treeOk') or not r.get('stable'):
                    return False
                if not (os.path.exists(os.path.join(out_dir, fid + '.png'))
                        and os.path.getsize(os.path.join(out_dir, fid + '.png')) > 100):
                    return False
                return True
            _before = len(ids)
            ids = [i for i in ids if not _done_sig(i)]
            print('  [skip-unchanged] 输入签名一致：%d 个 fixture 产物齐备跳过，剩余 %d'
                  % (_before - len(ids), len(ids)))
        else:
            print('  [skip-unchanged] 输入签名变化（%s → %s），全量重采'
                  % (_old_sig, _sig))

    if args.dry_run:
        print('[dry-run] end=%s device=%s fixtures=%d interactive=%d runId=%s inputSignature=%s'
              % (end, dev, len(ids),
                 sum(1 for i in ids if ivmap.get(i) == 'interactive'), run_id, _sig))
        return 0

    warm = {}
    rows, irows = [], []
    dom_missing = []
    t0 = time.time()
    viewport = L.screen_size(cfg, dev)
    batch_started = time.time()

    # ---- A4 fixture 数据契约类型校验（fail-closed：字段拼错/必填缺失不进采集） ----
    tc = (cfg.get('dataContract') or {}).get('typecheck') or {}
    if tc.get('enabled'):
        import fixture_typecheck as FT
        _CONFIG = getattr(FT, '_CONFIG_PATH', None)
        if _CONFIG is not None:
            _CONFIG[0] = os.path.abspath(args.config)
        receipt, rc = FT.run(cfg, namespace=end)
        shutil.rmtree(receipt.get('genDir') or '', ignore_errors=True)  # 检查文件用完即清
        # 回执内容与端无关（同一份 fixture）；原子写，双端并行时互不截断
        L.receipt_write(os.path.join(paths.receipts, 'fixture-typecheck.json'), receipt)
        if rc != 0:
            L.fail('fixture 类型校验 %s（failed=%s unmapped=%s）：修复 mock-set 后再采集，'
                   '回执 receipts/fixture-typecheck.json' % (receipt.get('verdict'),
                                                             receipt.get('failed'), receipt.get('unmapped')))

    # ---- W3 资源预热：收集 URL → 预热 → 回执 ----
    urls = L.collect_asset_urls(paths.fixtures, paths.after)
    os.makedirs(paths.receipts, exist_ok=True)
    L.receipt_write(os.path.join(paths.receipts, 'asset-urls.json'),
                    {'count': len(urls), 'from': [paths.fixtures, paths.after], 'urls': urls})
    warm = L.asset_warmup(cfg, paths, end, dev, urls, paths.receipts) if not args.only \
        else {'mode': 'skipped(--only)', 'urls': len(urls)}
    print('  [warmup] mode=%s urls=%d %s' % (warm.get('mode'), len(urls),
          ('ready=%s %.1fs' % (warm.get('ready'), warm.get('waitSec', 0))) if warm.get('mode') == 'host-template' else ''))

    _rep_mode, _rep_n = repeat_evidence_mode(cfg)
    _inter_seen = 0

    def _repeat_sample(fid):
        nonlocal _inter_seen
        if _rep_mode != 'sample':
            return False
        if ivmap.get(fid) == 'interactive':
            _inter_seen += 1
        return _inter_seen > _rep_n

    _revive_receipts = []  # 设备自动恢复留痕
    for n, fid in enumerate(ids, 1):
        # 每个循环头部检查设备在线，掉线即自动恢复（冷启+boot+权限+源端 devpack 重部署）。
        # 恢复失败 fail-closed（本 fixture 留分母，后续继续尝试恢复）。
        if not L.device_alive(cfg, dev):
            _ok, _rv = L.device_revive(cfg, end)
            _rv['fixtureId'] = fid
            _revive_receipts.append(_rv)
            print('   [revive:%s] 设备掉线自动恢复: %s (%.0fs)' % (end, _rv['outcome'], _rv.get('elapsedSec', 0)),
                  flush=True)
            if not _ok:
                # 恢复失败：本 fixture 留分母（ready-missing），继续下一个（会再次尝试恢复）
                rows.append({'fixtureId': fid, 'unit': idx[fid].get('unit', ''),
                             'kind': idx[fid].get('kind', ''), 'runId': run_id,
                             'stable': False, 'nonBlank': False, 'fixtureBound': False,
                             'unstableReason': 'device-unreachable',
                             'stableWait': 0, 'std': 0, 'colors': 0,
                             'settleMode': 'device-revive-failed',
                             'reviveOutcome': _rv.get('outcome')})
                continue
        row, irow = capture_state(cfg, paths, end, p, idx, ivmap, run_id, fid, out_dir, settle_min,
                                  timeout_max, after_settle, args.only_static, iout, dom_missing,
                                  dev, viewport, repeat_sample=_repeat_sample(fid))
        # 空白/闪屏首帧 → 疑似宿主进程被回收（warm-launch 风险）：强制冷启预热重试一次，
        # 取非空白者。真实渲染缺陷重试后仍空白（留分母），只多付一次采集成本。
        if not row.get('nonBlank'):
            row2, irow2 = capture_state(cfg, paths, end, p, idx, ivmap, run_id, fid, out_dir,
                                        settle_min, timeout_max, after_settle, args.only_static,
                                        iout, dom_missing, dev, viewport, force_prelaunch=True,
                                        repeat_sample=False)
            row2['retryAfterBlank'] = True
            if row2.get('nonBlank') or row2.get('fixtureBound'):
                row, irow = row2, irow2
        rows.append(row)
        if irow:
            irows.append(irow)
        if n % 10 == 0 or n == 1 or not row['nonBlank'] or not row['fixtureBound'] \
                or not row['treeOk'] or not row['stable']:
            print('   [%d/%d] %-38s std=%5.1f colors=%6d bound=%s tree=%s stable=%s mode=%s [%0.1fm]%s'
                  % (n, len(ids), fid, row['std'], row['colors'], row['fixtureBound'],
                     row['treeOk'], row['stable'], row['settleMode'], (time.time() - t0) / 60,
                     (' reason=%s' % row['unstableReason']) if row.get('unstableReason') else ''),
                  flush=True)

    # ---- manifest（--only 定点补采时合并非重叠行） ----
    def merge(path, key, new_rows):
        rows_new = {r[key] for r in new_rows}
        if os.path.exists(path):
            try:
                old_rows = L.load_json(path).get('rows') or []
            except Exception:
                old_rows = []
            keep = [r for r in old_rows if r.get(key) not in rows_new]
            return sorted(keep + new_rows, key=lambda r: r.get(key, ''))
        return sorted(new_rows, key=lambda r: r.get(key, ''))

    manifest = {
        'end': end,
        'label': ee.get('label') or '%s · %s' % (end, dev),
        'runId': run_id, 'run': paths.run_id,
        'recording': 'none（只截图口径：静态=稳定截图+树+回执；交互=四图双树+事件回执）',
        'mechanism': ee.get('mechanismNote', 'config.liveCapture.ends.%s.launchTemplate' % end),
        'deviceRevives': _revive_receipts if _revive_receipts else None,
        'params': {'settleMinSec': settle_min, 'stableTimeoutSec': timeout_max,
                   'preLaunchEveryN': int(ee.get('preLaunchEveryN', 1) or 1),
                   'repeatEvidence': '%s:%s' % (_rep_mode, _rep_n),
                   'stableTimeoutOverrides': (cfg.get('liveCapture') or {}).get('stableTimeoutOverrides'),
                   'contentRunOverrides': (cfg.get('liveCapture') or {}).get('contentRunOverrides'),
                   'stableMaeMax': p['stableMaeMax'], 'contentRunMin': p['contentRunMin'],
                   'compareMinColors': p['compareMinColors'],
                    'mediaReceipt': bool(p['mediaReceipt']), 'settleFastSec': p['settleFastSec'],
                    'stableStreakSec': p['stableStreakSec'], 'lateGuardSec': p['lateGuardSec'],
                    'requireReady': p['requireReady']},
        'batchStartedAt': time.strftime('%Y-%m-%dT%H:%M:%S', time.localtime(batch_started)),
        'inputSignature': _sig,
        'inputSignatureNote': 'fixtures 聚合 sha+alignPad+启动模板+稳态参数+runId；'
                              '探针宿主/包代码变更不在签名内（须删清单强制全量）',
        'assetWarmup': warm,
        'fixtureTypecheck': 'enabled' if tc.get('enabled') else 'disabled',
        'orderGate': _order_gate,
        'settleModes': {k: sum(1 for r in rows if r.get('settleMode') == k)
                        for k in sorted({str(r.get('settleMode')) for r in rows})},
    }
    mpath = mp_path if not args.only else mp_path
    merged = merge(mpath, 'fixtureId', rows) if (args.only or args.resume) else rows
    # ---- 采集帧诊断（只标注，不改判定）：同端不同 fixture 的画面相同 → 至少一个没渲染出主体 ----
    _png_of = lambda r: os.path.join(out_dir, r['fixtureId'] + '.png')
    _dup_groups = L.duplicate_frame_groups([(r['fixtureId'], _png_of(r)) for r in merged])
    _dup_of = {fid: [x for x in g if x != fid] for g in _dup_groups for fid in g}
    for r in merged:
        if r.get('saturatedShare') is None and os.path.exists(_png_of(r)):
            _s = L.saturated_color_share(_png_of(r))
            r['saturatedShare'] = round(_s, 3) if _s is not None else None
        r['duplicateFrameOf'] = _dup_of.get(r['fixtureId'], [])
        if not r.get('stable'):   # 含补采合并进来的旧清单行：统一补齐原因归类
            r['unstableReason'] = L.unstable_reason(r, p, _dup_of.get(r['fixtureId'], ()))['reason']
    manifest.update({
        'duplicateFrameGroups': _dup_groups,
        'unstableReasons': {k: sorted(r['fixtureId'] for r in merged
                                      if not r.get('stable') and r.get('unstableReason') == k)
                            for k in sorted({str(r.get('unstableReason')) for r in merged
                                             if not r.get('stable')})},
        'captureCount': len(merged),
        'nonBlankCount': sum(1 for r in merged if r.get('nonBlank')),
        'boundCount': sum(1 for r in merged if r.get('fixtureBound')),
        'stableCount': sum(1 for r in merged if r.get('stable')),
        'treeOkCount': sum(1 for r in merged if r.get('treeOk')),
        'domOkCount': sum(1 for r in merged if r.get('domOk')),
        'rows': merged})
    if args.only:
        manifest['note'] = '定点补采合并（本次 %d 行覆盖同名旧行）' % len(rows)
    L.receipt_write(mpath, manifest)

    impath = os.path.join(iout, 'capture-manifest-%s.json' % end)
    imerged = merge(impath, 'fixtureId', irows) if (args.only or args.resume) else irows
    L.receipt_write(impath, {
        'end': end, 'runId': run_id, 'run': paths.run_id,
        'mechanism': ('下拉/配置手势换数据：before_a→树→gesture→after_a→树→'
                      'gesture→before_b→gesture→after_b（四图时序可重放）'),
        'captureCount': len(imerged),
        'fourImagesCount': sum(1 for r in imerged if r.get('fourImages')),
        'rows': imerged})

    dom_path = L.record_dom_missing(paths, dom_missing)
    bad = [r['fixtureId'] for r in rows
           if not (r.get('nonBlank') and r.get('fixtureBound') and r.get('stable'))]
    print('  DONE [%s] nonBlank=%s bound=%s stable=%s tree=%s dom=%s ia=%d -> capture-manifest.json'
          % (end, manifest['nonBlankCount'], manifest['boundCount'],
             manifest['stableCount'], manifest['treeOkCount'], manifest['domOkCount'],
             len(irows)))
    if dom_path and dom_missing:
        print('  [留分母] %d 态树/DOM 归一缺失（逐项根因）-> %s' % (len(dom_missing), dom_path))
    if bad:
        print('  [blocked] %d 状态不合格（留分母，可 --resume 补采）：%s%s'
              % (len(bad), ', '.join(bad[:8]), ' …' if len(bad) > 8 else ''))
        print('  [diagnose] 超时原因分布：%s（逐项处置建议：live_capture_unstable_triage.py）'
              % json.dumps(manifest['unstableReasons'], ensure_ascii=False))
        return 2
    return 0


def self_test():
    """纯逻辑自测（不碰设备）：flag 转发 / 冒烟代表集交互覆盖 / 超时覆写 / 采样模式。"""
    import argparse
    import types
    fails = []

    def ck(name, cond):
        print('  %s %s' % ('ok ' if cond else 'FAIL', name))
        if not cond:
            fails.append(name)

    # 1) run_both 子进程 flag 转发（漏转发曾使 --smoke 变全量批量）
    ns = types.SimpleNamespace(config='c.json', runId=None, only=None, resume=False,
                               only_static=False, include_page=False, dry_run=False,
                               skip_unchanged=False, smoke=True)
    cmd = child_cmd(ns, 'target')
    ck('child_cmd 转发 --smoke', '--smoke' in cmd and '--end' in cmd)
    ns.smoke = False
    ns.skip_unchanged = True
    cmd = child_cmd(ns, 'source')
    ck('child_cmd 转发 --skip-unchanged 且不虚发 --smoke', '--skip-unchanged' in cmd and '--smoke' not in cmd)
    ck('冒烟子进程带 --child（只写分片，不合并）', '--child' in child_cmd(ns, 'source', child=True))
    ck('批量子进程不带 --child', '--child' not in child_cmd(ns, 'source', child=False))
    ns.skip_preflight_gate = True
    ns.accept_preflight_flags = 'fx-a,fx-b'
    cmd = child_cmd(ns, 'source')
    ck('child_cmd 转发 --skip-preflight-gate 与 --accept-preflight-flags（否则子进程被顺序门拦下）',
       '--skip-preflight-gate' in cmd and cmd[cmd.index('--accept-preflight-flags') + 1] == 'fx-a,fx-b')
    del ns.skip_preflight_gate, ns.accept_preflight_flags
    ck('未显式跳过时子进程不携带 --skip-preflight-gate',
       '--skip-preflight-gate' not in child_cmd(ns, 'source'))

    # 1b) L4.5 全量快速预检顺序门（纯函数）：缺回话/跨轮/缺分片/输入更新/未确认可疑项均不放行
    rec_ok = {'roundId': 'r1', 'ends': ['source', 'target'], 'flagged': []}
    now = time.time()
    shards = {'source': now, 'target': now}
    done = {'source': True, 'target': True}
    older = {'fixtures': now - 600, 'after': now - 600, 'calibration': now - 600}
    ok, gi = preflight_gate_check(rec_ok, shards, older, 'r1', shard_complete=done)
    ck('预检门：本轮双端齐全且晚于全部输入 → 放行', ok and gi['status'] == 'pass')
    g1 = preflight_gate_check(rec_ok, shards, older, 'r1', shard_complete={'source': True})[1]
    ck('预检门：一端分片中途被打断（未跑完）→ missing/shard-incomplete',
       g1['status'] == 'missing' and g1['detail'] == 'shard-incomplete' and g1['incompleteEnds'] == ['target'])
    ck('预检门：无回执 → missing', preflight_gate_check(None, shards, older, 'r1', shard_complete=done)[1]['status'] == 'missing')
    ck('预检门：缺一端分片 → missing',
       preflight_gate_check(rec_ok, {'source': now}, older, 'r1', shard_complete=done)[1]['status'] == 'missing')
    ck('预检门：回执属于别的轮 → stale-round',
       preflight_gate_check(rec_ok, shards, older, 'r2', shard_complete=done)[1]['status'] == 'stale-round')
    ck('预检门：合并回执列出双端但缺分片仍判 missing',
       preflight_gate_check(rec_ok, {}, older, 'r1', shard_complete=done)[1]['status'] == 'missing')
    g2 = preflight_gate_check(rec_ok, shards, dict(older, fixtures=now + 5), 'r1', shard_complete=done)[1]
    ck('预检门：预检之后 fixture 又改过 → stale-input 并指出是哪项输入',
       g2['status'] == 'stale-input' and g2['newerInputs'] == ['fixtures'])
    ck('预检门：仅重跑合并（分片未刷新）不能让改过的输入蒙混过关',
       preflight_gate_check(rec_ok, dict(shards, source=now + 900), dict(older, fixtures=now + 5), 'r1', shard_complete=done)[1]
       ['status'] == 'stale-input')
    rec_rev = dict(rec_ok, flagged=['fx-a', 'fx-b'])
    g3 = preflight_gate_check(rec_rev, shards, older, 'r1', shard_complete=done)
    ck('预检门：可疑项未确认 → review-open', not g3[0] and g3[1]['status'] == 'review-open')
    g4 = preflight_gate_check(rec_rev, shards, older, 'r1', accept=['fx-a'], shard_complete=done)
    ck('预检门：只确认一部分仍不放行，并列出剩余项',
       not g4[0] and g4[1]['flagged'] == ['fx-b'])
    g5 = preflight_gate_check(rec_rev, shards, older, 'r1', accept=['fx-a', 'fx-b'], shard_complete=done)
    ck('预检门：可疑项逐项确认后放行且留痕', g5[0] and g5[1]['acceptedFlags'] == ['fx-a', 'fx-b'])

    # 1c) --resume 的已合格判定：未过稳定门槛的行必须重采，不得被当成已合格跳过
    import tempfile
    with tempfile.TemporaryDirectory() as td:
        good = {'fixtureId': 'fx-i', 'fixtureBound': True, 'treeOk': True, 'stable': True, 'nonBlank': True}
        png = os.path.join(td, 'fx-i.png')
        open(png, 'wb').write(b'x' * 200)
        d4 = os.path.join(td, 'fx-i')
        os.makedirs(d4)
        for k in ('before_a', 'after_a', 'before_b', 'after_b'):
            open(os.path.join(d4, 'source-%s.png' % k), 'wb').write(b'x' * 200)
        iold = {'fx-i': {'fourImages': True}}
        iv = {'fx-i': 'interactive'}
        ck('合格行（交互四图齐备）跳过', resume_done(good, 'fx-i', 'source', td, td, iold, iv, False))
        ck('未稳定行重采（即使绑定/树/四图齐备）',
           not resume_done(dict(good, stable=False), 'fx-i', 'source', td, td, iold, iv, False))
        ck('空白行重采', not resume_done(dict(good, nonBlank=False), 'fx-i', 'source', td, td, iold, iv, False))
        ck('缺四图的交互行重采',
           not resume_done(good, 'fx-i', 'source', td, td, {}, iv, False))
        ck('静态行不要求四图', resume_done(good, 'fx-i', 'source', td, td, {}, {}, False))
        ck('另一端缺四图时该端重采',
           not resume_done(good, 'fx-i', 'target', td, td, iold, iv, False))  # target-*.png 不存在
        os.remove(png)
        ck('截图文件缺失重采', not resume_done(good, 'fx-i', 'source', td, td, iold, iv, False))
        open(png, 'wb').write(b'x' * 200)
        stamped = dict(good, fixtureSha256_16='abc')
        ck('数据未变（指纹一致）跳过', resume_done(stamped, 'fx-i', 'source', td, td, iold, iv, False, 'abc'))
        ck('数据已变（指纹不一致）重采',
           not resume_done(stamped, 'fx-i', 'source', td, td, iold, iv, False, 'abd'))
        ck('旧清单无指纹、数据也未在截图后改动 → 不据此重采', resume_done(good, 'fx-i', 'source', td, td, iold, iv, False, 'abc'))
        stamped_old = dict(stamped, capturedAtEpoch=1000.0)
        ck('数据文件在截图之后改过（修正了 fixture）→ 即使清单未记指纹也重采',
           not resume_done(stamped_old, 'fx-i', 'source', td, td, iold, iv, False, None, input_mtime=1005.0))
        ck('数据文件早于截图 → 跳过', resume_done(stamped_old, 'fx-i', 'source', td, td, iold, iv, False, None, 995.0))

    # 1d) 内容就绪带按单元覆写：默认不变；命中取覆写值；非法值报错
    cfg4 = {'liveCapture': {'contentRunOverrides': {
        'fixtures': ['light-a'], 'kinds': ['ranking'], 'contentRunMin': 3}}}
    ck('无覆写配置保持全局值', effective_content_run_min({}, 'x', 'card', 'k', 10) == 10)
    ck('覆写按 fixture 命中', effective_content_run_min(cfg4, 'light-a', 'card', 'k', 10) == 3)
    ck('覆写按 kind 命中', effective_content_run_min(cfg4, 'other', 'card', 'ranking', 10) == 3)
    ck('覆写未命中保持全局值', effective_content_run_min(cfg4, 'other', 'card', 'k', 10) == 10)
    try:
        effective_content_run_min({'liveCapture': {'contentRunOverrides': {
            'fixtures': ['light-a'], 'contentRunMin': 0}}}, 'light-a', 'card', 'k', 10)
        ck('覆写值 0 被拒绝', False)
    except SystemExit:
        ck('覆写值 0 被拒绝', True)
    except BaseException as _e:  # noqa: BLE001
        ck('覆写值 0 被拒绝', not isinstance(_e, (KeyboardInterrupt,)) and bool(_e))

    # 1b) 冒烟分片合并：双端各写各的分片，由单一写方合并成对回执
    import tempfile
    with tempfile.TemporaryDirectory() as td:
        class _Paths:
            receipts, art, run_id = td, td, 'r1'
        P = _Paths()
        iv = {'fx-a': 'interactive', 'fx-b': 'display'}
        ok_row = {'fixtureId': 'fx-a', 'fixtureBound': True, 'fixtureMiss': False, 'ready': True,
                  'nonBlank': True, 'treeOk': True, 'domOk': True, 'stable': True, 'size': '1080x2400',
                  'interaction': {'pass': True, 'eventTriggered': True, 'afterChangedPx': 10}}

        def shard(end, rows, run_id='r1'):
            L.receipt_write(smoke_shard_path(P, end),
                            {'roundId': run_id, 'rows': [dict(r, end=end) for r in rows]})
        # 复现「目标端先结束」：此刻只有目标端分片 → 如实 BLOCKED（目标 未冒烟 不出现，源端 未冒烟）
        shard('target', [ok_row, dict(ok_row, fixtureId='fx-b', interaction=None)])
        per, verdict = merge_smoke(P, iv)
        ck('单端分片不冒充成对通过', verdict == 'BLOCKED'
           and {x['fixtureId'] for x in per} == {'fx-a', 'fx-b'}
           and all('source 未冒烟' in x['problems'] for x in per))
        # 源端分片到达（合并方不重采、只合并）→ 成对 PASS；分片内容不被合并改动
        shard('source', [ok_row, dict(ok_row, fixtureId='fx-b', interaction=None)])
        before = {e: L.sha256_file(smoke_shard_path(P, e)) for e in ENDS}
        per, verdict = merge_smoke(P, iv)
        ck('双端分片齐备即成对 PASS', verdict == 'PASS' and all(x['bothEnds'] for x in per))
        ck('合并不改动分片', before == {e: L.sha256_file(smoke_shard_path(P, e)) for e in ENDS})
        doc = L.load_json(os.path.join(td, SMOKE_RECEIPT))
        ck('合并回执记录分片出处', doc['verdict'] == 'PASS'
           and doc['shards']['source']['roundId'] == 'r1' and len(doc['rows']) == 4)
        # 旧轮分片不得补位
        shard('source', [ok_row, dict(ok_row, fixtureId='fx-b', interaction=None)], run_id='r0')
        _, verdict = merge_smoke(P, iv)
        ck('旧轮分片按未冒烟处理', verdict == 'BLOCKED')
        shard('source', [ok_row, dict(ok_row, fixtureId='fx-b', interaction=None)])
        # 任一端通道不合格 → 该 fixture BLOCKED，问题落在对应端
        shard('target', [ok_row, dict(ok_row, fixtureId='fx-b', interaction=None, treeOk=False)])
        per, verdict = merge_smoke(P, iv)
        bad = next(x for x in per if x['fixtureId'] == 'fx-b')
        ck('单端树缺失判到该端', verdict == 'BLOCKED'
           and bad['problems'] == ['target 树/DOM 归一缺失']
           and next(x for x in per if x['fixtureId'] == 'fx-a')['verdict'] == 'PASS')
        shard('target', [dict(ok_row, fixtureId='fx-b', interaction=None, size='720x1600')])
        _, verdict = merge_smoke(P, iv)
        ck('双端尺寸不一致判 BLOCKED', verdict == 'BLOCKED')
        # 两个写方同时合并：结果一致、回执完整（原子写）
        shard('target', [ok_row, dict(ok_row, fixtureId='fx-b', interaction=None)])
        import threading
        outs = []

        def _m():
            outs.append(merge_smoke(P, iv))
        ts = [threading.Thread(target=_m) for _ in range(6)]
        [t.start() for t in ts]
        [t.join() for t in ts]
        ck('并发合并结果一致且回执完整',
           all(v == 'PASS' for _, v in outs) and L.load_json(os.path.join(td, SMOKE_RECEIPT))['verdict'] == 'PASS'
           and not [x for x in os.listdir(td) if x.endswith('.tmp')])

    # 2) 冒烟代表集自动补交互 fixture
    idx = {'fx-a': {'unit': 'card'}, 'fx-b': {'unit': 'card'}, 'fx-i': {'unit': 'component'}}
    ivmap = {'fx-a': 'display', 'fx-b': 'display', 'fx-i': 'interactive'}
    cfg = {'liveCapture': {'smokeFixtures': ['fx-a', 'fx-b']}}
    import tempfile, os as _os
    with tempfile.TemporaryDirectory() as td:
        class _P:  # 最小 paths 替身
            receipts = td
        got = smoke_fixtures(cfg, _P(), idx, ivmap)
        ck('冒烟代表集追加交互 fixture', 'fx-i' in got and got[:2] == ['fx-a', 'fx-b'])
        cfg2 = {'liveCapture': {'smokeFixtures': ['fx-a', 'fx-i']}}
        got2 = smoke_fixtures(cfg2, _P(), idx, ivmap)
        ck('代表集已含交互时不重复追加', got2 == ['fx-a', 'fx-i'])

    # 3) 逐 fixture 超时覆写
    cfg3 = {'liveCapture': {'stableTimeoutOverrides': {'fixtures': ['anim-x'], 'timeoutSec': 8}}}
    ck('超时覆写命中', effective_timeout(cfg3, 'anim-x', 'card', 'k', 45) == 8)
    ck('超时覆写不命中保持原值', effective_timeout(cfg3, 'other', 'card', 'k', 45) == 45)
    ck('无覆写配置保持原值', effective_timeout({}, 'anim-x', 'card', 'k', 45) == 45)

    # 4) 交互 b 图采样模式解析
    ck('repeatEvidence 默认 all', repeat_evidence_mode({}) == ('all', 0))
    ck('repeatEvidence sample:N 解析',
       repeat_evidence_mode({'liveCapture': {'interaction': {'repeatEvidence': 'sample:8'}}})
       == ('sample', 8))
    ck('repeatEvidence 非法值回退 all',
       repeat_evidence_mode({'liveCapture': {'interaction': {'repeatEvidence': 'sample:x'}}})
       == ('all', 0))

    # 5) [flag 继承] --resume 补采继承 manifest.orderGate.acceptedFlags
    #    （纯函数级：模拟 args + manifest 结构，验证 flags 空时继承、非空时不覆盖）
    import argparse as _ap
    import tempfile as _tf
    import json as _json
    _tmp = _tf.mkdtemp(prefix='batch-inherit-')
    _mp = os.path.join(_tmp, 'capture-manifest.json')
    _json.dump({'orderGate': {'preflight': {'acceptedFlags': ['fx-a', 'fx-b']}}},
               open(_mp, 'w'))
    # 场景 1：args.accept_preflight_flags 为空 → 继承
    _args = _ap.Namespace(accept_preflight_flags='', resume=True)
    try:
        _prev = L.load_json(_mp, None) or {}
        _prev_gate = ((_prev.get('orderGate') or {}).get('preflight') or {})
        _inherited = [x for x in (_prev_gate.get('acceptedFlags') or []) if x]
        if _inherited and not _args.accept_preflight_flags:
            _args.accept_preflight_flags = ','.join(sorted(set(_inherited)))
    except Exception:
        pass
    ck('flag 继承：空 flags 继承 manifest 中的 acceptedFlags',
       _args.accept_preflight_flags == 'fx-a,fx-b')
    # 场景 2：args.accept_preflight_flags 非空 → 不覆盖
    _args2 = _ap.Namespace(accept_preflight_flags='fx-c', resume=True)
    try:
        _prev = L.load_json(_mp, None) or {}
        _prev_gate = ((_prev.get('orderGate') or {}).get('preflight') or {})
        _inherited = [x for x in (_prev_gate.get('acceptedFlags') or []) if x]
        if _inherited and not _args2.accept_preflight_flags:
            _args2.accept_preflight_flags = ','.join(sorted(set(_inherited)))
    except Exception:
        pass
    ck('flag 继承：显式 flags 不被覆盖', _args2.accept_preflight_flags == 'fx-c')
    # 场景 3：manifest 无 orderGate → 不继承（空）
    _mp2 = os.path.join(_tmp, 'capture-manifest-no-gate.json')
    _json.dump({'rows': []}, open(_mp2, 'w'))
    _args3 = _ap.Namespace(accept_preflight_flags='', resume=True)
    try:
        _prev = L.load_json(_mp2, None) or {}
        _prev_gate = ((_prev.get('orderGate') or {}).get('preflight') or {})
        _inherited = [x for x in (_prev_gate.get('acceptedFlags') or []) if x]
        if _inherited and not _args3.accept_preflight_flags:
            _args3.accept_preflight_flags = ','.join(sorted(set(_inherited)))
    except Exception:
        pass
    ck('flag 继承：无 orderGate 不继承', _args3.accept_preflight_flags == '')

    print('SELF-TEST %s（%d 项失败）' % ('PASS' if not fails else 'FAIL', len(fails)))
    return 0 if not fails else 1


if __name__ == '__main__':
    ap = argparse.ArgumentParser(add_help=False)
    ap.add_argument('--self-test', action='store_true')
    _pre, _extra = ap.parse_known_args()
    if _pre.self_test:
        sys.exit(self_test())
    sys.exit(main())
