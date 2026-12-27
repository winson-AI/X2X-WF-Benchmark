"""双端共用的运行边界。宿主负责平台动作，编排器核对实际探测、初态和释放记录。"""
from contextlib import contextmanager
import uuid

import behavior_evidence
import case_quality
import governance as gov
from governance import require, text


class Unavailable(ValueError):
    pass


def validate(spec):
    if "runtimeSession" not in spec:
        return
    rule = spec["runtimeSession"]
    require(isinstance(rule, dict) and rule.keys() == {"entry", "initialState", "capabilities"}
            and isinstance(rule["entry"], dict) and rule["entry"].keys() == {"source", "target"},
            "runtimeSession needs both entries, initialState and capabilities")
    for name in [*rule["entry"].values(), rule["initialState"]]:
        text(name, "runtime state or entry")
    caps = rule["capabilities"]
    require(isinstance(caps, list) and all(text(c, "probe name") for c in caps)
            and len(set(caps)) == len(caps), "invalid runtime capabilities")
    require(isinstance(spec.get("actions", []), list), "invalid session actions")


def request(spec, side, channels):
    rule = spec["runtimeSession"]
    caps = set(rule["capabilities"]) | set(channels) | {"launch", "reset"}
    business = behavior_evidence.request(spec.get("behaviorEvidence", {}))
    caps.update(business["channels"])
    if business["navigation"]:
        caps.add("navigation")
    if spec.get("actions"):
        caps.add("dispatch")
    checks = spec.get("actionChecks", [])
    steps = [s["id"] for s in checks] or [f"step-{i+1}" for i in range(len(spec.get("actions", [])))]
    return dict(entry=rule["entry"][side] if side else rule["entry"], initialState=rule["initialState"],
                capabilities=sorted(caps), checkpoints=steps, actionTrace=bool(checks),
                bindDispatch=bool(steps and not checks and "behaviorEvidence" in spec))


def _check(receipt, binding, operation):
    require(isinstance(receipt, dict) and receipt.get("operation") == operation and
            all(receipt.get(k) == v for k, v in binding.items()), "mixed session " + operation)
    case_quality.completed(receipt)
    require(receipt.get("ok") is True and case_quality.evidence_text(receipt.get("evidence"), "session evidence")
            and type(receipt.get("at")) is int and receipt["at"] >= 0, "incomplete session " + operation)


def _ready(opened, binding, rule):
    _check(opened, binding, "open")
    text(opened.get("environment"), "runtime environment")
    probes = opened.get("probes")
    require(isinstance(probes, dict), "missing runtime probes")
    for cap in rule["capabilities"]:
        if cap not in probes or not isinstance(probes[cap], str) or not probes[cap].strip():
            raise Unavailable("unverified runtime capability: " + cap)
        case_quality.evidence_text(probes[cap], "measured capability")
    require(opened.get("deployedSha256") == binding["buildSha256"]
            and opened.get("loadedSha256") == binding["inputSha256"]
            and opened.get("activeEntry") == rule["entry"]
            and opened.get("observedState") == rule["initialState"], "unexpected runtime baseline")


def _closed(stop, binding, rule):
    _check(stop, binding, "close")
    require(stop.get("restoredState") == rule["initialState"] and stop.get("released") is True,
            "runtime cleanup incomplete")


def _within_session(row, start, end):
    """Clocks in standalone business receipts must also belong to this execution."""
    behavior = row.get("behaviorEvidence")
    if not behavior:
        return
    for window in behavior.get("windows", [behavior]):
        require(behavior_evidence.within_interval(window, start, end), "recorder outside runtime session")


def _check_dispatch(window, steps):
    """A standalone trigger must identify one actual dispatch, without borrowing another step."""
    stamps = [step["at"] for step in steps]
    require(window["triggerAt"] in stamps, "business trigger differs from runtime dispatch")
    index = stamps.index(window["triggerAt"])
    for probe in window["channels"].values():
        require((not index or stamps[index - 1] < probe["start"])
                and (index + 1 == len(stamps) or probe["end"] < stamps[index + 1]),
                "business recorder overlaps another runtime dispatch")
    return steps[index]["stepId"]


def verify(session, binding, rule, row):
    """All timestamps share the same session clock, in milliseconds."""
    start, stop = session["open"], session["close"]
    require(all(row.get(k, v) == v for k, v in binding.items()), "mixed session observation")
    _ready(start, binding, rule)
    _closed(stop, binding, rule)
    capture = row["captureSession"]
    _check(capture, binding, "capture")
    require(start["at"] <= capture["at"] <= stop["at"], "capture outside runtime session")
    _within_session(row, start["at"], capture["at"])
    trace = row.get("actionEvidence", {})
    frames = trace.get("frames", [])
    dispatch = None
    if rule["actionTrace"]:
        require([s["id"] for s in trace["steps"]] == rule["checkpoints"]
                and len(frames) == len(rule["checkpoints"]) + 1, "missing session checkpoints")
        stamps = [f.get("at") for f in frames]
        require(all(type(t) in (float, int) and start["at"] <= t <= capture["at"] for t in stamps)
                and all(a < b for a, b in zip(stamps, stamps[1:])), "invalid checkpoint times")
    elif rule["checkpoints"]:
        steps = capture["steps"]
        require([s["stepId"] for s in steps] == rule["checkpoints"]
                and len(steps) == len(row["actions"]), "missing runtime dispatch")
        previous = start["at"]
        for step, command in zip(steps, row["actions"]):
            case_quality.completed(step)
            require(step.get("executed") is True and step["actionSha256"] == gov.digest(command)
                    and type(step["at"]) is int and previous <= step["at"] <= capture["at"]
                    and case_quality.evidence_text(step["evidence"], "step evidence"), "unverified runtime dispatch")
            previous = step["at"] + 1
        if rule.get("bindDispatch"):
            dispatch = _check_dispatch(row["behaviorEvidence"], steps)
    require(capture.get("observationsSha256") == gov.digest(row.get("observations", {}))
            and capture.get("framesSha256") == gov.digest(frames), "capture differs from session receipt")
    return dispatch


@contextmanager
def managed(hook, folder, side, args):
    """Attempt release even after a partial launch, timeout or rejected observation."""
    rule = args.get("collection", {}).get("runtimeSession")
    if rule is None:
        yield None
        return
    binding = dict(args["evidenceContext"], runId=uuid.uuid4().hex)
    args["collection"]["runtimeSession"] = dict(rule, runId=binding["runId"])

    def call(operation):
        adapter = {k: args[k] for k in ("executionAdapter",) if k in args}
        return hook(side + ".session", folder / operation, operation=operation,
                    session=binding, runtimeSession=rule, input=args["case"]["input"], **adapter)
    records = {}
    try:
        records["open"] = call("open")
        _ready(records["open"], binding, rule)
        yield records
    finally:
        records["close"] = call("close")
        _closed(records["close"], binding, rule)
