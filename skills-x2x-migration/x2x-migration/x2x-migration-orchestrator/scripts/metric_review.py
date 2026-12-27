"""Recheck a diagnostic report against the original artifact set. No controller state is written."""
import argparse
import hashlib
import io
import json
from pathlib import Path

import app_content
import eval_handoff
import governance as gov
import geometry_contract as geo
import handoff_rules
import metric_observations as observations
import metric_plan


def _content_tree(tree, space):
    """Mirror the crop of frozen, normalized XYWH trees, including clipped-out nodes."""
    viewport = geo.viewport(tree["viewport"])
    if not space:
        return tree
    size = space["contentViewport"]
    if space["preCropped"] or tree.get("coordinateSpace") == "app-content" or space["mode"] == "full-screen":
        gov.require(viewport == size, "component viewport mismatch")
        return tree
    gov.require(viewport == space["rawViewport"], "raw tree viewport mismatch")
    nodes = []
    for node in tree["nodes"]:
        raw = geo.map_rect(node["bounds"], [1, 1], [0, 0, *viewport])
        box = geo.clip_to_content(raw, space["contentBounds"])
        if box[2] and box[3]:
            nodes.append(dict(node, bounds=[v / d for v, d in zip(box, size * 2)]))
    return dict(tree, viewport=size, nodes=nodes)


def _replay(row, item, roots, run_id):
    """Only remeasure native goals. Perceptual models remain local to the evaluator."""
    def read(end, channel):
        path = handoff_rules.artifact_path(roots[end], item["artifacts"][end][channel])
        raw = path.read_bytes()
        gov.require(hashlib.sha256(raw).hexdigest() == item["digests"][end][channel], "artifact changed")
        return raw

    spaces = item.get("captureSpace", {})
    if row["scope"] == "frame/region":
        from PIL import Image
        images = []
        for end in roots:
            with Image.open(io.BytesIO(read(end, row["selector"]["frame"]))) as image:
                space = spaces.get(end)
                if space and not space["preCropped"] and space["mode"] == "app-content":
                    image = image.crop(geo.ltrb(space["contentBounds"]))
                images.append(image.convert("RGBA"))
        return observations.rgba(row, images)
    channel = metric_plan.evidence_channel(row)
    if channel == "captureReceipt":
        receipts = {end: gov.strict_json(read(end, channel)) for end in roots}
        if row["scope"] == "component":
            return observations.step_component(row, item["actionTimeline"]["steps"], receipts,
                                               item.get("executionBindings"))
        return observations.checkpoint(row, run_id, item["actionTimeline"]["steps"], receipts,
                                       item.get("executionBindings"))
    if row["scope"] == "component":
        trees = {end: _content_tree(gov.strict_json(read(end, channel)), spaces.get(end)) for end in roots}
        return observations.component(row, trees)


def check(handoff, report, base_dir):
    gov.require(base_dir is not None, "review requires original artifacts")
    original = eval_handoff.build_handoff(handoff["runId"], handoff["states"], ends=handoff["ends"],
                                          producer=handoff["producer"], metric_plan=handoff["metricPlan"],
                                          base_dir=base_dir)
    gov.require(gov.same(original, handoff), "handoff or artifacts changed")
    checked = metric_plan.review(original, report)
    roots = {end: (Path(base_dir) / original["ends"][end].get("root", f"ends/{end}")).resolve()
             for end in ("source", "target")}
    states = {item["state"]: item for item in original["states"]}
    for item in states.values():
        evidence = item.get("evidence", {}).get("source", {})
        if "contentDigests" in evidence:
            actual = app_content.content_digests(roots["source"], item["artifacts"]["source"],
                                                 item["captureSpace"]["source"])
            gov.require(gov.same(actual, evidence["contentDigests"]), "wrong source content basis")
    for row in checked["rows"]:
        if row["status"] == "N/A":
            continue
        actual = _replay(row, states[row["state"]], roots, original["runId"])
        if actual is not None:
            gov.require(gov.same(actual, dict(value=row["value"], basis=row["basis"])),
                        f'{row["state"]}: {row["metric"]} differs from original evidence')
    return checked


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--handoff", required=True)
    parser.add_argument("--result", required=True)
    parser.add_argument("--base-dir")
    args = parser.parse_args()
    path = Path(args.handoff)
    result = check(gov.strict_json(path.read_bytes()), gov.strict_json(Path(args.result).read_bytes()),
                   args.base_dir or path.resolve().parent)
    print(json.dumps(dict(diagnosticOnly=True, coverage=result["coverage"]), ensure_ascii=False))


if __name__ == "__main__":
    main()
