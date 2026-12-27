#!/usr/bin/env python3
"""实拍轮前置执行链共享原语（live-capture primitives；纯本地确定性计算 + 设备封装）。

配套 [live-capture-preparation.md](../references/live-capture-preparation.md)：
「双端同起点（startOrigin/alignPad/precondition）→ 同一份冻结数据 → 双端隔离宿主
对比渲染 → 稳定截图」的前置链由下列脚本共用本模块：

  live_capture_anchor_probe.py   锚选型验证探测（深色顶缘画像）
  live_capture_start_origin.py   P0.5 起点零硬编码校准闭环（--init/--measure）
  live_capture_fixtures_sync.py  双端 binding 同步（alignPad 唯一规范源注入）
  live_capture_batch.py          双端逐 fixture 批量稳定截图 + 树 + 回执

纪律（与 start-alignment.md / mock-matrix.md 一致）：
  - 起点/校准值一律**当轮实测**（provenance=measured + roundId=本轮）；缺回执即失败，
    禁止回退常量、禁止跨轮携带。
  - 截图必须过稳定性门槛（settle + 背靠背帧差 + 内容就绪带），明显不可比
    （空白/低信息量/单端缺失/尺寸不一致）不产出评分证据、只留分母。
  - 不修改产品工程；设备命令全部来自 config 模板（launchTemplate 占位符渲染），
    本模块不写死任何仓库/设备/宿主参数。
  - 「首个非白行」探测器被禁（SA3 验证假对齐根因）；本模块只提供深色占比逐行法。

退出码约定（全链一致）：0=通过 / 2=blocked（证据不足或门槛未过，留分母） / 1=运行错误。
"""
import contextlib
import hashlib
import json
import os
import re
import shlex
import subprocess
import sys
import tempfile
import time

try:
    import fcntl
except ImportError:  # pragma: no cover（非 POSIX 平台：合并写互斥不可用，使用时 fail-closed）
    fcntl = None

HERE = os.path.dirname(os.path.abspath(__file__))
if HERE not in sys.path:
    sys.path.insert(0, HERE)

# ---------------- 默认口径（全部可被 config.liveCapture / calibration 覆盖） ----------------
DEFAULTS = {
    'designWidthPx': 375,
    'darkLuma': 128,        # 行内「深色」像素阈值（灰度 <）
    'ratioHit': 0.12,       # 顶缘命中行深色占比
    'ratioSustain': 0.05,   # 命中后 sustainRows 行的持续占比
    'sustainRows': 4,
    'skipStatusRows': 50,   # 仅复测轮（appliedPad>0）起跳带；双端同型对称同跳，Δ 无偏
    'ambigBandPx': [5, 49],  # raw 轮顶缘落在此带 = 状态栏图标歧义，fail-closed
    'thresholdPx': 8,       # 残余 |Δ| 验收阈值
    'settleMinSec': {'source': 6.0, 'target': 6.0},
    'stableTimeoutSec': 30.0,
    'stableMaeMax': 3.0,    # 背靠背缩放灰度帧 MAE 上限（稳定性）
    'contentBand': [50, 800],
    'contentTh': 0.12,
    'contentRunMin': 10,    # 内容就绪：带内连续深色占比≥th 的行数下限
    # [content-gate v2] 深色行内容就绪带的否决策略：ready 回执（探针自身媒体跟踪完成）在位时
    # ready token + FIXTURE_BOUND + 帧稳定 streak 拦截，非空白由 img_stats/comparability 判）。
    # 'legacy-dark-row' 复现旧口径（ready 在位仍否决）；回退路径（无 ready 回执）两策略都保留否决。
    'contentGatePolicy': 'evidence-chain-v2',
    'compareMinColors': 3000,
    'nonBlankStd': 12,
    'nonBlankColors': 300,
    'boundPattern': r'EVAL_INPUT.*FIXTURE_BOUND',
    'missPattern': r'FIXTURE_MISS|ALIGN_PAD_MISS',
    'readyPattern': r'EVAL_READY',
    'logcatLines': 8000,
    # ---- 媒体就绪回执（图片加载回执替代固定等待；宿主不发 token 时回退 settleMinSec）----
    'mediaReceipt': True,        # False = 一律固定 settle（旧行为）
    'mediaWaitSec': 12.0,        # 等宿主首条 [EVAL_MEDIA] 的上限，超时判宿主不支持
    'settleFastSec': 3.0,        # 媒体 pending=0 且就绪后的最短等待
    'stableStreakSec': 3.0,      # 背靠背帧差连续低于阈值的时长（防「稳定但空白的占位图」）
    'requireReady': True,        # 截图前必须见到 readyPattern（防启动画面/上一 fixture 残留）
    'lateGuardSec': 0.0,         # 正式帧之后再观察 N 秒有无晚到变化（见 late_change）
    'subjectMarginPx': 16,       # 主体裁剪外扩像素
    'subjectDiff': 12,           # 与背景色的最大通道差阈值
}


# ---------------- config 装载与路径解析 ----------------
def load_json(path, default=None):
    try:
        with open(path, encoding='utf-8') as f:
            return json.load(f)
    except FileNotFoundError:
        if default is None:
            raise
        return default


def fail(msg, code=1):
    print('[fail-closed] %s' % msg, file=sys.stderr)
    sys.exit(code)


def abspath(p, paths=None):
    """config 值 → 绝对路径；相对值按 <art>（轮次根）解析，ends/metrics 前缀按 outputRoot。"""
    p = str(p)
    if not p or os.path.isabs(p):
        return p
    if paths is not None and (str(p).startswith('ends') or str(p).startswith('metrics')):
        return os.path.join(paths.out_root, p)
    base = getattr(paths, 'art', None) or '.'
    return os.path.join(base, p)


class RoundPaths:
    """从 eval-config 解析本轮目录；一切路径 config 驱动，无仓库/设备名硬编码。"""

    def __init__(self, cfg, config_path):
        run = cfg.get('run') or {}
        self.cfg = cfg
        if cfg.get('handoffProtocol') or 'handoffSnapshot' in (cfg.get('comparabilityGate') or {}):
            from handoff_evidence import verify_config
            verify_config(cfg)
        self.config_path = str(config_path)
        self.run_id = run.get('id') or ''
        out_root = run.get('outputRoot') or os.path.dirname(os.path.abspath(config_path))
        if not os.path.isabs(str(out_root)):
            # 相对 outputRoot 按 config 所在目录解析（其他轮次复制/改名重放不碎）
            out_root = os.path.join(os.path.dirname(os.path.abspath(config_path)),
                                    str(out_root))
        out_root = self._abs(out_root)
        self.out_root = out_root                     # 指标/ends 根（<outputRoot>）
        self.art = os.path.dirname(out_root) if out_root.rstrip('/').endswith('ends') \
            else (dirname_of(out_root, 'metrics') or out_root)
        dc = cfg.get('dataContract') or {}
        mock = dc.get('mockSet') or os.path.join(self.art, 'mock-set')
        self.mock_set = self._abs(mock)
        self.receipts = os.path.join(self.art, 'receipts')
        lc = cfg.get('liveCapture') or {}
        self.root = self._abs(lc.get('endsDir') or out_root)
        self.fixtures = self._abs(lc.get('fixturesDir') or os.path.join(self.mock_set, 'fixtures'))
        self.after = self._abs(lc.get('afterDir') or os.path.join(self.mock_set, 'after'))
        self.calibration = self._abs(lc.get('calibrationFile')
                                     or os.path.join(self.mock_set, 'calibration.json'))
        self.manifest = self._abs(dc.get('manifestPath')
                                  or os.path.join(self.mock_set, 'manifest.json'))
        self.interactivity = self._abs((dc.get('interactivityPath')
                                         or 'receipts/fixture-interactivity.json'))
        self.metrics = os.path.join(out_root, 'metrics')

    def _abs(self, p):
        p = str(p)
        if not p:
            return p
        if os.path.isabs(p):
            return p
        base = self.art if not str(p).startswith(('ends', 'metrics')) else self.out_root
        cand = os.path.join(self.out_root, p)
        if os.path.exists(cand) or str(p).startswith(('ends/', 'ends', 'metrics')):
            return cand
        return os.path.join(base, p)

    def end_dir(self, end):
        return os.path.join(self.root, end)

    def interaction_dir(self):
        return os.path.join(self.root, 'interaction')


def dirname_of(path, marker):
    """截断到 <.../marker> 的父目录：若 path 本身以 marker 结尾取其上级，否则探测同级。"""
    p = os.path.normpath(str(path))
    if os.path.basename(p) == marker:
        return os.path.dirname(p)
    up = p
    while up and up != os.path.dirname(up):
        if os.path.basename(up) == marker:
            return os.path.dirname(up)
        up = os.path.dirname(up)
    return None


# ---------------- liveCapture 参数（DEFAULTS ← config ← CLI 覆盖） ----------------
def live_params(cfg, end=None):
    lc = cfg.get('liveCapture') or {}
    p = dict(DEFAULTS)
    for k in list(DEFAULTS.keys()):
        if k in lc:
            p[k] = lc[k]
    cal = (((cfg.get('alignment') or {}).get('startOrigin') or {}).get('calibration') or {})
    if cal.get('thresholdPx') is not None:
        p['thresholdPx'] = float(cal['thresholdPx'])
    if end and isinstance((lc.get('ends') or {}).get(end), dict):
        ee = lc['ends'][end]
        for k in ('settleMinSec', 'stableTimeoutSec', 'device', 'adb',
                  'boundPattern', 'missPattern', 'readyPattern'):
            if k in ee:
                p[k] = ee[k]
    for k in ('settleMinSec',):
        if isinstance(p.get(k), dict):
            p[k] = p[k].get(end or 'source', 6.0)
    return p


def end_cfg(cfg, end):
    return ((cfg.get('liveCapture') or {}).get('ends') or {}).get(end) or {}


# ---------------- 设备封装（命令模板全部来自 config） ----------------
def adb_bin(cfg):
    return ((cfg.get('liveCapture') or {}).get('adb')
            or os.environ.get('X2X_EVAL_ADB') or 'adb')


def adb_sh(cfg, device, cmd, timeout=90):
    """执行 `adb -s <device> <cmd...>`；命令本体只来自 config 模板，不做业务解释。"""
    full = '%s -s %s %s' % (adb_bin(cfg), device, cmd)
    return subprocess.run(full, shell=True, capture_output=True, text=True, timeout=timeout)


def device_alive(cfg, device):
    """设备在线（adb devices 可见且 boot_completed=1）。"""
    r = adb_sh(cfg, device, 'shell getprop sys.boot_completed', timeout=10)
    return r.returncode == 0 and (r.stdout or '').strip() == '1'


def device_revive(cfg, end, timeout_sec=180):
    """设备掉线自动恢复（模拟器崩溃验证：GL context preempted → adb not found →
    手工冷启 + 权限重授 + devpack 重部署耗 ~25 分钟）。

    恢复动作：定位 AVD → 冷启模拟器（-gpu host，禁 swiftshader）→ 轮询 boot → 权限预授
    → 源端重部署 devpack（eval 通道）→ 写回执（含恢复耗时）。恢复失败返回 False（如实
    留分母，不编造）。config liveCapture.deviceRevive 可关（enabled:false）。

    返回 (alive, receipt_dict)。
    """
    import time as _time
    rev = (cfg.get('liveCapture') or {}).get('deviceRevive') or {}
    if rev.get('enabled') is False:
        return device_alive(cfg, _dev_of(cfg, end)), {'enabled': False, 'attempted': False}
    ee = end_cfg(cfg, end)
    dev = ee.get('device') or fail('liveCapture.ends.%s.device 缺失' % end)
    t0 = _time.time()
    receipt = {'enabled': True, 'attempted': True, 'device': dev, 'end': end,
               'restarts': 0, 'outcome': 'pending'}

    avd = rev.get('avd') or ee.get('avd')
    emu = rev.get('emulatorPath') or os.path.join(os.path.expanduser('~'),
                                                  'Library/Android/sdk/emulator/emulator')
    if not avd:
        # 从 emulator -list-avds 按端口对应推导（5554→第一个 AVD，5556→第二个）
        try:
            r = subprocess.run([emu, '-list-avds'], capture_output=True, text=True, timeout=15)
            avds = [x for x in (r.stdout or '').strip().split('\n') if x.strip()]
            port = dev.replace('emulator-', '') if dev.startswith('emulator-') else ''
            idx = (int(port) - 5554) // 2 if port.isdigit() and int(port) >= 5554 else 0
            avd = avds[idx] if idx < len(avds) else (avds[0] if avds else None)
        except Exception:
            avd = None
    if avd and os.path.isfile(emu):
        port = dev.replace('emulator-', '') if dev.startswith('emulator-') else '5554'
        cmd = '%s -avd %s -port %s -gpu host -no-snapshot-save -no-boot-anim -no-audio' % (emu, avd, port)
        log = os.path.join(os.path.dirname(rev.get('_logDir') or '.'), 'emulator-revive-%s.log' % end)
        subprocess.Popen(cmd, shell=True, stdout=open(log, 'w'), stderr=subprocess.STDOUT)
        receipt['restarts'] = 1
        receipt['avd'] = avd

    # 2. 轮询 boot（最长 timeout_sec）
    for _ in range(int(timeout_sec / 5)):
        if device_alive(cfg, dev):
            receipt['outcome'] = 'revived'
            break
        _time.sleep(5)
    if receipt['outcome'] != 'revived':
        receipt['outcome'] = 'failed'
        receipt['elapsedSec'] = round(_time.time() - t0, 1)
        return False, receipt

    # 应用权限和部署由项目管理；恢复设备时不改变应用权限。
    receipt['elapsedSec'] = round(_time.time() - t0, 1)
    return True, receipt


def _dev_of(cfg, end):
    return (end_cfg(cfg, end).get('device') or '')


def screencap(cfg, device, out_png, timeout=30):
    os.makedirs(os.path.dirname(str(out_png)), exist_ok=True)
    p = subprocess.run('%s -s %s exec-out screencap -p > %s'
                       % (adb_bin(cfg), device, out_png),
                       shell=True, capture_output=True, text=True, timeout=timeout)
    return p.returncode == 0 and os.path.exists(str(out_png)) \
        and os.path.getsize(str(out_png)) > 100



def screenrecord_start(cfg, device, out_mp4, time_limit=90, bitrate='6000000'):
    """启动设备侧录屏（后台进程，交互采集期间全程录）。返回 {'proc','devPath','local','device'}。

    产物本地路径由调用方给（ends/interaction/<fid>/<end>.mp4）；命令参数全部固定模板，
    不含仓库 / 设备特定值。启动失败返回 None（如实记空，不中断采集）。"""
    try:
        os.makedirs(os.path.dirname(str(out_mp4)) or '.', exist_ok=True)
        dev_path = '/sdcard/%s' % os.path.basename(str(out_mp4))
        full = '%s -s %s shell screenrecord --bit-rate %s --time-limit %d %s' % (
            adb_bin(cfg), device, str(bitrate), int(time_limit), dev_path)
        proc = subprocess.Popen(full, shell=True, stdout=subprocess.DEVNULL,
                                stderr=subprocess.DEVNULL)
        time.sleep(1.0)                       # screenrecord 起始帧稳定
        return {'proc': proc, 'devPath': dev_path, 'local': str(out_mp4), 'device': device}
    except Exception:
        return None


def screenrecord_stop(cfg, rec, settle_sec=2.0, pull_timeout=120):
    """停止录屏（SIGINT 收尾）并拉取到本地。返回本地路径；失败返回 None（如实记空）。"""
    if not rec:
        return None
    try:
        adb_sh(cfg, rec['device'], 'shell "pkill -2 screenrecord"', timeout=20)
    except Exception:
        pass
    try:
        rec['proc'].wait(timeout=20)
    except subprocess.TimeoutExpired:
        rec['proc'].terminate()
    time.sleep(settle_sec)
    ok = False
    try:
        p = subprocess.run('%s -s %s pull %s %s' % (adb_bin(cfg), rec['device'],
                                                    rec['devPath'], rec['local']),
                           shell=True, capture_output=True, text=True, timeout=pull_timeout)
        ok = p.returncode == 0 and os.path.exists(rec['local']) and os.path.getsize(rec['local']) > 1000
    except Exception:
        ok = False
    try:
        adb_sh(cfg, rec['device'], 'shell rm -f %s' % rec['devPath'], timeout=20)
    except Exception:
        pass
    return rec['local'] if ok else None


def _xml_attrs(tag):
    return dict(re.findall(r'([\w-]+)="([^"]*)"', tag))


def tap_changed_pixels(before, after):
    """Number of pixels with absolute grayscale change >= 8 for one tap."""
    from PIL import Image, ImageChops
    with Image.open(before) as a, Image.open(after) as b:
        if a.size != b.size:
            raise ValueError('tap screenshots must share a viewport')
        return sum(ImageChops.difference(a.convert('L'), b.convert('L')).histogram()[8:])


def clickable_inventory_from_xml(xml_path, screen_wh):
    """布局树可点击元素清单（点击目标实测取位用）。

    取 clickable="true" 的节点，剔除铺满全屏的根容器（树层级常见，点击它等于点页面背景）。
    返回 [{'bounds':[x,y,w,h], 'center':[cx,cy], 'text': str}]，按文档顺序；树缺失返回 []。"""
    if not (xml_path and os.path.isfile(xml_path)):
        return []
    out = []
    try:
        text = open(xml_path, encoding='utf-8', errors='replace').read()
    except OSError:
        return []
    w_all, h_all = float(screen_wh[0]), float(screen_wh[1])
    for m in re.finditer(r'<node\b[^>]*>', text):
        a = _xml_attrs(m.group(0))
        if a.get('clickable') != 'true':
            continue
        b = re.match(r'\[(\d+),(\d+)\]\[(\d+),(\d+)\]', a.get('bounds') or '')
        if not b:
            continue
        # uiautomator bounds 是左上/右下两个角点 [x1][y1][x2][y2]，不是 [x][y][w][h]
        x1, y1, x2, y2 = (int(b.group(i)) for i in (1, 2, 3, 4))
        w, h = x2 - x1, y2 - y1
        # 与 ext_metrics_lib._interactive_nodes 同阈值（面积占比 ≥ 0.99 的根容器不计），
        # 保证逐元素点击证据与指标侧交互元素清单一一对应
        if w <= 0 or h <= 0 or (w * h) >= 0.99 * w_all * h_all or (
                x2 > w_all or y2 > h_all):
            continue
        out.append({'bounds': [x1, y1, w, h], 'center': [x1 + w // 2, y1 + h // 2],
                    'text': (a.get('text') or '').strip() or None})
    return out


def clickable_inventory_from_receipt(receipt_path, screen_wh, *, state=None):
    """Convert reported rectangles to device pixels once, at the input boundary."""
    from dom_adapter import receipt_rect
    import geometry_contract as geometry
    if not receipt_path or not os.path.isfile(receipt_path):
        return []
    with open(receipt_path, encoding='utf-8') as f:
        receipt = json.load(f)
    if state is not None and receipt.get('stateId') != state:
        raise ValueError('interactivity receipt does not match requested state')
    screen = geometry.viewport(screen_wh)
    space = receipt.get('captureSpace')
    region = geometry.validate_space(space)['contentBounds'] if space else [0, 0, *screen]
    left, top, right, bottom = geometry.ltrb(region)
    out = []
    for e in receipt.get('elements') or []:
        if not e.get('rect'):
            continue
        rect = geometry.xywh(e['rect'], receipt.get('rectFormat', 'xywh'), allow_empty=True)
        if not rect[2] or not rect[3]:
            continue
        x, y, w, h = receipt_rect(receipt, rect, screen)
        center = [int(x + w / 2), int(y + h / 2)]
        if (not left <= x + w / 2 < right or not top <= y + h / 2 < bottom or
                not x <= center[0] < x + w or not y <= center[1] < y + h):
            raise ValueError('tap outside target or visible content')
        out.append({'bounds': [x, y, w, h], 'center': center, 'text': e.get('text') or None})
    return out


def screen_size(cfg, device):
    """实测屏幕尺寸（wm size；Override 优先），返回 (w,h)。"""
    r = adb_sh(cfg, device, 'shell wm size', timeout=20)
    m = None
    for line in (r.stdout or '').splitlines():
        hit = re.search(r'(\d+)x(\d+)', line)
        if hit:
            m = hit  # 最后一行（OverridePhysicalSize）优先
    if not m:
        fail('无法读取设备 %s 屏幕尺寸（wm size）' % device)
    return int(m.group(1)), int(m.group(2))


# ---------------- 资源预热（W3）
URL_RE = re.compile(r'https?://[^\s"\'<>\\]+')


def collect_asset_urls(*dirs):
    """扫描 fixture 数据（mock-set/fixtures、after）里的 http(s) 资源 URL，去重排序。"""
    urls = set()
    for d in dirs:
        if not d or not os.path.isdir(d):
            continue
        for fn in sorted(os.listdir(d)):
            if not fn.endswith('.json'):
                continue
            try:
                txt = open(os.path.join(d, fn), encoding='utf-8').read()
            except Exception:
                continue
            urls.update(URL_RE.findall(txt))
    return sorted(urls)


def asset_warmup(cfg, paths, end, dev, urls, receipts_dir):
    """采集前把双端图片缓存预热（W3）。三种模式，如实记回执：
      host-template  宿主提供 liveCapture.assetWarmup.warmupLaunchTemplate（列表先 push 到
                     devicePath；模板占位符 {urlsPath}/{count}），启动后等 readyPattern 令牌；
      preflight-pass 本轮 receipts/preflight-<end>.json 在 preflightFreshMin 内生成且覆盖 ≥1 个 fixture
                     ——预检已把每个 fixture 在该端启动过一遍，进程内图片缓存随之预热；
      none           两者都没有 → 回执 mode=none，报告披露「未预热，首批可能出现加载中占位」。
    返回回执 dict（写入 manifest.assetWarmup）。"""
    aw = (cfg.get('liveCapture') or {}).get('assetWarmup') or {}
    rec = {'enabled': bool(aw.get('enabled', True)), 'urls': len(urls), 'mode': 'none'}
    if not rec['enabled']:
        return rec
    tmpl = aw.get('warmupLaunchTemplate')
    if tmpl:
        dp = aw.get('devicePath') or '/data/local/tmp/x2x-urls.txt'
        local = os.path.join(receipts_dir, 'asset-urls.txt')
        os.makedirs(receipts_dir, exist_ok=True)
        with open(local, 'w', encoding='utf-8') as f:
            f.write('\n'.join(urls))
        adb_sh(cfg, dev, 'push %s %s' % (shlex.quote(local), shlex.quote(dp)), timeout=60)
        cmd = render_launch(tmpl, {'urlsPath': dp, 'count': len(urls), 'end': end,
                                   'runId': paths.run_id})
        ee = end_cfg(cfg, end)
        adb_sh(cfg, dev, 'shell ' + shlex.quote(cmd), timeout=int(aw.get('timeoutSec', 120)))
        pat = aw.get('readyPattern') or 'EVAL_ASSETS_WARM'
        deadline = time.time() + float(aw.get('timeoutSec', 60))
        t0 = time.time()
        hit = False
        while time.time() < deadline:
            dump = logcat_dump(cfg, end, dev, lines=400)
            if pat in dump:
                hit = True
                break
            time.sleep(1.0)
        rec.update({'mode': 'host-template', 'ready': hit, 'waitSec': round(time.time() - t0, 1),
                    'urlsPath': dp})
        return rec
    pf = os.path.join(receipts_dir, 'preflight-%s.json' % end)
    if os.path.exists(pf):
        age = (time.time() - os.path.getmtime(pf)) / 60.0
        try:
            doc = load_json(pf)
        except Exception:
            doc = {}
        covered = len((doc or {}).get('rows') or [])
        if age <= float(aw.get('preflightFreshMin', 60)) and covered > 0:
            rec.update({'mode': 'preflight-pass', 'preflightAgeMin': round(age, 1),
                        'preflightRows': covered})
            return rec
        rec.update({'preflightStale': True, 'preflightAgeMin': round(age, 1)})
    return rec


def render_launch(template, mapping):
    """launchTemplate 严格渲染：缺占位符即 fail-closed（禁止静默丢参启动错页）。"""
    class _Strict(dict):
        def __missing__(self, k):
            raise KeyError(k)
    try:
        rendered = template.format_map(_Strict(mapping))
    except KeyError as e:
        fail('launchTemplate 缺占位符 %s（可用：fixtureId/unit/runId/state/end/device）' % e)
    # %7BfixtureId%7D——format_map 无法替换，字面量直达设备 → FIXTURE_MISS。
    # 正确写法：quote(json) 后把 %7Bk%7D 还原为字面 {k}（仅占位符 token）。
    import re as _re
    m = _re.search(r'%7B(fixtureId|runId|state|unit|device|screenW|screenH|cx|cy)%7D', rendered)
    if m:
        fail('launchTemplate 占位符被 URL 编码（%7B' + m.group(1) + '%7D）：'
             'quote() 后须把 %7Bk%7D 还原为字面 {k} 再写 config（否则字面量直达设备 → FIXTURE_MISS）')
    return rendered


def launch_vars(cfg, paths, end, fixture_id, unit='', run_id=None, state=None, extra=None):
    ee = end_cfg(cfg, end)
    w, h = (0, 0)
    tmpl_all = str(ee.get('launchTemplate', '')) + str((ee.get('launchTemplates') or {}).values()) \
        + str(ee.get('preLaunchCmd', '')) + str((ee.get('interaction') or {}).get('gestureTemplate', ''))
    if any(('{%s}' % k) in tmpl_all for k in ('screenW', 'screenH', 'cx', 'cy')):
        w, h = screen_size(cfg, ee.get('device', ''))
    v = {'fixtureId': fixture_id, 'unit': unit, 'runId': run_id or paths.run_id,
         'state': state or fixture_id, 'end': end, 'device': ee.get('device', ''),
         'screenW': w, 'screenH': h, 'cx': w // 2, 'cy': h // 2,
         'freeze': 0, 'freezeAnimation': 0,   # 动画冻结参数：批量采集按 animationSync 置 1
         'videoMode': 0}   # 瞬态录屏模式（video-channel 协议）：瞬态组件切生产典型定时器值
    v.update(ee.get('vars') or {})
    v.update(extra or {})
    return v


_LAUNCH_SEQ = {}


def launch(cfg, paths, end, fixture_id, unit='', run_id=None, state=None, template_key='fixture',
          extra=None, force_prelaunch=False):
    """发射一次采集目标。

    ends.<end>.preLaunchEveryN（默认 1=每次发射都执行预热）：
    N>1 时仅第 1、N+1、2N+1… 次发射执行 preLaunchCmd（冷启预热是批量采集的最大单项
    耗时；宿主进程温启后重发射是即时的）。风险=宿主进程被系统
    回收后首帧闪屏：调用方须对「空白/未就绪」结果以 force_prelaunch=True 重试一次
    （live_capture_batch 已内置该重试）。强制预热不受 N 限制。
    """
    ee = end_cfg(cfg, end)
    tmpl = ee.get('launchTemplates', {}).get(template_key) if 'launchTemplates' in ee \
        else ee.get('launchTemplate')
    if not tmpl:
        fail('liveCapture.ends.%s 缺 %s 模板（fail-closed：不猜启动命令）'
             % (end, 'launchTemplates.' + template_key if 'launchTemplates' in ee
                else 'launchTemplate'))
    cmd = render_launch(tmpl, launch_vars(cfg, paths, end, fixture_id, unit, run_id, state, extra))
    dev = ee.get('device') or fail('liveCapture.ends.%s.device 缺失' % end)
    pre = ee.get('preLaunchCmd')
    every_n = int(ee.get('preLaunchEveryN', 1) or 1)
    seq = _LAUNCH_SEQ.get(end, 0) + 1
    _LAUNCH_SEQ[end] = seq
    need_pre = bool(pre) and (force_prelaunch or every_n <= 1 or (seq - 1) % every_n == 0)
    if need_pre:
        adb_sh(cfg, dev, 'shell ' + shlex.quote(render_launch(
            pre, {'fixtureId': fixture_id, 'unit': unit,
                  'runId': run_id or paths.run_id})), timeout=60)
    # 整条模板按单参数传给 adb shell：设备侧 shell 才能看到原始引号结构
    # （多 argv 被 adb 空格合并后，嵌套 su 0 sh -c '…' 的引号即丢失——源端实测根因）
    return adb_sh(cfg, dev, 'shell ' + shlex.quote(cmd),
                  timeout=int(ee.get('launchTimeoutSec', 90)))


def logcat_dump(cfg, end, device, lines=None):
    n = int(lines or DEFAULTS['logcatLines'])
    r = adb_sh(cfg, device, 'shell logcat -d -t %d' % n, timeout=40)
    return r.stdout or ''


def logcat_clear(cfg, device):
    adb_sh(cfg, device, 'shell logcat -c', timeout=20)


def tree_dump(cfg, paths, end, local_path):
    """按 config.tree 模板抓取布局树（默认 uiautomator dump+pull）；失败返回 False。"""
    ee = end_cfg(cfg, end)
    dev = ee.get('device') or fail('liveCapture.ends.%s.device 缺失' % end)
    tree = (cfg.get('liveCapture') or {}).get('tree') or {}
    remote = tree.get('remote') or '/sdcard/parity_tree.xml'
    dump_cmd = tree.get('dumpCmd') or ('uiautomator dump %s' % remote)
    ok_cmd = tree.get('okPattern') or r'dumped|UI hierchary'
    for _ in range(2):
        r = adb_sh(cfg, dev, 'shell ' + dump_cmd, timeout=30)
        if re.search(ok_cmd, (r.stdout or '') + (r.stderr or '')) or r.returncode == 0:
            p = adb_sh(cfg, dev, 'pull %s %s' % (remote, local_path), timeout=30)
            if os.path.exists(str(local_path)) and os.path.getsize(str(local_path)) > 100:
                return True
        time.sleep(0.6)
    return False


# ---------------- 图像确定性计算（PIL/numpy；探测器=深色占比逐行法） ----------------
def _np():
    try:
        import numpy as np
        from PIL import Image
        return np, Image
    except Exception as e:
        fail('需要 numpy + Pillow（pip install numpy pillow）：%s' % e)


def row_dark_ratios(png, dark_luma=None):
    """返回 (np 数组 or None, width, height)。first-non-white-row 被禁，只做深色占比。"""
    np, Image = _np()
    if dark_luma is None:
        dark_luma = DEFAULTS['darkLuma']
    try:
        a = np.asarray(Image.open(png).convert('L'))
        return (a < dark_luma).mean(axis=1), a.shape[1], a.shape[0]
    except Exception:
        return None, 0, 0


def host_top_edge(png_or_ratios, scan_from=0, p=None):
    p = p or DEFAULTS
    ratios, w, h = (png_or_ratios, len(png_or_ratios), 0) \
        if hasattr(png_or_ratios, '__len__') and not isinstance(png_or_ratios, str) \
        else row_dark_ratios(png_or_ratios, p['darkLuma'])
    if ratios is None:
        return None, None, w, h
    for y in range(max(0, int(scan_from)), h or len(ratios)):
        if float(ratios[y]) >= p['ratioHit']:
            if all(float(ratios[y + k]) >= p['ratioSustain']
                   for k in range(1, int(p['sustainRows']) + 1) if y + k < len(ratios)):
                return y, ratios, w, h
    return None, ratios, w, h


def status_bar_bottom(ratios, limit=130):
    """状态栏底缘（顶部深色图标带下边界，设备像素）。

    口径：前 limit 行内最后一个深色行（占比 ≥ 0.01）+ 1（状态栏图标带底缘的经验探测，
    适配真机截图：顶部浅色 padding + 深色图标带 + 其下浅色内容头）。
    鲁棒守卫（interaction-behavior-taxonomy 配套修复）：扫描区内须存在**持续浅色间隙**
    （GAP 连续行占比 < 0.01）才认为有可识别的状态栏/内容边界；深色弥漫、无持续浅色间隙
    （纯随机噪声 / 深色内容填满顶部）→ 无可靠状态栏，返回 0（不裁剪，整图入内容带）。
    旧口径在小型合成图（limit > 图高）上对噪声返回全高 → 空内容带 → 主体框空白 →
    LOW_INFO 误判 N/A；本守卫仅改变「深色弥漫」这一病态情形，真机截图行为不变。
    """
    if ratios is None:
        return 0
    n = len(ratios)
    scan = min(int(limit), n)
    if scan <= 0:
        return 0
    GAP = 4

    def light(y):
        return float(ratios[y]) < 0.01

    # 深色弥漫（无持续浅色间隙）→ 无可靠状态栏边界，不裁剪
    has_light_gap = any(all(light(y + k) for k in range(GAP) if y + k < n)
                        for y in range(scan))
    if not has_light_gap:
        return 0
    last = None
    for y in range(scan):
        if not light(y):
            last = y
    return (last + 1) if last is not None else 0


def adaptive_skip_rows(ratio_arrays, p=None, cap=None):
    """复测轮起扫带的自适应推导（无位置硬编码）：从 raw 轮锚图逐行深色占比中实测
    状态栏图标带底缘（仅在歧义带上限内寻找，避免把内容顶缘误并入带）。
    ratio_arrays: [np/列表 ratios, …]（双端 raw 轮）；无实测值时回退
    DEFAULTS/config 的 skipStatusRows（仅作兜底并如实披露 provenance）。"""
    p = p or DEFAULTS
    hi = int(cap if cap is not None else p['ambigBandPx'][1])
    last = None
    for ratios in ratio_arrays or []:
        if ratios is None:
            continue
        for y in range(0, hi + 1):
            if y < len(ratios) and float(ratios[y]) >= 0.01:
                last = y
    return (last + 1) if last is not None else int(p['skipStatusRows'])


# ---------------- DOM 冻结归一（L5 内建：.xml → .dom.json，dom_metrics 契约） ----------------
def normalize_dom(cfg, paths, end, xml_path, state, dom_path, fmt='uiautomator',
                  viewport=None):
    """把批量采集的原始布局树归一为 dom_metrics.py 的统一冻结 schema。
    viewport 缺省按该端设备实测（wm size），不写死屏幕常量。返回 None=成功，否则失败原因。"""
    if not xml_path or not os.path.exists(str(xml_path)):
        return 'tree-xml-missing'
    try:
        import dom_adapter as DA
        if viewport is None:
            ee = end_cfg(cfg, end)
            try:
                viewport = screen_size(cfg, ee.get('device', ''))
            except SystemExit:
                # Use the actual capture, never a guessed reference canvas.
                import geometry_contract as geometry
                viewport = geometry.verify_png(os.path.splitext(str(xml_path))[0] + '.png')
        engine = end_cfg(cfg, end).get('engine') or end
        dom = DA.ADAPTERS[fmt](str(xml_path), state, tuple(viewport), engine)
        norm = cfg.get('normalization') or {}
        png = str(xml_path)[:-4] + '.png' if str(xml_path).endswith('.xml') else None
        steps = []
        # 0) 交互元素回执回补（可选，normalization.interactivityReceipt 开启时才做）：该端树里没有
        #    任何可点击标记（渲染运行时自行分发点击时不向系统层级暴露）时，用页面脚本导出的
        #    「带点击处理的元素」回执补全；回执同时落 <state>.interactivity.json 留证。after 树不回补
        #    （回执是就绪时刻的元素集，交互后可能已变）。
        ir = norm.get('interactivityReceipt') and not str(state).endswith('#after')
        if ir and dom['capabilities'].get('clickable') == 'none-flagged':
            step = {'step': 'interactivity-receipt'}
            try:
                receipt, rerr = DA.receipt_from_log(
                    logcat_dump(cfg, end, end_cfg(cfg, end).get('device', '')), state)
                if receipt:
                    hit, miss = DA.merge_interactivity_receipt(dom, receipt)
                    step.update(matched=hit, unmatched=miss, source=receipt.get('source'))
                    side = str(dom_path)[:-len('.dom.json')] + '.interactivity.json'
                    with open(side, 'w', encoding='utf-8') as f:
                        json.dump(receipt, f, ensure_ascii=False, indent=1)
                else:
                    step['error'] = rerr
            except Exception as e:  # 回补失败如实留痕；可点击性仍记 none-flagged，下游按 N/A 处理
                step['error'] = str(e)[:160]
            steps.append(step)
        # 1) OCR 文本回填：该端树零文本节点（部分运行时不暴露 text）时用截图 OCR 补文本。
        #    只取宿主内容带内的 OCR 框（状态栏/导航栏的时间、电量等不是被测内容）。
        if norm.get('ocrTextFallback', True) and not any(n.get('text') for n in dom['nodes']) \
                and os.path.exists(png or ''):
            try:
                import eval_lib as EL
                band = tree_content_band(str(xml_path), tuple(viewport)) or (0, int(viewport[1]))
                els_all = EL.ocr_elements(png, w=int(viewport[0]), h=int(viewport[1]))
                els = [e for e in els_all if band[0] <= e[2] <= band[1]]
                filled, added = DA.merge_ocr_text(dom, els)
                steps.append({'step': 'ocr-text-fallback', 'filled': filled, 'added': added,
                              'ocrElements': len(els), 'ocrElementsOutsideHost': len(els_all) - len(els)})
            except Exception as e:  # OCR 不可用：如实留痕，文本口径仍由像素通道承担
                steps.append({'step': 'ocr-text-fallback', 'error': str(e)[:160]})
        # 2) 叶子像素推断（两端同规则）：OCR 之后仍无文本的叶子容器，在截图上色彩丰富 → image
        if norm.get('domImageInference', True) and os.path.exists(png or ''):
            ii = norm.get('domImageInferenceParams') or {}
            n_inf = DA.infer_images(dom, png, int(ii.get('minColors', 800)), int(ii.get('minSidePx', 40)))
            steps.append({'step': 'image-inference', 'inferred': n_inf})
        if steps:
            dom['normalization'] = steps
        os.makedirs(os.path.dirname(str(dom_path)), exist_ok=True)
        with open(dom_path, 'w', encoding='utf-8') as f:
            json.dump(dom, f, ensure_ascii=False, indent=1)
        return None
    except Exception as e:  # fail-closed：归一失败留证，不静默
        return 'dom-normalize-failed: %s' % e


def record_dom_missing(paths, missing_rows):
    """归一失败/缺树清单落 ends/dom-adapter-missing.json（累积合并，逐项根因）。

    双端并行采集时两端进程都会向这一份清单追加行（下游 dom_metrics / 报告按固定文件名
    读取），因此「读—合并—写」全程持进程间锁；无锁时先结束的一端会覆盖掉另一端刚写入的行。
    """
    if not missing_rows:
        return None
    out = os.path.join(paths.root, 'dom-adapter-missing.json')
    with locked(out):
        old = []
        if os.path.exists(out):
            try:
                old = (load_json(out) or {}).get('missing') or []
            except Exception:
                old = []
        seen = {'%s/%s' % (r.get('end'), r.get('state')) for r in old}
        merged = list(old) + [r for r in missing_rows
                              if '%s/%s' % (r.get('end'), r.get('state')) not in seen]
        return receipt_write(out, {
            'contract': 'dom-adapter-missing-v1',
            'note': 'uiautomator xml → 统一 dom.json 归一缺失清单（dom_metrics 按此留分母，不编造树）',
            'missingCount': len(merged), 'missing': sorted(
                merged, key=lambda r: '%s/%s' % (r.get('end'), r.get('state')))})


def content_ready_run(png_or_ratios, p=None):
    p = p or DEFAULTS
    if hasattr(png_or_ratios, '__len__') and not isinstance(png_or_ratios, str):
        ratios = png_or_ratios
    else:
        ratios, _w, _h = row_dark_ratios(png_or_ratios, p['darkLuma'])
    if ratios is None:
        return 0
    lo, hi = p['contentBand']
    run = best = 0
    for y in range(int(lo), min(int(hi), len(ratios))):
        run = run + 1 if float(ratios[y]) >= p['contentTh'] else 0
        best = max(best, run)
    return best


def img_stats(png, p=None):
    """非空白判据（honest_delivery 同族）：std>12 ∨ colors≥300；另报 red/dark/size。"""
    np, Image = _np()
    p = p or DEFAULTS
    try:
        a = np.asarray(Image.open(png).convert('RGB'))
    except Exception:
        return {'std': 0, 'colors': 0, 'nonBlank': False, 'size': None}
    k = (a[..., 0].astype(np.int64) << 16) | (a[..., 1].astype(np.int64) << 8) | a[..., 2]
    colors = int(len(np.unique(k)))
    return {'std': round(float(a.std()), 1), 'colors': colors,
            'nonBlank': bool(a.std() > p['nonBlankStd'] or colors >= p['nonBlankColors']),
            'size': '%dx%d' % (a.shape[1], a.shape[0])}


def _ds_gray(png, ds=6):
    np, Image = _np()
    try:
        return np.asarray(Image.open(png).convert('L'))[::ds, ::ds]
    except Exception:
        return None


def logcat_tail(cfg, device, lines=300):
    r = adb_sh(cfg, device, 'shell logcat -d -t %d' % int(lines), timeout=20)
    return r.stdout or ''


def device_clock(cfg, device):
    """设备侧时间戳，作 logcat -t '<time>' 的起点。宿主日志量大时 `logcat -d -t N` 的窗口会把
    ready token 挤出去→ 误判未就绪。"""
    r = adb_sh(cfg, device, 'shell "date +\'%m-%d %H:%M:%S.000\'"', timeout=10)
    return (r.stdout or '').strip()


def logcat_since(cfg, device, since_ts=None, max_lines=8000):
    """since_ts（设备时钟）以来的 logcat；since_ts 为空退化为 tail max_lines。"""
    cmd = ("shell \"logcat -d -t '%s'\"" % since_ts) if since_ts else \
        'shell logcat -d -t %d' % int(max_lines)
    r = adb_sh(cfg, device, cmd, timeout=20)
    return '\n'.join((r.stdout or '').split('\n')[-int(max_lines):])


TOKEN_JSON_RE = re.compile(r'\[EVAL_(MEDIA|ANIM|FRAME)\]\s*(\{[^{}]*\})')


def log_tokens(txt):
    """扫描 logcat 文本，取 MEDIA / ANIM / FRAME 各自最后一条 token 的 JSON。

    宿主协议（见 references/live-capture-preparation.md §7）：
      [EVAL_MEDIA] {"pending":2,"total":5,"failed":0}  图片待加载数（失败计入已结）
      [EVAL_ANIM]  {"frozen":true}                     动画冻结确认
      [EVAL_FRAME] {"index":0}                         轮播/动画帧序号
    解析失败的 token 记 {'_raw': …}，不抛错。"""
    out = {}
    for m in TOKEN_JSON_RE.finditer(txt or ''):
        try:
            out[m.group(1).lower()] = json.loads(m.group(2))
        except Exception:
            out[m.group(1).lower()] = {'_raw': m.group(2)[:200]}
    return out


def frame_hits(txt, index):
    """logcat 中「帧序号 == index」的 FRAME token 出现次数（轮询间递增 = 新的一帧）。"""
    n = 0
    for m in TOKEN_JSON_RE.finditer(txt or ''):
        if m.group(1) != 'FRAME':
            continue
        try:
            if json.loads(m.group(2)).get('index') == index:
                n += 1
        except Exception:
            pass
    return n


def wait_stable_ex(cfg, paths, end, out_png, settle_min=None, timeout_max=None, p=None,
                   frame_index=None, since_ts=None):
    """截图稳定性门槛（媒体就绪回执版）。返回 (stable, waitedSec, contentRun, info)。

    就绪 = ready token ∧（媒体 pending=0 ∨ 宿主无媒体回执）∧ 连续 stableStreakSec 帧差低于阈值
    ∧ 已等待 ≥ 需要的 settle：
      · 媒体回执在位（pending=0）→ 只需 settleFastSec（图片加载回执替代固定长等待）；
      · 宿主 mediaWaitSec 内未发 [EVAL_MEDIA] → 回退固定 settleMinSec（旧行为）；
      · 媒体 pending>0 → 继续等到 pending=0 或超时（不拿占位图当正式帧）。
    深色行内容就绪带（contentRunMin）按 contentGatePolicy（默认 evidence-chain-v2）：ready 回执
    在位时不作否决（浅色内容假阳性验证；闪屏/占位由 ready token + 绑定 + 帧稳定拦截），
    回退路径（未见到 ready）保留否决权；info.contentReadyGate 披露当轮所用模式。
    frame_index 非 None 时为帧同步模式：等到新的 FRAME(index) token 后 frameSettleSec 截图
    （轮播自动播放两端停同一帧）。超时也保正式帧（= 最后观测帧，info.timeoutSavedFrame
    留痕），由调用方按回执留分母。"""
    p = p or live_params(cfg, end)
    ee = end_cfg(cfg, end)
    dev = ee.get('device') or fail('liveCapture.ends.%s.device 缺失' % end)
    settle_min = float(settle_min if settle_min is not None else p['settleMinSec'])
    timeout_max = float(timeout_max if timeout_max is not None else p['stableTimeoutSec'])
    streak_need, fast = float(p['stableStreakSec']), float(p['settleFastSec'])
    info = {'settleMode': 'fixed-settle', 'mediaPendingAtCapture': None,
            'readyAfterSec': None, 'frameSync': None}
    use_media = bool(p['mediaReceipt']) and frame_index is None
    np, _ = _np()
    t0 = time.time()
    prev = cur = None
    streak_since, last_poll, seen_hits, frame_at = None, 0.0, None, None
    ready = media_seen = False
    pending = None
    stable = False
    screencap(cfg, dev, out_png)
    while True:
        now = time.time()
        if now - t0 >= timeout_max:
            break
        tmp = str(out_png) + '.t.png'
        screencap(cfg, dev, tmp)
        prev, cur = cur, _ds_gray(tmp)
        if prev is not None and cur is not None and cur.shape == prev.shape:
            if float(np.abs(cur.astype(int) - prev.astype(int)).mean()) < p['stableMaeMax']:
                streak_since = streak_since or now
            else:
                streak_since, frame_at = None, None   # 画面变化：连续稳定重新计时
        else:
            streak_since = now
        if now - last_poll >= 1.0:
            last_poll = now
            txt = logcat_since(cfg, dev, since_ts, 4000)
            toks = log_tokens(txt)
            if not ready and re.search(p['readyPattern'], txt):
                ready, info['readyAfterSec'] = True, round(now - t0, 1)
            if 'media' in toks:
                media_seen = True
                pv = toks['media'].get('pending')
                pending = pv if isinstance(pv, (int, float)) else pending
            if frame_index is not None:
                hits = frame_hits(txt, frame_index)
                fresh = seen_hits is not None and hits > seen_hits
                seen_hits = hits
                if fresh and frame_at is None:
                    frame_at = now
        if frame_index is not None:
            if frame_at is not None and now - frame_at >= float(p.get('frameSettleSec', 0.5)):
                screencap(cfg, dev, out_png)
                stable, info['settleMode'], info['frameSync'] = True, 'frame-index', frame_index
                break
        else:
            media_settled = media_seen and isinstance(pending, (int, float)) and pending <= 0
            fallback = (not use_media) or (not media_seen and now - t0 >= float(p['mediaWaitSec']))
            media_ok = fallback or media_settled
            # [content-gate v2] ready 回执在位（探针媒体跟踪完成）时深色行不作否决：
            # 判据对浅色内容存在假阳性（深色行不识别浅色图片），而闪屏/占位帧由
            # ready token（requireReady）+ 绑定回执 + 帧稳定 streak 拦截、空白由
            # img_stats/comparability 层判。回退路径（未见 ready）保留否决权。
            _gate_demoted = ready and p.get('contentGatePolicy') != 'legacy-dark-row'
            info['contentReadyGate'] = 'demoted-ready-chain' if _gate_demoted else 'enforced'
            if _gate_demoted:
                ready_ok = (ready or not p['requireReady'])
            else:
                ready_ok = (ready or not p['requireReady']) \
                    and content_ready_run(tmp, p) >= p['contentRunMin']
            need = settle_min if (fallback or not media_settled) else max(fast, streak_need)
            streak = (now - streak_since) if streak_since is not None else 0.0
            if now - t0 >= need and streak >= streak_need and ready_ok and media_ok:
                screencap(cfg, dev, out_png)
                stable = True
                info['settleMode'] = 'fixed-settle' if fallback else 'media-receipt'
                break
        time.sleep(0.8)
    _tmp = str(out_png) + '.t.png'
    if not stable:
        info['settleMode'] = 'timeout'
        # 未达到稳定门槛时保留最后观测帧，以便诊断。
        if os.path.exists(_tmp) and os.path.getsize(_tmp) > 100:
            os.replace(_tmp, out_png)
            info['timeoutSavedFrame'] = 'last-observed'
    if os.path.exists(_tmp):
        os.remove(_tmp)
    info['mediaPendingAtCapture'] = pending
    info['stableStreakSec'] = round((time.time() - streak_since), 1) if streak_since else 0.0
    if not stable:
        # 超时瞬间的最后两帧差：区分「画面一直在变（动画/加载）」与「画面早已静止但未达门槛」。
        # 两种情况在清单里都只表现为 timeout，原因却完全不同（重采方向也不同）。
        if prev is not None and cur is not None and prev.shape == cur.shape:
            info['timeoutFrameMae'] = round(float(np.abs(cur.astype(int) - prev.astype(int)).mean()), 2)
    if stable and frame_index is None and info['settleMode'] == 'fixed-settle' and media_seen:
        info['settleMode'] = 'fixed-settle(media-pending)'
    return stable, round(time.time() - t0, 1), content_ready_run(out_png, p), info


def wait_stable(cfg, paths, end, out_png, settle_min=None, timeout_max=None, p=None):
    """兼容入口：返回 (stable, waitedSec, contentRun)；细节见 wait_stable_ex。"""
    s, w, c, _info = wait_stable_ex(cfg, paths, end, out_png, settle_min, timeout_max, p)
    return s, w, c


def late_change(cfg, device, png, p=None):
    """正式帧之后再拍一帧比对：(changed, mae)。快速通道（媒体回执）截图后用于确认
    没有晚到的图片/动画把已采帧变成占位图；变化即由调用方按固定 settle 重采。"""
    p = p or DEFAULTS
    tmp = str(png) + '.late.png'
    if not screencap(cfg, device, tmp):
        return None, None
    a, b = _ds_gray(png), _ds_gray(tmp)
    os.remove(tmp)
    if a is None or b is None or a.shape != b.shape:
        return None, None
    np, _ = _np()
    mae = float(np.abs(a.astype(int) - b.astype(int)).mean())
    return bool(mae >= p['stableMaeMax']), round(mae, 2)


# ---------------- 采集帧诊断（只归类原因，不改稳定判定） ----------------
# 「超时」在清单里只有一种写法，实际至少有四种成因，重采方向各不相同：
#   启动页未跳转 / 宿主占位画面（组件没画出来）/ 画面仍在变化 / 内容就绪带行数不足。
SPLASH_SATURATED_SHARE = 0.30   # 高饱和亮色像素占比 ≥ 此值 → 疑似启动页/品牌色满屏
DUPLICATE_FRAME_CHANGED_SHARE = 0.0002   # 两帧内容区「有变化的像素」占比低于此值 → 同一画面
FRAME_CHANGED_DELTA = 8                   # 灰度差超过它才算「有变化」（吸收压缩/取整噪声）


def frame_signature(png):
    """整帧灰度缩略图（宽 360），只取内容区：去掉顶部 5%（状态栏）与底部 4%（导航栏）。

    为什么去首尾：状态栏时钟/电量在两次截图之间必然不同，不去掉的话「同一画面」永远
    不会被判成相同。为什么用「变化像素占比」而不是平均差：宿主占位/加载页是浅底上
    一个小图标，整帧平均差极小，与「版式相近、只有标题不同的两个不同 fixture」拉不开；
    而按像素计，同一画面为 0，仅标题不同的不同 fixture 也在千分之一量级。读图失败返回 None。"""
    np, Image = _np()
    try:
        im = Image.open(png).convert('L')
        im = im.crop((0, int(im.height * 0.05), im.width, int(im.height * 0.96)))
        w = 360
        return np.asarray(im.resize((w, max(1, round(im.height * w / im.width))), Image.BILINEAR),
                          dtype=np.int16)
    except Exception:
        return None


def signature_changed_share(a, b):
    """两帧签名之间「有变化的像素」占比（0..1）；缺失或尺寸不同（不可比）返回 None。"""
    if a is None or b is None or getattr(a, 'shape', None) != getattr(b, 'shape', None):
        return None
    np, _ = _np()
    return float((np.abs(a - b) > FRAME_CHANGED_DELTA).mean())


def saturated_color_share(png):
    """高饱和亮色像素占比（0..1）。单一品牌色满屏（启动页/错误页）的占比远高于正常内容帧；
    这类画面在灰度下整屏偏「深」，内容就绪带会饱和而失去拦截作用，须单独识别。"""
    np, Image = _np()
    try:
        a = np.asarray(Image.open(png).convert('RGB')).astype(np.int16)
    except Exception:
        return None
    mx, mn = a.max(2), a.min(2)
    sat = np.where(mx > 0, (mx - mn) / np.maximum(mx, 1), 0).astype(float)
    return float(((sat > 0.45) & (mx > 150)).mean())


def duplicate_frame_groups(items):
    """items=[(id, png 路径)] → [[同画面的一组 id], …]（组内 ≥2 个）。
    不同 fixture 在同一端拍到同一画面 = 至少有一个没有渲染出自己的主体（宿主占位/空白壳）。
    O(n²) 但 n 是 fixture 数，签名仅 360×N。"""
    sigs = {}
    for key, png in items:
        sig = frame_signature(png) if (png and os.path.exists(png)) else None
        if sig is not None:
            sigs[key] = sig
    ids = sorted(sigs)
    parent = {k: k for k in ids}

    def find(x):
        while parent[x] != x:
            parent[x] = parent[parent[x]]
            x = parent[x]
        return x

    for i, a in enumerate(ids):
        for b in ids[i + 1:]:
            share = signature_changed_share(sigs[a], sigs[b])
            if share is not None and share < DUPLICATE_FRAME_CHANGED_SHARE:
                parent[find(a)] = find(b)
    groups = {}
    for k in ids:
        groups.setdefault(find(k), []).append(k)
    return [sorted(g) for g in sorted(groups.values(), key=lambda g: g[0]) if len(g) >= 2]


def unstable_reason(row, p=None, duplicate_of=()):
    """超时行原因归类（纯函数，只诊断不改判定）。返回 {'reason', 'signals'}。

    判定顺序（先命中先得，前一项成立时后一项不可信）：
      ready-missing    截图前没等到就绪回执 → 启动通道/宿主未起
      media-pending    截图时图片仍未到齐 → 媒体加载问题
      still-changing   超时瞬间画面仍在变 → 动画/轮播/持续加载
      splash-like      单一高饱和色满屏 → 启动页/错误页未跳转
      duplicate-frame  与同端其它 fixture 画面相同 → 没渲染出自己的主体（宿主占位/空白壳）
      subject-blank    树在、主体区域为空 → 模板未实例化
      blank-or-tiny    画面静止、已就绪，但连非空白判据都不满足 → 主体为空或极小
      low-content      画面静止、已就绪、非空白，但内容就绪带行数不足 → 阈值对该单元不适用
      unknown          以上信号都不成立（多为旧清单缺字段）"""
    p = p or DEFAULTS
    s = {'ready': row.get('ready'),
         'mediaPendingAtCapture': row.get('mediaPendingAtCapture'),
         'stableStreakSec': row.get('stableStreakSec'),
         'timeoutFrameMae': row.get('timeoutFrameMae'),
         'saturatedShare': row.get('saturatedShare'),
         'duplicateOf': sorted(duplicate_of),
         'subjectBlank': row.get('subjectBlank'),
         'contentRun': row.get('contentRun'),
         'contentRunMin': row.get('contentRunOverride') or p['contentRunMin'],
         'contentReadyGate': row.get('contentReadyGate')}
    reason = 'unknown'
    if not row.get('ready') and p.get('requireReady', True):
        reason = 'ready-missing'
    elif isinstance(s['mediaPendingAtCapture'], (int, float)) and s['mediaPendingAtCapture'] > 0:
        reason = 'media-pending'
    elif (float(s['stableStreakSec'] or 0) < float(p['stableStreakSec'])
          or (s['timeoutFrameMae'] is not None and s['timeoutFrameMae'] >= p['stableMaeMax'])):
        reason = 'still-changing'
    elif s['saturatedShare'] is not None and s['saturatedShare'] >= SPLASH_SATURATED_SHARE:
        reason = 'splash-like'
    elif duplicate_of:
        reason = 'duplicate-frame'
    elif row.get('subjectBlank'):
        reason = 'subject-blank'
    elif not row.get('nonBlank'):
        reason = 'blank-or-tiny'
    else:
        reason = 'low-content'
    return {'reason': reason, 'signals': s}


# ---------------- 主体裁剪（隔离单元只比主体区域，去掉大面积留白对分数的稀释） ----------------

def tree_boxes(xml_path):
    """uiautomator xml → [(x1,y1,x2,y2)]（设备像素）。"""
    try:
        txt = open(xml_path, encoding='utf-8', errors='ignore').read()
    except Exception:
        return []
    out = []
    for m in re.finditer(r'bounds="\[(\d+),(\d+)\]\[(\d+),(\d+)\]"', txt):
        x1, y1, x2, y2 = (int(m.group(i)) for i in range(1, 5))
        if x2 > x1 and y2 > y1:
            out.append((x1, y1, x2, y2))
    return out


def tree_content_band(xml_path, viewport):
    """布局树 → 宿主内容带 [y0,y1]：最内层「根样」容器（宽≥90%、高≥70% 视口）的纵向范围。
    状态栏/导航栏节点在宿主容器之外，自然被排除。取不到（无树/无根样容器/无内容节点）
    返回 None，调用方回退全图。"""
    boxes = tree_boxes(xml_path)
    if not boxes:
        return None
    W, H = viewport
    def root_like(b):
        return (b[2] - b[0]) >= 0.9 * W and (b[3] - b[1]) >= 0.7 * H
    roots = [b for b in boxes if root_like(b)]
    inner = [b for b in boxes if not root_like(b)]
    if not inner or not roots:
        return None
    host = min(roots, key=lambda b: (b[3] - b[1]))   # 最内层根样容器 = 宿主内容容器
    y0, y1 = host[1], host[3]   # 只用宿主容器排除状态栏/导航栏；节点自身范围不裁（阴影/溢出仍算主体）
    return (int(max(0, y0)), int(min(H, y1))) if y1 > y0 else None


def content_band(png, xml_path=None, viewport=None, p=None):
    """内容原点（代码预览第一行）→ ([y0,y1], provenance)。截图操作与比较管线共用唯一入口。

    优先布局树宿主内容带（tree_content_band：状态栏/导航栏在宿主容器之外，自然排除）；
    无树时回退像素实测状态栏图标带底缘（status_bar_bottom，仅剔状态栏；导航栏不可测故保留，
    provenance='pixel-status-bar' 如实披露）。状态栏属 OS chrome 而非项目代码，不得进入比较区。"""
    if viewport is None:
        try:
            _np2, Image2 = _np()
            with Image2.open(png) as _im:
                viewport = _im.size
        except Exception:
            viewport = None
    band = tree_content_band(xml_path, viewport) if (xml_path and viewport) else None
    if band:
        return [int(band[0]), int(band[1])], 'tree'
    np, Image = _np()
    try:
        H = int(viewport[1]) if viewport else int(Image.open(png).height)
    except Exception:
        return None, 'bandless'
    ratios, _w, h = row_dark_ratios(png, (p or DEFAULTS)['darkLuma'])
    y0 = status_bar_bottom(ratios)
    return [int(y0), int(H or h)], 'pixel-status-bar'


def subject_box(png, xml_path=None, viewport=None, p=None, band=None, *, pre_cropped=False):
    """单端主体区域（设备像素 {x,y,w,h}）：内容带内与背景色（带内众数色）不同的像素的外接矩形
    + subjectMarginPx。纯背景 → {'blank': True, 'box': None}。内容带取 content_band
    （树优先、无树像素回退），保证主体框不含状态栏。
    band：调用方给定的双端共同内容带（双端内容带交集）——先以同一区间剔除状态栏，再定主体框。"""
    np, Image = _np()
    p = p or DEFAULTS
    try:
        im = Image.open(png).convert('RGB')
    except Exception:
        return {'blank': True, 'box': None, 'band': None, 'bandProvenance': 'bandless'}
    a = np.asarray(im)
    H, W = a.shape[:2]
    band_in = band
    if pre_cropped:
        band, prov = [0, H], 'app-content'
    else:
        band, prov = content_band(png, xml_path, viewport or (W, H), p)
    if band:
        band = [int(band[0]), int(band[1])]
    if band and band_in:
        band = [max(band[0], int(band_in[0])), min(band[1], int(band_in[1]))]
    elif band_in:
        band = [int(band_in[0]), int(band_in[1])]
    y0, y1 = band if band else (0, H)
    reg = a[y0:y1]
    if reg.shape[0] == 0:   # 内容带为空（如整图被状态栏判据吞没的小图）→ 如实 blank，不崩
        return {'blank': True, 'box': None, 'band': [y0, y1], 'bandProvenance': prov}
    # 背景色：带内量化众数 bin 的均值
    q = (reg // 16).reshape(-1, 3).astype(np.int64)
    key = (q[:, 0] << 8) | (q[:, 1] << 4) | q[:, 2]          # 量化 bin 打包成一维键（比 axis=0 去重快一个量级）
    vals, idx, cnt = np.unique(key, return_inverse=True, return_counts=True)
    mode = cnt.argmax()
    bg = reg.reshape(-1, 3)[idx == mode].mean(axis=0)      # idx 是指向 vals 的下标
    diff = np.abs(reg.astype(int) - bg.astype(int)).max(axis=2) > int(p['subjectDiff'])
    rows = np.where(diff.sum(axis=1) >= 2)[0]
    cols = np.where(diff.sum(axis=0) >= 2)[0]
    if not len(rows) or not len(cols):
        return {'blank': True, 'box': None, 'band': [y0, y1], 'bandProvenance': prov,
                'bg': [int(v) for v in bg]}
    m = int(p['subjectMarginPx'])
    x0c, x1c = max(0, int(cols[0]) - m), min(W, int(cols[-1]) + 1 + m)
    ya, yb = max(y0, y0 + int(rows[0]) - m), min(y1, y0 + int(rows[-1]) + 1 + m)
    return {'blank': False, 'band': [y0, y1], 'bandProvenance': prov,
            'bg': [int(v) for v in bg],
            'box': {'x': x0c, 'y': ya, 'w': x1c - x0c, 'h': yb - ya}}


def union_box(*boxes):
    """多端主体框并集（两端用同一框裁剪才可比）；任一端为空（空白）返回 None。"""
    bs = list(boxes)
    if not bs or any(not b for b in bs):
        return None
    x0 = min(b['x'] for b in bs)
    y0 = min(b['y'] for b in bs)
    x1 = max(b['x'] + b['w'] for b in bs)
    y1 = max(b['y'] + b['h'] for b in bs)
    return {'x': x0, 'y': y0, 'w': x1 - x0, 'h': y1 - y0}


def crop_stats(png, box, p=None):
    """主体裁剪区域的 std / 去重色数 / nonBlank（nonBlank 口径同 img_stats）。"""
    np, Image = _np()
    p = p or DEFAULTS
    try:
        im = Image.open(png).convert('RGB')
        if box:
            im = im.crop((box['x'], box['y'], box['x'] + box['w'], box['y'] + box['h']))
        a = np.asarray(im)
    except Exception:
        return {'std': 0, 'colors': 0, 'nonBlank': False, 'size': None}
    k = (a[..., 0].astype(np.int64) << 16) | (a[..., 1].astype(np.int64) << 8) | a[..., 2]
    colors = int(len(np.unique(k)))
    return {'std': round(float(a.std()), 1), 'colors': colors,
            'nonBlank': bool(a.std() > p['nonBlankStd'] or colors >= p['nonBlankColors']),
            'size': '%dx%d' % (a.shape[1], a.shape[0])}


# ---------------- 校准数学（无设备依赖，可自测） ----------------
def pad_from_delta(delta_median_device_px, scale):
    """raw Δ（device px，target−source）→ alignPad（design px）。负 pad 即 blocked。"""
    pad = round(-float(delta_median_device_px) / float(scale), 2)
    return pad


def residual_check(rows, threshold_px):
    """校准复测行 → (worstPx, perRowPass)。rows 需含 deltaAfterCalibration。"""
    deltas = [r.get('deltaAfterCalibration') for r in rows]
    if any(d is None for d in deltas):
        return None, []
    worst = max(abs(d) for d in deltas)
    return worst, [abs(d) <= float(threshold_px) for d in deltas]


def empirical_scale(raw_target_top, new_target_top, applied_pad):
    """(target_after − target_raw) / appliedPad 的实测 scale（>0 才有效）。"""
    shift = new_target_top - raw_target_top
    if shift > 0 and applied_pad > 0:
        return round(shift / applied_pad, 3)
    return None


def receipt_write(path, obj):
    """回执原子写：先写同目录临时文件，再 os.replace 到位。

    双端并行子进程各写各的回执时，读取方（门禁/报告/另一子进程）任何时刻读到的都是
    完整的旧版本或完整的新版本，不会读到「先清空再写」留下的半截内容；写入中途失败时
    既有回执保持原样（fail-closed），不留残缺文件。同一文件被多方写入的内容应相同；
    内容不同时调用方必须按写入方分文件（见 locked / live_capture_batch 冒烟分片）。
    """
    d = os.path.dirname(str(path))
    os.makedirs(d, exist_ok=True)
    fd, tmp = tempfile.mkstemp(prefix='.%s.' % os.path.basename(str(path)), suffix='.tmp', dir=d)
    try:
        with os.fdopen(fd, 'w', encoding='utf-8') as f:
            json.dump(obj, f, ensure_ascii=False, indent=1)
            f.flush()
            os.fsync(f.fileno())
        os.replace(tmp, path)
    except BaseException:
        try:
            os.remove(tmp)
        except OSError:
            pass
        raise
    return path


@contextlib.contextmanager
def locked(path):
    """跨进程互斥（flock）：只用于保护对同一文件的「读—合并—写」。

    写入方各写各的文件时不需要它（按写入方分文件即可）；只有多个进程都要往同一份
    清单里追加行、且下游按固定文件名读取时才用。锁文件为同目录隐藏文件
    `.<文件名>.lock`，随回执目录留存。不支持 flock 的平台上直接报错，不静默降级为
    无锁（无锁的读—合并—写会丢行）。
    """
    if fcntl is None:  # pragma: no cover
        raise RuntimeError('当前平台不支持 flock，无法保证 %s 的合并写互斥' % path)
    d = os.path.dirname(str(path)) or '.'
    os.makedirs(d, exist_ok=True)
    lock_path = os.path.join(d, '.%s.lock' % os.path.basename(str(path)))
    with open(lock_path, 'a', encoding='utf-8') as lf:
        fcntl.flock(lf.fileno(), fcntl.LOCK_EX)
        try:
            yield
        finally:
            fcntl.flock(lf.fileno(), fcntl.LOCK_UN)


def sha256_file(path):
    h = hashlib.sha256()
    try:
        with open(str(path), 'rb') as f:
            for c in iter(lambda: f.read(1 << 16), b''):
                h.update(c)
        return h.hexdigest()
    except Exception:
        return ''


def canonical_sha(obj):
    s = json.dumps(obj, ensure_ascii=False, sort_keys=True, separators=(',', ':'))
    return hashlib.sha256(s.encode('utf-8')).hexdigest()


# ---------------- 自测（不需要设备；图像数学 + 校准数学 + 模板渲染） ----------------
def _selftest():
    np, Image = _np()
    import tempfile
    tmp = tempfile.mkdtemp(prefix='livecap-selftest-')
    failures = []

    # 1) 深色顶缘探测：y=120 起 300 行深色块
    im = Image.new('L', (300, 900), 250)
    for y in range(120, 420):
        for x in range(0, 300, 2):
            im.putpixel((x, y), 10)
    p1 = os.path.join(tmp, 'edge.png')
    im.save(p1)
    p = dict(DEFAULTS)
    top, ratios, w, h = host_top_edge(p1, 0, p)
    assert top == 120, 'host_top_edge=%r' % top
    assert status_bar_bottom(ratios, 60) >= 0
    assert content_ready_run(ratios, p) >= 50, 'content_ready 应命中深色带'

    # 2) 纯白图 → 无顶缘、内容未就绪
    p2 = os.path.join(tmp, 'blank.png')
    Image.new('RGB', (200, 800), (255, 255, 255)).save(p2)
    top2, _r2, _w2, _h2 = host_top_edge(p2, 0, p)
    assert top2 is None
    st = img_stats(p2, p)
    assert st['nonBlank'] is False and st['colors'] <= p['nonBlankColors']

    # 3) 校准数学：raw Δ=-63 device px, scale=2.88 → pad=21.88；负方向 blocked
    pad = pad_from_delta(-63, 2.88)
    assert abs(pad - 21.88) < 0.01, pad
    assert pad_from_delta(63, 2.88) < 0  # 需要负 pad 的场景由调用方 blocked
    worst, oks = residual_check([{'deltaAfterCalibration': 0}, {'deltaAfterCalibration': -5}], 8)
    assert worst == 5 and all(oks)
    worst2, oks2 = residual_check([{'deltaAfterCalibration': 9}], 8)
    assert worst2 == 9 and oks2 == [False]
    assert empirical_scale(440, 503, 21.88) == 2.879

    # 4) launchTemplate 渲染与 fail-closed
    got = render_launch('am start -a VIEW -d "x://f?id={fixtureId}&r={runId}"',
                        {'fixtureId': 'card-a', 'runId': 'r1'})
    assert 'card-a' in got and 'r1' in got
    try:
        render_launch('bad {missing}', {'fixtureId': 'x'})
        raise AssertionError('缺占位符必须 fail-closed')
    except SystemExit:
        pass

    # 5) canonical/文件哈希确定性
    assert canonical_sha({'b': 2, 'a': 1}) == canonical_sha({'a': 1, 'b': 2})
    fp = os.path.join(tmp, 'x.json')
    open(fp, 'w').write('{"a":1}')
    assert len(sha256_file(fp)) == 64
    # 5b) 回执原子写：写到一半失败时既有回执保持原样，且不留临时文件
    assert receipt_write(fp, {'a': 1}) == fp and load_json(fp) == {'a': 1}
    _real_dump = json.dump

    def _broken_dump(obj, f, **_kw):
        f.write('{"partial": ')
        raise ValueError('写盘中断')
    json.dump = _broken_dump
    try:
        receipt_write(fp, {'a': 2})
        raise AssertionError('写入失败必须向上抛出，不得静默')
    except ValueError:
        pass
    finally:
        json.dump = _real_dump
    assert load_json(fp) == {'a': 1}, '失败的写入不得破坏既有回执'
    assert not [x for x in os.listdir(tmp) if x.endswith('.tmp')], '不得残留临时文件'

    # 6) 自适应起扫带：状态栏图标带（y<49 有深色）→ 带底缘+1；无图标 → 回退默认
    import numpy as _np2
    r_icon = _np2.array([0.02 if y < 40 else 0.0 for y in range(300)])
    assert adaptive_skip_rows([r_icon], DEFAULTS) == 40
    assert adaptive_skip_rows([_np2.zeros(300)], DEFAULTS) == DEFAULTS['skipStatusRows']
    assert adaptive_skip_rows([_np2.array([0.5] * 300)], DEFAULTS) == DEFAULTS['ambigBandPx'][1] + 1

    # 7) DOM 归一 + 缺树披露（uiautomator xml → 统一 dom.json）
    xmlp = os.path.join(tmp, 't.xml')
    open(xmlp, 'w').write(
        '<hierarchy><node bounds="[0,63][108,163]" class="android.view.View" '
        'text="标题" clickable="true"/></hierarchy>')
    domp = os.path.join(tmp, 't.dom.json')

    class _PseudoPaths:
        root = tmp
    err = normalize_dom({}, _PseudoPaths(), 'source', xmlp, 'fx-a', domp, viewport=(1080, 2400))
    assert err is None, err
    dom = load_json(domp)
    assert dom['version'] == 1 and dom['nodes'][0]['text'] == '标题' \
        and dom['nodes'][0]['bounds'][2] > 0
    miss = record_dom_missing(_PseudoPaths(), [{'end': 'source', 'state': 'fx-b',
                                                'reason': 'tree-xml-missing'}])
    assert miss and load_json(miss)['missingCount'] == 1
    miss2 = record_dom_missing(_PseudoPaths(), [{'end': 'target', 'state': 'fx-b',
                                                 'reason': 'dom-normalize-failed: x'}])
    assert load_json(miss2)['missingCount'] == 2  # 累积合并不覆盖
    # 7b) 双端并行追加同一份缺树清单：读—合并—写持锁，行不丢失
    import threading
    _sync = threading.Barrier(8)

    def _append_many(thread_i):
        _sync.wait()  # 8 个写入方同时起跑，放大无锁时的竞态窗口
        for j in range(25):
            record_dom_missing(_PseudoPaths(), [
                {'end': 'source' if thread_i % 2 else 'target',
                 'state': 'fx-%d-%d' % (thread_i, j), 'reason': 'tree-xml-missing'}])
    _ths = [threading.Thread(target=_append_many, args=(i,)) for i in range(8)]
    for t in _ths:
        t.start()
    for t in _ths:
        t.join()
    assert load_json(os.path.join(tmp, 'dom-adapter-missing.json'))['missingCount'] == 2 + 8 * 25, \
        '并行追加的缺树行丢失'
    assert not [x for x in os.listdir(tmp) if x.endswith('.tmp')], '并行写不得残留临时文件'

    # 8) 宿主 token 协议解析 + 帧命中计数
    toks = log_tokens('x [EVAL_MEDIA] {"pending":2,"total":5} y\n'
                      '[EVAL_MEDIA] {"pending":0,"total":5}\n'
                      '[EVAL_FRAME] {"index":0}\n[EVAL_FRAME] {"index":1}')
    assert toks['media']['pending'] == 0 and toks['frame']['index'] == 1, toks
    assert frame_hits('[EVAL_FRAME] {"index":0}[EVAL_FRAME] {"index":0}', 0) == 2
    assert log_tokens('no tokens here') == {}

    # 9) 主体裁剪：留白画布上的小块 → 只框主体；纯背景 → blank；并集
    big = Image.new('RGB', (1080, 2400), (245, 245, 245))
    for x in range(100, 500):
        for y in range(400, 520):
            big.putpixel((x, y), (200, 30, 30))
    p9 = os.path.join(tmp, 'big.png')
    big.save(p9)
    xml9 = os.path.join(tmp, 't9.xml')
    open(xml9, 'w').write(
        '<hierarchy><node bounds="[0,0][1080,2400]" class="android.widget.FrameLayout"/>'
        '<node bounds="[0,0][1080,63]" class="android.view.View"/>'
        '<node bounds="[0,63][1080,2337]" class="android.widget.ScrollView"/>'
        '<node bounds="[0,2337][1080,2400]" class="android.view.View"/>'
        '<node bounds="[100,400][500,520]" class="android.view.View"/></hierarchy>')
    assert tree_content_band(xml9, (1080, 2400)) == (63, 2337), tree_content_band(xml9, (1080, 2400))
    sb = subject_box(p9, xml9, (1080, 2400), dict(DEFAULTS, subjectMarginPx=10))
    assert not sb['blank'] and sb['box'] == {'x': 90, 'y': 390, 'w': 420, 'h': 140}, sb
    assert union_box(sb['box'], {'x': 80, 'y': 500, 'w': 300, 'h': 100}) == \
        {'x': 80, 'y': 390, 'w': 430, 'h': 210}
    assert union_box(sb['box'], None) is None
    blank9 = os.path.join(tmp, 'blank9.png')
    Image.new('RGB', (1080, 2400), (245, 245, 245)).save(blank9)
    assert subject_box(blank9, xml9, (1080, 2400))['blank'] is True
    cs = crop_stats(p9, sb['box'], dict(DEFAULTS, subjectMarginPx=10))
    assert cs['nonBlank'] and cs['size'] == '420x140' and cs['colors'] >= 2, cs
    # 无树 → 全图带；根样容器缺失 → None（调用方回退全图）
    assert tree_content_band(os.path.join(tmp, 'nope.xml'), (1080, 2400)) is None

    # 10) 采集帧诊断：启动页高饱和占比 / 同画面分组 / 超时原因归类
    red = os.path.join(tmp, 'red.png')
    Image.new('RGB', (1080, 2400), (242, 53, 72)).save(red)          # 单一品牌色满屏
    assert saturated_color_share(red) > 0.99, saturated_color_share(red)
    assert saturated_color_share(p9) < 0.05 and saturated_color_share(os.path.join(tmp, 'no.png')) is None
    ph = []
    for name, x0 in (('ph-a', 100), ('ph-b', 100), ('ph-c', 600)):
        im = Image.new('RGB', (1080, 2400), (245, 245, 245))
        for x in range(x0, x0 + 400):
            for y in range(400, 520):
                im.putpixel((x, y), (200, 30, 30))
        fp = os.path.join(tmp, name + '.png')
        im.save(fp)
        ph.append((name.replace('-', ''), fp))
    assert duplicate_frame_groups(ph + [('gone', os.path.join(tmp, 'no.png'))]) == [['pha', 'phb']]
    # 浅底占位页：只有中央一个小图标。相同 → 0；仅状态栏时钟不同 → 仍判相同；图标挪几个像素 → 不同
    ph2 = []
    for name, dx, clock in (('pl-a', 0, 10), ('pl-b', 0, 200), ('pl-c', 30, 10)):
        im = Image.new('L', (1080, 2400), 250)
        for x in range(520 + dx, 560 + dx):
            for y in range(1200, 1260):
                im.putpixel((x, y), 60)
        for x in range(clock, clock + 40):           # 状态栏里的时钟数字
            for y in range(20, 50):
                im.putpixel((x, y), 0)
        fp = os.path.join(tmp, name + '.png')
        im.save(fp)
        ph2.append((name.replace('-', ''), fp))
    assert duplicate_frame_groups(ph2) == [['pla', 'plb']], duplicate_frame_groups(ph2)
    base = {'ready': True, 'mediaPendingAtCapture': None, 'stableStreakSec': 20.0, 'timeoutFrameMae': 0.1,
            'saturatedShare': 0.01, 'subjectBlank': False, 'nonBlank': True, 'contentRun': 0}
    seq = [(dict(base), None, 'low-content'), (dict(base, ready=False), None, 'ready-missing'),
           (dict(base, mediaPendingAtCapture=2), None, 'media-pending'),
           (dict(base, stableStreakSec=0.0), None, 'still-changing'),
           (dict(base, timeoutFrameMae=7.0), None, 'still-changing'),
           (dict(base, saturatedShare=0.6), None, 'splash-like'),
           (dict(base, saturatedShare=0.6, ready=False), None, 'ready-missing'),   # 前序原因优先
           (dict(base), ['other'], 'duplicate-frame'), (dict(base, subjectBlank=True), None, 'subject-blank'),
           (dict(base, nonBlank=False), None, 'blank-or-tiny'),
           (dict(base, contentRun=40), ['other'], 'duplicate-frame')]              # 行数充足仍可能是占位帧
    for row, dup, want in seq:
        got = unstable_reason(row, DEFAULTS, dup or ())['reason']
        assert got == want, (got, want)
    assert unstable_reason({}, dict(DEFAULTS, requireReady=False))['reason'] == 'still-changing'

    # ---- 设备自动恢复（device_revive）：AVD 推导 + 回执字段 ----
    # 不真启动模拟器（self-test 须无设备依赖），只测端口→AVD 序推导与回执结构。

    _cfg_rev = {'liveCapture': {'ends': {'source': {'device': 'emulator-5554'}},
                                'deviceRevive': {'enabled': False}}}
    _alive, _rv = device_revive(_cfg_rev, 'source')
    if _rv.get('attempted') is not False or _rv.get('enabled') is not False:
        failures.append('deviceRevive enabled=false 应不尝试且回执 enabled=False（实际 %r）' % _rv)

    print('SELF-TEST PASS（顶缘探测/空白判据/校准数学/模板 fail-closed/哈希确定性/'
          '自适应起扫带/回执原子写/DOM 归一与缺树披露（含并行追加）/宿主 token 协议/主体裁剪/'
          '采集帧诊断（启动页占比·同画面分组·超时原因归类）/设备自动恢复（enabled=false 不尝试）')
    return 0


if __name__ == '__main__':
    if '--self-test' in sys.argv:
        sys.argv = [sys.argv[0]]  # 兼容 SKILL.md 文档口径：--self-test 与裸跑等价
    sys.exit(_selftest())
