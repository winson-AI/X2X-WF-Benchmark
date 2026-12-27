"""Check a single execution's raw effects, arrivals and optional capture receipts."""
from collections import Counter
import json
import math
import re

from governance import digest


_BINDING = ("verificationId", "side", "caseId", "inputSha256", "buildSha256")


class _Invalid(ValueError):
    def __init__(self, field, reason):
        self.issue = {"field": field, "reason": reason}
        super().__init__(f"{field}: {reason}")


def _need(ok, field, reason):
    if not ok:
        raise _Invalid(field, reason)


def _record(value, path, required, optional=()):
    _need(isinstance(value, dict), path, "expected object")
    for name in required:
        _need(name in value, f"{path}.{name}", "missing field")
    _need(not value.keys() - set(required) - set(optional), path, "unexpected field")


def _text(value):
    return isinstance(value, str) and bool(value.strip())


def _time(value):
    return type(value) is int or (type(value) is float and math.isfinite(value))


def timestamp(value):
    return _time(value) and value >= 0


def within_interval(window, start, end):
    """Both the trigger and every recorder must belong to this measured interval."""
    trigger = window["triggerAt"]
    return (timestamp(start) and timestamp(end) and timestamp(trigger) and bool(window["channels"])
            and all(timestamp(c["start"]) and timestamp(c["end"])
                    and start <= c["start"] <= trigger < c["end"] <= end
                    for c in window["channels"].values()))


def _sha(value):
    return isinstance(value, str) and re.fullmatch("[0-9a-f]{64}", value)


def _json_value(value):
    if isinstance(value, dict):
        return all(_text(k) and _json_value(v) for k, v in value.items())
    if isinstance(value, list):
        return all(_json_value(v) for v in value)
    return value is None or isinstance(value, (bool, str)) or _time(value)


def _same(left, right):
    # Python equality treats booleans as numbers.
    return json.dumps(left, sort_keys=True) == json.dumps(right, sort_keys=True)


def _effect(row, path, channels, extra=()):
    _record(row, path, ("channel", "payload", *extra))
    _need(_text(row["channel"]) and row["channel"] in channels, path + ".channel",
          "channel has no recorder")
    payload = row["payload"]
    _need(isinstance(payload, dict) and payload and _json_value(payload),
          path + ".payload", "expected nonempty event object")


def _route(row, path, extra=()):
    _record(row, path, ("target", "params", "anchors", *extra))
    _need(_text(row["target"]), path + ".target", "missing destination")
    _need(isinstance(row["params"], dict) and _json_value(row["params"]),
          path + ".params", "expected parameter object")
    anchors = row["anchors"]
    _need(isinstance(anchors, list) and anchors and all(map(_text, anchors))
          and len(set(anchors)) == len(anchors), path + ".anchors", "expected unique anchors")


def _expectations(expectations):
    channels = expectations["channels"]
    _need(isinstance(channels, dict) and channels and all(
        _text(k) and type(n) is int and n >= 0 for k, n in channels.items()
    ), "channels", "expected channel names and nonnegative counts")
    effects = expectations["effects"]
    _need(isinstance(effects, list), "effects", "expected ordered effects")
    for i, effect in enumerate(effects):
        _effect(effect, f"effects[{i}]", channels)
    counts = Counter(e["channel"] for e in effects)
    _need(all(counts[k] == n for k, n in channels.items()), "effects", "channel counts disagree")
    routes = expectations.get("navigation", [])
    _need(isinstance(routes, list), "navigation", "expected ordered destinations")
    for i, route in enumerate(routes):
        _route(route, f"navigation[{i}]")


def validate(expectations):
    """Freeze either one trigger or a sequence of distinct named triggers."""
    if isinstance(expectations, dict) and "windows" in expectations:
        _record(expectations, "behaviorEvidence", ("windows",), ("capture",))
        windows = expectations["windows"]
        _need(isinstance(windows, list) and windows, "windows", "empty observation sequence")
        names = set()
        for i, window in enumerate(windows):
            path = f"windows[{i}]"
            _record(window, path, ("stepId", "channels", "effects"), ("navigation",))
            name = window["stepId"]
            _need(_text(name) and name == name.strip() and name not in names,
                  path + ".stepId", "invalid or duplicate step")
            names.add(name)
            _expectations(window)
    else:
        _record(expectations, "behaviorEvidence", ("channels", "effects"), ("navigation", "capture"))
        _expectations(expectations)
    _need(type(expectations.get("capture", False)) is bool, "capture", "expected boolean")


def request(rule):
    """Expose probe names and switches only, including the union for capability checks."""
    windows = rule.get("windows", [rule])
    result = dict(channels=sorted({k for w in windows for k in w.get("channels", {})}),
                  navigation=any("navigation" in w for w in windows), capture=rule.get("capture", False))
    if "windows" in rule:
        result["windows"] = [dict(stepId=w["stepId"], channels=sorted(w["channels"]),
                                  navigation="navigation" in w) for w in windows]
    return result


def fingerprint(actual):
    """Keep ordered effects and arrivals per trigger, independent of execution IDs or timing."""
    def projection(window):
        effects = [dict(channel=e["channel"], payload=e["payload"]) for e in window["events"]]
        arrivals = [{k: a[k] for k in ("target", "params", "anchors")} for a in window.get("navigation", [])]
        return dict(effects=effects, navigation=arrivals) if arrivals else effects
    windows = actual.get("windows", [actual])
    return projection(windows[0]) if len(windows) == 1 else [projection(w) for w in windows]


def _identity(record, actual, path):
    for name in ("runId", "triggerId"):
        _need(record[name] == actual[name], f"{path}.{name}", "different execution or trigger")


def _claim(row, path, used):
    value = row["eventId"]
    _need(_text(value) and value == value.strip() and not value.startswith(("TODO", "{{")),
          path + ".eventId", "missing event identity")
    marker = digest(["eventId", value])
    _need(marker not in used, path + ".eventId", "reused event")
    used.add(marker)


def _events(expected, actual, issues, used=None):
    trigger = actual["triggerAt"]
    _need(timestamp(trigger), "triggerAt", "invalid trigger time")
    windows = actual["channels"]
    _need(isinstance(windows, dict) and all(map(_text, windows)), "channels", "invalid recorders")
    for name in expected["channels"]:
        _need(name in windows, f"channels.{name}", "missing recorder")
    for name, window in windows.items():
        path = f"channels.{name}"
        _record(window, path, ("enabled", "source", "start", "end"))
        _need(window["enabled"] is True and _text(window["source"]), path, "inactive recorder")
        start, end = window["start"], window["end"]
        _need(_time(start) and _time(end) and 0 <= start <= trigger < end,
              path, "observation window does not cover trigger")

    rows = actual["events"]
    _need(isinstance(rows, list), "events", "expected raw events")
    previous = trigger
    for i, row in enumerate(rows):
        path = f"events[{i}]"
        fields = ("at", "runId", "triggerId")
        _effect(row, path, windows, fields if used is None else (*fields, "eventId"))
        if used is not None:
            _claim(row, path, used)
        _identity(row, actual, path)
        at = row["at"]
        _need(_time(at) and previous <= at <= windows[row["channel"]]["end"],
              path + ".at", "event outside window or out of time order")
        previous = at
        if i < len(expected["effects"]):
            for key in ("channel", "payload"):
                if not _same(row[key], expected["effects"][i][key]):
                    issues.append(dict(field=f"{path}.{key}", reason="ordered effect mismatch"))
    counts = Counter(row["channel"] for row in rows)
    for name in windows:
        if counts[name] != expected["channels"].get(name, 0):
            issues.append(dict(field=f"channels.{name}", reason="event count mismatch"))


def _arrivals(expected, actual, issues, used=None, end=None):
    routes = expected.get("navigation", [])
    observed = actual.get("navigation", [])
    _need("navigation" not in expected or "navigation" in actual, "navigation", "missing arrivals")
    _need(isinstance(observed, list), "navigation", "expected actual arrivals")
    if len(routes) != len(observed):
        issues.append(dict(field="navigation", reason="arrival count mismatch"))
    previous = actual["triggerAt"]
    for i, row in enumerate(observed):
        path = f"navigation[{i}]"
        fields = ("runId", "triggerId", "seq")
        _route(row, path, fields if used is None else (*fields, "eventId", "at"))
        if used is not None:
            _claim(row, path, used)
            _need(_time(row["at"]) and previous <= row["at"] <= end,
                  path + ".at", "arrival outside window or out of time order")
            previous = row["at"]
        _identity(row, actual, path)
        _need(type(row["seq"]) is int and row["seq"] == i + 1,
              path + ".seq", "invalid arrival sequence")
        if i < len(routes):
            for key in ("target", "params", "anchors"):
                if not _same(row[key], routes[i][key]):
                    issues.append(dict(field=f"{path}.{key}", reason="destination mismatch"))


def _capture(actual, context):
    capture = actual.get("capture")
    _record(capture, "capture", ("captureId", "media", "events"))
    _need(_text(capture["captureId"]), "capture.captureId", "missing capture identity")
    media = context.get("media")
    _need(isinstance(media, dict) and {"screenshot", "tree"} <= media.keys()
          and all(_text(k) and _sha(v) for k, v in media.items())
          and capture["media"] == media, "capture.media", "missing or mismatched media digests")
    stages = ("loaded", "consumed", "ready", "snapshot")
    events = capture["events"]
    _need(isinstance(events, list) and len(events) == len(stages),
          "capture.events", "incomplete capture sequence")
    binding = {k: actual[k] for k in ("verificationId", "runId", "inputSha256", "buildSha256")}
    for i, stage in enumerate(stages):
        _need(events[i] == dict(binding, captureId=capture["captureId"], event=stage),
              f"capture.events[{i}]", f"missing or unrelated {stage} record")


def _sequence(expected, actual, issues, used):
    rows = actual["windows"]
    _need(isinstance(rows, list) and len(rows) == len(expected), "windows", "incomplete sequence")
    previous, triggers = 0, set()
    for i, (rule, row) in enumerate(zip(expected, rows)):
        step = rule["stepId"]
        mismatches = []
        try:
            _record(row, "record", ("stepId", "triggerId", "triggerAt", "channels", "events"),
                    ("navigation",))
            _need(row["stepId"] == step, "stepId", "unexpected step")
            trigger = row["triggerId"]
            _need(_text(trigger) and trigger == trigger.strip() and trigger not in triggers,
                  "triggerId", "invalid or repeated trigger")
            triggers.add(trigger)
            window = dict(row, runId=actual["runId"])
            _events(rule, window, mismatches, used)
            intervals = row["channels"].values()
            _need(all(c["start"] >= previous for c in intervals), "channels", "overlapping windows")
            previous = max(c["end"] for c in intervals)
            # Ambient probes cannot extend the frozen step's arrival interval.
            end = max(row["channels"][name]["end"] for name in rule["channels"])
            _arrivals(rule, window, mismatches, used, end)
        except _Invalid as error:
            error.issue.update(step=step, field=f"windows[{i}]." + error.issue["field"])
            raise
        issues.extend(dict(issue, step=step, field=f"windows[{i}]." + issue["field"])
                      for issue in mismatches)


def verify(expectations, actual, context, *, used=None):
    """Return measured differences only after checking evidence completeness and identity."""
    issues = []
    try:
        validate(expectations)
        _record(context, "context", _BINDING, ("media",))
        if "windows" in expectations:
            _record(actual, "actual", (*_BINDING, "runId", "windows"), ("capture",))
        else:
            _record(actual, "actual", (*_BINDING, "runId", "triggerId", "triggerAt", "channels", "events"),
                    ("navigation", "capture"))
        _need(context["side"] in ("source", "target"), "side", "unknown side")
        for name in _BINDING:
            valid = _sha(context[name]) if name.endswith("Sha256") else _text(context[name])
            _need(valid and context[name] == actual[name], name, "missing or mismatched binding")
        _need(_text(actual["runId"]), "runId", "missing execution identity")
        if "windows" in expectations:
            _sequence(expectations["windows"], actual, issues, used if used is not None else set())
        else:
            _need(_text(actual["triggerId"]), "triggerId", "missing trigger identity")
            _events(expectations, actual, issues)
            _arrivals(expectations, actual, issues)
        if expectations.get("capture") or "capture" in actual:
            _capture(actual, context)
    except _Invalid as error:
        return dict(status="BLOCKED", issues=[error.issue])
    return dict(status="FAIL" if issues else "PASS", issues=issues)
