"""Recompute observational metrics from a verified handoff, without promoting a verdict."""
import argparse
import json
from pathlib import Path

from PIL import Image
import dom_metrics
import eval_lib as lib
import handoff_evidence
import metric_observations as observations
import metric_plan
import pixel_metrics
from capture_evidence import load_evidence

_ENDS = ("source", "target")


def _rgba(rule, state, dirs):
    images = []
    for end in _ENDS:
        path = Path(dirs[end]) / (state + ".png")
        if not path.is_file():
            return observations.missing("MISSING_FRAME:" + end, bool(images))
        with Image.open(path) as img:
            images.append(img.convert("RGBA"))
    return observations.rgba(rule, images)


def _component(rule, cfg, dirs, state):
    spaces = lib.screenshot_spaces(cfg, state, dirs)
    trees = {}
    for end in _ENDS:
        path = Path(dirs[end]) / (state + ".dom.json")
        if path.is_file():
            trees[end] = lib.scoring_dom(path, state, end, spaces[end])
    return observations.component(rule, trees)


def _action_measurement(rule, cfg, dirs, entry):
    receipts = {}
    for end in _ENDS:
        path = Path(dirs[end]) / (rule["state"] + ".capture.json")
        receipts[end] = load_evidence(path.read_text(encoding="utf-8"))
    if rule["scope"] == "component":
        return observations.step_component(rule, entry["actionTimeline"]["steps"], receipts,
                                           entry.get("executionBindings"))
    return observations.checkpoint(rule, cfg["run"]["id"], entry["actionTimeline"]["steps"], receipts,
                                   entry.get("executionBindings"))


def _gesture(rule, video):
    step = rule["selector"]["stepId"]
    coverage = video.get("stepCoverage", {})
    matched = [r for r in coverage.get("steps", []) if r["stepId"] == step]
    if len(matched) != 1 or not matched[0]["comparable"] or video.get("na"):
        detail = matched[0] if len(matched) == 1 else {}
        return observations.missing(video.get("na") or detail.get("reason") or "UNVERIFIED_STEP",
                        bool(detail.get("sourceValid")))
    coverage_row = matched[0]
    gesture = video["gestures"]
    steps = [s for s in gesture["steps"] if s["stepId"] == step]
    if len(steps) != 1 or not coverage_row["sourceValid"]:
        return observations.missing("UNVERIFIED_STEP")
    observed = steps[0]
    basis = dict(sampleFps=gesture["sampleFps"], effect=observed["effect"], coverage=coverage_row)
    if rule["metric"] == "stepEffect":
        return dict(value=int(coverage_row["matched"]), basis=basis)
    basis["movingFrames"] = [observed[e]["movingFrames"] for e in _ENDS]
    return dict(value=observed["motionDeltaMs"], basis=basis)


def _observe(rule, cfg, dirs, gate, entries, readings):
    state, name = rule["state"], rule["metric"]
    frame = state + ("#after" if rule["selector"].get("frame") == "after" else "")
    post = state + "#after"
    checks = cfg.get("comparabilityGate", {}).get("pageChecks", {})
    final_check = post in checks and metric_plan.uses_final_state(rule, entries[state])
    blocked = []
    for key in ((state, post) if frame == post or final_check else (state,)):
        check = gate.get(key, {})
        if check.get("verdict") != "COMPARABLE":
            blocked.extend([r["code"] for r in check.get("reasons", [])] or ["NOT_COMPARABLE"])
    if blocked:
        target_only = all(code.startswith("TARGET_") for code in blocked)
        return observations.missing(",".join(dict.fromkeys(blocked)), target_only)
    if rule["scope"] == "frame/region":
        return _rgba(rule, frame, dirs)
    if metric_plan.evidence_channel(rule) == "captureReceipt":
        return _action_measurement(rule, cfg, dirs, entries[state])
    if rule["scope"] == "component":
        return _component(rule, cfg, dirs, frame)
    row = readings[rule["dimension"]].get(frame, {})
    if rule["dimension"] == "Path":
        return _gesture(rule, row)
    if not row:
        return observations.missing("MISSING_STATE:" + frame)
    if row.get("na"):
        return observations.missing(row["na"], row["na"].endswith(":target"))
    if name == "pixelmatch.ratio":
        pm = row.get("pixelmatch")
        if not pm or not pm["checkedPixels"]:
            return observations.missing("UNMEASURED_PIXELS")
        return dict(value=pm["diffPixels"]/pm["checkedPixels"], basis=dict(
            numerator=pm["diffPixels"], denominator=pm["checkedPixels"], aaIgnored=pm["aaIgnored"],
            ssim=row["ssim"], crop=row["crop"]))
    if row.get(name) is None:
        if name == "textDomF1":
            return observations.missing(row.get("textDomNA") or "UNMEASURED_TEXT", row.get("sourceTextAvailable", False))
        return observations.missing("UNMEASURED:" + name, bool(row.get("boundsCoverage", {}).get("source")))
    if rule["dimension"] == "UI":
        basis = dict(crop=row["crop"])
    else:
        basis = dict(coverage=row["boundsCoverage"], normalization=row["normalization"])
        if name == "boundsMatchRatio":
            basis.update(numerator=basis["coverage"]["matched"], denominator=basis["coverage"]["source"])
        if name == "textDomF1":
            basis.update(mode=row["textDomMode"], textSource=row["textSource"])
    return dict(value=row[name], basis=basis)


def compute(config, *, unavailable=None):
    cfg = lib.load_config(config)
    if not cfg.get("handoffProtocol") or not cfg.get("metricPlan"):
        raise ValueError("requires handoff with metricPlan")
    plan = cfg["metricPlan"]
    gate = {r["state"]: r for r in handoff_evidence.current_gate(cfg)["rows"]}
    dirs = lib.out_dirs(cfg)
    entries = {row["state"]: row for row in cfg["stateMatrix"]}
    unavailable = unavailable or {}
    names = {r["metric"] for r in plan["rules"]} - unavailable.keys()
    # Never import cached measurements from adjacent runs.
    docs = {"UI": pixel_metrics.compute(config, no_lpips="lpips" not in names)}
    if any(r["dimension"] == "DOM" for r in plan["rules"]):
        docs["DOM"] = dom_metrics.compute(config)
    if names & {"stepEffect", "motionDeltaMs"}:
        import video_metrics
        docs["Path"] = video_metrics.run(config, write=False)
    readings = {dim: {r["state"]: r for r in [*doc["perState"], *doc.get("afterStates", [])]}
                for dim, doc in docs.items()}
    samples = {}
    for rule in plan["rules"]:
        reason = unavailable.get(rule["metric"])
        samples[rule["id"]] = (observations.missing(reason) if reason else
                               _observe(rule, cfg, dirs, gate, entries, readings))
    handoff_evidence.verify_config(cfg)
    if lib.load_config(config) != cfg:
        raise ValueError("evaluation configuration changed")
    return metric_plan.reconcile(plan, samples)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--config", required=True)
    parser.add_argument("--out", required=True)
    args = parser.parse_args()
    result = compute(args.config)
    out = Path(args.out)
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(json.dumps(result, ensure_ascii=False, indent=2, allow_nan=False) + "\n", encoding="utf-8")
    print(json.dumps(result["coverage"], ensure_ascii=False))


if __name__ == "__main__":
    main()
