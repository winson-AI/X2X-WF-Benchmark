"""Read-only preflight for repeated source screenshots. Never authorize reuse or acceptance."""
import argparse
import json
from itertools import combinations
from pathlib import Path

import app_content
import build_groups
import governance as gov


def _sample(root, case, row, builds, runs, media):
    gov.require(row["side"] == "source" and row["caseId"] == case and row["stable"] is True,
                "unstable or mismatched source")
    run = gov.text(row["runId"], "runId")
    gov.require(run not in runs, "repeated runId")
    runs.add(run)
    builds.check(row["build"])
    stamp = row["build"]["sha256"]
    inputs = gov.digest(row["consumedInput"])
    gov.require(row["inputSha256"] == inputs and row["buildSha256"] == stamp,
                "input or build digest mismatch")
    receipt = gov.read(gov.artifact(root, row["executionReceipt"]))
    for key in ("side", "caseId", "verificationId", "runId", "inputSha256", "buildSha256"):
        gov.require(gov.text(row[key], key) == receipt[key], "execution mismatch: " + key)
    device = gov.text(receipt.get("device"), "device")
    gov.require(receipt.get("installedSha256") == stamp, "installed build mismatch")
    space = None
    if "captureSpace" in row:
        space = app_content.normalize_space(row["captureSpace"])
        gov.require(space.get("source") == "runtime-window" and space.get("stable") is True
                    and not space["preCropped"] and space["contentViewport"] == row["viewport"],
                    "unverified source geometry")
    raw, basis = {}, {}
    for channel in ("screenshot", "after"):
        if channel == "after" and channel not in row:
            continue
        ref = row[channel]
        path = gov.artifact(root, ref)
        gov.require(path not in media, "repeated media path")
        media.add(path)
        raw[channel] = ref["sha256"]
        gov.require(receipt["captures"][channel] == raw[channel] and
                    (space is None or space["captures"][channel] == raw[channel]), "frame binding mismatch")
        if space and space["mode"] == "app-content":
            basis[channel] = app_content.digest(path.read_bytes(), space)
        else:
            gov.require(list(app_content.frame(path.read_bytes(), None).size) == row["viewport"],
                        "changed source viewport")
            basis[channel] = raw[channel]
    geometry = {k: v for k, v in (space or {}).items() if k != "captures"}
    return dict(runId=run, raw=raw, basis=basis,
                conditions=gov.digest([inputs, stamp, row["viewport"], geometry, row.get("actions"),
                                       device]))


def _drift(root, case, channel, rows):
    """All unordered pairs. Re-open only authenticated media, two frames at a time."""
    from PIL import ImageChops

    def load(row):
        path = gov.artifact(root, row[channel])
        return app_content.frame(path.read_bytes(), row.get("captureSpace"))

    pairs = []
    width, height = rows[0]["viewport"]
    for a, b in combinations(rows, 2):
        delta = ImageChops.difference(load(a), load(b))
        # RGBA.getbbox() alone may look at alpha only, missing opaque RGB changes.
        red, green, blue, alpha = delta.split()
        peak = ImageChops.lighter(ImageChops.lighter(red, green), ImageChops.lighter(blue, alpha))
        box = peak.getbbox()
        changed = width * height - peak.histogram()[0]
        pairs.append(dict(runs=[a["runId"], b["runId"]], changedPixels=changed,
                          changedRatio=changed / (width * height), maxChannelDelta=peak.getextrema()[1],
                          bounds=[box[0], box[1], box[2]-box[0], box[3]-box[1]] if box else None))
    space = (rows[0].get("captureSpace") or {}).get("mode", "full-screen")
    return dict(caseId=case, channel=channel, viewport=[width, height], coordinateSpace=space,
                unit="px", rectFormat="xywh", pairs=pairs)


def inspect(root, observations, *, drift_details=False):
    gov.require(len(observations) >= 2, "provide at least two independent observation files")
    series, runs, media, sources = {}, set(), set(), {}
    for name in observations:
        doc = gov.read(gov.local(root, name))
        gov.require(doc and (not series or doc.keys() == series.keys()), "source case set changed")
        builds = build_groups.BuildArtifacts(root)
        for case, pair in doc.items():
            try:
                sample = _sample(root, case, pair["source"], builds, runs, media)
            except (ValueError, KeyError, TypeError, OSError) as exc:
                raise ValueError(f"{name}/{case}: {exc}") from exc
            series.setdefault(case, []).append(sample)
            if drift_details:
                row = pair["source"]
                sources.setdefault(case, []).append({k: row[k] for k in
                    ("runId", "viewport", "captureSpace", "screenshot", "after") if k in row})
        builds.finish()
    changes, raw_only = [], []
    for case, samples in series.items():
        first = samples[0]
        if any(s["conditions"] != first["conditions"] or s["basis"].keys() != first["basis"].keys()
               for s in samples[1:]):
            raise ValueError("inconsistent source conditions: " + case)
        for channel, value in first["basis"].items():
            if any(s["basis"][channel] != value for s in samples[1:]):
                changes.append(dict(caseId=case, channel=channel))
            elif any(s["raw"][channel] != first["raw"][channel] for s in samples[1:]):
                raw_only.append(dict(caseId=case, channel=channel))
    result = dict(diagnostic=True, status="REVIEW" if changes else "STABLE", cases=len(series),
                repetitions=len(observations), changed=changes, rawOnly=raw_only, samples=series)
    if drift_details:
        result["driftDetails"] = [_drift(root, item["caseId"], item["channel"], sources[item["caseId"]])
                                  for item in changes]
    return result


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--root", type=Path, required=True)
    parser.add_argument("--observations", nargs="+", required=True, help="paths relative to root")
    parser.add_argument("--drift-details", action="store_true",
                        help="compare every sample pair on changed channels, without alignment or masking")
    args = parser.parse_args()
    try:
        result = inspect(args.root, args.observations, drift_details=args.drift_details)
    except (ValueError, OSError, KeyError, TypeError) as exc:
        result = dict(diagnostic=True, status="BLOCKED", reason=str(exc))
    print(json.dumps(result, ensure_ascii=False, indent=2))
    return 0 if result["status"] == "STABLE" else 2


if __name__ == "__main__":
    raise SystemExit(main())
