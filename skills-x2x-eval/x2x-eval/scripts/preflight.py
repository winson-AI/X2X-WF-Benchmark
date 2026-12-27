#!/usr/bin/env python3
"""评估脚本运行环境依赖预检 + 安装指导 + 异步安装心跳监测。

用法：
  preflight.py --config eval-config.json [--json]     # 检测 + 指导（默认）
  preflight.py --install numpy,scipy                  # 异步安装指定包 + 心跳
  preflight.py --install all                          # 安装全部缺失项（重项异步）

检测项（存在 ≠ 可用：逐项做真导入/真执行探测）：
  python  numpy / scipy / PIL   —— 像素/结构层
  python  torch / lpips         —— LPIPS 感知层（可选；缺失 → --no-lpips 披露）
  python  ocrmac                —— OCR 通道（可选 venv：--ocr-venv <python>）
  node                          —— JS 侧工具链（mjs 脚本）
  adb                          —— 设备通道（驱动层）
  ffmpeg / ffprobe              —— 视频帧抽取（缺失走 swift 回退）
  swift 工具链真编译             —— macOS AVFoundation 抽帧回退（存在≠可用：
                                   SDK/编译器错配是故障模式，做真编译探测）
  screenrecord（设备侧，config 驱动） —— 双端录屏冻结通道；对 ends.*.device
                                   逐设备真执行 `adb shell command -v screenrecord`
                                   探测（存在≠可用）。capture.video 启用时按
                                   required 判定：缺失阻断预检（视频为一等交付物，
                                   防 VIDEO_FREEZE_MISSING 回归），否则 optional

安装指导原则：
  - 轻量包（numpy/scipy/PIL/ocrmac）：直接 pip，同步完成
  - 重包（torch/lpips，数 GB 级）：异步安装 + 30s 心跳（进度/存活报告），
    超时（默认 30 分钟）后终止并给出手动命令
"""
import argparse
import importlib
import json
import os
import shutil
import subprocess
import sys
import tempfile
import threading
import time

import external_inputs as inputs
import capture_hook

HEARTBEAT_S = 30
INSTALL_TIMEOUT_S = 1800

SWIFT_PROBE = 'import Foundation\nprint("OK")\n'


def check_python_module(name):
    try:
        importlib.import_module(name)
        return True, ''
    except Exception as exc:
        return False, f'{type(exc).__name__}: {str(exc)[:80]}'


def _find_bin(name):
    found = shutil.which(name)
    if found:
        return found
    for d in ('/opt/homebrew/bin', '/usr/local/bin'):
        cand = os.path.join(d, name)
        if os.path.isfile(cand) and os.access(cand, os.X_OK):
            return cand
    return None


def check_binary(name):
    return _find_bin(name) is not None, ''


def check_swift_toolchain():
    """存在 ≠ 可用：真编译探测（SDK/编译器错配在 which 检测下静默）。"""
    if not shutil.which('swift'):
        return False, 'swift 不在 PATH'
    with tempfile.NamedTemporaryFile('w', suffix='.swift', delete=False) as f:
        f.write(SWIFT_PROBE)
        path = f.name
    try:
        r = subprocess.run(['swift', path], capture_output=True, text=True, timeout=120)
        return r.returncode == 0, (r.stderr.strip().splitlines() or [''])[-1][:120]
    except subprocess.TimeoutExpired:
        return False, 'swift 编译超时（工具链异常）'
    finally:
        os.unlink(path)


def pip_install_hint(pkgs, venv=None):
    py = venv or sys.executable
    return f'"{py}" -m pip install {" ".join(pkgs)}'


def check_homegraph():
    """homegraph CLI 真执行探测（存在 ≠ 可用；首跑 npx 自动拉包，给足超时）。"""
    try:
        r = subprocess.run(['npx', '--yes', 'homegraph', '--version'],
                           capture_output=True, text=True, timeout=300)
        return r.returncode == 0, ('' if r.returncode == 0
                                   else (r.stderr or r.stdout).strip()[:120])
    except subprocess.TimeoutExpired:
        return False, 'npx 拉取/执行超时（首跑会下载包，网络慢时重试）'
    except OSError as exc:
        return False, f'npx 不可用: {exc}'


CHECKS = [
    # (id, 类别, 检测函数, 重要性, 安装指导)
    ('python-numpy', '像素/结构层', lambda: check_python_module('numpy'),
     'required', 'pip install numpy'),
    ('python-scipy', '像素层(SSIM 高斯)', lambda: check_python_module('scipy'),
     'required', 'pip install scipy'),
    ('python-PIL', '像素/合成', lambda: check_python_module('PIL'),
     'required', 'pip install pillow'),
    ('python-torch', 'LPIPS 感知层', lambda: check_python_module('torch'),
     'optional', 'pip install torch（数 GB，重装耗时长）'),
    ('python-lpips', 'LPIPS 感知层', lambda: check_python_module('lpips'),
     'optional', 'pip install lpips'),
    ('node', 'JS 侧工具链', lambda: check_binary('node'),
     'optional', 'brew install node / 官网安装'),
    ('adb', '设备通道（驱动层）', lambda: check_binary('adb'),
     'optional', 'Android SDK platform-tools'),
    ('ffmpeg', '视频帧抽取', lambda: check_binary('ffmpeg'),
     'optional', 'brew install ffmpeg'),
    ('ffprobe', '视频时序探测', lambda: check_binary('ffprobe'),
     'optional', '随 ffmpeg 安装'),
    ('homegraph', '功能盘点 code graph（functional_inventory --provider homegraph）',
     check_homegraph,
     'optional', 'npm install -g homegraph，或首跑 npx --yes homegraph 自动拉取'
                 '（functional_inventory 不可达时自动回退 static provider）'),
    ('swift-toolchain', 'macOS 抽帧回退', check_swift_toolchain,
     'optional', 'xcode-select --install 或重装 CommandLineTools（SDK/编译器'
                 '错配时：sudo rm -rf /Library/Developer/CommandLineTools && '
                 'xcode-select --install）'),
]

HEAVY_PKGS = ('torch', 'lpips')


def check_inputs(cfg, config_path, stages):
    """Only check local paths. Never execute caller-supplied code during discovery."""
    keys = dict.fromkeys(key for stage in stages for key in inputs.STAGES[stage])
    results = []
    for key in keys:
        if key == 'captureProducer' and capture_hook.active(cfg):
            try:
                jobs = capture_hook.plan(cfg, config_path)
                ok, detail = True, [job['hook'] for job in jobs]
            except (ValueError, KeyError, TypeError, OSError) as exc:
                ok, detail = False, str(exc)
            results.append({'id': 'capture.hook', 'category': '采集接口', 'ok': ok,
                            'weight': 'required', 'detail': detail,
                            'installHint': None if ok else detail})
            continue
        try:
            path = inputs.resolve(cfg, config_path, key)
            ok, detail = True, path
        except inputs.InputError as exc:
            ok, detail = False, str(exc)
        results.append({'id': 'externalInputs.' + key, 'category': '外部输入',
                        'ok': ok, 'weight': 'required', 'detail': detail,
                        'installHint': None if ok else detail})
    return results


def run_checks(ocr_venv=None, cfg=None):
    results = []
    for cid, cat, fn, weight, hint in CHECKS:
        if cid == 'adb' and cfg and cfg.get('adbPath'):
            # config 显式 adbPath 优先于 PATH 探测（存在 ≠ 可用：真执行 --version）
            ok = os.path.isfile(cfg['adbPath']) and subprocess.run(
                [cfg['adbPath'], '--version'], capture_output=True, timeout=15).returncode == 0
            results.append({'id': cid, 'category': cat, 'ok': ok, 'weight': weight,
                            'detail': None if ok else f'config adbPath 不可用: {cfg["adbPath"]}',
                            'installHint': hint})
            continue
        ok, detail = fn()
        results.append({'id': cid, 'category': cat, 'ok': ok, 'weight': weight,
                        'detail': detail if not ok else None, 'installHint': hint})
    if ocr_venv:
        ok, detail = _probe_ocr_venv(ocr_venv)
        results.append({'id': 'ocr-venv', 'category': 'OCR 通道', 'ok': ok,
                        'weight': 'required', 'detail': detail if not ok else None,
                        'installHint': f'"{ocr_venv}" -m pip install ocrmac'})
    else:
        ok, detail = check_python_module('ocrmac')
        results.append({'id': 'python-ocrmac', 'category': 'OCR 通道', 'ok': ok,
                        'weight': 'optional' if not ok else 'required',
                        'detail': detail if not ok else None,
                        'installHint': 'pip install ocrmac（macOS OCR 通道）'})
    return results


def _probe_ocr_venv(py):
    if not os.path.exists(py):
        return False, f'解释器不存在: {py}'
    r = subprocess.run([py, '-c', 'import ocrmac.ocrmac; print("OK")'],
                       capture_output=True, text=True, timeout=60)
    return r.returncode == 0, (r.stderr.strip().splitlines() or [''])[-1][:120]


def _adb_bin(cfg):
    if cfg and cfg.get('adbPath') and os.path.isfile(cfg['adbPath']):
        return cfg['adbPath']
    return _find_bin('adb')


def check_device_screenrecord(cfg):
    """设备侧 screenrecord 可用性探测（存在≠可用：真执行 shell 探测）。

    对 cfg.ends.{source,target}.device 声明的每个设备，跑
    `adb -s <dev> shell 'command -v screenrecord || ls /system/bin/screenrecord'`。
    返回 per-device 结果 [{device, ok, detail, path}]；无 adb/无声明设备时返回
    []（离线冒烟/单测不触设备）。缺失 → 该端 <state>.mp4 通道 N/A，不冒充。
    """
    adb = _adb_bin(cfg)
    if not adb:
        return []
    devices = []
    for end in ('source', 'target'):
        spec = cfg.get('ends', {}).get(end) or {}
        if (spec.get('driver') or {}).get('transport', 'adb') != 'adb':
            continue
        dev = spec.get('device')
        if dev and dev not in devices:
            devices.append(dev)
    if not devices:
        return []
    out = []
    for dev in devices:
        try:
            r = subprocess.run(
                [adb, '-s', dev, 'shell',
                 'command -v screenrecord || ls /system/bin/screenrecord'],
                capture_output=True, text=True, timeout=30)
            txt = (r.stdout or '').strip()
            ok = r.returncode == 0 and 'screenrecord' in txt
            out.append({'device': dev, 'ok': ok,
                        'detail': None if ok else (txt or r.stderr or 'NOT_FOUND')[:120],
                        'path': txt.splitlines()[0] if ok else None})
        except Exception as exc:
            out.append({'device': dev, 'ok': False, 'detail': str(exc)[:120]})
    return out


def install_async(pkgs, venv=None):
    """重包异步安装 + 心跳监测（轻包同步）。"""
    py = venv or sys.executable
    heavy = [p for p in pkgs if p.split('==')[0] in HEAVY_PKGS]
    light = [p for p in pkgs if p.split('==')[0] not in HEAVY_PKGS]
    if light:
        print(f'[sync] 安装轻量包: {" ".join(light)}')
        r = subprocess.run([py, '-m', 'pip', 'install', *light])
        if r.returncode != 0:
            print(f'[sync] 轻量包安装失败（exit {r.returncode}）')
    if not heavy:
        return 0
    print(f'[async] 重包安装启动: {" ".join(heavy)}（心跳 {HEARTBEAT_S}s，超时 '
          f'{INSTALL_TIMEOUT_S // 60} 分钟）')
    proc = subprocess.Popen([py, '-m', 'pip', 'install', *heavy],
                            stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True)
    started = time.time()
    output_tail = []

    def reader():
        for line in proc.stdout:
            output_tail.append(line.rstrip())
            del output_tail[:-20]

    threading.Thread(target=reader, daemon=True).start()
    while proc.poll() is None:
        time.sleep(HEARTBEAT_S)
        elapsed = int(time.time() - started)
        alive = proc.poll() is None
        print(f'[heartbeat] +{elapsed}s 存活={alive} 近输出: '
              f'{(output_tail[-1][:100] if output_tail else "(无)")}')
        if elapsed > INSTALL_TIMEOUT_S:
            print(f'[timeout] 超过 {INSTALL_TIMEOUT_S}s，终止安装；手动命令：'
                  f'{pip_install_hint(heavy, venv)}')
            proc.terminate()
            return 1
    print(f'[done] exit={proc.returncode}（+{int(time.time() - started)}s）')
    if proc.returncode != 0:
        print('手动重试: ' + pip_install_hint(heavy, venv))
    return proc.returncode


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument('--config', default=None)
    ap.add_argument('--json', action='store_true')
    ap.add_argument('--ocr-venv', default=None)
    ap.add_argument('--install', default=None,
                    help='all 或逗号分隔包名；重包（torch/lpips）异步+心跳')
    ap.add_argument('--venv', default=None, help='pip 目标解释器')
    ap.add_argument('--stage', choices=inputs.STAGES, action='append',
                    help='按阶段校验外部输入，可重复；缺省按 capture 通道推断')
    ap.add_argument('--inputs-only', action='store_true', help='只检查阶段输入，不探测设备或安装包')
    args = ap.parse_args()
    if args.inputs_only and args.install:
        ap.error('--inputs-only 与 --install 不能同时使用')
    try:
        cfg = inputs.read_config(args.config)
        video_on, dom_on = inputs.capture_channels(cfg)
    except inputs.InputError as exc:
        ap.error(str(exc))

    if args.install:
        pkgs = ([c['installHint'].split()[-1] for c in run_checks(args.ocr_venv, cfg)
                 if not c['ok'] and c['installHint'].startswith('pip')]
                if args.install == 'all' else [p.strip() for p in args.install.split(',')])
        if not pkgs:
            print('无缺失项')
            return 0
        return install_async(pkgs, args.venv)

    stages = args.stage
    if not stages:
        scope = (cfg.get('run') or {}).get('evaluationScope')
        capture = (video_on or dom_on or capture_hook.active(cfg)) and scope not in ('functional', 'code-quality')
        stages = ['capture'] if capture else ['offline']
    try:
        matches = inputs.target_files(cfg, args.config)
    except inputs.InputError as exc:
        results = [{'id': 'ends.target.requiredFiles', 'category': '目标交付物',
                    'ok': False, 'weight': 'required', 'detail': str(exc), 'installHint': str(exc)}]
        # Do not probe devices, hooks or toolchains for an undelivered module.
        args.inputs_only = True
    else:
        results = check_inputs(cfg, args.config, stages)
        if matches:
            results.insert(0, {'id': 'ends.target.requiredFiles', 'category': '目标交付物',
                               'ok': True, 'weight': 'required', 'detail': matches})
    if not args.inputs_only:
        results.extend(run_checks(args.ocr_venv, cfg))
    probe_devices = (not args.inputs_only and 'capture' in stages and video_on
                     and not capture_hook.active(cfg))
    if not args.inputs_only and 'capture' in stages and capture_hook.active(cfg) and any(
            r['id'] == 'capture.hook' and r['ok'] for r in results):
        jobs = capture_hook.plan(cfg, args.config)
        needs_probe = any('video' in req['channels'] for job in jobs for req in job['requests'])
        for result in results:
            if result['id'] in ('ffmpeg', 'ffprobe') and needs_probe:
                result['weight'] = 'required'
    for d in check_device_screenrecord(cfg) if probe_devices else []:
        results.append({'id': f'screenrecord:{d["device"]}',
                        'category': '设备侧录屏通道（capture.video）',
                        'ok': d['ok'], 'weight': 'required',
                        'detail': d['detail'] if not d['ok'] else None,
                        'installHint': 'Android 系统内置 screenrecord；缺失则该端 '
                                       '<state>.mp4 视频层 N/A（无 root 不可安装）'})
    missing_required = [r for r in results if not r['ok'] and r['weight'] == 'required']
    missing_optional = [r for r in results if not r['ok'] and r['weight'] == 'optional']
    if args.json:
        print(json.dumps({'results': results,
                          'missingRequired': [r['id'] for r in missing_required],
                          'missingOptional': [r['id'] for r in missing_optional]},
                         ensure_ascii=False, indent=1))
    else:
        print(f'{"✓" if not missing_required else "✗"} x2x-eval 依赖预检'
              f'（必须缺失 {len(missing_required)}，可选缺失 {len(missing_optional)}）')
        for r in results:
            mark = '✓' if r['ok'] else ('✗' if r['weight'] == 'required' else '△')
            print(f'  {mark} {r["id"]:<18} {r["category"]}'
                  + ('' if r['ok'] else f'  → {r["installHint"]}'))
        if missing_required:
            print('\n必须项缺失将阻断：' + ', '.join(r['id'] for r in missing_required))
        if missing_optional:
            print('可选项缺失对应降级：torch/lpips→--no-lpips；ffmpeg+swift→视频层 N/A；'
                  'ocrmac→OCR 层 N/A；adb→驱动层 N/A（离线指标仍可跑）')
            print('安装指导：python3 scripts/preflight.py --install <包名> '
                  '（重包自动异步+心跳）')
    return 1 if missing_required else 0


if __name__ == '__main__':
    sys.exit(main())
