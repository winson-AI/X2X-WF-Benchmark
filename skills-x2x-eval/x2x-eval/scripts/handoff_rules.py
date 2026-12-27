"""Portable cross-skill handoff invariants. No dependencies on either runtime."""
from bisect import bisect_right
import math
from pathlib import Path
import re
import unicodedata


def require(ok, message):
    if not ok:
        raise ValueError(message)


def identity(value):
    return isinstance(value, str) and bool(value.strip())


def check_page_rules(item):
    """Only verified paired page captures may opt into visual anchor checks."""
    if "pageChecks" not in item:
        return
    require(item.get("kind") == "page" and item.get("unit") == "page" and item.get("executionBindings")
            and not item["state"].endswith("#after"), "invalid bound page checks")
    page_anchors(item["pageChecks"])


def page_anchors(checks):
    def normalized(text):
        require(identity(text), "invalid anchor text")
        return " ".join(unicodedata.normalize("NFKC", text).casefold().split()).lstrip("•· ")

    require(isinstance(checks, dict) and checks and checks.keys() <= {"screenshot", "after"},
            "invalid page checks")
    for rule in checks.values():
        require(isinstance(rule, dict) and rule.keys() <= {"anchors", "exclude"}
                and isinstance(rule.get("anchors"), list) and isinstance(rule.get("exclude", []), list),
                "invalid page anchors")
        anchors = set(map(normalized, rule["anchors"]))
        require(len(anchors) >= 2 and all(len(s) >= 2 for s in anchors)
                and all(map(normalized, rule.get("exclude", []))), "two distinct visible anchors required")


def presentation_indices(pts_ms, duration_ms, observations_ms):
    """Map real sample instants to the displayed frame, including on variable-rate recordings."""
    def time(value):
        return (type(value) is int or type(value) is float and math.isfinite(value)) and value >= 0

    require(time(duration_ms) and isinstance(pts_ms, (list, tuple)) and pts_ms and all(map(time, pts_ms))
            and all(a < b for a, b in zip(pts_ms, pts_ms[1:])) and pts_ms[-1] < duration_ms,
            "invalid frame presentation clock")
    require(isinstance(observations_ms, (list, tuple)) and observations_ms
            and all(time(at) and pts_ms[0] <= at < duration_ms for at in observations_ms),
            "sample outside recorded time")
    return [bisect_right(pts_ms, at) - 1 for at in observations_ms]


def _shared_video_clock(receipt, evidence, trace, windows):
    """Join a video-relative trigger to exactly one observed window, not to a planned delay."""
    steps, frames = trace.get("steps"), trace.get("frames")
    require(all(isinstance(rows, list) and rows and all(isinstance(r, dict) for r in rows)
                for rows in (windows, steps, frames)) and len(windows) == len(steps) == len(frames) - 1,
            "incomplete presentation trace")
    for part in (receipt, trace, evidence, *steps, *frames, *windows):
        require(part.get("timeUnit", "ms") == "ms" and part.get("clockOrigin", "video-start") == "video-start"
                and part.get("triggered", True) is True, "unbound presentation clock")
    times = {}
    for i, (step, window) in enumerate(zip(steps, windows)):
        key = step.get("id")
        start, stop = window.get("startMs"), window.get("endMs")
        before, after = frames[i].get("at"), frames[i+1].get("at")
        command = step.get("command", {})
        require(isinstance(command, dict), "invalid video command")
        action = command.get("action", step.get("action"))
        if isinstance(action, dict):
            action = action.get("type") or action.get("action") or action.get("kind")
        require(identity(key) and key not in times and key == window.get("stepId") == step.get("stepId", key)
                and all(type(row.get("index", i)) is int and row.get("index", i) == i for row in (step, window))
                and (action is None or window.get("action") == action)
                and step.get("executed") is True and type(step.get("triggerAt")) is int
                and all(type(ms) is int for ms in (before, start, stop, after))
                and 0 <= before <= step["triggerAt"] == start < stop <= after, "unbound video trigger")
        times[key] = (start, after)
    return times


def check_presentations(receipt, hashes):
    """Cross-check shared clocks even when no still samples are requested."""
    evidence = receipt.get("evidence")
    if not isinstance(evidence, dict):
        return
    trace = receipt.get("actionEvidence")
    windows = evidence.get("videoTimeline")
    declared = "presentations" in evidence
    if not declared and (not trace or windows is None):
        return
    require(isinstance(trace, dict), "invalid presentation trace")
    if not declared and "video-start" not in (receipt.get("clockOrigin"), trace.get("clockOrigin")):
        return  # An execution-relative clock has no implicit mapping to the recording.
    require("video" in hashes, "presentation without video")
    times = _shared_video_clock(receipt, evidence, trace, windows)
    if not declared:
        return
    samples = evidence["presentations"]
    require(receipt.get("clockOrigin") == "video-start" and isinstance(samples, list) and samples
            and all(isinstance(sample, dict) for sample in samples), "unbound presentation clock")
    ids = set()
    last = -1
    for sample in samples:
        key, step, at = sample.get("id"), sample.get("stepId"), sample.get("atMs")
        require(identity(key) and key not in ids and identity(step) and step in times and type(at) is int
                and last < at and times[step][0] <= at <= times[step][1]
                and file_digest(sample.get("rgbaSha256")) and sample.get("videoSha256") == hashes["video"],
                "invalid video sample")
        ids.add(key)
        last = at


def file_digest(value):
    return isinstance(value, str) and bool(re.fullmatch('[0-9a-f]{64}', value))


def artifact_path(root, name):
    """Artifact names must be canonical relative paths inside their end root."""
    require(identity(name), 'missing artifact path')
    relative = Path(name)
    require(relative.parts and not relative.is_absolute() and '..' not in relative.parts
            and relative.as_posix() == name, 'unsafe artifact path')
    if root is None:
        return
    path = root / relative
    try:
        require(path.resolve() == path, 'redirected artifact: ' + name)
    except RuntimeError as exc:
        raise ValueError('invalid artifact path') from exc
    require(path.is_file() and path.stat().st_size, 'missing artifact: ' + name)
    return path


def independent_files(paths):
    """Equal bytes are valid. A single physical file cannot attest both ends."""
    used = {}
    for side, channels in paths.items():
        for channel, path in channels.items():
            stat = path.stat()
            key = stat.st_dev, stat.st_ino
            if key in used and used[key] != side:
                raise ValueError(f'{channel} reused across source and target')
            used[key] = side


def _matches(actual, declared):
    if isinstance(actual, str):
        actual = {'id': actual}
    return (isinstance(actual, dict) and isinstance(declared, dict)
            and identity(actual.get('id')) and actual['id'] == declared.get('id')
            and ('itemKey' not in declared or actual.get('itemKey') == declared['itemKey']))


def check_receiver(step, side=None):
    receivers = step.get('receiverByEnd')
    if receivers is None:
        return
    require(isinstance(receivers, dict) and receivers.keys() <= {'source', 'target'}
            and all(isinstance(r, dict) and identity(r.get('id')) for r in receivers.values()),
            'invalid receiverByEnd')
    if 'target' in step and 'source' in receivers:
        require(step['target'] == receivers['source']['id'], 'wrong source receiver')
    if 'receiver' in step and receivers:
        choices = [receivers.get(side)] if side else receivers.values()
        require(any(_matches(step['receiver'], r) for r in choices), 'wrong observed receiver')


def check_timeline(timeline):
    """Validate ordered events without manufacturing observations. Return tail ms."""
    require(isinstance(timeline, dict) and timeline.get('timeUnit', 'ms') == 'ms'
            and timeline.get('clockOrigin', 'video-start') in ('relative', 'video-start', 'execution-start')
            and timeline.get('durationBasis', 'declared') in ('estimated', 'declared')
            and timeline.get('mode', 'fixed-offset') in ('fixed-offset', 'relative'),
            'invalid actionTimeline clock')
    seconds, steps = timeline.get('seconds'), timeline.get('steps')
    require(type(seconds) is int and 1 <= seconds <= 180 and isinstance(steps, list) and steps,
            'invalid actionTimeline duration or steps')
    if 'vfrObservedFps' in timeline:
        fps = timeline['vfrObservedFps']
        require(type(fps) in (int, float) and 0 < fps < math.inf, 'invalid VFR sample')
    seen, end = set(), 0
    for i, step in enumerate(steps):
        require(isinstance(step, dict) and type(step.get('index', i)) is int and step.get('index', i) == i,
                'invalid action index')
        require(identity(step.get('action')) and step['action'] != 'action', 'missing native action type')
        key = step.get('stepId', str(i))
        require(identity(key) and key not in seen, 'missing or duplicate stepId')
        seen.add(key)
        require(step.get('timeUnit', 'ms') == 'ms'
                and step.get('clockOrigin', timeline.get('clockOrigin', 'video-start'))
                == timeline.get('clockOrigin', 'video-start'), 'conflicting step clock')
        for field in ('actionSha256', 'treeSha256'):
            require(field not in step or file_digest(step[field]), 'invalid ' + field)
        check_receiver(step)
        at = step.get('atMs')
        if 'atMs' in step or timeline.get('mode', 'fixed-offset') == 'fixed-offset':
            require(type(at) is int and end <= at < seconds * 1000, 'invalid action time')
        if 'startMs' in step or 'endMs' in step:
            start, stop = step.get('startMs'), step.get('endMs')
            require(type(start) is int and type(stop) is int and end <= start < stop <= seconds * 1000
                    and (at is None or at <= start), 'invalid action window')
            end = stop
        elif at is not None:
            end = at
    return seconds * 1000 - end


_EXECUTION_FIELDS = {'runId', 'verificationId', 'caseId', 'inputSha256', 'buildSha256'}


def check_execution_bindings(item, owners):
    """Bind native runs to their own side. Several states may come from one run."""
    if 'executionBindings' not in item:
        return
    bindings = item['executionBindings']
    require(isinstance(bindings, dict) and bindings.keys() == {'source', 'target'},
            'incomplete execution bindings')
    for side, binding in bindings.items():
        require(isinstance(binding, dict) and binding.keys() <= _EXECUTION_FIELDS
                and identity(binding.get('runId')), 'invalid execution binding')
        for key, value in binding.items():
            require(file_digest(value) if key.endswith('Sha256') else identity(value) and value.strip() == value,
                    'invalid execution ' + key)
        require(owners.setdefault(binding['runId'], side) == side, 'execution run reused across sides')
        require(isinstance(item.get('artifacts'), dict), 'bound execution needs artifacts')
        files = item['artifacts'].get(side)
        require(isinstance(files, dict) and 'captureReceipt' in files, 'bound execution needs capture receipt')
    for key in ('caseId', 'inputSha256'):
        if key in bindings['source'] and key in bindings['target']:
            require(bindings['source'][key] == bindings['target'][key], 'different execution ' + key)


def _execution_records(receipt):
    """Inspect identity fields only on execution records, never inside business data."""
    for field, collections in (('actionEvidence', ('steps', 'frames')), ('evidence', ('videoTimeline',))):
        if field not in receipt:
            continue
        section = receipt[field]
        require(isinstance(section, dict), 'invalid ' + field)
        yield section
        for key in collections:
            rows = section.get(key, [])
            require(isinstance(rows, list), 'invalid ' + key)
            for row in rows:
                require(isinstance(row, dict), 'invalid execution record')
                yield row
                command = row.get('command')
                if isinstance(command, dict):
                    yield command
                    if isinstance(command.get('action'), dict):
                        yield command['action']


def receipt_identity(receipt, state, side):
    """Require both identities, accepting either spelling but never conflicting aliases."""
    return (receipt.get('state', receipt.get('stateId')) == state == receipt.get('stateId', state)
            and receipt.get('side', receipt.get('end')) == side == receipt.get('end', side))


def check_bound_receipt(receipt, state, side, binding):
    """A batch ID identifies the handoff. Native receipts keep their original run IDs."""
    require(receipt_identity(receipt, state, side), 'missing or conflicting execution side or state')
    for key, value in binding.items():
        require(receipt.get(key) == value, 'capture receipt ' + key + ' mismatch')
    expected = {key: receipt[key] for key in _EXECUTION_FIELDS if key in receipt}
    expected.update(state=state, stateId=state, side=side, end=side)
    for record in _execution_records(receipt):
        for key, value in expected.items():
            require(record.get(key, value) == value, 'nested execution ' + key + ' mismatch')


def check_receipt(receipt, item, side, run_id, hashes):
    """Validate any claims the producer made, including native execution receipts."""
    require(isinstance(receipt, dict), 'invalid capture receipt')
    state = item['state']
    check_presentations(receipt, hashes)
    if 'executionBindings' in item:
        binding = item['executionBindings'][side]
        check_bound_receipt(receipt, state, side, binding)
        run_id = binding['runId']
    expected = {'state': state, 'stateId': state, 'fixtureId': item.get('fixtureId', state),
                'end': side, 'side': side, 'runId': run_id, 'status': 'OBSERVED'}
    for key, value in expected.items():
        require(receipt.get(key, value) == value, f'capture receipt {key} mismatch')
    channels = receipt.get('channels', {})
    require(isinstance(channels, (list, dict)) and all(identity(key) for key in channels),
            'invalid capture receipt channels')
    for key in channels:
        if key in ('screenshot', 'after', 'dom', 'afterDom', 'video'):
            require(key in hashes, f'missing declared channel: {key}')
    captures = receipt.get('captures', {})
    require(isinstance(captures, dict), 'invalid capture receipt digests')
    for channel, sha in hashes.items():
        require(channel not in captures or captures[channel] == sha, f'{channel} capture digest mismatch')
        for rows in (receipt, channels):
            row = rows.get(channel) if isinstance(rows, dict) else None
            if isinstance(row, dict):
                require(row.get('sha256', sha) == sha, f'capture receipt {channel} sha256 mismatch')
                require(row.get('status', 'OBSERVED') == 'OBSERVED', f'{channel} was not observed')
