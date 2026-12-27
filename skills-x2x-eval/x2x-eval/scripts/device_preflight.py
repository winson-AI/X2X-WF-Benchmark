#!/usr/bin/env python3
"""可选设备预检。由 liveCapture.devicePreflight.platforms 指定检查通道。
默认只检查已连接的设备。仅在 autoProvision=true 时尝试启动已配置的模拟器。
使用 --check-only 可强制只读检查，--self-test 只调用合成测试工具。
"""
import argparse
import json
import os
import shutil
import subprocess
import sys
import tempfile
import time

HERE = os.path.dirname(os.path.abspath(__file__))

DEFAULT_CFG = {
    'enabled': True,
    'autoProvision': False,
    'platforms': [],
    'requiredDevices': {},
    'avd': {
        'names': [],
        'preferColdBoot': True,
        'baseConsolePort': 5554,
    },
    'bootTimeoutSec': 180,
    'adb': None,
    'emulator': None,
    'hdc': None,
}

# 常规 Android SDK 安装位置（macOS / Linux / Windows 略）
SDK_CANDIDATES = [
    os.path.expanduser('~/Library/Android/sdk'),
    os.path.expanduser('~/Android/Sdk'),
    os.environ.get('ANDROID_HOME', ''),
    os.environ.get('ANDROID_SDK_ROOT', ''),
    '/opt/android-sdk',
    '/usr/local/share/android-sdk',
]

# ---------------------------------------------------------------- 工具
def log(msg):
    print('[device-preflight] ' + msg, flush=True)


def merge_cfg(user):
    """深合并用户配置到默认值（两层：avd 内层）。"""
    cfg = json.loads(json.dumps(DEFAULT_CFG))
    if not isinstance(user, dict):
        return cfg
    for k, v in user.items():
        if k == 'avd' and isinstance(v, dict):
            cfg['avd'].update(v)
        elif k == 'requiredDevices' and isinstance(v, dict):
            cfg['requiredDevices'].update(v)
        else:
            cfg[k] = v
    return cfg


def run(cmd, timeout=30, check=False):
    """返回 (rc, stdout, stderr)；不抛异常（check 仅控制是否记录非零）。"""
    try:
        cp = subprocess.run(cmd, capture_output=True, text=True, timeout=timeout)
        return cp.returncode, cp.stdout.strip(), cp.stderr.strip()
    except FileNotFoundError as exc:
        return 127, '', str(exc)
    except subprocess.TimeoutExpired as exc:
        return 124, exc.stdout or '', ('timeout after %ss' % timeout)
    except Exception as exc:  # pragma: no cover - 防御
        return 1, '', '%s: %s' % (type(exc).__name__, exc)


def locate_adb(cfg):
    if cfg.get('adb') and os.path.exists(cfg['adb']):
        return cfg['adb']
    found = shutil.which('adb')
    if found:
        return found
    for sdk in SDK_CANDIDATES:
        if sdk and os.path.exists(os.path.join(sdk, 'platform-tools', 'adb')):
            return os.path.join(sdk, 'platform-tools', 'adb')
    return None


def locate_sdk(cfg):
    for key in ('ANDROID_HOME', 'ANDROID_SDK_ROOT'):
        v = os.environ.get(key)
        if v and os.path.isdir(v):
            return v
    for sdk in SDK_CANDIDATES:
        if sdk and os.path.isdir(sdk):
            return sdk
    return None


def locate_emulator(cfg, sdk):
    if cfg.get('emulator') and os.path.exists(cfg['emulator']):
        return cfg['emulator']
    found = shutil.which('emulator')
    if found:
        return found
    if sdk:
        p = os.path.join(sdk, 'emulator', 'emulator')
        if os.path.exists(p):
            return p
    return None


def locate_hdc(cfg):
    return shutil.which(cfg.get('hdc') or 'hdc')


# ---------------------------------------------------------------- Android
def adb_devices(adb):
    """返回在线设备列表 [{serial, state, physical, booted}]。"""
    rc, out, err = run([adb, 'devices'])
    devs = []
    if rc != 0:
        return devs, err or 'adb devices failed'
    for line in out.splitlines()[1:]:
        line = line.strip()
        if not line:
            continue
        parts = line.split('\t')
        if len(parts) < 2:
            continue
        serial, state = parts[0], parts[1]
        physical = not ('emulator-' in serial or serial.startswith('127.0.0.1'))
        booted = False
        if state == 'device':
            rc2, prop, _ = run([adb, '-s', serial, 'shell', 'getprop',
                                'sys.boot_completed'], timeout=15)
            booted = rc2 == 0 and prop.strip() == '1'
        devs.append({'serial': serial, 'state': state,
                     'physical': physical, 'booted': booted})
    return devs, None


def list_avds(emulator):
    if not emulator:
        return []
    rc, out, _ = run([emulator, '-list-avds'], timeout=20)
    if rc != 0:
        return []
    return [x.strip() for x in out.splitlines() if x.strip()]


def port_in_use(port):
    rc, out, _ = run(['lsof', '-nP', '-iTCP:%d' % port, '-sTCP:LISTEN'], timeout=10)
    return rc == 0 and bool(out.strip())


def wait_boot(adb, serial, timeout_s):
    """轮询设备上线 + boot_completed；返回是否成功。"""
    deadline = time.time() + timeout_s
    while time.time() < deadline:
        rc, _, _ = run([adb, '-s', serial, 'wait-for-device'], timeout=20)
        rc2, prop, _ = run([adb, '-s', serial, 'shell', 'getprop',
                            'sys.boot_completed'], timeout=15)
        if rc2 == 0 and prop.strip() == '1':
            # 再给系统服务一点就绪时间，避免 launcher 未稳
            time.sleep(3)
            return True
        time.sleep(2)
    return False


def start_emulator(emulator, adb, avd_name, console_port, cold_boot, boot_timeout):
    """后台启动模拟器并等待 boot；返回 (serial|None, attempt 记录)。"""
    rec = {'avd': avd_name, 'consolePort': console_port, 'command': None,
           'launched': False, 'booted': False, 'serial': None, 'error': None}
    if port_in_use(console_port):
        rec['error'] = 'console port %d already in use' % console_port
        return None, rec
    cmd = [emulator, '-avd', avd_name, '-port', str(console_port),
           '-no-boot-anim', '-no-audio']
    if cold_boot:
        cmd.append('-no-snapshot')
    rec['command'] = ' '.join(cmd)
    try:
        logfile = open(os.path.join(tempfile.gettempdir(),
                                    'emulator-%s.log' % avd_name), 'a')
        subprocess.Popen(cmd, stdout=logfile, stderr=subprocess.STDOUT,
                         start_new_session=True)
        rec['launched'] = True
    except Exception as exc:  # pragma: no cover
        rec['error'] = 'launch failed: %s' % exc
        return None, rec
    serial = 'emulator-%d' % console_port
    rec['serial'] = serial
    log('等待 %s 启动（最多 %ss）…' % (serial, boot_timeout))
    ok = wait_boot(adb, serial, boot_timeout)
    rec['booted'] = ok
    if not ok:
        rec['error'] = 'boot timeout after %ss' % boot_timeout
        return None, rec
    return serial, rec


def provision_android(cfg, adb, devices, attempts):
    """按需启动模拟器补齐到 requiredDevices.android 台。"""
    need = int(cfg['requiredDevices'].get('android', 1))
    ready = [d for d in devices if d['state'] == 'device' and d['booted']]
    if len(ready) >= need:
        return ready, [], None
    sdk = locate_sdk(cfg)
    emulator = locate_emulator(cfg, sdk)
    if not emulator:
        return ready, attempts, {
            'code': 'EMULATOR_NOT_FOUND',
            'message': '在线设备 %d/%d，且未定位到 emulator（SDK=%s）' % (len(ready), need, sdk),
            'manual': ['安装 Android SDK Emulator 包，或连接 %d 台安卓真机后重跑' % need,
                       'export ANDROID_HOME=<sdk> 后重跑本预检']}
    avds = list_avds(emulator)
    if not avds:
        return ready, attempts, {
            'code': 'NO_AVD',
            'message': '在线设备 %d/%d，且无可用 AVD' % (len(ready), need),
            'manual': ['按项目要求配置模拟器，或连接设备后重试。']}
    # 优先 AVD 顺序，再补任意 AVD
    preferred = [a for a in cfg['avd']['names'] if a in avds]
    queue = preferred + [a for a in avds if a not in preferred]
    base_port = int(cfg['avd']['baseConsolePort'])
    cold = bool(cfg['avd']['preferColdBoot'])
    boot_to = int(cfg['bootTimeoutSec'])
    provisioned_serials = []
    idx = 0
    while len(ready) + len(provisioned_serials) < need and idx < len(queue):
        port = base_port + 2 * idx
        # 跳过已被占用的端口
        while port_in_use(port):
            idx += 1
            port = base_port + 2 * idx
        avd_name = queue[idx]
        idx += 1
        serial, rec = start_emulator(emulator, adb_path_global, avd_name, port,
                                     cold, boot_to)
        attempts.append(rec)
        if serial:
            provisioned_serials.append(serial)
    total = len(ready) + len(provisioned_serials)
    if total < need:
        return ready, attempts, {
            'code': 'INSUFFICIENT_AFTER_PROVISION',
            'message': '补齐后仍为 %d/%d 台可用设备' % (total, need),
            'manual': ['查看模拟器启动日志 /tmp/emulator-<avd>.log',
                       '或连接额外安卓真机后重跑']}
    return ready, attempts, None


adb_path_global = None  # start_emulator 复用，main 中赋值


# ---------------------------------------------------------------- Harmony
def check_harmony(cfg):
    if 'harmony' not in [p.lower() for p in cfg.get('platforms', [])]:
        return {'required': False, 'available': False, 'devices': [], 'note': '未声明 harmony 平台'}
    hdc = locate_hdc(cfg)
    if not hdc:
        return {'required': True, 'available': False, 'devices': [],
                'blockReason': 'HDC_NOT_FOUND',
                'manual': ['将 hdc 加入 PATH 或在配置中指定可执行文件']}
    rc, out, err = run([hdc, 'list', 'targets'], timeout=15)
    targets = [ln.strip() for ln in out.splitlines()
               if ln.strip() and not ln.lower().startswith('list')] if rc == 0 else []
    ready = len(targets) >= int(cfg['requiredDevices'].get('harmony', 1))
    return {'required': True, 'available': rc == 0 and ready,
            'hdc': hdc, 'devices': targets,
            'blockReason': None if ready else 'NO_HARMONY_TARGET'}


# ---------------------------------------------------------------- 主流程
def evaluate(config_path, check_only):
    cfg_file = json.load(open(config_path, encoding='utf-8'))
    import external_inputs as inputs
    try:
        inputs.target_files(cfg_file, config_path)
    except inputs.InputError as exc:
        return 2, {'verdict': 'BLOCKED', 'blockReason': {'code': 'R9', 'message': str(exc)}}
    lc = cfg_file.get('liveCapture') or {}
    cfg = merge_cfg(lc.get('devicePreflight') or {})
    if not cfg.get('enabled', True):
        return 0, {'verdict': 'DISABLED', 'reason': 'liveCapture.devicePreflight.enabled=false'}

    platforms = {p.lower() for p in (cfg['platforms'] or cfg['requiredDevices'])}
    if not platforms or platforms - {'android', 'harmony'}:
        return 2, {'verdict': 'BLOCKED', 'blockReason': {'code': 'PLATFORM_REQUIRED',
                   'message': '请显式指定受支持的设备通道，或使用对应的外部预检工具。'}}
    cfg['platforms'] = sorted(platforms)
    global adb_path_global
    adb = locate_adb(cfg) if 'android' in platforms else None
    adb_path_global = adb
    block = None
    attempts = []
    harmony = check_harmony(cfg)

    if 'android' not in platforms:
        devices = []
    elif not adb:
        block = {'code': 'ADB_NOT_FOUND',
                 'message': '未定位到 adb（PATH 与常规 SDK 目录均无）',
                 'manual': ['安装 Android platform-tools 或 export ANDROID_HOME=<sdk>']}
        devices = []
    else:
        devices, derr = adb_devices(adb)
        if derr:
            block = {'code': 'ADB_ERROR', 'message': derr}
        ready_now = [d for d in devices if d['state'] == 'device' and d['booted']]
        need = int(cfg['requiredDevices'].get('android', 1))
        if block is None and len(ready_now) < need:
            if not cfg.get('autoProvision', False) or check_only:
                block = {'code': 'INSUFFICIENT_DEVICES',
                         'message': '可用安卓设备 %d/%d（autoProvision=%s, check_only=%s）'
                                    % (len(ready_now), need, cfg.get('autoProvision'), check_only),
                         'manual': ['连接真机，或移除 --check-only / 开启 autoProvision 让脚本补齐模拟器']}
            else:
                ready_now, attempts, block = provision_android(cfg, adb, devices, attempts)
        devices, _ = adb_devices(adb)  # 补齐后重新盘点

    # 只核验调用方指定的角色，不根据设备类型、序号或连接顺序推断。
    usable = [d for d in devices if d['state'] == 'device' and d['booted']]
    serials = {d['serial'] for d in usable}
    registered = {side: spec['device'] for side, spec in (lc.get('ends') or {}).items()
                  if side in ('source', 'target') and spec.get('device')}
    role_assign = {side: dev for side, dev in registered.items() if dev in serials}
    harmony['roleAssignment'] = {side: dev for side, dev in registered.items() if dev in harmony['devices']}
    missing = sorted(set(registered) - set(role_assign) - set(harmony['roleAssignment']))
    if not block and missing and not (harmony['required'] and not harmony['available']):
        block = {'code': 'DEVICE_UNAVAILABLE', 'message': '配置设备未就绪: ' + ', '.join(missing)}
    harmony_block = harmony.get('required') and not harmony.get('available')
    if block is None and harmony_block:
        block = {'code': 'HARMONY_BLOCKED', 'message': harmony.get('blockReason'),
                 'manual': harmony.get('manual', [])}

    provisioned = [a for a in attempts if a.get('booted')]
    if block:
        verdict = 'BLOCKED'
        code = 2
    elif provisioned:
        verdict = 'PROVISIONED'
        code = 0
    else:
        verdict = 'PASS'
        code = 0

    receipt = {
        'contract': 'device-preflight-v1',
        'generatedAt': time.strftime('%Y-%m-%dT%H:%M:%S'),
        'verdict': verdict,
        'config': {k: cfg[k] for k in ('autoProvision', 'platforms', 'requiredDevices',
                                       'bootTimeoutSec')},
        'tools': {'adb': adb, 'sdk': locate_sdk(cfg),
                  'emulator': locate_emulator(cfg, locate_sdk(cfg)),
                  'hdc': harmony.get('hdc')},
        'android': {
            'required': int(cfg['requiredDevices'].get('android', 1)) if 'android' in platforms else 0,
            'onlineDevices': devices,
            'readyCount': len(usable),
            'provisioned': provisioned,
            'attempts': attempts,
            'roleAssignment': role_assign,
        },
        'harmony': harmony,
        'blockReason': block,
        'nextAction': (
            '设备通道已就绪，按配置核对状态与采集入口。' if code == 0
            else 'BLOCKED：按 blockReason.manual 处理后重跑本预检；不得进入采集（像素项按 honest-delivery 留分母）'),
    }
    return code, receipt


# ---------------------------------------------------------------- self-test
def self_test():
    """用临时 fake adb/emulator 验证判定逻辑（不触碰真实设备/SDK）。"""
    tmp = tempfile.mkdtemp(prefix='device-preflight-selftest-')
    failures = []

    # 隔离真实环境：清 SDK 环境变量并让 SDK 候选路径只指向临时目录，
    # 避免本机已装 Android SDK 时「adb 缺失」用例被真实工具污染。
    saved_env = {k: os.environ.pop(k, None) for k in ('ANDROID_HOME', 'ANDROID_SDK_ROOT')}
    saved_path = os.environ.get('PATH', '')
    os.environ['PATH'] = os.path.join(tmp, 'empty-bin')
    os.makedirs(os.path.join(tmp, 'empty-bin'), exist_ok=True)
    global SDK_CANDIDATES
    saved_candidates = SDK_CANDIDATES
    SDK_CANDIDATES = [os.path.join(tmp, 'no-sdk')]

    def restore_env():
        globals()['SDK_CANDIDATES'] = saved_candidates
        for k, v in saved_env.items():
            if v is not None:
                os.environ[k] = v
        os.environ['PATH'] = saved_path

    def expect(label, cond):
        print(('  PASS  ' if cond else '  FAIL  ') + label)
        if not cond:
            failures.append(label)

    # 构造 fake adb：第一台设备已 boot，第二台未 boot；fake emulator 列出两个 AVD
    fake_adb = os.path.join(tmp, 'adb')
    fake_emu = os.path.join(tmp, 'emulator')
    state = {'booted': ['emulator-5554']}  # 串行号集合，控制 getprop
    open(fake_adb, 'w').write(
        '#!/bin/bash\n'
        "TAB=$'\\t'\n"
        'if [ "$1" = "devices" ]; then echo "List of devices attached"; '
        'printf "emulator-5554${TAB}device\\n"; printf "emulator-5556${TAB}offline\\n"; fi\n'
        'if [ "$1" = "-s" ] && [ "$4" = "getprop" ]; then '
        'case "$2" in emulator-5554) echo 1;; emulator-5556) echo "";; esac; exit 0; fi\n'
        'exit 0\n')
    os.chmod(fake_adb, 0o755)
    open(fake_emu, 'w').write(
        '#!/bin/bash\nif [ "$1" = "-list-avds" ]; then echo "avdA"; echo "avdB"; fi\n'
        'exit 0\n')
    os.chmod(fake_emu, 0o755)

    # 1 check-only 且只有 1 台 ready、需求 2 → BLOCKED(INSUFFICIENT_DEVICES)
    cfg1 = os.path.join(tmp, 'c1.json')
    json.dump({'liveCapture': {'devicePreflight': {
        'adb': fake_adb, 'emulator': fake_emu, 'autoProvision': True,
        'requiredDevices': {'android': 2},
        'avd': {'names': [], 'baseConsolePort': 5580}}}}, open(cfg1, 'w'))
    code, r = evaluate(cfg1, check_only=True)
    expect('check-only 设备不足 → 退出 2', code == 2)
    expect('verdict=BLOCKED', r['verdict'] == 'BLOCKED')
    expect('根因 INSUFFICIENT_DEVICES', r['blockReason']['code'] == 'INSUFFICIENT_DEVICES')
    expect('正确盘点 1 台 ready', r['android']['readyCount'] == 1)

    # 2 显式设备角色
    cfg2 = os.path.join(tmp, 'c2.json')
    json.dump({'liveCapture': {'ends': {'target': {'device': 'emulator-5554'}}, 'devicePreflight': {
        'adb': fake_adb, 'requiredDevices': {'android': 1}}}}, open(cfg2, 'w'))
    code, r = evaluate(cfg2, check_only=True)
    expect('单端需求已满足 → 退出 0', code == 0)
    expect('verdict=PASS', r['verdict'] == 'PASS')
    expect('尊重显式角色', r['android']['roleAssignment'] == {'target': 'emulator-5554'})

    # 3 adb 缺失 → BLOCKED(ADB_NOT_FOUND)
    cfg3 = os.path.join(tmp, 'c3.json')
    json.dump({'liveCapture': {'devicePreflight': {
        'adb': os.path.join(tmp, 'nope-adb'), 'requiredDevices': {'android': 2}}}},
        open(cfg3, 'w'))
    code, r = evaluate(cfg3, check_only=True)
    expect('adb 缺失 → BLOCKED', code == 2 and r['blockReason']['code'] == 'ADB_NOT_FOUND')
    expect('BLOCKED 附手动命令', bool(r['blockReason'].get('manual')))

    # 4 enabled=false → DISABLED 放行
    cfg4 = os.path.join(tmp, 'c4.json')
    json.dump({'liveCapture': {'devicePreflight': {'enabled': False}}}, open(cfg4, 'w'))
    code, r = evaluate(cfg4, check_only=False)
    expect('enabled=false → DISABLED 退出 0', code == 0 and r['verdict'] == 'DISABLED')

    # 5 配置合并默认值
    merged = merge_cfg({'bootTimeoutSec': 99})
    expect('不默认指定设备或补齐模拟器', not merged['requiredDevices'] and not merged['autoProvision'])
    expect('用户值覆盖默认', merged['bootTimeoutSec'] == 99)
    expect('avd 内层合并不丢默认键', merged['avd']['baseConsolePort'] == 5554)

    print('self-test %s (%d failures)' % ('PASS' if not failures else 'FAIL', len(failures)))
    restore_env()
    return 1 if failures else 0


def main():
    ap = argparse.ArgumentParser(description='双端预览设备预检 + 默认补齐')
    ap.add_argument('--config', default=None)
    ap.add_argument('--out', default=None, help='回执输出 JSON 路径')
    ap.add_argument('--check-only', action='store_true', help='只检测不启动模拟器')
    ap.add_argument('--self-test', action='store_true')
    args = ap.parse_args()

    if args.self_test:
        sys.exit(self_test())
    if not args.config:
        print('需要 --config <eval-config.json>（或 --self-test）', file=sys.stderr)
        sys.exit(1)

    code, receipt = evaluate(args.config, args.check_only)
    out = args.out
    if not out:
        # 默认落到轮次根 receipts/（与 outputRoot 同级推导）
        cfg = json.load(open(args.config, encoding='utf-8'))
        root = (cfg.get('run') or {}).get('outputRoot') or os.path.dirname(
            os.path.abspath(args.config))
        out = os.path.join(root, 'receipts', 'device-preflight.json')
    os.makedirs(os.path.dirname(out), exist_ok=True)
    with open(out, 'w', encoding='utf-8') as f:
        json.dump(receipt, f, ensure_ascii=False, indent=2)
    log('verdict=%s -> %s' % (receipt['verdict'], out))
    if receipt.get('blockReason'):
        log('BLOCK: %s' % json.dumps(receipt['blockReason'], ensure_ascii=False))
    if receipt['verdict'] == 'PROVISIONED':
        log('已自动补齐设备，角色分配：%s' % json.dumps(
            receipt['android']['roleAssignment'], ensure_ascii=False))
    sys.exit(code)


if __name__ == '__main__':
    main()
