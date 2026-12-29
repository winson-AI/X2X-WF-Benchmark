"""Explain a rejected window from public source evidence without modifying the comparison."""
from collections import Counter
import hashlib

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


def correlate(details, spec, samples, receipt, root, claim, space=None):
    """Only an independently bound event from the observed component may refine geometry."""
    if receipt.get("side") != "source" or "motionTrace" not in receipt:
        return
    file = gov.artifact(root, receipt["motionTrace"])
    claim(file)
    trace = gov.strict_json(file.read_bytes())
    gov.require(all(gov.same(trace[k], receipt[k]) for k in
                    ("caseId", "side", "verificationId", "buildSha256", "inputSha256", "runId"))
                and trace["clock"] == "execution-ms", "unbound motion trace")
    frames = {s["image"]["path"]: i for i,s in enumerate(samples)}
    gov.require(len(frames) == len(samples), "reused motion frame")
    seen = set()
    matches = {}
    for event in trace["events"]:
        name = event["node"]
        site = spec["motionBindings"][name]["site"]
        index = frames[event["frame"]]
        frame = samples[index]
        start = samples[index-1]["atMs"] if index else receipt["events"][-2]["atMs"]
        gov.require(gov.text(event["id"], "event") not in seen and type(event["atMs"]) is int
                    and start < event["atMs"] <= frame["atMs"] and event["site"] == gov.digest(site)
                    and event["imageSha256"] == frame["image"]["sha256"], "unverified motion event")
        seen.add(event["id"])
        matches.setdefault((name,event.get("itemKey")),{}).setdefault(
            gov.text(event["instance"], "runtime instance"),set()).add(index)
    for area in details.get("motionRegions", []):
        item = area["attribution"]
        if item["status"] != "CANDIDATE":
            continue
        nodes = matches.get((item["node"],item.get("itemKey")), {})
        if len(nodes) != 1:
            continue
        instance, indexes = next(iter(nodes.items()))
        import app_content
        bounds = app_content.pixel_bounds(area)
        def crop(i):
            return app_content.frame(gov.artifact(root, samples[i]["image"]).read_bytes(), space).crop(bounds).tobytes()
        indexes = {i for i in indexes if i and crop(i-1) != crop(i)}
        if len(indexes) >= 2:
            item.update(status="CORROBORATED", runtimeInstance=instance, frames=sorted(indexes),
                        code=spec["motionBindings"][item["node"]]["site"], traceSha256=gov.sha(file))
            strategy = spec["motionBindings"][item["node"]].get("intervention")
            control = trace.get("controls", {}).get(item["node"])
            if strategy:
                item["controlTask"] = control_task(receipt,item,area,strategy)
                item["controlTask"]["viewport"] = list(app_content.frame(
                    gov.artifact(root, samples[-1]["image"]).read_bytes(), space).size)
                item["controlTask"]["tree"] = gov.digest(samples[-1]["tree"])
                # The experiment refers to the original event stream, excluding its own attachments.
                item["controlTask"]["trace"] = gov.digest({k:v for k,v in trace.items() if k != "controls"})
            if strategy and control:
                try:
                    proof = controlled(root, control, receipt, item, area, strategy, claim, space)
                except (KeyError, ValueError, TypeError, OSError, AttributeError):
                    # Never discard corroboration for an independent region when a trial is incomplete.
                    item["controlStatus"] = "UNVERIFIED"
                    continue
                item.update(status="VERIFIED", controlSha256=proof)


def control_task(receipt, item, area, strategy):
    """Describe a diagnostic experiment only. It cannot authorize a visual exclusion."""
    gov.require(receipt["side"] == "source" and item["status"] == "CORROBORATED",
                "source execution evidence required")
    return dict(side="source", caseId=receipt["caseId"], buildSha256=receipt["buildSha256"],
                inputSha256=receipt["inputSha256"], device=receipt["device"],
                baseRun=receipt["runId"], site=gov.digest(item["code"]),
                node=item["node"], itemKey=item["itemKey"], intervention=strategy,
                phases=["on","off","on"], bounds=area["bounds"], trace=item["traceSha256"])


def controlled(root, evidence, receipt, item, area, strategy, claim, space):
    """Replay an approved one-factor intervention without changing the source baseline."""
    import app_content
    document = gov.artifact(root, evidence)
    claim(document)
    data = gov.strict_json(document.read_bytes())
    expected = dict(side="source", caseId=receipt["caseId"], buildSha256=receipt["buildSha256"],
                    inputSha256=receipt["inputSha256"], device=receipt["device"],
                    baseRun=receipt["runId"], site=gov.digest(item["code"]),
                    node=item["node"], itemKey=item["itemKey"], intervention=strategy)
    gov.require(all(k in data and gov.same(data[k], v) for k,v in expected.items()),
                "unbound motion control")
    runs = data["runs"]
    gov.require([run["phase"] for run in runs] == ["on","off","on"] and
                len({gov.text(r["runId"], "control run") for r in runs} | {receipt["runId"]}) == 4,
                "independent on/off/on control required")
    bounds = app_content.pixel_bounds(area)
    task = item.get("controlTask")
    if task:
        gov.require(data.get("restored") is True and all(
            gov.same(data.get(k),v) for k,v in task.items() if k != "phases"), "changed control experiment")
    background = None
    original_size = task.get("viewport") if task else None
    structure = task.get("tree") if task else None
    used = set()
    schedule = size = None
    for run in runs:
        if task:
            gov.require(run["binding"] == gov.digest(task), "unbound control phase")
        series = run["frames"]
        times = [f["atMs"] for f in series]
        gov.require(3 <= len(series) <= 128 and all(type(t) is int and t >= 0 for t in times)
                    and all(a < b for a,b in zip(times,times[1:])), "invalid control window")
        offsets = [t-times[0] for t in times]
        if schedule is None:
            schedule = offsets
        gov.require(offsets == schedule, "incomparable control schedule")
        values, outside = set(), set()
        for frame in series:
            image = gov.artifact(root, frame["image"])
            gov.require(image not in used, "reused control artifact")
            used.add(image)
            claim(image)
            pixels = app_content.frame(image.read_bytes(), space)
            size = size or pixels.size
            gov.require(not original_size or list(pixels.size) == original_size, "changed control viewport")
            owner = _owner(frame["tree"], area, list(size), space)
            gov.require(pixels.size == size and bounds[2] <= size[0] and bounds[3] <= size[1]
                        and owner and owner[:2] == (item["node"],item["itemKey"]),
                        "control node or viewport changed")
            values.add(pixels.crop(bounds).tobytes())
            structure = structure or gov.digest(frame["tree"])
            gov.require(gov.digest(frame["tree"]) == structure, "control changed structure or state")
            # Compare the complete set of off-region renderings, including unrelated animations.
            pixels.paste(0, tuple(bounds))
            outside.add(hashlib.sha256(pixels.tobytes()).digest())
        background = background or outside
        gov.require(outside == background, "control changed another region")
        gov.require((len(values)>1) == (run["phase"]=="on"), "control did not isolate observed motion")
    return gov.sha(document)
