"""ADB implementation of x2x.capture/v1. One JSON request and response per process."""
import hashlib
import json
from pathlib import Path
import re
import struct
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
        extras = app.get('stringExtras', {})
        require(isinstance(extras, dict) and app.get('stateExtra') not in extras, '无效或冲突的启动参数')
        for name, value in extras.items():
            require(re.fullmatch(r'[.\w]+', name) and isinstance(value, str)
                    and re.fullmatch(r'[.\w/-]+', value), '无效启动参数')
            args += ['--es', name, value]
        steps = spec.get('interactions', [])
        commands = []
        for step in steps:
            action = step.get('action')
            require(set(step) <= {'action','args','argsByEnd','atMs','stepId'} and
                    ('args' in step) != ('argsByEnd' in step), '动作参数必须唯一')
            if 'argsByEnd' in step:
                require(isinstance(step['argsByEnd'], dict) and
                        set(step['argsByEnd']) == {'source','target'}, '需要双端动作参数')
                coords = step['argsByEnd'][req['end']]
            else:
                coords = step['args']
            require(isinstance(coords, list), '动作参数需要数组')
            if action == 'text':
                require(len(coords) == 1 and isinstance(coords[0], str) and
                        re.fullmatch(r'[a-zA-Z0-9]{1,64}', coords[0]), '仅允许非敏感英文或数字测试文本')
            else:
                require(action in ('tap', 'swipe') and len(coords) == (2 if action == 'tap' else 5)
                        and all(type(i) is int and i >= 0 for i in coords), '无效坐标动作')
                require(re.fullmatch(r'[1-9]\d*x[1-9]\d*', req.get('viewport', '')), '缺少设备像素视口')
                width, height = map(int, req['viewport'].split('x'))
                require(all(coords[i] < width and coords[i+1] < height
                            for i in range(0, 2 if action == 'tap' else 4, 2)), '设备动作越界')
            if 'atMs' in step:
                require('video' in channels and type(step['atMs']) is int and step['atMs'] >= 300,
                        'atMs 必须对应有效录屏时间')
            commands.append(['shell', 'input', action, *map(str, coords)])
        require('after' in channels if steps else 'after' not in channels, '交互与截图要求不匹配')
        observe = spec.get('observeMs', 4000)
        require(type(observe) is int and 0 <= observe <= 60000, 'observeMs 无效')
        if app.get('reuseForeground') is True:
            self.foreground()
        else:
            result = self.command(*args)
            require('Status: ok' in result and 'Error:' not in result, '应用启动失败')
        time.sleep(observe / 1000)
        self.foreground()
        def screenshot(suffix):
            png = self.command('exec-out', 'screencap', '-p', binary=True)
            # Fail before issuing any input if the physical screen has changed.
            require(png[:8] == b'\x89PNG\r\n\x1a\n' and png[12:16] == b'IHDR' and len(png) >= 24
                    and '%dx%d' % struct.unpack('>II', png[16:24]) == req['viewport'],
                    '设备截图尺寸与请求视口不符')
            (out / (state + suffix)).write_bytes(png)
        screenshot('.png')
        prefix = '/sdcard/x2x-' + uuid.uuid4().hex
        def tree(suffix):
            remote = prefix + '.xml'
            try:
                self.command('shell', 'uiautomator', 'dump', remote)
                self.command('pull', remote, str(out / (state + suffix)))
            finally:
                self.command('shell', 'rm', '-f', remote, check=False)
        if 'dom' in channels:
            tree('.xml')
        recorder = None
        avd_video = 'video' in channels and self.env.get('videoBackend') == 'avd'
        avd_started = False
        metadata = {}
        timeline = []
        remote = prefix + '.mp4'
        try:
            if 'video' in channels:
                seconds = req['seconds']
                require(type(seconds) is int and 1 <= seconds <= 180, '录屏时长无效')
                origin = time.monotonic()
                if avd_video:
                    require(re.fullmatch(r'emulator-\d+', self.serial), 'AVD 录屏要求本机模拟器')
                    raw = out / (state + '.webm')
                    result = self.command('emu', 'screenrecord', 'start', '--time-limit', str(seconds),
                                          '--fps', '24', '--bit-rate', '8000000', str(raw))
                    require(result.endswith('OK'), 'AVD 录屏启动失败')
                    avd_started = True
                else:
                    recorder = subprocess.Popen([*self.adb, 'shell', 'screenrecord', '--time-limit',
                                                 str(seconds), remote], stdout=subprocess.DEVNULL,
                                                stderr=subprocess.DEVNULL)
                time.sleep(0.3)
            for index, cmd in enumerate(commands):
                if recorder or avd_video:
                    at = steps[index].get('atMs')
                    if at is not None:
                        time.sleep(max(0, origin + at / 1000 - time.monotonic()))
                    elif index:
                        time.sleep(0.6)  # leave a measurable window before the next gesture
                    if app.get('reuseForeground') is True:
                        self.foreground()
                    begin = round(1000 * (time.monotonic() - origin))
                require(not recorder or recorder.poll() is None, '录屏在交互完成前结束')
                self.command(*cmd)
                if recorder or avd_video:
                    event = dict(index=index, action=steps[index]['action'], startMs=begin,
                                 endMs=round(1000 * (time.monotonic() - origin)))
                    if 'stepId' in steps[index]:
                        event['stepId'] = steps[index]['stepId']
                    timeline.append(event)
            if avd_video:
                time.sleep(max(0, origin + seconds + 0.75 - time.monotonic()))
                avd_started = False
                self.foreground()
                require(raw.is_file() and raw.stat().st_size > 0, 'AVD 录屏未落盘')
                cmd = ['ffmpeg', '-nostdin', '-v', 'error', '-xerror', '-i', str(raw),
                       '-map', '0:v:0', '-an', '-fps_mode', 'passthrough', '-c:v', 'libx264',
                       '-preset', 'veryfast', '-crf', '14', '-pix_fmt', 'yuv420p',
                       '-movflags', '+faststart', str(out / (state + '.mp4'))]
                transcode = subprocess.run(cmd, timeout=240, stderr=subprocess.PIPE)
                if transcode.returncode:
                    detail = transcode.stderr.decode(errors='replace').strip()[-300:]
                    raise ValueError(f'AVD WebM 转码失败 (ffmpeg {transcode.returncode}): {detail}')
                metadata = dict(videoBackend='avd', rawSha256=hashlib.sha256(raw.read_bytes()).hexdigest())
            if recorder:
                require(not commands or recorder.poll() is None, '录屏未覆盖完整交互')
                require(recorder.wait(timeout=seconds + 20) == 0, '录屏失败')
                self.foreground()
                self.command('pull', remote, str(out / (state + '.mp4')))
            if steps:
                time.sleep(observe / 1000)
                self.foreground()
                screenshot('#after.png')
                if 'afterDom' in channels:
                    tree('#after.xml')
        finally:
            if avd_started:
                self.command('emu', 'screenrecord', 'stop', check=False)
            if recorder:
                if recorder.poll() is None:
                    recorder.kill()
                    recorder.wait()
                self.command('shell', 'rm', '-f', remote, check=False)
        return {'package': self.package, 'activity': activity, 'actions': len(steps),
                **({'videoTimeline': timeline, 'clock': 'host-monotonic-from-recorder-launch'}
                   if recorder or avd_video else {}), **metadata}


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
