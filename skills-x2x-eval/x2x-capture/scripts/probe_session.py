"""Host adapter helpers for isolated source overlays and callback event normalization."""
from contextlib import contextmanager
import hashlib
import json
from pathlib import Path
import tempfile


def _digest(obj):
    return hashlib.sha256(json.dumps(obj, ensure_ascii=False, allow_nan=False, sort_keys=True,
                                     separators=(",", ":")).encode()).hexdigest()


@contextmanager
def overlay(root, sites):
    """Stage only declared source files. The host selects its platform's build overlay mechanism."""
    root = Path(root).resolve()
    with tempfile.TemporaryDirectory(prefix="probe-") as folder:
        stage = Path(folder)
        for site in sites:
            name = Path(site["file"])
            if name.is_absolute() or ".." in name.parts or (root/name).resolve() != root/name:
                raise ValueError("invalid probe path")
            data = (root/name).read_bytes()
            if hashlib.sha256(data).hexdigest() != site["sha256"]:
                raise ValueError("changed source before probe")
            out = stage/name
            out.parent.mkdir(parents=True, exist_ok=True)
            out.write_bytes(data)
        yield stage


def receipt(context, run, control_build, control_result, result, calibration, events):
    """Keep raw data at the host. Transmit only origins, timestamps, causal IDs and outcome hashes."""
    proof = dict(context, runId=run, controlBuild=control_build, probeBuild=context["buildSha256"],
                 controlOutcome=_digest(control_result), probeOutcome=_digest(result),
                 overheadMs=calibration, events={}, unit="ms", clock="monotonic")
    timing = dict(context, runId=run, steps={}, unit="ms", clock="monotonic")
    if not events or proof["probeOutcome"] != proof["controlOutcome"]:
        raise ValueError("probe changed outcome or no events")
    for step, chain in events.items():
        if len(chain) < 2:
            raise ValueError("incomplete internal events")
        proof["events"][step] = [{k:e[k] for k in ("id", "parent", "site", "atMs")} for e in chain]
        timing["steps"][step] = dict(triggerId=chain[0]["parent"], receivedAt=chain[0]["atMs"],
                                     businessCompletedAt=chain[-1]["atMs"])
    return dict(applicationTrace=proof, timingEvidence=timing, runId=run)


def series(policy, records):
    """Keep warmups and every measured trace. First measured run owns the outer receipt."""
    from copy import deepcopy
    first = policy["warmup"]
    if type(first) is not int or not 0 <= first <= 16 or type(policy["count"]) is not int or not (
            2 <= policy["count"] <= 128 and len(records) == first + policy["count"]):
        raise ValueError("incomplete application sample series")
    result = deepcopy(records[first])
    extra = []
    seen = set()
    for i, record in enumerate(records):
        trace, timing = record["applicationTrace"], record["timingEvidence"]
        if trace["runId"] in seen or trace["runId"] != record["runId"] or "samples" in trace or any(
                trace[k] != timing[k] for k in ("side","buildSha256","runId","verificationId","inputSha256",
                                               "caseId","clock","unit")) or trace["mode"] != policy["mode"]:
            raise ValueError("duplicate or mismatched application sample")
        seen.add(trace["runId"])
        if i != first:
            extra.append(dict(trace=deepcopy(trace), timing=deepcopy(timing["steps"]), ordinal=i))
    result["applicationTrace"]["samples"] = extra
    return result


def intervene(task, switch, capture):
    """Only an approved host adapter can switch one factor on an isolated build."""
    from copy import deepcopy
    if task.get("side") != "source" or task.get("phases") != ["on", "off", "on"]:
        raise ValueError("expected a reversible source control")
    result = deepcopy(task)
    identity = _digest(task)
    factor = task["intervention"]
    runs = []
    seen = {task.get("baseRun")}
    try:
        for phase in result.pop("phases"):
            if switch(factor, phase) != phase:
                raise ValueError("control switch not acknowledged")
            run = capture(deepcopy(task), phase)
            if run["phase"] != phase or run["binding"] != identity or _digest(task) != identity:
                raise ValueError("unexpected control run")
            if not run.get("runId") or run["runId"] in seen:
                raise ValueError("reused control run")
            seen.add(run["runId"])
            runs.append(deepcopy(run))
    finally:
        if switch(factor, "on") != "on":
            raise ValueError("control restoration unconfirmed")
    return dict(result, runs=runs, restored=True)
