#!/usr/bin/env python3
"""瞬态录屏采集（video-channel transient 协议；契约 references/video-channel-transient-protocol.md §3）。

用途：toast / 定时消失弹窗 / 瞬态指示器类的 N 段重复录屏取证——这类状态在稳态截图
中不可见或不可全（behaviorClass=transient），只有录屏可证。

协议（每端 × N 段重复）：
  1. 冷触发：am force-stop 宿主（模块级一次性标志归零）；
     瞬态组件的 KV 频控由隔离探针宿主启动时预清（宿主契约，见 live-capture-preparation）。
  2. 每段：logcat 清 → 起 screenrecord（后台，--time-limit）→ log -t X2X_EVAL_VID_START
     打录屏起点标记（与回执同钟域，免设备-主机钟同步）→ launch（extra
     videoMode=1：探针宿主把瞬态定时器切生产典型值）→ 等录屏自然结束 → pull。
  3. 锚：EVAL_INPUT / EVAL_READY 回执时间戳 → 事件锚
     （video_metrics.py 锚对齐消费）。
  4. 收敛判据：段结构一致（闭合形态相同；目标端 N 段都"永不消失"也是收敛——
     缺失瞬态生命周期这一发现本身可复现）+ appear 的 READY 相对位置差 ≤ 2 帧
     + 闭合段 duration 极差 ≤ 1 抽帧行。

产物：ends/<end>/<fid>.mp4（主段 r1）、<fid>#r2/#rN.mp4（重复段留证）、
ends/<end>/<fid>.video-anchors.json（锚 + 各段窗口 + 收敛统计）。
不伪造任何数值——窗口与锚全部来自实测（energy 曲线 + logcat 时间戳）。

用法：
  python3 live_capture_transient.py --config <eval-config.json> --fid comp-xxx-1
      [--repeats 3] [--record-sec 10] [--runId r1] [--end source|target|both]
退出码：0=双端全部段采集完成 / 1=错误（设备/回执缺失时如实失败，不冒充）。
"""
import argparse
import json
import os
import re
import shlex
import subprocess
import sys
import time

SCRIPT_DIR = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, SCRIPT_DIR)
import live_capture_lib as L  # noqa: E402
import video_metrics as VM  # noqa: E402

# 锚标签：探针宿主/探针页都发的回执（INPUT=fixture 绑定，READY=渲染就绪）
ANCHOR_TOKENS = ('EVAL_INPUT', 'EVAL_READY')
START_TAG = 'X2X_EVAL_VID_START'
TS_RE = re.compile(r'^(\d{2}-\d{2}) (\d{2}):(\d{2}):(\d{2})\.(\d{3})')


def ts_ms(line):
    """logcat 行首时间戳 → 当日毫秒（与录屏起点标记同钟域差分用）。"""
    m = TS_RE.match(line)
    if not m:
        return None
    _, h, mnt, s, ms = m.groups()
    return ((int(h) * 60 + int(mnt)) * 60 + int(s)) * 1000 + int(ms)


def adb(cfg, dev, *args, timeout=60):
    return L.adb_sh(cfg, dev, 'shell ' + ' '.join(args), timeout=timeout)


def parse_anchor_doc(txt):
    """logcat → {videoStartMs, anchors: [{label, tsMs}]}（每段独立解析）。"""
    start_ms, anchors = None, []
    for line in txt.splitlines():
        t = ts_ms(line)
        if t is None:
            continue
        if START_TAG in line and start_ms is None:
            start_ms = t
        for tok in ANCHOR_TOKENS:
            if tok in line:
                anchors.append({'label': tok.replace('EVAL_', ''), 'tsMs': t})
                break
    return {'videoStartMs': start_ms, 'anchors': anchors[:6]}


def ready_sec_of(anchor_doc):
    """锚 → READY 相对录屏起点的秒数（无 READY 取最晚锚；无锚 None）。"""
    if not anchor_doc or anchor_doc.get('videoStartMs') is None:
        return None
    t0 = float(anchor_doc['videoStartMs'])
    anchors = [a for a in (anchor_doc.get('anchors') or []) if a.get('tsMs') is not None]
    if not anchors:
        return None
    ready = next((a for a in anchors if 'READY' in str(a.get('label'))), None)
    pick = ready or max(anchors, key=lambda a: a['tsMs'])
    return (float(pick['tsMs']) - t0) / 1000.0


def subject_box(cfg, paths, fid):
    """主体框（与静态通道同口径）：comparability-gate 回执 ownBox；缺失 None（全帧）。"""
    for p in (os.path.join(paths.receipts, 'comparability-gate.json'),
              os.path.join(paths.out_root, 'ends', 'receipts', 'comparability-gate.json')):
        try:
            rows = json.load(open(p, encoding='utf-8')).get('rows') or []
        except Exception:
            continue
        r = next((x for x in rows if x.get('state') == fid or x.get('fixtureId') == fid), None)
        if r:
            out = {}
            for e in ('source', 'target'):
                b = ((r.get(e) or {}).get('ownBox'))
                out[e] = (int(b['x']), int(b['y']),
                          int(b['x'] + b['w']), int(b['y'] + b['h'])) if b else None
            return out
    return {}


def host_package(cfg, end):
    """宿主包名（force-stop 冷触发用）：liveCapture.ends.<end>.hostPackage，缺省不冷启。"""
    return ((cfg.get('liveCapture') or {}).get('ends') or {}).get(end, {}).get('hostPackage')


def capture_end(cfg, paths, end, fid, repeats, record_sec, run_id):
    ee = L.end_cfg(cfg, end)
    dev = ee.get('device') or L.fail('liveCapture.ends.%s.device 缺失' % end)
    host = host_package(cfg, end)
    out_dir = paths.end_dir(end)
    os.makedirs(out_dir, exist_ok=True)
    boxes = subject_box(cfg, paths, fid)
    doc, windows = None, []
    for r in range(1, repeats + 1):
        if host:  # 冷触发：模块级一次性标志归零（KV 频控由探针宿主启动时预清）
            L.adb_sh(cfg, dev, 'shell am force-stop ' + host, timeout=30)
            time.sleep(2)
        L.logcat_clear(cfg, dev)
        remote = f'/data/local/tmp/tv-r{r}.mp4'
        rec = subprocess.Popen(
            ['adb', '-s', dev, 'shell', f'screenrecord --time-limit {record_sec} {remote}'],
            stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        adb(cfg, dev, 'log', '-t', START_TAG, f'r{r}', timeout=15)
        L.launch(cfg, paths, end, fid, unit='', run_id=run_id, extra={'videoMode': 1})
        rec.wait(timeout=record_sec + 15)
        local = os.path.join(out_dir, fid + ('.mp4' if r == 1 else f'#r{r}.mp4'))
        L.adb_sh(cfg, dev, f'pull {remote} {shlex.quote(local)}', timeout=120)
        adb(cfg, dev, 'rm', '-f', remote, timeout=20)
        txt = L.logcat_dump(cfg, end, dev)
        seg = parse_anchor_doc(txt)
        if r == 1:
            doc = seg
        rs = ready_sec_of(seg)
        w = VM.transient_metrics_for(local, boxes.get(end), rs)
        windows.append({'repeat': r, 'window': w,
                        'readySec': round(rs, 3) if rs is not None else None,
                        'durationSec': round(w[2], 3) if w and w[2] is not None else None})
        print(f'[{end}] r{r}: 窗口={w} ready={windows[-1]["readySec"]} '
              f'锚={len(seg["anchors"])} startMs={seg["videoStartMs"]}')
    if doc is None:
        L.fail(f'{end}: 无锚回执（EVAL_* 缺失——宿主通道未通，fail-closed）')
    durs = [w['durationSec'] for w in windows if w['durationSec'] is not None]
    closed = [bool(w['window'] and w['window'][1] is not None) for w in windows]
    appears_rel = [w['window'][0] - int(round((w['readySec'] or 0) * VM.EXTRACT_FPS))
                   for w in windows if w['window'] and w['readySec'] is not None]
    converged = (len(set(closed)) == 1
                 and (not appears_rel or (max(appears_rel) - min(appears_rel)) <= 2)
                 and (not closed[0] or (max(durs) - min(durs)) <= 1 / VM.EXTRACT_FPS))
    doc['repeats'] = windows
    doc['convergence'] = {'converged': converged,
                          'basis': ('段结构一致（闭合形态 + appear 的 READY 相对位置差 ≤ 2 帧）；'
                                    '闭合段 duration 极差 ≤ 1/EXTRACT_FPS'),
                          'durationRange': [min(durs), max(durs)] if durs else None,
                          'allUnclosed': not any(closed),
                          'appearRelative': appears_rel}
    out = os.path.join(out_dir, fid + '.video-anchors.json')
    L.receipt_write(out, doc)
    print(f'[{end}] 收敛={converged} → {out}')
    return doc


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument('--config', required=True)
    ap.add_argument('--fid', required=True, help='瞬态 fixture id（unit=component/group）')
    ap.add_argument('--end', default='both', choices=['source', 'target', 'both'])
    ap.add_argument('--repeats', type=int, default=3)
    ap.add_argument('--record-sec', type=float, default=10,
                    help='录屏窗长（秒）——须 ≥ 瞬态生命周期的 2 倍')
    ap.add_argument('--runId', default=None)
    args = ap.parse_args()
    cfg = L.load_json(args.config)
    paths = L.RoundPaths(cfg, args.config)
    run_id = args.runId or paths.run_id
    ends = ('source', 'target') if args.end == 'both' else (args.end,)
    for end in ends:
        capture_end(cfg, paths, end, args.fid, args.repeats, args.record_sec, run_id)
    print('transient video capture done')


if __name__ == '__main__':
    main()
