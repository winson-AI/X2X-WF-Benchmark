"""Plan state evidence, call a trusted hook, then validate and publish its artifacts."""
from contextlib import contextmanager
import hashlib
import json
import os
from pathlib import Path
import re
import subprocess
import sys
import tempfile
import uuid

from capture_evidence import load_evidence, _find_bin, digest as sha256, check_receipt_space, probe_video
import geometry_contract as geometry

PROTOCOL = 'x2x.capture/v1'
BUNDLED = Path(__file__).resolve().parents[2] / 'x2x-capture/scripts/capture.py'
SUFFIX = {'screenshot': '.png', 'after': '#after.png', 'video': '.mp4', 'dom': '.dom.json',
          'afterDom': '#after.dom.json'}


def active(cfg):
    cap = cfg.get('capture') or {}
    return isinstance(cap, dict) and 'hook' in cap and cap.get('enabled') is True


def needs_motion(item):
    """Use interaction semantics, never product-specific state names."""
    return (item.get('behaviorClass') in ('carousel', 'pager', 'onboarding', 'round-trip',
                                          'transient', 'idempotent-refresh')
            or any(isinstance(step, dict) and step.get('action') == 'swipe'
                   for step in item.get('interactions') or []))


def recording(item, defaults):
    overrides = item.get('capture') or {}
    required = needs_motion(item)
    enabled = overrides.get('video', defaults.get('enabled', required))
    if item.get('behaviorClass') in ('carousel', 'pager', 'onboarding') and not item.get('interactions'):
        raise ValueError('分页引导需要声明实际翻页动作')
    steps = item.get('interactions') or []
    if not isinstance(steps, list) or any(not isinstance(step, dict) for step in steps):
        raise ValueError('interactions 需要动作对象列表')
    ids = [step['stepId'] for step in steps if 'stepId' in step]
    if any(not isinstance(i, str) or not i.strip() for i in ids) or len(ids) != len(set(ids)):
        raise ValueError('动作 stepId 应为非空且唯一的字符串')
    if not enabled and any('atMs' in step for step in steps):
        raise ValueError('atMs 需要启用录屏')
    if required and enabled is False:
        raise ValueError(f"{item['state']} 的动态交互需要录屏，请在状态 capture.video 中显式开启")
    seconds = overrides.get('seconds', defaults.get('seconds', 5))
    if isinstance(seconds, list) and seconds and all(type(n) is int for n in seconds):
        seconds = max(seconds)
    if not isinstance(enabled, bool):
        raise ValueError('capture.video 应为布尔值')
    if enabled:
        if type(seconds) is not int or not 1 <= seconds <= 180:
            raise ValueError('video.seconds 必须为 1 到 180 秒')
        if any('atMs' in a for a in steps):
            last = 0
            for a in steps:
                at = a.get('atMs')
                if type(at) is not int or at < last + 300:
                    raise ValueError('atMs 必须按序，动作前至少留出 300ms')
                duration = 0
                if a.get('action') == 'swipe':
                    by_end = a.get('argsByEnd') or {}
                    if not isinstance(by_end, dict):
                        raise ValueError('argsByEnd 需要双端对象')
                    coords = list(by_end.values()) if by_end else [a.get('args')]
                    if any(not isinstance(c, list) or len(c) != 5 or type(c[-1]) is not int or c[-1] < 0
                           for c in coords):
                        raise ValueError('无效的滑动时长')
                    duration = max(c[-1] for c in coords)
                last = at + duration
            if last + 300 > seconds * 1000:
                raise ValueError('录屏时长不足以覆盖手势序列及结束画面')
    return enabled, seconds


def timeline_advisories(req):
    """Non-blocking VFR pacing advisories for interactive video capture plans."""
    advisories = []
    if 'video' not in (req.get('channels') or []):
        return advisories
    steps = (req.get('stateSpec') or {}).get('interactions') or []
    if not steps:
        return advisories
    state = req.get('state') or 'unknown'
    if not all('atMs' in step for step in steps):
        advisories.append({
            'code': 'TIMELINE_NO_FIXED_OFFSET',
            'state': state,
            'message': '交互录屏未对全部步骤声明固定绝对偏移 atMs，VFR 录制下可能出现双端节奏漂移',
        })
        return advisories
    last_end = 0
    for step in steps:
        at = step.get('atMs', 0)
        dur = 0
        if step.get('action') == 'swipe':
            by_end = step.get('argsByEnd') or {}
            coords = list(by_end.values()) if by_end else [step.get('args')]
            valid = [c[-1] for c in coords if isinstance(c, list) and len(c) == 5 and type(c[-1]) is int]
            if valid:
                dur = max(valid)
        last_end = max(last_end, at + dur)
    tail_ms = int(req.get('seconds', 0)) * 1000 - last_end
    if tail_ms < 1500:
        advisories.append({
            'code': 'TIMELINE_SHORT_TAIL_WINDOW',
            'state': state,
            'tailMs': tail_ms,
            'recommendedMinMs': 1500,
            'message': f'末步动作后仅余 {tail_ms}ms 稳态窗口（建议 >= 1500ms 以稳定对齐末帧）',
        })
    return advisories


def _check_parallel(jobs):
    devices, names = set(), set()
    for job in jobs:
        req = job['prepare']
        serial = req.get('device')
        if not isinstance(serial, str) or not serial.strip() or serial.strip() != serial or serial in devices:
            raise ValueError('parallelEnds 需要双端独占且不同的设备序列号')
        devices.add(serial)
        avd = req.get('environment', {}).get('avd', {})
        if not isinstance(avd, dict) or not isinstance(avd.get('name', ''), str):
            raise ValueError('无效 AVD 配置')
        name = avd.get('name', '').strip()
        if name:
            if name in names:
                raise ValueError('parallelEnds 不可共用同一 AVD')
            names.add(name)


def plan(cfg, config, ends=('source', 'target'), states=None, resolve_tools=True):
    """No output creation, device access, or external code execution."""
    cap = cfg.get('capture') or {}
    run = cfg['run']
    if not active(cfg) or run.get('evaluationScope') not in ('ui', 'full'):
        raise ValueError('capture.hook 仅用于明确启用采集的 ui/full 任务')
    if not run.get('id') or not run.get('outputRoot') or cfg.get('dataContract', {}).get('failClosed') is not True:
        raise ValueError('需要 run.id、run.outputRoot 和 dataContract.failClosed')
    if not ends or len(set(ends)) != len(ends) or set(ends) - {'source', 'target'}:
        raise ValueError('无效的采集端')
    for channel in ('video', 'dom'):
        options = cap.get(channel, {})
        if not isinstance(options, dict) or not isinstance(options.get('enabled', False), bool):
            raise ValueError(f'capture.{channel} 需要对象和布尔开关')
    parallel = cap.get('parallelEnds', False)
    if not isinstance(parallel, bool):
        raise ValueError('capture.parallelEnds 应为布尔值')
    base = Path(config).resolve().parent
    matrix = {}
    for item in cfg['stateMatrix']:
        key = item['state']
        if not isinstance(key, str) or not re.fullmatch(r'[\w-][\w.:-]{0,119}', key) or key in matrix:
            raise ValueError(f'状态 ID 重复或无效: {key}')
        matrix[key] = item
    if not matrix or (states is not None and (not states or set(states) - matrix.keys())):
        raise ValueError('状态清单为空或请求的状态未定义')
    jobs = []
    for end in ends:
        spec = cfg['ends'][end]
        if not isinstance(spec, dict):
            raise ValueError(f'ends.{end} 应为对象')
        hook = spec.get('captureHook', cap['hook'])
        path = BUNDLED if hook == 'x2x-capture' else (base / hook).resolve()
        if path.suffix != '.py' or (resolve_tools and not path.is_file()):
            raise ValueError(f'{end} 缺少采集 Hook: {path}')
        env = spec.get('environment', {})
        if not isinstance(env, dict):
            raise ValueError(f'{end} 的 environment 应为对象')
        common = dict(protocol=PROTOCOL, runId=run['id'], end=end, device=spec.get('device'), hook=hook,
                      environment=env, configDir=str(base), adbPath=cfg.get('adbPath', 'adb'))
        if parallel:
            common['parallelEnds'] = True
        requests = []
        for key, item in matrix.items():
            if states is not None and key not in states:
                continue
            viewport = spec.get('viewport') or cap.get('viewport')
            if not isinstance(viewport, str) or not re.fullmatch(r'[1-9]\d{0,4}x[1-9]\d{0,4}', viewport):
                raise ValueError(f'{end} 需要像素尺寸 viewport，例如 1080x1920')
            channels = ['screenshot']
            if item.get('interactions'):
                channels.append('after')
            overrides = item.get('capture', {})
            if not isinstance(overrides, dict) or set(overrides) - {'video', 'dom', 'afterDom', 'seconds'}:
                raise ValueError(f'{key} capture 仅支持 video、dom、afterDom 和 seconds')
            video = cap.get('video', {})
            want_video, seconds = recording(item, video)
            want_dom = overrides.get('dom', cap.get('dom', {}).get('enabled', False))
            if not isinstance(want_video, bool) or not isinstance(want_dom, bool):
                raise ValueError(f'{key} 的 video、dom 应为布尔值')
            if want_video:
                channels.append('video')
            if want_dom:
                channels.append('dom')
            after_dom = overrides.get('afterDom', want_dom and 'after' in channels and path == BUNDLED)
            if type(after_dom) is not bool or (after_dom and not (want_dom and 'after' in channels)):
                raise ValueError('afterDom 需要交互动作和 dom 通道')
            if after_dom:
                channels.append('afterDom')
            from action_geometry import device_request
            block = item.get('captureSpace', spec.get('captureSpace', cap.get('captureSpace')))
            payload = device_request(item, end, list(map(int, viewport.split('x'))), block, path == BUNDLED)
            requests.append(dict(common, operation='capture', state=key, stateSpec=payload,
                                 viewport=viewport, channels=channels, seconds=seconds,
                                 routeParams=cfg['dataContract'].get('routeParams', {})))
        if path == BUNDLED:
            app = env.get('app', {})
            if env.get('videoBackend', 'screenrecord') not in ('avd', 'screenrecord'):
                raise ValueError('videoBackend 只支持 avd 或 screenrecord')
            if env.get('videoBackend') == 'avd' and resolve_tools and not _find_bin('ffmpeg'):
                raise ValueError('AVD 转码需要 ffmpeg')
            if not spec.get('device') or not isinstance(app, dict) or not app.get('package'):
                raise ValueError(f'{end} 内置采集需要 device 和 environment.app.package')
            if not isinstance(app.get('activities', {}), dict):
                raise ValueError('app.activities 应为状态到启动入口的映射')
            if any(r['stateSpec'].get('inject') or r['routeParams'] for r in requests):
                raise ValueError('注入与项目路由需要定制 Hook')
            if any(not (app.get('activity') or app.get('activities', {}).get(r['state'])) for r in requests):
                raise ValueError(f'{end} 缺少启动入口 app.activity 或 app.activities')
            if resolve_tools and app.get('install') is True:
                apk = base / app.get('apk', '')
                if not apk.is_file() or apk.suffix.lower() != '.apk':
                    raise ValueError(f'{end} 需要本地 APK')
        jobs.append(dict(hook=str(path), prepare=dict(common, operation='prepare'), requests=requests))
    for pair in zip(*(job['requests'] for job in jobs)):
        modes = {(req['stateSpec'].get('captureSpace') or {}).get('mode', 'full-screen') for req in pair}
        if len(modes) > 1:
            raise ValueError('CAPTURE_SPACE_MISMATCH')
    if (all(job['hook'] == str(BUNDLED) for job in jobs)
            and len({req['environment'].get('videoBackend', 'screenrecord')
                     for job in jobs for req in job['requests'] if 'video' in req['channels']}) > 1):
        raise ValueError('同一对录屏必须使用相同 videoBackend，请双端一起切换并复采')
    if parallel:
        _check_parallel(jobs)
    return jobs


def artifacts(jobs):
    paths = []
    for job in jobs:
        for req in job['requests']:
            prefix = req['end'] + '/' + req['state']
            paths.append(prefix + '.capture.json')
            paths.extend(prefix + SUFFIX[name] for name in req['channels'])
            if _avd_recording(job, req):
                paths.append(prefix + '.webm')
    return paths


def fingerprint(req):
    values = {k: v for k, v in req.items() if k != 'configDir'}
    return hashlib.sha256(json.dumps(values, sort_keys=True).encode()).hexdigest()


def validate_timeline(req, evidence, builtin=False):
    steps = req['stateSpec'].get('interactions') or []
    if 'video' not in req['channels'] or not steps:
        return
    if evidence is not None and not isinstance(evidence, dict):
        raise ValueError('录屏回执需要 evidence 对象')
    if (evidence or {}).get('timeUnit', 'ms') != 'ms' or (evidence or {}).get('clockOrigin', 'video-start') != 'video-start':
        raise ValueError('录屏动作时间线应以录屏开始为零点使用毫秒')
    events = (evidence or {}).get('videoTimeline')
    if events is None and not (builtin or needs_motion(req['stateSpec']) or any('atMs' in s for s in steps)):
        return
    if not isinstance(events, list) or len(events) != len(steps):
        raise ValueError('录屏动作时间线缺失或数量不符')
    previous = 0
    for i, (event, step) in enumerate(zip(events, steps)):
        if not isinstance(event, dict):
            raise ValueError('录屏动作时间线格式错误')
        start, end = event.get('startMs'), event.get('endMs')
        if (type(event.get('index')) is not int or event.get('index') != i or event.get('action') != step.get('action')
                or ('stepId' in step and event.get('stepId') != step['stepId'])
                or event.get('timeUnit', 'ms') != 'ms'
                or type(start) is not int or type(end) is not int
                or not previous <= start < end <= req['seconds'] * 1000
                or start < step.get('atMs', 0)):
            raise ValueError(f'第 {i+1} 个录屏动作与请求不符或超出录屏时间')
        previous = end


def verify(jobs, root):
    for job in jobs:
        for req in job['requests']:
            folder = Path(root) / req['end']
            receipt = folder / (req['state'] + '.capture.json')
            if receipt.is_symlink():
                raise ValueError('采集回执路径无效')
            data = load_evidence(receipt.read_text(encoding='utf-8'))
            if (not isinstance(data, dict) or data.get('status') != 'OBSERVED'
                    or data.get('requestSha256') != fingerprint(req)
                    or any(data.get(k) != req[k] for k in ('runId', 'end', 'state', 'device', 'channels'))):
                raise ValueError(f'采集回执无效或请求已改变: {receipt}')
            if data.get('evidence') is not None and not isinstance(data['evidence'], dict):
                raise ValueError('Hook evidence 应为对象')
            validate_timeline(req, data.get('evidence'), job['hook'] == str(BUNDLED))
            cs = req['stateSpec'].get('captureSpace') or data.get('rawCaptureSpace')
            if cs is not None:
                cs = geometry.validate_space(cs)
            if cs and cs['mode'] == 'app-content':
                from sync_app_content import verify_state
                checked = verify_state(folder, req['state'])
                expected = geometry.capture_space(cs['rawViewport'], cs['contentBounds'], pre_cropped=True,
                                         status_bar_px=cs['statusBarPx'])
                if not checked['ok'] or checked['captureSpace'] != expected or data.get('rawCaptureSpace') != cs:
                    raise ValueError('App Content capture does not match request')
            else:
                if data.get('viewport') != req['viewport']:
                    raise ValueError('采集视口与请求不符')
                recorded = data.get('captureSpace')
                if (cs and recorded is None) or (recorded and (
                        geometry.validate_space(recorded)['mode'] != 'full-screen' or
                        recorded['rawViewport'] != list(map(int, req['viewport'].split('x'))))):
                    raise ValueError('采集回执空间与请求不一致')
                check_receipt_space(cs or recorded, data,
                                    {k: data[k]['sha256'] for k in req['channels']})
            raw_sha = (data.get('evidence') or {}).get('rawSha256')
            raw_file = folder / (req['state'] + '.webm')
            if ('video' in req['channels'] and req['environment'].get('videoBackend') == 'avd'
                    and job['hook'] == str(BUNDLED) and not raw_sha):
                raise ValueError('缺少 AVD 原片摘要')
            if raw_sha and (raw_file.is_symlink() or raw_sha != sha256(raw_file)):
                raise ValueError('AVD 原始录屏摘要不符')
            for name in SUFFIX:
                path = folder / (req['state'] + SUFFIX[name])
                if name not in req['channels'] and not (name == 'afterDom' and name in data):
                    if path.exists() or path.is_symlink():
                        raise ValueError(f'未绑定的采集产物: {path}')
                    continue
                record = data.get(name)
                if (not isinstance(record, dict) or record.get('file') != path.name or
                        record.get('status') != 'OBSERVED' or path.is_symlink() or
                        record.get('sha256') != sha256(path)):
                    raise ValueError(f'采集产物摘要不符: {path}')


def invoke(hook, request, out):
    req = dict(request, requestId=uuid.uuid4().hex, out=str(out.resolve()))
    result = subprocess.run([sys.executable, hook], input=json.dumps(req), text=True,
                            capture_output=True, timeout=360)
    if result.returncode:
        raise ValueError('Hook 失败: ' + result.stderr.strip()[-400:])
    receipt = load_evidence(result.stdout)
    if not isinstance(receipt, dict):
        raise ValueError('Hook 回执必须为 JSON 对象')
    for key in ('protocol', 'operation', 'requestId', 'runId', 'end', 'state', 'device'):
        if receipt.get(key) != req.get(key):
            raise ValueError(f'回执身份不匹配: {key}')
    if receipt.get('status') != 'OBSERVED':
        raise ValueError('Hook 未完成: ' + str(receipt.get('reason', 'missing status'))[:300])
    return receipt


def validate(req, folder, evidence=None):
    size = list(map(int, req['viewport'].split('x')))
    files = {}
    channels = list(req['channels'])
    if ('after' in channels and 'dom' in channels and 'afterDom' not in channels and
            any((folder / (req['state'] + suffix)).exists() for suffix in ('#after.dom.json', '#after.xml'))):
        # Custom hooks may provide a paired tree without requiring it of legacy producers.
        channels.append('afterDom')
    for name in set(SUFFIX) - set(channels):
        if (folder / (req['state'] + SUFFIX[name])).exists():
            raise ValueError(f'未请求的采集产物: {name}')
    for channel in channels:
        path = folder / (req['state'] + SUFFIX[channel])
        state = req['state'] + ('#after' if channel == 'afterDom' else '')
        if channel in ('dom', 'afterDom') and not path.exists() and not path.is_symlink():
            xml = folder / (state + '.xml')
            if xml.is_file() and not xml.is_symlink():
                from dom_adapter import from_uiautomator
                doc = from_uiautomator(str(xml), state, size, req['end'])
                path.write_text(json.dumps(doc), encoding='utf-8')
        if path.is_symlink() or not path.is_file() or not path.stat().st_size:
            raise ValueError(f'缺少有效产物 {path.name}')
        if channel in ('screenshot', 'after'):
            if geometry.verify_png(path) != size:
                raise ValueError(f'{path.name} PNG 格式或尺寸不符')
        elif channel == 'video':
            actual, duration = probe_video(path)
            if actual != size or abs(duration - req['seconds']) > 0.5:
                raise ValueError(f"视频尺寸或时长不符，期望 {size} {req['seconds']}s，实测 {actual} {duration}s")
            events = (evidence or {}).get('videoTimeline') or []
            if events and events[-1]['endMs'] > duration * 1000:
                raise ValueError('录屏末帧早于最后一个动作结束时间')
        else:
            from dom_adapter import validate_dom
            doc = load_evidence(path.read_text(encoding='utf-8'))
            if not isinstance(doc, dict) or doc.get('stateId') != state or not doc.get('nodes'):
                raise ValueError('DOM 状态、尺寸或节点无效')
            expected = size
            cs = req['stateSpec'].get('captureSpace') or (evidence or {}).get('captureSpace')
            if cs and cs.get('mode') == 'app-content' and doc.get('coordinateSpace') == 'app-content':
                expected = geometry.validate_space(cs)['contentViewport']
            if geometry.viewport(doc.get('viewport')) != expected:
                raise ValueError('DOM 视口不匹配')
            if 'version' in doc:
                validate_dom(doc, path)
        files[channel] = dict(status='OBSERVED', file=path.name, sha256=sha256(path))
    return files


def _publish_capture(staging, folder, state, files, raw, archive):
    """Publish the receipt last. No old files are eligible for replacement."""
    names = [Path(artifact['file']) for artifact in files.values()]
    if raw:
        names.append(Path(state + '.webm'))
    if archive:
        names.append(Path('.raw') / state)
    names.append(Path(state + '.capture.json'))
    published = []
    try:
        for name in names:
            dest = folder / name
            if dest.parent.is_symlink() or dest.is_symlink() or dest.exists():
                raise ValueError(f'已有采集产物: {dest}')
            dest.parent.mkdir(exist_ok=True)
            os.replace(staging / name, dest)
            published.append(name)
    except BaseException:
        for name in reversed(published):
            os.replace(folder / name, staging / name)
        raise


def _avd_recording(job, req):
    return (job['hook'] == str(BUNDLED) and 'video' in req['channels']
            and req['environment'].get('videoBackend') == 'avd')


def _failed_raw(folder, state):
    directory = folder / '.failed'
    path = directory / (state + '.webm')
    if directory.is_symlink() or path.is_symlink():
        raise ValueError('失败录屏路径无效')
    return path


def _recording_ref(folder, path):
    return dict(file=path.relative_to(folder).as_posix(), sha256=sha256(path), bytes=path.stat().st_size)


@contextmanager
def _staging(job, req, folder, data):
    with tempfile.TemporaryDirectory(dir=folder) as tmp:
        staging = Path(tmp)
        try:
            yield staging
        except (OSError, ValueError, KeyError, TypeError, SyntaxError, subprocess.SubprocessError):
            # Transcoding/validation can fail after recording has succeeded. Keep
            # the original out of the set of artifacts eligible for scoring.
            raw = staging / (req['state'] + '.webm')
            if (_avd_recording(job, req) and not raw.is_symlink() and raw.is_file()
                    and raw.stat().st_size):
                try:
                    dest = _failed_raw(folder, req['state'])
                    dest.parent.mkdir(mode=0o700, exist_ok=True)
                    os.link(raw, dest)  # same filesystem; never replace prior evidence
                    data['failedRecording'] = _recording_ref(folder, dest)
                except (ValueError, OSError) as exc:
                    data['archiveError'] = str(exc)
            raise


def recovery_plan(jobs, root):
    """Inspect both receipts without executing hooks. No joining across runs."""
    if len(jobs) != 2 or {job['prepare']['end'] for job in jobs} != {'source', 'target'}:
        raise ValueError('补采计划需要双端完整配置')
    requests = [job['requests'] for job in jobs]
    if not requests[0] or [(r['state'], r['runId']) for r in requests[0]] != [
            (r['state'], r['runId']) for r in requests[1]]:
        raise ValueError('双端补采清单不一致')
    result = dict(runId=jobs[0]['prepare']['runId'], verifiedPairs=[], incompletePairs=[], review=[])
    for pair in zip(*requests):
        state = pair[0]['state']
        missing, issues = [], {}
        for job, req in zip(jobs, pair):
            side = req['end']
            folder = Path(root) / side
            receipt = folder / (state + '.capture.json')
            try:
                if folder.is_symlink() or receipt.is_symlink():
                    raise ValueError('采集路径无效')
                if not receipt.exists():
                    if _failed_raw(folder, state).exists() or any(
                            (folder / (state + ext)).exists() or (folder / (state + ext)).is_symlink()
                            for ext in (*SUFFIX.values(), '.webm')):
                        raise ValueError('缺失回执，存在未绑定原件')
                    missing.append(side)
                    continue
                data = load_evidence(receipt.read_text(encoding='utf-8'))
                if (not isinstance(data, dict) or data.get('protocol') != PROTOCOL
                        or data.get('requestSha256') != fingerprint(req)
                        or any(data.get(k) != req[k] for k in ('runId', 'end', 'state', 'device', 'channels'))):
                    raise ValueError('回执与当前请求不匹配')
                if data.get('status') == 'FAILED':
                    path = _failed_raw(folder, state)
                    if 'failedRecording' in data or path.exists():
                        if not _avd_recording(job, req) or not path.is_file():
                            raise ValueError('失败录屏原件缺失或来源不符')
                        if data.get('failedRecording') != _recording_ref(folder, path):
                            raise ValueError('失败录屏原件与回执不符')
                    missing.append(side)
                    continue
                if not data.get('requestId'):
                    raise ValueError('缺少采集请求标识')
                verify([dict(job, requests=[req])], root)
            except (ValueError, KeyError, TypeError, OSError, SyntaxError) as exc:
                issues[side] = str(exc)
        if issues:
            result['review'].append(dict(state=state, issues=issues, incomplete=missing))
        elif missing:
            result['incompletePairs'].append(dict(state=state, incomplete=missing))
        else:
            result['verifiedPairs'].append(state)
    return result


def execute(jobs, root):
    root = Path(root)
    if any('video' in req['channels'] for job in jobs for req in job['requests']):
        if not _find_bin('ffprobe'):
            raise ValueError('视频 Hook 需要 ffprobe 校验录屏')
    # Never combine a new attempt with old evidence for the same state.
    for job in jobs:
        for req in job['requests']:
            folder = root / req['end']
            if folder.is_symlink() or _failed_raw(folder, req['state']).exists():
                raise ValueError(f"{req['end']}/{req['state']} 采集路径无效或已有失败原件")
            for suffix in (*SUFFIX.values(), '.capture.json', '.webm'):
                path = folder / (req['state'] + suffix)
                if path.exists() or path.is_symlink():
                    raise ValueError(f"{req['end']}/{req['state']} 已有证据，请使用新输出目录")
    if len(jobs) == 2 and all(j['prepare'].get('parallelEnds') for j in jobs):
        from concurrent.futures import ThreadPoolExecutor
        _check_parallel(jobs)
        if any((root / j['prepare']['end']).is_symlink() for j in jobs):
            raise ValueError('并行采集需要独立输出目录')
        # Each worker owns one device and one directory. Do not cancel the
        # other writer on failure, or change the order within a device.
        with ThreadPoolExecutor(max_workers=2) as pool:
            results = list(pool.map(lambda job: _execute_serial([job], root), jobs))
        return max(results)
    return _execute_serial(jobs, root)


def _execute_serial(jobs, root):
    import capture_lib as C
    failures = 0
    for job in jobs:
        end = job['prepare']['end']
        folder = root / end
        folder.mkdir(parents=True, exist_ok=True)
        rows = []
        try:
            with tempfile.TemporaryDirectory(dir=folder) as tmp:
                ready = invoke(job['hook'], job['prepare'], Path(tmp))
            error = None
        except (OSError, ValueError, subprocess.SubprocessError) as exc:
            error = str(exc)
        for req in job['requests']:
            state = req['state']
            row = dict(state=state, screenshotOk=False, observeMs=req['stateSpec'].get('observeMs'))
            data = dict(protocol=PROTOCOL, runId=req['runId'], end=end, state=state,
                        device=req['device'], channels=req['channels'], viewport=req['viewport'],
                        requestSha256=fingerprint(req))
            failure = data.copy()
            try:
                if error is not None:
                    raise ValueError('prepare: ' + error)
                with _staging(job, req, folder, failure) as staging:
                    observed = invoke(job['hook'], req, staging)
                    if observed.get('evidence') is not None and not isinstance(observed['evidence'], dict):
                        raise ValueError('Hook evidence 应为对象')
                    if _avd_recording(job, req) and not (observed.get('evidence') or {}).get('rawSha256'):
                        raise ValueError('缺少 AVD 原片摘要')
                    validate_timeline(req, observed.get('evidence'), job['hook'] == str(BUNDLED))
                    files = validate(req, staging, observed.get('evidence'))
                    data.update(files, status='OBSERVED', requestId=observed['requestId'],
                                preparation=ready.get('evidence'), evidence=observed.get('evidence'))
                    cs = req['stateSpec'].get('captureSpace') or (data.get('evidence') or {}).get('captureSpace')
                    if cs is not None:
                        cs = geometry.validate_space(cs)
                        if cs['preCropped'] or cs['rawViewport'] != list(map(int, req['viewport'].split('x'))):
                            raise ValueError('Hook 需要原屏视口')
                        data['captureSpace'] = cs
                        check_receipt_space(cs, data, {name: record['sha256'] for name, record in files.items()})
                    raw_sha = (observed.get('evidence') or {}).get('rawSha256')
                    if raw_sha:
                        raw = staging / (state + '.webm')
                        if raw.is_symlink() or sha256(raw) != raw_sha:
                            raise ValueError('原始录屏摘要不符')
                    receipt = staging / (state + '.capture.json')
                    C._atomic_dump(str(receipt), data)
                    derive = cs and cs['mode'] == 'app-content'
                    if derive:
                        from sync_app_content import sync_state
                        sync_state(staging, state, cs['contentBounds'], status_bar_px=cs['statusBarPx'])
                    _publish_capture(staging, folder, state, files, raw_sha, derive)
                row.update(screenshotOk=True, capture={'status': 'OBSERVED'})
            except (OSError, ValueError, KeyError, TypeError, SyntaxError, subprocess.SubprocessError) as exc:
                failures += 1
                data = dict(failure, status='FAILED', reason=str(exc))
                row.update(receiptError=str(exc), capture={'status': 'FAILED'})
                print(f'[{end}] {state}: {exc}', file=sys.stderr)
                C._atomic_dump(str(folder / (state + '.capture.json')), data)
            rows.append(row)
        C.merge_summary(str(folder / 'summary.json'), rows,
                        valid=lambda row: isinstance(row, dict) and row.get('state'))
    return 2 if failures else 0
