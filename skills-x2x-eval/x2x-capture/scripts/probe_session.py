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
