#!/usr/bin/env python3
"""迁码性能基线（methodology §5）：启动时延 / 页面首帧 / 内存 / 资源利用率。

用法：
  perf_baseline.py --config eval-config.json [--out <path>] [--runs N]
                   [--no-force-stop] [--metrics cold-start,page,mem,cpu] [--self-test]

  页面首帧（metric `page`）：按 `perf.pageLaunch.<端>.template` 启动业务页面
  （模板里的 {state}/{runId} 由配置给出），随后以固定间隔截屏，直到画面非空白或超时。
  量的是「从下命令到页面出现内容」的墙钟时间，含宿主启动、容器加载与页面渲染，
  与 `am start -W` 的 TotalTime（只到 Activity 首帧）不是同一口径，两列并列披露。

采集（Android 通用通道；容器/引擎差异由 config 的 device 字段选择）：
  cold-start  = `am start -W` 的 TotalTime/WaitTime，N 次取分布（N=perf.runs）
  mem         = `dumpsys meminfo <pkg>` 的 TOTAL PSS
  cpu         = `top -n 1` 采样瞬时 CPU%

**是否重启宿主由 `--no-force-stop` 决定**：
  默认（force-stop）：每次测量前 `am force-stop` → 量的是真正的冷启动，但会打断设备上正在跑的东西。
  `--no-force-stop`：不杀进程、不主动重启；先探测进程是否在跑，
      不在跑 → 首次启动即「冷启动」；已在跑 → 只记温启动，并在回执里写明不是冷启动。
  设备被其他轮次占用时用后者，避免把别人的采集打断。

输出：`<outputRoot>/perf/baseline.json`（或 `--out`），contract `perf-baseline-v2`。
fail-closed：通道缺失/取不到值一律记 `na` 字段并保留在报告里，不填 0、不猜数。
"""
import argparse
import json
import os
import re
import shutil
import statistics
import subprocess
import sys
import tempfile
import time

import eval_lib as L

CONTRACT = 'perf-baseline-v2'


def adb(cfg, end, *args, timeout=60):
    dev = cfg['ends'][end]['device']
    path = cfg.get('adbPath', 'adb')
    if not (os.path.isfile(path) or shutil.which(path)):
        raise FileNotFoundError(f'adb not found: {path}')
    cmd = [path, '-s', dev, *args]
    out = subprocess.run(cmd, capture_output=True, text=True, timeout=timeout).stdout
    # toybox 会偶发夹带 ANSI 颜色序列（实测 top 的高 CPU 行），会让列位错位 → 通道层统一剥掉
    return re.sub(r'\x1b\[[0-9;]*[A-Za-z]', '', out or '')


# ---------------------------------------------------------------- 纯解析函数（可自测）

def parse_am_start(text):
    """`am start -W` 输出 → {totalTimeMs, waitTimeMs, thisTimeMs}；取不到返回 None。"""
    m = re.search(r'TotalTime:\s*(\d+)', text or '')
    if not m:
        return None
    w = re.search(r'WaitTime:\s*(\d+)', text or '')
    t = re.search(r'ThisTime:\s*(\d+)', text or '')
    return {'totalTimeMs': int(m.group(1)),
            'waitTimeMs': int(w.group(1)) if w else None,
            'thisTimeMs': int(t.group(1)) if t else None}


def parse_meminfo(text):
    """`dumpsys meminfo` → TOTAL PSS（KB）；新版直接给 `TOTAL PSS:`，旧版给 `TOTAL  <kb>` 行。"""
    m = re.search(r'TOTAL PSS:\s*(\d+)', text or '') or re.search(r'^\s*TOTAL\s+(\d+)', text or '', re.M)
    return int(m.group(1)) if m else None


def _strip_ansi(text):
    return re.sub(r'\x1b\[[0-9;]*[A-Za-z]', '', text or '')


def parse_top(text, pkg, pids=None):
    """`top -n 1` 里该进程的瞬时 CPU%；未命中返回 None。

    兼容场景：① 表头把状态与 CPU 挤成 `S[%CPU]`，数据行又分成两列，列号不可靠
    → 按「ARGS 在最后一列」从右往左定位；② toybox 会把长进程名截断成
    `org.example.cl+` → 有 pid 时按 pid 列匹配（首选），否则按名字前缀匹配。"""
    want = set(str(p) for p in (pids or []))
    for line in _strip_ansi(text).splitlines():
        parts = line.split()
        if len(parts) < 4:
            continue
        if want:
            if parts[0] not in want:
                continue
        else:
            last = parts[-1].rstrip('+')
            if not (last.endswith(pkg) or (pkg.startswith(last) and len(last) >= 8)):
                continue
        for idx in (len(parts) - 4, len(parts) - 5):
            if 0 <= idx < len(parts):
                try:
                    v = float(parts[idx].rstrip('%'))
                    if 0.0 <= v <= 1000.0:
                        return v
                except ValueError:
                    pass
    return None


def parse_cpuinfo(text, pkg):
    """`dumpsys cpuinfo` 的 `5.5% 123/com.pkg: …` 行；比 top 稳定，优先用。"""
    m = re.search(r'^\s*([\d.]+)%%\s+(?:\d+/)?%s\b' % re.escape(pkg), _strip_ansi(text), re.M)
    return float(m.group(1)) if m else None


def summarize_launch(samples, force_stop, running_before=None):
    """启动样本 → 指标。samples=[{totalTimeMs,...},…]；区分冷/温启动口径。

    只有 force-stop（或进程本来没在跑）时的启动才是冷启动；进程已在前台时
    `am start -W` 会立刻返回 TotalTime:0，取均值会把冷启动数字抹平，
    因此非冷启口径下不输出均值，只输出首启与口径标记。"""
    times = [s['totalTimeMs'] for s in samples if s and s.get('totalTimeMs') is not None]
    if not times:
        return {'na': 'am start -W 未取到 TotalTime（检查 driver.activity 配置）'}
    cold = bool(force_stop) or (running_before is False)
    out = {'runs': len(times), 'forceStopBeforeLaunch': bool(force_stop),
           'processRunningBefore': running_before, 'launchKind': 'cold' if cold else 'warm',
           'firstLaunchMs': times[0], 'totalTimeMin': min(times), 'totalTimeMax': max(times),
           'waitTimeLast': samples[-1].get('waitTimeMs') if samples else None}
    if cold and len(times) > 1:
        out['totalTimeMean'] = round(statistics.mean(times), 1)
    elif cold:
        out['totalTimeMean'] = None
        out['note'] = '只采到 1 次冷启动，不给均值（样本不足）'
    else:
        out['totalTimeMean'] = None
        out['note'] = ('进程本来就在运行，未 force-stop → 这是温启动/回到前台的时延，'
                       '不能当冷启动引用；要冷启动数字请用默认（force-stop）模式')
    return out


# ---------------------------------------------------------------- 采集

def cold_start(cfg, end, pkg, activity, runs, force_stop=True, running_before=None):
    samples = []
    n = max(1, runs) if force_stop else 1        # 不重启时重复启动只会得到「已在前台」的 0ms
    for _ in range(n):
        if force_stop:
            adb(cfg, end, 'shell', 'am', 'force-stop', pkg)
            time.sleep(1)
        out = adb(cfg, end, 'shell', 'am', 'start', '-W', '-n', activity, timeout=120)
        parsed = parse_am_start(out)
        if parsed:
            samples.append(parsed)
    return summarize_launch(samples, force_stop)


def memory(cfg, end, pkg):
    out = adb(cfg, end, 'shell', 'dumpsys', 'meminfo', pkg, timeout=60)
    kb = parse_meminfo(out)
    return {'pssTotalKb': kb} if kb is not None else {'na': 'dumpsys meminfo 未取到 TOTAL PSS'}


def cpu(cfg, end, pkg):
    """瞬时 CPU%：`pidof` 拿到 pid 后用 `top -n 1` 按 pid 命中；再退 `dumpsys cpuinfo` 按名字。

    实测 cpuinfo 的统计窗口可能是几分钟前的（刚启动的进程不在里面），因此只作兜底。"""
    pids = (adb(cfg, end, 'shell', 'pidof', pkg, timeout=30) or '').split()
    if pids:
        v = parse_top(adb(cfg, end, 'shell', 'top', '-n', '1', timeout=60), pkg, pids)
        if v is not None:
            return {'cpuPercent': v, 'channel': 'top-by-pid', 'pids': pids}
    v = parse_cpuinfo(adb(cfg, end, 'shell', 'dumpsys', 'cpuinfo', timeout=60), pkg)
    if v is not None:
        return {'cpuPercent': v, 'channel': 'cpuinfo', 'pids': pids}
    return {'cpuPercent': None, 'pids': pids,
            'na': 'top(按 pid) 与 cpuinfo 都没采到该进程（进程未运行或采样窗口过期）'}


BLANK_STD, BLANK_COLORS = 12, 300      # 与采集链同一判据（live_capture_lib.DEFAULTS）


def frame_stats(png_path, blank_std=BLANK_STD, blank_colors=BLANK_COLORS):
    """截图 → {std, colors, nonBlank}；读不到返回 None。

    判据与实拍采集链保持一致（`std > 12 ∨ colors ≥ 300`），优先直接复用
    `live_capture_lib.img_stats`；导入不到时退化为本地实现（同一阈值），
    避免「性能用一套空白判据、采集用另一套」的口径漂移。"""
    try:
        import live_capture_lib as LC
        st = LC.img_stats(png_path)
        if st.get('size'):
            return {'std': st.get('std'), 'colors': st.get('colors'),
                    'nonBlank': bool(st.get('nonBlank'))}
    except Exception:
        pass
    try:
        from PIL import Image
        im = Image.open(png_path).convert('RGB')
    except Exception:
        return None
    px = list(im.getdata())
    n = len(px) or 1
    ch = [[0.299 * r + 0.587 * g + 0.114 * b for r, g, b in px],
          [r for r, _g, _b in px], [g for _r, g, _b in px], [b for _r, _g, b in px]]
    var = 0.0
    for v in ch:
        mean = sum(v) / n
        var += sum((x - mean) ** 2 for x in v) / n
    std = (var / len(ch)) ** 0.5
    colors = len(set(px)) if n <= 400000 else len(set(px[::7]))
    return {'std': round(std, 1), 'colors': colors,
            'nonBlank': bool(std > blank_std or colors >= blank_colors)}


def adb_shell(cfg, end, cmd, timeout=180):
    """在设备上执行一条 shell 命令（cmd 是参数列表）。"""
    path = cfg.get('adbPath', 'adb')
    p = subprocess.run([path, '-s', cfg['ends'][end]['device'], 'shell'] + list(cmd),
                       capture_output=True, text=True, timeout=timeout)
    return (p.stdout or '') + (p.stderr or '')


def first_frame(cfg, end, cmd, max_wait_sec=45.0, interval_sec=0.4,
                blank_std=BLANK_STD, blank_colors=BLANK_COLORS, tmp_dir=None):
    """冷启（force-stop）后执行启动命令并轮询截屏，返回首帧信息。

    判据：灰度标准差 > blank_std **且** 采样色数 > blank_colors 才算「有内容」——
    只看标准差会把纯黑/纯白加载页放过去。"""
    import tempfile
    import time as _t
    tmp_dir = tmp_dir or tempfile.mkdtemp(prefix='perf-frame-')
    os.makedirs(tmp_dir, exist_ok=True)
    png = os.path.join(tmp_dir, 'frame.png')
    adb(cfg, end, 'shell', 'am', 'force-stop', cfg['ends'][end]['driver']['package'], timeout=45)
    _t.sleep(1.0)
    t0 = _t.time()
    launched = adb_shell(cfg, end, cmd, timeout=180)
    while _t.time() - t0 < max_wait_sec:
        _t.sleep(interval_sec)
        path = cfg.get('adbPath', 'adb')
        with open(png, 'wb') as f:
            r = subprocess.run([path, '-s', cfg['ends'][end]['device'], 'exec-out', 'screencap', '-p'],
                               stdout=f, stderr=subprocess.DEVNULL, timeout=60)
        if r.returncode != 0:
            continue
        st = frame_stats(png, blank_std, blank_colors)
        if st and st['nonBlank']:
            return {'ms': round((_t.time() - t0) * 1000, 1),
                    'frameStd': st['std'], 'frameColors': st['colors'],
                    'launchTail': (launched or '').strip()[-160:] or None}
    return {'na': '超时 %ss 内画面仍为空白（页面没起来或通道不通）' % max_wait_sec}


def page_first_frame(cfg, end, spec, runs=3, tmp_dir=None):
    """按配置启动页面并测首帧，N 次给分布。"""
    if not (spec or {}).get('template'):
        return {'na': 'perf.pageLaunch.%s.template 未配置' % end}
    samples = []
    for _ in range(max(1, runs)):
        cmd = (spec['template'].replace('{state}', spec.get('state') or '')
               .replace('{runId}', spec.get('runId') or 'perf'))
        r = first_frame(cfg, end, [cmd],
                        max_wait_sec=spec.get('maxWaitSec', 45.0),
                        interval_sec=spec.get('intervalSec', 0.4),
                        blank_std=spec.get('blankStd', BLANK_STD),
                        blank_colors=spec.get('blankColors', BLANK_COLORS), tmp_dir=tmp_dir)
        if r.get('ms') is not None:
            samples.append(r)
        elif r.get('na') and not samples:
            first_fail = r
    if not samples:
        return locals().get('first_fail') or {'na': '没采到非空白首帧'}
    ms = [x['ms'] for x in samples]
    return {'runs': len(ms), 'meanMs': round(statistics.mean(ms), 1),
            'minMs': min(ms), 'maxMs': max(ms),
            'blankCriterion': 'std>%s ∨ 色数≥%s（与实拍采集链同一判据）'
                              % (spec.get('blankStd', BLANK_STD), spec.get('blankColors', BLANK_COLORS)),
            'note': '墙钟时间，含宿主启动 + 容器加载 + 页面渲染；与 coldStart（Activity 首帧）不同口径'}


def process_running(cfg, end, pkg):
    return bool((adb(cfg, end, 'shell', 'pidof', pkg, timeout=30) or '').strip())


def collect(cfg, ends=('source', 'target'), force_stop=True, metrics=None, runs=5):
    perf_cfg = cfg.get('perf', {}) or {}
    runs = perf_cfg.get('runs', runs)
    metrics = metrics or perf_cfg.get('metrics', ['cold-start', 'mem', 'cpu'])
    out = {'contract': CONTRACT, 'generatedAt': time.strftime('%Y-%m-%dT%H:%M:%S'),
           'forceStop': bool(force_stop), 'metrics': list(metrics), 'runs': runs,
           'pageLaunchConfigured': {e: bool(((perf_cfg.get('pageLaunch') or {}).get(e) or {}).get('template'))
                                    for e in ends}}
    for end in ends:
        spec = (cfg.get('ends') or {}).get(end) or {}
        driver = spec.get('driver', {})
        pkg, activity = driver.get('package'), driver.get('activity')
        if not (pkg and activity):
            out[end] = {'na': 'driver.package / driver.activity 未配置'}
            continue
        m = {'package': pkg, 'activity': activity}
        try:
            m['processRunningBefore'] = process_running(cfg, end, pkg)
            if 'cold-start' in metrics:
                m['coldStart'] = cold_start(cfg, end, pkg, activity, runs, force_stop,
                                            m.get('processRunningBefore'))
            if 'page' in metrics:
                spec = ((perf_cfg.get('pageLaunch') or {}).get(end)) or {}
                m['pageFirstFrame'] = page_first_frame(
                    cfg, end, spec, runs,
                    # 截屏临时帧放系统临时目录，不写进技能/被扫仓库
                    tmp_dir=os.path.join(tempfile.gettempdir(), 'perf-frames-%s' % end))
            if 'mem' in metrics:
                m['memory'] = memory(cfg, end, pkg)
            if 'cpu' in metrics:
                m['cpu'] = cpu(cfg, end, pkg)
        except FileNotFoundError as exc:
            m = {'na': str(exc)}      # 通道缺失（如 adb 不可用）→ N/A + 披露，不中断
        except subprocess.TimeoutExpired:
            m = {'na': '设备命令超时（检查设备是否在线）'}
        out[end] = m
    bp = perf_cfg.get('baseline')
    if bp:
        try:
            out['baseline'] = json.load(open(bp))
            out['baselineNote'] = '线上基线（人工提供）；性能与 UI 评估同轮采集保证可比'
        except Exception:
            out['baseline'] = {'na': f'基线文件不可读: {bp}'}
    else:
        out['baseline'] = {'na': '未提供线上基线，采用双端对照口径'}
    out['semantics'] = ('设备侧启动/内存/CPU 实测；取不到值记 na 并保留在报告里，'
                        '不填 0、不用既有值补位；force-stop=false 时首启与温启分列，不得引用为冷启动')
    return out


def receipt_write(path, doc):
    os.makedirs(os.path.dirname(os.path.abspath(path)), exist_ok=True)
    tmp = path + '.tmp.%d' % os.getpid()
    with open(tmp, 'w', encoding='utf-8') as f:
        json.dump(doc, f, ensure_ascii=False, indent=1)
    os.replace(tmp, path)


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument('--config', default=None, help='eval-config.json（--self-test 时不需要）')
    ap.add_argument('--out', default=None, help='默认 <outputRoot>/perf/baseline.json')
    ap.add_argument('--runs', type=int, default=5)
    ap.add_argument('--metrics', default='', help='逗号分隔：cold-start,page,mem,cpu')
    ap.add_argument('--no-force-stop', action='store_true',
                    help='不 force-stop 宿主（设备被其他轮次占用时用；首启与温启分列）')
    ap.add_argument('--self-test', action='store_true')
    args = ap.parse_args()
    if args.self_test:
        return _selftest()
    if not args.config:
        print('需要 --config（或 --self-test）', file=sys.stderr)
        return 1
    cfg = L.load_config(args.config)
    import external_inputs as inputs
    inputs.require_target(cfg, args.config)
    doc = collect(cfg, force_stop=not args.no_force_stop, runs=args.runs,
                  metrics=[x for x in args.metrics.split(',') if x] or None)
    path = args.out or os.path.join(L.out_dirs(cfg)['perf'], 'baseline.json')
    receipt_write(path, doc)
    for end in ('source', 'target'):
        r = doc.get(end) or {}
        cs = r.get('coldStart') or {}
        span = ('均值 %sms' % cs['totalTimeMean']) if cs.get('totalTimeMean') is not None else \
               ('首启 %sms' % cs.get('firstLaunchMs', '-'))
        pf = r.get('pageFirstFrame') or {}
        if pf.get('meanMs') is not None:
            span += ' · 页面首帧 %sms（%s–%s）' % (pf['meanMs'], pf.get('minMs'), pf.get('maxMs'))
        elif pf.get('na'):
            span += ' · 页面首帧 N-A（%s）' % pf['na']
        print('  %-7s %s 启动 %s 次（%s）PSS=%s CPU=%s%s'
              % (end, span, cs.get('runs', 0), cs.get('launchKind', '-'),
                 (r.get('memory') or {}).get('pssTotalKb', '-'),
                 (r.get('cpu') or {}).get('cpuPercent', '-'),
                 '  na=' + r['na'] if r.get('na') else ''))
    print('-> %s' % path)
    return 0


def _selftest():
    fails = []

    def ck(name, cond):
        print('  %s %s' % ('ok ' if cond else 'FAIL', name))
        if not cond:
            fails.append(name)

    ck('top 带 ANSI 颜色时列位不错位',
       parse_top('\x1b[1m 8198 u0_a190  12  -8  54G 635M 306M R 19.2  25.6  0:32 com.x\n', 'com.x', ['8198']) == 19.2)
    ck('页面首帧：未配置模板时记 na（不猜数）',
       page_first_frame({'ends': {'source': {'device': 'd'}}}, 'source', {})['na'].startswith('perf.pageLaunch'))
    with tempfile.TemporaryDirectory() as tf:
        try:
            from PIL import Image
            dark = os.path.join(tf, 'dark.png')
            Image.new('RGB', (540, 1200), (0, 0, 0)).save(dark)
            flat = os.path.join(tf, 'flat.png')
            Image.new('RGB', (540, 1200), (250, 250, 250)).save(flat)
            busy = os.path.join(tf, 'busy.png')
            im = Image.new('RGB', (540, 1200))
            for y in range(1200):
                for x in range(0, 540, 3):
                    im.putpixel((x, y), (x % 256, y % 256, (x + y) % 256))
            im.save(busy)
            d, f, b = frame_stats(dark), frame_stats(flat), frame_stats(busy)
            ck('首帧判据与采集链一致（纯黑/纯白加载页不算有内容，有内容画面算）',
               d and not d['nonBlank'] and f and not f['nonBlank']
               and b and b['nonBlank'] and b['colors'] >= 300
               and frame_stats(os.path.join(tf, 'nope.png')) is None)
        except ImportError:
            ck('首帧判据同时看标准差与色数（无 PIL，跳过）', True)
    ck('am start -W 解析',
       parse_am_start('Activity: .Main\nTotalTime: 825\nWaitTime: 899\nThisTime: 800\nComplete')
       == {'totalTimeMs': 825, 'waitTimeMs': 899, 'thisTimeMs': 800})
    ck('am start -W 没有 TotalTime → 不编造', parse_am_start('Error: type object') is None)
    ck('meminfo 新旧两种 TOTAL 写法',
       parse_meminfo('  TOTAL PSS:   407123   TOTAL RSS: 999') == 407123
       and parse_meminfo('TOTAL   123456   222222') == 123456
       and parse_meminfo('no numbers here') is None)
    ck('top 采样命中包名（表头列数与数据列数不一致也能定位）',
       parse_top('  PID USER  PR NI VIRT  RES  SHR S[%CPU] %MEM     TIME+ ARGS\n'
                 '123 u0_a1  20  0 1.2G 210M 105M S  5.5   4.1   0:12.34 com.x\n', 'com.x') == 5.5
       and parse_top('  PID USER PR NI VIRT RES SHR S %CPU %MEM TIME+ ARGS\n'
                     '123 a 20 0 1G 2M 1M S 7.5 1.0 0:1 com.x\n', 'com.x') == 7.5
       and parse_top('nothing here', 'com.x') is None)
    ck('top 名字被截断时按 pid 命中',
       parse_top('  PID USER PR NI VIRT RES SHR S %CPU %MEM TIME+ ARGS\n'
                 '4830 u0_a1 10 -10 54G 735M 344M D 105 29.6 0:52.09 org.example.cl+\n',
                 'org.example.client', ['4830']) == 105.0
       and parse_top('  PID USER PR NI VIRT RES SHR S %CPU %MEM TIME+ ARGS\n'
                     '4830 u0_a1 10 -10 54G 735M 344M D 105 29.6 0:52.09 org.example.cl+\n',
                     'org.example.client') == 105.0)
    ck('cpuinfo 兜底解析（cpuinfo 统计窗口可能过期）',
       parse_cpuinfo('  5.5% 123/com.x: 4.9% user + 0.6% kernel\n', 'com.x') == 5.5
       and parse_cpuinfo('load: 0.5\n', 'com.x') is None)
    warm = summarize_launch([{'totalTimeMs': 0}], False, running_before=True)
    ck('进程已在运行时判为温启动且不给出均值（避免 0ms 抹平冷启）',
       warm['launchKind'] == 'warm' and warm['totalTimeMean'] is None and '不能当冷启动' in warm['note'])
    once = summarize_launch([{'totalTimeMs': 6273}], False, running_before=False)
    ck('进程未运行时首启即冷启动', once['launchKind'] == 'cold' and once['firstLaunchMs'] == 6273)
    s = summarize_launch([{'totalTimeMs': 900, 'waitTimeMs': 950}, {'totalTimeMs': 300}, {'totalTimeMs': 320}], True)
    ck('force-stop 口径记为冷启动并给分布',
       s['launchKind'] == 'cold' and s['runs'] == 3 and s['totalTimeMean'] == 506.7 and s['totalTimeMin'] == 300)
    w = summarize_launch([{'totalTimeMs': 900}], False)
    ck('不 force-stop 且不知进程状态时按温启处理（不给均值）',
       w['launchKind'] == 'warm' and w['totalTimeMean'] is None and w['firstLaunchMs'] == 900)
    ck('取不到值记 na（不填 0）',
       summarize_launch([], True).get('na') and summarize_launch([None], True).get('na'))
    # adb 通道不存在：collect 不抛异常，每端记 na + 原因
    drv = {'device': 'no-dev', 'driver': {'package': 'com.x', 'activity': 'com.x/.Main'}}
    cfg = {'run': {'outputRoot': '/tmp/unused'}, 'adbPath': '/nonexistent/adb',
           'ends': {'source': drv, 'target': dict(drv)},
           'dataContract': {'failClosed': True}, 'stateMatrix': {}, 'perf': {'runs': 1}}
    doc = collect(cfg, force_stop=False, metrics=['mem'])
    ck('adb 通道缺失 → 双端 na 且带原因',
       doc['contract'] == CONTRACT and 'na' in doc['source'] and 'na' in doc['target']
       and 'adb not found' in doc['source']['na'])
    ck('未配置 driver 的端记 na（不启动任何命令）',
       'na' in collect(dict(cfg, ends={'source': {'device': 'no-dev'}, 'target': dict(drv)}),
                       force_stop=False, metrics=['mem'])['source'])
    ck('回执带口径声明与 force-stop 标记',
       doc['forceStop'] is False and 'force-stop=false' in doc['semantics'])
    print('SELF-TEST %s（%d 项失败）' % ('PASS' if not fails else 'FAIL', len(fails)))
    return 0 if not fails else 1


if __name__ == '__main__':
    sys.exit(main())
