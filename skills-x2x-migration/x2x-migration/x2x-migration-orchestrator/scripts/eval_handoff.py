"""Export x2x-migration evidence into the cross-skill x2x.handoff/v1 contract for x2x-eval."""
from __future__ import annotations

import argparse
import json
import math
import os
from pathlib import Path
import re
import sys
import tempfile

import app_content
import geometry_contract as geo
import governance as gov
import handoff_rules as rules
import metric_plan as metrics
from migration_geometry import viewport_size

PROTOCOL = "x2x.handoff/v1"
VALID_BUCKETS = ("deterministic", "remote-controlled", "dynamic-external")


def _atomic_write_json(path: Path, obj) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    payload = (json.dumps(obj, ensure_ascii=False, indent=2, allow_nan=False) + "\n").encode("utf-8")
    fd, tmp = tempfile.mkstemp(prefix=f".{path.name}.", dir=str(path.parent))
    try:
        with os.fdopen(fd, "wb") as f:
            f.write(payload)
            f.flush()
            os.fsync(f.fileno())
        os.replace(tmp, path)
    except BaseException:
        try:
            os.unlink(tmp)
        except OSError:
            pass
        raise


def to_eval_capture_space(space, *, viewport=None, status_bar_px=None, pre_cropped=None):
    """Describe the artifact as supplied. A geometry-only input never asserts a crop."""
    if space is None:
        if viewport is None:
            return None
        size = viewport_size(viewport)
        space = dict(rawViewport=size, contentBounds=[0, 0, *size], mode="full-screen")
    gov.require(isinstance(space, dict), "invalid captureSpace")
    data = dict(space)
    for name, value in (("statusBarPx", status_bar_px), ("preCropped", pre_cropped)):
        if value is not None:
            gov.require(name not in data or gov.same(data[name], value), "conflicting " + name)
            data[name] = value
    return app_content.normalize_space(data)


_SIDES = ("source", "target")


def to_eval_timeline(spec, receipt=None, *, seconds=None, video_backend=None, vfr_observed_fps=None):
    """Project ordered actions with their identity, preserving the measured clock."""
    spec, receipt = ({} if spec is None else spec), ({} if receipt is None else receipt)
    gov.require(isinstance(spec, dict) and isinstance(receipt, dict), "invalid timeline inputs")
    actions, checks = spec.get("actions", []), spec.get("actionChecks", [])
    events = receipt.get("events", [])
    gov.require(isinstance(actions, list) and isinstance(checks, list) and all(isinstance(c, dict) for c in checks)
                and isinstance(events, list) and all(isinstance(e, dict) for e in events),
                "invalid action trajectory")
    observed = [e for e in events if "step" in e or e.get("kind") == "action"]
    if not actions and not observed:
        return None
    gov.require((not checks or len(checks) == len(actions))
                and (not events or not actions or len(observed) == len(actions)),
                "incomplete action evidence")
    gov.require(receipt.get("timeUnit", "ms") == "ms", "invalid receipt time unit")
    origin = receipt.get("clockOrigin", "execution-start" if events else "relative")
    gov.require(origin in ("video-start", "execution-start", "relative"), "invalid receipt clock")
    side = receipt.get("end", receipt.get("side"))
    gov.require(side is None or side in _SIDES, "invalid execution side")
    offset = receipt.get("videoStartMs", 0)
    gov.require(type(offset) is int and offset >= 0 and (origin != "video-start" or offset == 0),
                "invalid video origin")
    if "videoStartMs" in receipt and observed:
        origin = "video-start"
    if not observed:
        origin, offset = "relative", 0
    steps, last = [], 0
    for i in range(len(actions) or len(observed)):
        original = actions[i] if actions else None
        action = original if isinstance(original, dict) else {"type": original}
        check = checks[i] if checks else {}
        event = observed[i] if observed else {}
        key = check.get("id", action.get("stepId", i if actions else event.get("step")))
        gov.require((type(key) is int or isinstance(key, str) and key.strip())
                    and (not observed or gov.same(event.get("step"), key)), "mismatched action step")
        gov.require(("stepId" not in action or gov.same(action["stepId"], key))
                    and ("stepId" not in event or gov.same(event["stepId"], key))
                    and ("index" not in event or gov.same(event["index"], i)),
                    "conflicting action identity")
        gov.require(event.get("timeUnit", "ms") == action.get("timeUnit", "ms") == "ms",
                    "invalid step time unit")
        kind = action.get("type") or action.get("action") or action.get("kind") or event.get("kind")
        gov.require(kind != "action", "missing native action type")
        step = dict(index=i, stepId=str(key), action=kind)
        for name in ("target", "itemKey", "receiver", "args", "argsByEnd", "coordinateSpace", "unit",
                     "rotation", "logicalViewport"):
            if name in action:
                step[name] = action[name]
        if checks:
            step["receiverByEnd"] = {side: {k: check[side][k] for k in ("id", "itemKey") if k in check[side]}
                                     for side in _SIDES if isinstance(check.get(side), dict)}
        if "receiver" in event:
            step["receiver"] = event["receiver"]
        rules.check_receiver(step, side)
        if "actionSha256" in event and actions:
            gov.require(event["actionSha256"] == gov.digest(original), "wrong action digest")
        for name in ("actionSha256", "treeSha256"):
            if name in event:
                step[name] = event[name]
        timer = event if observed else action
        if observed:
            gov.require("atMs" in event, "missing action timestamp")
            gov.require(event.get("kind") in (None, "action", kind), "wrong observed action")
        for name in ("atMs", "startMs", "endMs"):
            if name in timer:
                gov.require(type(timer[name]) is int, "invalid action timestamp")
                step[name] = timer[name] - offset
                last = max(last, step[name])
        steps.append(step)

    estimated = seconds is None and "seconds" not in receipt
    if seconds is None:
        seconds = receipt.get("seconds", math.ceil((last+1500) / 1000))
    mode = "fixed-offset" if all("atMs" in step for step in steps) else "relative"
    out = dict(mode=mode, clockOrigin=origin, timeUnit="ms", seconds=seconds, steps=steps,
               durationBasis="estimated" if estimated else "declared")
    for name, value in (("videoBackend", video_backend), ("vfrObservedFps", vfr_observed_fps)):
        if value is not None or name in receipt:
            out[name] = value if value is not None else receipt[name]
    rules.check_timeline(out)
    return out


def _spaces(item):
    block = item.get("captureSpace")
    evidence = item.get("evidence", {})
    gov.require(isinstance(evidence, dict) and ("captureSpace" not in item or isinstance(block, dict)),
                "invalid captureSpace")
    split = block and "rawViewport" not in block and any(key in block for key in _SIDES)
    if split:
        gov.require(set(block) == set(_SIDES), "incomplete captureSpace")
    spaces = {}
    for side in _SIDES:
        value = block[side] if split else block
        data = evidence.get(side, {})
        gov.require(isinstance(data, dict), "invalid evidence")
        declared = to_eval_capture_space(value)
        nested = to_eval_capture_space(data.get("captureSpace"))
        if declared and nested:
            gov.require(gov.same(declared, nested), "conflicting captureSpace")
        if declared or nested:
            spaces[side] = declared or nested
    if spaces:
        gov.require(len(spaces) == 2 and spaces["source"]["mode"] == spaces["target"]["mode"],
                    "CAPTURE_SPACE_MISMATCH")
    return spaces


def _artifact_digests(item, ends, spaces, base, run_id):
    artifacts, claimed = item["artifacts"], item.get("digests", {})
    gov.require(isinstance(artifacts, dict) and set(artifacts) == set(_SIDES)
                and isinstance(claimed, dict) and claimed.keys() <= set(_SIDES), "invalid artifacts")
    digests, paths = {}, {side: {} for side in _SIDES}
    for side in _SIDES:
        files, declared = artifacts[side], claimed.get(side, {})
        gov.require(isinstance(files, dict) and "screenshot" in files and isinstance(declared, dict)
                    and ("afterDom" not in files or "after" in files)
                    and declared.keys() <= files.keys(), "invalid artifact channels")
        root = Path(gov.text(ends[side].get("root", f"ends/{side}"), "artifact root"))
        if base is not None:
            root = (base / root).resolve()
        cs = spaces.get(side)
        hashes = {}
        size = None
        for channel, rel in files.items():
            name = gov.text(rel, "artifact path")
            fp = rules.artifact_path(root if base is not None else None, name)
            if fp is not None:
                paths[side][channel] = fp
                if channel in ("screenshot", "after"):
                    measured = geo.verify_png(fp, cs)
                    gov.require(size is None or measured == size, "inconsistent screenshot dimensions")
                    size = measured
                actual = gov.sha(fp)
                gov.require(channel not in declared or actual == declared[channel], "stale artifact: " + name)
            else:
                actual = declared.get(channel)
                gov.require(rules.file_digest(actual),
                            "artifact requires base_dir or digest")
            if cs and channel in cs.get("captures", {}):
                gov.require(actual == cs["captures"][channel], "wrong capture digest")
            hashes[channel] = actual
        if "captureReceipt" in paths[side]:
            receipt = gov.strict_json(paths[side]["captureReceipt"].read_bytes())
            rules.check_receipt(receipt, item, side, run_id, hashes)
            geo.check_receipt_viewport(receipt, cs, size)
            for rec in (receipt, receipt.get("evidence") or {}):
                gov.require(isinstance(rec, dict), "invalid capture evidence")
                if "captureSpace" in rec:
                    native = to_eval_capture_space(rec["captureSpace"])
                    gov.require(cs and native and all(cs[key] == native[key] for key in (
                        "mode", "rawViewport", "contentBounds", "preCropped", "statusBarPx")),
                        "capture receipt space mismatch")
                    for channel, sha in native.get("captures", {}).items():
                        gov.require(channel not in hashes or hashes[channel] == sha, "wrong capture digest")
        digests[side] = hashes
    rules.independent_files(paths)
    return digests


def build_handoff(run_id: str, states: list, *, ends=None, metric_plan=None, producer: str = "x2x-migration", base_dir: str | Path | None = None) -> dict:
    """Assemble and validate an x2x.handoff/v1 manifest ready for x2x-eval."""
    if not isinstance(run_id, str) or not run_id.strip():
        raise ValueError("runId must be a non-empty string")
    if not isinstance(states, list) or not states:
        raise ValueError("states must be a non-empty list")

    ends_out = ends if ends is not None else {
        "source": {"root": "ends/source", "label": "Source"},
        "target": {"root": "ends/target", "label": "Target"},
    }
    gov.require(isinstance(ends_out, dict) and all(isinstance(ends_out.get(side), dict)
                                                 for side in _SIDES), "invalid handoff ends")
    base = Path(base_dir).resolve() if base_dir else None
    seen = set()
    normalized_states = []
    owners = {}

    for item in states:
        if not isinstance(item, dict) or not item.get("state"):
            raise ValueError("each state entry must be a dict with non-empty 'state'")
        st = gov.text(item["state"], "state")
        gov.require(re.fullmatch(r"[\w-][\w.:-]*(?:#after)?", st), "unsafe state")
        if st in seen:
            raise ValueError(f"duplicate state: {st}")
        seen.add(st)

        bucket = item.get("stateBucket", "deterministic")
        if bucket not in VALID_BUCKETS:
            raise ValueError(f"{st}: invalid stateBucket={bucket!r}")
        if bucket != "deterministic" and not rules.identity(item.get("bucketReason")):
            raise ValueError(f"{st}: stateBucket={bucket!r} requires non-empty bucketReason")

        for field in ("fixtureId", "unit", "kind", "behaviorClass"):
            gov.require(field not in item or rules.identity(item[field]), "invalid " + field)
        entry = {
            "state": st,
            "fixtureId": item.get("fixtureId") or st,
            "unit": item.get("unit") or ("page" if item.get("kind") == "page" else "component"),
            "kind": item.get("kind") or ("page" if item.get("unit") == "page" else "static"),
            "stateBucket": bucket,
        }
        if "pageChecks" in item:
            rules.check_page_rules(item)
            entry["pageChecks"] = item["pageChecks"]
        if "expectedAfterSha256" in item:
            gov.require(rules.file_digest(item["expectedAfterSha256"]), "invalid expectedAfterSha256")
            entry["expectedAfterSha256"] = item["expectedAfterSha256"]
        if item.get("bucketReason"):
            entry["bucketReason"] = str(item["bucketReason"])
        if item.get("behaviorClass"):
            entry["behaviorClass"] = str(item["behaviorClass"])

        if "executionBindings" in item:
            rules.check_execution_bindings(item, owners)
            entry["executionBindings"] = {k: dict(v) for k, v in item["executionBindings"].items()}
        spaces = _spaces(item)
        if spaces:
            entry["captureSpace"] = spaces
        if item.get("actionTimeline") is not None:
            rules.check_timeline(item["actionTimeline"])
            entry["actionTimeline"] = item["actionTimeline"]
        if "evidence" in item:
            entry["evidence"] = {side: dict(row, captureSpace=spaces[side])
                                 if side in spaces and "captureSpace" in row else row
                                 for side, row in item["evidence"].items()}
        if "artifacts" in item:
            entry["artifacts"] = item["artifacts"]
            entry["digests"] = _artifact_digests(item, ends_out, spaces, base, run_id.strip())
        else:
            gov.require("digests" not in item, "unbound artifact digests")
        normalized_states.append(entry)

    for entry in normalized_states:
        if entry["state"] + "#after" in seen:
            gov.require(not any("after" in channels for channels in entry.get("artifacts", {}).values()),
                        "duplicate after artifact")
    doc = {
        "protocol": PROTOCOL,
        "runId": run_id.strip(),
        "producer": producer,
        "ends": ends_out,
        "states": normalized_states,
    }
    if metric_plan is not None:
        doc["metricPlan"] = metric_plan
        doc["metricPlanSha256"] = metrics.digest(metrics.compile_plan(doc))
    return doc


def export_handoff(output_path: str | Path, run_id: str, states: list, *, ends=None, metric_plan=None, producer: str = "x2x-migration", base_dir: str | Path | None = None) -> dict:
    doc = build_handoff(run_id, states, ends=ends, metric_plan=metric_plan, producer=producer, base_dir=base_dir)
    _atomic_write_json(Path(output_path), doc)
    return doc


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description="Export x2x-migration state evidence to x2x.handoff/v1 for x2x-eval.")
    ap.add_argument("--input", required=True, help="JSON file containing runId, ends, and states")
    ap.add_argument("--out", required=True, help="Destination path for handoff.json")
    ap.add_argument("--base-dir", default=None, help="Optional base directory to compute artifact SHA-256 digests")
    args = ap.parse_args(argv)

    src = gov.strict_json(Path(args.input).read_text(encoding="utf-8"))
    if "metricPlan" in src and not isinstance(src["metricPlan"], dict):
        raise ValueError("invalid metricPlan")
    doc = export_handoff(
        args.out,
        src["runId"],
        src["states"],
        ends=src.get("ends"),
        metric_plan=src.get("metricPlan"),
        producer=src.get("producer", "x2x-migration"),
        base_dir=args.base_dir,
    )
    print(json.dumps({"ok": True, "protocol": doc["protocol"], "states": len(doc["states"]), "out": str(args.out)}, ensure_ascii=False))
    return 0


if __name__ == "__main__":
    sys.exit(main())
