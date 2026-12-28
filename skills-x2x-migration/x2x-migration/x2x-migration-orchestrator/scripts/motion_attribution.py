"""Explain a rejected window from public source evidence without modifying the comparison."""
from collections import Counter

from interaction_coverage import visible_nodes
import timing_evidence
import governance as gov


def _owner(tree, area, viewport, space):
    x, y, w, h = area["bounds"]
    hits = []
    nodes = list(visible_nodes(tree, viewport, capture_space=space))
    for node in nodes:
        if node["private"] or node["obscured"]:
            if node["box"]:
                l, t, r, b = node["box"]
                if l < x+w and t < y+h and x < r and y < b:
                    return None
            continue
        if not node["box"] or not node["id"] or node["role"] in ("group", "window", "root"):
            continue
        l,t,r,b = node["box"]
        if l <= x and t <= y and x+w <= r and y+h <= b:
            hits.append(((r-l)*(b-t), node["id"], node["item"], node["role"],
                         node["attrs"].get("focused") is True))
    if not hits:
        return None
    size = min(hit[0] for hit in hits)
    nearest = [hit[1:] for hit in hits if hit[0] == size]
    if len(nearest) != 1:
        return None
    identity = nearest[0][:2]
    if sum((n["id"], n["item"]) == identity for n in nodes) != 1:
        return None
    return nearest[0]


def supplement(root, sample, receipt, claim):
    """Optional dense host tree is only for diagnosis, never readiness or acceptance."""
    if "motionEvidence" not in sample:
        return sample
    file = gov.artifact(root, sample["motionEvidence"])
    claim(file)
    record = gov.strict_json(file.read_bytes())
    expected = {k: receipt[k] for k in ("caseId", "side", "verificationId", "buildSha256", "runId")}
    expected.update(imageSha256=sample["image"]["sha256"], treeAtMs=sample["treeAtMs"])
    gov.require(isinstance(record, dict) and all(gov.same(v, record.get(k)) for k,v in expected.items()),
                "unbound motion evidence")
    original = gov.artifact(root, record["original"])
    claim(original)
    return dict(sample, tree=record["tree"])


def diagnose(details, spec, samples, start, viewport, space, side):
    details["captureTiming"] = timing_evidence.capture(samples, start)
    if side != "source":
        return
    rules = spec.get("motionBindings", {})
    for area in details.get("motionRegions", []):
        owners = Counter(_owner(row["tree"], area, viewport, space) for row in samples)
        owners.pop(None, None)
        owner, count = owners.most_common(1)[0] if owners else (None, 0)
        item = dict(status="UNRESOLVED", matchedFrames=count if owner else 0,
                    totalFrames=len(samples), action="REVIEW_SOURCE", automaticExclusion=False)
        if owner and count == len(samples):
            name, key, role, focused = owner
            item.update(status="CANDIDATE", node=name, role=role, itemKey=key, basis="observed-geometry")
            if name in rules:
                item["hypothesis"] = rules[name]["kind"]
                item["sourceSymbol"] = rules[name]["symbol"]
                item["basis"] = "declared-hypothesis"
            elif focused and role in ("input", "textfield", "textbox"):
                item["hypothesis"] = "focus-animation"
            else:
                item["hypothesis"] = "repeated-render" if area["peakTransitions"] > 1 else "transition"
        if spec.get("anchor"):
            item["sourceAnchor"] = spec["anchor"]
        area["attribution"] = item
