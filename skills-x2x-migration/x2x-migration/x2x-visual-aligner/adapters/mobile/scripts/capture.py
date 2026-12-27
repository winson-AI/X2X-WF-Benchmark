"""x2x.capture/v1 的 ADB 实现，每个进程处理一组 JSON 请求与回执。"""
import hashlib
import json
from pathlib import Path
import re
import subprocess
import sys
import time
import uuid


def require(condition, message):
    if not condition:
        raise ValueError(message)


class Device:
    def __init__(self, req):
        self.req = req
        self.env = req['environment']
        self.app = self.env['app']
        self.package = self.app['package']
        self.serial = req['device']
        require(re.fullmatch(r'[a-zA-Z][\w]*(?:\.[\w]+)+', self.package), '无效包名')
        require(isinstance(self.serial, str) and self.serial.strip(), '未指定设备')
        self.adb = [req.get('adbPath', 'adb'), '-s', self.serial]

    def command(self, *args, timeout=45, binary=False, check=True):
        p = subprocess.run([*self.adb, *args], capture_output=True, timeout=timeout)
        if check and p.returncode:
            raise ValueError(f'{args[0]} 失败: ' + (p.stderr or p.stdout).decode(errors='replace')[-240:])
        if not check and p.returncode:
            return ''
        return p.stdout if binary else p.stdout.decode(errors='replace').strip()

    def boot(self):
        avd = self.env.get('avd', {})
        name = avd.get('name')
        online = self.command('get-state', check=False) == 'device'
        if not online:
            require(avd.get('autoProvision') is True and name, '设备不在线，未启用指定 AVD')
            match = re.fullmatch(r'emulator-(\d+)', self.serial)
            require(match and 5554 <= int(match[1]) <= 5682 and int(match[1]) % 2 == 0,
                    '启动 AVD 需要明确的 emulator-偶数端口')
            emulator = avd.get('emulator', 'emulator')
            names = subprocess.check_output([emulator, '-list-avds'], text=True, timeout=20)
            require(name in names.splitlines(), '未找到指定 AVD')
            proc = subprocess.Popen([emulator, '-avd', name, '-port', match[1], '-no-audio',
                                     '-no-boot-anim'], start_new_session=True,
                                    stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL,
                                    stderr=subprocess.DEVNULL)
        deadline = time.monotonic() + 180
        while self.command('shell', 'getprop', 'sys.boot_completed', check=False, timeout=12) != '1':
            require(time.monotonic() < deadline, '等待设备启动超时')
            require(online or proc.poll() is None, '模拟器进程已退出')
            time.sleep(2)
        if name:
            require(self.command('emu', 'avd', 'name').splitlines()[:1] == [name], '设备与 AVD 名称不符')
        return not online

    def prepare(self):
        evidence = {'started': self.boot(), 'package': self.package, 'installed': False}
        if self.app.get('install') is True:
            apk = (Path(self.req['configDir']) / self.app['apk']).resolve()
            require(apk.is_file() and apk.suffix.lower() == '.apk', '需要本地 APK')
            flags = ['-r'] if self.app.get('replace') is True else []
            if not flags:
                require(not self.command('shell', 'pm', 'path', self.package, check=False).startswith('package:'),
                        '应用已存在，请复用或明确允许替换')
            digest = hashlib.sha256()
            with apk.open('rb') as f:
                for block in iter(lambda: f.read(1048576), b''):
                    digest.update(block)
            result = self.command('install', *flags, str(apk), timeout=120)
            require('Success' in result.splitlines(), '应用安装失败')
            evidence.update(installed=True, apkSha256=digest.hexdigest())
        require(self.command('shell', 'pm', 'path', self.package).startswith('package:'), '未找到指定应用')
        return evidence

    def foreground(self):
        text = self.command('shell', 'dumpsys', 'activity', 'activities')
        require(any(self.package + '/' in line and ('ResumedActivity' in line or 'topResumedActivity' in line)
                    for line in text.splitlines()), '前台应用与声明不符')

    def capture(self):
        req, app = self.req, self.app
        state = req['state']
        spec = req['stateSpec']
        channels = req['channels']
        out = Path(req['out'])
        activity = app.get('activities', {}).get(state, app.get('activity'))
        require(activity and re.fullmatch(r'[.\w]+', activity), '需指定有效的 app.activity')
        require(not spec.get('inject') and not req.get('routeParams'),
                '项目注入或路由参数需要定制 Hook')
        args = ['shell', 'am', 'start', '-W', '-n', self.package + '/' + activity]
        if app.get('stateExtra'):
            require(re.fullmatch(r'[\w.]+', app['stateExtra']), '无效 stateExtra')
            args += ['--es', app['stateExtra'], state]
        steps = spec.get('interactions', [])
        commands = []
        for step in steps:
            action = step.get('action')
            coords = step.get('args', [])
            require(action in ('tap', 'swipe') and len(coords) == (2 if action == 'tap' else 5)
                    and all(type(i) is int and i >= 0 for i in coords) and set(step) == {'action', 'args'},
                    '内置 Hook 仅支持显式坐标 tap / swipe，其他交互需要定制 Hook')
            commands.append(['shell', 'input', action, *map(str, coords)])
        require('after' in channels if steps else 'after' not in channels, '交互与截图要求不匹配')
        observe = spec.get('observeMs', 4000)
        require(type(observe) is int and 0 <= observe <= 60000, 'observeMs 无效')
        result = self.command(*args)
        require('Status: ok' in result and 'Error:' not in result, '应用启动失败')
        time.sleep(observe / 1000)
        self.foreground()
        def screenshot(suffix):
            (out / (state + suffix)).write_bytes(self.command('exec-out', 'screencap', '-p', binary=True))
        screenshot('.png')
        prefix = '/sdcard/x2x-' + uuid.uuid4().hex
        if 'dom' in channels:
            remote = prefix + '.xml'
            try:
                self.command('shell', 'uiautomator', 'dump', remote)
                self.command('pull', remote, str(out / (state + '.xml')))
            finally:
                self.command('shell', 'rm', '-f', remote, check=False)
        recorder = None
        remote = prefix + '.mp4'
        try:
            if 'video' in channels:
                seconds = req['seconds']
                require(type(seconds) is int and 1 <= seconds <= 180, '录屏时长无效')
                recorder = subprocess.Popen([*self.adb, 'shell', 'screenrecord', '--time-limit',
                                             str(seconds), remote], stdout=subprocess.DEVNULL,
                                            stderr=subprocess.DEVNULL)
                time.sleep(0.3)
            for cmd in commands:
                require(not recorder or recorder.poll() is None, '录屏在交互完成前结束')
                self.command(*cmd)
            if recorder:
                require(not commands or recorder.poll() is None, '录屏未覆盖完整交互')
                require(recorder.wait(timeout=seconds + 20) == 0, '录屏失败')
                self.command('pull', remote, str(out / (state + '.mp4')))
            if steps:
                time.sleep(observe / 1000)
                self.foreground()
                screenshot('#after.png')
        finally:
            if recorder:
                if recorder.poll() is None:
                    recorder.kill()
                    recorder.wait()
                self.command('shell', 'rm', '-f', remote, check=False)
        return {'package': self.package, 'activity': activity, 'actions': len(steps)}


def main():
    req = json.load(sys.stdin)
    require(req['protocol'] == 'x2x.capture/v1', '不支持的采集协议')
    require(req['operation'] in ('prepare', 'capture'), '未知操作')
    if req['operation'] == 'capture':
        require(re.fullmatch(r'[\w-][\w.:-]{0,119}', req['state']), '无效状态')
    device = Device(req)
    evidence = device.prepare() if req['operation'] == 'prepare' else device.capture()
    response = {key: req[key] for key in ('protocol', 'operation', 'requestId', 'runId', 'end',
                                          'state', 'device') if key in req}
    print(json.dumps(dict(response, status='OBSERVED', evidence=evidence)))


if __name__ == '__main__':
    try:
        main()
    except (ValueError, KeyError, TypeError, OSError, subprocess.SubprocessError) as exc:
        print(str(exc), file=sys.stderr)
        sys.exit(2)
